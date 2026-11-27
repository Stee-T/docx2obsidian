"""(e) PASS-LEVEL COVERAGE CONTRACT (U4) — the dependency-update safety net.

postprocess.main() is an ordered sequence of ~60 pure `md = fn(md)` passes.
Line coverage cannot tell whether a pass ever DID anything; this module can.
It AST-enumerates every pass call in main() (including the two gated inside
`if _CFG["behaviors"]...` blocks), monkeypatches change-counters onto the
pass functions, and runs:

  1. the raw pandoc md of all 26 fixtures (produced by tests/pipeline.py as
     subprocesses — the `runs` session fixture) through postprocess.main()
     in-process with the default config;
  2. synthetic docs through main() with synthetic configs: gated behaviours
     toggled BOTH ways, annotations.merge_starters ["A"], and generic
     links.manual_* maps (the corpus-specific maps are private by design);
  3. a per-pass TRIGGER battery: minimal synthetic inputs exercising each
     pass's documented shape (fix-log IDs in the comments) for every pass the
     fixture corpus never fires — the corpus covers only 8/60 passes because
     most shapes are private-corpus classes; these triggers close the gap.

A pass "fired" means it CHANGED the text (output != input) — being merely
called is trivial for unconditional passes and proves nothing.

The contract test (test_every_pass_exercised) fails with the uncovered-pass
list if any pass never fires; a dependency update (new pandoc, new python)
that stops a pass from ever seeing its input shape therefore fails HERE,
loudly, naming the pass. Passes genuinely unexercisable without private data
would be listed in DOCUMENTED_UNREACHABLE with a reason — currently empty.

Also (best-effort, same idea): preprocess main() rule functions are
enumerated and asserted CALLED (they mutate the XML tree; call-count is the
cheap contract — the change evidence is the golden/property tests).
"""

import ast
import functools
import json
import tempfile
from collections import Counter
from pathlib import Path

import pytest

import postprocess as pp
from conftest import FIXTURES_DIR, REPO

pytestmark = pytest.mark.passcov

HL = pp.HL          # §§HL§§ highlight sentinel (pipeline-internal)


# ---------------------------------------------------------------------------
# AST enumeration of the pass pipeline
# ---------------------------------------------------------------------------

def _passes_of(tree, main_name):
    """Every `md = fn(...)` call inside main() (walk descends into `if`
    bodies, so the gated passes are included), deduplicated in call order."""
    main = next(n for n in tree.body
                if isinstance(n, ast.FunctionDef) and n.name == main_name)
    names = []
    for n in ast.walk(main):
        if (isinstance(n, ast.Assign) and len(n.targets) == 1  # noqa: SIM102 - boolean spans 5 lines; dedup guard reads better nested
                and isinstance(n.targets[0], ast.Name)
                and n.targets[0].id == "md"
                and isinstance(n.value, ast.Call)
                and isinstance(n.value.func, ast.Name)):
            if n.value.func.id not in names:
                names.append(n.value.func.id)
    return names


PP_TREE = ast.parse((REPO / "postprocess.py").read_text(encoding="utf-8"))
PASSES = _passes_of(PP_TREE, "main")


def test_enumeration_sane():
    """The AST walk finds the whole pipeline and every name is a module-level
    function (guards the contract itself against main() being refactored)."""
    assert len(PASSES) >= 55, "pass enumeration regressed: %d" % len(PASSES)
    for p in PASSES:
        assert callable(getattr(pp, p, None)), p


# ---------------------------------------------------------------------------
# change-counters
# ---------------------------------------------------------------------------

class Counters:
    """Wraps every pass function in the postprocess module namespace; counts a
    firing when the returned text differs from the md argument."""

    def __init__(self):
        self.counts = Counter()
        self.evidence = {}
        self.label = "?"
        self._orig = {}

    def install(self):
        for name in PASSES:
            orig = getattr(pp, name)
            self._orig[name] = orig
            setattr(pp, name, self._wrap(name, orig))
        return self

    def uninstall(self):
        for name, fn in self._orig.items():
            setattr(pp, name, fn)

    def _wrap(self, name, orig):
        @functools.wraps(orig)
        def wrapper(md, *a, **kw):
            out = orig(md, *a, **kw)
            if isinstance(out, str) and out != md:
                self.counts[name] += 1
                self.evidence.setdefault(name, self.label)
            return out
        return wrapper


