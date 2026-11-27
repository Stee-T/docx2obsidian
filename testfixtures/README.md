# Synthetic docx fixtures — untested pipeline paths

26 `.docx` fixtures covering OOXML constructs the 49-doc corpus never exercised
(footnotes, fields, tracked changes, comments, merged/nested tables, sections,
RTL, CJK, EMF/WMF/SVG, math edge constructs, robustness probes).

## Regenerate

```bash
python3 gen/gen_fixtures.py     # writes fixtures/*.docx (pandoc must be on PATH)
python3 gen/run_fixtures.py    # full pipeline per fixture -> /tmp/fixrun/<name>/out/
python3 gen/run_fixtures.py math_edge   # or a subset
```

`run_fixtures.py` never touches `md/` or `docx/` — every run goes to `/tmp/fixrun`.
Logs (stdout+stderr per fixture): `/tmp/fixrun/logs/<name>.{out,err}`.

## Method

pandoc authors the base docx (md→docx: footnotes, tables, images, math→OMML,
links, headings, lists). Constructs pandoc cannot emit are patched into the
OOXML as raw XML fragments (zipfile + string splicing; each fragment declares
its own xmlns). Media bytes are minimal valid PNG/EMF/WMF/SVG placeholders —
the pipeline never parses image content.

NB: pandoc's own docx writer names media `word/media/rId<N>.png` (rel-id based,
not original filename) — asset names in fixture outputs reflect that, it is a
forge artifact, not a pipeline bug.

## Fixtures

| Fixture | Construct | Patch method |
|---|---|---|
| footnotes_real | real w:footnote + footnoteReference | pandoc md footnotes |
| endnotes | w:endnote + endnoteReference | footnotes→endnotes.xml move + rel + content-type |
| toc_field | SDT TOC field (fldChar TOC/PAGEREF, cached entries, hyperlinks) | raw XML |
| seq_page_fields | SEQ/PAGE/NUMPAGES as complex fields + fldSimple | raw XML |
| tracked_changes | w:ins/w:del runs, inserted/deleted ¶-marks, cyan run inside w:ins | raw XML |
| comments | commentRangeStart/End + commentReference + comments.xml body | raw XML + part patch |
| multilevel_numbering | 3-level numbering (decimal/lowerLetter/lowerRoman, lvlRestart), restart via 2nd numId→same abstractNum | numbering.xml + numPr ¶s |
| nested_table | w:tbl inside w:tc | raw XML |
| merged_cells | gridSpan colspan + vMerge rowspan | raw XML |
| section_breaks | mid-doc 2-column sectPr + landscape final sectPr | raw XML |
| header_footer | header1.xml/footer1.xml parts + refs + PAGE field | parts + rels + content-types |
| rtl_text | w:bidi ¶ + w:rtl runs, Hebrew/Arabic, mixed direction | raw XML |
| east_asian | CJK text + eastAsia font hint + fullwidth punctuation | raw XML |
| emf_wmf | EMF + WMF images as w:drawing | parts + rels + content-types |
| svg_image | SVG via asvg:svgBlip + PNG fallback | parts + rels + content-types |
| dup_media | same basename in word/media + word/media/sub (convert_all guard scenario) | parts + rels |
| empty_document | body with ZERO paragraphs | strip all w:p |
| image_only | single image paragraph | pandoc |
| long_doc_10k | 10 000 paragraphs (headings/math/bullets) stress | pandoc |
| math_edge | OMML: borderBox, eqArr, rad+deg, func, limLow/limUpp, bar top/bot, groupChr ︸/︷/⏟/⏞, nary undOvr/subSup, inline math | raw OMML (m:oMath as direct w:p child — Word's shape) |
| hyperlink_in_footnote | footnote with external + internal (heading) link | pandoc |
| footnote_with_math | footnote with inline + display math | pandoc |
| table_footnote_refs | footnote refs inside table cells | pandoc |
| table_only | document = one table (no header-marked row) | raw XML |
| table_empty_rows | headerless multiline tables with empty/NBSP-only rows (leaked dash rules) | raw XML |
| footnote_only | body = one paragraph that is only a footnote ref | pandoc |

Results: see RESULTS.md.
