"""B2 fuzz 1/3 — randomized LaTeX-ish math through postprocess.

Generates math built from \\frac/\\sqrt/sub-sup/nested braces/\\mathbb,
\\mathcal, \\mathbf, accents (\\hat \\tilde \\overline \\dot \\vec),
under/overbrace, bmatrix/pmatrix/gathered matrices with random rows/cols
and \\& / \\\\ separators, control spaces ``\\ ``, unicode math glyphs
(µ ︸ ︷ ⏟ ≔ → ∑) and operator/digit content, then embeds each span in
random raw-md contexts: prose line, pipe-table cell, ```python fence,
> [!pseudo] callout, list item, heading — plus the $-adjacency shapes
``$x$$y$`` / ``$$$`` / ``text$$jam``.

Per-case invariants (see fuzzutil for the harness):
  * no crash, no traceback (rc 0)
  * determinism: same input twice -> same bytes
  * $-parity: clean input stays clean outside code (checker reused from
    tests/test_properties.py; dirty shapes like ``$$$`` are exempt — the
    converter only promises not to WORSEN parity)
  * every pipe-table block in the output is structurally valid
  * KaTeX 0.16.25: the output never has FEWER parseable math spans than the
    input (no corruption introduced; legitimate merges/fixes may increase it)
  * UNICODE-GLUE (BUG-MU-1 audit): spans built from every Unicode char a pass
    rewrites into a letter-terminated macro (µ, ``\\text{∀}``, ``\\text{Ω}``,
    the cell ``|``), each immediately followed by ASCII letters/digits, must
    never yield an output span KaTeX rejects with 'Undefined control
    sequence' — that message is the signature of a macro fusing with the
    letter after it (``µm`` -> ``\\mum``).

Marker: fuzz. derandomize=True -> reproducible without a DB; re-running the
module twice yields identical results (gate 2).
"""

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st

import fuzzutil as fz

pytestmark = pytest.mark.fuzz

FUZZ_SETTINGS = settings(derandomize=True, deadline=None, max_examples=150,
                         suppress_health_check=[HealthCheck.too_slow])

# ---------------------------------------------------------------------------
# strategies
# ---------------------------------------------------------------------------

VARS = st.sampled_from(list("abcdefghijklmnopqrstuvwxyzABCXYZ0159"))
GREEK = st.sampled_from([r"\alpha", r"\beta", r"\gamma", r"\delta",
                         r"\Omega", r"\partial", r"\infty", r"\nabla"])
OPS = st.sampled_from(["+", "-", "=", r"\times", r"\cdot", r"\leq", r"\geq",
                       r"\approx", r"\to", r"\sum", ";", ",", "!"])
UNI = st.sampled_from(["\u00b5", "\uFE38", "\uFE37", "\u23DF", "\u2254",
                       "\u2192", "\u2211"])
CTRL = st.sampled_from([r"\ ", r"\,", r"\;", r"\!", r"\ "])
FONT = st.sampled_from([r"\mathbb", r"\mathcal", r"\mathbf"])
ACC = st.sampled_from([r"\hat", r"\tilde", r"\overline", r"\dot", r"\vec"])

LEAF = st.one_of(VARS, GREEK, OPS, UNI, CTRL, st.just("{}"), st.just("x y"))

@st.composite
def matrix(draw):
    env = draw(st.sampled_from(["bmatrix", "pmatrix", "gathered"]))
    rows = draw(st.integers(1, 3))
    cols = draw(st.integers(1, 3))
    body = "\\\\".join(  # literal row-break, as pandoc writes it in math
        "&".join(draw(st.one_of(VARS, GREEK, OPS,
                                st.builds(lambda a, b: r"\frac{%s}{%s}" % (a, b),
                                          VARS, VARS)))
                  for _ in range(cols))
        for _ in range(rows))
    return r"\begin{%s}%s\end{%s}" % (env, body, env)


MATH_EXPR = st.recursive(
    LEAF,
    lambda ch: st.one_of(
        st.builds(lambda a, b: r"\frac{%s}{%s}" % (a, b), ch, ch),
        st.builds(lambda a: r"\sqrt{%s}" % a, ch),
        st.builds(lambda a, b: "%s^{%s}" % (a, b), ch, ch),
        st.builds(lambda a, b: "%s_{%s}" % (a, b), ch, ch),
        st.builds(lambda a, b, c: "%s^{%s}_{%s}" % (a, b, c), ch, ch, ch),
        st.builds(lambda f, a: "%s{%s}" % (f, a), FONT,
                  st.sampled_from(list("RNCZQH"))),
        st.builds(lambda a, b: "%s{%s}" % (a, b), ACC, ch),
        st.builds(lambda a, b: r"\underbrace{%s}_{%s}" % (a, b), ch, ch),
        st.builds(lambda a, b: r"\overbrace{%s}^{%s}" % (a, b), ch, ch),
        st.builds(lambda a: r"\left(%s\right)" % a, ch),
        st.builds(lambda a: r"\left\{%s\right\}" % a, ch),
        st.builds(lambda a, b: "%s %s" % (a, b), ch, ch),
        st.builds(lambda a: "{%s}" % a, ch),
        matrix(),
    ),
    max_leaves=8,
)


