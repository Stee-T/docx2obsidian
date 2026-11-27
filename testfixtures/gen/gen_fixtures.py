#!/usr/bin/env python3
"""Synthetic .docx fixture generator for the docx2md pipeline (untested paths).

Method: pandoc authors the base docx (md -> docx: footnotes, tables, images,
math -> OMML, links, headings, lists). Constructs pandoc cannot emit (TOC field,
OLE, comments, endnotes, tracked changes, section breaks, headers/footers, RTL,
EMF/WMF/SVG, nested tables, merged cells, multi-level numbering) are patched
into the OOXML directly (zipfile + string/regex splicing — the fragments declare
their own xmlns so the parts stay valid).

Reproduce:  python3 gen_fixtures.py            (writes ../fixtures/*.docx)
Never touches the pipeline; fixtures are inputs only.
"""
import re
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUTDIR = HERE.parent / "fixtures"

# ---- OOXML namespaces -------------------------------------------------------
NS_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS_M = "http://schemas.openxmlformats.org/officeDocument/2006/math"
NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_WP = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
NS_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
NS_PIC = "http://schemas.openxmlformats.org/drawingml/2006/picture"
NS_V = "urn:schemas-microsoft-com:vml"
NS_O = "urn:schemas-microsoft-com:office:office"
NS_C = "http://schemas.openxmlformats.org/drawingml/2006/chart"
NS_ASVG = "http://schemas.microsoft.com/office/drawing/2016/SVG/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
CT = "application/vnd.openxmlformats-officedocument.wordprocessingml"

DECL = (f'xmlns:w="{NS_W}" xmlns:m="{NS_M}" xmlns:r="{NS_R}" xmlns:wp="{NS_WP}" '
        f'xmlns:a="{NS_A}" xmlns:pic="{NS_PIC}" xmlns:v="{NS_V}" xmlns:o="{NS_O}" '
        f'xmlns:c="{NS_C}" xmlns:asvg="{NS_ASVG}"')


# ---- media placeholders -----------------------------------------------------
def make_png(rgb):
    """8x8 solid-color PNG (valid bytes; pipeline never parses image content)."""
    import zlib
    w = h = 8
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def make_emf():
    """Minimal valid-ish EMF: ENAOF header + terminate record."""
    hdr = (struct.pack("<II", 1, 44) + struct.pack("<iiii", 0, 0, 100, 100)
           + struct.pack("<iiii", 0, 0, 2646, 2646) + b" EMF"
           + struct.pack("<II", 10, 88) + struct.pack("<II", 2, 0)
           + struct.pack("<I", 0) + struct.pack("<ii", 96, 96)
           + struct.pack("<ii", 2540, 2540) + struct.pack("<III", 0, 0, 0))
    term = struct.pack("<II", 14, 20) + struct.pack("<iiii", 0, 0, 100, 100)
    return hdr + term


def make_wmf():
    """Placeable WMF header + METAHEADER + EOF record."""
    ph = struct.pack("<HhiHHHH", 0x9AC6, 0, 0, 100, 100, 1440, 0) + struct.pack("<H", 0)
    mh = struct.pack("<HHHHH", 1, 0, 0x0300, 9, 1)
    return ph + mh + struct.pack("<H", 0)


SVG_BYTES = (b'<?xml version="1.0" encoding="UTF-8"?>'
             b'<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100">'
             b'<rect width="100" height="100" fill="#c00"/><circle cx="50" cy="50" r="40" fill="#fc0"/></svg>')

PNG_RED = make_png((204, 0, 0))
PNG_BLUE = make_png((0, 0, 204))


