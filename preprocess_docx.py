#!/usr/bin/env python3
"""
Pre-process a .docx so that Pandoc can emit Obsidian-flavoured markdown with:
  - cyan text    -> ==highlight==   (bold stripped)  [markers emitted as the
                     HL_SENTINEL, restored by postprocess after ==-escaping]
  - orange text  -> **bold**
  - red text     -> ~~strikethrough~~
  - olive text   -> *italic*
  - italic text  -> stays italic    (Pandoc handles this natively)
  - Consolas blocks            -> fenced ``` code block ```
  - Courier New blocks w/ math  -> bracketed for an Obsidian [!pseudo] callout
    (consecutive monospace paragraphs are merged into one block)

Run postprocess.py on Pandoc's output afterwards to finish the callouts,
single-line the inline math, and fix image links.

It edits the docx XML in place (standard library only: zipfile + ElementTree),
writing a NEW .docx. Math, images, tables, headings etc. convert exactly as
Pandoc normally does.

Usage:
    python3 preprocess_docx.py input.docx output.preprocessed.docx
"""

import re
import copy
import shutil
import zipfile
import xml.etree.ElementTree as ET

import config as _config

# ---- convention targets (config.py DEFAULTS; --config PATH overrides) -----
# The knob values below are (re)bound by _apply_config() after this block;
# the defaults reproduce the previous hardcoded behaviour exactly.
CYAN   = set()                             # -> ==highlight==  (bold stripped)
# T2: highlight markers are emitted as a sentinel (restored to `==` by
# postprocess AFTER escaping source-literal `==`). Printable + XML-valid;
# zero collisions in the corpus (md + docx text); survives pandoc verbatim.
HL_SENTINEL = "\u00a7\u00a7HL\u00a7\u00a7"
# Z1 (math-adj-sup): m:oMath elements whose text-bearing runs were ALL cyan
# (populated by strip_math_color BEFORE it strips them; consulted by the
# cyan-span grouping in process_prose_paragraph to start a highlight at the
# math when the cyan run continues into an adjacent superscript).
CYAN_OMATH_ELS: set = set()
ORANGE = set()                             # -> **bold**
RED    = set()                             # -> ~~strikethrough~~
OLIVE  = set()                             # -> *italic*
MONO   = set()                             # -> code block (FI: + Menlo; W-P7: + Liberation Mono)
MATH_FONT = ""                             # math text font; transparent in
                                           # otherwise-mono paragraphs
HEADING_PSTYLE = None                      # FI guard: heading paragraphs are
                                           # structure, never fenced as code
                                           # (a corpus doc's Heading5 carries
                                           # 00CodeCar -> would lose a heading)
H1_STYLE_IDS = set()                       # headings.h1_style_ids: styleIds treated as H1
CUSTOM_H_ID = None                         # headings.custom_id_pattern (compiled; group 1 = level)
HEADING_PSTYLE_NAME = re.compile(r"^(?:heading \d+|title|paper title)$", re.I)
                                          # W-P4/P5/P10: same test on the
                                          # styles.xml w:name (locale-proof:
                                          # berschrift8 = "heading 8",
                                          # Titre1 = "heading 1")
CODE_STYLE_ID = "SourceCode"              # Pandoc reads style named "Source Code"
# W-P6: cp1252 mojibake of the smart quotes/quotes stored as C1 control
# chars in w:t (U+0092 = ' in cp1252). Map the four quote controls, strip the
# rest of the C1 block (U+0080-U+009F) — no legitimate text content there.
CP1252_C1 = {"\u0091": "\u2018", "\u0092": "\u2019",
             "\u0093": "\u201C", "\u0094": "\u201D"}
C1_CONTROLS = re.compile(r"[\u0080-\u009f]")
# HddVerify W-B11: Wingdings PUA glyphs. Pandoc maps w:sym
# Wingdings F0F3 -> ⬄ (fine — the docs' own sibling rendering) but F0E0 ->
# U+1F86A (Supplemental Arrows-C, tofu in most UI fonts); literal PUA chars
# in w:t survive verbatim (one candidate doc: 3 raw U+F0F3). User ruling on targets:
# F0F3 -> ⬄ (U+2B04), F0E0 -> → (U+2192).
WINGDINGS_PUA = {"\uF0F3": "\u2B04", "\uF0E0": "\u2192"}
WINGDINGS_SYM = {"F0E0": "\u2192"}   # w:sym chars to rewrite (F0F3: pandoc OK)
# W-P2/W-P3 (C6): caption styleIds localize too (a localized doc's Beschriftung =
# w-name "caption"), so match styleId OR styles.xml w-name.
CAPTION_STYLE_ID = re.compile(r"^(?:Caption|TableCaption|Figure)$")
CAPTION_STYLE_NAME = re.compile(r"^(?:caption|table caption|figure)$", re.I)
# W-P9 (M2): list markers pandoc renders as fancy-list items Obsidian cannot
# parse (lettered/Roman items + their 4-space-indented children become code).
FANCY_NUMFMT = {"lowerLetter", "upperLetter", "lowerRoman", "upperRoman"}
# ---------------------------------------------------------------------------

_CFG = _config.load()


def _apply_config(path=None):
    """(Re)bind the convention globals from the merged config (DEFAULTS when
    path is None). Called once at import and again from the --config CLI flag
    before main(); compiled regexes are rebuilt and every rule reads these
    module globals at call time, so the whole module follows the config."""
    global _CFG, CYAN, ORANGE, RED, OLIVE, MONO, MATH_FONT
    global HEADING_PSTYLE, H1_STYLE_IDS, CUSTOM_H_ID
    _CFG = _config.load(path)
    colors = _CFG["colors"]
    CYAN = {h.upper() for h in colors["highlight_hex"]}
    ORANGE = {h.upper() for h in colors["bold_hex"]}
    RED = {h.upper() for h in colors["strike_hex"]}
    OLIVE = {h.upper() for h in colors["italic_hex"]}
    MONO = set(_CFG["fonts"]["mono"])
    MATH_FONT = _CFG["fonts"]["math"]
    H1_STYLE_IDS = set(_CFG["headings"]["h1_style_ids"])
    alts = "".join("|" + re.escape(s) for s in _CFG["headings"]["h1_style_ids"])
    HEADING_PSTYLE = re.compile(r"^(?:Heading\d+%s)$" % alts)
    CUSTOM_H_ID = re.compile(_CFG["headings"]["custom_id_pattern"])


_apply_config()

WNS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W = "{" + WNS + "}"
MNS = "http://schemas.openxmlformats.org/officeDocument/2006/math"  # OMML math

PSEUDO_BEGIN = "ZZZPSEUDOBEGINZZZ"   # sentinels the post-processor turns into
PSEUDO_END = "ZZZPSEUDOENDZZZ"       # an Obsidian > [!pseudo] callout


def qn(tag):
    return W + tag


def register_namespaces(raw):
    """Preserve all xmlns prefixes from the original file on output."""
    for _, (prefix, uri) in ET.iterparse(
        __import__("io").BytesIO(raw), events=["start-ns"]
    ):
        try:
            ET.register_namespace(prefix, uri)
        except ValueError:
            pass


def restore_root_namespaces(raw, new_xml):
    """Re-inject the original root tag's xmlns:* declarations that ET.tostring
    dropped because no element/attribute in the tree uses them any more.
    mc:Ignorable may still list those prefixes, so dropping the declarations
    makes the reserialized part invalid OOXML (CA-4: Word refuses it)."""
    def root_bounds(b):
        i = b.find(b"<")
        if i == -1:
            return -1, -1
        if b[i:i + 5] == b"<?xml":
            j = b.find(b"?>", i)
            i = b.find(b"<", j) if j != -1 else -1
        j = b.find(b">", i) if i != -1 else -1
        return i, j

    i, j = root_bounds(raw)
    if i == -1:
        return new_xml
    orig_pairs = re.findall(rb'xmlns(?::[A-Za-z0-9_.-]+)?="[^"]*"', raw[i:j])
    i2, j2 = root_bounds(new_xml)
    if i2 == -1:
        return new_xml
    declared = set(re.findall(rb'xmlns(?::[A-Za-z0-9_.-]+)?="[^"]*"', new_xml[i2:j2]))
    missing = [p for p in orig_pairs if p not in declared]
    if not missing:
        return new_xml
    return new_xml[:j2] + (" " + " ".join(x.decode() for x in missing)).encode() + new_xml[j2:]


def run_color(rpr):
    if rpr is None:
        return None
    c = rpr.find(qn("color"))
    if c is None:
        return None
    val = c.get(W + "val")
    return val.upper() if val and val.lower() != "auto" else None


def build_style_color_map(styles_root):
    """Map character styleId -> direct colour (upper hex) from styles.xml.

    Covers named styles like AccentsColor (=bold+00FDFF) whose colour is not
    present as direct run formatting and would otherwise be missed."""
    m = {}
    if styles_root is None:
        return m
    for st in styles_root.findall(qn("style")):
        sid = st.get(W + "styleId")
        if not sid:
            continue
        rpr = st.find(qn("rPr"))
        if rpr is None:
            continue
        c = rpr.find(qn("color"))
        if c is not None:
            val = c.get(W + "val")
            if val and val.lower() != "auto":
                m[sid] = val.upper()
    return m


def build_style_name_map(styles_root):
    """styleId -> canonical w:name from styles.xml (shared resolver for the
    HddVerify wave-H2 fixes: styleIds localize — 'Titel' has w-name 'Title',
    'berschrift8' has w-name 'heading 8', 'Beschriftung' has w-name
    'caption' — the w:name is locale-stable, the styleId is not)."""
    m = {}
    if styles_root is None:
        return m
    for st in styles_root.findall(qn("style")):
        sid = st.get(W + "styleId")
        nm = st.find(qn("name"))
        if sid and nm is not None:
            m[sid] = (nm.get(W + "val") or "").strip()
    return m


def is_heading_pstyle(sid, name_map=None):
    """True if the paragraph style is a heading/Title style — matched on the
    styleId (English docs) OR on the styles.xml w:name (localized docs)."""
    if not sid:
        return False
    if HEADING_PSTYLE.match(sid):
        return True
    nm = (name_map or {}).get(sid, "")
    return bool(HEADING_PSTYLE_NAME.match(nm))


def is_caption_pstyle(sid, name_map=None):
    """True for Word's caption styles (Caption / TableCaption / Figure) —
    styleId match plus locale-proof w-name match ('Beschriftung')."""
    if not sid:
        return False
    if CAPTION_STYLE_ID.match(sid):
        return True
    nm = (name_map or {}).get(sid, "")
    return bool(CAPTION_STYLE_NAME.match(nm))


def heading_target_sid(styles_root, name_map, level):
    """StyleId to use for `level` headings so Pandoc (which maps by w:name)
    recognizes it: the doc's own style whose w-name is 'heading N' (localized
    docs: berschrift1 / Titre6), else the standard 'HeadingN' id when defined,
    else inject a minimal style with that w-name (same pattern as
    ensure_code_style). Returns the styleId."""
    want = "heading %d" % level
    for st in styles_root.findall(qn("style")) if styles_root is not None else []:
        sid = st.get(W + "styleId")
        nm = st.find(qn("name"))
        if sid and nm is not None and (nm.get(W + "val") or "").strip().lower() == want:
            return sid
    std = "Heading%d" % level
    if std in (name_map or {}):
        return std
    if styles_root is not None:
        st = ET.SubElement(styles_root, qn("style"))
        st.set(W + "type", "paragraph")
        st.set(W + "styleId", std)
        ET.SubElement(st, qn("name")).set(W + "val", want)
    return std


def build_style_emphasis_map(styles_root):
    """W-P10/M10: styleId -> {'b'|'i'|'strike': True/False} resolved
    through the basedOn chain (nearest explicit definition wins; ECMA default
    off). Pandoc does NOT inherit run emphasis from paragraph styles (auditor
    probe: a custom address style's w:i renders upright), so the runs get the
    emphasis applied directly. Only styles with an explicit on/off value appear."""
    m = {}
    if styles_root is None:
        return m
    direct = {}
    based = {}
    for st in styles_root.findall(qn("style")):
        sid = st.get(W + "styleId")
        if not sid:
            continue
        rpr = st.find(qn("rPr"))
        d = {}
        if rpr is not None:
            for tag in ("b", "i", "strike"):
                el = rpr.find(qn(tag))
                if el is not None:
                    d[tag] = (el.get(W + "val") or "1").lower() not in ("0", "false", "none")
        direct[sid] = d
        b = st.find(qn("basedOn"))
        if b is not None:
            based[sid] = b.get(W + "val")
    for sid in direct:
        resolved = {}
        cur, seen = sid, set()
        while cur and cur not in seen:
            seen.add(cur)
            for tag in ("b", "i", "strike"):
                if tag not in resolved and tag in direct.get(cur, {}):
                    resolved[tag] = direct[cur][tag]
            cur = based.get(cur)
        if resolved:
            m[sid] = resolved
    return m


def effective_color(r, style_map, pstyle=None):
    """Direct run colour first, else the colour of its rStyle (named style),
    else the colour of the paragraph's pStyle (house
    styles like 00Important/00NormalGrasTurquoise/00Comments are paragraph
    styles; runs carry no direct colour)."""
    rpr = r.find(qn("rPr"))
    if rpr is None:
        return style_map.get(pstyle) if pstyle else None
    direct = run_color(rpr)
    if direct is not None:
        return direct
    rs = rpr.find(qn("rStyle"))
    if rs is not None:
        sid = rs.get(W + "val")
        if sid and sid in style_map:
            return style_map[sid]
    if pstyle and pstyle in style_map:
        return style_map[pstyle]
    return None


