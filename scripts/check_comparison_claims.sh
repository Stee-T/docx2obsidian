#!/usr/bin/env bash
# Gate-2 mechanical spot-check: every quoted failure/success claim in
# docs/COMPARISON.md must be true of the stored outputs, byte-for-byte.
set -u
cd "$(dirname "$0")/.."
O=demo/output
fail=0
has()   { grep -qF -- "$2" "$O/$1" || { echo "MISSING in $1: $2"; fail=1; }; }
hasnt() { grep -qF -- "$2" "$O/$1" && { echo "UNEXPECTED in $1: $2"; fail=1; }; }
hasre() { grep -qE -- "$2" "$O/$1" || { echo "NO MATCH in $1: /$2/"; fail=1; }; }

# doc 01 colour
has   01_colour_semantics/pandoc-raw.md "review this claim"
hasnt 01_colour_semantics/pandoc-raw.md "==review this claim=="
hasnt 01_colour_semantics/markitdown.md "**key result**"
hasnt 01_colour_semantics/mammoth.md "~~deprecated API~~"
has   01_colour_semantics/mammoth.md 'style\-driven emphasis'
has   01_colour_semantics/docx2obsidian.md "==review this claim=="
has   01_colour_semantics/docx2obsidian.md "**style-driven emphasis**"
has   01_colour_semantics/docx2obsidian.md "*paragraph-style aside*"

# doc 02 math
has   02_math_notes/pandoc-raw.md '$$\mathbb{= \ P}$$'
has   02_math_notes/pandoc-raw.md '$$$'
has   02_math_notes/pandoc-raw.md '1^st^'
has   02_math_notes/markitdown.md '$$= P$$'
hasnt 02_math_notes/markitdown.md '\mathbb'
hasre 02_math_notes/mammoth.md 'Solve  for real'
hasnt 02_math_notes/mammoth.md '$$'
has   02_math_notes/docx2obsidian.md '$$= \ \mathbb{P}$$'
hasnt 02_math_notes/docx2obsidian.md '$$$'
has   02_math_notes/docx2obsidian.md 'the 1st case, the 2te iteration.'

# doc 03 code/pseudo
hasnt 03_code_pseudo/pandoc-raw.md '```'
hasnt 03_code_pseudo/markitdown.md '```'
has   03_code_pseudo/markitdown.md 'total = 0'
hasnt 03_code_pseudo/markitdown.md '    total = 0'
has   03_code_pseudo/docx2obsidian.md '``` python'
has   03_code_pseudo/docx2obsidian.md '[!pseudo]'
has   03_code_pseudo/docx2obsidian.md 'Note: the constant c denotes the speed of light in vacuum.'

# doc 04 structure
has   04_structure/pandoc-raw.md 'TOCentryAlpha'
has   04_structure/pandoc-raw.md 'line oneline two'
hasnt 04_structure/pandoc-raw.md 'Check the derivation here.'
hasnt 04_structure/pandoc-raw.md '| Region |'
has   04_structure/markitdown.md 'TOCentryAlpha'
has   04_structure/markitdown.md '1. First lettered item'
has   04_structure/mammoth.md 'Region'
hasnt 04_structure/mammoth.md '| Region | Value |'
has   04_structure/docx2obsidian.md '| Region | Value |'
has   04_structure/docx2obsidian.md '[[#Notes|the Notes section]]'
has   04_structure/docx2obsidian.md '[^c600]: **Reviewer A:** Check the derivation here.'
hasnt 04_structure/docx2obsidian.md 'TOCentryAlpha'
has   04_structure/docx2obsidian.md 'line one'
hasnt 04_structure/docx2obsidian.md 'line oneline two'

# doc 05 mixed
hasnt 05_mixed_note/mammoth.md '$$'
has   05_mixed_note/docx2obsidian.md '[[#Diagnostics]]'
has   05_mixed_note/docx2obsidian.md '==cyan emphasis=='
hasnt 05_mixed_note/pandoc-raw.md '[[#'

# tracked changes accepted by all four (insert present, delete gone)
for c in pandoc-raw markitdown mammoth docx2obsidian; do
  has   "04_structure/$c.md" "Accepted insertion"
  hasnt "04_structure/$c.md" "Deleted material"
