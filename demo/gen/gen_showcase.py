#!/usr/bin/env python3
r"""Synthetic showcase .docx generator for the competitive comparison.

Builds the thirteen demo documents in ../docs/ plus ../docs/manifest.json
(the ground truth the scorecard measures against). Every document is 100%
synthetic — no real-world corpus content, names or counts appear anywhere.

Docs 01-05 are the original all-or-nothing showcases (each feature present
exactly once). Docs 06-13 add PARTIAL difficulty: many objects per doc with
mixed shapes (plain / multi-paragraph / merged / cell-math / pipe-containing
tables, pandoc-clean vs repair-class math regions, resolvable vs dangling
links, a fairness-anchor clean office doc) so graded per-object metrics
produce intermediate percentages instead of only 0 % and 100 %.

Method (same raw-XML techniques as testfixtures/gen/gen_fixtures.py):
pandoc authors the base docx from markdown (headings, tables, math -> OMML,
lists, links); constructs pandoc cannot emit (direct run colours, named
coloured styles, OMML font-script runs, hard w:cr breaks, lettered numbering,
TOC fields, Word comments, tracked changes) are spliced into the OOXML
directly.

Reproduce:  python3 gen_showcase.py        (writes ../docs/*.docx + manifest)
            python3 gen_showcase.py 07_math_repair   (targeted regen: rebuilds
            only that doc and merges its entry into the existing manifest)
Requires:   pandoc on PATH. Regeneration is version-tolerant and verified on
            both pandoc 3.11 and 3.14 (the release pin): the doc 04/05 heading
            splices anchor structurally on the heading RUN (byte-identical
            across versions), not on a version-exact paragraph string — 3.11
            puts its own heading bookmarks outside the paragraph, 3.14 inside.
            The stored outputs were produced under 3.14; regenerating under
            3.11 yields docs whose conversions differ only by texmath's
            \widehat -> \hat canonicalisation (the documented 3.11 -> 3.14
            delta), and the competitor-visible failure shapes hold on both.

The generator self-verifies: after building each doc it runs
`pandoc -t markdown --wrap=none` and asserts the intended competitor-visible
shapes are present (grid-table borders, jammed $$, dropped colour, ...), so a
silent pandoc change that removes a failure shape fails loudly here.
"""
import json
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUTDIR = HERE.parent / "docs"

# ---- OOXML namespaces (same set gen_fixtures.py declares on spliced parts) --
NS_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS_M = "http://schemas.openxmlformats.org/officeDocument/2006/math"
NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_WP = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
NS_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
NS_PIC = "http://schemas.openxmlformats.org/drawingml/2006/picture"
NS_V = "urn:schemas-microsoft-com:vml"
NS_O = "urn:schemas-microsoft-com:office:office"
DECL = (f'xmlns:w="{NS_W}" xmlns:m="{NS_M}" xmlns:r="{NS_R}" xmlns:wp="{NS_WP}" '
        f'xmlns:a="{NS_A}" xmlns:pic="{NS_PIC}" xmlns:v="{NS_V}" xmlns:o="{NS_O}"')


