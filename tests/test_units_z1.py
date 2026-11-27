"""(c) Z1 battery — math-adjacent superscript (25 cases, ported from the Z1
fix log's unit battery).

Z1-A fix_trapped_emphasis: an emphasis marker (HL sentinel, literal ==, **,
~~) trapped inside a `^…^`/`~…~` span is moved outside (length-preserving).
Z1-B merge_math_adjacent_sup: `$X$^th^` -> `$X^{\\text{th}}$` for the ordinal
family only; right-side adjacency, math-like content, caret-in-math, empty
bases, pipe rows and footnote refs are guarded. Pipeline order: Z1-B runs
BEFORE remove_ordinal_superscripts (#58), otherwise the ordinal rule eats
`^th^` first and the merge becomes impossible.
"""

import pytest

import postprocess as pp

HL = pp.HL
pytestmark = pytest.mark.unit

# ---------------------------------------------------------------------------
# Z1-B: merge_math_adjacent_sup
# ---------------------------------------------------------------------------

MERGE_CASES = [
    # 1: user shape 1 (corpus report)
    (r"$\mathbf{r}$^th^", r"$\mathbf{r}^{\text{th}}$"),
    # 2: canonical shape
    ("$X$^th^", r"$X^{\text{th}}$"),
    # 3: left adjacency merges, following span untouched
    ("$a$^th^$b$", r"$a^{\text{th}}$$b$"),
    # 4: right-side adjacency is NOT merged (would inject into next span)
    ("^th^$X$", "^th^$X$"),
    # 5: adjacent-inline `$A$$B$` boundary: second span merges
    ("$A$$B$^th^", r"$A$$B^{\text{th}}$"),
    # 6: already-merged form is a no-op
    (r"$X^{\text{th}}$", r"$X^{\text{th}}$"),
    # 7: caret-in-math guard: real `^` inside the math -> no merge
    ("$a^b$^th^", "$a^b$^th^"),
    # 8: non-family content must NOT merge (would upright-italicise a token)
    ("$e$^ix^", "$e$^ix^"),
    # 9: empty-math base -> no merge
    ("$ $^th^", "$ $^th^"),
    # 10: pipe-table rows are never rewritten (F-T1 policy)
    ("| $X$^th^ | y |", "| $X$^th^ | y |"),
    # 11: footnote refs coexist with the merge
    ("Claim[^1] $a$^th^", r"Claim[^1] $a^{\text{th}}$"),
    # 12: digit sup is not the ordinal family
    ("$x$^1^", "$x$^1^"),
    # 13: two merges on one line
    ("$x$^st^ $y$^nd^", r"$x^{\text{st}}$ $y^{\text{nd}}$"),
]


@pytest.mark.parametrize("inp,expected", MERGE_CASES,
                         ids=range(1, len(MERGE_CASES) + 1))
def test_z1b_merge(inp, expected):
    assert pp.merge_math_adjacent_sup(inp) == expected


# ---------------------------------------------------------------------------
# Z1-A: fix_trapped_emphasis
# ---------------------------------------------------------------------------

TRAP_CASES = [
    # 14: sentinel opener trapped (shipped corpus defect)
    ("^" + HL + "th^", HL + "^th^"),
    # 15: sentinel closer trapped
    ("^th" + HL + "^", "^th^" + HL),
    # 16: user shape 2 — literal == opener (sentinel already restored)
    ("^==th^", "==^th^"),
    # 17: literal == closer
    ("^th==^", "^th^=="),
    # 18: fully-wrapped bold
    ("^**th**^", "**^th^**"),
    # 19: fully-wrapped strikethrough
    ("^~~th~~^", "~~^th^~~"),
    # 20: sub mirror — sentinel opener
    ("~" + HL + "2~", HL + "~2~"),
    # 21: sub mirror — fully-wrapped bold
    ("~**2**~", "**~2~**"),
    # 22: inline math is masked (never a trapped-sup site)
    ("$a^==b$", "$a^==b$"),
]


@pytest.mark.parametrize("inp,expected", TRAP_CASES,
                         ids=range(14, 14 + len(TRAP_CASES)))
def test_z1a_trapped(inp, expected):
    assert pp.fix_trapped_emphasis(inp) == expected


# ---------------------------------------------------------------------------
# cross-rule interactions
# ---------------------------------------------------------------------------

def test_z1_digit_ordinal_untouched_by_merge():
    # 23: `1^st^` is the #58 route, not a math-adjacent merge
    assert pp.merge_math_adjacent_sup("1^st^ place") == "1^st^ place"
    assert pp.remove_ordinal_superscripts("1^st^ place") == "1st place"
    assert pp.remove_ordinal_superscripts("1^ste^") == "1ste"   # German family


def test_z1_pipeline_order_interaction():
    # 24: merge BEFORE the ordinal rule keeps the merge possible; the wrong
    # order (ordinal first) destroys the `$X$^th^` shape irreversibly.
    md = r"$\mathbf{r}$^th^ 1^st^"
    right = pp.remove_ordinal_superscripts(pp.merge_math_adjacent_sup(md))
    assert right == r"$\mathbf{r}^{\text{th}}$ 1st"
    wrong = pp.merge_math_adjacent_sup(pp.remove_ordinal_superscripts(md))
    assert wrong == r"$\mathbf{r}$th 1st"          # merge lost — order matters


def test_z1_trapped_then_merge_then_subsup():
    # 25: full Z1 chain on the shipped defect shape: trapped sentinel freed,
    # the freed `^th^` then converts normally (F-S1 route), highlight kept.
    md = r"$X$^" + HL + r"th^"
    s = pp.fix_trapped_emphasis(md)
    assert s == r"$X$" + HL + "^th^"
    s = pp.merge_math_adjacent_sup(s)              # no longer adjacent: no-op
    assert s == r"$X$" + HL + "^th^"
    s = pp.fix_sub_sup(s)
    assert s == r"$X$" + HL + "<sup>th</sup>"


def test_z1_idempotence_double_apply():
    for inp, _ in MERGE_CASES:
        once = pp.merge_math_adjacent_sup(inp)
        assert pp.merge_math_adjacent_sup(once) == once
    for inp, _ in TRAP_CASES:
        once = pp.fix_trapped_emphasis(inp)
        assert pp.fix_trapped_emphasis(once) == once