# ---- docx container helpers -------------------------------------------------
class Docx:
    """In-memory docx zip; entries dict name -> bytes."""

    def __init__(self, entries):
        self.entries = dict(entries)

    @classmethod
    def from_bytes(cls, b):
        with zipfile.ZipFile(__import__("io").BytesIO(b)) as z:
            return cls({n: z.read(n) for n in z.namelist()})

    @classmethod
    def from_md(cls, md):
        """pandoc md -> docx base (images must be pre-added to the cwd)."""
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            (tdp / "red.png").write_bytes(PNG_RED)
            (tdp / "blue.png").write_bytes(PNG_BLUE)
            (tdp / "in.md").write_text(md, encoding="utf-8")
            subprocess.run(["pandoc", "in.md", "-t", "docx", "-o", "out.docx"],
                           cwd=tdp, check=True)
            return cls.from_bytes((tdp / "out.docx").read_bytes())

    def save(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            for name, data in self.entries.items():
                z.writestr(name, data)

    # -- splicing helpers (string-level: keeps pandoc's own xmlns intact) --
    def doc(self):
        return self.entries["word/document.xml"].decode("utf-8")

    def set_doc(self, xml):
        self.entries["word/document.xml"] = xml.encode("utf-8")

    def insert_in_body(self, fragment):
        d = self.doc()
        i = d.rindex("</w:body>")
        self.set_doc(d[:i] + fragment + d[i:])

    def add_rel(self, rid, rtype, target, external=False):
        name = "word/_rels/document.xml.rels"
        x = self.entries[name].decode("utf-8")
        mode = ' TargetMode="External"' if external else ""
        x = x.replace("</Relationships>",
                      f'<Relationship Id="{rid}" Type="{rtype}" Target="{target}"{mode}/>'
                      "</Relationships>")
        self.entries[name] = x.encode("utf-8")

    def add_ct_default(self, ext, ct):
        name = "[Content_Types].xml"
        x = self.entries[name].decode("utf-8")
        if f'Extension="{ext}"' not in x:
            x = x.replace("</Types>",
                          f'<Default Extension="{ext}" ContentType="{ct}"/></Types>')
        self.entries[name] = x.encode("utf-8")

    def add_ct_override(self, partname, ct):
        name = "[Content_Types].xml"
        x = self.entries[name].decode("utf-8")
        x = x.replace("</Types>",
                      f'<Override PartName="{partname}" ContentType="{ct}"/></Types>')
        self.entries[name] = x.encode("utf-8")


def drawing_fragment(rid, docpr_id, name, cx=914400, cy=914400, svg_rid=None):
    ext = ""
    if svg_rid:
        ext = (f'<a:ext uri="{NS_ASVG}"><asvg:svgBlip r:embed="{svg_rid}"/></a:ext>')
    return (
        f'<w:p {DECL}><w:r><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0">'
        f'<wp:extent cx="{cx}" cy="{cy}"/><wp:docPr id="{docpr_id}" name="{name}"/>'
        f'<a:graphic><a:graphicData uri="{NS_PIC}">'
        f'<pic:pic><pic:nvPicPr><pic:cNvPr id="{docpr_id}" name="{name}"/>'
        f'<pic:cNvPicPr/></pic:nvPicPr>'
        f'<pic:blipFill><a:blip r:embed="{rid}">{ext}</a:blip><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
        f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
        f'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr>'
        f'</pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>'
    )


# ===========================================================================
# FIXTURES
# ===========================================================================
def fx_footnotes():
    """Real Word footnotes (pandoc-authored footnotes.xml + w:footnoteReference)."""
    md = ("# Footnote Doc\n\n"
          "First sentence with a note[^1]. Second sentence with another note[^2].\n\n"
          "[^1]: The **first** footnote text.\n\n"
          "[^2]: The second footnote text, with `code`.\n\n"
          "Closing paragraph after notes.\n")
    return Docx.from_md(md)


def fx_endnotes():
    """Endnotes: convert a pandoc footnote doc into real w:endnote parts."""
    md = ("# Endnote Doc\n\n"
          "A sentence with an endnote[^1] inside it.\n\n"
          "[^1]: The endnote text lives in endnotes.xml.\n")
    d = Docx.from_md(md)
    fn = d.entries["word/footnotes.xml"].decode("utf-8")
    # real footnotes = those without w:type=
    notes = re.findall(r'<w:footnote (?!w:type)[^>]*>.*?</w:footnote>', fn, re.S)
    assert notes, "no real footnotes found"
    ids = [re.search(r'w:id="(\d+)"', n).group(1) for n in notes]
    endnotes = [n.replace("<w:footnote ", "<w:endnote ", 1)
                .replace("</w:footnote>", "</w:endnote>") for n in notes]
    xml = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f'<w:endnotes {DECL}>'
           f'<w:endnote w:type="separator" w:id="-1"><w:p><w:r><w:separator/></w:r></w:p></w:endnote>'
           f'<w:endnote w:type="continuationSeparator" w:id="0"><w:p><w:r><w:continuationSeparator/></w:r></w:p></w:endnote>'
           + "".join(endnotes) + "</w:endnotes>")
    d.entries["word/endnotes.xml"] = xml.encode("utf-8")
    d.add_ct_override("/word/endnotes.xml", CT + ".endnotes+xml")
    d.add_rel("rIdEND", REL + "/endnotes", "endnotes.xml")
    doc = d.doc()
    for i in ids:
        doc = doc.replace(f'<w:footnoteReference w:id="{i}"/>',
                          f'<w:endnoteReference w:id="{i}"/>')
    d.set_doc(doc)
    return d


def fx_toc_field():
    """Word TOC field: SDT + fldChar TOC with cached hyperlink entries + PAGEREF."""
    d = Docx.from_md("# TOC Field Doc\n\nSome body text under the TOC.\n")
    toc = (
        f'<w:sdt {DECL}><w:sdtPr><w:docPartObj><w:docPartGallery w:val="Table of Contents"/>'
        f'<w:docPartUnique/></w:docPartObj></w:sdtPr><w:sdtContent>'
        f'<w:p><w:pPr><w:pStyle w:val="TOCHeading"/></w:pPr><w:r><w:t>Contents</w:t></w:r></w:p>'
        f'<w:p><w:pPr><w:pStyle w:val="TOC1"/></w:pPr>'
        f'<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
        f'<w:r><w:instrText xml:space="preserve"> TOC \\o "1-3" \\h \\z \\u </w:instrText></w:r>'
        f'<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
        f'<w:hyperlink w:anchor="sec-intro" w:history="1">'
        f'<w:r><w:t xml:space="preserve">Introduction</w:t></w:r><w:r><w:tab/></w:r>'
        f'<w:r><w:t>1</w:t></w:r></w:hyperlink>'
        f'<w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>'
        f'<w:p><w:pPr><w:pStyle w:val="TOC2"/></w:pPr>'
        f'<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
        f'<w:r><w:instrText xml:space="preserve"> PAGEREF sec-method \\h </w:instrText></w:r>'
        f'<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
        f'<w:hyperlink w:anchor="sec-method" w:history="1">'
        f'<w:r><w:t xml:space="preserve">Method</w:t></w:r><w:r><w:tab/></w:r>'
        f'<w:r><w:t>2</w:t></w:r></w:hyperlink>'
        f'<w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>'
        f'</w:sdtContent></w:sdt>')
    # insert TOC right after <w:body>, then bookmarked headings at the end
    doc = d.doc()
    i = doc.index("<w:body>") + len("<w:body>")
    d.set_doc(doc[:i] + toc + doc[i:])
    d.insert_in_body(
        f'<w:p {DECL}><w:pPr><w:pStyle w:val="Heading1"/></w:pPr>'
        f'<w:bookmarkStart w:id="90" w:name="sec-intro"/>'
        f'<w:r><w:t>Introduction</w:t></w:r><w:bookmarkEnd w:id="90"/></w:p>'
        f'<w:p {DECL}><w:r><w:t>Intro text.</w:t></w:r></w:p>'
        f'<w:p {DECL}><w:pPr><w:pStyle w:val="Heading2"/></w:pPr>'
        f'<w:bookmarkStart w:id="91" w:name="sec-method"/>'
        f'<w:r><w:t>Method</w:t></w:r><w:bookmarkEnd w:id="91"/></w:p>'
        f'<w:p {DECL}><w:r><w:t>Method text.</w:t></w:r></w:p>')
    # F-W2 (D2) guard probe: a nested hyperlink OUTSIDE the TOC field (real
    # Word cross-reference shape: entry text + PAGEREF-style inner hyperlink
    # as the last run). pandoc emits `[Method 2 [2](#method)](#method)`;
    # links_to_wikilinks must leave it as markdown (no `[[[#`). It survives
    # the F-P6 TOC strip, so the guard is exercised end-to-end.
    d.insert_in_body(
        f'<w:p {DECL}><w:hyperlink w:anchor="sec-method" w:history="1">'
        f'<w:r><w:t xml:space="preserve">Method 2 </w:t></w:r>'
        f'<w:hyperlink w:anchor="sec-method" w:history="1">'
        f'<w:r><w:t>2</w:t></w:r></w:hyperlink></w:hyperlink></w:p>')
    return d


