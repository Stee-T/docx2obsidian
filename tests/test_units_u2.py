"""(U2) pandoc 3.14 adoption battery.

Two shipped-rule changes, both invisible under pandoc 3.11 (gate 2 proves
byte-identity on the corpus):

1. ST-4 `escape_literal_enumerations` (U1 class I): the item regex now also
   matches ALREADY-ESCAPED markers (`1\\)`, `0\\.`). pandoc 3.12.1+ escapes
   literal list markers after hard breaks itself; the escaped siblings must
   count as block members or the non-sequential jump disappears and ST-4
   stops firing (5 corpus sites would render as a renumbering live list).
   The rewrite is idempotent: an escaped member is re-emitted unchanged.

2. WL-F1 titled-dest hardening (U1 class M, future-proof):
   `[t](#dest "title")` — pandoc 3.12+ reads Word ScreenTips as link
   titles. `fix_internal_links` resolves the BARE dest and strips the title
   on rewrite (the old F-F1 whitespace-cut path stranded ` "title")` as text
   on `#_dest "title"`); unresolvable titled links stay clean markdown.
   `links_to_wikilinks` never partial-converts a titled link (its INT/XDOC
   dest classes reject whitespace).
"""

import pytest

import postprocess as pp

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# 1. ST-4 escaped-sibling membership
# ---------------------------------------------------------------------------

# 3.14 raw shape (U1 class I, Analysis - Infinitesimal Calculus): the
# indented sibling is writer-escaped; the promoted run 1) 2) 3) is not.
S14 = "1)  Analytisch\\\n2)  Fall\\\n3)  Für \\\n    0\\) x\n    1.B) no\n"
# 3.11 raw shape: same block, nothing escaped yet.
S11 = "1)  Analytisch\\\n2)  Fall\\\n3)  Für \\\n    0) x\n    1.B) no\n"
EXPECTED = "1\\)  Analytisch\\\n2\\)  Fall\\\n3\\)  Für \\\n    0\\) x\n    1.B) no\n"


def test_st4_escaped_sibling_joins_block():
    # the class-I regression: without escaped-sibling membership the block
    # shrinks to the sequential 1) 2) 3) and nothing is escaped
    assert pp.escape_literal_enumerations(S14) == EXPECTED


def test_st4_unescaped_shape_unchanged():
    # 3.11 shape: identical result (the extended alternative matches nothing
    # here) — the invisibility contract in miniature
    assert pp.escape_literal_enumerations(S11) == EXPECTED


def test_st4_idempotent():
    once = pp.escape_literal_enumerations(S14)
    assert pp.escape_literal_enumerations(once) == once


def test_st4_no_double_escape():
    # an escaped member is re-emitted unchanged (no `0\\)`)
    out = pp.escape_literal_enumerations("3)  a\\\n    0\\) b\n")
    assert "    0\\) b" in out
    assert "\\\\" not in out.split("    ")[1].split(" b")[0]


def test_st4_sequential_escaped_block_untouched():
    src = "1\\. a\\\n2\\. b\n"
    assert pp.escape_literal_enumerations(src) == src


def test_st4_no_hardbreak_untouched():
    # non-sequential escaped siblings but no hard break -> real list, leave
    src = "1)  a\n2)  b\n    0\\) c\n"
    assert pp.escape_literal_enumerations(src) == src


def test_st4_fence_guard_with_escaped_markers():
    src = "```\n1)  a\\\n0\\) b\n```\n"
    assert pp.escape_literal_enumerations(src) == src


def test_wlc9_still_unifies_after_st4():
    # WL-C9 audit: its item regex already matched escaped markers
    # (`(\\d+)(\\\\?)([.)])`) — no blind spot, no extension needed. A block
    # whose run is only partly escaped (blank-line separated, as in the
    # class-I corpus site) is unified by WL-C9 after ST-4 escaped the
    # non-sequential tail.
    mixed = "1.  a\n2\\. b\n"
    assert pp.unify_enumeration_escapes(mixed) == "1\\.  a\n2\\. b\n"
    seq = "1)  Analytisch\\\n2)  Fall\\\n"
    tail = "3\\)  Für \\\n    0\\) x\n"
    out = pp.unify_enumeration_escapes(seq + tail)
    assert out.startswith("1\\)  Analytisch\\\n2\\)  Fall\\\n")


# ---------------------------------------------------------------------------
# 2. WL-F1 titled destinations
# ---------------------------------------------------------------------------

TITLED = ('# Setup\n\nSee [go](#_Setup "tip").\n\n'
          '# Alpha\n\n[Alpha](#alpha "t2") plain.\n')


def test_fil_titled_dangling_resolves_title_stripped():
    out = pp.fix_internal_links(TITLED)
    # resolved to the heading slug, title stripped on rewrite — no stranded
    # ` "tip")` text after the link
    assert '[go](#setup) .' in out or '[go](#setup)' in out
    assert '"tip"' not in out


def test_fil_titled_slug_resolves_title_stripped():
    out = pp.fix_internal_links(TITLED)
    assert '[Alpha](#alpha) plain.' in out
    assert '"t2"' not in out


def test_wl_titled_left_as_markdown():
    # links_to_wikilinks must NOT convert-with-corruption: titled internal
    # links stay clean markdown (wikilinks have no title slot)
    out = pp.links_to_wikilinks(TITLED, outdir=None, selfname="x")
    assert '[Alpha](#alpha "t2")' in out
    assert "[[#" not in out


def test_fil_runaway_paren_cut_unchanged():
    # F-F1 regression guard: a `#_Name (suffix) tail` runaway dest is still
    # whitespace-cut (the paren title form is deliberately not titled-matched)
    out = pp.fix_internal_links("# Note\n\n[t](#_Note (1) x) tail\n")
    assert out == "# Note\n\n[t](#note) (1) x) tail\n"


def test_fil_external_titled_untouched():
    src = '# H\n\n[Adept](https://en.wikipedia.org/wiki/Adept_(C%2B%2B_library) "Adept (C++ library)") x\n'
    assert pp.fix_internal_links(src) == src