def run_font(rpr):
    if rpr is None:
        return None
    f = rpr.find(qn("rFonts"))
    if f is None:
        return None
    v = f.get(W + "ascii") or f.get(W + "hAnsi") or f.get(W + "cs")
    # W-P7: LibreOffice writes composite family names — one candidate doc's
    # PreformattedText style carries "Liberation Mono;monospace"; the base
    # name before ';' is the font (corpus: no ';' in any font name whose base
    # is in MONO/Cambria Math -> normalization is a corpus no-op).
    return v.split(";")[0] if v else v


def build_style_font_map(styles_root):
    """Map styleId -> font name from styles.xml rPr/rFonts, following the
    basedOn chain (FI: mono formatting applied via character/paragraph
    styles, e.g. 00Code/00CodeCar/HTMLPreformatted/HTMLCode, was invisible
    to classify() which read only direct w:rFonts)."""
    m = {}
    if styles_root is None:
        return m
    direct = {}
    based = {}
    all_sids = set()
    for st in styles_root.findall(qn("style")):
        sid = st.get(W + "styleId")
        if not sid:
            continue
        all_sids.add(sid)
        rpr = st.find(qn("rPr"))
        if rpr is not None:
            f = run_font(rpr)
            if f:
                direct[sid] = f
        b = st.find(qn("basedOn"))
        if b is not None:
            based[sid] = b.get(W + "val")
    for sid in all_sids:
        cur, seen = sid, set()
        while cur and cur not in seen:
            seen.add(cur)
            if cur in direct:
                m[sid] = direct[cur]
                break
            cur = based.get(cur)
    return m


def doc_default_font(styles_root):
    """Font of w:docDefaults/rPrDefault/rPr (last link of the style chain);
    theme-only rFonts (asciiTheme) resolve to None -> not mono."""
    if styles_root is None:
        return None
    dd = styles_root.find(qn("docDefaults"))
    if dd is None:
        return None
    rpd = dd.find(qn("rPrDefault"))
    if rpd is None:
        return None
    return run_font(rpd.find(qn("rPr")))


def paragraph_style_id(p):
    ppr = p.find(qn("pPr"))
    if ppr is not None:
        ps = ppr.find(qn("pStyle"))
        if ps is not None:
            return ps.get(W + "val")
    return None


def resolve_run_font(r, pstyle, style_font_map, default_font):
    """Run font through the style chain (FI): direct w:rFonts, else character
    style (rStyle), else paragraph style (pStyle), else docDefaults."""
    f = run_font(r.find(qn("rPr")))
    if f:
        return f
    rpr = r.find(qn("rPr"))
    if rpr is not None:
        rs = rpr.find(qn("rStyle"))
        if rs is not None:
            f = style_font_map.get(rs.get(W + "val"))
            if f:
                return f
    f = style_font_map.get(pstyle)
    if f:
        return f
    return default_font


def run_text_elems(r):
    return r.findall(qn("t"))


def run_has_text(r):
    return any((t.text or "") for t in run_text_elems(r))


def get_or_make_rpr(r):
    rpr = r.find(qn("rPr"))
    if rpr is None:
        rpr = ET.Element(qn("rPr"))
        r.insert(0, rpr)
    return rpr


# CT_RPr child order per ECMA-376 (w: namespace). Appending children at the
# end (ET.append) produces schema-invalid rPr (Word refuses it; pandoc
# tolerates), e.g. ['b','color','lang','bCs'].
_RPR_ORDER = ["rStyle", "rFonts", "b", "bCs", "i", "iCs", "caps", "smallCaps",
              "strike", "dstrike", "outline", "shadow", "emboss", "imprint",
              "noProof", "snapToGrid", "vanish", "webHidden", "color",
              "spacing", "w", "kern", "position", "sz", "szCs", "highlight",
              "u", "effect", "bdr", "shd", "fitText", "vertAlign", "rtl",
              "cs", "em", "lang", "eastAsianLayout", "specVanish", "oMath"]
_RPR_RANK = {t: i for i, t in enumerate(_RPR_ORDER)}


def rpr_insert(rpr, tag):
    """Insert an empty <w:tag> child at its CT_RPr schema position."""
    el = ET.Element(qn(tag))
    rank = _RPR_RANK[tag]
    for i, child in enumerate(rpr):
        name = child.tag[len(W):] if child.tag.startswith(W) else ""
        if _RPR_RANK.get(name, 99) > rank:
            rpr.insert(i, el)
            return el
    rpr.append(el)
    return el


def _enable_or_add(rpr, tag):
    """Add <w:tag/> or, if present with an explicit off value, turn it on
    (w:b w:val="0" must not silently block the colour->bold rule, CA-8)."""
    el = rpr.find(qn(tag))
    if el is None:
        rpr_insert(rpr, tag)
    elif (el.get(W + "val") or "1").lower() in ("0", "false", "none"):
        el.set(W + "val", "1")


def make_bold(r):
    rpr = get_or_make_rpr(r)
    _enable_or_add(rpr, "b")
    _enable_or_add(rpr, "bCs")


def make_not_bold(r):
    """Explicitly turn bold OFF (overrides bold inherited from a style)."""
    rpr = get_or_make_rpr(r)
    for tag in ("b", "bCs"):
        el = rpr.find(qn(tag))
        if el is None:
            el = rpr_insert(rpr, tag)
        el.set(W + "val", "0")


def make_italic(r):
    rpr = get_or_make_rpr(r)
    _enable_or_add(rpr, "i")
    _enable_or_add(rpr, "iCs")


def make_strike(r):
    rpr = get_or_make_rpr(r)
    _enable_or_add(rpr, "strike")


def prepend_marker(r, marker):
    # Insert AFTER any leading whitespace so the marker hugs the text
    # (Obsidian needs `==text`, not `== text`).
    ts = run_text_elems(r)
    if ts:
        txt = ts[0].text or ""
        lead = txt[:len(txt) - len(txt.lstrip())]
        ts[0].text = lead + marker + txt[len(lead):]
        ts[0].set("{http://www.w3.org/XML/1998/namespace}space", "preserve")


def append_marker(r, marker):
    # Insert BEFORE any trailing whitespace so the marker hugs the text
    # (Obsidian needs `text==`, not `text ==`).
    ts = run_text_elems(r)
    if ts:
        txt = ts[-1].text or ""
        stripped = txt.rstrip()
        ts[-1].text = stripped + marker + txt[len(stripped):]
        ts[-1].set("{http://www.w3.org/XML/1998/namespace}space", "preserve")


def _vert_align(r):
    """Direct w:vertAlign value of a run ('superscript'/'subscript'/None)."""
    rpr = r.find(qn("rPr"))
    va = rpr.find(qn("vertAlign")) if rpr is not None else None
    return va.get(W + "val") if va is not None else None


def _new_hl_marker_run():
    mr = ET.Element(qn("r"))
    t = ET.SubElement(mr, qn("t"))
    t.text = HL_SENTINEL
    t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    return mr


def _place_hl_opener(r, pmap):
    """Z1 (math-adj-sup): the §§HL§§ opener must NEVER land inside a ^…^/~…~
    span. A Word superscript/subscript run's text is wrapped by pandoc in
    ^…^/~…~, so prepending the marker to such a run produced
    `$\\mathbf{r}$^§§HL§§th^-order …:§§HL§§` (shipped corpus defect:
    Obsidian pairs `==th^-order …:==` — highlight boundary inside the
    superscript delimiters). Emit the marker as its own plain run BEFORE the
    vertAlign run instead; and when that run is directly preceded by an
    all-cyan m:oMath (the source highlight logically starts in the math —
    the cyan Krylov '$r$' + superscript 'th'), place it before the MATH so
    the highlight wraps the whole logical run per source colours."""
    if _vert_align(r) not in ("superscript", "subscript"):
        prepend_marker(r, HL_SENTINEL)
        return
    par = pmap.get(r)
    if par is None:                      # unreachable: runs are p descendants
        prepend_marker(r, HL_SENTINEL)
        return
    idx = list(par).index(r)
    if idx > 0 and par[idx - 1].tag == "{" + MNS + "}oMath" \
            and par[idx - 1] in CYAN_OMATH_ELS:
        idx -= 1
    par.insert(idx, _new_hl_marker_run())


def _place_hl_closer(r, pmap):
    """Z1 mirror of _place_hl_opener: a cyan span ENDING on a vertAlign run
    would trap the closer inside ^…^ (`^th§§HL§§^`) — emit it as a plain run
    after the run instead. (Corpus: 0 such sites — defense.)"""
    if _vert_align(r) not in ("superscript", "subscript"):
        append_marker(r, HL_SENTINEL)
        return
    par = pmap.get(r)
    if par is None:
        append_marker(r, HL_SENTINEL)
        return
    par.insert(list(par).index(r) + 1, _new_hl_marker_run())


def set_pstyle(p, style_id):
    ppr = p.find(qn("pPr"))
    if ppr is None:
        ppr = ET.Element(qn("pPr"))
        p.insert(0, ppr)
    ps = ppr.find(qn("pStyle"))
    if ps is None:
        ps = ET.SubElement(ppr, qn("pStyle"))
    ps.set(W + "val", style_id)


def flatten_paragraph(p):
    """Drop list membership and indentation so the paragraph is top-level
    (otherwise Pandoc nests code/pseudo blocks in blockquotes or lists)."""
    ppr = p.find(qn("pPr"))
    if ppr is None:
        return
    for tag in ("numPr", "ind"):
        el = ppr.find(qn(tag))
        if el is not None:
            ppr.remove(el)


def preserve_spaces(p):
    """Turn runs of 2+ spaces into non-breaking spaces so Pandoc keeps the
    pseudocode indentation/alignment (it otherwise collapses them to one)."""
    for t in p.iter(qn("t")):
        if t.text and "  " in t.text:
            t.text = re.sub(r" {2,}", lambda m: "\u00A0" * len(m.group(0)), t.text)
            t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")


def ensure_code_style(styles_root):
    for st in styles_root.findall(qn("style")):
        name = st.find(qn("name"))
        if name is not None and (name.get(W + "val") or "").lower() == "source code":
            return st.get(W + "styleId")
    st = ET.SubElement(styles_root, qn("style"))
    st.set(W + "type", "paragraph")
    st.set(W + "styleId", CODE_STYLE_ID)
    ET.SubElement(st, qn("name")).set(W + "val", "Source Code")
    return CODE_STYLE_ID


def paragraph_runs(p):
    """All w:r runs of the paragraph, including runs nested inside
    w:hyperlink / w:ins / w:smartTag / w:fldSimple (CA-3: direct-children-only
    made their colours invisible to every rule). Runs of a nested w:p (text
    box) and OMML math runs are excluded."""
    mns = "{" + MNS + "}"
    runs = []

    def walk(el):
        for child in el:
            if child.tag == qn("p") or child.tag.startswith(mns):
                continue
            if child.tag == qn("r"):
                runs.append(child)
            else:
                walk(child)

    walk(p)
    return runs


def para_has_math(p):
    """True if the paragraph contains any OMML math object."""
    prefix = "{" + MNS + "}"
    return any(el.tag.startswith(prefix) for el in p.iter())


def _math_glyph_content(el, mp):
    """True if a math region with blank m:t still carries a visible glyph in
    an ATTRIBUTE: nary operator char (the ∐-only region was deleted as
    'empty'), groupChr (︸/︷), a non-default accent char, or non-default
    delimiter chars on m:d. Defaults per ECMA-376: nary ∫, acc ̂, d ( )."""
    for nary in el.iter(mp + "nary"):
        pr = nary.find(mp + "naryPr")
        if pr is not None:
            c = pr.find(mp + "chr")
            if c is not None:
                v = c.get(mp + "val") or ""
                if v and v != "\u222B":              # non-default operator
                    return True
    for gc in el.iter(mp + "groupChr"):
        pr = gc.find(mp + "grpChrPr")
        if pr is not None:
            c = pr.find(mp + "chr")
            if c is not None and (c.get(mp + "val") or ""):
                return True                          # brace/underline glyph
    for acc in el.iter(mp + "acc"):
        pr = acc.find(mp + "accPr")
        if pr is not None:
            c = pr.find(mp + "chr")
            if c is not None:
                v = c.get(mp + "val") or ""
                if v and v != "\u0302":              # non-default accent
                    return True
    for d in el.iter(mp + "d"):
        pr = d.find(mp + "dPr")
        if pr is not None:
            for tag in ("begChr", "endChr"):
                c = pr.find(mp + tag)
                if c is not None:
                    v = c.get(mp + "val") or ""
                    if v and v != "." and v not in "()":
                        return True                  # visible delimiter
    return False


INVISIBLE_CHARS = "\u00AD\u200B\uFEFF"   # soft hyphen, ZWSP, BOM


