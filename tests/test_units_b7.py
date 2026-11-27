"""(B7) artifact-fix battery: A5 OMML bracket macros + NFC final normalization.

Two shipped passes, both proven render-neutral before wiring (dukpy + vendored
KaTeX 0.16.25, evidence .work/2026-11-29_B7_artifact_fixes.md):

1. `normalize_omml_brackets` (A5): pandoc's OMML writer emits Word's stretchy
   brackets as `\\left\\lbrack … \\right\\rbrack` (and the brace pair
   `\\left\\lbrace … \\right\\rbrace`); the vault wants the ASCII forms
   `\\left[ … \\right]` / `\\left\\{ … \\right\\}` (grep-ability). KaTeX
   renders the pair byte-identically (22 probe shapes). Bare `\\lbrack`
   (non-stretchy) is NOT touched — spec ruling.

2. `normalize_nfc` (NFC): Word autocorrect leaves U+2126 OHM SIGN (41 corpus
   sites, 6 docs) and one decomposed `Y`+U+0302 in prose; the final md is
   normalized to Unicode NFC. Proven: on the final corpus md the diff is
   exactly those 42 characters — no markdown-syntax interaction.

3. A10 (`\\text{rnn\\_cell}` -> `\\text{rnn_cell}`) is REFUTED and NOT shipped:
   the premise "KaTeX renders both as `_`" is false — the unescaped form
   THROWS in 0.16.25 AND 0.19.1 (probe pinned below). Shipping it would turn
   107 correctly-rendering sites into red error widgets, violating the U3
   0-throw policy. The regression tests here pin that no shipped pass
   unescapes `\\_` inside `\\text{}`.
"""

import json

import pytest

import postprocess as pp
from conftest import KATEX_JS

pytestmark = pytest.mark.unit

HAS_DUKPY = True
try:
    import dukpy
except ImportError:  # pragma: no cover
    HAS_DUKPY = False


# ---------------------------------------------------------------------------
# 1. A5 — normalize_omml_brackets
# ---------------------------------------------------------------------------

def test_a5_lbrack_pair_inline():
    assert (pp.normalize_omml_brackets(r"$\left\lbrack \frac{a}{b} \right\rbrack_{1}$")
            == r"$\left[ \frac{a}{b} \right]_{1}$")


def test_a5_lbrace_pair_display():
    assert (pp.normalize_omml_brackets(r"$$\left\lbrace x\right\rbrace$$")
            == "$$\\left\\{ x\\right\\}$$")


def test_a5_multiline_display_block():
    src = "$$\n\\left\\lbrack b_{m} \\right\\rbrack_{m = 1}^{N}\n$$\n"
    want = "$$\n\\left[ b_{m} \\right]_{m = 1}^{N}\n$$\n"
    assert pp.normalize_omml_brackets(src) == want


def test_a5_bare_lbrack_untouched():
    # non-stretchy `\\lbrack 1,0\\rbrack` (10k+ corpus sites): spec says leave.
    src = r"$\mathfrak{M} = \left\{ \lbrack 1,0\rbrack,\lbrack 0,1\rbrack \right\}$"
    assert pp.normalize_omml_brackets(src) == src


def test_a5_rowbreak_macro_converts():
    # `\\` + `\left\lbrack` is a LaTeX row break before a genuine macro, not
    # an escaped literal — the documented no-lookbehind decision.
    src = r"$$\begin{matrix} a \\ \left\lbrack x\right\rbrack \end{matrix}$$"
    want = r"$$\begin{matrix} a \\ \left[ x\right] \end{matrix}$$"
    assert pp.normalize_omml_brackets(src) == want


def test_a5_inline_code_skipped():
    src = "see `$\\left\\lbrack x\\right\\rbrack$` in code\n"
    assert pp.normalize_omml_brackets(src) == src


def test_a5_fence_skipped():
    src = "```\n\\left\\lbrack x\\right\\rbrack\n```\n"
    assert pp.normalize_omml_brackets(src) == src