def fx_seq_page_fields():
    """SEQ / PAGE / NUMPAGES fields (fldChar + fldSimple forms, cached results)."""
    d = Docx.from_md("# SEQ and PAGE Fields\n")
    fld = lambda instr, cached: (
        f'<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
        f'<w:r><w:instrText xml:space="preserve"> {instr} </w:instrText></w:r>'
        f'<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
        f'<w:r><w:t>{cached}</w:t></w:r>'
        f'<w:r><w:fldChar w:fldCharType="end"/></w:r>')
    d.insert_in_body(
        f'<w:p {DECL}><w:r><w:t xml:space="preserve">Figure </w:t></w:r>'
        + fld(r'SEQ Figure \* ARABIC \s 1', "3")
        + f'<w:r><w:t xml:space="preserve">: a SEQ-numbered caption.</w:t></w:r></w:p>'
        f'<w:p {DECL}><w:r><w:t xml:space="preserve">Page count: </w:t></w:r>'
        + fld("NUMPAGES", "12")
        + '<w:r><w:t xml:space="preserve">, current page </w:t></w:r>'
        + fld("PAGE", "7") + f'<w:r><w:t>.</w:t></w:r></w:p>'
        f'<w:p {DECL}><w:r><w:t xml:space="preserve">fldSimple form: </w:t></w:r>'
        f'<w:fldSimple w:instr=" SEQ Table \\* ARABIC "><w:r><w:t>2</w:t></w:r></w:fldSimple>'
        f'<w:r><w:t xml:space="preserve"> (end).</w:t></w:r></w:p>')
    return d


def fx_tracked_changes():
    """w:ins / w:del runs, inserted+deleted paragraph marks, coloured ins run,
    + tracked formatting changes (w:rPrChange / w:pPrChange — F-P9 step ④
    noise, FixtureVerify §6.4 regeneration)."""
    d = Docx.from_md("# Tracked Changes Doc\n\nUnchanged paragraph.\n")
    d.insert_in_body(
        f'<w:p {DECL}><w:r><w:t xml:space="preserve">Base text. </w:t></w:r>'
        f'<w:ins w:id="100" w:author="Reviewer A" w:date="2026-05-01T10:00:00Z">'
        f'<w:r><w:t>Inserted text.</w:t></w:r></w:ins>'
        f'<w:del w:id="101" w:author="Reviewer A" w:date="2026-05-01T10:00:00Z">'
        f'<w:r><w:delText xml:space="preserve"> Deleted text.</w:delText></w:r></w:del>'
        f'<w:r><w:t xml:space="preserve"> Tail.</w:t></w:r></w:p>'
        f'<w:p {DECL}><w:pPr><w:rPr><w:ins w:id="102" w:author="Reviewer B" '
        f'w:date="2026-05-01T10:00:00Z"/></w:rPr></w:pPr>'
        f'<w:r><w:t>Whole paragraph inserted.</w:t></w:r></w:p>'
        f'<w:p {DECL}><w:pPr><w:rPr><w:del w:id="103" w:author="Reviewer B" '
        f'w:date="2026-05-01T10:00:00Z"/></w:rPr></w:pPr>'
        f'<w:del w:id="104" w:author="Reviewer B" w:date="2026-05-01T10:00:00Z">'
        f'<w:r><w:delText>Whole paragraph deleted.</w:delText></w:r></w:del></w:p>'
        f'<w:p {DECL}><w:ins w:id="105" w:author="Reviewer C" w:date="2026-05-01T10:00:00Z">'
        f'<w:r><w:rPr><w:color w:val="00FFFF"/></w:rPr><w:t>Cyan inserted run.</w:t></w:r>'
        f'</w:ins></w:p>'
        # tracked FORMAT change on a run: current formatting (bold) is the
        # accepted state, rPrChange holds the pre-change rPr -> F-P9 ④ drops it
        f'<w:p {DECL}><w:r><w:rPr><w:b/>'
        f'<w:rPrChange w:id="106" w:author="Reviewer D" w:date="2026-05-01T11:00:00Z">'
        f'<w:rPr><w:i/></w:rPr></w:rPrChange></w:rPr>'
        f'<w:t>Bold text with tracked format change.</w:t></w:r></w:p>'
        # tracked paragraph-style change: current pStyle (Heading2) stands
        f'<w:p {DECL}><w:pPr><w:pStyle w:val="Heading2"/>'
        f'<w:pPrChange w:id="107" w:author="Reviewer D" w:date="2026-05-01T11:00:00Z">'
        f'<w:pPr><w:pStyle w:val="Normal"/></w:pPr></w:pPrChange></w:pPr>'
        f'<w:r><w:t>Heading with tracked style change.</w:t></w:r></w:p>')
    return d


def _cmt(cid, author, initials, paras):
    """One w:comment element; paras = list of paragraph texts."""
    body = "".join(f"<w:p><w:r><w:t xml:space=\"preserve\">{p}</w:t></w:r></w:p>"
                   for p in paras)
    return (f'<w:comment w:id="{cid}" w:author="{author}" w:initials="{initials}" '
            f'w:date="2026-05-01T10:00:00Z">{body}</w:comment>')