def strip_invisible_hyphenation(root):
    """WL-C2 (S1-15, S8-10, S10-5, S11-13, S15-8/17/45): the U+00AD SOFT HYPHEN
    chars in the md are INJECTED by Pandoc from the <w:softHyphen/> element —
    stage trace: docx literal U+00AD = 0, pre.docx = 0, raw pandoc = 7, final
    md = 7 (Word stores discretionary-hyphenation hints as elements, 220 of
    them corpus-wide). They are invisible in Obsidian and break text search
    (S15-45 'Depart\xadment'). Remove every w:softHyphen element so Pandoc has
    nothing to translate. Also strip literal invisible chars from w:t/m:t text
    (95 U+200B ZWSP in the docx, 2 survive into md — source-carried, same
    damage class). The worklist's 'outside code' proviso is moot: no invisible
    char occurs inside a code fence anywhere in the corpus."""
    parents = {c: p for p in root.iter() for c in p}
    removed = 0
    for el in list(root.iter(qn("softHyphen"))):
        par = parents.get(el)
        if par is not None:
            par.remove(el)
            removed += 1
    mp = "{" + MNS + "}"
    for t in list(root.iter(qn("t"))) + list(root.iter(mp + "t")):
        if not t.text:
            continue
        before = t.text
        for c in INVISIBLE_CHARS:                 # WL-C2: soft hyphen, ZWSP, BOM
            t.text = t.text.replace(c, "")
        for k, v in CP1252_C1.items():            # W-P6: U+0092 -> ' etc.
            t.text = t.text.replace(k, v)
        for k, v in WINGDINGS_PUA.items():        # W-B11: Wingdings PUA
            t.text = t.text.replace(k, v)
        t.text = C1_CONTROLS.sub("", t.text)      # remaining C1 controls: no text content
        if t.text != before:
            removed += 1
    # W-B11: w:sym Wingdings F0E0 -> a plain-text run (pandoc's own sym
    # map emits U+1F86A — tofu risk; corpus: 13 sites / 4 docs). The run's
    # rPr is kept (the w:sym sits inside w:r next to its rPr).
    for el in list(root.iter(qn("sym"))):
        if (el.get(qn("char")) or "").upper() in WINGDINGS_SYM \
                and "wingding" in (el.get(qn("font")) or "").lower():
            par = parents.get(el)
            if par is not None:
                # inside an OMML run (m:r) the text element is m:t, else w:t
                t = ET.Element(mp + "t" if par.tag == mp + "r" else qn("t"))
                t.text = WINGDINGS_SYM[(el.get(qn("char"))).upper()]
                idx = list(par).index(el)
                par.remove(el)
                par.insert(idx, t)
                removed += 1
    return removed


def hoist_textbox_captions(root, style_name_map=None):
    """WL-C1 (S15-27, S15-40, S16-1): Pandoc renders w:txbxContent (floating
    text box) text ONLY as the alt text of the adjacent image, and fix_images
    drops alt text -> figure captions were lost (3 corpus docs, a 'FIGURE 1:
    …' caption next to image3/image2). Hoist each distinct txbxContent's
    paragraphs into their own prose paragraph at the drawing: the host
    paragraph is split after its LAST drawing-bearing run (one corpus doc
    carries the textbox run BEFORE the image run — splitting after the txbx
    run alone
    left a textbox-only paragraph which Pandoc re-emitted as a duplicate
    caption), then the hoisted txbxContent elements are removed so Pandoc can
    neither re-emit them (alt text or body paragraph) — the embed line is
    unchanged (fix_images dropped the alt anyway). The mc:Choice and
    mc:Fallback copies carry identical text -> deduped by text. Corpus census:
    exactly 2 txbxContent (1 logical caption) in each of the 3 docs, 0 in all
    other 46 docs -> every other document is byte-unchanged.

    W-P1 (C1): hoist ALL block children of the txbxContent, not just
    w:p — one candidate doc's escape-sequence table lives in a w:tbl inside
    the textbox and was stripped with the container (docx children
    ['tbl','p'] x2 ->
    'Formfeed' table lost). The txbxContent is removed only after every child
    was hoisted (same strip, complete move).

    W-P2 (C6): a hoisted Caption-STYLED paragraph sitting next to an
    image-only paragraph is re-absorbed by Pandoc as that image's ALT (which
    fix_images drops) — the caption is lost again one step later (one
    candidate doc's 'Figure 2: …' caption). Strip the caption pStyle on
    hoisted paragraphs so they
    stay prose; matched via styleId OR styles.xml w-name (locale-proof)."""
    parents = {c: p for p in root.iter() for c in p}
    hoisted = 0
    for p in list(root.iter(qn("p"))):
        anc = parents.get(p)                       # skip paragraphs INSIDE a textbox
        while anc is not None:
            if anc.tag == qn("txbxContent"):
                break
            anc = parents.get(anc)
        if anc is not None:
            continue
        tbs = list(p.iter(qn("txbxContent")))
        if not tbs:
            continue
        parent = parents.get(p)
        if parent is None:
            continue
        seen = set()
        caps = []
        for tb in tbs:
            key = "".join(t.text or "" for t in tb.iter(qn("t")))
            if not key.strip() or key in seen:
                continue                            # empty or Choice/Fallback dup
            seen.add(key)
            for cp in tb:                           # W-P1: ALL block children (w:p, w:tbl)
                cp = copy.deepcopy(cp)
                if cp.tag == qn("p"):               # W-P2: hoisted Caption-styled para
                    ppr0 = cp.find(qn("pPr"))       # must not be re-absorbed as image alt
                    if ppr0 is not None:
                        ps0 = ppr0.find(qn("pStyle"))
                        if ps0 is not None and is_caption_pstyle(ps0.get(W + "val"), style_name_map):
                            ppr0.remove(ps0)
                caps.append(cp)
        if not caps:
            continue
        for tb in tbs:                              # neutralize (no alt / no dup)
            tbpar = parents.get(tb)
            if tbpar is not None:
                tbpar.remove(tb)
        kids = list(p)
        idx = -1
        for i2, ch in enumerate(kids):              # last drawing-bearing run
            if ch.tag == qn("r") and any(True for _ in ch.iter(qn("drawing"))):
                idx = i2
        tail = kids[idx + 1:] if idx >= 0 else []
        for el in tail:
            p.remove(el)
        pidx = list(parent).index(p)
        if tail:                                    # post-drawing content -> new para
            ppr = p.find(qn("pPr"))
            p2 = ET.Element(qn("p"))
            if ppr is not None:
                p2.append(copy.deepcopy(ppr))
            p2.extend(tail)
        for off, cp in enumerate(caps):
            parent.insert(pidx + 1 + off, cp)
        if tail:
            parent.insert(pidx + 1 + len(caps), p2)
        hoisted += 1
    return hoisted


def _para_is_image_only(p):
    """Paragraph carrying a picture (w:drawing / w:pict / w:object preview)
    and no visible text — Pandoc's figure candidate. The picture elements sit
    INSIDE runs (w:r/w:object — one candidate doc's caption host is a nested
    w:object), so
    search descendants, not direct children."""
    if any((t.text or "").strip() for t in p.iter(qn("t"))):
        return False
    return (any(True for _ in p.iter(qn("drawing")))
            or any(True for _ in p.iter(qn("pict")))
            or any(True for _ in p.iter(qn("object"))))


def strip_caption_styles(root, style_name_map=None):
    """W-P3 (REQUIRED companion of shipped W-B6): Pandoc consumes a
    Caption-styled body paragraph adjacent to an image-only paragraph as that
    image's ALT/caption — fix_images drops the alt (accepted F3 rule), so with
    W-B6 (strip_anchor_spans before fix_images) the caption 'Abbildung 1.:
    …' would be lost (verifier both-order test: occurrences
    3->2). Strip the caption pStyle on such paragraphs so they stay prose
    paragraphs (the candidate doc ships '> Abbildung 1.: …' — Q7 ruling
    ACCEPTED). Scope:
    body-level paragraphs whose IMMEDIATELY PRECEDING or FOLLOWING sibling is
    image-only (pandoc's captioned-figure adjacency) — a caption elsewhere
    keeps its style. styleId OR styles.xml w-name match (locale-proof, shared
    resolver with W-P2). Corpus: 0 Caption-styled paragraphs -> no-op."""
    body = root.find(qn("body"))
    if body is None:
        return 0
    kids = list(body)
    n = 0

    def _neighbour_img(i, step):
        j = i + step
        while 0 <= j < len(kids):
            el = kids[j]
            if el.tag == qn("p"):
                has_txt = any((t.text or "").strip() for t in el.iter(qn("t")))
                if not has_txt and not _para_is_image_only(el):
                    j += step          # empty paragraph — pandoc emits no block
                    continue
                return el.tag == qn("p") and _para_is_image_only(el)
            return False
            # non-paragraph neighbour (a table) breaks the pairing
        return False

    for i, p in enumerate(kids):
        if p.tag != qn("p"):
            continue
        ppr = p.find(qn("pPr"))
        if ppr is None:
            continue
        ps = ppr.find(qn("pStyle"))
        if ps is None or not is_caption_pstyle(ps.get(W + "val"), style_name_map):
            continue
        if _neighbour_img(i, -1) or _neighbour_img(i, +1):
            ppr.remove(ps)
            n += 1
    return n


# ---- W-P8 (C2): chart / OLE placeholders -----------------------------------
# User ruling (HddVerify Q1): BOTH a `> [!missing]` callout (the loss becomes
# visible) AND a GFM pipe table when the chart's cached data (c:numCache)
# parses; OLE objects with a PNG/JPEG preview blip are rewritten as inline
# drawings so Pandoc extracts the preview (07: pandoc silently drops
# w:object/v:rect previews — the two PNGs were lost); EMF/WMF previews already
# survive as embeds (W-S1 converts them to PNG at extract time — separate
# wave); objects without a preview get a callout-only placeholder.
# The rendered markdown travels through Pandoc inside an alphanumeric sentinel
# paragraph (ZZZCHART<hex-of-utf8>ZZZ — hex never triggers markdown escaping,
# probed) and is decoded by postprocess.render_chart_placeholders.
CNS = "{http://schemas.openxmlformats.org/drawingml/2006/chart}"
ANS = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
RNS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
WPRNS = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
PICNS = "{http://schemas.openxmlformats.org/drawingml/2006/picture}"
VMLV = "{urn:schemas-microsoft-com:vml}"
VMLO = "{urn:schemas-microsoft-com:office:office}"
CHART_SENTINEL = re.compile(r"ZZZCHART([0-9a-f]+)ZZZ")


def _md_cell(s):
    """Escape a chart text fragment for a pipe-table cell / callout title."""
    s = (s or "").replace("\r", " ").replace("\n", " ").strip()
    for ch in ("\\", "|", "$", "*", "_", "`", "[", "]", "<", ">"):
        s = s.replace(ch, "\\" + ch)
    return s


def _chart_pts(el):
    """c:numCache/c:strCache under el -> list of point texts (idx-aligned)."""
    if el is None:
        return None
    for kind in ("numCache", "strCache"):
        cache = el.find(".//" + CNS + kind)
        if cache is None:
            continue
        cnt = cache.find(CNS + "ptCount")
        try:
            # OOXML: attributes on c: elements are written UN-prefixed (no
            # namespace) — `c:ptCount val="81"`, `c:pt idx="0"`.
            n = int(cnt.get("val")) if cnt is not None else 0
        except (TypeError, ValueError):
            n = 0
        vals = [""] * max(n, 0)
        for pt in cache.findall(CNS + "pt"):
            v = pt.find(CNS + "v")
            try:
                idx = int(pt.get("idx") or "0")
            except ValueError:
                continue
            if idx >= len(vals):
                vals += [""] * (idx - len(vals) + 1)
            vals[idx] = (v.text if v is not None and v.text else "")
        return vals
    return None


def _chart_series(zin, chart_root):
    """Parse c:ser elements -> list of dicts {name, x, y}. Scatter charts use
    c:xVal/c:yVal, bar/line charts c:cat/c:val; either may hold numCache or
    strCache. Returns None when no series carries a parseable value cache."""
    out = []
    for ser in chart_root.iter(CNS + "ser"):
        d = {"name": None, "x": None, "y": None}
        tx = ser.find(CNS + "tx")
        if tx is not None:
            names = _chart_pts(tx)
            if names:
                d["name"] = names[0]
            else:
                v = tx.find(".//" + CNS + "v")
                if v is not None and v.text:
                    d["name"] = v.text
        d["x"] = _chart_pts(ser.find(CNS + "xVal")) or _chart_pts(ser.find(CNS + "cat"))
        d["y"] = _chart_pts(ser.find(CNS + "yVal")) or _chart_pts(ser.find(CNS + "val"))
        if d["y"]:
            out.append(d)
    return out or None