def _run_main(md, name, cfg_path=None):
    """postprocess.main() in-process on one md string (stage 3 contract)."""
    pp._apply_config(cfg_path)
    d = Path(tempfile.mkdtemp(prefix="passcov-"))
    inp, outp = d / "in.md", d / "out.md"
    inp.write_text(md, encoding="utf-8")
    pp.main(str(inp), str(outp), name)
    return outp.read_text(encoding="utf-8")


def _cfg(tmp, obj):
    p = Path(tmp) / "cfg.json"
    p.write_text(json.dumps(obj), encoding="utf-8")
    return str(p)


# ---------------------------------------------------------------------------
# synthetic docs for the config-gated runs (task spec: annotations merge_
# starters ["A"], generic links.manual_* entries, behaviors toggled both ways)
# ---------------------------------------------------------------------------

# R4-5/T4 prose shape (unfence) + F-C1 comment sentinels (restore_comments)
GATES_DOC = (
    "# Gate Doc\n\n"
    "``` python\n"
    "This is a plain sentence with several words here.\n"
    "```\n\n"
    "Body anchor ZZZCMT1ZZZ text.\n\n"
    "ZZZCMTDEF1ZZZReviewerZZZCMTSEPZZZComment body.\n"
)
GATES_OFF = {"behaviors": {"unfence_mono_prose": False,
                           "comments_as_footnotes": False}}

# R4-3 annotation shape (same ANN as test_config.py)
ANN_DOC = "Para text.\n\n" + r"\[*A: hello* $y$ *world*\]" + "\n"
ANN_CFG = {"annotations": {"merge_starters": ["A"]}}

# WL-C6/C7 manual cross-ref maps, generic synthetic entries (the corpus maps
# are private by design — D16). fix_internal_links branches: manual_link_
# targets (step-2 fallback), manual_dest_overrides (first), manual_unwrap_dests.
LINKS_DOC = (
    "# Alpha\n\n"
    "One [unrelated text](#_zz-target).\n\n"
    "Two [Zed](#_zz-ovr).\n\n"
    "Three [keep text](#_zz-unwrap).\n"
)
LINKS_CFG = {"links": {
    "manual_link_targets": {"_zz-target": "alpha"},
    "manual_unwrap_dests": ["_zz-unwrap"],
    "manual_dest_overrides": [["_zz-ovr", "zed", "alpha"]],
}}


# ---------------------------------------------------------------------------
# TRIGGER battery — minimal synthetic input per pass the fixture corpus never
# fires (pure function level: fn(md) must CHANGE md). Key = pass, value =
# (input md, config override or None). Comments carry the fix-log ID and the
# documented shape.
# ---------------------------------------------------------------------------

CHART_PAYLOAD = ("> [!missing] Diagramm „Titel“ — Daten:\n\n"
                 "| kategorie | wert |\n|---|---|\n| a | 1 |")
CHART_SENT = "ZZZCHART" + CHART_PAYLOAD.encode("utf-8").hex() + "ZZZ"

