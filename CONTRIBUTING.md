# Contributing

## Setup

- Python ≥ 3.12 (the pipeline is stdlib only, no runtime dependencies).
- Pandoc **3.14** (pinned; see README "Version pinning"). `python3 convert_all.py SRC VAULT --install-pandoc` bootstraps exactly that release into a user-local folder (SHA256-verified, no sudo) if your package manager has none.
- Optional: LibreOffice (`soffice`) for the EMF/WMF conversion path.

```bash
pip install pytest pytest-cov dukpy hypothesis   # test/dev extras only
```

## Architecture

```
preprocess_docx.py  →  pandoc (+ fence.lua)  →  postprocess.py
   docx XML rewrite        docx → md              md → md (~60 passes)
```

`convert_all.py` is the orchestrator around those three stages: it runs them per document (subprocesses, no shell), moves the extracted media into the vault and handles the EMF/WMF → PNG path. It is stdlib-only and OS-agnostic: the same command line works on Linux, macOS and Windows.

- **preprocess** rewrites the OOXML *before* Pandoc sees it. Anything Pandoc drops (run colour, font names, `w:cr`, empty math regions, TOC fields, tracked changes, fancy list numbering…) must be fixed here, by translating it into a signal Pandoc preserves (sentinel text runs, style remaps).
- **postprocess** fixes what only exists after conversion (Pandoc's LaTeX for OMML, its table formats, its link/footnote shapes, Obsidian-specific rendering rules).

## Golden rule: never reorder the passes

`postprocess.py main()` is a long ordered sequence of passes. The order was proven empirically on a 49-document corpus and **must not be reordered, "cleaned up", or interleaved** without re-running every gate below. Several passes exist only because of where they sit (e.g. `restore_highlight_markers` is the last content pass so wikilink targets built from highlighted heading text stay byte-identical; `links_to_wikilinks` runs last because it needs the final heading text).

The `§§HL§§` highlight sentinel and the `ZZZ*` sentinels are pipeline-internal markers: never emit them into output, never make them configurable.

## Adding a transformation

1. **Decide the stage.** If the information is lost by pandoc → preprocess. If the artefact is created by pandoc → postprocess.
2. **Write the pass** as a pure `str -> str` function (postprocess) or an ElementTree rewrite (preprocess). Guard the usual contexts: ``` fences, inline code, `$…$` / `$$…$$` math, `[[…]]` embeds, link destinations, pipe-table rows. Reuse the existing masking helpers (`_split_outside_code_and_display`, `_span_mask`, `_inline_math_spans`) rather than inventing new scanners.
3. **Insert it at the correct position** in `main()` and justify the slot in a comment (which passes must see the old shape / the new shape).
4. **Make it idempotent**: running the pass twice on its own output must be a no-op. The test suite enforces this.
5. **Add a fixture**: extend `testfixtures/gen/gen_fixtures.py` with a new `.docx` exercising the construct (`python3 gen_fixtures.py <name>` regenerates just that fixture), and add a golden-file test.
6. **If the rule encodes a personal convention** (a colour, a font, a callout name, an annotation prefix), it goes through `config.py`, never hardcoded. Add the knob to `DEFAULTS`, wire it via the apply-function, and document it in the README config table.
7. **Guard macro junctions.** Any rewrite that emits a letter-terminated LaTeX macro inside math must guard the junction against a following ASCII letter (guard space or brace form): `$5 µm$` becomes `\mu m`, never `\mum`, which KaTeX rejects as an undefined control sequence. Precedents: BUG-MU-1 (`fix_mu_in_math`), WL-D13 (`\forall `/`\Omega`), Y4 (`\vert`), T1 (`_fm_unwrap_span`). The unicode-glue strategy in `tests/test_fuzz_math.py` enforces it.

## Gates (all must pass before a PR)

```bash
python3 -m py_compile preprocess_docx.py postprocess.py config.py inspect_docx.py \
    convert_all.py testfixtures/gen/run_fixtures.py

# fixture suite: 26/26 rc=0, stderr only the designed dup_media ERROR + emf_wmf WARN
python3 testfixtures/gen/run_fixtures.py

# unit + golden + property tests (incl. the convert_all.py CLI-contract battery,
# marker `orchestrator`, and the pass-coverage contract, marker `passcov`)
python3 -m pytest tests -q

# the same run with subprocess-aware coverage (children armed via
# COVERAGE_PROCESS_START in tests/conftest.py; floor ~5 pts below achieved)
python3 -m pytest tests -q --cov=preprocess_docx --cov=postprocess --cov=config \
    --cov=convert_all --cov=inspect_docx --cov-report=term --cov-fail-under=70

# double-run idempotence (full pipeline on every fixture == second run)
python3 -m pytest tests -q -m idempotence

# randomized property tests (hypothesis; dev-dep `hypothesis`; derandomized ->
# reproducible; the whole `fuzz` battery is budgeted < 90 s)
python3 -m pytest tests -q -m fuzz
```

Maintainers additionally run the **corpus byte-identity gate** (private reference corpus): a full re-render must be byte-identical to the shipped reference output. If your change is corpus-visible, the diff must be fully attributed to your rule.

## Coverage philosophy

**Pass-level coverage is the contract; line percentage is advisory.** Under a dependency update (new pandoc, new python) the failure mode is "a pass stops seeing the input shape it exists for", not "a line stops being executed", and line coverage still reports that as green. That is what `tests/test_pass_coverage.py` gates instead: it AST-enumerates every `md = fn(md)` pass in `postprocess.main()` (including the config-gated ones), runs the fixture corpus plus synthetic config docs through it with change-counters, and fails with the list of any pass that never changed anything. Every new pass therefore needs either a corpus fixture that fires it or a synthetic trigger entry in that file (see its `TRIGGERS` battery). The line number itself (reported by pytest-cov with subprocess plumbing, floor `--cov-fail-under=70` in CI) is a useful trend indicator, nothing more: a pass firing once is worth more than ten uncovered defensive branches.

## Style

- Match the existing local style (dense, comment-heavy; every non-obvious rule carries its fix-log ID and explains *why* it exists and what regression it prevents).
- Minimal diff. Do not refactor adjacent functioning logic.
- No new dependencies without strong justification (the stdlib-only property is a feature).
- Literal markdown-syntax examples that start with `​=` (e.g. `​==highlight==`) must carry a zero-width space (U+200B) right after the opening backtick: Dataview parses *any* inline-code span whose text starts with its inline-query prefix (a bare equals sign, reading view and Live Preview), so a properly backticked `` `==x==` `` in our own docs renders as a `Dataview (inline field '=x==')` error widget in Obsidian (user report 2026-11-28; upstream dataview#2102/#2494, wontfix). The ZWSP is invisible on GitHub and defeats the `startsWith` check after JS `trim()`.