def test_a5_prose_untouched():
    # math-scoped walk: a literal outside `$…$` is never reached (0 corpus
    # sites today; future-proof guard).
    src = "the macro \\left\\lbrack is documented here\n"
    assert pp.normalize_omml_brackets(src) == src


def test_a5_idempotent_twice():
    src = r"$\left\lbrack x\right\rbrack$ and $$\left\lbrace y\right\rbrace$$"
    once = pp.normalize_omml_brackets(src)
    assert pp.normalize_omml_brackets(once) == once


def test_a5_unpaired_dollar_safe():
    # a `$` with no closer: the walk emits the tail verbatim, no crash.
    src = r"$\left\lbrack unterminated"
    assert pp.normalize_omml_brackets(src) == src


# ---------------------------------------------------------------------------
# 2. NFC — normalize_nfc
# ---------------------------------------------------------------------------

def test_nfc_ohm_sign():
    assert pp.normalize_nfc("resistor 5\u2126") == "resistor 5\u03a9"


def test_nfc_decomposed_combining():
    assert pp.normalize_nfc("Y\u0302") == "\u0176"


def test_nfc_already_nfc_untouched():
    # ASCII + precomposed + pipeline sentinel shapes: all NFC-stable.
    src = ("text \u00e4\u00f6\u00fc \u00a7\u00a7HL\u00a7\u00a7 ==x== "
           "ZZZPSEUDOBEGINZZZ \u03a9 \u2192\n")
    assert pp.normalize_nfc(src) == src


def test_nfc_idempotent_twice():
    src = "5\u2126 and Y\u0302 and \u00e9"
    once = pp.normalize_nfc(src)
    assert pp.normalize_nfc(once) == once


def test_nfc_math_macro_untouched():
    # `\\Omega` is ASCII; a precomposed Ω inside math is already NFC.
    src = "$\\Omega$ and $\u03a9$ stable"
    assert pp.normalize_nfc(src) == src


# ---------------------------------------------------------------------------
# 3. A10 — REFUTED: no shipped pass may unescape `\_` inside `\text{}`
# ---------------------------------------------------------------------------

def test_a5_text_brace_escapes_survive():
    # `\text{…\{…\}…}` (load-bearing brace escapes inside \text) is untouched
    # by both shipped passes (no A10-style unescaping anywhere).
    src = r"$f\text{x\{y\}\_z}\left\lbrack a\right\rbrack$"
    want = r"$f\text{x\{y\}\_z}\left[ a\right]$"
    assert pp.normalize_omml_brackets(src) == want
    assert pp.normalize_nfc(want) == want


def test_a10_text_underscore_survives_shipped_passes():
    # guard against a future A10 re-introduction: both B7 passes must leave
    # the escaped form byte-identical.
    src = r"$\text{rnn\_cell} \left\lbrack x\right\rbrack$ 5" + "\u2126"
    want = r"$\text{rnn\_cell} \left[ x\right]$ 5" + "\u03a9"
    assert pp.normalize_nfc(pp.normalize_omml_brackets(src)) == want


@pytest.mark.skipif(not HAS_DUKPY, reason="dukpy not installed")
@pytest.mark.skipif(not KATEX_JS.exists(), reason="vendored KaTeX missing")
def test_a10_premise_refuted_katex():
    """`\\text{rnn\\_cell}` renders; `\\text{rnn_cell}` THROWS (0.16.25 and
    0.19.1 alike) — the A10 premise 'KaTeX renders both as _' is false, so
    the unescape must never ship. Pin the oracle verdict."""
    spans = [r"\text{rnn\_cell}", r"\text{rnn_cell}"]
    js = (KATEX_JS.read_text(encoding="utf-8")
          + "\nvar spans = " + json.dumps(spans) + """;
var out = [];
for (var k = 0; k < spans.length; k++) {
  try { katex.renderToString(spans[k], {throwOnError: true, strict: "ignore"});
        out.push("OK"); }
  catch (e) { out.push("THROW"); }
}
JSON.stringify(out);""")
    assert json.loads(dukpy.evaljs(js)) == ["OK", "THROW"]