class Docx:
    """In-memory docx zip; entries dict name -> bytes (gen_fixtures.py mirror)."""

    def __init__(self, entries):
        self.entries = dict(entries)

    @classmethod
    def from_bytes(cls, b):
        with zipfile.ZipFile(__import__("io").BytesIO(b)) as z:
            return cls({n: z.read(n) for n in z.namelist()})

    @classmethod
    def from_md(cls, md):
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            (tdp / "in.md").write_text(md, encoding="utf-8")
            subprocess.run(["pandoc", "in.md", "-t", "docx", "-o", "out.docx"],
                           cwd=tdp, check=True)
            return cls.from_bytes((tdp / "out.docx").read_bytes())

    def save(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            for name, data in self.entries.items():
                z.writestr(name, data)

    def doc(self):
        return self.entries["word/document.xml"].decode("utf-8")

    def set_doc(self, xml):
        self.entries["word/document.xml"] = xml.encode("utf-8")

    def insert_in_body(self, fragment):
        d = self.doc()
        i = d.rindex("</w:body>")
        self.set_doc(d[:i] + fragment + d[i:])

    def add_style(self, style_xml):
        name = "word/styles.xml"
        x = self.entries[name].decode("utf-8")
        self.entries[name] = x.replace("</w:styles>", style_xml + "</w:styles>").encode("utf-8")


# ---- run/paragraph builders --------------------------------------------------
def para(*runs, pstyle=None):
    ppr = f'<w:pPr><w:pStyle w:val="{pstyle}"/></w:pPr>' if pstyle else ""
    return f'<w:p {DECL}>{ppr}{"".join(runs)}</w:p>'


def run(text, color=None, font=None, props=""):
    rpr = ""
    if color or font or props:
        rpr = "<w:rPr>"
        if font:
            rpr += f'<w:rFonts w:ascii="{font}" w:hAnsi="{font}"/>'
        if color:
            rpr += f'<w:color w:val="{color}"/>'
        rpr += props + "</w:rPr>"
    return f'<w:r>{rpr}<w:t xml:space="preserve">{text}</w:t></w:r>'


def styled_run(text, rstyle):
    return (f'<w:r><w:rPr><w:rStyle w:val="{rstyle}"/></w:rPr>'
            f'<w:t xml:space="preserve">{text}</w:t></w:r>')


def sup(text):
    return (f'<w:r><w:rPr><w:vertAlign w:val="superscript"/></w:rPr>'
            f'<w:t xml:space="preserve">{text}</w:t></w:r>')


def cr():
    return "<w:r><w:cr/></w:r>"


def omml(inner, display=True):
    if display:
        return f'<w:p {DECL}><m:oMathPara><m:oMath>{inner}</m:oMath></m:oMathPara></w:p>'
    return (f'<w:p {DECL}><m:oMath>{inner}</m:oMath></w:p>')


def mr(t):
    return f'<m:r><m:t>{t}</m:t></m:r>'


def mr_scr(t, scr):
    """Math run carrying an OMML script (font-macro) property — the shape Word
    writes for double-struck etc. When the run text is a whole phrase pandoc
    emits \\mathbb{<phrase>} and KaTeX silently drops the font."""
    return (f'<m:r><m:rPr><m:scr m:val="{scr}"/></m:rPr><m:t>{t}</m:t></m:r>')


def hyperlink(anchor, text):
    return (f'<w:hyperlink w:anchor="{anchor}" w:history="1">'
            f'<w:r><w:t xml:space="preserve">{text}</w:t></w:r></w:hyperlink>')


def bookmark(bid, name, text, pstyle=None):
    ppr = f'<w:pPr><w:pStyle w:val="{pstyle}"/></w:pPr>' if pstyle else ""
    return (f'<w:p {DECL}>{ppr}<w:bookmarkStart w:id="{bid}" w:name="{name}"/>'
            f'<w:r><w:t xml:space="preserve">{text}</w:t></w:r>'
            f'<w:bookmarkEnd w:id="{bid}"/></w:p>')


def bookmark_heading(d, style, text, bid, name, occurrence=1, expect=None):
    """Wrap the run carrying exactly `text` in the `occurrence`-th paragraph
    styled `style` in a bookmark (the shape Word itself uses for link targets).

    Version-tolerant by construction: pandoc 3.11 emits heading paragraphs bare
    (its own heading bookmarks sit outside the paragraph) while 3.14 wraps the
    heading content in a bookmarkStart/bookmarkEnd pair inside it. The heading
    RUN element is byte-identical in both, so the splice anchors structurally on
    the run within the styled paragraph instead of a version-exact
    whole-paragraph string.
    """
    run_xml = f'<w:r><w:t xml:space="preserve">{text}</w:t></w:r>'
    para_re = re.compile(r'<w:p(?: [^>]*)?>(?:(?!</w:p>).)*?</w:p>', re.S)
    style_re = re.compile(rf'<w:pStyle w:val="{style}"\s*/>')
    hits = [m for m in para_re.finditer(d.doc())
            if style_re.search(m.group(0)) and run_xml in m.group(0)]
    if expect is not None:
        assert len(hits) == expect, (
            f"expected {expect} '{text}' headings styled {style}, found {len(hits)}")
    assert len(hits) >= occurrence, f"heading '{text}' #{occurrence} not found"
    m = hits[occurrence - 1]
    doc = d.doc()
    spliced = m.group(0).replace(
        run_xml,
        f'<w:bookmarkStart w:id="{bid}" w:name="{name}"/>{run_xml}'
        f'<w:bookmarkEnd w:id="{bid}"/>', 1)
    d.set_doc(doc[:m.start()] + spliced + doc[m.end():])


LETTERED_ABSTRACT = (
    '<w:abstractNum w:abstractNumId="950">'
    '<w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="lowerLetter"/>'
    '<w:lvlText w:val="%1."/><w:lvlJc w:val="left"/></w:lvl></w:abstractNum>'
    '<w:num w:numId="950"><w:abstractNumId w:val="950"/></w:num>')


def lettered_items(d, texts):
    """Paragraphs in a lowerLetter Word list (pandoc renders these as fake
    `a.` enumerations GFM does not treat as a list)."""
    num_name = "word/numbering.xml"
    x = d.entries[num_name].decode("utf-8")
    d.entries[num_name] = x.replace("</w:numbering>",
                                    LETTERED_ABSTRACT + "</w:numbering>").encode("utf-8")
    frag = ""
    for t in texts:
        frag += (f'<w:p {DECL}><w:pPr><w:numPr><w:ilvl w:val="0"/>'
                 f'<w:numId w:val="950"/></w:numPr></w:pPr>'
                 f'<w:r><w:t xml:space="preserve">{t}</w:t></w:r></w:p>')
    d.insert_in_body(frag)


def anchor_comment(d, text, cid):
    """Wrap the pandoc run carrying exactly `text` in a comment range (real
    Word shape, gen_fixtures.py technique)."""
    run_xml = f'<w:r><w:t xml:space="preserve">{text}</w:t></w:r>'
    doc = d.doc()
    assert run_xml in doc, f"comment anchor not found: {text!r}"
    d.set_doc(doc.replace(
        run_xml,
        f'<w:commentRangeStart w:id="{cid}"/>{run_xml}'
        f'<w:commentRangeEnd w:id="{cid}"/>'
        f'<w:r><w:rPr><w:rStyle w:val="CommentReference"/></w:rPr>'
        f'<w:commentReference w:id="{cid}"/></w:r>', 1))


def add_comments(d, comments):
    """comments = [(id, author, initials, [paragraph texts])]"""
    body = ""
    for cid, author, initials, paras in comments:
        ps = "".join(f'<w:p><w:r><w:t xml:space="preserve">{p}</w:t></w:r></w:p>'
                     for p in paras)
        body += (f'<w:comment w:id="{cid}" w:author="{author}" w:initials="{initials}" '
                 f'w:date="2026-06-01T10:00:00Z">{ps}</w:comment>')
    d.entries["word/comments.xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:comments {DECL}>{body}</w:comments>').encode("utf-8")


def toc_field(entries):
    """SDT TOC with fldChar begin/separate/end and cached hyperlink entries
    (entries = [(style, cached_text, page, anchor)])."""
    paras = ""
    for style, text, page, anchor in entries:
        paras += (
            f'<w:p><w:pPr><w:pStyle w:val="{style}"/></w:pPr>'
            f'<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
            f'<w:r><w:instrText xml:space="preserve"> TOC \\o "1-3" \\h \\z \\u </w:instrText></w:r>'
            f'<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
            f'<w:hyperlink w:anchor="{anchor}" w:history="1">'
            f'<w:r><w:t xml:space="preserve">{text}</w:t></w:r><w:r><w:tab/></w:r>'
            f'<w:r><w:t>{page}</w:t></w:r></w:hyperlink>'
            f'<w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>')
    return (
        f'<w:sdt {DECL}><w:sdtPr><w:docPartObj><w:docPartGallery w:val="Table of Contents"/>'
        f'<w:docPartUnique/></w:docPartObj></w:sdtPr><w:sdtContent>'
        f'<w:p><w:pPr><w:pStyle w:val="TOCHeading"/></w:pPr><w:r><w:t>Contents</w:t></w:r></w:p>'
        f'{paras}</w:sdtContent></w:sdt>')


def insert_toc(d, entries):
    doc = d.doc()
    i = doc.index("<w:body>") + len("<w:body>")
    d.set_doc(doc[:i] + toc_field(entries) + doc[i:])


# ---- raw-OOXML table builders -------------------------------------------------
# pandoc's docx writer only ever emits uniform single-paragraph tables; these
# builders splice the shapes real Word notes contain: marked header rows,
# multi-paragraph cells, horizontal (gridSpan) and vertical (vMerge) merges,
# OMML inside cells, and cell text carrying a literal pipe character.

def ssub(base, sub):
    """Real OMML subscript structure (NOT literal 'x_{1}' text)."""
    return (f'<m:sSub><m:e><m:r><m:t>{base}</m:t></m:r></m:e>'
            f'<m:sub><m:r><m:t>{sub}</m:t></m:r></m:sub></m:sSub>')


def tcell(text, props=""):
    return (f'<w:tc><w:tcPr>{props}</w:tcPr>'
            f'<w:p><w:r><w:t xml:space="preserve">{text}</w:t></w:r></w:p></w:tc>')


def tcell_multi(texts, props=""):
    ps = "".join(f'<w:p><w:r><w:t xml:space="preserve">{t}</w:t></w:r></w:p>'
                 for t in texts)
    return f'<w:tc><w:tcPr>{props}</w:tcPr>{ps}</w:tc>'


def tcell_math(prefix, omml_inner, props=""):
    return (f'<w:tc><w:tcPr>{props}</w:tcPr>'
            f'<w:p><w:r><w:t xml:space="preserve">{prefix}</w:t></w:r>'
            f'<m:oMath>{omml_inner}</m:oMath></w:p></w:tc>')


def ttbl(rows, ncols, borders="grid"):
    """rows = list of rows; each row = list of prebuilt tcell() strings."""
    bd = {"grid": '<w:top w:val="single"/><w:left w:val="single"/>'
                  '<w:bottom w:val="single"/><w:right w:val="single"/>'
                  '<w:insideH w:val="single"/><w:insideV w:val="single"/>',
          "simple": '<w:top w:val="single"/><w:bottom w:val="single"/>'
                    '<w:insideH w:val="single"/>',
          "none": ""}[borders]
    grid = "".join('<w:gridCol w:w="1500"/>' for _ in range(ncols))
    trs = ""
    for i, r in enumerate(rows):
        trpr = "<w:trPr><w:tblHeader/></w:trPr>" if i == 0 else ""
        trs += f"<w:tr>{trpr}" + "".join(r) + "</w:tr>"
    return (f'<w:tbl {DECL}><w:tblPr><w:tblW w:w="0" w:type="auto"/>'
            f'<w:tblBorders>{bd}</w:tblBorders></w:tblPr>'
            f'<w:tblGrid>{grid}</w:tblGrid>{trs}</w:tbl>')


def spacer():
    return f'<w:p {DECL}><w:r><w:t xml:space="preserve"> </w:t></w:r></w:p>'


# ===========================================================================
# SHOWCASE DOCUMENTS
# ===========================================================================
def doc_colour_semantics():
    d = Docx.from_md("# Colour Semantics\n\n"
                     "A study note using colour to carry meaning.\n")
    d.add_style('<w:style w:type="character" w:styleId="AlertText">'
                '<w:name w:val="Alert Text"/><w:basedOn w:val="DefaultParagraphFont"/>'
                '<w:uiPriority w:val="99"/><w:rPr><w:color w:val="FFC000"/></w:rPr></w:style>')
    d.add_style('<w:style w:type="paragraph" w:styleId="OliveAside">'
                '<w:name w:val="Olive Aside"/><w:basedOn w:val="Normal"/>'
                '<w:uiPriority w:val="99"/><w:rPr><w:color w:val="808000"/></w:rPr></w:style>')
    d.insert_in_body(
        para(run("review this claim", color="00FFFF"))
        + para(run("key result", color="FFC000"))
        + para(run("deprecated API", color="FF0000"))
        + para(run("aside note", color="808000"))
        + para(styled_run("style-driven emphasis", "AlertText"))
        + para(run("paragraph-style aside"), pstyle="OliveAside")
        + para(run("before "), run("middle highlight", color="00FFFF"),
               run(" after")))
    truth = {
        "colors": {
            "highlight": ["review this claim", "middle highlight"],
            "bold": ["key result", "style-driven emphasis"],
            "strike": ["deprecated API"],
            "italic": ["aside note", "paragraph-style aside"],
        },
    }
    checks = {
        "colour text survives plain (no markers)": "review this claim",
        "orange text survives plain": "key result",
        "pstyle colour survives plain": "paragraph-style aside",
    }
    return d, truth, checks


def doc_math_notes():
    d = Docx.from_md(
        "# Math Notes\n\n"
        "Solve $a x^2 + b x + c = 0$ for real $a \\ne 0$.\n\n"
        "$$x = \\frac{-b \\pm \\sqrt{b^2 - 4ac}}{2a}$$\n")
    d.insert_in_body(
        # matrix (OMML m:m)
        omml('<m:m><m:mr><m:e>' + mr("a") + '</m:e><m:e>' + mr("b")
             + '</m:e></m:mr><m:mr><m:e>' + mr("c") + '</m:e><m:e>' + mr("d")
             + '</m:e></m:mr></m:m>')
        # double-struck font-macro MISUSE: whole phrase inside \mathbb
        + omml(mr_scr("= P", "double-struck"))
        # legitimate single-letter double-struck
        + omml(mr_scr("R", "double-struck"))
        # accents: hat + bar (vector)
        + omml('<m:acc><m:accPr><m:chr m:val="\u0302"/></m:accPr><m:e>'
               + mr("v") + '</m:e></m:acc>')
        + omml('<m:bar><m:barPr><m:pos m:val="top"/></m:barPr><m:e>'
               + mr("AB") + '</m:e></m:bar>')
        # jammed display: oMathPara + inline oMath + prose in ONE paragraph
        # -> pandoc emits `$$a + b$$$c_i$ follows` (delimiter jam)
        + f'<w:p {DECL}><m:oMathPara><m:oMath>' + mr("a+b") + '</m:oMath></m:oMathPara>'
          '<m:oMath>' + mr("c_i") + '</m:oMath>'
          '<w:r><w:t xml:space="preserve"> follows</w:t></w:r></w:p>'
        # ordinal superscripts (Word auto-formatting artefact)
        + para(run("the 1"), sup("st"), run(" case, the 2"), sup("te"),
               run(" iteration.")))
    truth = {
        "math_objects": 0,   # computed from the OMML in main()
        "math_semantics": ["\\mathbb{P}", "\\mathbb{R}", "\\hat{v}",
                           "\\overline{AB}", "\\begin{matrix}", "\\frac",
                           "\\sqrt"],
        "ordinals": ["1st", "2te"],
    }
    checks = {
        "mathbb misuse present": "\\mathbb{= \\ P}",
        "display jam present": "$$$",
        "ordinals raw": "1^st^",
        "matrix present": "\\begin{matrix}",
    }
    return d, truth, checks


def doc_code_pseudo():
    d = Docx.from_md("# Code and Pseudocode\n\n"
                     "The solver, in Consolas:\n")
    consolas = {"font": "Consolas"}
    courier = {"font": "Courier New"}
    d.insert_in_body(
        # Consolas code block (4 lines)
        para(run("def solve(n):", **consolas))
        + para(run("    total = 0", **consolas))
        + para(run("    for k in range(n):", **consolas))
        + para(run("        total += k", **consolas))
        + para(run("Plain paragraph between the blocks.", color=None))
        # Courier + math pseudocode -> [!pseudo] callout
        + f'<w:p {DECL}><w:r><w:rPr><w:rFonts w:ascii="Courier New" w:hAnsi="Courier New"/></w:rPr>'
          f'<w:t xml:space="preserve">loop </w:t></w:r>'
          f'<m:oMath>' + mr("i = 1..n") + '</m:oMath>'
          '<w:r><w:rPr><w:rFonts w:ascii="Courier New" w:hAnsi="Courier New"/></w:rPr>'
          '<w:t xml:space="preserve"> : accumulate</w:t></w:r></w:p>'
        + para(run("end loop", **courier))
        + para(run("A normal paragraph separates the blocks."))
        # mono-styled PROSE annotation (should NOT end up fenced)
        + para(run("Note: the constant c denotes the speed of light in vacuum.",
                   **consolas)))
    truth = {
        "fences": 1,
        "pseudo_callouts": 1,
        "unfenced_prose": ["Note: the constant c denotes the speed of light in vacuum."],
        "code_lines": ["def solve(n):", "total += k"],
    }
    checks = {
        "code lines survive plain": "def solve(n):",
        "pseudo line survives plain": "end loop",
    }
    return d, truth, checks


def doc_structure():
    d = Docx.from_md(
        "# Structure Doc\n\n"
        "## Notes\n\n"
        "First notes section.\n\n"
        "## Notes\n\n"
        "Duplicate heading section.\n\n"
        "| Region | Value |\n|--------|-------|\n"
        "| North  | 12    |\n| South  | 7     |\n\n"
        "| Item | Qty | Unit |\n|------|-----|------|\n"
        "| Bolt | 4   | mm   |\n| Nut  | 8   | mm   |\n")
    # bookmarked heading target + internal link to it (duplicate heading text:
    # the bookmark, not the slug, disambiguates — version-tolerant splice)
    bookmark_heading(d, "Heading2", "Notes", 80, "sec-notes-alpha", expect=2)
    d.insert_in_body(
        para(run("see "), hyperlink("sec-notes-alpha", "the Notes section"),
             run(" above."))
        # hard break via w:cr (Shift+Enter legacy shape) -> pandoc glues
        + para(run("line one"), cr(), run("line two"))
        # tracked changes
        + f'<w:p {DECL}><w:r><w:t xml:space="preserve">Tracked: </w:t></w:r>'
          f'<w:ins w:id="120" w:author="Reviewer A" w:date="2026-06-01T10:00:00Z">'
          f'<w:r><w:t>Accepted insertion.</w:t></w:r></w:ins>'
          f'<w:del w:id="121" w:author="Reviewer A" w:date="2026-06-01T10:00:00Z">'
          f'<w:r><w:delText xml:space="preserve"> Deleted material.</w:delText></w:r></w:del></w:p>'
        # TOC field with cached entries
        + toc_field([("TOC1", "TOCentryAlpha", "1", "sec-notes-alpha"),
                     ("TOC2", "TOCentryBeta", "2", "structure-doc")]))
    lettered_items(d, ["First lettered item", "Second lettered item"])
    anchor_comment(d, "First notes section.", 600)
    add_comments(d, [(600, "Reviewer A", "RA", ["Check the derivation here."])])
    truth = {
        "tables": 2,
        "wikilinks": ["the Notes section"],
        "comments": ["Check the derivation here."],
        "toc_entries": ["TOCentryAlpha", "TOCentryBeta"],
        "tracked": {"inserted": ["Accepted insertion."],
                    "deleted": ["Deleted material."]},
        "hardbreaks": [["line one", "line two"]],
        "lettered": ["First lettered item", "Second lettered item"],
    }
    checks = {
        "NOT:GFM pipe header": "| Region | Value |",
        "table cells survive": "North",
        "toc cached entries leak": "TOCentryAlpha",
        "NOT:comment body dropped by pandoc": "Check the derivation here.",
        "NOT:deleted text silently gone": "Deleted material.",
        "inserted text accepted": "Accepted insertion.",
        "hard break glued": "line oneline two",
        "lettered list fake": "a.",
        "dead anchor link": "(#notes)",
    }
    return d, truth, checks


def doc_mixed_note():
    d = Docx.from_md(
        "# Regression Notes\n\n"
        "Model: $y = X\\beta + \\varepsilon$, fitted by least squares.\n\n"
        "$$\\hat{\\beta} = (X^\\top X)^{-1} X^\\top y$$\n\n"
        "| Predictor | Coef | Std err |\n|-----------|------|---------|\n"
        "| Intercept | 2.1  | 0.4     |\n| Slope     | 0.8  | 0.1     |\n\n"
        "See the diagnostics section.\n\n"
        "## Diagnostics\n\n"
        "Residual plot looks fine.\n")
    bookmark_heading(d, "Heading2", "Diagnostics", 81, "sec-diagnostics", expect=1)
    d.insert_in_body(
        para(run("orange follow-up", color="FFC000"), run(" and "),
             run("cyan emphasis", color="00FFFF"), run(" in one line."))
        + para(run("red deprecation", color="FF0000"))
        + para(run("quick ", font="Consolas"), run("fit(x, y)", font="Consolas"),
               run(" call", font="Consolas"))
        + para(run("the 1"), sup("st"), run(" observation"))
        + para(run("hard"), cr(), run("break pair"))
        + para(run("see "), hyperlink("sec-diagnostics", "Diagnostics")))
    anchor_comment(d, "Residual plot looks fine.", 601)
    add_comments(d, [(601, "Reviewer B", "RB", ["Add the R-squared here."])])
    truth = {
        "colors": {
            "highlight": ["cyan emphasis"],
            "bold": ["orange follow-up"],
            "strike": ["red deprecation"],
        },
        "math_objects": 2,
        "tables": 1,
        "wikilinks": ["Diagnostics"],
        "comments": ["Add the R-squared here."],
        "hardbreaks": [["hard", "break pair"]],
        "ordinals": ["1st"],
        "fences": 1,
    }
    checks = {
        "colour dropped": "cyan emphasis",
        "ordinal raw": "1^st^",
        "hard break glued": "hardbreak pair",
        "dead anchor": "(#diagnostics)",
    }
    return d, truth, checks


def doc_tables_reference():
    """Nine tables in three shape families: plain, structurally hard (multi-
    paragraph / merged), content-hard (cell math / literal pipes)."""
    d = Docx.from_md("# Tables Reference\n\n"
                     "A conversion reference: nine small synthetic tables.\n")
    # -- family 1: three plain single-line grid tables
    d.insert_in_body(
        ttbl([[tcell("Region"), tcell("Value")],
              [tcell("North"), tcell("12")],
              [tcell("South"), tcell("7")]], 2) + spacer()
        + ttbl([[tcell("Port"), tcell("Service")],
                [tcell("8080"), tcell("gateway")],
                [tcell("5432"), tcell("database")]], 2) + spacer()
        + ttbl([[tcell("Day"), tcell("Load")],
                [tcell("Mon"), tcell("0.42")]], 2) + spacer())
    # -- family 2: structural edge cases (simple borders)
    d.insert_in_body(
        ttbl([[tcell("Item"), tcell("Detail")],
              [tcell_multi(["first paragraph", "second paragraph"]),
               tcell("x")]], 2, borders="simple") + spacer()
        + ttbl([[tcell("Merged header", props='<w:gridSpan w:val="2"/>')],
                [tcell("left"), tcell("right")]], 2) + spacer()
        + ttbl([[tcell("VMerge top", props='<w:vMerge w:val="restart"/>'),
                 tcell("r1")],
                [tcell("", props='<w:vMerge/>'), tcell("r2")]], 2,
               borders="simple") + spacer())
    # -- family 3: content edge cases (cell math, literal pipes)
    d.insert_in_body(
        ttbl([[tcell("Name"), tcell("Value")],
              [tcell_math("coef ", ssub("x", "1")), tcell("3")]], 2) + spacer()
        + ttbl([[tcell("Pattern"), tcell("Matches")],
                [tcell("a | b"), tcell("either")],
                [tcell("x | y | z"), tcell("any of three")]], 2) + spacer()
        + ttbl([[tcell("Formula"), tcell("Result")],
                [tcell_math("", ssub("p", "in")),
                 tcell_math("", '<m:f><m:num><m:r><m:t>a+b</m:t></m:r></m:num>'
                                '<m:den><m:r><m:t>2</m:t></m:r></m:den></m:f>')],
                [tcell("mean"), tcell("ok")]], 2) + spacer())
    truth = {"tables": 9}
    checks = {
        "NOT:grid/simple tables not GFM": "| Region | Value |",
        "multiline cell becomes grid borders": "+---",
        "cell math survives in pandoc": "$x_{1}$",
        "pipe cell escaped by pandoc": "a \\| b",
        "table cells survive": "VMerge top",
    }
    return d, truth, checks


def doc_math_repair():
    """Math regions split between pandoc-clean and repair-class shapes,
    written MAXIMALLY COMPACT: every region inline in flowing prose except
    the `$$$` jam (the one repair class that genuinely needs display
    layout). Same repair-class shapes the scorecard measures (font-macro
    misuse, the jam, the trailing-space inline)."""
    d = Docx.from_md(
        "Solve $a x^2 + b x + c = 0$ for real $a \\ne 0$ yields "
        "$x = \\frac{-b \\pm \\sqrt{b^2 - 4ac}}{2a}$.\n")

    def imath(inner):
        return f'<m:oMath>{inner}</m:oMath>'

    nary = ('<m:nary><m:naryPr><m:chr m:val="\u2211"/>'
            '<m:limLoc m:val="undOvr"/></m:naryPr>'
            '<m:sub><m:r><m:t>i=1</m:t></m:r></m:sub>'
            '<m:sup><m:r><m:t>n</m:t></m:r></m:sup>'
            '<m:e><m:r><m:t>x</m:t></m:r></m:e></m:nary>')
    hat = ('<m:acc><m:accPr><m:chr m:val="\u0302"/></m:accPr><m:e>'
           + mr("v") + '</m:e></m:acc>')
    bar = ('<m:bar><m:barPr><m:pos m:val="top"/></m:barPr><m:e>'
           + mr("AB") + '</m:e></m:bar>')
    d.insert_in_body(
        # one flowing sentence: clean inline sum + repair-class font-macro
        # misuse + legitimate double-struck + accents, all inline
        f'<w:p {DECL}><w:r><w:t xml:space="preserve">The series </w:t></w:r>'
        + imath(nary)
        + '<w:r><w:t xml:space="preserve"> bounds samples, the sets </w:t></w:r>'
        + imath(mr_scr("= Q", "double-struck"))
        + '<w:r><w:t xml:space="preserve"> and </w:t></w:r>'
        + imath(mr_scr("R", "double-struck"))
        + '<w:r><w:t xml:space="preserve">; </w:t></w:r>'
        + imath(hat)
        + '<w:r><w:t xml:space="preserve"> and </w:t></w:r>'
        + imath(bar)
        + '<w:r><w:t xml:space="preserve"> carry accents.</w:t></w:r></w:p>'
        # c_i inline subscript (REAL OMML sSub) + the trailing-space inline
        # (breaks $-pairing) in ONE flowing sentence, NO hard break: ours
        # renders it as a single line with the `$x $` shape repaired
        + f'<w:p {DECL}><m:oMath>' + ssub("c", "i") + '</m:oMath>'
          '<w:r><w:t xml:space="preserve"> follows value </w:t></w:r>'
          '<m:oMath><m:r><m:t>x </m:t></m:r></m:oMath>'
          '<w:r><w:t xml:space="preserve"> and </w:t></w:r>'
          + imath(mr("y=2")) +
          '<w:r><w:t xml:space="preserve"> end.</w:t></w:r></w:p>'
        # repair classes in one compact table: the Sym cell carries DISPLAY
        # math with raw pipes (fix_cell_display_math + fix_cell_math_pipes),
        # the Metric cell the relatable micrometer `5 µm` (Q4 fix_mu_in_math:
        # ours -> `\mu m` — the BUG-MU-1 token guard emits the terminating
        # space so µ+m cannot glue into the undefined `\mum`; competitors pass
        # raw µm), the Sets cell a font-macro misuse
        # (ours unwraps = P -> = \mathbb{P}, markitdown flattens, pandoc
        # keeps the broken group)
        + ttbl([[tcell("Sym"), tcell("Set"), tcell("Norm"), tcell("Note"),
                 tcell("Metric"), tcell("Sets")],
                ['<w:tc><w:tcPr></w:tcPr><w:p><m:oMathPara><m:oMath>'
                 '<m:d><m:dPr><m:begChr m:val="|"/>'
                 '<m:endChr m:val="|"/></m:dPr><m:e>'
                 + mr("x") + '</m:e></m:d></m:oMath></m:oMathPara></w:p></w:tc>',
                 tcell("R"), tcell("1.0"), tcell("pipes"),
                 tcell_math("", mr("5 \u00b5m")),
                 tcell_math("", mr_scr("= P", "double-struck"))]], 6)
        # one flowing vertAlign line: ordinals (must be cleaned) + genuine
        # super/subscripts (must survive)
        + para(run("the 1"), sup("st"), run(" and 2"), sup("nd"),
               run(" iterations keep m"), sup("2"),
               run(", x"), sup("T"), run(" and H"),
               run("2", props='<w:vertAlign w:val="subscript"/>'),
               run("O."))
        # code: ONE long Consolas line styled like a VSCode paste (blue
        # keyword, orange string, gray comment - the FFC000 string is a
        # MAPPED colour, so this also proves mono classification wins over
        # the colour rules inside the block)
        + para(run("def", font="Consolas", color="0000FF"),
               run(' mse(y, yhat): return {', font="Consolas"),
               run('"sq"', font="Consolas", color="FFC000"),
               run(": (y - yhat)**2}  ", font="Consolas"),
               run("# MSE", font="Consolas", color="808080"))
        # colour: all three vault colours (orange = important, cyan =
        # review, red = deprecated) on TWO lines joined by a w:cr hard
        # break (relocated from the c_i sentence): ours keeps the two
        # lines adjacent (two-space break), pandoc-raw/markitdown/mammoth
        # glue them into a run-on ("recheck, review" on one line)
        + para(run("flag "), run("urgent recheck", color="FFC000"),
               run(", "), cr(), run("review this figure", color="00FFFF"),
               run(", retire "), run("deprecated constant", color="FF0000"),
               run(" now.")))
    truth = {
        "math_objects": 0,   # computed from the OMML in main()
        "math_semantics": ["\\mathbb{Q}", "\\mathbb{R}", "\\mathbb{P}",
                           "\\hat{v}", "\\overline{AB}", "\\frac", "\\sqrt",
                           "\\sum", "\\mu"],
        "ordinals": ["1st", "2nd"],
        "superscripts": [["m", "2"], ["x", "T"]],
        "subscripts": [["H", "2"]],
        "tables": 1,
        "fences": 1,
        "hardbreaks": [["flag **urgent recheck**,",
                        "==review this figure==, retire ~~deprecated constant~~ now."]],
        "colors": {
            "bold": ["urgent recheck"],
            "highlight": ["review this figure"],
            "strike": ["deprecated constant"],
        },
    }
    checks = {
        "mathbb misuse present": "\\mathbb{= \\ Q}",
        "ordinals raw": "1^st^",
        "genuine superscript kept by pandoc": "m^2^",
        "trailing-space math shape": "$x\\$",
        "sum present": "\\sum",
        "fraction inline shape": "\\frac",
        "subscript shape": "c_{i}",
        "micro raw shape": "\u00b5m",
        "cell misuse shape": "\\mathbb{= \\ P}",
        "cell display math shape": "$$|x|$$",
        "merged c_i line (no break)": "follows value",
        "hard break glued (colour line)": "recheck, review",
        "table survives": "Sym",
        "code lines survive plain": "def mse(y, yhat):",
        "NOT:code fence in pandoc": "```",
        "colour text survives plain (no markers)": "review this figure",
        "orange text survives plain": "urgent recheck",
        "red text survives plain": "deprecated constant",
        "NOT:highlight marker in pandoc": "==",
        "NOT:strike marker in pandoc": "~~",
    }
    return d, truth, checks


def doc_links_map():
    """Internal links: resolvable (titled, exact, duplicate-heading) plus one
    dangling bookmark, plus external web and cross-document links."""
    d = Docx.from_md(
        "# Links Map\n\n"
        "## Deployment Notes\n\n"
        "Deploy on Friday.\n\n"
        "## Notes\n\n"
        "First notes section.\n\n"
        "## Notes\n\n"
        "Duplicate heading section.\n\n"
        "## Release Checklist\n\n"
        "Ship it.\n\n"
        "See [the web site](https://example.com/tools) and "
        "[the other note](other-note.docx) for context.\n")
    bookmark_heading(d, "Heading2", "Deployment Notes", 90, "sec-deploy",
                     expect=1)
    bookmark_heading(d, "Heading2", "Notes", 91, "sec-notes-first", expect=2,
                     occurrence=1)
    bookmark_heading(d, "Heading2", "Release Checklist", 92, "sec-checklist",
                     expect=1)
    d.insert_in_body(
        para(run("titled link: "),
             hyperlink("sec-deploy", "the deployment notes"), run("."))
        + para(run("duplicate heading: "),
               hyperlink("sec-notes-first", "the alpha Notes"), run("."))
        + para(run("exact-text link: "),
               hyperlink("sec-checklist", "Release Checklist"), run("."))
        + para(run("dangling link: "),
               hyperlink("sec-gone", "the missing section"), run(".")))
    truth = {
        "wikilinks": ["the deployment notes", "the alpha Notes",
                      "Release Checklist"],
        "dangling_links": ["the missing section"],
    }
    checks = {
        "resolvable link is a dead slug for pandoc": "(#deployment-notes)",
        "dangling anchor leaks": "(#sec-gone)",
        "NOT:wikilinks in pandoc": "[[#",
        "external web link survives": "https://example.com/tools",
        "cross-doc link survives": "other-note.docx",
    }
    return d, truth, checks


def doc_clean_office():
    """Fairness anchor: an ordinary office note every converter handles; the
    only measured object is one clean pipe table."""
    d = Docx.from_md(
        "# Quarterly Review\n\n"
        "This note is **bold** about a *normal* topic and nothing else.\n\n"
        "## Summary\n\n"
        "- first bullet\n"
        "- second bullet\n\n"
        "1. step one\n"
        "2. step two\n\n"
        "| Quarter | Revenue | Growth |\n|---------|---------|--------|\n"
        "| Q1 | 100 | 5 % |\n| Q2 | 120 | 20 % |\n\n"
        "End of note.\n")
    truth = {"tables": 1}
    checks = {
        "table content survives": "Revenue",
        "NOT:GFM pipe header": "| Quarter | Revenue | Growth |",
        "bold survives": "**bold**",
    }
    return d, truth, checks


def doc_colour_notes():
    """Twelve colour objects across all four classes, style-driven variants,
    mid-paragraph runs, a list item, and one UNMAPPED colour (blue) that must
    stay plain everywhere."""
    d = Docx.from_md("# Colour Notes\n\n"
                     "A longer note with many coloured runs.\n")
    d.add_style('<w:style w:type="character" w:styleId="AlertText">'
                '<w:name w:val="Alert Text"/><w:basedOn w:val="DefaultParagraphFont"/>'
                '<w:uiPriority w:val="99"/><w:rPr><w:color w:val="FFC000"/></w:rPr></w:style>')
    d.add_style('<w:style w:type="paragraph" w:styleId="OliveAside">'
                '<w:name w:val="Olive Aside"/><w:basedOn w:val="Normal"/>'
                '<w:uiPriority w:val="99"/><w:rPr><w:color w:val="808000"/></w:rPr></w:style>')
    d.insert_in_body(
        para(run("review first claim", color="00FFFF"))
        + para(run("review second claim", color="00FFFF"))
        + para(run("key revenue number", color="FFC000"))
        + para(run("key latency figure", color="FFC000"))
        + para(run("deprecated endpoint", color="FF0000"))
        + para(run("deprecated flag", color="FF0000"))
        + para(run("aside on method", color="808000"))
        + para(styled_run("style-driven alert", "AlertText"))
        + para(run("paragraph-style aside", ), pstyle="OliveAside")
        + para(run("before "), run("middle highlight", color="00FFFF"),
               run(" after"))
        + para(run("text before "), run("orange emphasis", color="FFC000"),
               run(" and text after"))
        + para(run("unmapped blue text", color="0000FF")))
    truth = {
        "colors": {
            "highlight": ["review first claim", "review second claim",
                          "middle highlight"],
            "bold": ["key revenue number", "key latency figure",
                     "style-driven alert", "orange emphasis"],
            "strike": ["deprecated endpoint", "deprecated flag"],
            "italic": ["aside on method", "paragraph-style aside"],
        },
    }
    checks = {
        "colour text survives plain (no markers)": "review first claim",
        "orange text survives plain": "key revenue number",
        "NOT:highlight marker in pandoc": "==",
        "unmapped colour also plain": "unmapped blue text",
    }
    return d, truth, checks


def doc_code_blocks():
    """Three Consolas code blocks, one Courier+math pseudocode block and one
    mono-styled prose annotation."""
    d = Docx.from_md("# Code Blocks\n\n"
                     "Three real blocks and two lookalikes.\n")
    consolas = {"font": "Consolas"}
    courier = {"font": "Courier New"}
    d.insert_in_body(
        para(run("def load(path):", **consolas))
        + para(run("    with open(path) as f:", **consolas))
        + para(run("        return f.read()", **consolas))
        + para(run("Plain separator paragraph.", color=None))
        + para(run("def save(path, data):", **consolas))
        + para(run("    with open(path, 'w') as f:", **consolas))
        + para(run("        f.write(data)", **consolas))
        + para(run("Another separator.", color=None))
        + para(run("for i in range(3):", **consolas))
        + para(run("    print(i)", **consolas))
        + para(run("Separator before the pseudo block.", color=None))
        + f'<w:p {DECL}><w:r><w:rPr><w:rFonts w:ascii="Courier New" w:hAnsi="Courier New"/></w:rPr>'
          f'<w:t xml:space="preserve">loop </w:t></w:r>'
          f'<m:oMath>' + mr("i = 1..n") + '</m:oMath>'
          '<w:r><w:rPr><w:rFonts w:ascii="Courier New" w:hAnsi="Courier New"/></w:rPr>'
          '<w:t xml:space="preserve"> : emit</w:t></w:r></w:p>'
        + para(run("end loop", **courier))
        + para(run("Separator after the pseudo block.", color=None))
        + para(run("Note: the constant k counts the retry attempts.",
                   **consolas)))
    truth = {
        "fences": 3,
        "pseudo_callouts": 1,
        "unfenced_prose": ["Note: the constant k counts the retry attempts."],
        "code_lines": ["def load(path):", "return f.read()",
                       "def save(path, data):", "print(i)"],
    }
    checks = {
        "code lines survive plain": "def load(path):",
        "pseudo line survives plain": "end loop",
        "NOT:fences in pandoc": "```",
    }
    return d, truth, checks


def doc_mixed_project():
    """A second realistic mixed note: colours, clean + repair math, two
    tables (one with cell math), comment, resolvable link, two hard breaks,
    an ordinal and a genuine superscript, one mono code call."""
    d = Docx.from_md(
        "# Project Notes\n\n"
        "Model: $y = X\\beta + \\varepsilon$ over the rationals $q \\in Q$.\n\n"
        "$$\\bar{y} = \\frac{1}{n} \\sum_i y_i$$\n\n"
        "| Config | Latency |\n|--------|---------|\n"
        "| base   | 12 ms   |\n| tuned  | 8 ms    |\n\n"
        "## Benchmarks\n\n"
        "Run the suite nightly.\n")
    bookmark_heading(d, "Heading2", "Benchmarks", 93, "sec-bench", expect=1)
    d.insert_in_body(
        omml(mr_scr("= Q", "double-struck"))
        + f'<w:p {DECL}><w:r><w:t xml:space="preserve">bias term </w:t></w:r>'
          f'<m:oMath><m:r><m:t>b </m:t></m:r></m:oMath>'
          f'<w:r><w:t xml:space="preserve"> and </w:t></w:r>'
          f'<m:oMath>' + mr("s=1") + '</m:oMath>'
          '<w:r><w:t xml:space="preserve"> end.</w:t></w:r></w:p>'
        + ttbl([[tcell("Name"), tcell("Value")],
                [tcell_math("coef ", ssub("x", "1")), tcell("0.5")]], 2)
        + spacer()
        + para(run("orange priority", color="FFC000"), run(" and "),
               run("cyan review", color="00FFFF"), run(" together."))
        + para(run("red sunset", color="FF0000"))
        + para(run("olive margin", color="808000"))
        + para(run("call ", font="Consolas"), run("fit(x, y)", font="Consolas"),
               run(" here", font="Consolas"))
        + para(run("the 3"), sup("rd"), run(" quarter"))
        + para(run("volume in cm"), sup("3"), run(" stays superscript"))
        + para(run("first"), cr(), run("second line"))
        + para(run("alpha"), cr(), run("beta"))
        + para(run("see "), hyperlink("sec-bench", "Benchmarks")))
    anchor_comment(d, "Run the suite nightly.", 610)
    add_comments(d, [(610, "Reviewer C", "RC", ["Add the p99 number here."])])
    truth = {
        "colors": {
            "highlight": ["cyan review"],
            "bold": ["orange priority"],
            "strike": ["red sunset"],
            "italic": ["olive margin"],
        },
        "math_objects": 0,
        "math_semantics": ["\\mathbb{Q}", "\\frac", "\\sum"],
        "tables": 2,
        "wikilinks": ["Benchmarks"],
        "comments": ["Add the p99 number here."],
        "hardbreaks": [["first", "second line"], ["alpha", "beta"]],
        "ordinals": ["3rd"],
        "superscripts": [["cm", "3"]],
        "fences": 1,
    }
    checks = {
        "colour dropped": "cyan review",
        "ordinal raw": "3^rd^",
        "genuine superscript kept": "cm^3^",
        "hard break glued": "firstsecond line",
        "dead anchor": "(#benchmarks)",
        "trailing-space math shape": "$b\\$",
        "mathbb misuse present": "\\mathbb{= \\ Q}",
        "NOT:GFM pipe header": "| Config | Latency |",
    }
    return d, truth, checks


def doc_notes_batch():
    """Batch of leftovers: TOC, tracked changes, two comments, pseudo block,
    one code block, jammed math, resolvable + dangling links, colours and a
    multi-paragraph-cell table."""
    d = Docx.from_md(
        "# Notes Batch\n\n"
        "## Alpha Section\n\n"
        "Alpha body text.\n\n"
        "## Beta Section\n\n"
        "Beta body text.\n")
    bookmark_heading(d, "Heading2", "Alpha Section", 94, "sec-alpha", expect=1)
    d.insert_in_body(
        para(run("cyan to review", color="00FFFF"))
        + para(run("orange to stress", color="FFC000"))
        + para(run("plain blue stays", color="0000FF"))
        + f'<w:p {DECL}><m:oMathPara><m:oMath>' + mr("e=2") + '</m:oMath>'
          '</m:oMathPara><m:oMath>' + mr("f_n") + '</m:oMath>'
          '<w:r><w:t xml:space="preserve"> jammed</w:t></w:r></w:p>'
        + para(run("def go():", font="Consolas"))
        + para(run("    return 1", font="Consolas"))
        + para(run("Separator.", color=None))
        + f'<w:p {DECL}><w:r><w:rPr><w:rFonts w:ascii="Courier New" w:hAnsi="Courier New"/></w:rPr>'
          f'<w:t xml:space="preserve">while </w:t></w:r>'
          f'<m:oMath>' + mr("k &lt; N") + '</m:oMath>'
          '<w:r><w:rPr><w:rFonts w:ascii="Courier New" w:hAnsi="Courier New"/></w:rPr>'
          '<w:t xml:space="preserve"> : halve</w:t></w:r></w:p>'
        + para(run("end while", font="Courier New"))
        + para(run("Separator after pseudo.", color=None))
        + ttbl([[tcell("Topic"), tcell("Detail")],
                [tcell_multi(["multi line", "second line"]), tcell("z")]], 2)
        + spacer()
        + para(run("see "), hyperlink("sec-alpha", "Alpha Section"),
               run(" and "), hyperlink("sec-void", "the void"), run("."))
        + para(run("hard"), cr(), run("break here"))
        + para(run("the 4"), sup("th"), run(" draft"))
        + f'<w:p {DECL}><w:r><w:t xml:space="preserve">Batch: </w:t></w:r>'
          f'<w:ins w:id="130" w:author="Reviewer D" w:date="2026-06-01T10:00:00Z">'
          f'<w:r><w:t>Kept insertion.</w:t></w:r></w:ins>'
          f'<w:del w:id="131" w:author="Reviewer D" w:date="2026-06-01T10:00:00Z">'
          f'<w:r><w:delText xml:space="preserve"> Gone deletion.</w:delText></w:r></w:del></w:p>'
        + toc_field([("TOC1", "TOCentryGamma", "1", "sec-alpha"),
                     ("TOC2", "TOCentryDelta", "2", "notes-batch")]))
    anchor_comment(d, "Alpha body text.", 620)
    anchor_comment(d, "Beta body text.", 621)
    add_comments(d, [(620, "Reviewer D", "RD", ["Expand the alpha part."]),
                     (621, "Reviewer E", "RE", ["Trim the beta part."])])
    truth = {
        "colors": {
            "highlight": ["cyan to review"],
            "bold": ["orange to stress"],
        },
        "math_objects": 0,
        "tables": 1,
        "wikilinks": ["Alpha Section"],
        "dangling_links": ["the void"],
        "comments": ["Expand the alpha part.", "Trim the beta part."],
        "toc_entries": ["TOCentryGamma", "TOCentryDelta"],
        "tracked": {"inserted": ["Kept insertion."],
                    "deleted": ["Gone deletion."]},
        "hardbreaks": [["hard", "break here"]],
        "ordinals": ["4th"],
        "fences": 1,
        "pseudo_callouts": 1,
    }
    checks = {
        "toc cached entries leak": "TOCentryGamma",
        "NOT:comment body dropped by pandoc": "Expand the alpha part.",
        "NOT:deleted text silently gone": "Gone deletion.",
        "inserted text accepted": "Kept insertion.",
        "hard break glued": "hardbreak here",
        "display jam present": "$$$",
        "ordinal raw": "4^th^",
        "dead anchor link": "(#sec-void)",
        "NOT:GFM pipe header": "| Topic | Detail |",
    }
    return d, truth, checks


SHOWCASE = {
    "01_colour_semantics": doc_colour_semantics,
    "02_math_notes": doc_math_notes,
    "03_code_pseudo": doc_code_pseudo,
    "04_structure": doc_structure,
    "05_mixed_note": doc_mixed_note,
    "06_tables_reference": doc_tables_reference,
    "07_math_repair": doc_math_repair,
    "08_links_map": doc_links_map,
    "09_clean_office": doc_clean_office,
    "10_colour_notes": doc_colour_notes,
    "11_code_blocks": doc_code_blocks,
    "12_mixed_project": doc_mixed_project,
    "13_notes_batch": doc_notes_batch,
}


def pandoc_raw(path):
    return subprocess.run(["pandoc", str(path), "-t", "markdown", "--wrap=none"],
                          capture_output=True, text=True, check=True).stdout


def main():
    sel = sys.argv[1:] or list(SHOWCASE)
    mpath = OUTDIR / "manifest.json"
    if len(sel) < len(SHOWCASE) and mpath.exists():
        # targeted regen: rebuild only the selected docs and merge their
        # ground truth into the existing manifest (untouched entries stay)
        manifest = json.loads(mpath.read_text(encoding="utf-8"))
    else:
        manifest = {}
    for name in sel:
        build = SHOWCASE[name]
        d, truth, checks = build()
        out = OUTDIR / f"{name}.docx"
        d.save(out)
        raw = pandoc_raw(out)
        for label, needle in checks.items():
            found = needle in raw
            if label.startswith("NOT:"):
                found = not found
            if not found:
                sys.exit(f"VERIFY FAILED {name}: expected pandoc-raw shape "
                         f"{label!r} ({needle!r}) not matched")
        if "math_objects" in truth:
            truth["math_objects"] = len(re.findall(r"<m:oMath[ >]", d.doc()))
        manifest[name] = truth
        print(f"built {name}.docx ({out.stat().st_size} B, verified)")
    mpath.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n",
                     encoding="utf-8")
    print(f"wrote {mpath.relative_to(OUTDIR.parent)}")


if __name__ == "__main__":
    main()
