"""B2 fuzz 3/3 — adversarial markdown soup through postprocess.

Generators: random emphasis runs (`*` `**` `***` `~~` `==` `__` and the
§§HL§§ sentinel adjacent to words), escaped brackets `\\[ \\] \\( \\)`,
link/wikilink shapes (`[t](#x)`, `[[#H|a]]`, nested `[[a[b]c]]`, titled
links, empty-text links), Word bookmark junk (`{#_Toc999 .anchor}`,
`[]{#_GoBack .anchor}`, `{.underline}` / `{.mark}` / `{dir="rtl"}` spans),
HTML comments (`<!-- -->`, `` `<!-- -->`{=html} ``), hard-break `\\` and
two-space lines, empty list markers (`- `, `1. `, thematic `- - -`),
ordinals/super/subscripts (`1^st^`, `x^2^`, `H~2~O`, `~{a}`), nbsp glue and
```python fences (kept code-classified via a `x = 1` signal line so the
fence-count invariant is strict; unfence_mono_prose only removes
PROSE-classified fences — a designed transform, not corruption).

Per-case invariants:
  * no crash, no traceback, determinism (same input twice -> same bytes)
  * $-parity: contract-clean input stays clean (same gate as test_fuzz_math)
  * fence count preserved (```-lines in == out)
  * idempotence under the established §§HL§§ re-sentinel md->md contract
    (tests/test_properties._resentinelize — same contract as
    test_md_to_md_idempotence)

Marker: fuzz. derandomize=True -> reproducible (gate 2).
"""

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st

import fuzzutil as fz

pytestmark = pytest.mark.fuzz

FUZZ_SETTINGS = settings(derandomize=True, deadline=None, max_examples=150,
                         suppress_health_check=[HealthCheck.too_slow])

# ---------------------------------------------------------------------------
# block strategies
# ---------------------------------------------------------------------------

EMPH_MARKS = st.sampled_from(["*", "**", "***", "~~", "==", "__", "_",
                              "\u00a7\u00a7HL\u00a7\u00a7"])
WORDS = st.sampled_from(["alpha", "beta", "gam", "x", "text", "a", "word",
                         "end.", "mid", "$x$", "$y^2$", "50%", "e.g."])


@st.composite
def emphasis_soup(draw):
    toks = []
    for _ in range(draw(st.integers(2, 8))):
        toks.append(draw(st.one_of(EMPH_MARKS, WORDS)))
    return " ".join(toks)


LINK_SHAPES = st.sampled_from([
    "[t](#x)", "[see #_Toc123](#_Toc123)", "[[#H|a]]", "[[Note|t]]",
    "[[a[b]c]]", "[text](url \"title\")", "[](#_Toc9)", "[x](y) z",
    "[[target|display]]", "[a](b \"c\") [d](e)", "[\\[esc\\]](#x)",
    "[[#Heading with space|alias]]",
])

BOOKMARK_JUNK = st.sampled_from([
    "text{#_Toc999 .anchor}more", "[]{#_GoBack .anchor}", "[x]{.underline}",
    "[y]{.mark}", "[z]{dir=\"rtl\"}", "[w]{custom-style=\"P\"}",
    "<a id=\"_Toc7\"></a>head", "[q](#_Toc1 \"t\")",
])

HTML_JUNK = st.sampled_from([
    "<!-- -->", "<!-- c -->", "`<!-- -->`{=html}", "<div></div>",
    "a<!-- x -->b", "<span>{=html}</span>",
])

BREAK_SHAPES = st.sampled_from([
    "line one\\\nline two", "a  \nb", "solo\\\n\\\nnext", "tail\\",
    "em *break*\\\ncont",
])

LIST_JUNK = st.sampled_from([
    "- \n- item", "* item\n*", "1. \n2. two", "- - -", "- ", "* a\n+ b\n- c",
    "1. one\n2.", "- **bold**\n-",
])

ORDINAL_SHAPES = st.sampled_from([
    "1^st^ 2^nd^", "x^2^", "H~2~O", "~{a} ^{b}", "5^{th}", "3^rd^ wave",
    "a^b^c", "~~sub~~ ^sup^",
])

MISC_SHAPES = st.sampled_from([
    "a\u00a0b *c*", "nbsp\u00a0==x==", "trailing spaces   ",
    "#Heading#tail", "a\\*b\\*c", "\\[\\{x\\}\\]", "==", "§§",
    "## Head *em* ==", "> quote *em", "> [!note]\n> body $x$",
])


@st.composite
def md_block(draw):
    kind = draw(st.integers(1, 9))
    if kind == 1:
        return draw(emphasis_soup())
    if kind == 2:
        return draw(LINK_SHAPES)
    if kind == 3:
        return draw(BOOKMARK_JUNK)
    if kind == 4:
        return draw(HTML_JUNK)
    if kind == 5:
        return draw(BREAK_SHAPES)
    if kind == 6:
        return draw(LIST_JUNK)
    if kind == 7:
        return draw(ORDINAL_SHAPES)
    if kind == 8:
        return draw(MISC_SHAPES)
    # fenced code block: the `x = 1` line keeps it CODE-classified for
    # unfence_mono_prose (T4 discriminator), so the fence must survive
    junk = draw(st.one_of(WORDS, st.sampled_from(["[t](#x)", "1^st^",
                                                  "<!-- c -->", "a\u00a0b"])))
    return "```python\nx = 1\n%s\n```" % junk


@st.composite
def md_doc(draw):
    blocks = [draw(md_block()) for _ in range(draw(st.integers(1, 4)))]
    return "\n\n".join(blocks) + "\n"


def _fence_count(md):
    return sum(1 for ln in md.split("\n") if ln.lstrip().startswith("```"))


# ---------------------------------------------------------------------------
# invariants
# ---------------------------------------------------------------------------

@FUZZ_SETTINGS
@given(md_doc())
def test_md_fuzz_no_crash_determinism(doc):
    out1, err = fz.postprocess_once(doc)
    assert "Traceback" not in err, err
    out2, _ = fz.postprocess_once(doc)
    assert out2 == out1


@FUZZ_SETTINGS
@given(md_doc())
def test_md_fuzz_parity(doc):
    if not fz.parity_clean_input(doc):
        return
    out1, _ = fz.postprocess_once(doc)
    problem = fz.parity_problems(out1)
    assert problem == "", \
        "parity broken\n--- in ---\n%s\n--- out ---\n%s" % (doc, out1)


@FUZZ_SETTINGS
@given(md_doc())
def test_md_fuzz_fence_count(doc):
    """Fences survive: unfence_mono_prose only removes PROSE-classified
    blocks and every generated fence carries a code-signal line."""
    out1, _ = fz.postprocess_once(doc)
    assert _fence_count(out1) == _fence_count(doc), (
        "fence count changed\n--- in ---\n%s\n--- out ---\n%s" % (doc, out1))


@FUZZ_SETTINGS
@given(md_doc())
def test_md_fuzz_idempotence(doc):
    """md->md re-feed under the §§HL§§ re-sentinel contract is a no-op —
    the established contract of test_properties.test_md_to_md_idempotence."""
    out1, _ = fz.postprocess_once(doc)
    out2, _ = fz.postprocess_once(fz.resentinelize(out1))
    assert out2 == out1, ("not idempotent\n--- in ---\n%s\n--- once ---\n%s\n"
                          "--- twice ---\n%s" % (doc, out1, out2))