TRIGGERS = {
    # R4-4/T3: whole-line `<!-- -->` between two same-marker lists -> flip + strip
    "separate_merged_lists": ("- a\n\n<!-- -->\n\n- b\n", None),
    # BUG7a: inline empty comment inside a text line
    "strip_html_comments": ("before <!-- --> after\n", None),
    # BUG7b: empty inline ``{=html} code span
    "strip_empty_inline_html": ("x `` {=html} y\n", None),
    # empty ```{=html} block (whitespace-only body)
    "strip_empty_html_blocks": ("a\n\n```{=html}\n```\n\nb\n", None),
    # invisible-delimiter artifact: `\right.\$` escapes the closer
    "fix_math_close_artifact": (r"val $\left(x\right.\$ end\n", None),
    # Y3: empty 1x1 table -> two bare dash rules separated by a blank
    "drop_empty_table_rules": ("para\n\n----\n\n----\n\nmore\n", None),
    # F-A3: silent-empty OMML -> lone `$$$$` display line
    "drop_empty_display": ("para\n\n$$$$\n\nmore\n", None),
    # WL-B3: `\\` row break trapped inside a gathered group's closing brace
    "fix_gathered_rowbreaks": (
        "$$\n\\begin{gathered} a \\\\ } b \\end{gathered}\n$$\n", None),
    # R4-2/WL-E8: same-line `$$x$$` inside a pipe-table cell -> `$x$`
    "fix_cell_display_math": ("| h |\n|---|\n| $$x$$ |\n", None),
    # M11/V-1: raw `|` inside cell math -> \\vert (GFM row integrity)
    "fix_cell_math_pipes": ("| h |\n|---|\n| $O(|E| + |V|)$ |\n", None),
    # A5/B7: OMML stretchy bracket macros -> ASCII forms inside math
    "normalize_omml_brackets": (r"$\left\lbrack x\right\rbrack_{1}$ ok" "\n",
                                None),
    # BUG4/F-E1: embed-only heading line + following text line -> joined
    "reattach_images": ("### ![[img.png]]\nCaption text\n", None),
    # #2: empty bold pair on one line
    "remove_empty_delims": ("a****b\n", None),
    # BUG1: empty bold split across a line break (opener must be unglued)
    "remove_empty_delims_across_lines": ("start **\n** end\n", None),
    # emphasis span broken around inline math: `*a*$x$*b*` -> `*a$x$b*`
    "merge_emphasis_around_math": ("*a*$x$*b* tail\n", None),
    # Z1-A: HL sentinel trapped inside a `^…^` superscript span
    "fix_trapped_emphasis": ("a ^" + HL + "th^ b\n", None),
    # Z1-B: `$X$^th^` -> `$X^{\\text{th}}$`
    "merge_math_adjacent_sup": ("$X$^th^ place\n", None),
    # BUG8b: Word superscript ordinal
    "remove_ordinal_superscripts": ("the 1^st^ case\n", None),
    # BUG5: Word underline bracketed span
    "fix_underlines": ("see [underlined]{.underline} here\n", None),
    # WL-C12: hard break INSIDE the <u> tag (line-final)
    "fix_underline_hardbreak": ("text <u>word\\</u>\n", None),
    # M5/Y4: w:highlight channel arrives as `[x]{.mark}`
    "fix_mark_spans": ("a [marked]{.mark} b\n", None),
    # WL-C5(a): highlight closer inside a link label
    "fix_marker_link_crossing": (HL + "Set up [Creating CDS" + HL +
                                 "](#providing-data)\n", None),
    # F-H2/anchor leftovers: bookmark anchor span in body text
    "strip_anchor_spans": ("text []{#_Toc12345 .anchor} more\n", None),
    # T2/WL-E5: author-literal `==` (version pin shape) -> =\==
    "escape_literal_highlights": ("pin numpy==1.19.3 here\n", None),
    # W2-B: font macro group with an invalid token: `k\\mathbb{\\in N}`
    "unwrap_font_macros": ("$k\\mathbb{\\in N}$ x\n", None),
    # BUG6b: matplotlib superscript-quote artifact
    "fix_supquote": (r"v^{'} prime\n", None),
    # BUG6c: `$- 1$` -> `$-1$`
    "fix_dollar_dash_digit": ("cost $- 1$ each\n", None),
    # Q4: MICRO SIGN inside math -> \\mu
    "fix_mu_in_math": ("$µ$ unit\n", None),
    # F-F1: dangling `#_Bookmark` link resolved by heading text
    "fix_internal_links": ("# Conjugate Gradient Methods\n\n"
                           "See [the method](#_Conjugate_Gradient_Methods).\n",
                           None),
    # WL-C11: bookmark boundary mid-word -> absorb trailing run into the link
    "fix_word_split_links": ("[Conjugate G](#conjugate-gradient-cg-methods)"
                             "radient\n", None),
    # F-S1: text sub/superscript markers
    "fix_sub_sup": ("H~2~O and x^2^ here\n", None),
    # F-I1: Word typographic ligature chars
    "fix_ligatures": ("aﬁx and ﬂow\n", None),
    # F-M1: `*==*` opener garbage from a whitespace-only cyan run
    "fix_empty_highlight": ("*" + HL + "*L^{p} " + HL + "\n", None),
    # WL-D2: U+00A0 inside fenced code
    "fix_fence_nbsp": ("```\ncode\xa0align\n```\n", None),
    # WL-D6: content-free `# ` heading line
    "drop_empty_headings": ("para\n\n# \n\nmore\n", None),
    # WL-D7: double space after the hashes / trailing space
    "normalize_heading_spaces": ("#  Heading \n\ntext\n", None),
    # WL-D4: lone `\` line after a `\`-terminated line
    "drop_lone_hardbreak_lines": ("first\\\n\\\nsecond\n", None),
    # WL-D5(a): closer hugging a nbsp
    "fix_emphasis_nbsp": ("**word\xa0** tail\n", None),
    # WL-D5(e): punctuation-only emphasis pair
    "fix_punct_emphasis": ("label**:** value\n", None),
    # WL-D8(b): stray `**` inside a link label
    "fix_stray_bold_in_links": ("[*see comput**ations*](#x)\n", None),
    # WL-D8(c): flanking-invalid opener before punctuation
    "fix_emphasis_marker_move": ("word*, more words*\n", None),
    # WL-D11: stray space before `.` after a math close
    "fix_space_punct": ("value $a$ . done\n", None),
    # WL-D1: word char glued to an inline-math opener
    "fix_math_glue": ("MaxTerms$=1$ more\n", None),
    # F-J1: empty `- ` spacer item
    "drop_empty_list_items": ("para\n\n- \n- real item\n", None),
    # ST-4: literal enumeration with hard break + non-sequential jump
    "escape_literal_enumerations": ("5. item five\\\n4. item four\n", None),
    # WL-C9: mixed promoted/escaped enumeration block
    "unify_enumeration_escapes": ("1. promoted\n2\\. escaped\n", None),
    # R4-5: ZZZ pseudo markers wrapping a prose block
    "wrap_pseudo_callouts": ("para\n\nZZZPSEUDOBEGINZZZ\n"
                             "A prose line here.\nZZZPSEUDOENDZZZ\n\nend\n",
                             None),
    # WL-D12: author-literal `#word` chip
    "escape_hashtag_chips": ("see #tagword here\n", None),
    # #1: stray hard break ending a block (blank line follows)
    "strip_trailing_hardbreak": ("line ends\\\n\nnext block\n", None),
    # W-P8/C2: chart/OLE sentinel paragraph -> callout + numCache table
    "render_chart_placeholders": ("intro\n\n" + CHART_SENT + "\n\nout\n", None),
    # NFC/B7: U+2126 OHM SIGN (Word autocorrect) -> U+03A9 in prose
    "normalize_nfc": ("resistor 5\u2126\n", None),
    # R4-1: kept intra-paragraph `\` break -> two-space ending (LAST pass)
    "hardbreaks_to_two_spaces": ("first\\\nsecond\n", None),
}