@st.composite
def math_span(draw, cell=False):
    """A delimited (or deliberately malformed) math shape. `cell=True`
    restricts to balanced shapes (pandoc never emits odd-$ content in a
    table cell — literal $ is escaped `\\$` — so the malformed shapes are
    prose-context only)."""
    kind = draw(st.integers(1, 6 if cell else 10))
    e = draw(MATH_EXPR)
    if kind <= 5:
        return "$%s$" % e
    if kind == 6:
        return "$$%s$$" % e                       # display shape
    if kind == 7:
        # `$x$$y$` adjacency exactly as pandoc's writer emits two adjacent
        # Math inlines. NOTE: `$x$` immediately followed by a `{...}` group
        # (`$a${}$`) is EXCLUDED here — BUG-FZ-1 trigger shape (fixed in
        # fix_inline_math, pinned by test_known_bug_brace_math_merges_blocks);
        # `$x$${}$` is safe.
        return "$%s$$%s$" % (e, draw(MATH_EXPR))
    if kind == 8:
        return "$$$"                               # lone triple
    if kind == 9:
        return "text$$%s" % e                      # jammed opener
    return "$%s$" % e                              # inline again (variety)


@st.composite
def math_doc(draw):
    """1-3 context blocks with the generated span embedded."""
    blocks = []
    for _ in range(draw(st.integers(1, 3))):
        ctx = draw(st.integers(1, 6))
        span = draw(math_span(cell=(ctx == 2)))
        if ctx == 1:
            blocks.append("Alpha beta gamma. %s delta epsilon." % span)
        elif ctx == 2:
            blocks.append("| h1 | h2 |\n| --- | --- |\n| %s | tail |" % span)
        elif ctx == 3:
            # code-signal line keeps the fence out of unfence_mono_prose
            blocks.append("```python\nx = 1\n%s\ny = 2\n```" % span)
        elif ctx == 4:
            blocks.append("> [!pseudo]\n> note %s end" % span)
        elif ctx == 5:
            blocks.append("- item %s" % span)
        else:
            blocks.append("## Heading %s" % span)
    return "\n\n".join(blocks) + "\n"


# ---------------------------------------------------------------------------
# invariants (one test per invariant group -> independent shrinking and
# per-invariant xfail scoping)
# ---------------------------------------------------------------------------

@FUZZ_SETTINGS
@given(math_doc())
def test_math_fuzz_no_crash_determinism(doc):
    """rc 0, no traceback, and full-postprocess determinism (same input
    twice -> same bytes)."""
    out1, err = fz.postprocess_once(doc)
    assert "Traceback" not in err, err
    out2, _ = fz.postprocess_once(doc)
    assert out2 == out1


@FUZZ_SETTINGS
@given(math_doc())
def test_math_fuzz_parity(doc):
    """$-parity: a contract-clean input (global checker balanced AND every
    physical line even — see fuzzutil.parity_clean_input) stays clean outside
    code. Deliberately-dirty shapes ($$$, text$$jam, odd-$ lines) are exempt:
    the converter only promises not to WORSEN parity."""
    if not fz.parity_clean_input(doc):
        return
    out1, _ = fz.postprocess_once(doc)
    problem = fz.parity_problems(out1)
    assert problem == "", \
        "parity broken\n--- in ---\n%s\n--- out ---\n%s" % (doc, out1)


@FUZZ_SETTINGS
@given(math_doc())
def test_math_fuzz_table_rows(doc):
    """Every pipe row that was valid stays valid: all output pipe-table
    blocks are structurally uniform (column counts + delimiter row)."""
    out1, _ = fz.postprocess_once(doc)
    probs = fz.all_block_problems(out1)
    assert not probs, "\n".join(probs) + "\n--- in ---\n" + doc


@FUZZ_SETTINGS
@given(math_doc())
def test_math_fuzz_katex_no_new_corruption(doc):
    """KaTeX 0.16.25 never finds FEWER parseable math spans in the output
    than in a contract-clean input (no corruption introduced; legitimate
    fixes may increase the count)."""
    if not fz.HAS_KATEX or not fz.parity_clean_input(doc):
        return
    out1, _ = fz.postprocess_once(doc)
    n_in = fz.katex_parseable_count(fz.math_spans(doc))
    n_out = fz.katex_parseable_count(fz.math_spans(out1))
    assert n_out >= n_in, (
        "KaTeX-parseable span count dropped %d -> %d\n--- in ---\n%s\n"
        "--- out ---\n%s" % (n_in, n_out, doc, out1))