def _anchor_cmt(xml, text, cid):
    """Wrap the pandoc run carrying exactly `text` in a comment range and
    append the commentReference run (real Word shape)."""
    run = f'<w:r><w:t xml:space="preserve">{text}</w:t></w:r>'
    assert run in xml, f"anchor run not found: {text!r}"
    return xml.replace(
        run,
        f'<w:commentRangeStart w:id="{cid}"/>{run}'
        f'<w:commentRangeEnd w:id="{cid}"/>'
        f'<w:r><w:rPr><w:rStyle w:val="CommentReference"/></w:rPr>'
        f'<w:commentReference w:id="{cid}"/></w:r>', 1)


def fx_comments():
    """6 Word comments, 3 authors (FixtureVerify §6.1 regeneration): inline
    anchor (500), MULTI-PARAGRAPH (501), on a HEADING (502), inside a TABLE
    CELL (503 — Live Preview cannot show a footnote ref in a pipe cell ->
    inline bold fallback), range SPANNING MULTIPLE PARAGRAPHS (504), on a
    LIST ITEM (505). Exercises F-P10 + F-C1 end to end."""
    d = Docx.from_md(
        "# Comments Doc\n\nPlain paragraph with inline note.\n\n"
        "Body line for the multi-paragraph note.\n\n"
        "| Col A | Col B |\n|-------|-------|\n| cell one | cell two |\n\n"
        "- list item one\n- list item two\n\n"
        "## Section Two\n\nRange start paragraph.\n\nRange end paragraph.\n")
    doc = d.doc()
    doc = _anchor_cmt(doc, "Plain paragraph with inline note.", 500)
    doc = _anchor_cmt(doc, "Body line for the multi-paragraph note.", 501)
    doc = _anchor_cmt(doc, "cell one", 503)
    doc = _anchor_cmt(doc, "list item one", 505)
    doc = _anchor_cmt(doc, "Section Two", 502)
    # 504: range START in one paragraph, END + reference in a LATER paragraph
    rs = '<w:r><w:t xml:space="preserve">Range start paragraph.</w:t></w:r>'
    re_ = '<w:r><w:t xml:space="preserve">Range end paragraph.</w:t></w:r>'
    assert rs in doc and re_ in doc
    doc = doc.replace(rs, f'<w:commentRangeStart w:id="504"/>{rs}', 1)
    doc = doc.replace(
        re_,
        f'{re_}<w:commentRangeEnd w:id="504"/>'
        f'<w:r><w:rPr><w:rStyle w:val="CommentReference"/></w:rPr>'
        f'<w:commentReference w:id="504"/></w:r>', 1)
    d.set_doc(doc)
    cx = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
          f'<w:comments {DECL}>'
          + _cmt(500, "Reviewer A", "RA", ["Comment body: check this."])
          + _cmt(501, "Reviewer B", "RB",
                 ["First note paragraph.",
                  "Second note paragraph — multi-paragraph support."])
          + _cmt(502, "A. Reviewer", "AR", ["Heading note."])
          + _cmt(503, "Reviewer A", "RA", ["Note inside a table cell."])
          + _cmt(504, "Reviewer C", "RC", ["Range spanning paragraphs."])
          + _cmt(505, "Reviewer B", "RB", ["Note on a list item."])
          + "</w:comments>")
    d.entries["word/comments.xml"] = cx.encode("utf-8")
    return d


def fx_multilevel_numbering():
    """3-level numbering (decimal/lowerLetter/lowerRoman) + restart via 2nd numId."""
    d = Docx.from_md("# Multilevel Numbering\n\nIntro paragraph.\n")
    d.entries["word/numbering.xml"] = _add_numbering(d.entries["word/numbering.xml"].decode("utf-8"))
    items = [("0", "900", "Top level one"), ("1", "900", "Second level a"),
             ("2", "900", "Third level i"), ("2", "900", "Third level ii"),
             ("1", "900", "Second level b"), ("0", "900", "Top level two"),
             ("0", "901", "Restarted top one"), ("1", "901", "Restarted second"),
             ("2", "901", "Restarted third")]
    frag = ""
    for ilvl, numid, text in items:
        frag += (f'<w:p {DECL}><w:pPr><w:numPr><w:ilvl w:val="{ilvl}"/>'
                 f'<w:numId w:val="{numid}"/></w:numPr></w:pPr>'
                 f'<w:r><w:t>{text}</w:t></w:r></w:p>')
    d.insert_in_body(frag)
    return d


def _add_numbering(numxml):
    abstract = (
        '<w:abstractNum w:abstractNumId="900">'
        '<w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="decimal"/>'
        '<w:lvlText w:val="%1."/><w:lvlJc w:val="left"/><w:pPr><w:ind w:left="360" w:hanging="360"/></w:pPr></w:lvl>'
        '<w:lvl w:ilvl="1"><w:start w:val="1"/><w:numFmt w:val="lowerLetter"/>'
        '<w:lvlText w:val="%2."/><w:lvlJc w:val="left"/><w:pPr><w:ind w:left="720" w:hanging="360"/></w:pPr>'
        '<w:lvlRestart w:val="1"/></w:lvl>'
        '<w:lvl w:ilvl="2"><w:start w:val="1"/><w:numFmt w:val="lowerRoman"/>'
        '<w:lvlText w:val="(%3)"/><w:lvlJc w:val="left"/><w:pPr><w:ind w:left="1080" w:hanging="360"/></w:pPr>'
        '<w:lvlRestart w:val="2"/></w:lvl>'
        '</w:abstractNum>'
        '<w:num w:numId="900"><w:abstractNumId w:val="900"/></w:num>'
        '<w:num w:numId="901"><w:abstractNumId w:val="900"/></w:num>')
    return numxml.replace("</w:numbering>", abstract + "</w:numbering>")


