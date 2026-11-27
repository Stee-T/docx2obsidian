"""(c) T2 battery — escape_literal_highlights (10 pairs, content-only).

Pass contract (docstring): at this point in main() the pipeline's cyan
markers are the §§HL§§ sentinel (restored AFTER this pass), so every `={2,}`
run the pass sees is AUTHOR text and becomes `=` + `\\=` x (k-1). Protected:
fences, inline code, inline/display math, wikilink/embed interiors and
markdown link destinations. The grid-border skip belongs to
remove_empty_delims (the `+====+` form never reaches T2 — tables_to_pipe ran
much earlier), tested here as the documented companion guard.
"""

import pytest

import postprocess as pp

HL = pp.HL
pytestmark = pytest.mark.unit

PAIRS = [
    # 1: heading context (corpus shape)
    ("### Is vs. ==", "### Is vs. =\\="),
    # 2: version pin in prose (corpus shape)
    ("numpy==1.19.3 is nice", "numpy=\\=1.19.3 is nice"),
    # 3: code-looking prose (corpus shape)
    ("If(2==true)", "If(2=\\=true)"),
    # 4: sentinel-free contract: pipeline markers are §§HL§§ here, so a
    #    sentinel-wrapped span survives and only the author-literal `==`
    #    (the "(add ==version" half) is escaped
    (HL + "Install" + HL + " (add ==version",
     HL + "Install" + HL + " (add =\\=version"),
    # 5: inline math protected (both a plain span and one containing ==)
    ("$n_k$ and $a==b$", "$n_k$ and $a==b$"),
    # 6: inline code and fenced code protected
    ("`x==y` code", "`x==y` code"),
    ("```\nnumpy==1.19\n```", "```\nnumpy==1.19\n```"),
    # 7: longer runs: k `=` -> `=` + (k-1) x `\\=`
    ("====", "=\\=\\=\\="),
    # 8: wikilink/embed interiors + markdown link destinations protected
    ("[[note==x]] and [[#H==]]", "[[note==x]] and [[#H==]]"),
    ("[text](dest==x)", "[text](dest==x)"),
    # 9: display math protected
    ("$$a==b$$", "$$a==b$$"),
]


@pytest.mark.parametrize("inp,expected", PAIRS,
                         ids=range(1, len(PAIRS) + 1))
def test_t2_escape(inp, expected):
    assert pp.escape_literal_highlights(inp) == expected


def test_t2_grid_border_companion_guard():
    # remove_empty_delims must NOT strip the `====` column separators of a
    # grid-table border line (CA-13) — the documented sibling of T2.
    assert pp.remove_empty_delims("+====+====+") == "+====+====+"


def test_t2_idempotence():
    for _inp, out in PAIRS:
        assert pp.escape_literal_highlights(out) == out
