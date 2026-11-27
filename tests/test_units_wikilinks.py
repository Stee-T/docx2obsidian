"""(c) WL-F1 battery — links_to_wikilinks resolution simulation on a mini
markdown document (duplicate headings + parent/child structure).

Shapes asserted: `[[#Exact]]` (alias omitted ONLY on exact text==heading
equality), `[[#Parent#Child|alias]]` disambiguation path for duplicate
heading names, the nested-link guard (`[outer [inner](#x)](#x)` left as
markdown), escaped-bracket link text kept as markdown inside the alias,
dangling/empty links untouched, code spans skipped.
"""

import pytest

import postprocess as pp

pytestmark = pytest.mark.unit

MINI = """# Alpha

Text [Alpha](#alpha) exact.

Text [alpha](#alpha) case-diff.

Text [Alias](#alpha) aliased.

# Parent One

## Setup

Text [go](#setup).

# Parent Two

## Setup

Text [other setup](#setup-1).

[entry [Alpha](#alpha)](#alpha) nested.

\\[[Alpha](#alpha)\\] wrapped-brackets.

[missing](#nope) dangling.

[](#alpha) empty-text.

`code [Alpha](#alpha)` in code.
"""


@pytest.fixture(scope="module")
def wl():
    return pp.links_to_wikilinks(MINI, outdir=None, selfname="mini").split("\n")


def _line(wl, needle):
    hits = [ln for ln in wl if needle in ln]
    assert hits, "no line containing %r" % needle
    return hits[0]


def test_exact_match_drops_alias(wl):
    assert _line(wl, "exact.") == "Text [[#Alpha]] exact."


def test_case_difference_keeps_alias(wl):
    assert _line(wl, "case-diff.") == "Text [[#Alpha|alpha]] case-diff."


def test_different_text_keeps_alias(wl):
    assert _line(wl, "aliased.") == "Text [[#Alpha|Alias]] aliased."


def test_unique_child_plain(wl):
    # first `Setup` is the unambiguous hit -> no parent path needed
    assert _line(wl, "go]].") == "Text [[#Setup|go]]."


def test_duplicate_heading_gets_parent_path_and_alias(wl):
    # second duplicate (`#setup-1`) is disambiguated with the parent chain;
    # multi-part paths always keep an alias (Obsidian would show the path)
    assert _line(wl, "other setup]].") == \
        "Text [[#Parent Two#Setup|other setup]]."


def test_nested_link_guard(wl):
    # `[outer [inner](#dest)](#dest)` — the inner link is the TEXT of an
    # outer markdown link; converting would nest `[[[#` — left as markdown
    assert _line(wl, "nested.") == "[entry [Alpha](#alpha)](#alpha) nested."


def test_escaped_bracket_text_kept_as_markdown_in_alias(wl):
    # `\[[text](#dest)\]`: brackets absorbed into the alias, escaped form
    # preserved (no `[[[#` triple can appear in the output)
    assert _line(wl, "wrapped-brackets.") == "[[#Alpha|\\[Alpha\\]]] wrapped-brackets."


def test_dangling_and_empty_left_untouched(wl):
    assert _line(wl, "dangling.") == "[missing](#nope) dangling."
    assert _line(wl, "empty-text.") == "[](#alpha) empty-text."


def test_code_span_skipped(wl):
    assert _line(wl, "in code.") == "`code [Alpha](#alpha)` in code."


def test_wl_idempotent(wl):
    joined = "\n".join(wl)
    assert pp.links_to_wikilinks(joined, outdir=None, selfname="mini") == joined