def _tc(text, span=None, width=None):
    pr = ""
    if span or width:
        pr = "<w:tcPr>"
        if width:
            pr += f'<w:tcW w:w="{width}" w:type="dxa"/>'
        if span:
            pr += f'<w:gridSpan w:val="{span}"/>'
        pr += "</w:tcPr>"
    body = f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>" if text is not None else "<w:p/>"
    return f"<w:tc>{pr}{body}</w:tc>"


def fx_nested_table():
    """A table inside a table cell."""
    d = Docx.from_md("# Nested Table\n\nParagraph before.\n")
    inner = ("<w:tbl><w:tblPr><w:tblW w:w=\"0\" w:type=\"auto\"/></w:tblPr>"
             "<w:tblGrid><w:gridCol w:w=\"2000\"/><w:gridCol w:w=\"2000\"/></w:tblGrid>"
             "<w:tr>" + _tc("in-A", width="2000") + _tc("in-B", width="2000") + "</w:tr>"
             "<w:tr>" + _tc("in-C", width="2000") + _tc("in-D", width="2000") + "</w:tr></w:tbl>")
    outer = (f'<w:tbl {DECL}><w:tblPr><w:tblW w:w="0" w:type="auto"/></w:tblPr>'
             "<w:tblGrid><w:gridCol w:w=\"4000\"/><w:gridCol w:w=\"4000\"/></w:tblGrid>"
             "<w:tr>" + _tc("outer-left", width="4000")
             + '<w:tc><w:tcPr><w:tcW w:w="4000" w:type="dxa"/></w:tcPr>'
               '<w:p><w:r><w:t xml:space="preserve">cell holds a table: </w:t></w:r></w:p>'
             + inner +
             '<w:p><w:r><w:t>paragraph after inner table</w:t></w:r></w:p></w:tc></w:tr>'
             "<w:tr>" + _tc("outer-C", width="4000") + _tc("outer-D", width="4000") + "</w:tr></w:tbl>")
    d.insert_in_body(outer + f'<w:p {DECL}><w:r><w:t>After the table.</w:t></w:r></w:p>')
    return d


def fx_merged_cells():
    """gridSpan colspan + vMerge rowspan heavy table."""
    d = Docx.from_md("# Merged Cells\n")
    tbl = (f'<w:tbl {DECL}><w:tblPr><w:tblW w:w="0" w:type="auto"/></w:tblPr>'
           '<w:tblGrid><w:gridCol w:w="3000"/><w:gridCol w:w="3000"/><w:gridCol w:w="3000"/></w:tblGrid>'
           "<w:tr>" + _tc("Header spans two cols", span=2, width="6000") + _tc("H3", width="3000") + "</w:tr>"
           "<w:tr>" + _tc("a", width="3000")
           + '<w:tc><w:tcPr><w:tcW w:w="3000" w:type="dxa"/><w:vMerge w:val="restart"/></w:tcPr>'
             '<w:p><w:r><w:t>rowspan top</w:t></w:r></w:p></w:tc>'
           + _tc("c", width="3000") + "</w:tr>"
           "<w:tr>" + _tc("d", width="3000")
           + '<w:tc><w:tcPr><w:tcW w:w="3000" w:type="dxa"/><w:vMerge/></w:tcPr><w:p/></w:tc>'
           + _tc("f", width="3000") + "</w:tr>"
           "<w:tr>" + _tc("g", width="3000") + _tc("h", width="3000")
           + _tc("i", width="3000") + "</w:tr></w:tbl>")
    d.insert_in_body(tbl + f'<w:p {DECL}><w:r><w:t>Text after merged table.</w:t></w:r></w:p>')
    return d


def fx_section_breaks():
    """Mid-document 2-column section break + landscape final section."""
    d = Docx.from_md("# Section Breaks\n\nFirst section text, portrait single column.\n")
    d.insert_in_body(
        f'<w:p {DECL}><w:pPr><w:sectPr><w:pgSz w:w="12240" w:h="15840"/>'
        f'<w:cols w:space="720" w:num="2"/></w:sectPr></w:pPr></w:p>'
        f'<w:p {DECL}><w:r><w:t>Second section: two-column text before landscape break.</w:t></w:r></w:p>')
    doc = d.doc()
    doc = re.sub(r'<w:pgSz w:w="12240" w:h="15840"\s*/>(?=(?:(?!</w:sectPr>).)*</w:body>)',
                 '<w:pgSz w:w="15840" w:h="12240" w:orient="landscape"/>', doc, count=1)
    d.set_doc(doc)
    return d


def fx_header_footer():
    """header1.xml + footer1.xml parts referenced from the body sectPr."""
    d = Docx.from_md("# Header Footer Doc\n\nBody paragraph.\n")
    hdr = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f'<w:hdr {DECL}><w:p><w:pPr><w:pStyle w:val="Header"/></w:pPr>'
           f'<w:r><w:t xml:space="preserve">HEADER TEXT — page </w:t></w:r>'
           f'<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
           f'<w:r><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r>'
           f'<w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>1</w:t></w:r>'
           f'<w:r><w:fldChar w:fldCharType="end"/></w:r></w:p></w:hdr>')
    ftr = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f'<w:ftr {DECL}><w:p><w:pPr><w:pStyle w:val="Footer"/></w:pPr>'
           f'<w:r><w:t>FOOTER TEXT — confidential</w:t></w:r></w:p></w:ftr>')
    d.entries["word/header1.xml"] = hdr.encode("utf-8")
    d.entries["word/footer1.xml"] = ftr.encode("utf-8")
    d.add_ct_override("/word/header1.xml", CT + ".header+xml")
    d.add_ct_override("/word/footer1.xml", CT + ".footer+xml")
    d.add_rel("rIdHDR1", REL + "/header", "header1.xml")
    d.add_rel("rIdFTR1", REL + "/footer", "footer1.xml")
    doc = d.doc()
    doc = doc.replace("<w:sectPr>",
                      '<w:sectPr><w:headerReference w:type="default" r:id="rIdHDR1"/>'
                      '<w:footerReference w:type="default" r:id="rIdFTR1"/>', 1)
    d.set_doc(doc)
    return d