def _chart_md(zin, rels, chart_rid, docpr_name):
    """Build the placeholder markdown (callout + data table when parseable)."""
    target = (rels.get(chart_rid) or "").lstrip("/")
    if target.startswith("../"):
        target = "word/" + target[3:]
    elif not target.startswith("word/"):
        target = "word/" + target
    name = (docpr_name or "").strip()
    xaxis = ""
    try:
        croot = ET.fromstring(zin.read(target))
    except Exception:
        croot = None
    if croot is not None:
        ttl = croot.find(CNS + "chart/" + CNS + "title")
        if ttl is not None:
            t = "".join(x.text or "" for x in ttl.iter(ANS + "t")).strip()
            if t:
                name = t
        ax = croot.find(CNS + "chart/" + CNS + "plotArea/" + CNS + "valAx")
        if ax is not None:
            at = ax.find(CNS + "title")
            if at is not None:
                xaxis = "".join(x.text or "" for x in at.iter(ANS + "t")).strip()
    name = name or "ohne Titel"
    sers = _chart_series(zin, croot) if croot is not None else None
    lines = []
    if sers:
        lines.append('> [!%s] Diagramm „%s“ — Daten:'
                     % (_CFG["callouts"]["missing_name"], _md_cell(name)))
        lines.append("")
        xs = [s["x"] for s in sers]
        ys = [s["y"] for s in sers]
        n = max(len(y) for y in ys)
        shared_x = all(x for x in xs) and all(x[:n] == xs[0][:n] for x in xs)
        if shared_x:
            head = [_md_cell(xaxis) if xaxis else "x"]
            for i, s in enumerate(sers):
                head.append(_md_cell(s["name"] or ("Serie %d" % (i + 1))))
            rows = [[_md_cell(xs[0][k] if k < len(xs[0]) else "")] +
                    [_md_cell(s["y"][k] if k < len(s["y"]) else "") for s in sers]
                    for k in range(n)]
        else:
            head, rows = [], []
            for i, s in enumerate(sers):
                base = _md_cell(s["name"] or ("Serie %d" % (i + 1)))
                head += [base + " x", base + " y"]
            for k in range(n):
                row = []
                for s in sers:
                    row.append(_md_cell(s["x"][k] if s["x"] and k < len(s["x"]) else ""))
                    row.append(_md_cell(s["y"][k] if k < len(s["y"]) else ""))
                rows.append(row)
        lines.append("| " + " | ".join(head) + " |")
        lines.append("|" + "|".join([" --- "] * len(head)) + "|")
        for r in rows:
            lines.append("| " + " | ".join(r) + " |")
    else:
        lines.append('> [!%s] Diagramm „%s“ — Daten nicht extrahierbar'
                     % (_CFG["callouts"]["missing_name"], _md_cell(name)))
    return lines


def _style_emu(style, attr):
    """Parse 'width:6in;height:211pt' VML style -> EMU for one attribute."""
    m = re.search(attr + r":([\d.]+)(pt|in|cm|mm)", style or "")
    if not m:
        return None
    val = float(m.group(1))
    per = {"pt": 12700, "in": 914400, "cm": 360000, "mm": 36000}[m.group(2)]
    return int(round(val * per))


def _ole_inline_drawing(rid, cx, cy, docpr_id, docpr_name):
    """Minimal valid inline w:drawing carrying the preview blip `rid`."""
    dr = ET.Element(qn("drawing"))
    inline = ET.SubElement(dr, WPRNS + "inline")
    for k, v in (("distT", "0"), ("distB", "0"), ("distL", "0"), ("distR", "0")):
        inline.set(WPRNS + k, v)
    ext = ET.SubElement(inline, WPRNS + "extent")
    ext.set("cx", str(cx)); ext.set("cy", str(cy))
    ee = ET.SubElement(inline, WPRNS + "effectExtent")
    for k in ("l", "t", "r", "b"):
        ee.set(k, "0")
    dp = ET.SubElement(inline, WPRNS + "docPr")
    dp.set("id", str(docpr_id)); dp.set("name", docpr_name)
    ET.SubElement(inline, WPRNS + "cNvGraphicFramePr")
    graphic = ET.SubElement(inline, ANS + "graphic")
    gd = ET.SubElement(graphic, ANS + "graphicData")
    gd.set("uri", "http://schemas.openxmlformats.org/drawingml/2006/picture")
    pic = ET.SubElement(gd, PICNS + "pic")
    nv = ET.SubElement(pic, PICNS + "nvPicPr")
    cnv = ET.SubElement(nv, PICNS + "cNvPr")
    cnv.set("id", "0"); cnv.set("name", docpr_name)
    ET.SubElement(nv, PICNS + "cNvPicPr")
    bf = ET.SubElement(pic, PICNS + "blipFill")
    blip = ET.SubElement(bf, ANS + "blip")
    blip.set(RNS + "embed", rid)
    stretch = ET.SubElement(bf, ANS + "stretch")
    ET.SubElement(stretch, ANS + "fillRect")
    spr = ET.SubElement(pic, PICNS + "spPr")
    xf = ET.SubElement(spr, ANS + "xfrm")
    off = ET.SubElement(xf, ANS + "off"); off.set("x", "0"); off.set("y", "0")
    ex = ET.SubElement(xf, ANS + "ext"); ex.set("cx", str(cx)); ex.set("cy", str(cy))
    pg = ET.SubElement(spr, ANS + "prstGeom"); pg.set("prst", "rect")
    ET.SubElement(pg, ANS + "avLst")
    return dr


def placeholder_charts_ole(doc_root, zin):
    """W-P8: replace chart drawings with sentinel paragraphs carrying the
    rendered placeholder markdown, and rewrite OLE objects whose preview blip
    is a web image (PNG/JPEG/GIF) into inline drawings Pandoc extracts.
    Corpus: 0 charts / 0 w:object -> no-op (verifier shape-absence scan)."""
    if zin is None:
        return 0
    rels = {}
    try:
        rr = ET.fromstring(zin.read("word/_rels/document.xml.rels"))
        for rel in rr:
            rid, tgt = rel.get("Id"), rel.get("Target")
            if rid and tgt:
                rels[rid] = tgt
    except Exception:
        pass
    parents = {c: p for p in doc_root.iter() for c in p}
    docpr_ids = [int(d.get("id") or "0") for d in doc_root.iter(WPRNS + "docPr")
                 if (d.get("id") or "").isdigit()]
    next_docpr = (max(docpr_ids) if docpr_ids else 100) + 1
    n = 0
    # (a) chart drawings -> sentinel paragraph
    for gd in list(doc_root.iter(ANS + "graphicData")):
        if "chart" not in (gd.get("uri") or ""):
            continue
        ch = gd.find(CNS + "chart")
        rid = ch.get(RNS + "id") if ch is not None else None
        node = gd
        while node is not None and node.tag != qn("drawing"):
            node = parents.get(node)
        if node is None:
            continue
        drawing = node
        run = parents.get(drawing)
        para = run
        while para is not None and para.tag != qn("p"):
            para = parents.get(para)
        host = parents.get(para)
        if run is None or para is None or host is None:
            continue
        dp = drawing.find(".//" + WPRNS + "docPr")
        md = _chart_md(zin, rels, rid, dp.get("name") if dp is not None else None)
        run.remove(drawing)
        sp = ET.Element(qn("p"))
        sr = ET.SubElement(sp, qn("r"))
        st = ET.SubElement(sr, qn("t"))
        st.text = "ZZZCHART" + "\n".join(md).encode("utf-8").hex() + "ZZZ"
        host.insert(list(host).index(para) + 1, sp)
        n += 1
    # (b) w:object VML previews
    for obj in list(doc_root.iter(qn("object"))):
        par = parents.get(obj)
        if par is None:
            continue
        idata = obj.find(".//" + VMLV + "imagedata")
        ole = obj.find(VMLO + "OLEObject")
        progid = (ole.get("ProgID") if ole is not None else "") or "OLE-Objekt"
        rid = idata.get(RNS + "id") if idata is not None else None
        tgt = (rels.get(rid) or "") if rid else ""
        ext = tgt.rsplit(".", 1)[-1].lower() if "." in tgt else ""
        if ext in ("png", "jpg", "jpeg", "gif"):
            shape = obj.find(VMLV + "shape")
            if shape is None:
                shape = obj.find(VMLV + "rect")
            style = shape.get("style") if shape is not None else None
            cx = _style_emu(style, "width") or int(obj.get(W + "dxaOrig") or 0) * 635 or 914400
            cy = _style_emu(style, "height") or int(obj.get(W + "dyaOrig") or 0) * 635 or 685800
            idx = list(par).index(obj)
            par.remove(obj)
            par.insert(idx, _ole_inline_drawing(rid, cx, cy, next_docpr, "ole-preview"))
            next_docpr += 1
            n += 1
        elif not rid:
            # no preview blip at all -> callout-only placeholder
            para = obj
            while para is not None and para.tag != qn("p"):
                para = parents.get(para)
            host = parents.get(para) if para is not None else None
            if host is None:
                continue
            md = ['> [!%s] OLE-Objekt „%s“ — keine Vorschau'
                  % (_CFG["callouts"]["missing_name"], _md_cell(progid))]
            sp = ET.Element(qn("p"))
            sr = ET.SubElement(sp, qn("r"))
            st = ET.SubElement(sr, qn("t"))
            st.text = "ZZZCHART" + "\n".join(md).encode("utf-8").hex() + "ZZZ"
            host.insert(list(host).index(para) + 1, sp)
            n += 1
        # emf/wmf preview: Pandoc already emits the metafile embed (W-S1 path)
    return n


