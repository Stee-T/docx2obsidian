"""(BUG-MU-1) `fix_mu_in_math` token-guard battery — µ -> `\\mu` must never
glue onto a following ASCII letter.

The Q4 pass rewrites the MICRO SIGN inside `$…$`/`$$…$$` spans. A bare
`str.replace` turned `$5 µm$` into `$5 \\mum$`: a TeX/KaTeX control-sequence
name runs while letters follow the backslash, so `\\mu` + `m` lexes as the
single (undefined) token `\\mum` — KaTeX 0.16.25 throws 'Undefined control
sequence' (red error span), i.e. the rewrite BROKE the render it was fixing.
Found by the v9 demo work (doc 07 Metric cell).

Fix: emit the terminating guard space `\\mu ` when µ is followed by `[A-Za-z]`
(same token-guard class as the Y4 `\\vert` rule in `fix_cell_math_pipes` and
the WL-B2 `\\infty` whole-token concern); every other follower (digit,
punctuation, space, span closer, end of span) already terminates the control
sequence and keeps the original byte-exact form — which is why the guard is
invisible on the corpus (0 `\\mu<letter>` sites in the /tmp/b7_out baseline).

The KaTeX oracle test at the bottom pins both ends of the contract: the glued
form throws, the guarded form renders, and nothing the pass emits on any of
these shapes can throw.
"""

import json
import re

import pytest

import postprocess as pp
from conftest import KATEX_JS

pytestmark = pytest.mark.unit

HAS_DUKPY = True
try:
    import dukpy
except ImportError:  # pragma: no cover
    HAS_DUKPY = False

MU = "\u00b5"                       # MICRO SIGN


# ---------------------------------------------------------------------------
# 1. the bug shape: µ + ASCII letter -> guard space
# ---------------------------------------------------------------------------

def test_mu_glued_letter_gets_guard_space():
    # the reported repro: `$5 µm$` used to become `$5 \mum$`
    assert pp.fix_mu_in_math("$5 " + MU + "m$") == r"$5 \mu m$"


@pytest.mark.parametrize("unit", ["m", "s", "S", "A", "F", "Hz", "g", "L"])
def test_mu_glued_common_units(unit):
    src = "$5 " + MU + unit + "$"
    assert pp.fix_mu_in_math(src) == "$5 \\mu " + unit + "$"


def test_mu_glued_at_span_start():
    assert pp.fix_mu_in_math("$" + MU + "m^2$") == r"$\mu m^2$"


def test_mu_glued_display_math():
    assert pp.fix_mu_in_math("$$" + MU + "m$$") == r"$$\mu m$$"


def test_mu_glued_multiple_spans_and_letters():
    src = "$" + MU + "m$ prose $" + MU + "s$ and $" + MU + "A$"
    want = r"$\mu m$ prose $\mu s$ and $\mu A$"
    assert pp.fix_mu_in_math(src) == want


def test_mu_glued_multiline_display_block():
    src = "$$\n5 " + MU + "m \\\\\n7 " + MU + "s\n$$\n"
    want = "$$\n5 \\mu m \\\\\n7 \\mu s\n$$\n"
    assert pp.fix_mu_in_math(src) == want


# ---------------------------------------------------------------------------
# 2. non-letter followers: behaviour unchanged (no guard space inserted)
# ---------------------------------------------------------------------------

def test_mu_alone_in_span():
    assert pp.fix_mu_in_math("$" + MU + "$") == r"$\mu$"


def test_mu_before_space_then_digit():
    assert pp.fix_mu_in_math("$" + MU + " 5$") == r"$\mu 5$"


def test_mu_at_span_end_after_digit():
    # `$5 µ$` — the closer is the next char: not a letter, no guard
    assert pp.fix_mu_in_math("$5 " + MU + "$") == r"$5 \mu$"


def test_mu_after_digit_at_span_end():
    assert pp.fix_mu_in_math("$2" + MU + "$") == r"$2\mu$"


