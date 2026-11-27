"""B2 fuzz 2/3 — randomized pandoc-style tables through postprocess
(``tables_to_pipe`` via the full stage-3 pipeline).

Generators: GRID tables (+---+ borders, :---/---:/:---: alignments, 1-3
cols x 1-3 rows, multi-line cells, unicode, $math$ cells, escaped ``\\|``
and adversarial raw ``|`` in cells), SIMPLE tables (dash underline,
centered/right headers) and MULTILINE tables (blank-separated body rows,
optional top/bottom rules); some variants blockquoted (``>``-prefixed
lines) and wrapped in prose.

Per-case invariants:
  * no crash, no traceback, determinism (same input twice -> same bytes)
  * every output pipe-table block is structurally valid (uniform column
    counts + delimiter row); blocks are additionally batch-validated with
    ONE ``pandoc -f gfm -t html`` call (test_fuzz_tables_gfm_batch) that
    counts <table> elements — pandoc silently demotes malformed tables to
    paragraphs, so rc alone proves nothing
  * no content-token loss: word-token multiset(input) ⊆ multiset(output)
    modulo the documented transforms (fuzzutil.content_tokens: <br> joins,
    \\| escapes, \\vert, ligatures, µ->\\mu)
  * idempotence: second pass under the §§HL§§ re-sentinel contract
    (tests/test_properties._resentinelize) is a no-op

Marker: fuzz. derandomize=True -> reproducible (gate 2).
"""

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st

import fuzzutil as fz

pytestmark = pytest.mark.fuzz

FUZZ_SETTINGS = settings(derandomize=True, deadline=None, max_examples=150,
                         suppress_health_check=[HealthCheck.too_slow])

# blocks collected across examples for the single batched pandoc call
_GFM_BLOCKS: list[str] = []

# ---------------------------------------------------------------------------
# cell content strategies (no `$` immediately followed by `{` — BUG-FZ-1
# trigger shape, fixed + pinned in test_fuzz_math.py)
# ---------------------------------------------------------------------------

CELL_TEXT = st.sampled_from(["alpha", "beta", "x", "y", "value", "sum",
                             "naïve", "é", "中文", "µ", "5", "42", "3.14",
                             "a b", "longer cell text", "", "- dash",
                             "1. num"])
CELL_MATH = st.sampled_from(["$x$", "$a_1$", "$n^{2}$", "$\\frac{a}{b}$",
                             "$x$$y$", "$$d$$", "$\\alpha+\\beta$",
                             "$\\vert$", "$|x|$"])
CELL_PIPE = st.sampled_from(["a \\| b", "p\\|q"])          # escaped literal |
CELL_RAWPIPE = st.sampled_from(["a | b", "|x|"])           # adversarial raw |

CELL = st.one_of(CELL_TEXT, CELL_MATH, CELL_PIPE)         # contract-plausible
CELL_ADVERSARIAL = st.one_of(CELL, CELL_RAWPIPE)


def _seg(width, align):
    if align == "left":
        return ":" + "-" * (width - 1)
    if align == "right":
        return "-" * (width - 1) + ":"
    if align == "center":
        return ":" + "-" * (width - 2) + ":"
    return "-" * width


ALIGN = st.sampled_from(["none", "left", "right", "center"])


@st.composite
def grid_table(draw):
    """pandoc grid table; cells are lists of physical lines (multi-line
    cells supported). Column widths always FIT the content (pandoc pads,
    never truncates — a width-clipped `$x$` would be odd-$ out-of-contract)."""
    ncols = draw(st.integers(1, 3))
    aligns = [draw(ALIGN) for _ in range(ncols)]
    cellstr = CELL_ADVERSARIAL if draw(st.booleans()) else CELL
    rows = [[draw(st.lists(cellstr, min_size=1, max_size=2))
             for _ in range(ncols)]
            for _ in range(draw(st.integers(1, 3)))]
    widths = [max(6, max((len(ln) for row in rows for ln in row[k]),
                         default=0) + 2)
              for k in range(ncols)]
    border = "+" + "+".join(_seg(w, a) for w, a in zip(widths, aligns, strict=True)) + "+"

    def render_row(cells):
        height = max(len(c) for c in cells)
        out = []
        for r in range(height):
            row = []
            for c, w in zip(cells, widths, strict=True):
                txt = c[r] if r < len(c) else ""
                row.append(" " + txt.ljust(w - 2) + " ")
            out.append("|" + "|".join(row) + "|")
        return out

    lines = [border]
    for row in rows:
        lines.extend(render_row(row))
        lines.append(border)
    return "\n".join(lines)


