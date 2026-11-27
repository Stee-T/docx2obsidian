# Fixture results

Full pipeline (`convert_all.py` → preprocess_docx.py → pandoc 3.14 (pinned) +
fence.lua → postprocess.py) on every fixture in `fixtures/`, run 2026-11-26
with the current release-candidate code, default config (no `--config`),
output to `/tmp/fixrun`. The goldens are pandoc-version-stable: byte-identical
under 3.11 and 3.14 (verified at 3.14 adoption). `rc` is the per-fixture
pipeline exit code; `err` is the fixture's stderr byte count; `md` is the
rendered note size in bytes.

These exact outputs are the reference for `tests/golden/<fixture>/` — the
pytest golden suite reproduces them byte-identically through the python
modules directly (tests/pipeline.py, no shell dependency).

| Fixture | rc | stderr | md (B) | Verdict |
|---|---|---|---|---|
| comments | 0 | 0 B | 617 | PASS — Word comments → `[^cN]` footnotes (multi-paragraph, table cell, heading anchor) |
| dup_media | 0 | 126 B | — (skipped) | PASS — designed fail-loud: `ERROR: duplicate media basenames`, doc skipped, no md |
| east_asian | 0 | 0 B | 254 | PASS — CJK text + fullwidth punctuation preserved intact |
| emf_wmf | 0 | 74 B | 144 | PASS — EMF → PNG via soffice; placeholder WMF kept with designed `WARN: soffice could not convert` |
| empty_document | 0 | 0 B | 0 | PASS — zero-paragraph body → empty note, no crash |
| endnotes | 0 | 0 B | 104 | PASS — endnotes rendered as footnote definitions |
| footnote_only | 0 | 0 B | 57 | PASS — body that is only a footnote reference |
| footnote_with_math | 0 | 0 B | 169 | PASS — inline + display math in notes; `Claim[^1] restated[^2].` untouched (F-S2) |
| footnotes_real | 0 | 0 B | 201 | PASS — real footnotes incl. bold + inline code |
| header_footer | 0 | 0 B | 37 | PASS — header/footer parts (incl. PAGE field) dropped from the note |
| hyperlink_in_footnote | 0 | 0 B | 194 | PASS — external link kept; internal link → `[[#Introduction 1\|Introduction]]` |
| image_only | 0 | 0 B | 32 | PASS — single image → `![[assets/image_only/rId9.png]]` (R4-6 path-qualified embed) |
| long_doc_10k | 0 | 0 B | 603167 | PASS — 10 000-paragraph stress, ~2.7 s, stderr clean |
| math_edge | 0 | 0 B | 422 | PASS — OMML edge constructs (borderBox/eqArr/rad/func/limLow/groupChr/nary) → KaTeX-clean LaTeX |
| merged_cells | 0 | 0 B | 141 | PASS — gridSpan/vMerge → pipe table, merged-away cells empty |
| multilevel_numbering | 0 | 0 B | 231 | PASS — lettered/Roman levels demoted to literal markers (W-P9) |
| nested_table | 0 | 0 B | 183 | PASS — inner table flattened to `<br>` lines inside the cell |
| rtl_text | 0 | 0 B | 157 | PASS — Hebrew/Arabic runs kept, `w:bidi`/`w:rtl` spans stripped (F-R1) |
| section_breaks | 0 | 0 B | 119 | PASS — mid-doc column + landscape section breaks flattened away |
| seq_page_fields | 0 | 0 B | 116 | PASS — SEQ/PAGE/NUMPAGES complex + fldSimple fields emit cached results |
| svg_image | 0 | 0 B | 65 | PASS — SVG (asvg:svgBlip) preferred over PNG fallback → `.svg` asset |
| table_empty_rows | 0 | 0 B | 253 | PASS — headerless multiline tables keep empty rows as blank pipe rows; no dash-rule leak |
| table_footnote_refs | 0 | 0 B | 197 | PASS — footnote refs inside pipe cells, math in note kept |
| table_only | 0 | 0 B | 36 | PASS — document that is only one table |
| toc_field | 0 | 0 B | 135 | PASS — SDT TOC field + cached entries stripped (F-P6); residual nested-link shape left by the WL-F1 guard |
| tracked_changes | 0 | 0 B | 210 | PASS — w:ins accepted / w:del dropped; cyan run inside w:ins → `​==highlight==` |

**26/26 PASS.** No unexpected stderr on any fixture: the only non-empty
stderr is the two designed classes (dup_media fail-loud guard, emf_wmf
placeholder-WMF soffice WARN).

## Notes

- `run_fixtures.py` never touches `md/` or `docx/` — every run goes to
  `/tmp/fixrun`; logs per fixture: `/tmp/fixrun/logs/<name>.{out,err}`.
- dup_media exits 0 at the script level by design: `convert_all.py` skips a
  failed doc and continues (the ERROR line is the fail-loud signal).
- emf_wmf requires LibreOffice (`soffice`) for the EMF→PNG conversion;
  without it the metafiles are kept and a different WARN is emitted (the
  pytest golden for emf_wmf is skipped in that case).
- pandoc's own docx writer names media by rel-id (`rId9.png`) — asset names
  in fixture outputs reflect that (forge artifact, see README).
- Regenerate fixtures: `python3 gen/gen_fixtures.py [name ...]`.
  Regenerate goldens: `python3 ../tests/gen_goldens.py` (deterministic —
  verified by double generation + diff).