def _numfmt_render(n, fmt):
    """W-P9: render counter n (1-based) in a Word numFmt (the fancy families +
    decimal for %N cross-level references)."""
    if fmt in ("lowerLetter", "upperLetter"):
        s = ""
        while n > 0:
            n, r = divmod(n - 1, 26)
            s = chr(ord("a") + r) + s
        return s.upper() if fmt == "upperLetter" else s
    if fmt in ("lowerRoman", "upperRoman"):
        val = ""
        for v, sym in ((1000, "m"), (900, "cm"), (500, "d"), (400, "cd"),
                       (100, "c"), (90, "xc"), (50, "l"), (40, "xl"),
                       (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")):
            while n >= v:
                val += sym
                n -= v
        return val.upper() if fmt == "upperRoman" else val
    return str(n)


def build_style_numbered_set(styles_root):
    """W-P9 helper: styleIds whose pPr carries a numPr (directly or via the
    basedOn chain). Pandoc falls back to STYLE numbering when a paragraph has
    no direct numPr (probed: three candidate docs' ListNumber -> numId 6/20
    decimal re-
    numbers demoted items 1. 2. 3.), so demotion must drop such a pStyle too."""
    if styles_root is None:
        return frozenset()
    direct = {}
    based = {}
    for st in styles_root.findall(qn("style")):
        sid = st.get(W + "styleId")
        if not sid:
            continue
        ppr = st.find(qn("pPr"))
        direct[sid] = ppr is not None and ppr.find(qn("numPr")) is not None
        b = st.find(qn("basedOn"))
        if b is not None:
            based[sid] = b.get(W + "val")
    out = set()
    for sid in direct:
        cur, seen = sid, set()
        while cur and cur not in seen:
            seen.add(cur)
            if direct.get(cur):
                out.add(sid)
                break
            cur = based.get(cur)
    return frozenset(out)


def demote_fancy_lists(doc_root, num_root, style_name_map=None,
                       style_numbered_sids=frozenset()):
    """W-P9 (M2, user ruling Q2: preprocess demotion): pandoc renders Word's
    lettered/Roman numbered lists as PANDOC FANCY LIST items (`a)  text`,
    `i.  text`) — not CommonMark, so Obsidian shows the item as a paragraph
    and every 4-space-indented child (nested items, solution paragraphs) as an
    INDENTED CODE BLOCK (5 candidate-doc sites: display math and footnote
    refs inside those children die), and a table-interrupted lettered list
    restarts at `a)` for every item (one candidate doc shows `a)` x4 where
    Word counts
    a)-d)). Demote each such item to a plain paragraph whose first run carries
    the MATERIALIZED marker (lvlText with %N replaced by the correct Word
    counter value — per numId+level, start from w:start, deeper counters reset
    on shallower items): `a)  text` survives as literal text (pandoc escapes
    the marker: `a\\)`), the paragraph loses numPr+ind so its children are no
    longer list content — pandoc then renders orphan ilvl>0 children of the
    demoted list as TOP-LEVEL items (probed: an ilvl=1 item with no ilvl=0
    neighbour flattens to `- x`; numId=0 continuation paragraphs lose their
    list context and flush left). Bullet lists keep pandoc's native handling;
    DECIMAL items of a numId whose ilvl>0 fancy children are demoted are
    materialized too (their removal would split the decimal list block and
    pandoc restarts the numbering — a corpus doc's "2." item must not
    become "1."). Corpus-visible by design (77 fancy paragraphs in
    13 docs) -> attribution run, not byte-identity."""
    if num_root is None:
        return 0
    absn = {a.get(W + "abstractNumId"): a
            for a in num_root.findall(qn("abstractNum"))}
    num2abs = {}
    for nm in num_root.findall(qn("num")):
        aid = nm.find(qn("abstractNumId"))
        if aid is not None:
            num2abs[nm.get(W + "numId")] = aid.get(W + "val")

    def lvldef(nid, il):
        a = absn.get(num2abs.get(nid))
        if a is None:
            return None
        lvls = a.findall(qn("lvl"))
        return lvls[il] if il < len(lvls) else None

    def lvlfmt(nid, il):
        lvl = lvldef(nid, il)
        f = lvl.find(qn("numFmt")) if lvl is not None else None
        return f.get(W + "val") if f is not None else "decimal"

    def lvlstart(nid, il):
        lvl = lvldef(nid, il)
        s = lvl.find(qn("start")) if lvl is not None else None
        try:
            return int(s.get(W + "val")) if s is not None else 1
        except ValueError:
            return 1

    body = doc_root.find(qn("body"))
    if body is None:
        return 0
    counters = {}
    # phase 1: walk in document order, maintain Word counters, render each
    # candidate's marker NOW (counters are live), collect decisions
    items = []            # (p, ppr, np, nid, marker, is_fancy)
    affected_deep = set()  # numIds with a fancy demotion at ilvl>0
    for p in body.findall(qn("p")):
        ppr = p.find(qn("pPr"))
        if ppr is None:
            continue
        np = ppr.find(qn("numPr"))
        if np is None:
            continue
        ilvl_el = np.find(qn("ilvl"))
        nid_el = np.find(qn("numId"))
        il = int(ilvl_el.get(W + "val")) if ilvl_el is not None and \
            (ilvl_el.get(W + "val") or "").isdigit() else 0
        nid = nid_el.get(W + "val") if nid_el is not None else "0"
        if not nid or nid == "0":
            continue
        # Word counter: this level advances, deeper levels reset
        counters[(nid, il)] = counters.get((nid, il), lvlstart(nid, il) - 1) + 1
        for l in range(il + 1, il + 10):
            counters.pop((nid, l), None)
        fmt = lvlfmt(nid, il)
        lvl = lvldef(nid, il)
        if lvl is None:
            continue        # no level definition (numId/ilvl beyond the
                            # abstractNum's levels) — nothing to materialize
        # user decision: Word's heading auto-numbering is DROPPED (one corpus
        # doc
        # numbers its H2 style upperLetter "A." — pandoc drops it; materializing
        # it here would change heading TEXT). Headings keep dropping it.
        sid = paragraph_style_id(p)
        if sid and (CUSTOM_H_ID.match(sid) or is_heading_pstyle(sid, style_name_map)):
            continue
        fancy = fmt in FANCY_NUMFMT
        if not fancy and fmt == "bullet":
            continue

        def _sub(m, _nid=nid):
            l2 = max(int(m.group(1)) - 1, 0)
            c2 = counters.get((_nid, l2), lvlstart(_nid, l2))
            return _numfmt_render(c2, lvlfmt(_nid, l2))

        lt = lvl.find(qn("lvlText"))
        tmpl = lt.get(W + "val") if lt is not None else "%1."
        marker = re.sub(r"%(\d)", _sub, tmpl)
        if fancy:
            items.append((p, ppr, np, nid, marker, True))
            if il > 0:
                affected_deep.add(nid)
        elif fmt != "bullet":
            # numbered (decimal) sibling — demoted ONLY if this list's deep
            # fancy children are demoted (their removal splits the list block
            # and pandoc would RESTART the decimal numbering: a corpus
            # doc's num=9 "2." item became "1." — materializing the decimal
            # markers preserves the author's numbers)
            items.append((p, ppr, np, nid, marker, False))
    n = 0
    for (p, ppr, np, nid, marker, is_fancy) in items:
        if not is_fancy and nid not in affected_deep:
            continue
        r = ET.Element(qn("r"))
        first = next((c for c in p if c.tag == qn("r")), None)
        mrpr = ppr.find(qn("rPr"))          # Word draws the marker with the
        if mrpr is not None:                # PARAGRAPH MARK properties (pPr/rPr,
            mrpr = copy.deepcopy(mrpr)      # after the rare lvl rPr) — one
                                            # corpus doc
            if mrpr.find(qn("rFonts")) is None and first is not None:
                frpr = first.find(qn("rPr"))
                rf = frpr.find(qn("rFonts")) if frpr is not None else None
                if rf is not None:          # carry the text font over so a mono
                    pos = 1 if mrpr.find(qn("rStyle")) is not None else 0  # list
                    mrpr.insert(pos, copy.deepcopy(rf))   # keeps its fence (F4)
        elif first is not None:
            mrpr = copy.deepcopy(first.find(qn("rPr")))
            if mrpr is not None:
                for tag in ("b", "bCs", "i", "iCs", "strike"):
                    el = mrpr.find(qn(tag))
                    if el is not None:
                        mrpr.remove(el)    # text emphasis must not leak
        if mrpr is not None and len(mrpr):
            r.append(mrpr)
        t = ET.SubElement(r, qn("t"))
        t.text = marker + "  "
        t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        p.insert(1 if ppr is p[0] else 0, r)
        # Drop the direct numPr. A numId=0 stub does NOT work: pandoc treats
        # numId=0 as "item without marker, continue the current list" (probed —
        # the demoted paragraph gets absorbed as an indented continuation of a
        # preceding bullet list). If the paragraph STYLE carries numbering
        # (three candidate docs' pStyle ListNumber -> numId 6/20 decimal), removing the
        # direct numPr alone leaks the style numbering (pandoc re-numbers the
        # items 1. 2. 3.) — then the pStyle must go too (ListNumber's only
        # formatting IS the numbering; basedOn Normal).
        ppr.remove(np)
        sid2 = paragraph_style_id(p)
        if sid2 and sid2 in style_numbered_sids:
            ps_el = ppr.find(qn("pStyle"))
            if ps_el is not None:
                ppr.remove(ps_el)
        ind = ppr.find(qn("ind"))
        if ind is not None:
            ppr.remove(ind)
        n += 1
    return n


def hoist_math_trailing_breaks(root):
    """WL-C13 (S8-12, F-P4 extension): a <w:br/> AFTER the last m:t of a
    text-bearing INLINE m:oMath is silently dropped by Pandoc (one corpus
    doc: '2)' jammed onto '$…^{n}$'). Display oMathPara breaks are left
    alone — pandoc emits them as the `$$$` jam the postprocessor normalises
    (F-A1/W2-A) — and mid-region breaks are left alone — pandoc splits the
    math there and fix_inline_math rejoins it with a space; hoisting those
    would glue tokens (0 + a_0 -> 0a_0), violating 'math content unchanged'.
    Hoist only the trailing ones, as their own br-run right after the region
    (137 corpus sites; F-P4 already covers the 120 empty regions)."""
    mp = "{" + MNS + "}"
    mt = mp + "t"
    parents = {c: p for p in root.iter() for c in p}
    hoisted = 0
    for om in list(root.iter(mp + "oMath")):
        anc = parents.get(om)
        display = False
        while anc is not None:
            if anc.tag == mp + "oMathPara":
                display = True
                break
            anc = parents.get(anc)
        if display:
            continue
        if not any((t.text or "").strip() for t in om.iter(mt)):
            continue                                # empty region: strip_empty_math's job
        seq = [n for n in om.iter() if n.tag in (mt, qn("br"), qn("cr"))]
        last_t = -1
        for i, n in enumerate(seq):
            if n.tag == mt and (n.text or "").strip():
                last_t = i
        trail = [n for i, n in enumerate(seq)
                 if i > last_t and n.tag in (qn("br"), qn("cr"))]
        if not trail:
            continue
        p = parents.get(om)
        if p is None:
            continue
        idx = list(p).index(om)
        for k, br in enumerate(trail):
            bpar = parents.get(br)
            if bpar is not None:
                bpar.remove(br)
            r = ET.Element(qn("r"))
            ET.SubElement(r, qn("br"))
            p.insert(idx + 1 + k, r)
            hoisted += 1
    return hoisted


def rewrite_cr_to_br(root):
    """F-P1 (W2-L): legacy <w:cr/> (carriage return) is silently DROPPED by
    Pandoc, jamming adjacent sentences/enumerations together (157 sites in
    19 docs, e.g. one corpus doc shows `**(1)** … **(2)**`). Rewrite every
    w:cr to w:br at the same position in its parent so the hard break
    survives conversion."""
    parents = {c: p for p in root.iter() for c in p}
    n = 0
    for el in list(root.iter(qn("cr"))):
        p = parents.get(el)
        if p is None:
            continue
        idx = list(p).index(el)
        br = ET.Element(qn("br"))
        br.attrib.update(el.attrib)
        p.remove(el)
        p.insert(idx, br)
        n += 1
    return n


def split_runs_at_breaks(root):
    """F-P2 (W2-G): a <w:br/> inside a text-bearing run makes Pandoc
    carry the run's emphasis/colour ACROSS the line the break creates,
    producing multi-line ==…== / **…** spans Obsidian cannot render
    (a corpus doc's `==Label:\\` line-end became `-==`). Split such a run into
    [text-seg][br-run][text-seg]… (rPr deep-copied) so every span closes and
    reopens at the break. Runs BEFORE strip_empty_run_formatting so the new
    br-only runs get their emphasis neutralised (fix #5), and before the
    colour rules so cyan spans break at them (run_has_text is False).
    Hard-break markdown output is unchanged (`a\\` + `b`)."""
    parents = {c: p for p in root.iter() for c in p}
    n = 0
    for r in list(root.iter(qn("r"))):
        kids = list(r)
        if not any(k.tag == qn("br") for k in kids) or not run_has_text(r):
            continue
        p = parents.get(r)
        if p is None:
            continue
        rpr = r.find(qn("rPr"))
        segments = [[]]                     # element-lists separated by "BR"
        for k in kids:
            if k.tag == qn("rPr"):
                continue
            if k.tag == qn("br"):
                segments.append("BR")
                segments.append([])
            else:
                segments[-1].append(k)
        repl = []
        for seg in segments:
            if seg == "BR":
                nr = ET.Element(qn("r"))
                if rpr is not None:
                    nr.append(copy.deepcopy(rpr))
                ET.SubElement(nr, qn("br"))
                repl.append(nr)
            elif seg:
                nr = ET.Element(qn("r"))
                if rpr is not None:
                    nr.append(copy.deepcopy(rpr))
                for k in seg:
                    nr.append(k)
                repl.append(nr)
        idx = list(p).index(r)
        p.remove(r)
        for off, nr in enumerate(repl):
            p.insert(idx + off, nr)
        n += 1
    return n


def strip_empty_math(root):
    """Delete empty OMML math regions (those with no non-blank m:t text).
    Word sometimes leaves these behind; Pandoc renders them as a stray `$$`,
    which unbalances the math delimiters and breaks parsing downstream.
    A region whose glyph lives in an attribute (nary ∐, groupChr, …) is NOT
    empty and is kept. F-P4: a <w:br/> (or legacy <w:cr/>)
    inside a dropped region would be lost with it — hoist each break out as
    its own run at the region's position first (119 corpus regions)."""
    mp = "{" + MNS + "}"
    mt = mp + "t"
    parents = {c: p for p in root.iter() for c in p}
    removed = 0
    for tag in (mp + "oMathPara", mp + "oMath"):        # outer container first
        for el in list(root.iter(tag)):
            if any((t.text or "").strip() for t in el.iter(mt)):
                continue                                # has real content, keep
            if _math_glyph_content(el, mp):
                continue                                # glyph in attributes
            p = parents.get(el)
            if p is not None:
                if p.tag == qn("p"):
                    brs = list(el.iter(qn("br"))) + list(el.iter(qn("cr")))
                    if brs:
                        idx = list(p).index(el)
                        for k in range(len(brs)):
                            r = ET.Element(qn("r"))
                            ET.SubElement(r, qn("br"))
                            p.insert(idx + 1 + k, r)
                p.remove(el)
                removed += 1
    return removed


def strip_empty_run_formatting(root):
    """Neutralise bold/italic/strike on runs that carry no text and no drawing
    (e.g. `<w:r><w:rPr><w:b/></w:rPr><w:br/></w:r>`). Pandoc wraps the lone
    hard break in an empty emphasis span (`**\\**`, `~~\\~~`, nested `***…**\\*`)
    that survives as literal marker garbage in the markdown (4 corpus docs).
    Direct emphasis elements are removed; an explicit off value is added when
    emphasis could be inherited from a character style (e.g. AccentsColor =
    bold+cyan on a br-only run, one corpus doc).
    F-I3 (W2-I): vertAlign is neutralised the same way — a
    superscript/subscript on a text-less run emits `^^`/`~\\~` garbage; on a
    WHITESPACE-only run it emits the invisible-but-marker-breaking `~ ~`
    (`~\\xa0~`), so runs whose only text is whitespace get vertAlign set to
    baseline as well (b/i/strike behaviour on such runs is unchanged — they
    were never in scope here)."""
    removed = 0
    for r in root.iter(qn("r")):
        textless = not run_has_text(r)
        if not textless:
            if r.find(qn("drawing")) is not None:
                continue
            if not all(not (t.text or "").strip() for t in run_text_elems(r)):
                continue
        else:
            if r.find(qn("drawing")) is not None:
                continue
        rpr = r.find(qn("rPr"))
        if rpr is None:
            continue
        had = False
        for tag in ("b", "bCs", "i", "iCs", "strike"):
            if not textless:
                continue
            el = rpr.find(qn(tag))
            if el is not None:
                rpr.remove(el)
                removed += 1
                had = True
        va = rpr.find(qn("vertAlign"))
        if va is not None:
            va.set(W + "val", "baseline")
            removed += 1
            had = True
        if not had and rpr.find(qn("rStyle")) is None:
            continue        # nothing (direct or via style) can emphasise it
        for tag in ("b", "i", "strike"):
            if not textless:
                continue
            el = rpr.find(qn(tag))
            if el is None:
                el = rpr_insert(rpr, tag)
            el.set(W + "val", "0")
    return removed


def trim_math_trailing_space(root):
    """Move a literal trailing space of an inline math region's last m:t out
    of the math. Pandoc renders such a space as a LaTeX control space (`\\ `)
    and its markdown writer then drops the space adjacent to the closing `$`,
    leaving a dangling backslash that escapes the delimiter (`$x\\$and`).
    That flips `$`-pairing for the whole rest of the file (one corpus doc:
    14 sites,
    74 headings lost). Mid-math control spaces are left untouched."""
    mp = "{" + MNS + "}"
    mt = mp + "t"
    xml_space = "{http://www.w3.org/XML/1998/namespace}space"
    parents = {c: p for p in root.iter() for c in p}
    display = set()
    for omp in root.iter(mp + "oMathPara"):
        for om in omp.iter(mp + "oMath"):
            display.add(id(om))
    moved = 0
    for om in list(root.iter(mp + "oMath")):
        if id(om) in display:
            continue                       # display math keeps the space safely
        ts = [t for t in om.iter(mt)]
        if not ts:
            continue
        last = ts[-1]
        txt = last.text or ""
        ws = txt[len(txt.rstrip()):]
        if not ws:
            continue
        last.text = txt[:len(txt) - len(ws)]
        moved += 1
        p = parents.get(om)
        if p is None:
            continue
        kids = list(p)
        idx = kids.index(om)
        nxt = kids[idx + 1] if idx + 1 < len(kids) else None
        if nxt is None:
            continue                       # paragraph-final space: invisible
        if nxt.tag == qn("r"):
            nts = nxt.findall(qn("t"))
            if nts and (nts[0].text or "").startswith((" ", "\xa0")):
                continue                   # following text already carries a space
            if nts:
                nts[0].text = ws + (nts[0].text or "")
                nts[0].set(xml_space, "preserve")
                continue
        r = ET.Element(qn("r"))            # next sibling is not a text run: add one
        t = ET.SubElement(r, qn("t"))
        t.text = ws
        t.set(xml_space, "preserve")
        p.insert(idx + 1, r)
    return moved


def strip_math_color(root):
    """Remove run colours inside OMML math so they are never turned into
    markdown (e.g. red -> ~~strike~~) around an equation, which corrupts it."""
    mp = "{" + MNS + "}"
    color = qn("color")
    removed = 0
    CYAN_OMATH_ELS.clear()
    for math in root.iter(mp + "oMath"):
        # Z1 (math-adj-sup): BEFORE stripping, remember a region whose
        # text-bearing runs are ALL cyan — the cyan-span rule may then start
        # the highlight before the math (one corpus doc: cyan $\\mathbf{r}$ +
        # cyan superscript 'th' -> the `==` opener must wrap the math, not
        # sit trapped inside the ^…^ span).
        mrs = [mr for mr in math.iter(mp + "r")
               if any((t.text or "") for t in mr.iter(mp + "t"))]
        if mrs and all(run_color(mr.find(qn("rPr"))) in CYAN for mr in mrs):
            CYAN_OMATH_ELS.add(math)
        pmap = {c: p for p in math.iter() for c in p}
        for col in list(math.iter(color)):
            par = pmap.get(col)
            if par is not None:
                par.remove(col)
                removed += 1
    return removed


def make_marker_paragraph(text):
    p = ET.Element(qn("p"))
    r = ET.SubElement(p, qn("r"))
    t = ET.SubElement(r, qn("t"))
    t.text = text
    return p


def run_text(r):
    return "".join((t.text or "") for t in run_text_elems(r))


def _c10_promote(p, test, font_of):
    """WL-C10 (S3-2, S8-7) promotion retry for classify(): True if `test`
    becomes all-mono once font-unresolved NOISE is transparent — (1) runs whose
    text is punctuation-only (≤2 chars, e.g. ',' ')' '[' '].'; Word leaves them
    unfonted between math commas), (2) an INLINE bracketed author-annotation
    group '[A: …]' (non-mono run ending '[' … non-mono run starting
    ']', no hard break between it and the preceding mono run), or (3) a trailing
    UNBRACKETED annotation line after the paragraph's last <w:br/> (a corpus
    doc's 'TODO: …' line). Narrow by design: only math-bearing
    paragraphs (the pseudo-callout class — the `Algorithm:`-label case keeps
    non-math prose), never
    list items (fencing would drop the numbering), and it can only promote,
    never demote an already-mono paragraph."""
    ppr = p.find(qn("pPr"))
    if ppr is not None and ppr.find(qn("numPr")) is not None:
        return False
    mono = lambda r: font_of(r) in MONO
    all_runs = paragraph_runs(p)
    n = len(test)
    transparent = set()
    i = 0
    while i < n:
        r = test[i]
        if not mono(r) and run_text(r).strip().endswith("["):
            oi = all_runs.index(r)
            prev_mono = max((all_runs.index(test[k]) for k in range(i) if mono(test[k])),
                            default=-1)
            if not any(k.tag == qn("br")
                       for rr in all_runs[prev_mono + 1:oi + 1] for k in rr):
                j = i + 1
                while (j < n and not mono(test[j])
                       and not run_text(test[j]).strip().startswith("]")
                       and not any(k.tag == qn("br") for k in test[j])):
                    j += 1
                if j < n and not mono(test[j]) and run_text(test[j]).strip().startswith("]"):
                    transparent.update(range(i, j + 1))
                    i = j + 1
                    continue
        i += 1
    for i in range(n):
        t = run_text(test[i]).strip()
        if len(t) <= 2 and not any(c.isalnum() for c in t):
            transparent.add(i)
    last_br = -1
    for i2, r in enumerate(all_runs):
        if any(k.tag == qn("br") for k in r):
            last_br = i2
    if last_br >= 0:
        tail = [i for i, r in enumerate(test) if all_runs.index(r) > last_br]
        if (tail and all(not mono(test[i]) for i in tail)
                and not run_text(test[tail[0]]).strip().startswith("[")):
            transparent.update(tail)
    test2 = [r for i, r in enumerate(test) if i not in transparent]
    return bool(test2) and all(mono(r) for r in test2)


def classify(p, style_font_map=None, default_font=None):
    """Return one of: 'empty', 'prose', or 'mono'; plus (has_courier, has_math).

    Run fonts resolve through the style chain (FI: direct w:rFonts, else
    character style, else paragraph style, else docDefaults). A paragraph is
    'mono' only when EVERY text run resolves to a mono font, with these
    tolerances (F4): whitespace-only runs carry no font evidence; runs in the
    math font Cambria Math are transparent inside an otherwise-mono paragraph;
    a leading short `:`-label run (an `Implementation:`-style label) or a
    trailing short `].`-style run (a corpus comment close) may be non-mono."""
    style_font_map = style_font_map or {}
    text_runs = [r for r in paragraph_runs(p) if run_has_text(r)]
    if not text_runs:
        # Drawing-only (image) paragraphs must stay prose so the image
        # survives (and so they don't bridge two code blocks as blank).
        if p.find(qn("drawing")) is not None or any(
                r.find(qn("drawing")) is not None for r in p.findall(qn("r"))):
            return "prose", False, False
        return "empty", False, False
    pstyle = paragraph_style_id(p)
    if pstyle and HEADING_PSTYLE.match(pstyle):
        return "prose", False, para_has_math(p)      # FI guard: never fence
    font_of = lambda r: resolve_run_font(r, pstyle, style_font_map, default_font)
    fonts = [font_of(r) for r in text_runs]
    has_math = para_has_math(p)
    has_courier = "Courier New" in fonts
    # F4(a): whitespace-only runs are transparent (no font evidence)
    content = [r for r in text_runs if run_text(r).strip()]
    test = content if content else text_runs
    # F4(c): Cambria Math runs transparent inside otherwise-mono paragraphs
    nonmath = [r for r in test if font_of(r) != MATH_FONT]
    if nonmath:
        test = nonmath
    if all(font_of(r) in MONO for r in test):
        return "mono", has_courier, has_math
    if len(test) >= 2:
        # F4(b): leading short `:`-label on an otherwise mono line (a corpus
        # doc).
        # F-P5 (3 corpus docs): Word may split the label across
        # runs (`Pseudo `+`code:`-style splits) — join leading runs up to and
        # including the first run whose
        # text contains ':'; cap raised 30->35 (a corpus doc's 31-char label).
        # The `Algorithm:`-label case is NOT closed:
        # its mid-paragraph `: ` run resolves non-mono via docDefaults so
        # "ALL remaining runs mono" fails per spec — and forcing it mono
        # (punctuation-transparent variant) DROPS the OMML math inside the
        # Consolas code fence (content loss), so prose rendering is kept.
        label = ""
        split_idx = None
        for i in range(len(test) - 1):
            rtxt = run_text(test[i])
            label += rtxt.strip()
            if ":" in rtxt:
                split_idx = i
                break
        if (split_idx is not None and label.endswith(":") and len(label) <= 35
                and all(font_of(r) in MONO for r in test[split_idx + 1:])):
            return "mono", has_courier, has_math
        # Tolerate a trailing short non-mono run like '].' (comment close) on
        # an otherwise fully monospace line (one corpus doc): treat as mono so
        # the
        # code line stays inside the fenced block instead of breaking it.
        head, tail = test[:-1], test[-1]
        tail_txt = run_text(tail).strip()
        if (all(font_of(r) in MONO for r in head)
                and tail_txt in ("].", "]", ".", "]).", "])")
                and len(tail_txt) <= 3):
            return "mono", has_courier, has_math
    if has_math and _c10_promote(p, test, font_of):
        return "mono", has_courier, has_math      # WL-C10 pseudo-code promotion
    return "prose", False, has_math


def normalize_math_func(root):
    """F-P11 (D8-defense; fixture math_edge — GENERATOR ARTIFACT: `m:fArg` is
    NOT valid OMML; Word writes the argument as a direct `m:e` child of
    `m:func` — 3912 corpus sites render fine). Rename any stray m:fArg child
    of m:func to m:e so pandoc parses it instead of silently emitting an empty
    region. Defense for invalid-OMML docs from non-Word authors.
    Corpus: 0 m:fArg -> byte-identical."""
    mp = "{" + MNS + "}"
    n = 0
    for f in root.iter(mp + "func"):
        for fa in list(f.findall(mp + "fArg")):
            fa.tag = mp + "e"
            n += 1
    return n


def unwrap_fld_simple(root):
    """F-P7 (D3; fixture seq_page_fields): pandoc DROPS the cached result of a
    w:fldSimple (SEQ/PAGE/NUMPAGES written in simple form) while it keeps the
    cached results of complex (fldChar) fields — silent content loss. Unwrap
    every w:fldSimple into its child runs (the cached result), dropping the
    w:instr attribute; innermost-first so nesting resolves in one pass.
    Corpus: 0 w:fldSimple -> byte-identical."""
    n = 0
    while True:
        parents = {c: p for p in root.iter() for c in p}
        els = list(root.iter(qn("fldSimple")))
        if not els:
            break
        for el in reversed(els):
            par = parents.get(el)
            if par is None:
                continue
            idx = list(par).index(el)
            for off, k in enumerate(list(el)):
                el.remove(k)
                par.insert(idx + off, k)
            par.remove(el)
            n += 1
    return n


def accept_tracked_changes(root):
    """F-P9 (user ruling: tracked changes ACCEPT ALL). pandoc's default already
    accepts (--track-changes=accept) — this makes the behaviour explicit and
    schema-clean (flag-independent hardening):
      1. deleted paragraph marks (w:pPr/w:rPr/w:del — the real OOXML shape,
         plus the bare w:pPr/w:del variant): merge this paragraph's content
         into the START of the NEXT w:p (the ¶ mark is gone -> the paragraphs
         join, THIS one's text first), remove the emptied paragraph;
      2. delete every remaining w:del subtree (runs + w:delText, incl. w:del
         nested inside w:ins);
      3. unwrap w:ins children into the parent (innermost-first, so nesting
         resolves; runs become direct children -> CA-3 colour rules apply);
      4. drop formatting-change noise (w:rPrChange/w:pPrChange/w:sectPrChange/
         w:tblPrChange/w:tcPrChange/w:numberingChange).
    Corpus + HDD scan: 0 w:ins/w:del -> byte-identical."""
    n = 0

    def para_ppr(el):
        """pPr whose paragraph mark is deleted by `el`, else None."""
        par = parents.get(el)
        if par is None:
            return None
        if par.tag == qn("pPr"):
            return par
        if par.tag == qn("rPr"):
            gp = parents.get(par)
            if gp is not None and gp.tag == qn("pPr"):
                return gp
        return None

    # 1. deleted paragraph marks: join this paragraph into the NEXT one
    parents = {c: p for p in root.iter() for c in p}
    for d in [el for el in root.iter(qn("del")) if para_ppr(el) is not None]:
        real_par = parents[d]
        ppr = para_ppr(d)
        p = parents.get(ppr)
        body = parents.get(p) if p is not None else None
        real_par.remove(d)
        n += 1
        if p is None or body is None:
            continue
        kids = list(p)
        rest = kids[1 if kids and kids[0].tag == qn("pPr") else 0:]
        sibs = list(body)
        nxt = next((s for s in sibs[sibs.index(p) + 1:] if s.tag == qn("p")), None)
        if nxt is not None:
            nk = list(nxt)
            off = 1 if nk and nk[0].tag == qn("pPr") else 0
            for j, k in enumerate(rest):
                p.remove(k)
                nxt.insert(off + j, k)
            body.remove(p)
    # 2. run-level deletions (incl. w:del nested inside w:ins)
    parents = {c: p for p in root.iter() for c in p}
    for el in list(root.iter(qn("del"))):
        par = parents.get(el)
        if par is not None:
            par.remove(el)
            n += 1
    # 3. unwrap insertions (innermost first)
    while True:
        parents = {c: p for p in root.iter() for c in p}
        els = list(root.iter(qn("ins")))
        if not els:
            break
        for el in reversed(els):
            par = parents.get(el)
            if par is None:
                continue
            idx = list(par).index(el)
            for off, k in enumerate(list(el)):
                el.remove(k)
                par.insert(idx + off, k)
            par.remove(el)
            n += 1
    # 4. formatting-change noise
    parents = {c: p for p in root.iter() for c in p}
    for tag in ("rPrChange", "pPrChange", "sectPrChange", "tblPrChange",
                "tcPrChange", "numberingChange"):
        for el in list(root.iter(qn(tag))):
            par = parents.get(el)
            if par is not None:
                par.remove(el)
                n += 1
    return n


def parse_comments_from_bytes(raw):
    """F-P10 helper: word/comments.xml bytes -> {id: (author, [paragraph texts])}."""
    try:
        croot = ET.fromstring(raw)
    except ET.ParseError:
        return {}
    out = {}
    for c in croot.findall(qn("comment")):
        cid = c.get(W + "id")
        if cid is None:
            continue
        author = (c.get(W + "author") or "Comment").strip()
        paras = []
        for p in c.findall(qn("p")):
            txt = "".join(t.text or "" for t in p.iter(qn("t"))).strip()
            if txt:
                paras.append(txt)
        out[cid] = (author, paras)
    return out


def convert_comments(root, cmap):
    """F-P10 (user ruling: PRESERVE Word comments — half 1; design: verifier
    FixtureVerify §4, footnote at anchor). Sentinel pattern (established
    PSEUDO/HL precedent — pandoc passes plain alnum text verbatim):
    each w:commentReference run is replaced by a text run `ZZZCMT<id>ZZZ`
    (`ZZZCMTIN<id>ZZZ` when the anchor sits inside a table cell — Obsidian
    Live Preview does not render footnote refs in pipe cells, so postprocess
    emits an inline bold there instead); w:commentRangeStart/End are dropped
    (the reference run marks the anchor position, incl. for ranges spanning
    several paragraphs); one definition paragraph per referenced comment is
    inserted at the end of the body (before sectPr — schema):
    `ZZZCMTDEF<id>ZZZ<author>ZZZCMTSEPZZZ<paras joined by ZZZCMTBRZZZ>`.
    postprocess.restore_comments turns these into `[^c<id>]` refs +
    `[^c<id>]: **Author:** text` definitions at EOF. Orphan comments
    (comments.xml entry with no body reference — one corpus doc) and
    dangling references (no comments.xml entry) produce no output: zero
    corpus impact."""
    if not cmap:
        return 0
    parents = {c: p for p in root.iter() for c in p}
    refs = []
    for r in list(root.iter(qn("r"))):
        cr = r.find(qn("commentReference"))
        if cr is None:
            continue
        cid = cr.get(W + "id")
        par = parents.get(r)
        if par is None:
            continue
        if cid not in cmap:
            par.remove(r)          # dangling reference — drop, no leak
            continue
        in_cell = False
        node = par
        while node is not None:
            if node.tag == qn("tc"):
                in_cell = True
                break
            node = parents.get(node)
        nr = ET.Element(qn("r"))
        t = ET.SubElement(nr, qn("t"))
        t.text = "ZZZCMT%s%sZZZ" % ("IN" if in_cell else "", cid)
        idx = list(par).index(r)
        par.remove(r)
        par.insert(idx, nr)
        refs.append((cid, in_cell))
    for tag in ("commentRangeStart", "commentRangeEnd"):
        for el in list(root.iter(qn(tag))):
            p2 = parents.get(el)
            if p2 is not None:
                p2.remove(el)
    body = root.find(qn("body"))
    if body is None:
        return 0
    sect = body.find(qn("sectPr"))
    seen = []
    for cid, _ in refs:
        if cid not in seen:
            seen.append(cid)
    for cid in seen:
        author, paras = cmap[cid]
        p = ET.Element(qn("p"))
        r = ET.SubElement(p, qn("r"))
        t = ET.SubElement(r, qn("t"))
        t.text = "ZZZCMTDEF%sZZZ%sZZZCMTSEPZZZ%s" % (
            cid, author, "ZZZCMTBRZZZ".join(paras))
        t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        if sect is not None:
            body.insert(list(body).index(sect), p)
        else:
            body.append(p)
    return len(seen)


def strip_toc_fields(doc_root, styles_root):
    """F-P6 (D1; fixture toc_field; an HDD candidate doc leaks `# Table of Contents
    {#table-of-contents .TOC-Heading}` + 22 cached entry lines): user ruling —
    TOC fields are STRIPPED entirely (field + cached entries; Obsidian has a
    native outline). Pandoc renders w:sdt content verbatim and its toc-style
    skip does not apply inside an sdt. Locale-independent predicates (styleIds
    localize — a German-localized doc: Verzeichnis1 with w:name "toc 1";
    another candidate doc:
    TOC1; fixture: undefined TOC1):
      1. drop every w:sdt whose sdtPr/docPartObj/docPartGallery/@w:val ==
         "Table of Contents" (Word writes the gallery value in en-US; does
         NOT touch e.g. a Bibliographies gallery sdt in one candidate doc);
      2. drop the paragraph range of a complex field whose instrText starts
         with TOC (fldChar begin..end, nested-field depth counted) — legacy
         TOCs without an sdt wrapper;
      3. when a TOC was seen, drop remaining paragraphs whose pStyle styleId
         matches ^TOC\\d*$|^TOCHeading$ (undefined styles — fixture) or whose
         styles.xml w:name matches ^toc \\d+$|^TOC Heading$ (case-insensitive).
    Corpus: 0 sdt, 0 TOC instrText (the two 'TOC curve' prose hits are w:t,
    not instrText) -> byte-identical."""
    parents = {c: p for p in doc_root.iter() for c in p}
    removed = 0
    toc_seen = False
    # 1. sdt gallery
    for sdt in list(doc_root.iter(qn("sdt"))):
        pr = sdt.find(qn("sdtPr"))
        if pr is None:
            continue
        dobj = pr.find(qn("docPartObj"))
        gal = dobj.find(qn("docPartGallery")) if dobj is not None else None
        if gal is not None and (gal.get(W + "val") or "").strip().lower() == "table of contents":
            par = parents.get(sdt)
            if par is not None:
                par.remove(sdt)
                removed += 1
                toc_seen = True
    body = doc_root.find(qn("body"))
    if body is None:
        return removed
    # 2. fldChar TOC ranges (depth-tracked: PAGEREF fields nest inside).
    # NOTE: the fldChar kind attribute is w:fldCharType (the verifier
    # prototype read w:val — a silent no-op caught by unit test here).
    depth = 0
    toc_depth = None
    kill = []
    for p in body.findall(qn("p")):
        if toc_depth is None:
            instr = "".join((t.text or "") for t in p.iter(qn("instrText")))
            if re.search(r"(?:^|\s)TOC\s", instr) and any(
                    fc.get(W + "fldCharType") == "begin" for fc in p.iter(qn("fldChar"))):
                toc_depth = depth
                toc_seen = True
        for fc in p.iter(qn("fldChar")):
            v = fc.get(W + "fldCharType")
            if v == "begin":
                depth += 1
            elif v == "end":
                depth -= 1
        if toc_depth is not None:
            kill.append(p)
            if depth <= toc_depth:
                toc_depth = None
    for p in kill:
        par = parents.get(p)
        if par is not None:
            par.remove(p)
            removed += 1
    # 3. stray toc-styled paragraphs (only when a TOC field was present)
    if toc_seen:
        toc_name_sids = set()
        if styles_root is not None:
            for st in styles_root.findall(qn("style")):
                nm = st.find(qn("name"))
                sid = st.get(W + "styleId")
                if nm is None or not sid:
                    continue
                name = (nm.get(W + "val") or "").strip().lower()
                if re.match(r"^toc \d+$", name) or name == "toc heading":
                    toc_name_sids.add(sid)
        for p in list(body.findall(qn("p"))):
            sid = paragraph_style_id(p)
            if not sid:
                continue
            if sid in toc_name_sids or re.match(r"^TOC\d*$|^TOCHeading$", sid):
                par = parents.get(p)
                if par is not None:
                    par.remove(p)
                    removed += 1
    return removed


def clone_shared_nums(num_root):
    """F-P8 (D4; fixture multilevel_numbering): pandoc keys list continuity on
    the ABSTRACT num, so Word's per-numId restart (two w:num -> one
    w:abstractNumId) is lost: the second list continues `3.` instead of
    restarting `1.`. Give every numId after the first that shares an
    abstractNum its own clone (ECMA-376: distinct numId = distinct list
    instance = restart). Clones are inserted directly before the first w:num
    (schema: all w:abstractNum precede all w:num). Corpus: 13 docs share
    abstractNums; verifier probed byte-identical 13/13 (the shared lists are
    bullet/letter formats or already-separated blocks — pandoc emits the same
    markdown either way)."""
    by_abs = {}
    for num in num_root.findall(qn("num")):
        aid_el = num.find(qn("abstractNumId"))
        if aid_el is None:
            continue
        by_abs.setdefault(aid_el.get(W + "val"), []).append(aid_el)
    abs_by_id = {a.get(W + "abstractNumId"): a
                 for a in num_root.findall(qn("abstractNum"))}
    maxid = max([int(x) for x in abs_by_id if x and x.isdigit()] or [0])
    first_num = next((i for i, ch in enumerate(num_root)
                      if ch.tag == qn("num")), None)
    if first_num is None:
        return 0
    cloned = 0
    for aid, entries in by_abs.items():
        if len(entries) < 2 or aid not in abs_by_id:
            continue
        for aid_el in entries[1:]:
            maxid += 1
            cl = copy.deepcopy(abs_by_id[aid])
            cl.set(W + "abstractNumId", str(maxid))
            num_root.insert(first_num, cl)
            first_num += 1
            aid_el.set(W + "val", str(maxid))
            cloned += 1
    return cloned


def process_prose_paragraph(p, style_map=None, style_name_map=None, style_emph_map=None):
    runs = paragraph_runs(p)
    style_map = style_map or {}
    pstyle = paragraph_style_id(p)
    # W-P10a (M8, Q4 ruling): the pStyle colour fallback is exempt for
    # heading-styled paragraphs (styleId OR styles.xml w-name — localized
    # heading styles like berschrift1/Titre1 carry red/orange) — those colours
    # are the document's heading design,
    # not TODO markers. DIRECT run colour still fires (a corpus doc's
    # direct-red TODO-style headings keep their strikethrough — house
    # convention).
    heading_para = is_heading_pstyle(pstyle, style_name_map)
    color_pstyle = None if heading_para else pstyle
    # per-run colour rules (direct colour, else named-style colour,
    # else paragraph-style colour — F5)
    for r in runs:
        if not run_has_text(r):
            continue    # text-less runs (e.g. <w:br/> only): emphasis on them
                        # makes pandoc emit `**\**` / `~~\~~` garbage
        color = effective_color(r, style_map, color_pstyle)
        if color in ORANGE:
            make_bold(r)
        if color in RED:
            make_strike(r)
        if color in OLIVE:
            make_italic(r)
        if color in CYAN:
            make_not_bold(r)          # highlight only, never bold
    # cyan -> ==...== over maximal consecutive cyan run spans
    cyan_flags = [effective_color(r, style_map, color_pstyle) in CYAN and run_has_text(r)
                  for r in runs]
    # Z1 (math-adj-sup): child->parent map for marker-run insertion
    pmap = {ch: par for par in p.iter() for ch in par}
    i = 0
    while i < len(runs):
        if cyan_flags[i]:
            j = i
            while j + 1 < len(runs) and cyan_flags[j + 1]:
                j += 1
            _place_hl_opener(runs[i], pmap)
            _place_hl_closer(runs[j], pmap)
            i = j + 1
        else:
            i += 1
    # W-P10b (M10): pStyle emphasis inheritance — pandoc does NOT inherit
    # w:i/w:b/w:strike from paragraph styles (a candidate doc's custom address
    # style renders upright). Non-heading paragraphs only; styles whose colour
    # is in the
    # mapped set are skipped (the olive rule already italicizes 00Comments;
    # cyan/orange/red carry their own marker conventions). Q6 side effect
    # ACCEPTED: a paper doc's DOI paragraph gains italic (faithful to Word).
    if style_emph_map and pstyle and not heading_para \
            and style_map.get(pstyle) not in (CYAN | ORANGE | RED | OLIVE):
        em = style_emph_map.get(pstyle) or {}
        if em:
            for r in runs:
                if not run_has_text(r):
                    continue
                rpr = r.find(qn("rPr"))

                def _direct(tag):
                    return rpr is not None and rpr.find(qn(tag)) is not None
                if em.get("i") and not _direct("i") and not _direct("iCs"):
                    make_italic(r)
                if em.get("b") and not _direct("b") and not _direct("bCs"):
                    make_bold(r)
                if em.get("strike") and not _direct("strike"):
                    make_strike(r)


def split_drawings_from_mono(body, style_font_map=None, default_font=None):
    """Move floating/inline drawings out of monospace paragraphs.

    A mono (code) paragraph containing a w:drawing loses the image in Pandoc
    (code blocks can't hold images; one corpus doc's image was dropped this
    way).
    Extract each drawing run into its own prose paragraph right after the
    code paragraph so 22/22 images survive and the code text stays intact.
    'Mono' is judged with the same style-chain resolution as classify() so
    FI-fenced paragraphs with inline drawings keep their images (one corpus
    doc: an HTMLPreformatted code line carrying a drawing)."""
    for p in list(body.findall(qn("p"))):
        text_runs = [r for r in p.findall(qn("r")) if run_has_text(r)]
        if not text_runs:
            continue
        if classify(p, style_font_map, default_font)[0] != "mono":
            continue
        draw_runs = [r for r in p.findall(qn("r"))
                     if r.find(qn("drawing")) is not None]
        if not draw_runs:
            continue
        idx = list(body).index(p)
        for k, dr in enumerate(draw_runs):
            p.remove(dr)
            np = ET.Element(qn("p"))
            np.append(dr)
            body.insert(idx + 1 + k, np)


def process_document(doc_root, code_style_id, style_map=None,
                     style_font_map=None, default_font=None,
                     style_name_map=None, style_emph_map=None,
                     styles_root=None, num_root=None, zin=None,
                     style_numbered_sids=frozenset()):
    style_map = style_map or {}
    style_font_map = style_font_map or {}
    style_name_map = style_name_map or {}
    rewrite_cr_to_br(doc_root)          # F-P1 (W2-L): dropped <w:cr/> -> <w:br/>
    strip_invisible_hyphenation(doc_root)   # WL-C2: w:softHyphen (pandoc -> U+00AD) + literal invisibles + W-P6 C1 controls
    hoist_textbox_captions(doc_root, style_name_map)  # WL-C1 (+W-P1 all children, +W-P2 caption strip)
    placeholder_charts_ole(doc_root, zin)  # W-P8 (C2): chart -> sentinel, OLE PNG preview -> drawing
    if _CFG["behaviors"]["demote_fancy_lists"]:
        demote_fancy_lists(doc_root, num_root, style_name_map, style_numbered_sids)  # W-P9 (M2): lettered/Roman items -> literal markers
    strip_caption_styles(doc_root, style_name_map)  # W-P3: body Caption para next to image -> plain
    strip_empty_math(doc_root)          # drop empty math -> avoid stray `$$` (F-P4: hoists their w:br out)
    hoist_math_trailing_breaks(doc_root)  # WL-C13 (F-P4 ext): w:br after last m:t of inline math -> after region
    strip_math_color(doc_root)          # drop colours inside math -> no markdownising
    trim_math_trailing_space(doc_root)  # trailing math space -> plain text
    split_runs_at_breaks(doc_root)      # F-P2 (W2-G): text+br runs -> [text][br][text]
    strip_empty_run_formatting(doc_root)  # emphasis on text-less runs -> `**\**` garbage
    body = doc_root.find(qn("body"))
    if body is None:
        return
    # Title style is document metadata for Pandoc and gets dropped without
    # --standalone; map it to Heading1 so the note title survives as H1.
    # Heading7+ (6x in one corpus doc) maps to Heading6: markdown has no
    # heading level > 6,
    # pandoc's `#######` renders as literal text in Obsidian/GFM.
    # Custom heading style ids (a paper doc): H1ListNoSpace/H2First/...
    # (pattern ^H<digit>) map to the Heading level of that digit; PaperTitle
    # is the doc title -> Heading1. Word's style auto-numbering (I., A.) is
    # dropped — user decision.
    # W-P4 (C5): styleIds localize — a localized doc's 'Titel' (w-name "Title")
    # was
    # dropped as metadata and 'Untertitel' with it; match the styles.xml
    # w-name too. Once Titel is a body Heading1, pandoc keeps Subtitle as body
    # (verifier probe t6p — no Subtitle->H2 mapping, that would diverge from
    # the shipped shape). W-P5 (M7): w-name "heading 8" (styleId
    # berschrift8) clamps to the doc's heading-6 style. The target styleId is
    # resolved through w-names (pandoc maps headings by w-name, an undefined
    # 'Heading1' styleId renders as plain text — probed), injecting a minimal
    # style only when the doc has none (corpus: never).
    h1_sid = [None]
    h6_sid = [None]

    def _target(level):
        if level == 1:
            if h1_sid[0] is None:
                h1_sid[0] = heading_target_sid(styles_root, style_name_map, 1)
            return h1_sid[0]
        if h6_sid[0] is None:
            h6_sid[0] = heading_target_sid(styles_root, style_name_map, 6)
        return h6_sid[0]

    for p in body.findall(qn("p")):
        ppr = p.find(qn("pPr"))
        if ppr is not None:
            ps = ppr.find(qn("pStyle"))
            if ps is not None:
                sid = ps.get(W + "val") or ""
                nm = style_name_map.get(sid, "")
                hm = CUSTOM_H_ID.match(sid)
                if sid in H1_STYLE_IDS or nm.lower() == "title":
                    set_pstyle(p, _target(1))
                elif re.match(r"Heading(?:[7-9]|\d{2,})$", sid) \
                        or re.match(r"heading (?:[7-9]|\d{2,})$", nm, re.I):
                    set_pstyle(p, _target(6))
                elif hm:
                    set_pstyle(p, "Heading%d" % min(max(int(hm.group(1)), 1), 6))
    # Courier-orange indented prose (one corpus doc) renders as `>` blockquote;
    # de-indent such non-list paragraphs so they stay top-level. Narrow to
    # paragraphs containing Courier New so verified list continuations
    # (the test doc) keep their indentation.
    for p in body.findall(qn("p")):
        ppr = p.find(qn("pPr"))
        if ppr is not None:
            if ppr.find(qn("numPr")) is None and ppr.find(qn("ind")) is not None:
                has_courier = False
                for r in p.findall(qn("r")):
                    if run_font(r.find(qn("rPr"))) == "Courier New":
                        has_courier = True
                        break
                if has_courier:
                    ppr.remove(ppr.find(qn("ind")))
    split_drawings_from_mono(body, style_font_map, default_font)
    paras = body.findall(qn("p"))
    info = [classify(p, style_font_map, default_font) for p in paras]  # (kind, has_courier, has_math)
    kind = [x[0] for x in info]

    # Treat consecutive monospace paragraphs as one block, bridging blank
    # paragraphs that sit between two monospace ones.
    mono = [k == "mono" for k in kind]
    for idx in range(len(paras)):
        if kind[idx] == "empty":
            prev = next((m for m in range(idx - 1, -1, -1) if kind[m] != "empty"), None)
            nxt = next((m for m in range(idx + 1, len(paras)) if kind[m] != "empty"), None)
            if prev is not None and nxt is not None and mono[prev] and mono[nxt]:
                mono[idx] = True

    # Find maximal monospace groups.
    groups = []
    i = 0
    while i < len(paras):
        if mono[i]:
            j = i
            while j + 1 < len(paras) and mono[j + 1]:
                j += 1
            groups.append((i, j))
            i = j + 1
        else:
            i += 1

    in_group = [False] * len(paras)
    for a, b in groups:
        for t in range(a, b + 1):
            in_group[t] = True

    # Prose paragraphs (outside any monospace group) get the colour rules.
    for idx, p in enumerate(paras):
        if not in_group[idx] and kind[idx] == "prose":
            process_prose_paragraph(p, style_map, style_name_map, style_emph_map)

    # F-P3: the body loop above is direct-children-only, so w:p inside
    # w:tbl cells never reached the colour rules (~90 coloured cell runs in 7
    # docs, e.g. `TODO` cells, red A/B/C/D cells). Apply the
    # COLOUR rules only — no classify/fence/heading logic inside tables (cells
    # are inline-only in pipe/grid tables, so mono cell text cannot start a
    # fence: classify() is never run on cell paragraphs).
    seen_cell_p = set()                 # nested tables: don't process twice
    for tbl in body.iter(qn("tbl")):
        for p in tbl.iter(qn("p")):
            if id(p) in seen_cell_p:
                continue
            seen_cell_p.add(id(p))
            process_prose_paragraph(p, style_map, style_name_map, style_emph_map)

    # A monospace group is "pseudo" (Courier New + contains math) -> callout;
    # otherwise it's code (Consolas etc.) -> Source Code style.
    for a, b in groups:
        has_courier = any(info[t][1] for t in range(a, b + 1))
        has_math = any(info[t][2] for t in range(a, b + 1))
        for t in range(a, b + 1):
            flatten_paragraph(paras[t])      # keep blocks top-level
        if has_courier and has_math:
            for t in range(a, b + 1):
                preserve_spaces(paras[t])     # keep pseudocode indentation
            body.insert(list(body).index(paras[a]), make_marker_paragraph(PSEUDO_BEGIN))
            body.insert(list(body).index(paras[b]) + 1, make_marker_paragraph(PSEUDO_END))
        else:
            for t in range(a, b + 1):
                set_pstyle(paras[t], code_style_id)   # -> Pandoc code block


def main(inp, outp):
    shutil.copyfile(inp, outp)
    with zipfile.ZipFile(inp) as z:
        names = z.namelist()
        doc_xml = z.read("word/document.xml")
        styles_xml = z.read("word/styles.xml") if "word/styles.xml" in names else None
        comments_xml = z.read("word/comments.xml") if "word/comments.xml" in names else None
        numbering_xml = z.read("word/numbering.xml") if "word/numbering.xml" in names else None

    register_namespaces(doc_xml)
    doc_root = ET.fromstring(doc_xml)
    # FixtureVerify wave fixes (structural, before the colour/classify passes):
    styles_root_tmp = ET.fromstring(styles_xml) if styles_xml is not None else None
    if _CFG["behaviors"]["strip_toc"]:
        strip_toc_fields(doc_root, styles_root_tmp)     # F-P6/D1: TOC field + cached entries
    unwrap_fld_simple(doc_root)                     # F-P7/D3: fldSimple cached result
    accept_tracked_changes(doc_root)                # F-P9: tracked changes accept-all
    normalize_math_func(doc_root)                   # F-P11/D8-def: stray m:fArg -> m:e

    code_style_id = CODE_STYLE_ID
    new_styles = None
    style_map = {}
    style_font_map = {}
    style_name_map = {}
    style_emph_map = {}
    default_font = None
    styles_root = None
    if styles_xml is not None:
        styles_root = ET.fromstring(styles_xml)
        code_style_id = ensure_code_style(styles_root)
        style_map = build_style_color_map(styles_root)
        style_font_map = build_style_font_map(styles_root)
        default_font = doc_default_font(styles_root)
        # HddVerify wave-H2: shared styles.xml resolver (locale-proof w-names)
        style_name_map = build_style_name_map(styles_root)
        style_emph_map = build_style_emphasis_map(styles_root)
    style_numbered_sids = build_style_numbered_set(styles_root)
    # W-P9: numbering resolved before process_document (demote_fancy_lists);
    # the same root is reused by F-P8's clone below (numbering.xml is only
    # rewritten when something actually changed).
    num_root = None
    if numbering_xml is not None:
        register_namespaces(numbering_xml)
        num_root = ET.fromstring(numbering_xml)
    # W-P8: chart parts + document rels are read from the input zip
    with zipfile.ZipFile(inp) as zin:
        process_document(doc_root, code_style_id, style_map, style_font_map,
                         default_font, style_name_map=style_name_map,
                         style_emph_map=style_emph_map, styles_root=styles_root,
                         num_root=num_root, zin=zin,
                         style_numbered_sids=style_numbered_sids)
    if styles_xml is not None:
        # serialized AFTER process_document: heading_target may inject a
        # heading style (W-P4/P5) into styles_root
        new_styles = ET.tostring(styles_root, xml_declaration=True, encoding="UTF-8")
        new_styles = restore_root_namespaces(styles_xml, new_styles)
    # F-P8/D4: numbering restart — clone shared abstractNums (numbering.xml)
    new_numbering = None
    if num_root is not None:
        if clone_shared_nums(num_root):
            new_numbering = ET.tostring(num_root, xml_declaration=True, encoding="UTF-8")
            new_numbering = restore_root_namespaces(numbering_xml, new_numbering)
    # F-P10: comments -> footnote sentinels (after process_document so the
    # injected definition paragraphs never reach the colour/classify rules)
    if comments_xml is not None and _CFG["behaviors"]["comments_as_footnotes"]:
        cmap = parse_comments_from_bytes(comments_xml)
        convert_comments(doc_root, cmap)
    new_doc = ET.tostring(doc_root, xml_declaration=True, encoding="UTF-8")
    new_doc = restore_root_namespaces(doc_xml, new_doc)

    # Rewrite the zip, replacing the parts we changed.
    with zipfile.ZipFile(inp) as zin, zipfile.ZipFile(outp, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            if item.filename == "word/document.xml":
                zout.writestr(item, new_doc)
            elif item.filename == "word/styles.xml" and new_styles is not None:
                zout.writestr(item, new_styles)
            elif item.filename == "word/numbering.xml" and new_numbering is not None:
                zout.writestr(item, new_numbering)
            else:
                zout.writestr(item, zin.read(item.filename))
    print(f"Wrote {outp}")


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(
        description="Pre-process a .docx so Pandoc emits Obsidian-flavoured "
                    "markdown; run postprocess.py on Pandoc's output afterwards.")
    ap.add_argument("--config", metavar="PATH", default=None,
                    help="JSON config file deep-merged over the built-in "
                         "convention defaults (see config.py)")
    ap.add_argument("--version", action="version",
                    version="preprocess_docx.py " + _config.__version__)
    ap.add_argument("inp", help="input .docx")
    ap.add_argument("outp", help="output .docx (preprocessed)")
    args = ap.parse_args()
    if args.config:
        _apply_config(args.config)
    main(args.inp, args.outp)
