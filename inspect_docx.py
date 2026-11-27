#!/usr/bin/env python3
"""
Inspect one or more .docx files and dump what the pipeline's colour/font targets
would actually see, so the hex sets at the top of preprocess_docx.py can be
verified per document BEFORE a big conversion run.

Reports, per file:
  - run colours (w:color): hex value + theme attribute (resolved via
    word/theme/theme1.xml when present), occurrence counts, how many sit
    inside OMML math (stripped by preprocess) or inside w:hyperlink runs
    (NOT seen by preprocess - blind spot), plus a short text sample.
  - cross-check against the pipeline target sets (CYAN/ORANGE/RED/OLIVE) and
    the top non-target colours (candidates for new entries).
  - font names (w:rFonts ascii/hAnsi/cs + asciiTheme) with counts, cross-
    checked against MONO.
  - character styles from styles.xml (styleId, display name, colour, font)
    and which rStyle/pStyle ids the document actually uses.
  - structural census: paragraphs, empty oMath, drawings, Title-styled paras.

Read-only: never writes to the input files.

Usage:
    python3 inspect_docx.py [--config PATH] file1.docx [file2.docx ...]
Standard library only (zipfile + xml.etree).
"""

import sys
import zipfile
import xml.etree.ElementTree as ET
from collections import Counter

# single source of truth: the pipeline's convention sets (config.py DEFAULTS,
# or the --config override applied in __main__ below)
from preprocess_docx import CYAN, ORANGE, RED, OLIVE, MONO

WNS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W = "{" + WNS + "}"
MNS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
MP = "{" + MNS + "}"
ANNS = "http://schemas.openxmlformats.org/drawingml/2006/main"
A = "{" + ANNS + "}"


def _text_of(el):
    """Concatenated w:t + m:t text under el (first 40 chars)."""
    parts = []
    for t in list(el.iter(W + "t")) + list(el.iter(MP + "t")):
        if t.text:
            parts.append(t.text)
    return "".join(parts)[:40].replace("\n", " ")


def theme_colors(z):
    """Map theme slot name -> hex from word/theme/theme1.xml (empty if absent)."""
    out = {}
    try:
        raw = z.read("word/theme/theme1.xml")
    except KeyError:
        return out
    root = ET.fromstring(raw)
    scheme = root.find(A + "themeElements/" + A + "clrScheme")
    if scheme is None:
        return out
    for slot in scheme:
        name = slot.tag.split("}")[-1]
        srgb = slot.find(A + "srgbClr")
        if srgb is not None:
            # DrawingML attributes are unqualified (plain "val"), unlike w:val
            out[name] = (srgb.get("val") or "?").upper()
        else:
            sysc = slot.find(A + "sysClr")
            if sysc is not None:
                out[name] = (sysc.get("lastClr") or "?").upper()
    # Word themeColor attribute names differ from the theme slot names
    alias = {"text1": "dk1", "background1": "lt1", "text2": "dk2",
             "background2": "lt2", "hyperlink": "hlink",
             "followedHyperlink": "folHlink"}
    for a, b in alias.items():
        if b in out and a not in out:
            out[a] = out[b]
    return out


def style_table(styles_root):
    """styleId -> dict(name, type, color, font, basedOn) from styles.xml."""
    m = {}
    if styles_root is None:
        return m
    for st in styles_root.findall(W + "style"):
        sid = st.get(W + "styleId")
        if not sid:
            continue
        nm = st.find(W + "name")
        rpr = st.find(W + "rPr")
        color = font = None
        if rpr is not None:
            c = rpr.find(W + "color")
            if c is not None:
                color = (c.get(W + "val") or "").upper() or None
            f = rpr.find(W + "rFonts")
            if f is not None:
                font = f.get(W + "ascii") or f.get(W + "hAnsi")
        based = st.find(W + "basedOn")
        m[sid] = {
            "name": nm.get(W + "val") if nm is not None else "?",
            "type": st.get(W + "type"),
            "color": color,
            "font": font,
            "basedOn": based.get(W + "val") if based is not None else None,
        }
    return m


def _ancestry(root):
    parent = {c: p for p in root.iter() for c in p}
    return parent