done

# doc 06 tables reference (graded tables: 9 per doc)
has   06_tables_reference/pandoc-raw.md 'a \| b'
hasnt 06_tables_reference/pandoc-raw.md '| Region | Value |'
has   06_tables_reference/markitdown.md '| a | b | either |'
hasnt 06_tables_reference/markitdown.md '| a \| b | either |'
has   06_tables_reference/mammoth.md 'Region'
hasnt 06_tables_reference/mammoth.md '| Region | Value |'
has   06_tables_reference/docx2obsidian.md '| a \| b | either |'
has   06_tables_reference/docx2obsidian.md '| first paragraph<br>second paragraph | x |'
has   06_tables_reference/docx2obsidian.md 'coef $x_{1}$'

# doc 07 math repair (graded math + vertAlign + colour + cell-pipe table + code fence + hard break)
has   07_math_repair/pandoc-raw.md 'the sets $\mathbb{= \ Q}$ and'
has   07_math_repair/pandoc-raw.md '1^st^'
has   07_math_repair/pandoc-raw.md 'm^2^'
has   07_math_repair/pandoc-raw.md '$x\$'
has   07_math_repair/markitdown.md 'the sets $= Q$ and'
has   07_math_repair/markitdown.md 'keep m2, xT and H2O'
has   07_math_repair/markitdown.md '$x $'
has   07_math_repair/mammoth.md 'keep m2, xT and H2O'
has   07_math_repair/docx2obsidian.md 'the sets $= \ \mathbb{Q}$ and'
has   07_math_repair/docx2obsidian.md '$c_{i}$ follows value $x$ and $y = 2$ end.'
has   07_math_repair/docx2obsidian.md 'm<sup>2</sup>'
has   07_math_repair/docx2obsidian.md 'H<sub>2</sub>O'
has   07_math_repair/docx2obsidian.md 'the 1st and 2nd iterations keep m<sup>2</sup>'
# c_i is a TRUE OMML subscript and the c_i sentence is ONE flowing line (no
# hard break): ours renders $c_{i}$ with the trailing-space inline repaired to
# $x$; pandoc-raw keeps the broken $x\$, markitdown escapes the underscore
# (renders a literal c_i, no subscript) and keeps raw `$x $`, mammoth drops the
# equations; the old followsvalue glue is gone from every output
has   07_math_repair/pandoc-raw.md '$c_{i}$ follows value $x\$ and'
has   07_math_repair/markitdown.md '$c\_{i}$ follows value $x $ and'
has   07_math_repair/mammoth.md ' follows value  and  end'
for c in pandoc-raw markitdown mammoth docx2obsidian; do
  hasnt "07_math_repair/$c.md" 'followsvalue'
done
# cell DISPLAY math with raw pipes (fix_cell_display_math + Y4
# fix_cell_math_pipes): ours lands as a valid inline-$\vert$ GFM row;
# markitdown keeps $$..$$ + raw pipes (row split); pandoc-raw stays a grid
# table Obsidian cannot render; mammoth flattens. The Metric cell is the
# micrometer `5 µm`: Q4 fix_mu_in_math rewrites µ -> `\mu` WITH the BUG-MU-1
# guard space (a bare `\mu` + `m` lexes as the undefined control sequence
# `\mum` and KaTeX throws); the competitors pass raw µm (KaTeX renders it only
# via text-font fallback, no canonical macro).
has   07_math_repair/docx2obsidian.md '| $\vert x\vert$ | R | 1.0 | pipes | $5\ \mu m$ | $= \ \mathbb{P}$ |'
hasnt 07_math_repair/docx2obsidian.md '\mum'
has   07_math_repair/markitdown.md '| $$\left|x\right|$$ | R | 1.0 | pipes | $5 µm$ | $= P$ |'
has   07_math_repair/pandoc-raw.md '$5\ µm$'
has   07_math_repair/pandoc-raw.md '$\mathbb{= \ P}$'
has   07_math_repair/pandoc-raw.md '$$|x|$$'
hasnt 07_math_repair/pandoc-raw.md '| Sym | Set | Norm | Note | Metric | Sets |'
has   07_math_repair/mammoth.md 'Metric'
hasnt 07_math_repair/mammoth.md 'µ'
hasnt 07_math_repair/mammoth.md '| Sym |'
# VSCode-paste code line: ours fences it clean (mono beats colour rules:
# the mapped FFC000 string must NOT gain ** markers inside the fence)
has   07_math_repair/docx2obsidian.md '``` python'
has   07_math_repair/docx2obsidian.md 'def mse(y, yhat): return {"sq": (y - yhat)**2}  # MSE'
hasnt 07_math_repair/docx2obsidian.md '**"sq"**'
for c in pandoc-raw markitdown mammoth; do
  hasnt "07_math_repair/$c.md" '```'