@pytest.mark.parametrize("tail", ["5", ".", ",", "(", ")", "=", "+", "-", "^",
                                  "_", "}", "]", "\\", " ", "\n"])
def test_mu_non_letter_follower_untouched(tail):
    # no guard space: these followers already terminate the control sequence
    assert pp.fix_mu_in_math("$" + MU + tail + "x$") == "$\\mu" + tail + "x$"


def test_mu_before_non_ascii_letter_no_guard():
    # only ASCII [A-Za-z] extends a control sequence: `µΩ` -> `\muΩ` renders
    # (KaTeX lexes `\\mu` then the Ω symbol), so no guard space is inserted.
    assert pp.fix_mu_in_math("$" + MU + "\u03a9$") == "$\\mu\u03a9$"


def test_mu_before_cjk_no_guard():
    assert pp.fix_mu_in_math("$" + MU + "\u5fae$") == "$\\mu\u5fae$"


# ---------------------------------------------------------------------------
# 3. scope: prose and code never touched (unchanged Q4 contract)
# ---------------------------------------------------------------------------

def test_mu_prose_untouched():
    src = "the value is 5 " + MU + "m in prose\n"
    assert pp.fix_mu_in_math(src) == src


def test_mu_code_fence_untouched():
    src = "```\n$5 " + MU + "m$\n```\n"
    assert pp.fix_mu_in_math(src) == src


def test_mu_inline_code_untouched():
    src = "see `$5 " + MU + "m$` in code\n"
    assert pp.fix_mu_in_math(src) == src


def test_mu_existing_macro_untouched():
    # the guard keys on the µ CHARACTER: a source that already holds a glued
    # `\mum` is not this pass's business (and must not gain a space).
    src = r"$5 \mu m$ and $\mu$"
    assert pp.fix_mu_in_math(src) == src


def test_mu_unpaired_dollar_safe():
    src = "$" + MU + "m unterminated"
    assert pp.fix_mu_in_math(src) == "$" + MU + "m unterminated"


# ---------------------------------------------------------------------------
# 4. idempotence (x2) + the no-glued-output invariant
# ---------------------------------------------------------------------------

SHAPES = [
    "$5 " + MU + "m$", "$" + MU + "$", "$" + MU + " 5$", "$2" + MU + "$",
    "$5 " + MU + "$", "$$" + MU + "m$$", "prose " + MU + "m",
    "```\n$" + MU + "m$\n```", "$" + MU + "m$ and $" + MU + "s$",
    "$" + MU + "\u03a9$", "$\\mu m$",
]


@pytest.mark.parametrize("src", SHAPES)
def test_mu_idempotent_twice(src):
    once = pp.fix_mu_in_math(src)
    twice = pp.fix_mu_in_math(once)
    assert twice == once


@pytest.mark.parametrize("src", SHAPES)
def test_mu_output_never_glues_a_letter(src):
    # the invariant the bug violated: no `\mu` immediately followed by a letter
    out = pp.fix_mu_in_math(src)
    assert not re.search(r"\\mu[A-Za-z]", out), out


# ---------------------------------------------------------------------------
# 5. pipeline end-to-end (postprocess.main, default config)
# ---------------------------------------------------------------------------

def test_mu_pipeline_end_to_end(tmp_path):
    pp._apply_config(None)                      # default config (fuzzutil pattern)
    inp, outp = tmp_path / "in.md", tmp_path / "out.md"
    inp.write_text("# T\n\nThe cell is $5 " + MU + "m$ wide.\n\n"
                   "Prose 5 " + MU + "m stays.\n\n```\n$" + MU + "m$\n```\n",
                   encoding="utf-8")
    pp.main(str(inp), str(outp), "mu")
    out = outp.read_text(encoding="utf-8")
    assert r"$5 \mu m$" in out
    assert r"\mum" not in out
    assert "Prose 5 " + MU + "m stays." in out        # prose untouched
    assert "```\n$" + MU + "m$\n```" in out          # fence untouched


