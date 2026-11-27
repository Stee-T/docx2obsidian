# Changelog

## v1.0.0 (2026-11-26)

First public release. The pipeline was developed and hardened on a 49-document, math-heavy private corpus (~123k math delimiters, 2 800+ internal links, 1 700+ images, 5 100+ headings) through six audit waves with independent verification passes.

### Pipeline

- Three-stage converter: OOXML preprocess (zipfile + ElementTree, stdlib) → pandoc 3.14 (the supported pin) + `fence.lua` → markdown postprocess (~60 ordered passes). The rules were originally developed against pandoc 3.11; the pin moved to 3.14 before release, gated on a fully-attributed corpus diff: every changed output line mapped to an upstream changelog entry (texmath accent canonicalization `\hat`/`\tilde`/`\vec`, upstream list-marker escaping, table-alignment fix, list-continuation nesting) and adopted as Word-faithful, with the golden fixture corpus re-verified byte-identical across the adoption. Two rules are version-tolerant: ST-4 `escape_literal_enumerations` counts writer-escaped markers (`1\)`, `0\.`) as block members (pandoc ≥ 3.12 emits them itself), and the WL-F1 link scanners handle titled destinations (`[t](#dest "title")`) without corruption.
- `convert_all.py` batch orchestrator (stdlib-only, OS-agnostic, no bash/`find`/`mv` dependency): per-file isolation, `~$` lock-file skip, duplicate-media fail-loud guard, EMF/WMF → PNG via one headless LibreOffice invocation per document with graceful degradation, `--pandoc PATH` override with a version-mismatch warning, and `--install-pandoc` to bootstrap the pinned pandoc release (SHA256-verified, user-local, no sudo).
- `inspect_docx.py`: dumps the colours/fonts/styles a document actually uses, cross-checked against the pipeline target sets.

### Rule families shipped

- **Colour semantics**: cyan → `​==highlight==`, orange → `**bold**`, red → `~~strikethrough~~`, olive → `*italic*`, via direct run colour, named character styles, and coloured paragraph styles (styles.xml resolved per doc).
- **Monospace intelligence**: font resolution through the style chain (rStyle → pStyle → docDefaults, basedOn followed); Consolas/Courier New/Menlo/Liberation Mono blocks → ` ```python ` fences; Courier-with-math → `> [!pseudo]` callouts; a conservative code-vs-prose discriminator unfences whole mono-styled prose blocks; fragmented pseudo-code promotion retry.
- **Math normalisation**: inline `$…$` single-lined (matrices), jammed display delimiters un-jammed (orientation-aware `$$` parity), `\begin{gathered}` wrapping where KaTeX needs it, font-macro unwrap (`\mathbb{= P}` → `​= \mathbb{P}`, 5 020 sites), µ → `\mu` (BUG-MU-1: the rewrite emits a guard space when a letter follows, so the micrometer `$5 µm$` cannot fuse into the undefined control sequence `\mum`; found on a showcase document, now pinned by a unit battery and a fuzz class that renders every rewritten Unicode char against ASCII letter and digit tails), literal `^` → `\text{\textasciicircum}`, under/overbrace glyph families, `$$$$` empty-block drop, KaTeX-throw elimination (validated to 0 throws corpus-wide on KaTeX 0.16.25).
- **Tables**: pandoc grid/simple/multiline → GFM pipe tables (alignment rows, `<br>` cell joins, headerless-multiline branch, empty-row handling, nested table flatten, blockquote-prefix strip in cells, cell display-math → inline, cell-math pipes → `\vert`).
- **Structure**: Word TOC fields stripped; tracked changes explicitly accepted; Word comments → `[^cN]` footnotes (inline-bold fallback inside pipe cells, per Live Preview limitation); lettered/Roman lists → materialised markers; localized heading/title styleIds resolved via styles.xml w-names; heading 7+ clamped to H6; custom heading style ids mapped.
- **Links**: dangling bookmark remaps (slug resolution with digit-drop, truncation, duplicate-suffix handling), then internal links → `[[#Exact Heading Text]]` Obsidian wikilinks with simulated duplicate-heading ancestor paths and cross-doc `[[Note#Heading]]` resolution.
- **Text hygiene**: `w:cr`/`w:br` preservation (sentence-jam class closed), soft-hyphen/invisible-char strip, cp1252 mojibake repair, Wingdings glyph map, ligature expansion, hard breaks → two-space endings, source-literal `​==` escaping via the `§§HL§§` sentinel channel, emphasis/nbsp/hashtag-chip cosmetics, sub/superscript → `<sub>`/`<sup>` with footnote-ref guards, ordinal superscripts (incl. German family), author-annotation emphasis merge (config-driven), list-merge separation via CommonMark marker alternation (invisible in both Obsidian views).
- **Media**: per-note `assets/<note>/` subfolders with path-qualified embeds (0-orphan invariant, duplicate-basename fail-loud), chart/OLE placeholders → `> [!missing]` callout + data table from cached series, textbox caption hoisting, caption-style preservation.

### Packaging

- Single codebase + JSON config (`config.py`, 24 knobs, stdlib-only loader, deep-merge over embedded defaults); `--config` / `--version` on all entry points. Personal conventions (annotation prefixes) are dormant by default.
- `tests/`: golden-file tests for 26 synthetic fixtures, property checks (stderr-empty, `$`-parity, GFM validity via pandoc, KaTeX 0-throw via dukpy, double-run idempotence, chunking invariants), ported unit batteries from the fix logs (F-S2, Z1, T2, WL-F1 resolution sim), and a subprocess CLI-contract battery for `convert_all.py` (fatal checks, per-file isolation, `~$` skip, duplicate-media guard, media knobs).
- GitHub Actions CI: Python 3.12/3.13/3.14 matrix, pinned pandoc release.
