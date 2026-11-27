# docx2obsidian

![pandoc](https://img.shields.io/badge/pandoc-3.14-blue)
![python](https://img.shields.io/badge/python-3.12%20%7C%203.13%20%7C%203.14-blue)
![license](https://img.shields.io/badge/license-MIT-green)

Batch converter for math-heavy Microsoft Word `.docx` notes to Obsidian-flavoured Markdown. Developed and verified on a real-world corpus of 49 documents (41,776 paragraphs, 61,532 formula regions, 75 tables).
Standard library + Pandoc only, no other Python package dependencies.

## Why

`pandoc file.docx -t markdown` gets you most of the way (see also the [comparison to other mainstream converters](#why-not-just-pandoc--markitdown)). What it doesn't do is produce output that Obsidian renders correctly for:

![Render comparison: the same Word note converted six ways](docs/img/render-comparison.png)
*The same note (`07_math_repair.docx`) rendered six ways: the original in Microsoft Word (maintainer screenshot) beside docx2obsidian's output, then LibreOffice's own markdown export, pandoc raw, MarkItDown and mammoth as Obsidian renders them (colour styling per the maintainer's Obsidian theme).*

- Math formulas: pandoc covers large parts of math but there are many conversion errors, see below
- Tables: pandoc doesn't convert all table types properly and fails for tables containing math equations
- Color-coding: markdown itself doesn't allow colors, this converter provides a work-around
- Code-regions: Code-regions as pasted from IDEs like VSCode (monospace fonts, etc.) are not detected by pandoc
- Tracked changes: pandoc is inconsistent in their handling.
- Document internal links: not well supported by pandoc
- Lists and numbering: Word auto-numbering, lettered/Roman lists and list restarts come out wrong or turn into fake code blocks
- Figures and objects: floating text boxes, embedded charts and legacy EMF/WMF metafiles are dropped or broken
- Footnotes and comments: Word comments are dropped entirely
- Etc.

Math is the main problem, and the conversion failures are easy to miss because they do not throw errors. Some of what this repo fixes:

- `\mathbb{= P}`: Word wraps whole phrases inside font macros, and KaTeX (obsidian's latex engine) drops the font for glyphs it can't render in them, so the double-struck symbol just disappears.
- Display blocks jammed onto their delimiter lines (`$$content\n$$`) render as raw LaTeX text instead of a formula.
- A trailing space inside `$x\ $` escapes the closing delimiter and breaks `$`-pairing for the rest of the file.
- Accents, under/overbraces, `\ ` control spaces and empty-math fallbacks each add their own class of wrong-but-quiet output.
- Much more

Other non-math things Pandoc drops or mis-renders for Obsidian:

- Run colour and font names are discarded. If you use colour coding (highlight, emphasis, deprecation) or monospace fonts for code, those conventions are lost. Here they are configurable through one JSON file and survive conversion.
- Grid, simple and multiline tables do not render in Obsidian at all; they are converted to GFM pipe tables, including math inside cells.
- Word numbering, fields and tracked changes leak into the output or get lost: hard breaks jam sentences together, field results disappear, lettered/Roman lists turn into fake code blocks.
- Internal links point at Word bookmark slugs that Obsidian can't resolve; they are rewritten to `[[#Exact Heading Text]]` wikilinks.
- Etc.

## How

Three stages per file:

```
preprocess_docx.py  (docx → docx: rewrite XML so Pandoc preserves what it would drop)
        ↓
pandoc + fence.lua  (docx → markdown)
        ↓
postprocess.py      (markdown → markdown: Obsidian-flavour the result)
```

The two stages around Pandoc exist because Pandoc drops run colour and font name before you ever see markdown, so those must be smuggled through the XML as preserved signals. Other fixes (for example anything involving the LaTeX Pandoc emits for math) only exist after conversion, so they happen in postprocessing.

## Example (before → after)

| Word source                          | Pandoc alone                       | docx2obsidian                                                      |
| ------------------------------------ | ---------------------------------- | ------------------------------------------------------------------ |
| `\mathbb{= P}` font-macro group      | `​=` renders plain, symbol dropped | `​= \mathbb{P}`                                                    |
| display math jammed on `$$` lines    | raw LaTeX text                     | proper `$$ … $$` block (`\begin{gathered}` where KaTeX needs it)   |
| `$ x $` / `$- 1$` / `1^st^` in text  | mis-paired `$`, literal `^st^`     | `$x$`, `$-1$`, `1st`                                               |
| grid / simple / multiline table      | unrendered borders                 | GFM pipe table, cell math kept inline-safe                         |
| coloured runs (mapping configurable) | plain text                         | `​==highlight==` / `**bold**` / `~~strike~~` / `*italic*`          |
| monospace-font paragraphs            | plain text                         | fenced code block, or `> [!pseudo]` callout when they contain math |
| `[text](#_Heading_bookmark)`         | dead `#slug` link                  | `[[#Exact Heading Text]]`                                          |
| Word TOC field                       | cached entries leak into the note  | stripped (Obsidian has an outline)                                 |
| Word comments                        | dropped                            | `[^cN]` footnotes with author                                      |
| tracked changes                      | accepted inconsistently            | explicitly accepted                                                |
| EMF/WMF figure (Visio/Equation)      | broken embed                       | PNG via headless LibreOffice                                       |

## Why not just pandoc / MarkItDown?

Because the failures above are measurable.

[`docs/COMPARISON.md`](docs/COMPARISON.md) is a reproducible, fully synthetic head-to-head against `pandoc -t markdown`, Microsoft MarkItDown and mammoth. Run `python3 scripts/make_comparison.py` (~10 s) to regenerate it; every output is stored under `demo/output/`. Thirteen showcase documents, and every metric counts objects (17 tables, 36 formula regions, 30 colour runs, 9 internal links), not documents, so partial credit shows up as intermediate numbers. Three examples from it:

1. mammoth deletes every equation. A math note comes out as `Solve  for real \.`, the formulas are simply gone. MarkItDown converts the same OMML but drops font-macro semantics (the double-struck set symbol comes out as plain `$$= P$$`); pandoc-raw emits `\mathbb{= \ P}`, which KaTeX renders without the set symbol. docx2obsidian repairs it to `​= \mathbb{P}`. MarkItDown's OMML pass also turns Word's bar accent into `\hat` (`$\bar{y}$` arrives as `\hat{y}`), wrong but KaTeX-clean.
2. None of the three preserves a colour-to-semantics mapping (0 % vs 100 % over 30 ground-truth colour runs), and all three drop Word comments; we turn them into `[^cN]` footnotes with the author's name.
3. On tables: pandoc-raw and mammoth emit 0 of 16 source tables as valid GFM (simple/grid shapes or flattened cells); MarkItDown gets 14 of 16, missing the two whose cells contain a literal `|` it does not escape. All three leak cached TOC entries and glue hard-broken lines into one sentence.

Headline, mean over the graded set: docx2obsidian scores 100 % on 10 of the 11 graded metrics; the 11th (internal links) is 85 % because dangling Word bookmarks stay plain markdown links by design, and the metric counts them. pandoc-raw and MarkItDown reach 100 % on one metric each (KaTeX-parseability, a weak discriminator by itself), mammoth on none. The comparison page also lists what the competitors do better (MarkItDown handles xlsx/pdf/images too, pandoc has 40+ output formats). docx2obsidian targets Obsidian and math-heavy notes, it is not a general converter.

## Install

Requirements:

- **Python ≥ 3.12** (stdlib only; verified on 3.12–3.14)
- **Pandoc 3.14** (pinned; Pandoc's docx→markdown output is version-sensitive and the rules are verified against exactly this version, see [Version pinning](#version-pinning))
- optional: **LibreOffice** (`soffice`) to convert EMF/WMF metafile images to PNG. Without it those images are kept unconverted with a warning.

```bash
git clone https://github.com/Stee-T/docx2obsidian.git
cd docx2obsidian
# pandoc: use your package manager, or download the pinned release from
# https://github.com/jgm/pandoc/releases (Ubuntu/Debian: use the .deb, apt's
# pandoc is often far behind and produces different output).
#
# …or skip the manual step: `--install-pandoc` makes the converter download the
# pinned release itself, verify its SHA256 against config.py, extract it into a
# user-local tool folder (no sudo) and use it for that run:
python3 convert_all.py SRC VAULT --install-pandoc
# POSIX:   $XDG_DATA_HOME (default ~/.local/share)/docx2obsidian/pandoc-3.14/
# Windows: %LOCALAPPDATA%\docx2obsidian\pandoc-3.14\
# Re-running is free: an already-extracted binary whose archive hash matches is
# reused and the download is skipped. The downloaded archive is KEPT next to the
# extracted tree (~35 MB); its SHA256 is what makes the skip verifiable. Delete
# the pandoc-3.14 folder to reset the bootstrap.
```

## Usage

Open a terminal in the folder containing `convert_all.py` (the folder you cloned). The command takes two paths: your folder of `.docx` files, and the output folder where the Markdown files should be written. If you use Obsidian, point the output at your vault folder (or any subfolder of it); otherwise any folder works.

```bash
# convert a whole folder of .docx into an Obsidian vault folder
python3 convert_all.py /path/to/docx_folder /path/to/vault

# with a config file (see below)
python3 convert_all.py /path/to/docx_folder /path/to/vault --config my.json

# pick the pandoc binary explicitly (warns if it is not the pinned 3.14),
# or let the converter bootstrap the pinned one
python3 convert_all.py /path/to/docx_folder /path/to/vault --pandoc /opt/pandoc/bin/pandoc
python3 convert_all.py /path/to/docx_folder /path/to/vault --install-pandoc

# check what colours/fonts your documents actually use first
python3 inspect_docx.py /path/to/docx_folder/*.docx
```

`convert_all.py` is pure stdlib and OS-agnostic (no bash, no `mktemp`/`find`/`mv` dependencies): the same command line works on Linux, macOS and Windows. A document that fails a stage is reported as `FAILED: <file> (skipped)` on stderr and the rest of the folder is still converted.

Notes land in the vault, images in `vault/assets/<note>/<file>` (one subfolder per note, original filenames; embeds are path-qualified so they resolve in a plain vault without plugins).

Individual stages can be run separately:

```bash
python3 preprocess_docx.py in.docx out.pre.docx
pandoc out.pre.docx -t markdown --wrap=none --lua-filter=fence.lua \
       --extract-media=media -o raw.md
python3 postprocess.py raw.md note.md "note"
```

## Configuration

Convention-specific behaviour (colour semantics, fonts, callout names, asset layout, which Word artefacts to strip or keep) lives in one optional JSON file. The defaults are sensible and every knob is deep-merged over them:

```bash
python3 preprocess_docx.py --config config.json in.docx out.docx
python3 postprocess.py     --config config.json raw.md note.md note
python3 convert_all.py     SRC VAULT --config config.json
python3 config.py --dump --config config.json   # show merged config
```

| Key | Default | Meaning |
| --- | --- | --- |
| `colors.highlight_hex` | `["00FFFF","00FDFF"]` | run colours → `​==highlight==` |
| `colors.bold_hex` | `["FFC000","F0A22E"]` | run colours → `**bold**` |
| `colors.strike_hex` | `["FF0000"]` | run colours → `~~strikethrough~~` |
| `colors.italic_hex` | `["808000"]` | run colours → `*italic*` |
| `fonts.mono` | `["Consolas","Courier New","Menlo","Liberation Mono"]` | fonts → code fence / pseudo callout |
| `fonts.math` | `"Cambria Math"` | math font, transparent in mono detection |
| `headings.h1_style_ids` | `["Title","PaperTitle"]` | extra styleIds mapped to H1 |
| `headings.custom_id_pattern` | `"^H(\\d)"` | custom heading style ids → that level |
| `annotations.merge_starters` | `[]` | regex alternatives for author annotation openers, e.g. `["A","B:"]` merges `\[*…*\]` emphasis fragments |
| `callouts.pseudo_name` | `"pseudo"` | callout type for pseudo-code blocks |
| `callouts.missing_name` | `"missing"` | callout type for unrecoverable objects |
| `code.fence_language` | `"python"` | language tag on fenced code blocks |
| `links.manual_link_targets` | `{}` | manual bookmark→heading-slug map (ambiguous/dangling Word bookmarks) |
| `links.manual_unwrap_dests` | `[]` | malformed bookmark dests → unwrap link, keep text |
| `links.manual_dest_overrides` | `[]` | adjudicated misroute fixes as `[dest, link-text, slug]` triples |
| `media.assets_folder` | `"assets"` | image output folder |
| `media.per_note_subfolder` | `true` | one subfolder per note |
| `media.path_qualified_embeds` | `true` | `![[assets/note/f.png]]` vs bare `![[f.png]]` |
| `media.convert_metafiles` | `true` | EMF/WMF → PNG via soffice |
| `media.soffice_binary` | `"soffice"` | LibreOffice binary |
| `behaviors.strip_toc` | `true` | drop Word TOC fields |
| `behaviors.comments_as_footnotes` | `true` | Word comments → `[^cN]` footnotes |
| `behaviors.unfence_mono_prose` | `true` | unfence mono-styled prose blocks |
| `behaviors.demote_fancy_lists` | `true` | lettered/Roman lists → literal markers |

Named character and paragraph styles are resolved automatically from each document's `styles.xml`. Any style coloured with one of your mapped colours becomes its marker without extra configuration.

## Version pinning

Pandoc 3.14 is the currently supported pin. Pandoc's docx reader changes output between releases, so the converter's rules are verified against exactly one version; other versions shift the raw intermediate. If you upgrade pandoc beyond the pin, re-run the test suite and diff a corpus conversion before trusting the output. CI runs against the pinned version.

`convert_all.py` checks the binary it resolved: a different version prints `WARN: pandoc <ver> != pinned <ver>` on stderr and conversion continues. If you have no 3.14 handy, `--install-pandoc` fetches exactly the pinned release, verifies its SHA256 against the table in `config.py` (`PANDOC_VERSION` / `PANDOC_ASSETS`) and extracts it into your user-local tool folder. No administrator rights, no package manager, nothing committed to the repo.

## Quality assurance

The test suite is larger than you would expect for a tool this size, on purpose:

- 444 tests (`pytest`: 434 pass + 10 corpus-gated skips): golden-file tests for 26 synthetic OOXML fixtures, property checks on every fixture output (empty stderr, `$`-parity, GFM table validity via pandoc, KaTeX 0-throw on every span, double-run byte-identity), and unit batteries ported from the original audit fix-logs.
- Pass-level coverage is the contract. All 60 postprocess passes and 17 preprocess rule functions are provably exercised by at least one test (`tests/test_pass_coverage.py`). Line coverage is ~77% (CI floor 70) with subprocess-aware measurement.
- Randomized property tests (Hypothesis, derandomized seeds) fuzz math, tables and markdown-soup through the pipeline and assert no-crash, parity, GFM-validity and no-math-corruption invariants.
- Visual QA: rendered KaTeX contact sheets of math, tables and callouts were inspected for tofu, raw-LaTeX leakage and mis-rendering, not just successful parses.
- The competitive benchmark above is reproducible and every claim in it is machine-checked against stored outputs (`scripts/check_comparison_claims.sh`).

## Known limitations (inherent to markdown/Obsidian, or accepted by design)

Accepted trade-offs, distilled from the audit that produced this pipeline:

- Tables: rowspan/colspan are flattened (merged content lands in its canonical column, covered cells become empty). Grid borders convert to GFM pipe tables; a pandoc *markdown*-reader quirk on all-`$$`-cell tables is irrelevant because Obsidian/GFM readers parse the output fine.
- Word comments arrive as footnotes. In pipe-table cells they become inline ` **[Author: text]**` instead, because Obsidian Live Preview does not render footnote refs in cells. A comment anchored inside a code fence would get its ref there (no known real-world site).
- TOC fields are stripped (Obsidian builds its own outline). Bibliography SDTs are untouched.
- Tracked changes are accepted (insertions kept, deletions dropped), independent of pandoc's flags.
- Mono classification is conservative: theme fonts (`asciiTheme`) are not resolved, a coloured paragraph style loses to mono classification, and a few mono-styled prose annotations inside genuinely mixed blocks keep their fence (whole-block prose over-fences are unfenced by the discriminator).
- Hard breaks inside headings collapse to one line; markdown headings are single-line by definition.
- Smart-quote straightening happens in pandoc and is selective (some curly quotes arrive straight). A corpus-wide remap can't distinguish author intent, so it is left as-is.
- `\ ` control spaces inside math are kept (explicit LaTeX spacing).
- Exotic Unicode operators without KaTeX font metrics (e.g. ⦿ ⫲ ⊶) render via browser font fallback with default spacing; they parse cleanly and content is intact.
- A single source `​=` directly adjacent to a highlight marker shifts the highlight boundary by one character (content intact; escaping it would break the marker).
- `[!pseudo]` is a custom callout type. Add CSS for a distinct look, e.g. `.callout[data-callout="pseudo"]{ --callout-color: 120,100,160; }`.
- Internal links become `[[#Exact Heading Text]]` wikilinks; dangling Word bookmarks with no matching heading are left as markdown links: visible, and not rewritten.

## Development

Tests need `pip install pytest pytest-cov dukpy hypothesis` (plus pandoc, pinned to the version above) and run with `python3 -m pytest tests -q`. See [CONTRIBUTING.md](CONTRIBUTING.md), in particular the note that the postprocess pass order must not change, and the coverage philosophy (pass-level coverage is the contract, line % is advisory).

## Authors

- **Stéphane J.P.S. Thunus** ([github.com/Stee-T](https://github.com/Stee-T)): current maintainer
- **Paolo Combes** ([github.com/pcmbs](https://github.com/pcmbs)): original project

## License

[MIT](LICENSE)