def fx_rtl():
    """RTL paragraphs (w:bidi + run-level w:rtl), Hebrew + Arabic, mixed
    direction. Run-level realism (FixtureVerify §6.3): Word writes `<w:rtl/>`
    together with the complex-script language tag and a w:cs hint — the
    run-level w:rtl is exactly the trigger for pandoc's `[..]{dir="rtl"}`
    bracketed span (D7). NOTE: the only real RTL HDD candidate doc
    has 2563 paragraph-level w:bidi but 0 run-level w:rtl -> 0 dir spans."""
    d = Docx.from_md("# RTL Doc\n\nLatin paragraph first.\n")
    d.insert_in_body(
        f'<w:p {DECL}><w:pPr><w:bidi/><w:jc w:val="right"/></w:pPr>'
        f'<w:r><w:rPr><w:rFonts w:cs="Arial"/><w:rtl/><w:lang w:val="he-IL"/></w:rPr>'
        f'<w:t>שלום עולם — כותרת RTL</w:t></w:r></w:p>'
        f'<w:p {DECL}><w:pPr><w:bidi/><w:jc w:val="right"/></w:pPr>'
        f'<w:r><w:rPr><w:rFonts w:cs="Arial"/><w:rtl/><w:lang w:val="ar-SA"/></w:rPr>'
        f'<w:t>مرحبا بالعالم — نص عربي</w:t></w:r></w:p>'
        f'<w:p {DECL}><w:pPr><w:bidi/></w:pPr>'
        f'<w:r><w:rPr><w:rFonts w:cs="Arial"/><w:rtl/><w:lang w:val="he-IL"/></w:rPr>'
        f'<w:t>עברית </w:t></w:r>'
        f'<w:r><w:rPr><w:lang w:val="en-US"/></w:rPr>'
        f'<w:t xml:space="preserve">embedded Latin words </w:t></w:r>'
        f'<w:r><w:rPr><w:rFonts w:cs="Arial"/><w:rtl/><w:lang w:val="he-IL"/></w:rPr>'
        f'<w:t>סוף</w:t></w:r></w:p>')
    return d


def fx_east_asian():
    """CJK text: Chinese, Japanese, Korean + eastAsia font hints."""
    d = Docx.from_md("# East Asian Doc\n")
    d.insert_in_body(
        f'<w:p {DECL}><w:r><w:rPr><w:rFonts w:eastAsia="MS Mincho"/></w:rPr>'
        f'<w:t>日本語のテキスト — 漢字とひらがなとカタカナ：テスト。</w:t></w:r></w:p>'
        f'<w:p {DECL}><w:r><w:t>中文文本测试——全角标点：，。！？【】《》</w:t></w:r></w:p>'
        f'<w:p {DECL}><w:r><w:t>한국어 텍스트 테스트 — 한글。</w:t></w:r></w:p>'
        f'<w:p {DECL}><w:r><w:t>混合 Mixed テキスト text 文本测试</w:t></w:r></w:p>')
    return d


def fx_emf_wmf():
    """EMF + WMF images referenced as w:drawing pictures."""
    d = Docx.from_md("# EMF WMF Doc\n\nText around vector images.\n")
    d.entries["word/media/image_emf.emf"] = make_emf()
    d.entries["word/media/image_wmf.wmf"] = make_wmf()
    d.add_ct_default("emf", "image/x-emf")
    d.add_ct_default("wmf", "image/x-wmf")
    d.add_rel("rIdEMF", REL + "/image", "media/image_emf.emf")
    d.add_rel("rIdWMF", REL + "/image", "media/image_wmf.wmf")
    d.insert_in_body(
        drawing_fragment("rIdEMF", 301, "emfpic")
        + f'<w:p {DECL}><w:r><w:t>Between the two vector images.</w:t></w:r></w:p>'
        + drawing_fragment("rIdWMF", 302, "wmfpic"))
    return d


def fx_svg_image():
    """SVG image with PNG fallback (Word asvg:svgBlip extension)."""
    d = Docx.from_md("# SVG Doc\n\nText before svg.\n")
    d.entries["word/media/image_svg.svg"] = SVG_BYTES
    d.entries["word/media/image_svgfb.png"] = PNG_BLUE
    d.add_ct_default("svg", "image/svg+xml")
    d.add_rel("rIdSVGFB", REL + "/image", "media/image_svgfb.png")
    d.add_rel("rIdSVG", REL + "/image", "media/image_svg.svg")
    d.insert_in_body(drawing_fragment("rIdSVGFB", 401, "svgpic", svg_rid="rIdSVG"))
    return d


def fx_dup_media():
    """Same media basename in word/media + word/media/sub (pandoc keeps the
    subfolder on extract -> convert_all.py duplicate-basename guard scenario).
    NB: rel targets OUTSIDE word/media/ are silently DROPPED by pandoc (probed)."""
    d = Docx.from_md("# Dup Media\n\nFirst image:\n")
    d.entries["word/media/image_dup.png"] = PNG_RED
    d.entries["word/media/sub/image_dup.png"] = PNG_BLUE
    d.add_rel("rIdDUPA", REL + "/image", "media/image_dup.png")
    d.add_rel("rIdDUPB", REL + "/image", "media/sub/image_dup.png")
    d.insert_in_body(
        drawing_fragment("rIdDUPA", 501, "dupA")
        + f'<w:p {DECL}><w:r><w:t xml:space="preserve">Second image, same basename, subfolder: </w:t></w:r></w:p>'
        + drawing_fragment("rIdDUPB", 502, "dupB"))
    return d


def fx_empty_document():
    """Body with ZERO paragraphs (only sectPr)."""
    d = Docx.from_md("# Empty\n\nplaceholder\n")
    doc = d.doc()
    doc = re.sub(r"<w:body>.*(<w:sectPr)", r"<w:body>\1", doc, flags=re.S)
    d.set_doc(doc)
    return d