done
# colour: TWO lines joined by a w:cr hard break carrying all three vault
# colours (orange->bold, cyan->highlight, red->strike): ours keeps the two
# lines adjacent (two-space break); pandoc-raw, markitdown and mammoth GLUE
# the break into a run-on ("recheck, review" on one line)
hasre 07_math_repair/docx2obsidian.md '^flag \*\*urgent recheck\*\*,  $'
has   07_math_repair/docx2obsidian.md '==review this figure==, retire ~~deprecated constant~~ now.'
has   07_math_repair/pandoc-raw.md 'flag urgent recheck, review this figure, retire deprecated constant now.'
has   07_math_repair/markitdown.md 'flag urgent recheck, review this figure, retire deprecated constant now.'
has   07_math_repair/mammoth.md 'flag urgent recheck, review this figure'
has   07_math_repair/pandoc-raw.md 'urgent recheck'
hasnt 07_math_repair/pandoc-raw.md '=='
hasnt 07_math_repair/pandoc-raw.md '~~'
has   07_math_repair/markitdown.md 'review this figure'
hasnt 07_math_repair/markitdown.md '=='
has   07_math_repair/mammoth.md 'deprecated constant'
hasnt 07_math_repair/mammoth.md '~~'

# doc 08 links map (graded links: resolvable + dangling)
has   08_links_map/pandoc-raw.md '(#deployment-notes)'
has   08_links_map/pandoc-raw.md '(#sec-gone)'
hasnt 08_links_map/pandoc-raw.md '[[#'
has   08_links_map/docx2obsidian.md '[[#Deployment Notes|the deployment notes]]'
has   08_links_map/docx2obsidian.md '[[#Notes|the alpha Notes]]'
has   08_links_map/docx2obsidian.md '[[#Release Checklist]]'
has   08_links_map/docx2obsidian.md '[the missing section](#sec-gone)'
for c in pandoc-raw markitdown mammoth docx2obsidian; do
  has "08_links_map/$c.md" "the web site"
  has "08_links_map/$c.md" "the other note"
done
for c in pandoc-raw markitdown docx2obsidian; do
  has "08_links_map/$c.md" "https://example.com/tools"
  has "08_links_map/$c.md" "other-note.docx"
done

# doc 09 clean office (fairness anchor: markitdown matches us on the table)
has   09_clean_office/markitdown.md '| Quarter | Revenue | Growth |'
has   09_clean_office/docx2obsidian.md '| Quarter | Revenue | Growth |'
hasnt 09_clean_office/pandoc-raw.md '| Quarter | Revenue | Growth |'
has   09_clean_office/mammoth.md 'Revenue'

# doc 10 colour notes (graded colour: 11 mapped runs + 1 unmapped stays plain)
has   10_colour_notes/pandoc-raw.md 'review first claim'
hasnt 10_colour_notes/pandoc-raw.md '=='
has   10_colour_notes/docx2obsidian.md '==review first claim=='
has   10_colour_notes/docx2obsidian.md '**style-driven alert**'
has   10_colour_notes/docx2obsidian.md '*paragraph-style aside*'
has   10_colour_notes/docx2obsidian.md 'unmapped blue text'
hasnt 10_colour_notes/docx2obsidian.md '**unmapped blue text**'

