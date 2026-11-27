"""(c) F-S2 battery — footnote-reference guard of fix_sub_sup (7 cases,
ported from the wave-2 fix log; fixture evidence: footnote_with_math).

fix_sub_sup converts pandoc's Word vertAlign markers `^x^`/`~x~` to
<sup>/<sub>, but a `^` directly after `[` is a footnote reference opener,
never a superscript. Math spans and escaped-dollar literals are masked.
"""

import pytest

import postprocess as pp

pytestmark = pytest.mark.unit

CASES = [
    # 1: the shipped defect shape — two refs must NOT pair into a sup span
    ("Claim[^1] restated[^2].", "Claim[^1] restated[^2]."),
    # 2: plain superscript still converts
    ("x^2^", "x<sup>2</sup>"),
    # 3: plain subscript still converts (no ref guard needed on ~)
    ("H~2~O", "H<sub>2</sub>O"),
    # 4: ref kept + adjacent sup converted
    ("a[^1] b^2^ c", "a[^1] b<sup>2</sup> c"),
    # 5: back-to-back refs untouched
    ("[^1][^2]", "[^1][^2]"),
    # 6: backslash-escaped dollars / math span content unchanged
    ("$a^b$ and \\$x^2\\$", "$a^b$ and \\$x^2\\$"),
    # 7: ~~ collision + whitespace-junk `~ ~` untouched
    ("~~strike~~ and ~ ~ junk", "~~strike~~ and ~ ~ junk"),
]


@pytest.mark.parametrize("inp,expected", CASES,
                         ids=range(1, len(CASES) + 1))
def test_f_s2_fix_sub_sup(inp, expected):
    assert pp.fix_sub_sup(inp) == expected


def test_f_s2_idempotent():
    for _inp, out in CASES:
        assert pp.fix_sub_sup(out) == out