def _in_ancestor(el, parent, tag):
    p = parent.get(el)
    while p is not None:
        if p.tag == tag:
            return True
        p = parent.get(p)
    return False


def inspect(path):
    print("=" * 78)
    print("FILE:", path)
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        doc_root = ET.fromstring(z.read("word/document.xml"))
        styles_root = (
            ET.fromstring(z.read("word/styles.xml"))
            if "word/styles.xml" in names else None
        )
        themes = theme_colors(z)
        body = doc_root.find(W + "body")
        if body is None:
            print("  !! no w:body found")
            return
        parent = _ancestry(doc_root)
        styles = style_table(styles_root)

        # ---- run colour census (ALL runs, incl. nested in hyperlinks) ----
        colors = Counter()
        color_sample = {}
        color_math = Counter()
        color_hl = Counter()
        for r in body.iter(W + "r"):
            rpr = r.find(W + "rPr")
            val = theme = None
            if rpr is not None:
                c = rpr.find(W + "color")
                if c is not None:
                    val = (c.get(W + "val") or "").upper() or None
                    theme = c.get(W + "themeColor")
            if val is None:  # colour may come from the character style
                rs = rpr.find(W + "rStyle") if rpr is not None else None
                sid = rs.get(W + "val") if rs is not None else None
                if sid and sid in styles and styles[sid]["color"]:
                    val = styles[sid]["color"] + "*"  # * = via style
            if not val or val == "AUTO":
                continue
            colors[(val, theme)] += 1
            color_sample.setdefault((val, theme), _text_of(r))
            if _in_ancestor(r, parent, MP + "oMath"):
                color_math[(val, theme)] += 1
            if _in_ancestor(r, parent, W + "hyperlink"):
                color_hl[(val, theme)] += 1

        print("\n-- run colours (val, themeColor -> resolved) --")
        for (val, theme), n in colors.most_common():
            th = f"  theme={theme}->{themes.get(theme, '?')}" if theme else ""
            extra = ""
            if color_math[(val, theme)]:
                extra += f"  [in-math={color_math[(val, theme)]} stripped by pre]"
            if color_hl[(val, theme)]:
                extra += f"  [in-hyperlink={color_hl[(val, theme)]} MISSED by pre!]"
            note = "  (via character style)" if val.endswith("*") else ""
            print(f"  {val:9s} x{n:<6d}{th}{note}{extra}  e.g. {color_sample[(val, theme)]!r}")

        print("\n-- pipeline target check --")
        flat = Counter()
        for (val, _), n in colors.items():
            flat[val.rstrip("*")] += n
        for label, s in (("CYAN", CYAN), ("ORANGE", ORANGE), ("RED", RED), ("OLIVE", OLIVE)):
            hits = {h: flat.get(h, 0) for h in s}
            print(f"  {label:6s} {hits}  {'OK' if any(hits.values()) else 'NOT PRESENT'}")

        targets = CYAN | ORANGE | RED | OLIVE
        others = [(v, n) for (v, _), n in colors.most_common()
                  if v.rstrip("*") not in targets and v.rstrip("*") != "AUTO"]
        if others:
            print("  top NON-target colours (candidates):")
            for v, n in others[:10]:
                sample = next(s for (vv, _), s in color_sample.items() if vv == v)
                print(f"    {v:9s} x{n:<6d} e.g. {sample!r}")

        # ---- fonts ----
        fonts = Counter()
        for r in body.iter(W + "r"):
            rpr = r.find(W + "rPr")
            if rpr is None:
                continue
            f = rpr.find(W + "rFonts")
            if f is None:
                continue
            name = f.get(W + "ascii") or f.get(W + "hAnsi") or f.get(W + "cs")
            if name:
                fonts[name] += 1
            elif f.get(W + "asciiTheme"):
                fonts["<theme:" + f.get(W + "asciiTheme") + ">"] += 1
        print("\n-- fonts used (direct run formatting) --")
        for name, n in fonts.most_common():
            mark = "  <- MONO" if name in MONO else ""
            print(f"  {name:28s} x{n}{mark}")

        # ---- styles ----
        used_r = Counter()
        used_p = Counter()
        for r in body.iter(W + "r"):
            rpr = r.find(W + "rPr")
            rs = rpr.find(W + "rStyle") if rpr is not None else None
            if rs is not None:
                used_r[rs.get(W + "val")] += 1
        for p in body.iter(W + "p"):
            ppr = p.find(W + "pPr")
            ps = ppr.find(W + "pStyle") if ppr is not None else None
            if ps is not None:
                used_p[ps.get(W + "val")] += 1
        print("\n-- character styles used (rStyle) --")
        for sid, n in used_r.most_common():
            info = styles.get(sid, {})
            col = info.get("color")
            flag = ""
            if col in CYAN:
                flag = "  -> CYAN"
            elif col in ORANGE:
                flag = "  -> ORANGE"
            elif col in RED:
                flag = "  -> RED"
            elif col in OLIVE:
                flag = "  -> OLIVE"
            print(f"  {sid:28s} x{n:<6d} name={info.get('name')!r} color={col} font={info.get('font')}{flag}")
        print("-- paragraph styles used (pStyle) --")
        for sid, n in used_p.most_common():
            info = styles.get(sid, {})
            print(f"  {sid:28s} x{n:<6d} name={info.get('name')!r}")

        # ---- structural census ----
        paras = body.findall(W + "p")
        omaths = list(doc_root.iter(MP + "oMath"))
        empty_math = sum(
            1 for e in omaths if not any((t.text or "").strip() for t in e.iter(MP + "t"))
        )
        title_paras = sum(
            1 for p in paras
            if p.find(W + "pPr") is not None
            and p.find(W + "pPr").find(W + "pStyle") is not None
            and p.find(W + "pPr").find(W + "pStyle").get(W + "val") == "Title"
        )
        print("\n-- structure --")
        print(f"  body paragraphs: {len(paras)}   in tables: "
              f"{sum(1 for t in body.iter(W + 'tbl') for _ in t.iter(W + 'p'))}")
        print(f"  oMath: {len(omaths)} (empty: {empty_math})   "
              f"drawing: {sum(1 for _ in body.iter(W + 'drawing'))}   "
              f"w:pict: {sum(1 for _ in body.iter(W + 'pict'))}")
        print(f"  Title-styled paragraphs: {title_paras}   "
              f"hyperlinks: {sum(1 for _ in body.iter(W + 'hyperlink'))}   "
              f"tracked-change w:ins: {sum(1 for _ in body.iter(W + 'ins'))}")
        if "word/footnotes.xml" in names:
            fr = ET.fromstring(z.read("word/footnotes.xml"))
            fn_cols = Counter(
                (c.get(W + "val") or "").upper()
                for c in fr.iter(W + "color")
                if c.get(W + "val") and c.get(W + "val").lower() != "auto"
            )
            tgt = {v: n for v, n in fn_cols.items() if v in targets}
            print(f"  footnotes.xml: target colours there (NOT processed): {tgt or 'none'}")


def main(argv):
    if not argv:
        print(__doc__)
        return 1
    rc = 0
    for path in argv:
        try:
            inspect(path)
        except (OSError, zipfile.BadZipFile, KeyError) as e:
            print(f"ERROR reading {path}: {e}", file=sys.stderr)
            rc = 1
    return rc


if __name__ == "__main__":
    import argparse
    import config as _config
    import preprocess_docx as _pre
    ap = argparse.ArgumentParser(
        description="Inspect .docx files against the pipeline's colour/font "
                    "convention targets (read-only).")
    ap.add_argument("--config", metavar="PATH", default=None,
                    help="JSON config file deep-merged over the built-in "
                         "convention defaults (see config.py)")
    ap.add_argument("--version", action="version",
                    version="inspect_docx.py " + _config.__version__)
    ap.add_argument("files", nargs="*", help=".docx files to inspect")
    args = ap.parse_args()
    if args.config:
        _pre._apply_config(args.config)
        globals().update(CYAN=_pre.CYAN, ORANGE=_pre.ORANGE, RED=_pre.RED,
                         OLIVE=_pre.OLIVE, MONO=_pre.MONO)
    sys.exit(main(args.files))