# ---------------------------------------------------------------------------
# 6. KaTeX oracle: the glued form throws, the guarded form renders
# ---------------------------------------------------------------------------

_KATEX_RT = None


def _katex_verdicts(spans, bundle):
    """One persistent dukpy interpreter (fuzzutil pattern): the guarded shapes
    (`\\muΩ`) make KaTeX emit console.warn chatter ('No character metrics'),
    which is the render-neutral fallback, not a throw — silence it the same
    way the fuzz harness does."""
    global _KATEX_RT
    if _KATEX_RT is None:
        _KATEX_RT = dukpy.JSInterpreter()
        _KATEX_RT.evaljs(bundle.read_text(encoding="utf-8"))
        # the trailing `0;` matters: dukpy cannot marshal a function back
        _KATEX_RT.evaljs("console.warn = function() {}; 0;")
    js = ("\nvar spans = " + json.dumps(spans) + """;
var out = [];
for (var k = 0; k < spans.length; k++) {
  try { katex.renderToString(spans[k], {throwOnError: true, strict: "ignore"});
        out.push("OK"); }
  catch (e) { out.push("THROW"); }
}
JSON.stringify(out);""")
    return json.loads(_KATEX_RT.evaljs(js))


@pytest.mark.skipif(not HAS_DUKPY, reason="dukpy not installed")
@pytest.mark.skipif(not KATEX_JS.exists(), reason="vendored KaTeX missing")
def test_mu_katex_glued_throws_guarded_renders():
    """Pin the mechanism: `5 \\mum` is an undefined control sequence (throw),
    `5 \\mu m` renders. Without this the guard would be cargo cult."""
    assert _katex_verdicts([r"5 \mum", r"5 \mu m", r"\mu", r"\mu 5",
                            r"2\mu", r"\mu\u03a9"], KATEX_JS) == \
        ["THROW", "OK", "OK", "OK", "OK", "OK"]


@pytest.mark.skipif(not HAS_DUKPY, reason="dukpy not installed")
@pytest.mark.skipif(not KATEX_JS.exists(), reason="vendored KaTeX missing")
def test_mu_katex_no_output_span_throws():
    """Every span this pass emits on its documented shapes parses in KaTeX
    0.16.25 (the U3 0-throw policy)."""
    spans = []
    for src in SHAPES:
        for m in re.finditer(r"\$([^$\n]*)\$", pp.fix_mu_in_math(src)):
            if m.group(1):
                spans.append(m.group(1))
    assert spans
    assert _katex_verdicts(spans, KATEX_JS) == ["OK"] * len(spans)


# ---------------------------------------------------------------------------
# 7. audit residual: ligature fusion (documented, deliberately NOT fixed)
# ---------------------------------------------------------------------------

def test_mu_ligature_fusion_is_documented_residual():
    """BUG-MU-1 guard-class audit finding: the F-I1 ligature chars
    (U+FB00-FB06) expand to ASCII letters in `fix_ligatures`, which runs AFTER
    `fix_mu_in_math`, so a ligature directly after µ still fuses:
    `$5 µﬁ$` -> `$5 \\mufi$`. NOT fixed, because it is unreachable from a
    docx source and is not a µ-rule property: Word's rlig substitution does
    not apply to OMML math runs (raw-pandoc probe over the 49-doc corpus:
    79 ligature sites, 0 inside a math span, 0 directly after a `\\macro`
    tail), and the identical hole exists for the already-guarded WL-D13 and
    Y4 sites (`\\text{∀}ﬁ`, `|ﬁ`), i.e. closing it means changing
    fix_ligatures — a second, unrelated pass. Pinned so any change is loud.
    See .work/2026-11-30_mu_fix.md."""
    assert pp.fix_mu_in_math("$5 \u00b5\ufb01$") == "$5 \\mu\ufb01$"
    assert pp.fix_ligatures("$5 \\mu\ufb01$") == "$5 \\mufi$"