# Passes that cannot be exercised without private data — reason required.
# Empty: every postprocess pass has a synthetic trigger above or fires on the
# fixture corpus / synthetic configs.
DOCUMENTED_UNREACHABLE = {}


# ---------------------------------------------------------------------------
# session fixture: corpus + synthetic runs through main() with counters
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session")
def pass_firing(runs):
    """pass -> evidence label (first firing). Runs the 26 fixture raw-md
    documents (from the subprocess pipeline `runs`) plus the synthetic
    config docs through postprocess.main() in-process with change-counters."""
    c = Counters().install()
    try:
        for name in sorted(runs):
            raw = runs[name].raw_md
            if not raw:
                continue
            c.label = "corpus:" + name
            _run_main(raw, name)
        for label, doc, cfg in (
                ("synth:gates_on", GATES_DOC, None),
                ("synth:gates_off", GATES_DOC, GATES_OFF),
                ("synth:annotations", ANN_DOC, ANN_CFG),
                ("synth:links_manual", LINKS_DOC, LINKS_CFG)):
            c.label = label
            _run_main(doc, label.replace(":", "_"),
                      _cfg(tempfile.mkdtemp(prefix="passcov-cfg-"), cfg)
                      if cfg else None)
    finally:
        pp._apply_config(None)
        c.uninstall()
    return c


def test_every_pass_exercised(pass_firing):
    """THE CONTRACT: every pass enumerated from main() fires (changes text)
    at least once across corpus + synthetic-config runs + the trigger
    battery. Failure output is the uncovered-pass list."""
    fired = dict(pass_firing.counts)
    for name, (md, cfg) in TRIGGERS.items():
        orig = getattr(pp, name)
        pp._apply_config(_cfg(tempfile.mkdtemp(prefix="passcov-t-"), cfg)
                         if cfg else None)
        try:
            if orig(md) != md:
                fired.setdefault(name, 0)
                pass_firing.evidence.setdefault(name, "trigger")
        finally:
            pp._apply_config(None)
    missing = [p for p in PASSES
               if p not in fired and p not in DOCUMENTED_UNREACHABLE]
    assert not missing, ("uncovered passes (never changed any input):\n  "
                         + "\n  ".join(missing))