def fx_image_only():
    """Document whose only content is one image."""
    return Docx.from_md("![the only picture](red.png)\n")


def fx_long_doc():
    """10k-paragraph stress doc (headings, math, lists, tables mixed in)."""
    lines = ["# Long Stress Doc", ""]
    for i in range(10000):
        if i % 50 == 0:
            lines.append(f"## Section {i}")
        elif i % 17 == 0:
            lines.append(f"Item {i} with math $x_{i}^2 + \\sqrt{{y}}$ and prose.")
        elif i % 101 == 0:
            lines.append(f"- bullet {i}")
        else:
            lines.append(f"Paragraph {i}: the quick brown fox jumps over the lazy dog.")
        lines.append("")
    return Docx.from_md("\n".join(lines))


def _omml(inner, display=True):
    # OOXML shape: m:oMath is a DIRECT CHILD of w:p (Word never nests it in w:r;
    # pandoc silently drops or crashes on the w:r-nested shape).
    if display:
        return (f'<w:p {DECL}><m:oMathPara><m:oMath>{inner}</m:oMath></m:oMathPara></w:p>')
    return (f'<w:p {DECL}><w:r><w:t xml:space="preserve">inline ctx </w:t></w:r>'
            f'<m:oMath>{inner}</m:oMath>'
            f'<w:r><w:t xml:space="preserve"> tail</w:t></w:r></w:p>')


def _mr(t):
    return f'<m:r><m:t>{t}</m:t></m:r>'


def fx_math_edge():
    """OMML constructs unseen in the corpus: borderBox, eqArr, rad+deg, func,
    limLow/limUpp, bar top/bot, groupChr ︸/︷ and ⏞/⏟, nary undOvr/subSup."""
    d = Docx.from_md("# Math Edge Constructs\n")
    frags = []
    # 1. borderBox
    frags.append(_omml('<m:d><m:dPr><m:borderBox/></m:dPr><m:e>' + _mr("x+1") + "</m:e></m:d>"))
    # 2. eqArr with alignment (& in rows)
    frags.append(_omml(
        "<m:eqArr><m:eqArrPr><m:maxDist m:val=\"0\"/></m:eqArrPr>"
        "<m:e>" + _mr("a&amp;b=c") + "</m:e><m:e>" + _mr("d&amp;=e+f") + "</m:e></m:eqArr>"))
    # 3. rad with degree
    frags.append(_omml(
        '<m:rad><m:radPr><m:degHide m:val="0"/></m:radPr><m:deg>' + _mr("3")
        + "</m:deg><m:e>" + _mr("x+y") + "</m:e></m:rad>"))
    # 4. func — Word writes the argument as a direct m:e child (valid OMML;
    # the old m:fArg forge was invalid -> pandoc emitted `$$$$`, D8 was a
    # generator artifact — FixtureVerify §6.2)
    frags.append(_omml(
        '<m:func><m:funcPr><m:ctrlPr><w:rPr><w:i/></w:rPr></m:ctrlPr></m:funcPr>'
        "<m:fName>" + _mr("sin") + "</m:fName><m:e>" + _mr("x") + "</m:e></m:func>"))
    # 5. limLow + limUpp combos
    frags.append(_omml(
        '<m:limLow><m:e>' + _mr("lim") + "</m:e><m:lim>" + _mr("x→0") + "</m:lim></m:limLow>"
        + _mr("f(x)") +
        '<m:limUpp><m:e>' + _mr("max") + "</m:e><m:lim>" + _mr("n→∞") + "</m:lim></m:limUpp>"))
    # 6. bar with explicit pos top AND bot
    frags.append(_omml(
        '<m:bar><m:barPr><m:pos m:val="top"/></m:barPr><m:e>' + _mr("AB") + "</m:e></m:bar>"
        + _mr(" ") +
        '<m:bar><m:barPr><m:pos m:val="bot"/></m:barPr><m:e>' + _mr("CD") + "</m:e></m:bar>"))
    # 7. groupChr both directions, Word glyph pair ︸/︷ and Unicode 23DE/23DF
    for chr_, pos in (("︸", "bot"), ("︷", "top"), ("⏟", "bot"), ("⏞", "top")):
        frags.append(_omml(
            f'<m:groupChr><m:groupChrPr><m:chr m:val="{chr_}"/><m:pos m:val="{pos}"/>'
            "</m:groupChrPr><m:e>" + _mr("a+b") + "</m:e></m:groupChr>"))
    # 8. nary limit displays: undOvr (limits above/below) and subSup (side)
    frags.append(_omml(
        '<m:nary><m:naryPr><m:chr m:val="∑"/><m:limLoc m:val="undOvr"/></m:naryPr>'
        "<m:sub>" + _mr("i=1") + "</m:sub><m:sup>" + _mr("n") + "</m:sup><m:e>"
        + _mr("a_i") + "</m:e></m:nary>"))
    frags.append(_omml(
        '<m:nary><m:naryPr><m:chr m:val="∫"/><m:limLoc m:val="subSup"/></m:naryPr>'
        "<m:sub>" + _mr("0") + "</m:sub><m:sup>" + _mr("1") + "</m:sup><m:e>"
        + _mr("x dx") + "</m:e></m:nary>"))
    # 9. inline math with borderBox (not display)
    frags.append(_omml('<m:d><m:dPr><m:borderBox/></m:dPr><m:e>' + _mr("y") + "</m:e></m:d>",
                       display=False))
    # 10. inline func (valid m:e shape — renders `$\log n$`)
    frags.append(_omml(
        '<m:func><m:fName>' + _mr("log") + "</m:fName><m:e>" + _mr("n") + "</m:e></m:func>",
        display=False))
    d.insert_in_body("".join(frags))
    return d


def fx_hyperlink_in_footnote():
    """Footnote containing external + internal (heading) links."""
    md = ("# Hyperlink Footnote Doc\n\n"
          "Body text with a footnote[^1].\n\n"
          "[^1]: The note links [external](https://example.com) and "
          "internal [Introduction](#introduction-1).\n\n"
          "## Introduction 1\n\n"
          "Target heading.\n")
    return Docx.from_md(md)