# doc 11 code blocks (graded fences: 3 blocks + 1 pseudo)
has   11_code_blocks/docx2obsidian.md 'def load(path):'
has   11_code_blocks/docx2obsidian.md 'def save(path, data):'
has   11_code_blocks/docx2obsidian.md '[!pseudo]'
has   11_code_blocks/docx2obsidian.md 'Note: the constant k counts the retry attempts.'
hasnt 11_code_blocks/pandoc-raw.md '```'
hasnt 11_code_blocks/markitdown.md '```'
hasnt 11_code_blocks/mammoth.md '```'

# doc 12 mixed project (second realistic mixed note)
has   12_mixed_project/pandoc-raw.md '$b\$'
has   12_mixed_project/pandoc-raw.md '\mathbb{= \ Q}'
has   12_mixed_project/markitdown.md '\hat{y}'
has   12_mixed_project/docx2obsidian.md 'cm<sup>3</sup>'
has   12_mixed_project/docx2obsidian.md 'the 3rd quarter'
has   12_mixed_project/docx2obsidian.md '[[#Benchmarks]]'
has   12_mixed_project/docx2obsidian.md '[^c610]: **Reviewer C:** Add the p99 number here.'
has   12_mixed_project/docx2obsidian.md '| coef $x_{1}$ | 0.5 |'
has   12_mixed_project/docx2obsidian.md '$$\bar{y} = \frac{1}{n}\sum_{i}^{}y_{i}$$'

# doc 13 notes batch (everything at once, second round)
has   13_notes_batch/pandoc-raw.md 'TOCentryGamma'
has   13_notes_batch/pandoc-raw.md '$$$'
has   13_notes_batch/docx2obsidian.md '[[#Alpha Section]]'
has   13_notes_batch/docx2obsidian.md '[the void](#sec-void)'
has   13_notes_batch/docx2obsidian.md '[^c620]: **Reviewer D:** Expand the alpha part.'
has   13_notes_batch/docx2obsidian.md '[^c621]: **Reviewer E:** Trim the beta part.'
hasnt 13_notes_batch/docx2obsidian.md 'TOCentryGamma'
has   13_notes_batch/docx2obsidian.md 'plain blue stays'
hasnt 13_notes_batch/docx2obsidian.md 'hardbreak here'
has   13_notes_batch/docx2obsidian.md '| multi line<br>second line | z |'
for c in pandoc-raw markitdown mammoth docx2obsidian; do
  has   "13_notes_batch/$c.md" "Kept insertion"
  hasnt "13_notes_batch/$c.md" "Gone deletion"
done

# headline numbers quoted in docs/COMPARISON.md must match the stored scorecard
python3 - <<'PY' || fail=1
import json
h = json.load(open("demo/SCORECARD.json"))["headline"]
want = {
    ("docx2obsidian", "wikilinks_pct"): 85.0,
    ("docx2obsidian", "gfm_tables_pct"): 100.0,
    ("docx2obsidian", "math_semantics_pct"): 100.0,
    ("docx2obsidian", "ordinals_clean_pct"): 100.0,
    ("markitdown", "gfm_tables_pct"): 82.5,
    ("markitdown", "math_preserved_pct"): 95.7,
    ("markitdown", "math_semantics_pct"): 64.6,
    ("markitdown", "ordinals_clean_pct"): 78.0,
    ("pandoc-raw", "math_preserved_pct"): 95.7,
    ("pandoc-raw", "math_semantics_pct"): 73.0,
    ("pandoc-raw", "ordinals_clean_pct"): 22.0,
    ("mammoth", "ordinals_clean_pct"): 78.0,
    ("mammoth", "math_preserved_pct"): 0.0,
}
bad = [(k, h[k[0]].get(k[1]), v) for k, v in want.items() if h[k[0]].get(k[1]) != v]
for k, got, exp in bad:
    print(f"SCORECARD MISMATCH {k}: stored {got}, COMPARISON.md claims {exp}")
if bad:
    raise SystemExit(1)
print("SCORECARD headline matches COMPARISON.md claims")
PY

[ $fail -eq 0 ] && echo "ALL CLAIMS VERIFIED against stored outputs" || echo "CLAIM VERIFICATION FAILED"
exit $fail