@st.composite
def simple_table(draw):
    """pandoc simple table: header line + dash underline (+ alignment) +
    body lines, columns separated by 2+ spaces; widths fit the content."""
    ncols = draw(st.integers(1, 3))
    aligns = [draw(ALIGN) for _ in range(ncols)]
    hdr = [draw(CELL_TEXT) for _ in range(ncols)]
    body = [[draw(CELL) for _ in range(ncols)]
            for _ in range(draw(st.integers(1, 3)))]
    widths = [max(6, max(len(r[k]) for r in [hdr] + body) + 1)
              for k in range(ncols)]
    lines = ["  ".join(h.ljust(w) for h, w in zip(hdr, widths, strict=True)),
             "  ".join(_seg(w, a) for w, a in zip(widths, aligns, strict=True))]
    lines += ["  ".join(c.ljust(w) for c, w in zip(r, widths, strict=True)) for r in body]
    return "\n".join(lines)


@st.composite
def multiline_table(draw):
    """pandoc multiline table: header + dash rule, body rows separated by
    blank lines, optional top/bottom rules; widths fit the content."""
    ncols = draw(st.integers(1, 3))
    aligns = [draw(ALIGN) for _ in range(ncols)]
    hdr = [draw(CELL_TEXT) for _ in range(ncols)]
    body = [[draw(CELL) for _ in range(ncols)]
            for _ in range(draw(st.integers(1, 3)))]
    widths = [max(6, max(len(r[k]) for r in [hdr] + body) + 1)
              for k in range(ncols)]
    lines = []
    if draw(st.booleans()):
        lines.append(" " + "  ".join(_seg(w, a) for w, a in zip(widths, aligns, strict=True)))
    lines.append("  ".join(h.ljust(w) for h, w in zip(hdr, widths, strict=True)))
    lines.append("  ".join(_seg(w, a) for w, a in zip(widths, aligns, strict=True)))
    for r in body:
        lines.append("  ".join(c.ljust(w) for c, w in zip(r, widths, strict=True)))
        lines.append("")
    if draw(st.booleans()):
        lines.append(" " + "  ".join(_seg(w, a) for w, a in zip(widths, aligns, strict=True)))
    return "\n".join(lines).rstrip("\n")


@st.composite
def table_doc(draw):
    blocks = []
    for _ in range(draw(st.integers(1, 2))):
        kind = draw(st.integers(1, 3))
        tbl = {1: grid_table, 2: simple_table, 3: multiline_table}[kind]()
        tbl = draw(tbl)
        if draw(st.integers(1, 6)) == 6:            # blockquoted variant
            tbl = "\n".join("> " + ln for ln in tbl.split("\n"))
        blocks.append(tbl)
    if draw(st.booleans()):
        blocks.insert(draw(st.integers(0, len(blocks))),
                      "Prose before $x$ and after.")
    return "\n\n".join(blocks) + "\n"


# ---------------------------------------------------------------------------
# invariants
# ---------------------------------------------------------------------------

@FUZZ_SETTINGS
@given(table_doc())
def test_tables_fuzz_invariants(doc):
    out1, err = fz.postprocess_once(doc)          # 1. no crash
    assert "Traceback" not in err, err
    out2, _ = fz.postprocess_once(doc)           #    + determinism
    assert out2 == out1

    # 2. every output pipe-table block is structurally valid
    probs = fz.all_block_problems(out1)
    assert not probs, "\n".join(probs) + "\n--- in ---\n" + doc

    # 3. no content-token loss modulo documented transforms
    lost = fz.lost_tokens(doc, out1)
    assert not lost, "lost tokens %r\n--- in ---\n%s\n--- out ---\n%s" % (
        lost, doc, out1)

    # collect delimiter-led blocks for the single batched pandoc run
    for block in fz.raw_pipe_blocks(out1):
        if len(block.split("\n")) >= 2 and fz.is_delimiter_row(
                block.split("\n")[1]):
            _GFM_BLOCKS.append(block)


@FUZZ_SETTINGS
@given(table_doc())
def test_tables_fuzz_idempotence(doc):
    """second pass under the §§HL§§ re-sentinel contract is a no-op."""
    out1, _ = fz.postprocess_once(doc)
    out2, _ = fz.postprocess_once(fz.resentinelize(out1))
    assert out2 == out1, ("not idempotent\n--- in ---\n%s\n--- once ---\n%s\n"
                          "--- twice ---\n%s" % (doc, out1, out2))


def test_tables_fuzz_gfm_batch():
    """ONE pandoc -f gfm -t html call over every accumulated output table:
    rc 0, empty stderr, exactly one <table> element per block."""
    if not _GFM_BLOCKS:
        pytest.skip("no pipe tables were produced")
    fails = fz.pandoc_gfm_table_check(_GFM_BLOCKS)
    assert not fails, "\n".join(fails[:5])