def fx_footnote_with_math():
    """Footnote with inline math and a display equation."""
    md = ("# Footnote Math Doc\n\n"
          "Claim[^1] restated[^2].\n\n"
          "[^1]: Inline math $E = m c^2$ inside a note.\n\n"
          "[^2]: Display math inside a note:\n\n"
          "    $$\\int_0^1 x\\,dx = \\frac{1}{2}$$\n")
    return Docx.from_md(md)


def fx_table_footnote_refs():
    """Table cells carrying footnote references."""
    md = ("# Table Footnote Doc\n\n"
          "| Col A | Col B |\n"
          "|-------|-------|\n"
          "| first[^a] | second[^b] |\n"
          "| plain | third[^c] |\n\n"
          "[^a]: Note on cell A1.\n\n"
          "[^b]: Note on cell B1 with math $x^2$.\n\n"
          "[^c]: Note on cell B2.\n")
    return Docx.from_md(md)


def fx_table_only():
    """Document whose only body content is a table."""
    d = Docx.from_md("# Table Only\n")
    tbl = (f'<w:tbl {DECL}><w:tblPr><w:tblW w:w="0" w:type="auto"/></w:tblPr>'
           '<w:tblGrid><w:gridCol w:w="3000"/><w:gridCol w:w="3000"/></w:tblGrid>'
           "<w:tr>" + _tc("A", width="3000") + _tc("B", width="3000") + "</w:tr>"
           "<w:tr>" + _tc("1", width="3000") + _tc("2", width="3000") + "</w:tr></w:tbl>")
    # remove the heading paragraph, keep only the table
    doc = d.doc()
    doc = re.sub(r"<w:body>.*?<w:sectPr", "<w:body>" + tbl + "<w:sectPr", doc, count=1, flags=re.S)
    d.set_doc(doc)
    return d


def _tc_nbsp(width):
    """Cell whose only content is a NBSP — the Word 'empty cell' shape pandoc
    renders as a whitespace-only row line (D13b, one candidate doc)."""
    return (f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/></w:tcPr>'
            '<w:p><w:r><w:t xml:space="preserve">\u00a0</w:t></w:r></w:p></w:tc>')


def fx_table_empty_rows():
    """Candidate-doc multiline shapes (D13 + D13b residuals):
    (1) headerless table with blank-separated rows incl. an all-NBSP row
    between content rows (Unterschriften-block shape),
    (2) header table whose body rows are all NBSP-only (empty cells)."""
    d = Docx.from_md("# Table Empty Rows\n\nText before.\n")
    grid = ('<w:tblGrid><w:gridCol w:w="3000"/><w:gridCol w:w="5000"/></w:tblGrid>')
    head = ('<w:tr><w:trPr><w:tblHeader/></w:trPr>'
            + _tc("Lfd. Nr.", width="3000") + _tc("Gegenstand", width="5000") + "</w:tr>")
    t1 = (f'<w:tbl {DECL}><w:tblPr><w:tblW w:w="0" w:type="auto"/></w:tblPr>' + grid
          + "<w:tr>" + _tc("FELD-1", width="3000") + _tc("FELD-2", width="5000") + "</w:tr>"
          + "<w:tr>" + _tc("Ort, den", width="3000") + _tc("Ort, den", width="5000") + "</w:tr>"
          + "<w:tr>" + _tc_nbsp("3000") + _tc_nbsp("5000") + "</w:tr>"
          + "<w:tr>" + _tc("Unterschrift A", width="3000") + _tc("Unterschrift B", width="5000") + "</w:tr>"
          + "</w:tbl>")
    t2 = (f'<w:tbl {DECL}><w:tblPr><w:tblW w:w="0" w:type="auto"/></w:tblPr>' + grid + head
          + ("<w:tr>" + _tc_nbsp("3000") + _tc_nbsp("5000") + "</w:tr>") * 3
          + "</w:tbl>")
    d.insert_in_body(t1
                     + f'<w:p {DECL}><w:r><w:t>Between the tables.</w:t></w:r></w:p>'
                     + t2
                     + f'<w:p {DECL}><w:r><w:t>After the tables.</w:t></w:r></w:p>')
    return d


def fx_footnote_only():
    """Body = a single paragraph that is only a footnote reference."""
    md = ("Body[^1]\n\n"
          "[^1]: The whole document is this one footnote.\n")
    return Docx.from_md(md)


FIXTURES = {
    "footnotes_real": fx_footnotes,
    "endnotes": fx_endnotes,
    "toc_field": fx_toc_field,
    "seq_page_fields": fx_seq_page_fields,
    "tracked_changes": fx_tracked_changes,
    "comments": fx_comments,
    "multilevel_numbering": fx_multilevel_numbering,
    "nested_table": fx_nested_table,
    "merged_cells": fx_merged_cells,
    "section_breaks": fx_section_breaks,
    "header_footer": fx_header_footer,
    "rtl_text": fx_rtl,
    "east_asian": fx_east_asian,
    "emf_wmf": fx_emf_wmf,
    "svg_image": fx_svg_image,
    "dup_media": fx_dup_media,
    "empty_document": fx_empty_document,
    "image_only": fx_image_only,
    "long_doc_10k": fx_long_doc,
    "math_edge": fx_math_edge,
    "hyperlink_in_footnote": fx_hyperlink_in_footnote,
    "footnote_with_math": fx_footnote_with_math,
    "table_footnote_refs": fx_table_footnote_refs,
    "table_only": fx_table_only,
    "table_empty_rows": fx_table_empty_rows,
    "footnote_only": fx_footnote_only,
}


def main():
    OUTDIR.mkdir(parents=True, exist_ok=True)
    sel = sys.argv[1:] or list(FIXTURES)
    for name in sel:
        d = FIXTURES[name]()
        d.save(OUTDIR / f"{name}.docx")
        print(f"built {name}.docx")


if __name__ == "__main__":
    main()