def test_corpus_and_synthetic_firings_recorded(pass_firing):
    """Sanity: the corpus path really exercised passes through main() (not
    only the direct triggers), and the gated passes fired under the ON
    config."""
    corpus = {p for p, ev in pass_firing.evidence.items()
              if ev.startswith("corpus:")}
    assert corpus, "no pass fired via the fixture corpus through main()"
    for gated in ("unfence_mono_prose", "restore_comments"):
        assert gated in pass_firing.counts, gated + " never fired (ON config)"


def test_behaviors_gates_toggle_both_ways(pass_firing):
    """OFF config must silence exactly the gated passes (the ON firings are
    asserted in test_corpus_and_synthetic_firings_recorded). Re-run the
    gates doc with both switches off and prove neither pass fires."""
    c = Counters().install()
    try:
        c.label = "gates_off"
        _run_main(GATES_DOC, "gates_off",
                  _cfg(tempfile.mkdtemp(prefix="passcov-cfg-"), GATES_OFF))
    finally:
        c.uninstall()
    assert c.counts.get("unfence_mono_prose", 0) == 0
    assert c.counts.get("restore_comments", 0) == 0


def test_annotations_dormant_without_config(pass_firing):
    """merge_author_annotations must NOT fire on the annotation shape with
    the shipped empty merge_starters (dormant convention knob)."""
    c = Counters().install()
    try:
        c.label = "ann_default"
        _run_main(ANN_DOC, "ann_default")
    finally:
        c.uninstall()
    assert c.counts.get("merge_author_annotations", 0) == 0


@pytest.mark.parametrize("name", sorted(TRIGGERS))
def test_pass_trigger(name):
    """Per-pass minimal unit test: the synthetic input triggers the pass's
    documented shape (output != input). One test per gap-closed pass, so a
    regression names the pass."""
    md, cfg = TRIGGERS[name]
    fn = getattr(pp, name)
    if cfg:
        pp._apply_config(_cfg(tempfile.mkdtemp(prefix="passcov-t-"), cfg))
    try:
        assert fn(md) != md, "%s did not fire on its trigger" % name
    finally:
        if cfg:
            pp._apply_config(None)


# --------------------------------------------------------------------------
# preprocess main() rule functions (best-effort: call-count contract)
# --------------------------------------------------------------------------

PRE_TREE = ast.parse((REPO / "preprocess_docx.py").read_text(encoding="utf-8"))
PRE_FUNCS = {n.name for n in PRE_TREE.body if isinstance(n, ast.FunctionDef)}


def _pre_rules():
    main = next(n for n in PRE_TREE.body
                if isinstance(n, ast.FunctionDef) and n.name == "main")
    names = []
    for n in ast.walk(main):
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                and n.func.id in PRE_FUNCS and n.func.id not in names):
            names.append(n.func.id)
    return names


PRE_RULES = _pre_rules()


def test_preprocess_rules_all_called():
    """Every rule function main() calls (incl. the gated strip_toc_fields /
    convert_comments / parse_comments_from_bytes) is reached by the fixture
    corpus. Call-count criterion: preprocess rules mutate the XML tree in
    place; whether a rule CHANGES anything is fixture-content-dependent and
    is what the golden tests gate instead."""
    import preprocess_docx as pre

    calls = Counter()
    originals = {}

    def wrap(name):
        orig = getattr(pre, name)

        @functools.wraps(orig)
        def wrapper(*a, **kw):
            calls[name] += 1
            return orig(*a, **kw)
        return wrapper

    for name in PRE_RULES:
        originals[name] = getattr(pre, name)
        setattr(pre, name, wrap(name))
    try:
        for docx in sorted(FIXTURES_DIR.glob("*.docx")):
            d = Path(tempfile.mkdtemp(prefix="passcov-pre-"))
            pre.main(str(docx), str(d / "pre.docx"))
    finally:
        for name, fn in originals.items():
            setattr(pre, name, fn)
    never = [r for r in PRE_RULES if calls[r] == 0]
    assert not never, "preprocess rules never called: %s" % never
    assert {"strip_toc_fields", "convert_comments"} <= set(calls)