# ---------------------------------------------------------------------------
# UNICODE-GLUE class (BUG-MU-1 guard-class audit, 2026-11-30)
# ---------------------------------------------------------------------------
# Every Unicode source char a shipped pass rewrites into a LETTER-TERMINATED
# LaTeX macro, each immediately followed by random ASCII letters/digits:
#
#   µ                    -> \mu      fix_mu_in_math (Q4; BUG-MU-1 guard)
#   \text{∀} / \text{ ∀ } -> \forall  fix_latex (WL-D13 guard)
#   \text{Ω}             -> \Omega   fix_latex (WL-D13 guard)
#   | inside cell math   -> \vert    fix_cell_math_pipes (Y4 guard)
#
# The invariant is the exact signature of a missing junction guard: KaTeX
# 0.16.25 must not reject any OUTPUT span with 'Undefined control sequence'
# (`µm` -> `\mum`, `|E|` -> `\vertE`). Non-glue throws (double superscript,
# missing \right, ...) are out of scope for this check.
#
# NOT in the alphabet: the F-I1 ligature chars (U+FB00-FB06). They expand to
# ASCII letters in a pass that runs AFTER every macro emitter, so `µ` + ﬁ
# fuses into `\mufi`. That shape is documented-unreachable (no raw-corpus site
# of a ligature inside math; Word's rlig substitution does not apply to OMML
# runs) and guarding it would mean changing fix_ligatures — a second,
# unrelated pass. See .work/2026-11-30_mu_fix.md.

GLUE_CHARS = st.sampled_from(["µ", r"\text{∀}", r"\text{ ∀ }", r"\text{Ω}", "|"])
GLUE_TAIL = st.one_of(st.sampled_from(list("abcdefghijklmnopqrstuvwxyzABCXYZ")),
                      st.sampled_from(list("0129")))
GLUE_HEAD = st.sampled_from(["", "5 ", "x ", r"5\ "])


@st.composite
def glue_span(draw):
    """One `$…$`/`$$…$$` span holding <head><rewritten char><glue><tail ASCII
    letters/digits> — the junction every macro-emitting pass must survive."""
    ch = draw(GLUE_CHARS)
    tail = draw(GLUE_TAIL)
    if ch == "|":
        body = "O(%s%s)" % (ch, tail)          # the corpus shape: $O(|E| + |V|)$
    else:
        body = "%s%s%s%s" % (draw(GLUE_HEAD), ch,
                             draw(st.sampled_from(["", " "])), tail)
    return draw(st.sampled_from(["$%s$", "$$%s$$"])) % body


@st.composite
def glue_doc(draw):
    """1-3 blocks embedding glue spans; the pipe-cell context is what makes the
    Y4 `\\vert` site reachable (fix_cell_math_pipes only fires in table rows)."""
    blocks = []
    for _ in range(draw(st.integers(1, 3))):
        ctx = draw(st.integers(1, 3))
        span = draw(glue_span())
        if ctx == 1:
            blocks.append("Alpha beta. %s gamma." % span)
        elif ctx == 2:
            blocks.append("| h1 | h2 |\n| --- | --- |\n| %s | tail |" % span)
        else:
            blocks.append("- item %s" % span)
    return "\n\n".join(blocks) + "\n"


@FUZZ_SETTINGS
@given(glue_doc())
def test_math_fuzz_unicode_glue_no_undefined_macro(doc):
    """No output span may be an undefined control sequence: that is a rewritten
    macro fused with the ASCII letter right after it (the BUG-MU-1 class)."""
    if not fz.HAS_KATEX or not fz.parity_clean_input(doc):
        return
    out, _ = fz.postprocess_once(doc)
    bad = fz.katex_undefined_control_sequences(fz.math_spans(out))
    assert not bad, ("undefined control sequence in output spans %r\n"
                     "--- in ---\n%s--- out ---\n%s" % (bad, doc, out))


# ---------------------------------------------------------------------------
# BUG-FZ-1 regression pins (B2 fuzz finding, 2026-11-26; FIXED 2026-11-26 in
# fix_inline_math: an inline `$` span may no longer cross a blank line — the
# `$` after the `{}` group stays literal instead of opening a phantom span
# into the next block, so the block-separating blank line survives).
# Permanent plain-parametrized repros (seed-independent).
# ---------------------------------------------------------------------------

BUG_FZ1_TABLE = ("| h1 | h2 |\n| --- | --- |\n| $a${}$ | tail |\n\n"
                 "Alpha beta gamma. $a$ delta epsilon.\n")
BUG_FZ1_PROSE = "x $a${}$ y\n\nAlpha beta gamma. $a$ delta epsilon.\n"


@pytest.mark.parametrize("doc", [BUG_FZ1_TABLE, BUG_FZ1_PROSE])
def test_known_bug_brace_math_merges_blocks(doc):
    """BUG-FZ-1 regression pin: the blank line after a `$…${}$` block must
    survive postprocess (the bug swallowed it -> block merge)."""
    out, _ = fz.postprocess_once(doc)
    assert "\n\n" in out, "blocks were merged (blank line swallowed):\n%s" % out
    assert not fz.all_block_problems(out), \
        "ragged table row produced:\n%s" % out
