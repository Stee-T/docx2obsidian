#!/usr/bin/env python3
"""
Post-process Pandoc markdown for Obsidian:
  1. collapse newlines inside inline $...$ math (so matrices render on one line)
  2. turn the pseudo sentinels into an Obsidian > [!pseudo] callout
  3. rewrite image links to Obsidian ![[assets/<note>/<file>]] embeds and strip
     {width=...} attrs (per-note subfolder — R4-6, matches the vault's
     obsidian-custom-attachment-location convention `./assets/${noteFileName}`)

Usage: python3 postprocess.py in.md out.md FILENAME_PREFIX
Standard library only.
"""

import os
import re
import string
import sys
import unicodedata
from urllib.parse import unquote

import config as _config

PSEUDO_BEGIN = "ZZZPSEUDOBEGINZZZ"
PSEUDO_END = "ZZZPSEUDOENDZZZ"

_CFG = _config.load()
ANNOT_START = None      # compiled from annotations.merge_starters (None = dormant)
FENCE_LANG_RE = None    # ```<fence-language> fence-open matcher (unfence pass)
# Manual cross-ref maps (links.* — see config.py for the WHY of each class);
# rebound from config in _apply_config, empty by default = branch inert.
_MANUAL_LINK_TARGETS = {}
_MANUAL_UNWRAP_DESTS = frozenset()
_MANUAL_DEST_OVERRIDES = {}


def _apply_config(path=None):
    """(Re)bind the convention globals from the merged config (DEFAULTS when
    path is None). Called once at import and again from the --config CLI flag
    before main(); compiled regexes are rebuilt and every rule reads these
    module globals at call time, so the whole module follows the config."""
    global _CFG, ANNOT_START, FENCE_LANG_RE
    global _MANUAL_LINK_TARGETS, _MANUAL_UNWRAP_DESTS, _MANUAL_DEST_OVERRIDES
    _CFG = _config.load(path)
    alts = _CFG["annotations"]["merge_starters"]
    ANNOT_START = (re.compile(r"\\\[\*(?:" + "|".join(alts) + r")")
                   if alts else None)
    FENCE_LANG_RE = re.compile(r"^``` "
                               + re.escape(_CFG["code"]["fence_language"])
                               + r"\s*$")
    lk = _CFG["links"]
    _MANUAL_LINK_TARGETS = dict(lk["manual_link_targets"])
    _MANUAL_UNWRAP_DESTS = frozenset(lk["manual_unwrap_dests"])
    _MANUAL_DEST_OVERRIDES = {(dest, text): slug
                              for dest, text, slug in lk["manual_dest_overrides"]}


_apply_config()

UNDERBRACE_CH = "\uFE38"   # ︸  Word's underbrace glyph
OVERBRACE_CH = "\uFE37"    # ︷  Word's overbrace glyph

_WS_RE = re.compile(r"\s")  # compiled for pos-based searching (F-F1 dest cut)
# WL-F1 hardening (U2, pandoc 3.14 adoption; U1 class M): a well-formed
# titled destination `dest "title"` (pandoc 3.12+ reads Word ScreenTips as
# link titles, always in the double-quote form) — dest token + whitespace +
# title. Used by fix_internal_links to tell a legitimate title apart from a
# runaway-paren destination before applying the F-F1 whitespace cut. The
# `(…)` title form is deliberately NOT matched: it would collide with the
# corpus's `#_Name (suffix)` runaway-paren family (F-F1).
_TITLED_DEST_RE = re.compile(r'^(\S+)\s+("[^"]*")$')


def _match_brace(s, i):
    """s[i] must be '{'; return index of the matching '}', or -1."""
    depth = 0
    while i < len(s):
        c = s[i]
        if c == "\\":
            i += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _inner(arg, cmd, brace_ch):
    """If arg is exactly  cmd{CONTENT}{brace_ch}  return (CONTENT, ''), else None.

    Allows trailing LaTeX control-spaces (``\\ ``) / whitespace after the
    brace glyph (Word sometimes emits ``\\overset{..}{︸}\\ ``).
    F-M4: also allows arbitrary trailing content after the brace-glyph
    group (``\\underset{L}{\\overset{C}{︸}\\rbrack}`` — Word put the closing
    bracket inside the same group); returns it as the second tuple element so
    the caller re-emits it after the converted brace (label lands under the
    brace only, matching the adjacent ``...}_{<label>}`` form)."""
    if not arg.startswith(cmd + "{"):
        return None
    b = len(cmd)
    e = _match_brace(arg, b)
    if e == -1:
        return None
    rest = re.sub(r"(?:\\ |\s)+$", "", arg[e + 1:])
    if rest == "{" + brace_ch + "}":
        return arg[b + 1:e], ""
    if rest.startswith("{" + brace_ch + "}"):
        return arg[b + 1:e], rest[len(brace_ch) + 2:]
    return None


def fix_braces(s):
    """Word renders under/over-braces as nested \\underset/\\overset with a
    brace glyph; rewrite them as \\underbrace{...}_{...} / \\overbrace{...}^{...}.

    Besides the nested form, also the BARE form where the glyph is the whole
    body (``\\overset{C}{︸}`` / ``\\underset{C}{︷}``: groupChr wrapped
    in sSubSup -> pandoc emits the scripts outside); external scripts stay.

    F-B2 (D9/D10, fixture math_edge) adds the POS-VARIANT shapes: brace glyph
    in the SCRIPT position (``\\overset{︷}{X}`` / ``\\underset{︸}{X}`` —
    groupChr pos=top/bot with a non-default char) -> ``\\overbrace{X}`` /
    ``\\underbrace{X}``, and pandoc's empty-group fallback for a non-default
    bottom/top char (``\\overset{X}{\\underbrace{}}`` / ``\\underset{X}{\\overbrace{}}``,
    e.g. groupChr chr=⏟) -> ``\\underbrace{X}`` / ``\\overbrace{X}``.
    Corpus: 0 sites of all four."""
    out, i, n = [], 0, len(s)
    while i < n:
        for cmd, kind in (("\\underset", "under"), ("\\overset", "over")):
            if s.startswith(cmd + "{", i):
                b1 = i + len(cmd)
                e1 = _match_brace(s, b1)
                if e1 != -1 and e1 + 1 < n and s[e1 + 1] == "{":
                    e2 = _match_brace(s, e1 + 1)
                    if e2 != -1:
                        label, body = s[b1 + 1:e1], s[e1 + 2:e2]
                        if kind == "under":
                            c = _inner(body, "\\overset", UNDERBRACE_CH)
                            if c is not None:
                                out.append("\\underbrace{%s}_{%s}%s"
                                           % (fix_braces(c[0]), fix_braces(label), fix_braces(c[1])))
                                i = e2 + 1
                                break
                            if re.sub(r"(?:\\ |\s)+$", "", body) == OVERBRACE_CH:
                                out.append("\\overbrace{%s}" % fix_braces(label))
                                i = e2 + 1
                                break
                            # F-B2 D9/D10 mirrors (underset shapes; 0 corpus
                            # sites, symmetric pandoc fallback):
                            if re.sub(r"(?:\\ |\s)+$", "", label) == UNDERBRACE_CH:
                                out.append("\\underbrace{%s}" % fix_braces(body))
                                i = e2 + 1
                                break
                            if re.fullmatch(r"\\overbrace\{\s*\}", body.strip()):
                                out.append("\\overbrace{%s}" % fix_braces(label))
                                i = e2 + 1
                                break
                        else:
                            c = _inner(body, "\\underset", OVERBRACE_CH)
                            if c is not None:
                                out.append("\\overbrace{%s}^{%s}%s"
                                           % (fix_braces(c[0]), fix_braces(label), fix_braces(c[1])))
                                i = e2 + 1
                                break
                            if re.sub(r"(?:\\ |\s)+$", "", body) == UNDERBRACE_CH:
                                out.append("\\underbrace{%s}" % fix_braces(label))
                                i = e2 + 1
                                break
                            # F-B2 D9: brace glyph in the OVERSET position
                            # (`\overset{︷}{X}` — groupChr pos=top with a
                            # non-default char): the glyph IS the brace.
                            if re.sub(r"(?:\\ |\s)+$", "", label) == OVERBRACE_CH:
                                out.append("\\overbrace{%s}" % fix_braces(body))
                                i = e2 + 1
                                break
                            # F-B2 D10: pandoc's non-default bottom-char fallback
                            # (`\overset{X}{\underbrace{}}` — groupChr chr=⏟
                            # pos=bot): empty group + hoisted content.
                            if re.fullmatch(r"\\underbrace\{\s*\}", body.strip()):
                                out.append("\\underbrace{%s}" % fix_braces(label))
                                i = e2 + 1
                                break
        else:
            out.append(s[i])
            i += 1
            continue
    return "".join(out)


def fix_latex(text):
    text = text.replace("\\overset{\\underline{}}", "\\underline")  # vector bar
    text = text.replace("\\overrightarrow", "\\underline")          # legacy vector
    text = fix_braces(text)                                          # under/overbraces
    # A literal `^` in OMML m:t comes through pandoc as an EMPTY hat `\hat{}`
    # (pandoc-native quirk). KaTeX: bare `\textasciicircum` and
    # `^{^}` are parse errors (probed against katex 0.16.11); the form that
    # renders a literal caret in math mode is `\text{\textasciicircum}`.
    text = text.replace("\\hat{}", "\\text{\\textasciicircum}")
    # WL-A2 (S2-1/S8-1/S9-1/S12-1/S15-2/S16-33): `\mspace{…}` is an amsmath macro,
    # undefined in KaTeX (probe: 'Undefined control sequence' throw) — Word emits
    # `\mspace{2mu}` before differential/integral spacing. Replace with `\,`.
    text = re.sub(r"\\mspace\{[^{}]*\}", r"\\,", text)
    # WL-A3 (S11-11): pandoc sometimes emits the prime OUTSIDE its superscript
    # group (`w^{o}'`) — KaTeX 'Double superscript' throw (probed). Move it in.
    # Group must be non-empty and not already end in a prime (`^{v'}` untouched).
    text = re.sub(r"\^\{([^{}]*[^{}'])\}'", r"^{\1'}", text)
    # WL-D13 (S1-4/S10-7): non-ASCII MATH symbols inside `\text{…}` — KaTeX
    # renders them via font fallback with strict warnings, and `\text{≔}` THROWS
    # ('Can't use function \mathrel in text mode', probed 0.16.25 — the residual
    # the residual corpus-doc throw). Move the symbol into math position: ∀→\forall,
    # Ω→\Omega, ≔→bare ≔ (probe: parses, matches the corpus's hundreds of
    # author-literal bare ≔; the worklist's `:` proposal loses the definition
    # semantics — documented deviation). A trailing space is emitted when the
    # next char is a letter so `\forall t` never glues into `\forallt`.
    # Punctuation-space glyphs (U+2000/U+2008/U+2009) inside `\text{}` → plain
    # space (KaTeX 'No character metrics' warning, probed). German words inside
    # `\text{}` stay (S10-7 probe: render OK).
    text = re.sub(r"\\text\{\s*∀\s*\}(?=[A-Za-z])", r"\\forall ", text)
    text = re.sub(r"\\text\{\s*∀\s*\}", r"\\forall", text)
    text = re.sub(r"\\text\{\s*Ω\s*\}(?=[A-Za-z])", r"\\Omega ", text)
    text = re.sub(r"\\text\{\s*Ω\s*\}", r"\\Omega", text)
    text = re.sub(r"\\text\{\s*≔\s*\}", "≔", text)

    def _hair(m):
        return "\\text{" + re.sub(r"[\u2000\u2008\u2009]", " ", m.group(1)) + "}"
    text = re.sub(r"\\text\{([^{}]*)\}", _hair, text)
    return text


def fix_inline_math(text):
    """Collapse internal newlines in inline $...$; leave $$...$$ untouched."""
    out = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n:          # escaped char, copy both
            out.append(text[i:i + 2]); i += 2; continue
        if ch == "$":
            if i + 1 < n and text[i + 1] == "$":   # display math: copy verbatim
                j = text.find("$$", i + 2)
                if j == -1:
                    out.append(text[i:]); break
                out.append(text[i:j + 2]); i = j + 2; continue
            # inline math: read until the next unescaped single $
            # BUG-FZ-1: a blank line is a block boundary — pandoc's
            # tex_math_dollars reader can never continue an inline span past
            # one. A `$` whose next unescaped `$` sits in a LATER block (the
            # trigger shape `$a${}$`: the stray trailing `$` after the `{}`
            # group) used to open a phantom span; the newline-collapse below
            # then swallowed the blank line and merged the blocks (paragraph
            # glued into a pipe-table row -> ragged GFM row demotes the
            # table, or two paragraphs merge and math pairing shifts).
            # Guard: abort the scan when it would cross a blank line (a `\n`
            # whose line holds nothing but spaces/tabs — scanned backwards so
            # a hard-break `\`+`\n` consumed as an escape pair can't hide it)
            # and emit the `$` as a literal, continuing the state machine at
            # i+1. Spans that close before any blank line — every legitimate
            # corpus shape, incl. the designed multi-line and `> `-prefixed
            # joins (F-A2) — are untouched, so the pass stays a corpus no-op.
            j = i + 1
            buf = []
            crossed_blank = False
            while j < n:
                if text[j] == "\\" and j + 1 < n:
                    buf.append(text[j:j + 2]); j += 2; continue
                if text[j] == "$":
                    break
                if text[j] == "\n":
                    k = j - 1
                    while k >= 0 and text[k] in " \t":
                        k -= 1
                    if k < 0 or text[k] == "\n":
                        crossed_blank = True
                        break
                buf.append(text[j]); j += 1
            if crossed_blank:
                out.append(ch); i += 1; continue
            if j >= n:
                out.append(text[i:]); break
            # F-A2: a blockquoted inline math span has '> ' prefixes on
            # its continuation lines; strip them BEFORE the join, else the '>'
            # glyphs end up INSIDE the math. List markers are NOT stripped:
            # corpus evidence shows math continuation lines starting with
            # '- 1 &' are matrix minus signs, not bullets (deviation from
            # verifier spec, documented in the fix report).
            raw = re.sub(r"[ \t]*\n[ \t]*(?:>[ \t]*)+", " ", "".join(buf))
            inner = re.sub(r"\s*\n\s*", " ", raw)   # one physical line
            # no whitespace hugging the delimiters: `$ x $` -> `$x$`. Also drop a
            # trailing LaTeX control-space `\ ` so we don't leave `\` escaping the
            # closing `$` (e.g. `\right.\ $` -> `\right.$`).
            lead = re.match(r"^(?:\\ |\s)+", inner)   # F-M5
            inner = re.sub(r"^(?:\\ |\s)+", "", inner)
            inner = re.sub(r"(?:\\ |\s)+$", "", inner)
            if inner == "":
                # `$ $` (empty inline math): keep the original span; emitting
                # `$$` here creates a spurious display delimiter (CA-6).
                out.append(text[i:j + 1])
            else:
                # F-M5: a stripped leading `\ `/whitespace was semantic
                # (Word control space or the line-join): when the math is glued
                # to a preceding word char, emit a plain space OUTSIDE the math
                # (`Hier$\ y…$` -> `Hier $y…$`, never `Hier$y…`).
                if lead and out and out[-1] and re.match(r"\w", out[-1][-1]):
                    out.append(" ")
                out.append("$" + inner + "$")
            i = j + 1
            continue
        out.append(ch); i += 1
    return "".join(out)


def fix_math_close_artifact(md):
    """Pandoc renders an OMML invisible delimiter (m:d endChr/begChr '.') as
    `\\right.\\ `/`\\left.\\ `; when that is the last thing in an inline math
    span its markdown writer drops the space adjacent to the closing `$`,
    leaving a dangling backslash that escapes the delimiter (`\\right.\\$`).
    That flips $-pairing for the rest of the file (4 residual sites in
    one corpus doc; the m:t-trailing-space variant is fixed in preprocess). Un-escape
    the closer outside code."""
    def fn(seg):
        return re.sub(r"(\\(?:left|right)\.)\\\$", r"\1$", seg)
    return _apply_outside_code(md, fn)


def check_unmatched_math(md, label=""):
    """Warn (stderr) if $ / $$ delimiters are unbalanced outside code, which
    breaks the inline-math collapsing. Returns True if any are unmatched."""
    # blank out code so its $ signs don't count; keep newlines for line numbers
    def blank(m):
        return re.sub(r"[^\n]", " ", m.group(0))
    prose = re.sub(r"```.*?```|`[^`\n]*`", blank, md, flags=re.S)

    open_kind = None          # None, "$" (inline) or "$$" (display)
    open_line = 0
    line = 1
    i, n = 0, len(prose)
    while i < n:
        c = prose[i]
        if c == "\n":
            line += 1; i += 1; continue
        if c == "\\" and i + 1 < n:        # escaped char, e.g. \$
            if prose[i + 1] == "\n":       # hard-break backslash: keep line count
                line += 1
            i += 2; continue
        if c == "$":
            disp = i + 1 < n and prose[i + 1] == "$"
            tok = "$$" if disp else "$"
            if open_kind is None:
                open_kind, open_line = tok, line
            elif open_kind == tok:
                open_kind = None
            elif open_kind == "$$":        # inside display, ignore lone $
                i += 1; continue
            else:                          # inside inline: `$A$$B$` is two
                pass                       # adjacent inline maths (close+open),
                                           # NOT a display delimiter
            i += len(tok); continue
        i += 1
    if open_kind is not None:
        where = f"{label}: " if label else ""
        sys.stderr.write(
            f"WARNING: {where}unmatched {open_kind} opened at line {open_line} "
            f"(math collapsing/rendering may break)\n"
        )
        return True
    return False


def collapse_math_outside_code(md):
    # Don't touch fenced code or inline code spans.
    parts = re.split(r"(```.*?```|`[^`\n]*`)", md, flags=re.S)
    for k in range(0, len(parts), 2):
        parts[k] = fix_inline_math(fix_latex(parts[k]))
    return "".join(parts)


def normalize_omml_brackets(md):
    """A5 (B7, 2026-11-29): rewrite the OMML stretchy bracket macros to the
    ASCII delimiter forms inside math spans, outside code.

    pandoc's OMML writer emits Word's bracket/brace delimiters as
    `\\left\\lbrack … \\right\\rbrack` / `\\left\\lbrace … \\right\\rbrace`;
    the vault wants the canonical `\\left[ … \\right]` / `\\left\\{ … \\right\\}`
    (grep-ability, source readability). KaTeX 0.16.25 render-identity PROVEN
    byte-equal on 22 shapes (sub/superscript tails `_{1}`, `^{m,n}_{i,j}`,
    `\\frac`/`\\sum`/`\\underline`/nested `\\left(` contents, the brace pair)
    — probe evidence .work/2026-11-29_B7_artifact_fixes.md. Corpus: 13,555
    sites, ALL inside `$…$`/`$$…$$` spans, 0 in code.

    Scope rules:
    - only the `\\left`/`\\right` adjacency is rewritten; bare `\\lbrack`/
      `\\rbrack` (non-stretchy fixed-size form, 10k+ corpus sites) stay —
      external spec ruling.
    - math-scoped walk (same mechanism as fix_mu_in_math): prose can never
      reach the substitution. Inside math no lookbehind guard is needed: a
      preceding `\\` is a row break `\\\\` + genuine macro (convert it),
      never an escaped literal (0 corpus sites of any blocked shape).
    - idempotent: the ASCII forms contain no `\\lbrack`-class macro.

    Slot: immediately after links_to_wikilinks — the LAST pass that parses
    markdown link/wikilink shapes. The conversion introduces `](` adjacency
    INSIDE math (`\\left[ X \\right]( - t)`), and the link scanners have no
    math masking by design (they were written against the baseline shape):
    proven misfires when placed earlier — fix_internal_links read
    `\\left[ \\overline{g(t)} \\star \\overline{f(t)} \\right]( - t)` as a
    malformed titled-dest link and ate the brackets (1 corpus site, Digital
    Signal Processing), and unwrap_font_macros' F9 readability space
    (`_fm_rebuild`: hoisted command after a word char gets a space,
    `\\right\\rbrack` + `\\mathbf{\\land}` -> `\\right\\rbrack \\land`) keys on
    the char before the macro and would drop that space at 117 corpus sites
    (render-neutral but outside this rule's attribution envelope). Both
    passes run before this slot and keep seeing the baseline shape. The only
    passes after it (restore_comments, restore_highlight_markers,
    normalize_nfc, hardbreaks_to_two_spaces, final check_unmatched_math)
    parse no math and no brackets — the corpus attribution gate proves the
    diff is exactly the macro substitution. normalize_display_math /
    fix_cell_math_pipes run far earlier and are verified disjoint: they
    rewrite `$$` delimiter runs and cell `|` -> `\\vert`/`\\left\\lvert`,
    never emitting or consuming \\lbrack/\\rbrack/\\lbrace/\\rbrace
    (0 corpus sites)."""
    def _fix(s):
        s = s.replace("\\left\\lbrack", "\\left[")
        s = s.replace("\\right\\rbrack", "\\right]")
        s = s.replace("\\left\\lbrace", "\\left\\{")
        s = s.replace("\\right\\rbrace", "\\right\\}")
        return s

    def fn(seg):
        out, i, n = [], 0, len(seg)
        while i < n:
            if seg[i] == "\\" and i + 1 < n:
                out.append(seg[i:i + 2]); i += 2; continue
            if seg[i] == "$":
                if seg[i:i + 2] == "$$":
                    j = seg.find("$$", i + 2)
                    if j == -1:
                        out.append(seg[i:]); break
                    out.append("$$" + _fix(seg[i + 2:j]) + "$$")
                    i = j + 2; continue
                j, buf = i + 1, []
                while j < n:
                    if seg[j] == "\\" and j + 1 < n:
                        buf.append(seg[j:j + 2]); j += 2; continue
                    if seg[j] == "$":
                        break
                    buf.append(seg[j]); j += 1
                if j >= n:
                    out.append(seg[i:]); break
                out.append("$" + _fix("".join(buf)) + "$")
                i = j + 1
                continue
            out.append(seg[i]); i += 1
        return "".join(out)
    return _apply_outside_code(md, fn)


def _noncomment_mask(line):
    """F-D1 (W2-D): boolean mask, True where a '#' is NOT a comment marker:
    inside a [text](dest) link span (incl. the dest), a [[embed]] target, or a
    bare URL token (contains ://). The pseudo-comment rule used to fire on the
    first '#' outside math anywhere on the line, italicising link anchors
    (`](*#dest…)*`, 27 corpus sites in 7 docs) and URL fragments (e.g.
    `…cqt#librosa.cqt`)."""
    n = len(line)
    mask = [False] * n
    # link spans [..](..) and embeds [[..]]
    i = 0
    while i < n:
        c = line[i]
        if c == "\\":
            i += 2
            continue
        if c == "[":
            embed = i + 1 < n and line[i + 1] == "["
            depth, j = 0, i
            while j < n:
                if line[j] == "\\":
                    j += 2
                    continue
                if line[j] == "[":
                    depth += 1
                elif line[j] == "]":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            if j >= n:
                i += 1
                continue
            end = j + 2 if embed else j + 1      # embed: consume second ]
            if not embed and end <= n and line[end - 1] == "]" and end < n and line[end] == "(":
                d2, p = 0, end                   # balanced (dest)
                while p < n:
                    if line[p] == "(":
                        d2 += 1
                    elif line[p] == ")":
                        d2 -= 1
                        if d2 == 0:
                            end = p + 1
                            break
                    p += 1
            for k in range(i, min(end, n)):
                mask[k] = True
            i = max(end, i + 1)
            continue
        i += 1
    # bare URLs (token containing ://)
    for m in re.finditer(r"\S+://\S*", line):
        for k in range(m.start(), m.end()):
            mask[k] = True
    return mask


def italicize_comment(line):
    """Italicise a trailing '# comment' (including the #), ignoring any '#'
    inside $...$ math. Keeps a trailing hard-break backslash outside the italics.
    F-D1: '#' inside link destinations / URL fragments is skipped and the scan
    continues (a later genuine comment still fires). F-M3: when
    the head already ends in a single '*' (pandoc emphasis marker glued to the
    hash) wrapping again would emit `**` garbage — leave the line alone."""
    prot = _noncomment_mask(line)
    in_math, i, n, pos = False, 0, len(line), -1
    while i < n:
        c = line[i]
        if c == "\\" and i + 1 < n:
            if line[i + 1] == "#" and not in_math and not prot[i]:   # escaped comment hash
                pos = i
                break
            i += 2
            continue
        if c == "$":
            in_math = not in_math
        elif c == "#" and not in_math and not prot[i]:
            pos = i
            break
        i += 1
    if pos == -1:
        return line
    head, rest = line[:pos], line[pos:]
    if re.search(r"(?<!\*)\*$", head):          # F-M3: would glue into `**`
        return line
    trail = ""
    m = re.search(r"\\+\s*$", rest)          # Pandoc hard-break backslash
    if m:
        trail, rest = rest[m.start():], rest[:m.start()]
    return head + "*" + rest.rstrip() + "*" + trail


def wrap_pseudo_callouts(md):
    lines = md.split("\n")
    out, in_pseudo = [], False
    for ln in lines:
        if PSEUDO_BEGIN in ln:
            out.append("> [!%s]" % _CFG["callouts"]["pseudo_name"])
            in_pseudo = True
            continue
        if PSEUDO_END in ln:
            in_pseudo = False
            continue
        if in_pseudo:
            out.append(">" if ln.strip() == "" else "> " + italicize_comment(ln))
        else:
            out.append(ln)
    return "\n".join(out)


def fix_images(md, prefix):
    # R4-6: media lives in `assets/<note>/<file>` (per-note subfolder, original
    # filename — the folder disambiguates, pandoc media basenames are unique per
    # doc; convert_all.py guards). Embeds are PATH-QUALIFIED vault-root-relative
    # wikilinks: bare `![[image1.png]]` would be ambiguous (same basename in
    # dozens of notes → Obsidian shortest-path picks an arbitrary match), and a
    # full path resolves deterministically WITHOUT any plugin involved (the
    # vault's obsidian-custom-attachment-location plugin uses exactly
    # `./assets/${noteFileName}`, so files land where it looks, but the links
    # also stand on their own for a plain vault / GitHub release).
    def repl(m):
        name = re.split(r"[\\/]", m.group("path"))[-1]
        media = _CFG["media"]
        if media["path_qualified_embeds"]:
            target = ("%s/%s/%s" % (media["assets_folder"], prefix, name)
                      if media["per_note_subfolder"]
                      else "%s/%s" % (media["assets_folder"], name))
        else:
            target = name
        ls = md.rfind("\n", 0, m.start()) + 1
        if md[ls:m.start()].lstrip().startswith("|"):
            return f"![[{target}]]"            # M12: keep pipe row intact
        # Y3 minor: a blockquote line carrying several images is split
        # onto one embed line per image — re-emit the line's `> ` prefix on
        # every produced embed line, else embeds 2..n leave the blockquote.
        # Only when the embed is NOT last on its source line (else the prefix
        # would dangle on an empty quoted line).
        rest = md[m.end():]
        rest = rest[:rest.find("\n")] if "\n" in rest else rest
        # Y4: the split `\n` is only needed BETWEEN embeds/text on
        # the same source line. When the embed is LAST on its line (the common
        # standalone-image paragraph), the appended `\n` lands on top of the
        # line's own newline -> double blank line after the embed (a few
        # candidate-doc sites; corpus 37 sites). Emit no `\n` there.
        if not rest.strip():
            return f"![[{target}]]"
        bq = re.match(r"[ \t]*(?:>[ \t]*)+", md[ls:])
        if bq:
            return f"![[{target}]]\n{bq.group(0)}"
        return f"![[{target}]]\n"
    # alt text may contain escaped brackets; `[^\]]*` stops at the first `\]`
    # and leaves the image unconverted with a dead /tmp path. Tolerant alt
    # pattern; the alt text itself is dropped (embed-only, matches all other
    # images).
    md = re.sub(r"!\[(?:[^\]\\]|\\.)*\]\((?P<path>[^)]+)\)(\{[^}]*\})?", repl, md)
    # F-M2: an image run ending in <w:br/> emitted `![..](..)\`; the
    # newline inserted above strands the hard break as a `\`-only line before
    # the following paragraph (renders as a leading <br>). The embed is on its
    # own line anyway — the break is redundant, drop it.
    md = re.sub(r"(!\[\[[^\]\n]*\]\])\n\\[ \t]*\n", r"\1\n", md)
    # Y3 minor: same shape with a SPACE-only stranded line (docx run of
    # trailing spaces after the drawing) — collapse to a plain blank line.
    return re.sub(r"(!\[\[[^\]\n]*\]\])\n[ \t]+\n", r"\1\n", md)


# T2 (WL-E5 reopened): pipeline highlight markers arrive from preprocess as
# this sentinel (no `=` chars, zero corpus collisions, pandoc passes it through
# verbatim). `escape_literal_highlights` escapes every remaining literal `==`
# run (source text) in parsed contexts, then `restore_highlight_markers`
# turns the sentinel back into `==` as the LAST step.
HL = "\u00a7\u00a7HL\u00a7\u00a7"          # == sentinel (preprocess CYAN rule)
HLE = re.escape(HL)                        # regex form (HL has no specials)


def _apply_outside_code(md, fn):
    """Run fn on the text, skipping fenced ``` blocks and inline `code` spans."""
    parts = re.split(r"(```.*?```|`[^`\n]*`)", md, flags=re.S)
    for k in range(0, len(parts), 2):
        parts[k] = fn(parts[k])
    return "".join(parts)


def _inline_math_spans(line):
    """(start, end) of inline `$…$` spans, sequential unescaped-`$` pairing."""
    pos = [i for i, c in enumerate(line)
           if c == "$" and (i == 0 or line[i - 1] != "\\")]
    return [(pos[k], pos[k + 1]) for k in range(0, len(pos) - 1, 2)]


def merge_emphasis_around_math(md):
    """Inline math can sit inside an emphasis span; Pandoc sometimes closes the
    span before the math and reopens it after (`*a*$x$*b*`). Drop the redundant
    markers so one span covers the math: `*a$x$b*`. (`**` before `*`.)
    M6: a flanking marker that sits INSIDE an inline math span is math
    content (adjacent-inline `$A*$4V$*e^{}$` shape), never an emphasis toggle
    — spans are mapped and such markers are left alone."""
    def fn(seg):
        lines = seg.split("\n")
        for li, line in enumerate(lines):
            for d in (r"\*\*", HLE, r"~~", r"\*"):
                while True:
                    spans = _inline_math_spans(line)
                    m = re.search(d + r"(\$[^$\n]*\$)" + d, line)
                    if not m:
                        break
                    inside = any(a < m.start() < b or a < m.end() - 1 < b for a, b in spans)
                    if inside:
                        break
                    line = line[:m.start()] + m.group(1) + line[m.end():]
            lines[li] = line
        return "\n".join(lines)
    return _apply_outside_code(md, fn)


# R4-3: the author-annotation aside convention — bracketed asides opened by a
# configured starter (olive italic in Word), e.g. `[*A: …*]`. The opener
# families are the annotations.merge_starters config knob (list items joined
# VERBATIM as regex alternatives); all listed starters are ONE annotation
# family (the preprocess WL-C10 promotion guard treats them together), so the
# start regex covers all of them. Empty list -> ANNOT_START is None and the
# merge pass is a structural no-op (the convention is deployment-specific).
STE_MATH = r"\$\$[^$\n]*\$\$|\$[^$\n]*\$"                    # same-line math
STE_LINKS = r"\[\[[^\]\n]*\]\]|\[[^\]\n]*\]\([^)\n]*\)"      # wikilinks / md links


def _ste_mask(s):
    r"""Length-preserving mask for R4-3: math spans -> `M`, wikilinks/markdown
    links -> `L`, escaped `\*` literals -> `X`, so star scanning only sees
    emphasis markers of the annotation itself."""
    s = re.sub(STE_MATH, lambda m: "M" * len(m.group(0)), s)
    s = re.sub(STE_LINKS, lambda m: "L" * len(m.group(0)), s)
    return s.replace("\\*", "XX")


def merge_author_annotations(md):
    r"""R4-3 (user report 2026-11-03): a `\[` `\[*A: …` `*` `\]` annotation is
    ONE olive italic run in Word, but pandoc's run-splitting emits alternating
    italic segments around the math/bold/plain pieces inside it
    (`*A:* $x$ *text* $y$ *more*`). The math then sits OUTSIDE every italic
    segment (different rendering context — the user read this as the math being
    "escaped"; no `\$` exists, see the fix log). Merge each same-line annotation
    into a SINGLE italic span by stripping the intermediate `*` toggle pairs.

    Conservative guards (corpus-proven, see 00_SubagentReport.md):
      - only spans opened by a configured starter (PY-2, Y4: one family)
        and closed by a `*\]` on the SAME line that lies BEFORE the next
        annotation start (live bound, Y4 — the historical mask-search
        guard was dead code and single-family; see fn_line); unclosed/multi-line
        spans — 2024 sites — and the odd-parity WL-D8-manual sites stay
        untouched unless the PY-1 retry below resolves them;
      - PY-1 (Y4): when the FIRST `*\]` fails ONLY on odd toggle parity (a
        merge_emphasis_around_math-consumed toggle upstream makes the count odd,
        one corpus doc), later `*\]` closes on the same line are tried — accepted
        only when one yields an even, all-single, ≥2 toggle set (corpus blast
        radius: exactly 1 line; another corpus doc has no later close -> skipped);
      - a `*\]` whose star completes an EVEN star run is not an italic close
        (it is the tail of a `**` bold closer — annotation opener +
        `**bold**\]` tail, one corpus doc; the interior truncation would split that `**` and the merge
        would break the bold); an ODD run (`**x***\]`) keeps its close — such
        spans stay unmerged, found by the PY-2 rollout;
      - math `$/$$`, `[[…]]`, `[…](…)`, `\*` are masked when locating stars
        (length-preserving), so their content is never touched;
      - even star runs (`**` bold, 58 interior sites, all balanced) are KEPT;
        only odd runs are toggles — a span whose odd-run count is odd (see the
        PY-1 retry), or that contains an odd run longer than 1 (`***`, corpus: 0),
        is skipped whole;
      - a toggle whose removal would glue a word char onto a `$` delimiter is
        replaced by a SPACE instead (49 corpus sites — never re-creates the
        WL-D1 word<->math-glue class);
      - emphasis OUTSIDE the span is never touched; runs after all emphasis
        passes and before the wikilink conversion (T2 sentinel contains no
        `*`, display math is on its own lines — both unaffected).
    Idempotent: the merged span has 0 interior toggles.
    Dormant (returns md unchanged) when annotations.merge_starters is empty."""
    if ANNOT_START is None:
        return md
    def fn_line(line):
        starts = [(m.end(), m.start()) for m in ANNOT_START.finditer(line)]
        for content_i, start_i in reversed(starts):   # right-to-left: left offsets stay valid
            rest = line[content_i:]
            msk = _ste_mask(rest)
            # a close may not belong to a LATER annotation on the line: the next
            # start (either family) bounds this span. (The historical guard
            # searched the MASK for `\[*St` — dead code, `_ste_mask` rewrites
            # `\*` to `XX` — and missed the `P:` family; live version added by
            # Y4 after the PY-2 rollout exposed a cross-annotation fusion on the
            # final-shape re-run, one corpus doc.)
            nm = ANNOT_START.search(line, start_i + 1)
            limit = (nm.start() - content_i) if nm else len(rest)
            chosen = None                              # (close_pos, toggles)
            for cm in re.finditer(r"\*\\\]", msk):     # candidate closes, left to right
                if cm.start() >= limit:
                    break                              # `*\]` belongs to a later annotation
                # a close star that completes an EVEN star run is the tail of a
                # `**` bold closer (`\[*A: …* **bold**\]` shape — one corpus
                # doc, found by the PY-2 rollout): the annotation italic closed
                # earlier, merging here would split the bold. An ODD run
                # (`**x***\]`) ends with a genuine italic closer after a balanced
                # `**` — the interior keeps the even part (another corpus doc,
                # shipped-merged class).
                left = cm.start()
                while left and msk[left - 1] == "*":
                    left -= 1
                if (cm.start() - left + 1) % 2 == 0:
                    break
                interior = rest[:cm.start()]
                im = _ste_mask(interior)
                toggles = [r for r in re.finditer(r"\*+", im) if len(r.group(0)) % 2]
                if len(toggles) >= 2 and not len(toggles) % 2 \
                        and not any(len(r.group(0)) > 1 for r in toggles):
                    chosen = (cm.start(), toggles)
                    break
                # PY-1: only an odd-parity failure earns a retry with the next close
                if not (len(toggles) >= 2 and len(toggles) % 2
                        and not any(len(r.group(0)) > 1 for r in toggles)):
                    break
            if chosen is None:
                continue
            close_i, toggles = chosen
            interior = rest[:close_i]
            seg = list(rest)
            for r in reversed(toggles):
                p = r.start()
                prev = interior[p - 1] if p else ""
                nxtc = interior[p + 1] if p + 1 < len(interior) else ""
                if (re.match(r"\w", prev) and nxtc == "$") or \
                   (prev == "$" and re.match(r"\w", nxtc)):
                    seg[p] = " "                  # keep separation: no word<->$ glue
                else:
                    seg[p] = ""
            line = line[:content_i] + "".join(seg) + line[content_i + len(rest):]
        return line

    def fn(seg):
        return "\n".join(fn_line(l) for l in seg.split("\n"))
    return _apply_outside_code(md, fn)


def remove_ordinal_superscripts(md):
    """Pandoc renders Word superscript ordinals as `1^st^`; drop the carets.
    `rst` covers the whole-suffix superscript in `1^rst^`.
    F-I2 (W2-I): German ordinal family — `1^ste^`/`1^ster^`/`0^ter^`/`2^ten^`/
    `1^iere^` (5 corpus docs); applied only after a digit so a
    genuine superscript is never eaten."""
    def fn(seg):
        seg = re.sub(r"\^(st|nd|rd|th|te|rst)\^", r"\1", seg)
        return re.sub(r"(?<=\d)\^(ste|ster|ten|ter|iére|iere)\^", r"\1", seg)
    return _apply_outside_code(md, fn)


def remove_empty_delims(md):
    """Delete empty markdown formatting: **, ==, ~~ pairs with nothing inside.
    Grid-table border lines (`+====+====+`) are skipped: their `=` runs are
    column separators, not empty highlights (CA-13: stripping them made
    23 grid tables in one corpus doc unparseable)."""
    def fn(seg):
        out = []
        for line in seg.split("\n"):
            if re.fullmatch(r"\s*\+[-=+:]+\+\s*", line):
                out.append(line)                       # grid border, keep as-is
            else:
                out.append(re.sub(r"\*\*\*\*|" + HLE + HLE + r"|~~~~", "", line))
        return "\n".join(out)
    return _apply_outside_code(md, fn)


def strip_anchor_spans(md):
    """Drop pandoc bookmark anchors `[]{#_X .anchor}` left in body text (from
    w:bookmarkStart not on a heading). Obsidian renders them literally
    (3 corpus docs, 5+5+5 sites). F-H2 (D1 defense): also strip a HEADING
    attribute span carrying the `.TOC-Heading` class — a TOC title that
    escaped the preprocess strip (F-P6) would otherwise render `{#… .TOC-Heading}`
    literally. Corpus: 0 headings with `{#…}` attr spans -> no-op."""
    def fn(seg):
        seg = re.sub(r"\[\]\{#[^}\n]*\}", "", seg)
        seg = re.sub(r"(?m)^(#+ .*?)\s*\{#[^}\n]*\.TOC-Heading[^}\n]*\}\s*$",
                     r"\1", seg)
        return seg
    return _apply_outside_code(md, fn)


def strip_dir_spans(md):
    """F-R1 (D7, fixture rtl_text): pandoc emits bracketed spans
    `[text]{dir="rtl"}` for run-level w:rtl content; Obsidian has no
    bracketed_spans extension -> the brackets + attr render literally.
    Direction is not representable in markdown: unwrap to the text (bidi
    logical-order residual accepted). The real RTL candidate doc has 0 run-level
    w:rtl -> 0 dir spans; corpus 0 `{dir=` -> byte-identical."""
    def fn(seg):
        return re.sub(r"\[((?:[^\[\]]|\[[^\[\]]*\])*)\]\{dir=\"(?:rtl|ltr)\"\}",
                      r"\1", seg)
    return _apply_outside_code(md, fn)


def drop_empty_display(md):
    """F-A3 (D8 defense, fixture math_edge): OMML pandoc cannot parse (e.g. a
    malformed m:func from a non-Word author — F-P11 fixes that shape at the
    source; this is defense-in-depth for any other silent-empty fallback)
    renders as an empty display block `$$$$` — silent content loss, parity
    stays even so check_unmatched_math cannot warn. Drop lone `$$$$` lines
    outside ``` fences and outside multi-line display blocks, consuming one
    adjacent blank line (the pandoc shape is blank/`$$$$`/blank). NOTE: the
    verifier prototype applied the rule through _split_outside_code_and_display
    — a no-op: the chunker itself parses `$$$$` as an empty display chunk and
    skips it (unit-proved on the original fixture raw output). Corpus: 0 sites."""
    lines = md.split("\n")
    out, in_fence, in_disp, k = [], False, False, 0
    while k < len(lines):
        ln = lines[k]
        if ln.lstrip().startswith("```"):
            in_fence = not in_fence
        elif not in_fence and ln.strip() == "$$":
            in_disp = not in_disp
        elif not in_fence and not in_disp and ln.strip() == "$$$$":
            if out and out[-1] == "" and k + 1 < len(lines) and lines[k + 1] == "":
                k += 2                          # artifact line + one blank
            else:
                k += 1                          # artifact line only
            continue
        out.append(ln)
        k += 1
    return "\n".join(out)


def restore_comments(md):
    """F-C1 (comments ruling half 2; preprocess convert_comments injected the
    sentinels — user ruling: PRESERVE Word comments as footnotes):
      ZZZCMT<id>ZZZ          at each anchor   -> [^c<id>]
      ZZZCMTIN<id>ZZZ        anchor inside a table cell -> inline bold
        ` **[Author: text]**` — Obsidian Live Preview does NOT render footnote
        refs inside pipe-table cells (forum t/42738 + t/114880, still open
        2026-09: cell shows bare `c1` without link/hover; Reading view is
        fine). Round-4 decisions (R4-1, R4-4) were made on Live-Preview
        evidence, so cells get the always-visible inline form instead; such
        comments get NO footnote definition.
      ZZZCMTDEF<id>ZZZ<author>ZZZCMTSEPZZZ<text>  definition paragraphs
        -> [^c<id>]: **Author:** text appended at EOF (multi-paragraph
        comments: continuation paragraphs indented 4 spaces), emitted only
        for comments with at least one NON-cell reference.
    Corpus: only one corpus doc carries comments.xml and it has 0 body references
    -> no sentinels -> byte-identical no-op."""
    if "ZZZCMT" not in md:
        return md
    defs, kept = {}, []
    for ln in md.split("\n"):
        m = re.match(r"^\s*ZZZCMTDEF(\w+)ZZZ(.*)$", ln)
        if m:
            cid, rest = m.group(1), m.group(2)
            author, _, text = rest.partition("ZZZCMTSEPZZZ")
            paras = [p.strip() for p in text.split("ZZZCMTBRZZZ") if p.strip()]
            defs[cid] = (author.strip() or "Comment", paras)
            continue
        kept.append(ln)
    md = "\n".join(kept)
    if defs:
        md = md.rstrip("\n") + "\n"

    def _cell(m2):
        cid = m2.group(1)
        author, paras = defs.get(cid, ("Comment", []))
        return " **[%s: %s]**" % (author, "<br>".join(paras)) if paras else ""

    md = re.sub(r"ZZZCMTIN(\w+)ZZZ", _cell, md)      # IN first: ZZZCMTIN5ZZZ
    fn_cids = []                                     # also matches ZZZCMT(\w+)ZZZ
    for m2 in re.finditer(r"ZZZCMT(\w+)ZZZ", md):
        if m2.group(1) not in fn_cids:
            fn_cids.append(m2.group(1))
    md = re.sub(r"ZZZCMT(\w+)ZZZ", r"[^c\1]", md)
    out_defs = [c for c in fn_cids if c in defs]
    if out_defs:
        md = md.rstrip("\n") + "\n\n"
        for cid in out_defs:
            author, paras = defs[cid]
            txt = paras[0] if paras else ""
            cont = "".join("\n\n    " + p for p in paras[1:])
            md += "[^c%s]: **%s:** %s%s\n" % (cid, author, txt, cont)
    return md


# ---------------------------------------------------------------------------
# R4-4 invisible list separation (user feedback 2026-11-03 on T3: "The '<!-- -->'
# are visible btw" — the kept separator line shows in Live Preview source; user
# decision: keep it invisible). Mechanism: CommonMark marker alternation — two
# adjacent lists merge ONLY if their markers are of the same type: bullets must
# use the same char (- + *) and ordered lists the same delimiter (. vs ))).
# So flipping the SECOND list block's marker (bullet `-`<->`*`, ordered
# `.`<->`)`) separates the lists with nothing visible in either view: the
# reading-view remark list tokenizer (Obsidian app.js module 745, same code in
# 1.15.0 worker.js) breaks the list at `if(!q&&b!==M)break` (q=pedantic:false,
# b=first item's marker char / ordered delimiter; `)` is accepted because
# commonmark:true, `+`/`*`/`-` are all valid bullets), and the Live Preview
# markdown mode (lib/codemirror/markdown.js, listRE=/^(?:[*\-+]|^[0-9]+([.)]))\s+/)
# recognizes every flipped marker; LP renders bullets as a CSS glyph and shows
# ordered numbers as literal source text, so `-`->`*` is invisible and `1)`
# keeps its numbering (remark sets <ol start> from the literal first number —
# the corpus's one ordered site starts at 3, preserved verbatim).
# The delimiter flip also keeps item-content indentation byte-identical
# (single-char swap at a fixed column).

_SEP_CMT_RE = re.compile(r"[ \t]*<!--[ \t]*-->[ \t]*")
_UL_ITEM_RE = re.compile(r"([ \t]*)([*+-])(?=[ \t]|$)")
_OL_ITEM_RE = re.compile(r"([ \t]*)(\d+)([.)])(?=[ \t]|$)")
LIST_SEP_STATS = {}       # audit: last separate_merged_lists() run (flips/kept/dropped)


def _list_item_of(ln):
    """(kind, indent, marker) for a list-item line — kind 'ul' marker = bullet
    char, kind 'ol' marker = delimiter char; None for any other line."""
    m = _OL_ITEM_RE.match(ln)
    if m:
        return ("ol", len(m.group(1)), m.group(3))
    m = _UL_ITEM_RE.match(ln)
    if m:
        return ("ul", len(m.group(1)), m.group(2))
    return None


def separate_merged_lists(md):
    """Replace pandoc's whole-line `<!-- -->` list separators (T3) with an
    invisible marker flip, and strip the comment lines.

    For every whole-line separator: find the list block that FOLLOWS it (item
    lines at the first item's indent + their indented content, ending at the
    next separator comment, a same-indent different-marker item, or a
    same-or-shallower non-item line) and, if its marker equals the effective
    marker of the block BEFORE the separator (direct item line, or walking
    back over indented hard-break continuations), flip EVERY item line of the
    following block to a different marker of the same list type. Chained
    separators (A `<!-- -->` B `<!-- -->` C — 165 corpus sites) then need no
    flip at the second comment: B already differs from C. The flip candidate
    must also differ from a list block directly adjacent AFTER B (no comment
    between — flipping onto its marker would merge B into it); if no candidate
    is free the comment is KEPT at that site (corpus: 0 such sites).
    Separator comments that were resolved (flipped, or already separated) are
    removed together with one adjacent blank line (FMT-1 blank-consume
    semantics: blank/comment/blank -> single blank)."""
    lines = md.split("\n")
    n = len(lines)
    drop = set()
    in_fence = False
    flips = 0
    kept = 0
    for i, ln in enumerate(lines):
        if ln.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence or "<!--" not in ln or not _SEP_CMT_RE.fullmatch(ln):
            continue
        p = i - 1
        while p >= 0 and lines[p].strip() == "":
            p -= 1
        q = i + 1
        while q < n and lines[q].strip() == "":
            q += 1
        drop.add(i)
        if p < 0 or q >= n:
            continue
        nxt = _list_item_of(lines[q])
        if nxt is None:
            continue                                   # not a list separator
        # effective marker of the block before the separator: direct item, or
        # the nearest preceding item line owning the indented continuation
        prv = _list_item_of(lines[p])
        pi = len(lines[p]) - len(lines[p].lstrip(" \t"))
        if prv is None:
            k = p
            while k >= 0:
                it = _list_item_of(lines[k])
                if it is not None:
                    if it[1] <= pi:
                        prv = it
                        break
                elif lines[k].strip() == "" or len(lines[k]) - len(lines[k].lstrip(" \t")) < pi:
                    break
                k -= 1
        if prv is None:
            if pi == 0:
                continue    # previous block is not a list: nothing merges, drop
            prv = nxt       # indented continuation, owner not found: pandoc only
                            # emits the comment between merging lists -> assume same
        if prv[0] != nxt[0] or prv[2] != nxt[2]:
            continue                                   # already separated
        kind, ind, marker = nxt
        # extent of the following list block
        items = [q]
        j = q + 1
        last = q
        while j < n:
            l2 = lines[j]
            if l2.strip() == "":
                j += 1
                continue
            if _SEP_CMT_RE.fullmatch(l2):
                break                                  # next separator
            it2 = _list_item_of(l2)
            if it2 is not None and it2[1] == ind:
                if it2[2] == marker:
                    items.append(j)
                    last = j
                    j += 1
                    continue
                break                                  # different list starts
            if len(l2) - len(l2.lstrip(" \t")) > ind:
                last = j                               # item content / nested
                j += 1
                continue
            break
        # list block directly adjacent after B (no comment): its marker is
        # also off-limits for the flip target
        following = None
        j2 = last + 1
        while j2 < n and lines[j2].strip() == "":
            j2 += 1
        if j2 < n and not _SEP_CMT_RE.fullmatch(lines[j2]):
            it3 = _list_item_of(lines[j2])
            if it3 is not None and it3[0] == kind and it3[1] == ind:
                following = it3[2]
        alts = ("*", "+", "-") if kind == "ul" else (")", ".")
        alt = next((a for a in alts
                    if a != marker and a != prv[2]
                    and (following is None or a != following)), None)
        if alt is None:
            drop.discard(i)                            # no safe flip: keep sep
            kept += 1
            continue
        for idx in items:
            l2 = lines[idx]
            if kind == "ul":
                lines[idx] = l2[:ind] + alt + l2[ind + 1:]
            else:
                m2 = _OL_ITEM_RE.match(l2)
                pos = m2.end(2)                        # delimiter char index
                lines[idx] = l2[:pos] + alt + l2[pos + 1:]
        flips += 1
    LIST_SEP_STATS.clear()
    LIST_SEP_STATS.update(flips=flips, kept=kept, dropped=len(drop))
    if not drop:
        return md
    out = []
    for i, ln in enumerate(lines):
        if i not in drop:
            out.append(ln)
        elif out and out[-1].strip() == "" and i + 1 < n and lines[i + 1].strip() == "":
            out.pop()                                  # FMT-1: consume one blank
    return "\n".join(out)


def strip_html_comments(md):
    """Handle empty HTML comments Pandoc sometimes leaves, e.g. `<!-- -->`.

    R4-4 (user feedback on T3: the kept whole-line `<!-- -->` list separator
    is visible in Live Preview source): whole-line separators are stripped
    again — but by `separate_merged_lists` (runs FIRST), which flips the
    following list block's marker before removing the comment (CommonMark
    marker alternation = invisible separation) and applies FMT-1's
    blank-consume (blank/comment/blank -> single blank). This pass therefore
    only removes INLINE occurrences: `` `<!-- -->`{=html} `` wrappers (comment
    inside an inline html code span; stripping only the comment would leave an
    empty ``` ``{=html} ``` behind — one corpus doc) and bare `<!-- -->` inside
    text lines. Whole-line matches are left untouched here on purpose: they are
    either already gone, deliberately KEPT (a separator site with no safe
    marker alternative — corpus 0), or code-fence content."""
    md = re.sub(r"`\s*<!--\s*-->\s*`\{=html\}", "", md)
    lines = md.split("\n")
    for i, ln in enumerate(lines):
        if "<!--" in ln and not _SEP_CMT_RE.fullmatch(ln):
            lines[i] = re.sub(r"<!--[ \t]*-->", "", ln)   # inline leftover
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# R4-5 (T4 study, user-approved): unfence whole mono blocks that are actually
# PROSE — the FI over-fence caveat (PIPELINE.md "FI over-fencing caveats").
# Ported EXACTLY as studied (00_SubagentReport.md § "Study — T4 code-vs-prose"
# #3): classify_block(body) -> code|prose, conservative (default code): PROSE
# only if NO line carries any code/pseudo signal (comments, numbered/lettered
# steps, keywords, calls \w+(, assignments, operators/arrows, math-structure,
# indentation, links/paths/tree-glyphs) AND >=1 line is a natural-language
# sentence (>=5 words, stopword ratio >=0.18, terminal-punct or dangling-
# stopword ending). Inline `$…$` math is NEUTRAL (prose uses math too); only
# math STRUCTURE (LaTeX commands, display `$$`, `&`/`\\` row constructs)
# leans code. Corpus re-verified 2026-11-03 on the current md AND on the raw
# pandoc stage this pass runs at: prose verdicts == exactly the 4 reviewed
# genuine-prose blocks (one per corpus doc: an annotation-bearing fence,
# a layer-list fence, a truncated-sentence fence, a numbered-steps pseudo
# callout);
# 0 false un-fences on the other 779 blocks (100% precision, recall 4/6 — the
# 2 study recall-misses (a math-bullet block and a TODO-comment block)
# stay fenced = safe direction).
# ---------------------------------------------------------------------------

# inline math spans: masked (length-preserving) before the code-signal scan;
# their content is scanned only for math-structure below.
_MATH_SPAN = re.compile(r"\$(?!\s)[^$\n]*?(?<!\s)\$|\$[^$\n]*\$")

_MONO_SIGS = [
    # comments: line-initial '#', or '#' at line/space/backslash start followed
    # by space/EOL (so '[A: #label steps]' does NOT fire), pandoc-escaped
    # '\#' (callout comments), '//' (not '://'), '--' + space, '/*'
    ("comment", re.compile(r"^\s*#|(?<![^\s\\])#(?=\s|$)|\\\#|(?<!:)//|--\s|/\*")),
    # numbered/lettered steps at line start: '1.' '06\.' '3)' 'a)' '(3)' '(1)'
    ("step", re.compile(r"^\s*\(?\d+\\?[.)]\s|^\s*\(?[a-zA-Z]\\?[.)]\s")),
    # programming keywords; English-colliding words (in|as|or|not|do per the
    # study trap note; from|except|with|and|bool per corpus calibration — the
    # 4 prose blocks contain them as ordinary English) are NOT keywords here
    ("keyword", re.compile(
        r"\b(def|return|import|class|lambda|yield|raise|elif|self|None|True|"
        r"False|print|while|for|if|else|try|public|private|void|static|const|"
        r"var|func|fn|let|then|begin|end|switch|case|break|continue|new|"
        r"delete|this|struct|enum|typedef|include|define|int|float|double|"
        r"char|long|short|String|System)\b")),
    # function calls
    ("call", re.compile(r"\w+\(")),
    # assignments: word char then '=' (so prose '(=levels in the search tree)'
    # does not fire)
    ("assign", re.compile(r"\w\s*=")),
    # operators / arrows (bare '*'/'-' excluded: markdown bold + hyphens;
    # the study trap "markdown ** collides with the exponent operator")
    ("operator", re.compile(r"->|-->|=>|:=|[→←↑↓⇔⇒≔⦿⊘]|[<>]|\s\+\s|\s/\s|\^")),
    # snake_case identifiers
    ("ident", re.compile(r"\w_\w")),
    # links / paths / tree glyphs
    ("link", re.compile(r"\]\(|\[\[|://|~/|[├└│┌┐┘┴┬─]")),
    # leading indentation = alignment = code (nbsp included)
    ("indent", re.compile(r"^[ \t\xa0]+\S")),
]
# math structure: a LaTeX command (backslash+letter — escaped prose punctuation
# like \[ \# \* is NOT a command), display math, `\\` row breaks, matrix `&`
_MONO_MATH_SIG = re.compile(r"\\[A-Za-z]|\$\$|\\\\|&")

_MONO_STOP = set(("a an and are as at be been being but by can could did do "
                  "down due each either else even every few for from further "
                  "had has have he her hers him his how i if in into is it its "
                  "just like me might more most my near no nor not of off on "
                  "once one or our out over per quite same she should since "
                  "so some such than that the their them then there these they "
                  "this those through to too under until up upon us very was "
                  "we were what when where which while who whom why will with "
                  "would yet you your").split())
_MONO_SENT_WORDS = re.compile(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ'’\-]*")
_MONO_END_PUNCT = re.compile(r"[.!?…][\"'’)\]]*\s*$")
_MONO_END_DANGLE = re.compile(
    r"(?i)\b(?:%s)\s*$" % "|".join(sorted(_MONO_STOP, key=len, reverse=True)))


def _mono_line_signals(line):
    """Code/pseudo signal names fired by one mono-block body line."""
    if not line.strip():
        return []
    fired = []
    if _MONO_MATH_SIG.search(line):
        fired.append("math")
    masked = _MATH_SPAN.sub(lambda m: " " * len(m.group(0)), line)
    for name, rx in _MONO_SIGS:
        if rx.search(masked):
            fired.append(name)
    return fired


def _mono_is_sentence(line):
    """Natural-language sentence line: >=5 words, stopword ratio >=0.18,
    ends in terminal punctuation (closing brackets/quotes allowed) or ends
    dangling on a stopword (one corpus doc's block is a truncated sentence)."""
    ln = re.sub(r"\\+\s*$", "", line).strip()      # trailing hard break not text
    words = _MONO_SENT_WORDS.findall(ln)
    if len(words) < 5:
        return False
    stop = sum(1 for w in words if w.lower() in _MONO_STOP)
    if stop / len(words) < 0.18:
        return False
    return bool(_MONO_END_PUNCT.search(ln) or _MONO_END_DANGLE.search(ln))


def classify_mono_block(body):
    """T4 discriminator: 'code' (default, conservative) or 'prose'."""
    for ln in body:
        if _mono_line_signals(ln):
            return "code"
    if any(_mono_is_sentence(ln) for ln in body):
        return "prose"
    return "code"


def unfence_mono_prose(md):
    """R4-5: whole ```python fences and [!pseudo] marker blocks judged PROSE
    by the T4 discriminator become plain prose paragraphs (fence lines / ZZZ
    pseudo markers removed, content kept line-for-line — emphasis and `$…$`
    math inside then render normally). Runs EARLY (right after
    strip_html_comments, before the math/table/emphasis passes) so the
    unfenced text participates in all downstream prose rules (study §5).
    Only top-level blocks are considered (an indented fence body fires the
    indent signal anyway). Idempotent: emitted prose has no fences/markers."""
    lines = md.split("\n")
    out, i, n = [], 0, len(lines)
    changed = 0
    while i < n:
        ln = lines[i]
        if FENCE_LANG_RE.match(ln):
            j = i + 1
            body = []
            while j < n and not re.match(r"^```\s*$", lines[j]):
                body.append(lines[j])
                j += 1
            if j < n and classify_mono_block(body) == "prose":
                out.extend(_unfence_emit(body))
                i = j + 1
                changed += 1
                continue
            out.append(ln)
            out.extend(body)
            if j < n:
                out.append(lines[j])
            i = j + 1
            continue
        if PSEUDO_BEGIN in ln:
            j = i + 1
            body = []
            while j < n and PSEUDO_END not in lines[j]:
                body.append(lines[j])
                j += 1
            if j < n and classify_mono_block(body) == "prose":
                out.extend(_unfence_emit(body))
                i = j + 1
                changed += 1
                continue
            out.append(ln)
            out.extend(body)
            if j < n:
                out.append(lines[j])
            i = j + 1
            continue
        out.append(ln)
        i += 1
    if not changed:
        return md
    return "\n".join(out)


def _unfence_emit(body):
    """Body lines for an unfenced block: edge blank lines dropped (the ZZZ
    markers sit between blanks — keeping them would double-blank), interior
    blank lines kept (real paragraph breaks)."""
    b = list(body)
    while b and b[0].strip() == "":
        b.pop(0)
    while b and b[-1].strip() == "":
        b.pop()
    return b


def strip_empty_inline_html(md):
    """Drop empty inline `` ``{=html} `` spans (leftover after comment strip).

    Only whitespace-only code content is removed; non-empty `{=html}` spans
    are kept. Operates on the whole text (the pattern itself looks like code
    so _apply_outside_code would skip it)."""
    # empty inline code = two backticks (open+close) directly before the attr
    return re.sub(r"``[ \t]*\{=html\}", "", md)


def strip_empty_html_blocks(md):
    """Drop empty ```{=html} blocks Pandoc emits for empty Word elements
    (bookmarks/fields). Only whitespace-only blocks are removed."""
    return re.sub(r"^```\{=html\}[ \t]*\n[ \t]*```[ \t]*$\n?", "", md, flags=re.M)


def fix_underlines(md):
    """Word underline -> Pandoc `[x]{.underline}` renders literally in Obsidian.

    Convert to `<u>...</u>` (rendered by Obsidian) outside code. Matches the
    innermost brackets only (`[^\\[\\]]*`) so nested spans like
    `[*P: ... [x]{.underline}*]` or `[[x]{.underline}](url)` keep their outer
    `*`/`[` markers instead of swallowing them into the `<u>`.
    WL-C3 (S14-4): also accept escaped brackets inside the
    span content (`[\\].\\]{.underline}` — underlined `].` + hard break from a
    `w:br` inside the underlined run); the trailing control backslash becomes a
    hard break AFTER the closing tag (WL-C12 shape)."""
    def fn(seg):
        # WL-C3 (S14-4): hard-break-inside-span form (`[\].\]{.underline}` =
        # underlined `].` + `w:br`) -> break moves after the closing tag.
        # Non-empty group only: the empty `[\]{.underline}` pair must stay with
        # the narrow rule below (-> `<u>\</u>`) so WL-C12 can collapse it.
        seg = re.sub(r"\[((?:[^\[\]\\]|\\.)+)\\\]\{\.underline\}", r"<u>\1</u>\\", seg)
        # original BUG5 rule (content may cross a line break, `[^\[\]]` allows
        # `\\`+newline — a corpus doc's shape); kept byte-identical.
        return re.sub(r"\[([^\[\]]*)\]\{\.underline\}", r"<u>\1</u>", seg)
    return _apply_outside_code(md, fn)


# ---------------------------------------------------------------------------
# W2-B (round-4, T1; user-approved): font-macro unwrap. Supersedes F9
# (fix_mathbb_in — `\mathbb{\in X}` was one instance of this class; its
# WL-B2 `\infty` token-guard concern is inherent here: commands are matched
# as whole tokens, never as char runs).
# Word/Pandoc wrap whole phrases inside font macros (`\mathbb{= P}`,
# `\mathcal{L ≔}`, `\mathbb{R \rightarrow R}`, `\mathbf{\leq}`); KaTeX SILENTLY
# drops the font for anything the font lacks (probed 0.16.25: `\mathbb{a}` ->
# italic a, `\mathbb{0}` -> plain 0, `\mathcal{l}` -> italic l), so the markup
# lies about what renders. Keep ONLY content the macro can render inside the
# braces, hoist the rest outside, preserving order and spacing:
#   `\mathbb{= P}` -> `= \mathbb{P}`      (invalid run before -> stays before)
#   `\mathcal{L ≔}` -> `\mathcal{L} ≔`    (invalid run after  -> stays after)
#   `\mathbb{R \rightarrow R}` -> `\mathbb{R} \rightarrow \mathbb{R}`
#   `\mathbb{\in X}` -> `\in \mathbb{X}`  (F9 behaviour reproduced, incl. its
#                                          anti-glue spaces, see _fm_rebuild)
# Valid single chars (KaTeX 0.16.25 dukpy probe, glyph-span classes):
#   \mathbb / \mathcal: A-Z only; \mathfrak / \mathbf / \mathsf / \mathtt /
#   \mathrm: A-Za-z0-9. Spaces, operators, relations, punctuation, unicode
#   glyphs (≔ ∈ → …) are invalid everywhere -> hoisted.
# Control sequences: _FM_FONT_APPLIES lists (macro, cmd) pairs the probe shows
# the font DOES apply to (rendering differs inside vs outside — e.g.
# \mathbf{\Omega} renders bold) -> kept inside; _FM_FONT_DROPS lists pairs that
# render IDENTICAL inside and out (font silently dropped) -> hoisted
# render-neutrally. Any pair neither table covers (never observed in the corpus)
# is conservatively KEPT inside. Groups with nested braces (`\mathcal{\frac{A}
# {B}}`, `\text{…}`) are skipped whole (interior untouched) and counted.
# Runs only inside $…$/$$…$$ spans outside code fences; idempotent (rewritten
# groups hold only valid content, so a second pass is a no-op).
# ---------------------------------------------------------------------------
_FM_MACROS = ("mathbb", "mathcal", "mathfrak", "mathbf", "mathsf", "mathtt", "mathrm")
_FM_RE = re.compile(r"\\(" + "|".join(_FM_MACROS) + r")\{")
_FM_ALNUM = set(string.ascii_letters + string.digits)
_FM_VALID_CHARS = {
    "mathbb": set(string.ascii_uppercase),
    "mathcal": set(string.ascii_uppercase),
    "mathfrak": _FM_ALNUM,
    "mathbf": _FM_ALNUM,
    "mathsf": _FM_ALNUM,
    "mathtt": _FM_ALNUM,
    "mathrm": _FM_ALNUM,
}
# macro -> commands the KaTeX 0.16.25 probe shows the font APPLIES to
# (rendering differs inside vs outside the group) — keep inside.
_FM_FONT_APPLIES = {
    "mathbf": {"\\#", "\\Delta", "\\Gamma", "\\Lambda", "\\Omega", "\\Phi", "\\Pi", "\\Psi", "\\Sigma", "\\Theta", "\\Xi", "\\angle", "\\bot", "\\exists", "\\forall", "\\infty", "\\nabla", "\\notin", "\\partial", "\\top", "\\varnothing", "\\|"},
    "mathrm": {"\\Delta", "\\Omega"},
}
# macro -> commands the probe shows render IDENTICAL inside vs outside (font
# silently dropped) — hoist out, render-neutral.
_FM_FONT_DROPS = {
    "mathbb": {"\\ ", "\\,", "\\Longleftrightarrow", "\\Rightarrow", "\\approx", "\\backslash", "\\cap", "\\cdot", "\\circ", "\\cup", "\\forall", "\\geq", "\\in", "\\infty", "\\lbrack", "\\leftarrow", "\\leq", "\\longrightarrow", "\\mapsto", "\\mid", "\\neq", "\\ni", "\\propto", "\\quad", "\\rightarrow", "\\sim", "\\smallsetminus", "\\subset", "\\subseteq", "\\subsetneq", "\\supset", "\\times", "\\triangleq", "\\{", "\\}"},
    "mathbf": {"\\ ", "\\,", "\\Leftarrow", "\\Longleftrightarrow", "\\Longrightarrow", "\\Rightarrow", "\\alpha", "\\approx", "\\arg", "\\beta", "\\bullet", "\\cdot", "\\circ", "\\cup", "\\delta", "\\dim", "\\downarrow", "\\epsilon", "\\eta", "\\exp", "\\gamma", "\\geq", "\\in", "\\lambda", "\\land", "\\lbrack", "\\ldots", "\\leftarrow", "\\leq", "\\lim", "\\ln", "\\log", "\\mapsto", "\\max", "\\min", "\\mu", "\\nRightarrow", "\\nearrow", "\\neq", "\\omega", "\\oslash", "\\phi", "\\pi", "\\pm", "\\prec", "\\preccurlyeq", "\\psi", "\\quad", "\\rbrack", "\\rho", "\\rightarrow", "\\sigma", "\\smallsetminus", "\\succ", "\\succcurlyeq", "\\supset", "\\tau", "\\theta", "\\times", "\\triangleq", "\\uparrow", "\\varepsilon", "\\varphi", "\\vee", "\\xi", "\\zeta", "\\{", "\\}"},
    "mathcal": {"\\ ", "\\cup", "\\forall", "\\in", "\\lbrack", "\\leftarrow", "\\mapsto", "\\mu", "\\quad", "\\rbrack", "\\rightarrow", "\\sim", "\\smallsetminus", "\\subseteq", "\\times", "\\triangleq", "\\{"},
    "mathfrak": {"\\ ", "\\circ", "\\lbrack", "\\leftarrow", "\\rbrack", "\\triangleq", "\\{"},
}


def _fm_tok_valid(macro, tok):
    """May `tok` (one char or one control sequence) stay inside \\macro{...}?"""
    if len(tok) == 1:
        return tok in _FM_VALID_CHARS[macro]
    if tok in _FM_FONT_APPLIES.get(macro, ()):
        return True
    if tok in _FM_FONT_DROPS.get(macro, ()):
        return False
    return True     # unprobed command: conservative keep


def _fm_tokenize(inner):
    """Split group content into control-sequence / single-char tokens."""
    toks, i, n = [], 0, len(inner)
    while i < n:
        if inner[i] == "\\" and i + 1 < n:
            j = i + 1
            if inner[j].isascii() and inner[j].isalpha():
                while j < n and inner[j].isascii() and inner[j].isalpha():
                    j += 1
                toks.append(inner[i:j])
                i = j
            else:
                toks.append(inner[i:i + 2])
                i += 2
        else:
            toks.append(inner[i])
            i += 1
    return toks


def _fm_rebuild(macro, inner, prev_txt):
    """Rebuild one simple group; return None when it is already all-valid.
    prev_txt is the span text before the group. Token-gluing (a hoisted letter
    fusing with a preceding/trailing command tail, `\\lbrack`+`l` -> `\\lbrackl`)
    is prevented by the junction guard in _fm_unwrap_span, which sees the
    EMITTED text across group boundaries."""
    runs = []                                   # [valid, text] maximal runs
    for t in _fm_tokenize(inner):
        v = _fm_tok_valid(macro, t)
        if runs and runs[-1][0] == v:
            runs[-1][1] += t
        else:
            runs.append([v, t])
    if all(v for v, _ in runs):
        return None                             # already correct: idempotent no-op
    frags = [txt if not v else "\\%s{%s}" % (macro, txt) for v, txt in runs]
    res = "".join(frags)
    prev_ch = prev_txt[-1] if prev_txt else ""
    # F9 readability space, generalized: hoisted command right after a word char
    if not runs[0][0] and frags[0][0] == "\\" and prev_ch.isalnum():
        res = " " + res                         # `k\mathbb{\in N}` -> `k \in \mathbb{N}`
    return res


def _fm_unwrap_span(content):
    """Rewrite every simple font-macro group inside one math-span content."""
    out, i, n = [], 0, len(content)
    tail = ""                                   # last chars emitted (glue check)

    def emit(txt):
        nonlocal tail
        if not txt:
            return
        if txt[0].isascii() and txt[0].isalpha() and re.search(r"\\[A-Za-z]+$", tail):
            out.append(" ")                     # never glue cmd-tail | letter
        out.append(txt)
        tail = (tail + txt)[-40:]

    while i < n:
        m = _FM_RE.search(content, i)
        if not m:
            emit(content[i:])
            break
        emit(content[i:m.start()])
        j, depth, nested = m.end(), 1, False
        while j < n and depth:
            c = content[j]
            if c == "\\":
                j += 2
                continue
            if c == "{":
                depth += 1
                nested = True
            elif c == "}":
                depth -= 1
            j += 1
        if depth != 0:
            emit(content[m.start():])           # unbalanced: leave as-is
            break
        if nested:
            emit(content[m.start():j])          # conservative: skip group AND interior
            i = j
            continue
        repl = _fm_rebuild(m.group(1), content[m.end():j - 1], content[:m.start()])
        emit(content[m.start():j] if repl is None else repl)
        i = j
    return "".join(out)


def unwrap_font_macros(md):
    """Apply _fm_unwrap_span inside every math span ($…$/$$…$$), outside code."""
    def fn(seg):
        out, i, n = [], 0, len(seg)
        while i < n:
            if seg[i] == "\\" and i + 1 < n:
                out.append(seg[i:i + 2]); i += 2; continue
            if seg[i] == "$":
                if seg[i:i + 2] == "$$":
                    j = seg.find("$$", i + 2)
                    if j == -1:
                        out.append(seg[i:]); break
                    out.append("$$" + _fm_unwrap_span(seg[i + 2:j]) + "$$")
                    i = j + 2; continue
                j, buf = i + 1, []
                while j < n:
                    if seg[j] == "\\" and j + 1 < n:
                        buf.append(seg[j:j + 2]); j += 2; continue
                    if seg[j] == "$":
                        break
                    buf.append(seg[j]); j += 1
                if j >= n:
                    out.append(seg[i:]); break
                out.append("$" + _fm_unwrap_span("".join(buf)) + "$")
                i = j + 1; continue
            out.append(seg[i]); i += 1
        return "".join(out)
    return _apply_outside_code(md, fn)


def fix_supquote(md):
    """Superscript-quote artifacts `^{'}` -> `'` (matplotlib `'r'`, primes).

    `marker =^{'}.^{'}` -> `marker='.'`; `v^{'}` -> `v'` (prime). Only the
    single-quote form is touched; `^{''}` (double prime) is kept."""
    def fn(seg):
        return re.sub(r"\^\{'\}", "'", seg)
    return _apply_outside_code(md, fn)


def fix_dollar_dash_digit(md):
    """`$- 1$` -> `$-1$` (narrow: `$-` + spaces + digit, outside code)."""
    def fn(seg):
        return re.sub(r"\$-\s+(\d)", r"$-\1", seg)
    return _apply_outside_code(md, fn)


# ---------------------------------------------------------------------------
# Z1 (math-adj-sup, user report 2026-11-04, 2 corpus sites):
# emphasis markers trapped INSIDE a text superscript span, and text superscript
# ordinal suffixes directly abutting an inline math span.
# ---------------------------------------------------------------------------

# ordinal-suffix family: #58/F-I2 set (digit-led ones are already stripped by
# remove_ordinal_superscripts, which runs earlier — what reaches Rule B is the
# non-digit-led residue, e.g. `$\mathbf{r}$^th^`).
_ORD_FAM = r"st|nd|rd|th|te|rst|ste|ster|ten|ter|iére|iere"
# `$X$^ord^` — X: inline math content WITHOUT a caret (merging into a span
# that already carries a superscript would emit a KaTeX double-superscript
# throw) and not ending in a backslash (escaped `\$`); the closing `$` must be
# unescaped and directly followed by the sup pair.
_MATHADJ_SUP = re.compile(r"(?<!\\)\$([^$\n^]+?)(?<!\\)\$\^(" + _ORD_FAM + r")\^")


def fix_trapped_emphasis(md):
    """Z1 Rule A: an emphasis marker must never sit inside a `^…^`/`~…~` text
    superscript span — Obsidian pairs `==th^-order …:==` garbage
    (shipped corpus defect: the cyan §§HL§§ opener was prepended INSIDE the
    superscript run, so pandoc wrote `^§§HL§§th^`). Move the marker outside
    the delimiter: opener-trapped `^§§HL§§C^`/`^==C^` -> `§§HL§§^C^`/`==^C^`,
    closer-trapped `^C§§HL§§^`/`^C==^` -> `^C^§§HL§§`/`^C^==`, fully-wrapped
    `^**C**^`/`^~~C~~^` -> `**^C^**`/`~~^C^~~` (pandoc hoists b/i/strike out
    of vertAlign runs itself — corpus 0 such sites; defense for hand-edited
    md). The shipped second shape `^==th^` (literal ==, sentinel already
    restored) is the user's second reported shape — handled by the same rule.
    Every move is length-preserving; inline math/embeds/link-dests are masked
    (a sup span never contains math — pandoc splits them into separate
    inlines); code fences/inline code/display math skipped by the chunker.
    Runs BEFORE fix_sub_sup so the freed `^C^` is then converted normally
    (F-S1 `<sup>` / Rule B merge). Idempotent: after the move no `^==`/`^§§`
    opener or `==^`/`§§^` closer remains."""
    hl = HL
    def _apply(t):
        t = re.sub(r"(?<![\^\\\[])\^(" + hl + r"|==)([^\^\n]{1,40}?)\^(?!\^)", r"\1^\2^", t)
        t = re.sub(r"(?<![\^\\\[])\^([^\^\n]{1,40}?)(" + hl + r"|==)\^(?!\^)", r"^\1^\2", t)
        t = re.sub(r"(?<![\^\\\[])\^\*\*([^\^\n]{1,40}?)\*\*\^(?!\^)", r"**^\1^**", t)
        t = re.sub(r"(?<![\^\\\[])\^~~([^\^\n]{1,40}?)~~\^(?!\^)", r"~~^\1^~~", t)
        t = re.sub(r"(?<![~\\])~(" + hl + r"|==)([^~\n]{1,40}?)~(?!~)", r"\1~\2~", t)
        t = re.sub(r"(?<![~\\])~([^~\n]{1,40}?)(" + hl + r"|==)~(?!~)", r"~\1~\2", t)
        t = re.sub(r"(?<![~\\])~\*\*([^~\n]{1,40}?)\*\*~(?!~)", r"**~\1~**", t)
        return t

    def fn_line(line):
        if line.lstrip().startswith("|"):
            return line                       # pipe rows: never rewritten here
        spans = []
        for pat in (r"\$[^$\n]*\$", r"\[\[[^\]\n]*\]\]", r"\[[^\]\n]*\]\([^)\n]*\)"):
            for m in re.finditer(pat, line):
                spans.append((m.start(), m.end()))
        spans.sort()
        out, last = [], 0
        for a, b in spans:
            if a < last:
                continue
            out.append(_apply(line[last:a])); out.append(line[a:b]); last = b
        out.append(_apply(line[last:]))
        return "".join(out)

    chunks = _split_outside_code_and_display(md)
    return "".join(t if skip else "\n".join(fn_line(l) for l in t.split("\n"))
                   for skip, t in chunks)


def merge_math_adjacent_sup(md):
    """Z1 Rule B: a text superscript carrying an ordinal suffix directly
    abutting an inline math span is that math's own exponent — merge:
    `$\\mathbf{r}$^th^` -> `$\\mathbf{r}^{\\text{th}}$` (user: "superscripts
    like that can easily be emulated with latex"; accepted target forms
    `$X^{\\text{th}}$` merged / `$X$$^{\\text{th}}$` adjacent — merged chosen,
    one span, no empty-base span). Obsidian does not render `^x^` at all
    (F-S1 ruling) and the F-S1 `$`-lookbehind deliberately refuses sup
    openers after `$` (F-S2 class), so without this rule the shape ships
    broken. Content restricted to the ordinal-suffix family: math-like
    content (`$e$^ix^`) must NOT merge — `\\text{ix}` would upright-italicise
    a math token; it keeps the existing route. Right-side adjacency
    (`^th^$X$`) is NOT merged (would inject into the following span's
    content; corpus+candidates: 0 sites). Embeds/link-dests skipped; code
    fences/inline code/display math skipped by the chunker. Idempotent:
    the merged `$X^{\\text{th}}$` contains no `$^word^` shape; real math
    `^{…}` inside `$…$` is never matched (the pattern needs the closing `$`
    between math and sup). Runs right before fix_sub_sup."""
    def fn_line(line):
        if line.lstrip().startswith("|"):
            return line                       # pipe rows untouched (F-T1 policy)
        skip = []
        for pat in (r"\[\[[^\]\n]*\]\]", r"\[[^\]\n]*\]\([^)\n]*\)"):
            for m in re.finditer(pat, line):
                skip.append((m.start(), m.end()))
        def repl(m):
            if not m.group(1).strip():
                return m.group(0)
            for a, b in skip:
                if a <= m.start() < b:
                    return m.group(0)
            return "$" + m.group(1) + "^{\\text{" + m.group(2) + "}}$"
        return _MATHADJ_SUP.sub(repl, line)

    chunks = _split_outside_code_and_display(md)
    return "".join(t if skip else "\n".join(fn_line(l) for l in t.split("\n"))
                   for skip, t in chunks)


# ---------------------------------------------------------------------------
# F-S1 (wave-2, 5 corpus-doc sites): Word sub/superscript.
# Pandoc emits `~x~` / `^x^`; Obsidian core does not render pandoc's sub/sup
# syntax (user ruling) — emit HTML <sub>/<sup> instead. Text context only:
# fenced/inline code and display math are skipped by the chunker, inline math,
# [[embeds]] and link destinations are blanked per line, and GFM pipe-table
# rows are never touched (Wave2-B1 handover: never split/rewrite a pipe row).
# `~~strikethrough~~` collision-safe: the (?<!~)/(?!~) guards mean a '~'
# adjacent to another '~' never opens a sub (verifier spec).
# ---------------------------------------------------------------------------

_SUBSUP_JUNK = re.compile(r"[\s\xad\u200b\u2060\ufeff.,:;!]+")


def _subsup_apply(t):
    def sub_repl(m):
        c = m.group(1)
        # whitespace/punctuation-only content = vertAlign-on-blank-run garbage
        # (the `~ ~` class) — leave untouched
        if _SUBSUP_JUNK.fullmatch(c) or HL in c:
            return m.group(0)
        return "<sub>%s</sub>" % c.replace("\\ ", " ").replace("\\*", "*")   # WL-C4(a)

    def sup_repl(m):
        c = m.group(1)
        if _SUBSUP_JUNK.fullmatch(c) or HL in c:
            return m.group(0)
        return "<sup>%s</sup>" % c.replace("\\ ", " ").replace("\\*", "*")   # WL-C4(a)

    # WL-C4(b) (S13-23/S15-7/23/37): punctuation-only `~.~`/`~:~`/`~,~` residue
    # (pandoc nbsp/vertAlign markers the junk guard rejects) — author intent is
    # a plain period/colon/comma, emit it as such (S13-23's <sub>.</sub> proposal
    # rejected per worklist majority).
    t = re.sub(r"(?<!~)~([.:,])~(?!~)", r"\1", t)
    # WL-C4(a) (S16-9): a LaTeX control space `\ ` inside the
    # content is allowed and unescaped to a plain space. Another shape
    # (`~0\*~`): an escaped `*` (pandoc escaping the author's literal star
    # inside the vertAlign run) is allowed and unescaped likewise.
    t = re.sub(r"(?<!~)~((?:[^~\n\\=~*]|\\ |\\\*){1,20})~(?!~)", sub_repl, t)
    # F-S2 (D12, fixture footnote_with_math): a `^` directly after `[` is a
    # footnote reference `[^n]`, never a superscript opener — without the guard
    # `Claim[^1] restated[^2]` was consumed as one `^…^` pair. The `~` side
    # needs no guard: footnote refs never contain `~`, so `x~2~` stays a
    # legitimate subscript.
    t = re.sub(r"(?<![\^$\\[])\^((?:[^^\n$\\=~*]|\\ |\\\*){1,12})\^(?![\^$])", sup_repl, t)
    return t


def fix_sub_sup(md):
    """F-S1: `~x~` -> `<sub>x</sub>`, `^x^` -> `<sup>x</sup>` in text context
    (outside code/math/embeds/link destinations). Pipe-table rows get the
    restricted cell form (M3/W-B2: alphanumeric-only, `<sub>`/`<sup>` proven
    to render in cells). Runs after remove_empty_delims (so `~~` artifacts
    are gone) and after the ordinal rule (F-I2 first), per verifier spec."""
    def _cell_subsup(line):
        # M3 (6 candidate-doc sites): alphanumeric-only sub/sup inside
        # valid pipe rows, math/embed/dest spans masked, ~~ collision guards kept.
        spans = []
        for pat in (r"\$[^$\n]*\$", r"\[\[[^\]\n]*\]\]", r"\]\([^)\n]*\)"):
            for m in re.finditer(pat, line):
                spans.append((m.start(), m.end()))
        spans.sort()
        out, last = [], 0
        for a, b in spans:
            if a < last:
                continue
            out.append(_cell_apply(line[last:a]))
            out.append(line[a:b])
            last = b
        out.append(_cell_apply(line[last:]))
        return "".join(out)

    def _cell_apply(t):
        t = re.sub(r"(?<!~)~([A-Za-z0-9]{1,12})~(?!~)", r"<sub>\1</sub>", t)
        t = re.sub(r"(?<![\^$\\\[])\^([A-Za-z0-9]{1,12})\^(?![\^$])", r"<sup>\1</sup>", t)
        return t

    def fn_line(line):
        if line.lstrip().startswith("|"):
            return _cell_subsup(line)      # M3: restricted cell-scoped conversion
        spans = []
        for pat in (r"\$[^$\n]*\$", r"\[\[[^\]\n]*\]\]", r"\]\([^)\n]*\)"):
            for m in re.finditer(pat, line):
                spans.append((m.start(), m.end()))
        spans.sort()
        out, last = [], 0
        for a, b in spans:
            if a < last:
                continue                   # overlapping span: first wins
            out.append(_subsup_apply(line[last:a]))
            out.append(line[a:b])          # verbatim (math / embed / dest)
            last = b
        out.append(_subsup_apply(line[last:]))
        return "".join(out)

    chunks = _split_outside_code_and_display(md)
    return "".join(t if skip else "\n".join(fn_line(l) for l in t.split("\n"))
                   for skip, t in chunks)


_LIGATURES = {"\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi",
              "\ufb04": "ffl", "\ufb05": "st", "\ufb06": "st"}


def fix_ligatures(md):
    """F-I1 (W2-H): Word typographic ligature chars (ﬁ ﬂ ﬀ ﬃ ﬄ ﬅ ﬆ) break
    Obsidian search; normalise to ASCII outside code (79 corpus sites in
    5 docs)."""
    def fn(seg):
        for k, v in _LIGATURES.items():
            seg = seg.replace(k, v)
        return seg
    return _apply_outside_code(md, fn)


def fix_mu_in_math(md):
    """Q4: MICRO SIGN µ (U+00B5) is not a KaTeX math symbol; inside
    $…$/$$…$$ spans replace it with \\mu. Prose µ is valid text and stays;
    the other exotic glyphs (⦿ ⫲ ↀ ✕) have no KaTeX equivalent and are
    deliberately NOT mapped (user ruling Q4: µ→μ only).

    BUG-MU-1 (2026-11-30, found by the v9 demo work): the bare rewrite glued
    onto a following ASCII LETTER — `$5 µm$` became `$5 \\mum$`, an undefined
    control sequence (KaTeX 0.16.25 probe: 'Undefined control sequence: \\mum'
    -> red error span, i.e. the render was BROKEN by the fix). Mechanism: a
    TeX/KaTeX control sequence name runs while letters follow the backslash,
    so `\\mu` + `m` lexes as one token `\\mum`. Guard: emit `\\mu ` (terminating
    space, math-mode-irrelevant) when µ is followed by a letter — the same
    token-guard class as the documented Y4 `\\vert` rule in
    fix_cell_math_pipes (`\\vertE` precedent) and the WL-B2 `\\infty`
    whole-token concern. Non-letters (digit, punctuation, space, span closer,
    end) already terminate the control sequence, so those keep the original
    byte-exact form — which is why the guard is invisible on the corpus
    (0 `\\mu<letter>` sites in /tmp/b7_out)."""
    def _mu_sub(text):
        # letter-glued case first, then the (unchanged) blanket case; the guard
        # keys on the µ CHARACTER, so a pre-existing `\\mu<letter>` in the
        # source is never touched (out of scope for this pass).
        text = re.sub("\u00b5(?=[A-Za-z])", r"\\mu ", text)
        return text.replace("\u00b5", "\\mu")

    def fn(seg):
        out, i, n = [], 0, len(seg)
        while i < n:
            if seg[i] == "\\" and i + 1 < n:
                out.append(seg[i:i + 2]); i += 2; continue
            if seg[i] == "$":
                if seg[i:i + 2] == "$$":
                    j = seg.find("$$", i + 2)
                    if j == -1:
                        out.append(seg[i:]); break
                    out.append(_mu_sub(seg[i:j + 2])); i = j + 2; continue
                j, buf = i + 1, []
                while j < n:
                    if seg[j] == "\\" and j + 1 < n:
                        buf.append(seg[j:j + 2]); j += 2; continue
                    if seg[j] == "$":
                        break
                    buf.append(seg[j]); j += 1
                if j >= n:
                    out.append(seg[i:]); break
                out.append("$" + _mu_sub("".join(buf)) + "$")
                i = j + 1
                continue
            out.append(seg[i]); i += 1
        return "".join(out)
    return _apply_outside_code(md, fn)


def fix_marker_link_crossing(md):
    """WL-C5: highlight markers crossing a link/HTML boundary (run BEFORE the
    wikilink conversion, WL-F1).
    (a) S13-3: `==Set up Data + [Creating CDS==](#providing-data)` — the `==`
        inside the link label never closes the highlight; move the closer after
        `](dest)`.
    (b) S15-10: `<u>==endliche</u> Additivität==` — the highlight opens INSIDE
        the `<u>` tag and closes outside it; reorder so `==…==` wraps the tag."""
    def fn(seg):
        seg = re.sub(HLE + r"([^=\n]*?)\[([^\]\n]*?)" + HLE + r"\]\(([^)\n]*)\)",
                     HL + r"\1[\2](\3)" + HL, seg)
        return re.sub(r"<u>" + HLE + r"([^<\n]*)</u>([^=\n]*?)" + HLE,
                      HL + r"<u>\1</u>\2" + HL, seg)
    return _apply_outside_code(md, fn)


def fix_word_split_links(md):
    """WL-C11 (S1-16): a Word bookmark boundary mid-word leaves the link covering
    only part of a word (`[Conjugate G](#conjugate-gradient-cg-methods)radient`).
    Absorb the trailing word run into the link text — visible text unchanged,
    link well-formed and word-complete."""
    def fn(seg):
        return re.sub(r"\[([^\[\]\n]*)\]\((#[^)\n]*)\)(\w+)", r"[\1\3](\2)", seg)
    return _apply_outside_code(md, fn)


def fix_underline_hardbreak(md):
    """WL-C12 (S1-11, 2 sites in one corpus doc): pandoc emitted the hard break INSIDE
    the underline tag (`<u>…\\</u>`) — the `\\` escapes the `<` so Obsidian shows
    the tag literally. Move the break after the tag (`<u>…</u>\\`); an empty
    `<u>\\</u>` pair collapses to the bare break. Line-final only (a mid-line
    `\\` would escape the following char)."""
    def fn(seg):
        seg = re.sub(r"(?m)^([^\n]*?)<u>\\</u>[ \t]*$", r"\1\\", seg)
        return re.sub(r"(?m)\\</u>[ \t]*$", r"</u>\\", seg)
    return _apply_outside_code(md, fn)


def fix_mark_spans(md):
    """M5 (Y4): Word `w:highlight` runs (the highlight channel — invisible
    to the w:color-only colour rules) reach pandoc as bracketed spans
    `[x]{.mark}`, which Obsidian renders LITERALLY (no bracketed_spans ext —
    same evidence class as F-R1 `{dir=…}`). Convert to the pipeline's existing
    highlight channel: `[x]{.mark}` -> `§§HL§§x§§HL§§` (the T2 sentinel —
    `restore_highlight_markers` emits the final `==x==`, so the sentinel stays
    invisible to every pass between here and the restore, and T2's literal-`==`
    escaping still applies to the span content). Corpus: 0 `{.mark}` sites
    (0 `w:highlight` in the 49 docx) -> byte-identical; one candidate doc:
    12 spans / 9 lines. Sibling bracketed-span attribute forms scanned corpus+candidates:
    `.mark` is the ONLY live one (`{.underline}`/`{dir=}`/`{#…}` already handled
    upstream; no `{color=…}`/`{.custom-style}` sites exist) -> not handled.
    Shapes (all probed on that candidate doc):
      - single-line span: content verbatim; leading/trailing spaces move OUTSIDE
        the markers (Obsidian's mark rule needs non-space after the opener and
        before the closer — `==: ==` never closes, PIPELINE T2 evidence); when
        the span is directly followed by an emphasis-marker run (`**[: ]{.mark}**`),
        the trimmed space moves PAST that run so the bold closer keeps its
        flanking (`**==:==** `). Opener-side is a documented theoretical risk
        (0 sites: the only followed-by-emphasis site is a closer).
      - whitespace-only span: markers dropped, whitespace kept.
      - break-only span (`word.[\\`+LF+`]{.mark}text` — a w:br inside the
        highlighted run): markers dropped, break kept (R4-1 turns it into the
        two-space ending downstream).
      - multi-line span with content (`[math\\`+LF+`]{.mark}`): the
        trailing hard break moves outside the markers; when nothing follows the
        closing line the break is dropped (block-final break — same policy as
        strip_trailing_hardbreak).
      - spans whose content holds brackets (links, nested attr spans that
        survived fix_underlines) are left verbatim (0 sites)."""
    def fn(seg):
        def repl(m):
            content = m.group(1)
            emph = m.group(2) or ""            # emphasis run directly after the span
            if "\n" not in content:
                core = content.strip(" \t")
                if not core:
                    return content + emph      # whitespace-only: drop markers
                lead = content[:len(content) - len(content.lstrip(" \t"))]
                trail = content[len(content.rstrip(" \t")):]
                if trail and emph:             # space past the emphasis closer
                    return lead + HL + core + HL + emph + trail
                return lead + HL + core + HL + trail + emph
            mm = re.fullmatch(r"([ \t\n]*)([\s\S]*?)([ \t\n\\]*)", content)
            core = mm.group(2)
            if not core:
                return content + emph          # break-only: drop markers, keep break
            tail = mm.group(3)
            after = m.string[m.end():]
            if "\n" in tail and not after.split("\n", 1)[0].strip():
                return mm.group(1) + HL + core + HL   # closing line empties: break absorbed
            return mm.group(1) + HL + core + HL + tail + emph
        return re.sub(r"\[([^\[\]]*)\]\{\.mark\}(\*+|~~)?", repl, seg)
    return _apply_outside_code(md, fn)


def fix_empty_highlight(md):
    """F-M1: a whitespace-only cyan run makes the preprocess marker-wrap
    interleave with the run's italic marker: pandoc emits `*==*text==` and the
    literal `==` shows in Obsidian (7 sites, all `$L^{p}$`-style heads).
    Collapse the `*==*` opener to `==` so the highlight covers the text.
    (Verifier spec put the fix in preprocess prepend/append_marker; the
    postprocess strip is equivalent output and keeps this wave's preprocess
    scope to F-I3.)"""
    def fn(seg):
        # the garbage shape `*==*text==` / `*==*text*==*` (whitespace-only
        # cyan+italic runs around the highlighted text); a `*==*` directly after
        # an escaped marker (`\*` sequences, one corpus doc) is NOT touched
        return re.sub(r"(?<!\\)\*" + HLE + r"\*", HL, seg)
    return _apply_outside_code(md, fn)


def drop_empty_list_items(md):
    """F-J1: Word spacer paragraphs with lvlText='' survive as
    empty `- ` / `3. ` list items (9 corpus sites in 2 docs).
    They render as visible empty bullets and split numbered lists (one doc
    shows `1. 1. 1.` instead of 1,2,3). Drop them outside code; a `-`/`*` line
    directly under text is a setext underline, not a bullet — kept.
    Y3 minor: widen to lettered/Roman markers (`c)` / escaped `c\\)` —
    W-P9 materializes them as literal text) — but a bare lettered marker line
    whose content follows as a block is a LABEL, not an empty item (a candidate
    doc's `a\\)`
    + the bullet children W-P9 flattened under it — kept): a lettered marker
    drops only when the next non-blank line is EOF, a heading, or another
    empty marker line. Same prev-line guard as the bullet branch."""
    lines = md.split("\n")
    n = len(lines)
    empty_marker = re.compile(r"\s*[-*]\s*|\s*\d+\.\s*|\s*[a-z]{1,3}\\?[.)]\s*")
    out, in_fence = [], False
    for idx, ln in enumerate(lines):
        if ln.lstrip().startswith("```"):
            in_fence = not in_fence
            out.append(ln)
            continue
        if not in_fence and empty_marker.fullmatch(ln):
            lettered = bool(re.fullmatch(r"\s*[a-z]{1,3}\\?[.)]\s*", ln))
            if re.fullmatch(r"\s*\d+\.\s*", ln) or not out or out[-1].strip() == "" \
               or re.match(r"^\s*([-*]|\d+[.)]|[a-z]{1,3}\\?[.)])[\s\\]", out[-1]):
                if not lettered:
                    continue               # empty list item -> drop
                j = idx + 1
                while j < n and lines[j].strip() == "":
                    j += 1
                if j >= n or re.match(r"#{1,6}[ \t]", lines[j]) \
                        or empty_marker.fullmatch(lines[j]):
                    continue               # truly empty lettered item
        out.append(ln)
    return "\n".join(out)


def escape_literal_enumerations(md):
    """ST-4 (Q2 safe subset): Word paragraphs with LITERAL `1.`-style lines
    (typed text, no numPr — that signal is not available at postprocess) get
    promoted by pandoc into one ordered list whose hard-break-separated items
    renumber (one corpus doc: `…5.` then `4.` renders as 6). Detect: >=2
    consecutive list-item lines (no blank between), at least one ending in a
    hard break `\\` (Word paragraph shape — a real list has none), and a
    non-sequential number jump; then escape every number in the block
    (`N\\.`) so the literal enumeration renders as authored. Blank-line
    separated `1. 1. 1.` lists (after F-J1) are NOT touched.

    U2 (pandoc 3.14 adoption, U1 class I): the item regex also accepts
    ALREADY-ESCAPED markers (`1\\)`, `0\\.`) as block members — pandoc 3.12.1+
    escapes literal markers after hard breaks itself, and without matching
    those siblings the block shrank to the writer-unescaped (promoted-list)
    lines, the non-sequential jump disappeared and ST-4 stopped firing. The
    rewrite is idempotent (a member already escaped is re-emitted unchanged).
    Under pandoc 3.11 the writer never emits escaped markers at these sites,
    so the extended alternative matches nothing new (gate-2 byte-identity)."""
    item = re.compile(r"^(\s*)(\d+)(\\?)([.)])( .*)$")
    lines = md.split("\n")
    out, in_fence = [], False
    i, n = 0, len(lines)
    while i < n:
        ln = lines[i]
        if ln.lstrip().startswith("```"):
            in_fence = not in_fence
            out.append(ln); i += 1; continue
        m = None if in_fence else item.match(ln)
        if not m:
            out.append(ln); i += 1; continue
        block = []
        j = i
        while j < n and not lines[j].lstrip().startswith("```"):
            mb = item.match(lines[j])
            if not mb:
                break
            block.append((j, mb))
            j += 1
        if len(block) >= 2:
            nums = [int(mb.group(2)) for _, mb in block]
            nonseq = any(nums[k] != nums[k - 1] + 1 for k in range(1, len(nums)))
            hard = any(re.search(r"(?<!\\)\\$", lines[idx]) for idx, _ in block)
            if nonseq and hard:
                for idx, mb in block:
                    lines[idx] = (mb.group(1) + mb.group(2) + "\\" +
                                  mb.group(4) + mb.group(5))
        out.extend(lines[i:j])
        i = j
    return "\n".join(lines)


def unify_enumeration_escapes(md):
    """WL-C9 (ST-4 extension, orchestrator ruling ⑥; S1-12/S7-8/S9-4/S11-23):
    a block whose enumeration MIXES promoted list markers (`N.`/`N)` — pandoc
    promoted them, so Obsidian renumbers) with escaped literal siblings
    (`N\\.`, author intent = literal) renders half list / half text. Make the
    block uniform: escape the promoted markers of the same run.

    Block = maximal chain of enumeration lines with the same indent + callout
    prefix + marker char, strictly increasing numbers, each next line within
    12 lines (blank/continuation lines allowed between, no heading), >=2 items,
    at least one escaped and one unescaped. Runs BEFORE wrap_pseudo_callouts
    (callout lines carry no `> ` prefix yet) and after ST-4 (which handles the
    fully-non-sequential hard-break case)."""
    # NB: the space after the marker may be a U+00A0 — pseudo blocks convert
    # space runs to nbsp in preprocess (two corpus docs' callout enumerations).
    item = re.compile(r"^((?:>[ \t]*)?)(\s*)(\d+)(\\?)([.)])([ \t\xa0].*)$")
    lines = md.split("\n")
    in_fence = False
    marks = []               # (idx, prefix, indent, num, escaped, marker)
    for i, ln in enumerate(lines):
        if ln.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = item.match(ln)
        if m:
            marks.append((i, m.group(1), m.group(2), int(m.group(3)),
                          m.group(4) == "\\", m.group(5)))
    to_escape = set()
    k = 0
    while k < len(marks) - 1:
        # grow a block from marks[k]: chain of same shape, increasing numbers
        j = k
        while j + 1 < len(marks):
            a, b = marks[j], marks[j + 1]
            if (a[1] != b[1] or a[2] != b[2] or a[5] != b[5]
                    or b[3] <= a[3] or b[0] - a[0] > 12
                    or any(re.match(r"^#{1,6} ", lines[x])
                           for x in range(a[0] + 1, b[0]))):
                break
            j += 1
        block = marks[k:j + 1]
        if len(block) >= 2 and any(bk[4] for bk in block) \
                and any(not bk[4] for bk in block):
            to_escape.update(bk[0] for bk in block if not bk[4])
        k = j + 1
    for idx in to_escape:
        lines[idx] = re.sub(r"^((?:>[ \t]*)?\s*\d+)([.)])", r"\1\\\2", lines[idx])
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# WL-D1..D13 (wave-3-C): corpus-wide cosmetic classes from the round-2 register
# (DefectWorklist Section D). Each pass is idempotent, fence-aware, and skips
# pipe-table rows / callout alignment nbsp per the orchestrator rulings.
# ---------------------------------------------------------------------------

NBSP = "\xa0"
# intentional plurals/ordinals glued to a closing `$` — NOT split (S15-14/S16-32)
_D1_GUARD = re.compile(r"(?:s|th|st|nd|rd|te)(?![\w])")


def _span_mask(line, patterns):
    """Boolean mask, True at positions covered by any of `patterns` (inline
    code / math spans / embeds / link spans — regions the cosmetic rules must
    not fire inside)."""
    mask = [False] * len(line)
    for pat in patterns:
        for m in re.finditer(pat, line):
            for k in range(m.start(), m.end()):
                mask[k] = True
    return mask


def _star_run_parity(line, pos, double):
    """True if the emphasis marker at `pos` OPENS a span: even number of
    delimiter runs precede it. `double=True` counts `**` runs, else single-`*`
    runs (escaped markers excluded)."""
    head = line[:pos]
    if double:
        return head.count("**") % 2 == 0
    return len(re.findall(r"(?<!\*)\*(?!\*)", head)) % 2 == 0


def fix_fence_nbsp(md):
    """WL-D2 (S6-1 + 13 rows, ~2800 lines): U+00A0 inside ``` fenced code
    blocks -> plain space (Word alignment runs survive into code; pasted into
    an editor they are SyntaxErrors). `> [!pseudo]` callout nbsp is alignment
    BY DESIGN and lives outside fences — untouched (ruling)."""
    lines = md.split("\n")
    out, in_fence = [], False
    for ln in lines:
        if ln.lstrip().startswith("```"):
            in_fence = not in_fence
            out.append(ln)
            continue
        out.append(ln.replace(NBSP, " ") if in_fence else ln)
    return "\n".join(out)


def drop_empty_headings(md):
    """WL-D6 (S15-32/S15-46/S16-6, 16 sites): empty `# ` heading lines —
    docx-faithful empty H1ListNoSpace paragraphs mapped by the custom-heading
    rule; content-free
    headings pollute the Obsidian outline -> drop the line (and one adjacent
    blank so the block gap stays single)."""
    lines = md.split("\n")
    out, in_fence = [], False
    i, n = 0, len(lines)
    while i < n:
        ln = lines[i]
        if ln.lstrip().startswith("```"):
            in_fence = not in_fence
            out.append(ln); i += 1; continue
        if not in_fence and re.fullmatch(r"#{1,6}[ \t]*", ln):
            i += 1
            if out and out[-1].strip() == "" and i < n and lines[i].strip() == "":
                i += 1                       # heading sat between two blanks
            continue
        out.append(ln); i += 1
    return "\n".join(out)


def normalize_heading_spaces(md):
    """WL-D7 (S9-7/S11-5/S11-16/S11-22): heading artifacts — collapse
    `#{1,6}  +` to a single space and rstrip trailing whitespace. Obsidian
    trims both, so heading slugs/outlines are unchanged; purely cosmetic."""
    lines = md.split("\n")
    out, in_fence = [], False
    for ln in lines:
        if ln.lstrip().startswith("```"):
            in_fence = not in_fence
            out.append(ln); continue
        if not in_fence and re.match(r"#{1,6}[ \t]", ln):
            ln = re.sub(r"^(#{1,6})[ \t]+", r"\1 ", ln)
            ln = re.sub(r"[ \t]+$", "", ln)
        out.append(ln)
    return "\n".join(out)


def drop_lone_hardbreak_lines(md):
    """WL-D4 (S1-13 class, unanimous register rule): a line whose ONLY content
    is the hard-break backslash (double `w:br` -> pandoc emits `text\\` + `\\`
    + continuation) renders as a stray empty line inside the paragraph — drop
    it when the previous kept line already ends in an unescaped `\\` (the break
    is carried there). Line-final `\\` on CONTENT lines is untouched: rule #73
    keeps intra-paragraph hard breaks (Word line structure — adjudicated legit
    by wave-3-B). `> \\` callout and indented list-continuation
    variants are covered by the prefix pattern; fences skipped."""
    lines = md.split("\n")
    out, in_fence = [], False
    for ln in lines:
        if ln.lstrip().startswith("```"):
            in_fence = not in_fence
            out.append(ln); continue
        if not in_fence and re.fullmatch(r"(?:>[ \t]*)?[ \t]*\\[ \t]*", ln) \
                and out and re.search(r"(?<!\\)\\$", out[-1]):
            continue
        out.append(ln)
    return "\n".join(out)


def fix_emphasis_nbsp(md):
    """WL-D5 + WL-D9: emphasis markers hugging U+00A0 break CommonMark flanking
    (the span renders as literal `**`). Move the nbsp run OUTSIDE the markers
    (visual spacing preserved, markers pair):
      (a) closer `**content␣**` -> `**content**␣`  (S15-31/44, S16-5, S13-4)
      (b) opener `**␣content**` -> `␣**content**`  (S13-24, one corpus doc's indents)
      (c) nbsp-only bold `**␣+**` -> `␣`           (one corpus doc)
      (d) nbsp-only italic `*␣+*` -> `␣`           (WL-D9, S3-3/S8-6)
    (c)/(d) carry an opener-parity guard so adjacent spans (`**a**␣**b**`) are
    never merged. Runs BEFORE wrap_pseudo_callouts: after (d) the freed
    `\\# comment` hash re-italicizes in the normal wrap pass (register's
    're-scan' requirement is automatic). Same-line paired only; fences and
    inline code skipped."""
    def fn(seg):
        lines = seg.split("\n")
        for i, ln in enumerate(lines):
            m = re.search(r"\*\*(\xa0+)\*\*", ln)               # (c)
            if m and _star_run_parity(ln, m.start(), True):
                ln = ln[:m.start()] + m.group(1) + ln[m.end():]
            m = re.search(r"(?<!\*)\*(\xa0+)\*(?!\*)", ln)      # (d)
            if m and _star_run_parity(ln, m.start(), False):
                ln = ln[:m.start()] + m.group(1) + ln[m.end():]
            # (b) BEFORE (a): after (a) moves a nbsp run past its closer, a
            # later `**` pair on the same line would let (b) re-match and undo
            # the move (one corpus doc's `**1.a)\xa0**$…$**` lines). The moved
            # run may
            # contain plain spaces interleaved with the nbsp (a corpus doc's
            # `**\xa0{17} …**` — content must start at the first non-space).
            # Parity guards: the matched `**` must OPEN a span (even number of
            # `**` runs precede it) — otherwise it is a closer of a valid span
            # (adjacent spans / (a)-output) and must not be touched.
            def b_repl(m):
                if not _star_run_parity(ln, m.start(), True):
                    return m.group(0)
                return m.group(1) + "**" + m.group(2) + "**"
            ln = re.sub(r"\*\*((?=[ \t\xa0]*\xa0)[ \t\xa0]+)([^\s\xa0*][^*\n]*?)\*\*",
                        b_repl, ln)                             # (b)

            def a_repl(m):
                if not _star_run_parity(ln, m.start(), True):
                    return m.group(0)
                return "**" + m.group(1) + "**" + m.group(2)
            ln = re.sub(r"(?<!\w)\*\*([^*\n]*[^\s\xa0*])(\xa0+)\*\*",
                        a_repl, ln)                             # (a)

            # Y3 minor: single-`*` closer hug — an NBSP
            # run before the closing `*` breaks right-flanking, the whole span
            # renders literal (`*R *`); same move as (a).
            def a1_repl(m):
                if not _star_run_parity(ln, m.start(), False):
                    return m.group(0)
                return "*" + m.group(1) + "*" + m.group(2)
            ln = re.sub(r"(?<![\w*])\*([^*\n]*[^\s\xa0*])(\xa0+)\*(?!\*)",
                        a1_repl, ln)                            # closer hug
            lines[i] = ln
        return "\n".join(lines)
    return _apply_outside_code(md, fn)


def fix_punct_emphasis(md):
    """WL-D5(e) (S15-9/S16-19/S16-25 + literal `word**:**` labels): a
    punctuation-only emphasis pair `word*.*`/`word**)**`/`word**:**` — the
    opening marker hugs a word char and is followed by punctuation, so it is
    NOT left-flanking and cannot open: both markers render literally. Drop the
    markers, keep the punctuation. Parity guard: an odd number of `*`-runs
    before the match means the first marker CLOSES a real span
    (`**result_set**.**fetchmany**` = two valid bolds) — left alone. Math and
    inline code protected."""
    def fn(seg):
        lines = seg.split("\n")
        for i, ln in enumerate(lines):
            mask = _span_mask(ln, (r"\$[^$\n]*\$", r"`[^`\n]*`"))

            def repl(m):
                if mask[m.start()] or not _star_run_parity(ln, m.start(),
                                                           m.group(1) == "**"):
                    return m.group(0)
                return m.group(2)
            lines[i] = re.sub(r"(?<=\w)(\*{1,2})([.,;:!?)]+)\1(?!\*)", repl, ln)
        return "\n".join(lines)
    return _apply_outside_code(md, fn)


def fix_stray_bold_in_links(md):
    """WL-D8(b) (S2-4): a Word run boundary mid-word leaves a stray `**`
    INSIDE a link label (`[*see entries comput**ations*](#x)`) — flanking-
    invalid, it renders literally and breaks the label's italic pairing.
    Strip `**` flanked by word chars inside link text only (outside link text
    the same shape is valid adjacent-span bolding — corpus scan: `**N**on-
    linear`, `callbacks**RichProgressBar**()`)."""
    def repl(m):
        return "[" + re.sub(r"(?<=\w)\*\*(?=\w)", "", m.group(1)) + "](" + m.group(2) + ")"

    def fn(seg):
        return re.sub(r"\[([^\[\]\n]*)\]\(([^)\n]*)\)", repl, seg)
    return _apply_outside_code(md, fn)


def fix_emphasis_marker_move(md):
    """WL-D8(c) (S7-4/S16-13): `word*, more…word*` / `word*. (…word*)` — the
    first `*` hugs a word char and a punctuation, so it cannot open (not
    left-flanking) and no span is open for it to close: both markers render
    literally. Move the marker after the punctuation+space (`word, *more…*`),
    which restores the intended italic span. Guards (tightened after corpus
    audit — a plain parity count misfires on `(*x*)` / `***` shapes): the
    marker must be the FIRST star on the line (nothing can be open before it)
    and a later star (the intended closer) must exist. Math and code protected."""
    def fn(seg):
        lines = seg.split("\n")
        for i, ln in enumerate(lines):
            mask = _span_mask(ln, (r"\$[^$\n]*\$", r"`[^`\n]*`"))

            def repl(m):
                if mask[m.start()] or "*" in ln[:m.start()]:
                    return m.group(0)
                if not re.search(r"(?<!\\)\*", ln[m.end():]):
                    return m.group(0)
                return m.group(1) + m.group(2) + "*"
            lines[i] = re.sub(r"(?<=\w)\*([.,;:!?)])([ \t])", repl, ln)
        return "\n".join(lines)
    return _apply_outside_code(md, fn)


def fix_space_punct(md):
    """WL-D11 (S4-5): stray space before sentence punctuation — collapse
    `␣.` when the period ends a clause right after a math/link/bracket close
    (`}$ .`, `](#x) .`, `\\] .`).
    Y3 minor: the EOL `␣:` sub-rule was REMOVED —
    it fired on French-typography paragraph-final colons
    where the space before `:` is REQUIRED; the German/English
    strays it fixed (2 sites) are
    author-literal and render harmlessly. The `␣.` sub-rule is unaffected
    (61 sites).
    DEVIATION (documented): the worklist's general `\\s+([.;:)\\]])` rule also
    fires on author-intended docstring/code-as-prose spacing (`N : int`,
    `for (int w : x)`, `enqueue() )`, `pip install -e .`) — a corpus scan
    shows those dominate the general class, so word-preceded `␣.`, all `␣)`
    and mid-line `␣:` shapes are NOT collapsed. Fences/callout/pipe/heading
    lines and math/code/link-dest spans skipped."""
    def fn(seg):
        lines = seg.split("\n")
        for i, ln in enumerate(lines):
            s = ln.lstrip()
            if not s or s.startswith(("#", ">", "|")):
                continue
            mask = _span_mask(ln, (r"\$[^$\n]*\$", r"`[^`\n]*`", r"\]\([^)\n]*\)"))

            def drop(m):
                return "" if not mask[m.start()] else m.group(0)
            ln = re.sub(r"(?<=[$)\]])[ \t]+(?=\.([ \t]|$))", drop, ln)
            lines[i] = ln
        return "\n".join(lines)
    return _apply_outside_code(md, fn)


def fix_math_glue(md):
    r"""WL-D1 (F-M5 extension, ~390 sites, the most-repeated register class):
    insert a plain space where a WORD CHARACTER abuts an inline-math delimiter
    — opener side (`MaxTerms$=` -> `MaxTerms $=`), closer side (`}}$In least`
    -> `}}$ In least`, `term$\ll 1$` -> `term $\ll 1$`). Conservative per
    orchestrator ruling: word chars only (punctuation glue `s.t.$`/`Then,$`
    left), `\\$` escapes skipped, pipe-table rows skipped, display blocks
    (lone `$$` lines + their content) skipped, inline code / embeds / link
    destinations protected. Closer-side guard: intentional plurals/ordinals
    (`$k$th`, `$\\lambda$s`, `$j$th` — S15-14/S16-32 rulings) are NOT split.
    Callout content lines included (S12-20) — runs BEFORE wrap_pseudo_callouts
    so pseudo lines are seen unprefixed. `$` multiset unchanged (spaces only)."""
    lines = md.split("\n")
    out, in_fence, in_disp = [], False, False
    for ln in lines:
        if ln.lstrip().startswith("```"):
            in_fence = not in_fence
            out.append(ln); continue
        if in_fence or not ln.strip() or ln.lstrip().startswith("|"):
            out.append(ln); continue
        if re.fullmatch(r"[ \t]*(?:>[ \t]*)*\$\$[ \t]*", ln):
            in_disp = not in_disp
            out.append(ln); continue
        if in_disp:
            out.append(ln); continue
        mask = _span_mask(ln, (r"`[^`\n]*`", r"\[\[[^\]\n]*\]\]", r"\]\([^)\n]*\)"))
        res, i, n, in_math = [], 0, len(ln), False
        while i < n:
            c = ln[i]
            if c == "\\" and i + 1 < n:
                res.append(ln[i:i + 2]); i += 2; continue
            if c == "$" and not mask[i]:
                if not in_math and i + 1 < n and ln[i + 1] == "$":
                    res.append("$$"); i += 2; continue   # same-line $$ pair
                if not in_math:
                    if res and re.match(r"\w", res[-1]):
                        res.append(" ")
                    in_math = True
                else:
                    in_math = False
                    nxt = ln[i + 1:]
                    if nxt and re.match(r"\w", nxt[0]) and not _D1_GUARD.match(nxt):
                        res.append("$ ")
                        i += 1
                        continue
            res.append(c); i += 1
        out.append("".join(res))
    return "\n".join(out)


def escape_hashtag_chips(md):
    """WL-D12 (S7-3): an author-literal `#word` preceded by whitespace renders
    as a clickable Obsidian tag chip (and the `#comment` tails of code-as-prose
    lines) — escape to `\\#` (renders
    the literal hash). Conservative: whitespace-preceded or line-initial
    (W-B9; Obsidian does not capture `(#yolo)` — S7-3), first char
    letter/underscore (all-digit runs are not chips), never inside code/math/
    embed/link spans, never on heading/pipe/callout lines (callout comment
    hashes are F-D1's domain — italicized `*# …*` — and it runs before this
    pass)."""
    lines = md.split("\n")
    out, in_fence = [], False
    for ln in lines:
        if ln.lstrip().startswith("```"):
            in_fence = not in_fence
            out.append(ln); continue
        s = ln.lstrip()
        # W-B9: the heading guard skipped EVERY line-initial `#`
        # — a line-initial author-literal chip (`#include can be used…`) never
        # got escaped. Narrow to a real ATX heading: 1-6 `#` + space/EOL.
        if in_fence or not s or s.startswith((">", "|")) \
                or re.match(r"#{1,6}([ \t]|$)", s):
            out.append(ln); continue
        mask = _span_mask(ln, (r"\$[^$\n]*\$", r"`[^`\n]*`",
                               r"\[[^\]\n]*\]\([^)\n]*\)", r"\[\[[^\]\n]*\]\]"))
        res, i, n = [], 0, len(ln)
        while i < n:
            # W-B9: allow i == 0 as a chip boundary (line-initial `#word`).
            if (ln[i] == "#" and (i == 0 or ln[i - 1] in " \t") and i + 1 < n
                    and not mask[i] and (ln[i + 1].isalpha() or ln[i + 1] == "_")):
                res.append("\\#"); i += 1; continue
            res.append(ln[i]); i += 1
        out.append("".join(res))
    return "\n".join(out)


# ---------------------------------------------------------------------------
# F-T1 (wave-2): pandoc grid / simple / multiline tables -> GFM pipe tables.
# User ruling: Obsidian renders ONLY pipe tables; grid (`+---+`) and simple
# (blank-line-shattered, dash-underline header) tables show as raw text.
# Runs BEFORE normalize_display_math: cell lines are joined onto ONE line, so
# a `$$x$$` pair inside a cell stays same-line and the display-math passes'
# same-line-pair guard protects it (a jam split first would shatter the row).
# Ported from the wave-2 verifier prototype (/tmp/w2v/grid2pipe.py) with
# three fixes found on the post-F-P corpus:
#   1. rowspan-hybrid borders (`|     +---+---+`, one corpus doc) are border lines,
#      not content (prototype left their dash runs inside cells).
#   2. simple-table cell slicing adjusts column boundaries that fall inside a
#      token or inside a `$...$` span (two corpus docs' overflow cells were
#      cut mid-math).
#   3. header/body lines may start with `*`/`-` emphasis (three corpus docs'
#      emphasized header/body tables were missed entirely);
#      block-start/bullet guards replace the old blanket reject list, and a
#      blank-line row break is only accepted for top-rule (multiline) tables.
# Idempotent: pipe output contains no `+`-border and no dash-separator line
# that the detectors accept. Never touches fenced code.
# ---------------------------------------------------------------------------

_TBL_SYNTAX_CHARS = re.compile(r"[+|\-=:\s]+")
_TBL_DASHRULE = re.compile(r"^\s*-{4,}\s*$")
_TBL_SEP = re.compile(r"^\s*:?-{2,}[:\- ]*:?.*$")
# F-T2 (D13): a pandoc MULTILINE rule line = one or more per-column dash runs
# (`---- ----`); _TBL_DASHRULE only matches a single full-width rule.
_TBL_FULLRULE = re.compile(r"^\s*(?:-{2,}[ \t]*)+$")
# F-T3 (D6): an inner-table border line = TWO OR MORE dash runs of >=4 (a
# single `---`/`----` line is a legitimate placeholder CELL value).
_TBL_INNER_RULE = re.compile(r"^\s*(?:-{4,}[ \t]+)+-{4,}\s*$")


def _tbl_empty_row(line):
    """D13b: a whitespace-only line that still carries content — pandoc
    writes all-empty multiline-table rows (Word cells holding only U+00A0)
    this way (one candidate doc: 5 header tables with empty body rows).
    M1 (W-B1: 7 candidate-doc sites): widened from NBSP-only to
    ANY whitespace-only line — Word empty cells also ship as plain spaces.
    A zero-length line stays a row SEPARATOR, not a row."""
    return line != "" and line.strip() == ""


def _is_tbl_border(line):
    """Grid border line: only border chars, must contain '+' and a dash/eq run.
    Covers '+---+', '+:===:+', '|    +---+---+' (rowspan hybrid); excludes
    pipe separators '|---|' (no '+') and content lines (letters)."""
    s = line.strip()
    if not s or not _TBL_SYNTAX_CHARS.fullmatch(s):
        return False
    return "+" in s and ("-" in s or "=" in s)


def _is_tbl_border_start(line):
    return _is_tbl_border(line) and line.strip().startswith("+")


def _tbl_border_cols(line):
    return [i for i, c in enumerate(line) if c == "+"]


def _tbl_seg_align(seg):
    l = seg.startswith(":")
    r = seg.endswith(":")
    if l and r:
        return "c"
    if l:
        return "l"
    if r:
        return "r"
    return ""


def _tbl_row_like(line, col1):
    """Line usable as a simple-table header/body row: non-blank, not a block
    construct, and its content starts at/after the table's first column
    (pandoc multiline-table semantics are POSITION based: a '- ' YAML line at
    col >= col1 is cell content; a following list at col < col1 ends the
    table)."""
    if not line.strip():
        return False
    if line.lstrip().startswith(("#", ">", "|", "+", "```")):
        return False
    if _TBL_DASHRULE.match(line):
        return False
    return (len(line) - len(line.lstrip())) >= col1


def _tbl_is_sep_line(line):
    """Simple-table column separator: dash runs (>=4 dashes total), no pipes."""
    if "|" in line or "+" in line:
        return False
    if not _TBL_SEP.match(line):
        return False
    return sum(len(x) for x in re.findall(r"-{2,}", line)) >= 4


def _tbl_math_spans(line):
    """(start,end) spans of inline/display math on one line (for boundary
    adjustment: a column boundary must never fall inside a math span)."""
    spans = []
    i, n = 0, len(line)
    while i < n:
        if line[i] == "\\":
            i += 2
            continue
        if line[i] == "$":
            if i + 1 < n and line[i + 1] == "$":
                j = line.find("$$", i + 2)
                if j == -1:
                    i += 2
                    continue
                spans.append((i, j + 2))
                i = j + 2
                continue
            j = i + 1
            while j < n:
                if line[j] == "\\":
                    j += 2
                    continue
                if line[j] == "$":
                    break
                j += 1
            if j < n:
                spans.append((i, j + 1))
                i = j + 1
                continue
        i += 1
    return spans


def _tbl_adjust_boundary(line, b, spans):
    """Move a simple-table column boundary right so it never cuts a token or a
    math span: inside a math span -> span end; inside a word -> next space."""
    for _ in range(6):
        moved = False
        for a, e in spans:
            if a < b < e:
                b = e
                moved = True
                break
        if moved:
            continue
        if 0 < b < len(line) and line[b] not in " \t" and line[b - 1] not in " \t":
            m = re.search(r"[ \t]", line[b:])
            b = b + m.start() if m else len(line)
            moved = True
        if not moved:
            break
    return b


def _tbl_escape(cell):
    """Pipe chars inside cell content must be escaped (GFM row integrity).
    W-B10 (M11): pipes inside `$…$`/`$$…$$` math spans are NOT escaped —
    the old NOTE was wrong: Obsidian does not un-escape `\\|` before math
    parsing, so `$\\|x\\|$` renders ‖x‖ (DoubleVerticalBar) instead of the
    author's |x| (user-confirmed abs-bar corruption). Masking math matches
    pandoc's own pipe-table writer, which leaves cell-math pipes raw (probed
    on a candidate doc). RESIDUAL RISK (spot-check): a raw `|` inside cell math can split
    a GFM row; the fallback SHIPS as fix_cell_math_pipes (Y4/M11-V1: cell-math
    pipes -> `\\vert`/`\\left\\lvert`/`\\right\\rvert`, render-identical)."""
    parts = re.split(r"(\$\$[^$\n]*\$\$|\$[^$\n]*\$)", cell)
    for k in range(0, len(parts), 2):
        parts[k] = re.sub(r"(?<!\\)\|", r"\\|", parts[k])
    return "".join(parts)


def _tbl_strip_bq(line):
    """Y3 minor: pandoc renders indented cell paragraphs (w:ind left) as
    blockquotes — a GFM pipe cell cannot hold a blockquote, the `> ` prefix
    would show as literal `>` text in Obsidian. Strip it from cell
    content lines (a literal author `>` is pandoc-escaped `\\>` — untouched)."""
    return re.sub(r"^[ \t]*(?:>[ \t]?)+", "", line)


def _tbl_join_cell(lines):
    """Join one grid cell's lines: '<br>' (multi-line cell / in-cell hard
    breaks); a single trailing '\\' (pandoc hard break) is replaced by the
    join. If any line has an odd number of unescaped '$' an inline-math span
    crosses the break -> join with SPACE instead, so the math stays one
    physical line (fix_inline_math tightens it later).
    F-T3 (D6, fixture nested_table): a nested w:tbl renders inside the cell as
    dash-rule/border text lines (GFM pipe cells cannot hold a table) — drop the
    inner border lines and join each inner row's cells (split on 2+ whitespace)
    with ' / '."""
    lines = [re.sub(r"(?<!\\)\\$", "", l) for l in lines]
    lines = [_tbl_strip_bq(l) for l in lines]          # blockquote-in-cell
    lines = [l for l in lines if l != ""]
    # D6: an inner-table border line = TWO OR MORE dash runs (per-column rule)
    # or a '+' grid border. A single `---` line is a legitimate CELL value
    # (placeholder dash) — matching it as a border lost content (real-world
    # regression probe: a candidate doc's `---` placeholder cells).
    if any(_TBL_INNER_RULE.match(l) or _is_tbl_border(l) for l in lines):
        flat = []
        for l in lines:
            if _TBL_INNER_RULE.match(l) or _is_tbl_border(l):
                continue
            cells = [c for c in re.split(r"[ \t]{2,}", l.strip()) if c]
            flat.append(" / ".join(cells) if len(cells) > 1 else l.strip())
        lines = flat
    if not lines:
        return ""
    if len(lines) == 1:
        return _tbl_escape(lines[0])

    def odd_dollars(s):
        cnt, i, n = 0, 0, len(s)
        while i < n:
            if s[i] == "\\":
                i += 2
                continue
            if s[i] == "$":
                cnt += 1
            i += 1
        return cnt % 2

    sep = " " if any(odd_dollars(l) for l in lines) else "<br>"
    return _tbl_escape(sep.join(lines))


def _tbl_emit_pipe(indent, header, aligns, rows, out):
    ncol = len(aligns)

    def row_line(cells):
        cells = (cells + [""] * ncol)[:ncol]
        return indent + "| " + " | ".join(cells) + " |"

    if header is None:
        header = rows.pop(0) if rows else [""] * ncol
    out.append(row_line(header))
    seps = [{"l": ":---", "r": "---:", "c": ":---:"}.get(a, "---") for a in aligns]
    out.append(indent + "|" + "|".join(seps) + "|")
    for r in rows:
        out.append(row_line(r))


def _tbl_convert_grid(block, indent):
    """One grid table (lines incl. borders) -> pipe lines. Each group of lines
    between two border lines is ONE row; multi-line cells join '<br>'.
    Canonical columns = the border with the most '+' (finest split); coarser
    row-groups (merged cells) map each segment to the canonical column
    containing its midpoint -> rowspan/colspan flattened with empty cells."""
    groups = []            # (cols, [lines])
    cur, cur_cols = [], None
    aligns = None
    header_end = 0
    all_cols = []
    for ln in block:
        if _is_tbl_border(ln):
            cols = _tbl_border_cols(ln)
            all_cols.append(cols)
            if cur:
                groups.append((cur_cols, cur))
                cur = []
            if aligns is None and "=" in ln:
                segs = [ln[a + 1:b] for a, b in zip(cols, cols[1:])]
                aligns = [_tbl_seg_align(s) for s in segs]
                header_end = len(groups)
            cur_cols = cols
            continue
        cur.append(ln)
    if cur:
        groups.append((cur_cols, cur))
    if not groups or not all_cols:
        return None
    canon = max(all_cols, key=len)
    ncols = len(canon) - 1
    if ncols < 1:
        return None
    if aligns is None:
        aligns = [""] * ncols
        header_end = min(1, len(groups))
    if len(aligns) < ncols:
        aligns = aligns + [""] * ncols
    else:
        aligns = aligns[:ncols]

    def canon_col_for(start, end):
        mid = (start + end) // 2
        for k in range(ncols):
            if canon[k] <= mid <= canon[k + 1]:
                return k
        return ncols - 1

    def group_to_row(cols, grp_lines):
        per = [[] for _ in range(ncols)]
        for ln in grp_lines:
            bars = [i for i, c in enumerate(ln) if c == "|" and (i == 0 or ln[i - 1] != "\\")]
            # split on the line's own bars when they match its border, or are a
            # SUBSET of it (merged-cell row: fewer bars than the group border
            # has columns) — slicing by the full border would cut the merged
            # content mid-token (a corpus doc's `def __init__(... Optional[float]...)`
            # case)
            use_border = len(bars) >= 2 and (
                len(bars) == len(cols) or set(bars) <= set(cols))
            src = bars if use_border else cols
            for k in range(len(src) - 1):
                a = src[k] + 1
                b = src[k + 1] if k + 1 < len(src) else len(ln)
                seg = ln[a:b].strip()
                if k == len(src) - 2 and not use_border:
                    seg = re.sub(r"(?<!\\)\|\s*$", "", seg).strip()
                if not seg:
                    continue
                per[canon_col_for(src[k], src[k + 1] if k + 1 < len(src) else len(ln))].append(seg)
        return [_tbl_join_cell(p) for p in per]

    header = None
    if header_end > 0:
        hcols = groups[0][0]
        hlines = [r for _, g in groups[:header_end] for r in g]
        header = group_to_row(hcols, hlines)
    body = [group_to_row(c, g) for c, g in groups[header_end:]]
    out = []
    _tbl_emit_pipe(indent, header, aligns, body, out)
    return out


def _tbl_sep_runs(line):
    runs = []
    for m in re.finditer(r":?-+:?", line):
        if len(m.group(0).strip(":")) >= 2:
            runs.append((m.start(), m.end()))
    return runs


def _tbl_convert_simple(block, indent, multiline):
    """Simple/multiline table: header line + dash separator + body rows
    (blank-line separated when multiline). Column ranges from the separator's
    dash runs; boundaries adjusted so no token/math span is ever cut; the last
    column extends to end of line."""
    si = next(i for i, ln in enumerate(block) if _tbl_is_sep_line(ln))
    runs = _tbl_sep_runs(block[si])
    if not runs:
        return None
    aligns = [_tbl_seg_align(block[si][a:b]) for a, b in runs]

    def cells_of(line):
        # Primary: split on runs of 2+ blanks. pandoc CENTERS header cells
        # relative to the separator columns (one corpus doc's correlation
        # table:
        # header cell 2 starts left of its column boundary), so fixed ranges
        # cut math; inter-cell gaps are the reliable signal when the cell
        # count matches the column count exactly.
        stripped = line.strip()
        if stripped:
            cells = re.split(r"[ \t]{2,}", stripped)
            if len(cells) == len(runs):
                return [c.strip() for c in cells]
        # Fallback: separator ranges with boundaries adjusted so no token or
        # math span is ever cut.
        starts = [a for a, b in runs[1:]]
        bounds = [runs[0][0]]
        prev = bounds[0]
        for b0 in starts:
            b = _tbl_adjust_boundary(line, b0, _tbl_math_spans(line))
            bounds.append(max(b, prev))
            prev = bounds[-1]
        bounds.append(len(line))
        return [line[bounds[k]:bounds[k + 1]].strip() for k in range(len(runs))]

    header_lines = block[:si]
    body_lines = block[si + 1:]
    header = None
    if header_lines:
        # multi-line header (pandoc multiline tables): join each column's
        # lines like a grid cell
        per = [[] for _ in runs]
        for hl in header_lines:
            c = cells_of(hl)
            for k in range(min(len(c), len(runs))):
                if c[k]:
                    per[k].append(c[k])
        header = [_tbl_join_cell(p) for p in per]
    rows = []
    if multiline:
        # WL-B1 (S10-14): pandoc MULTILINE semantics — consecutive non-blank
        # lines belong to ONE row (rows are separated by blank lines / rules);
        # the old first-column-empty heuristic shattered side-by-side code
        # cells into one pipe row per physical line. Group by blank line and
        # join each column's lines via _tbl_join_cell (`<br>`, trailing `\`
        # stripped, space join when an inline `$…$` crosses the break) — the
        # same path that is already correct for grid cells.
        cur = None
        for ln in body_lines:
            if ln.strip() == "" and not _tbl_empty_row(ln):
                if cur:
                    rows.append(cur)
                    cur = None
                continue
            c = cells_of(ln)
            if cur is None:
                cur = [[] for _ in runs]
            for k in range(min(len(c), len(runs))):
                if c[k] != "":
                    cur[k].append(c[k])
        if cur:
            rows.append(cur)
        rows = [[_tbl_join_cell(p) for p in r] for r in rows]
    else:
        cur = None
        for ln in body_lines:
            if ln.strip() == "":
                if cur:
                    rows.append(cur)
                    cur = None
                continue
            c = cells_of(ln)
            if cur:
                rows.append(cur)
            cur = c
        if cur:
            rows.append(cur)
        rows = [[_tbl_escape(_tbl_strip_bq(x)) for x in r] for r in rows]
    out = []
    _tbl_emit_pipe(indent, header, aligns, rows, out)
    return out


def _tbl_empty_region_capped(lines, j, n, col1):
    """D13b gate for the generic body walk: from j, only empty rows / blanks /
    row-like content follow and the region is terminated by a dash rule (the
    table's bottom rule). A single-run bottom rule is not row-like
    (_TBL_DASHRULE guard), a multi-run one is rejected via _tbl_is_sep_line."""
    k = j
    while k < n and (_tbl_empty_row(lines[k]) or lines[k].strip() == ""
                     or (_tbl_row_like(lines[k], col1)
                         and not _tbl_is_sep_line(lines[k]))):
        k += 1
    return k < n and _TBL_FULLRULE.match(lines[k]) is not None


def drop_empty_table_rules(md):
    """Y3 minor: an empty 1×1 docx table (answer space) survives
    pandoc as two bare dash rules (top + bottom border, no content between) —
    they render as stray <hr>s. Drop a run of 2+ dash-rule lines separated
    only by blanks, with blank/EOL context around the run (so a rule under
    text is a setext underline — kept); a SINGLE rule is a legitimate
    thematic break — kept. Fence-aware. Corpus: 0 such runs (the 18 corpus
    dash rules are single long `----` breaks with content between)."""
    lines = md.split("\n")
    out, in_fence = [], False
    rule = re.compile(r"^[ \t]{0,3}-{3,}[ \t]*$")
    i, n = 0, len(lines)
    while i < n:
        ln = lines[i]
        if ln.lstrip().startswith("```"):
            in_fence = not in_fence
            out.append(ln); i += 1; continue
        if not in_fence and rule.match(ln) and (not out or out[-1].strip() == ""):
            j, rules = i, 0
            while j < n and (rule.match(lines[j]) or lines[j].strip() == ""):
                if rule.match(lines[j]):
                    rules += 1
                j += 1
            if rules >= 2:
                # blank-led run of 2+ rules = empty-table border pair; the run
                # may be followed directly by text (only the LEADING blank is
                # the setext-safety requirement)
                i = j
                while i < n and lines[i].strip() == "":
                    i += 1
                if out and out[-1].strip() != "":
                    out.append("")
                continue
        out.append(ln); i += 1
    return "\n".join(out)


def tables_to_pipe(md):
    """Convert every grid/simple/multiline table outside fenced code to a
    GFM pipe table (F-T1)."""
    lines = md.split("\n")
    out = []
    i, n = 0, len(lines)
    in_fence = False
    while i < n:
        ln = lines[i]
        if ln.lstrip().startswith("```"):
            in_fence = not in_fence
            out.append(ln)
            i += 1
            continue
        if in_fence:
            out.append(ln)
            i += 1
            continue
        # ---- grid table: starts at a '+' border followed by a '| ...' row
        if _is_tbl_border_start(ln) and i + 1 < n and lines[i + 1].lstrip().startswith("|"):
            indent = ln[:len(ln) - len(ln.lstrip())]
            j = i
            block = []
            while j < n and (_is_tbl_border(lines[j]) or lines[j].lstrip().startswith("|")):
                block.append(lines[j])
                j += 1
            if block and _is_tbl_border(block[-1]):
                res = _tbl_convert_grid(block, indent)
                if res:
                    out.extend(res)
                    i = j
                    continue
            out.extend(block)
            i = j
            continue
        # ---- simple/multiline table: anchored on the dash separator line.
        # Header = contiguous row-like lines above (after an optional full
        # dash top rule); body = row-like lines below until blank/bottom rule.
        # "row-like" is POSITION based (content starts at/after the first
        # column): pandoc multiline tables may legitimately contain '- ' YAML
        # lines inside a cell (a corpus doc's config examples) — a blanket
        # bullet-reject shattered those tables.
        if _tbl_is_sep_line(ln) and i > 0:
            runs0 = _tbl_sep_runs(ln)
            col1 = runs0[0][0] if runs0 else 0
            # ---- F-T2 (D13): headerless pandoc MULTILINE table anchored on
            # its BOTTOM rule: [top rule][row][blank][row]...[blank][row]
            # [bottom rule]. The generic branch below also anchors on the
            # bottom rule, but its upward walk stops at the first blank line
            # -> the LAST body row becomes the pipe header while the top rule
            # + first rows are orphaned as text (fixture table_only; 6 real
            # tables in one candidate doc). Detect: walk up in row-blocks (the
            # inner walk must stop at a full rule — _tbl_row_like does NOT
            # reject multi-run dash rules); cross blank lines ONLY if the
            # block chain is capped by a dash rule with the SAME run count;
            # require >=1 crossed blank (else the existing header+sep shape
            # must fall through unchanged). The cap must be a TOP rule: the
            # line above it may not be row-like (a same-run-count separator
            # of an already-converted header table would otherwise re-fire).
            # D13b: a whitespace-only line carrying NBSP is an all-empty row.
            if _TBL_FULLRULE.match(ln) and (
                    _tbl_row_like(lines[i - 1], col1)
                    or _tbl_empty_row(lines[i - 1])):
                blocks_up, h, capped_at, crossed_blank = [], i - 1, -1, False
                while h >= 0:
                    cur = []
                    while h >= 0 and not _TBL_FULLRULE.match(lines[h]) \
                            and (_tbl_row_like(lines[h], col1)
                                 or _tbl_empty_row(lines[h])):
                        cur.append(lines[h])
                        h -= 1
                    if not cur:
                        break
                    blocks_up.append(cur)
                    hb = h
                    while hb >= 0 and lines[hb].strip(" \t") == "":
                        hb -= 1
                    if hb != h:
                        crossed_blank = True
                    if hb >= 0 and _TBL_FULLRULE.match(lines[hb]) \
                            and len(_tbl_sep_runs(lines[hb])) == len(runs0) \
                            and not (hb > 0 and (_tbl_row_like(lines[hb - 1], col1)
                                                 or _tbl_empty_row(lines[hb - 1]))):
                        capped_at = hb
                        break
                    if hb == h or hb < 0:
                        break
                    h = hb
                if capped_at >= 0 and crossed_blank:
                    blocks_up.reverse()
                    body0 = []
                    for b in blocks_up[1:]:
                        body0 += [""] + b
                    block0 = blocks_up[0] + [ln] + body0
                    res0 = _tbl_convert_simple(block0, " " * col1, multiline=True)
                    if res0 and len(res0) >= 2:
                        del out[-(i - capped_at):]   # retract top rule + rows
                        out.extend(res0)
                        i += 1
                        continue
            if _tbl_row_like(lines[i - 1], col1):
                h = i - 1
                hdr = []
                top_rule = False
                while h >= 0:
                    l0 = lines[h]
                    if l0.strip() == "":
                        break
                    if _TBL_DASHRULE.match(l0):    # rule ABOVE header = top rule
                        top_rule = True            # (a dash rule IS a sep line: check first)
                        break
                    if _tbl_is_sep_line(l0) or not _tbl_row_like(l0, col1):
                        break
                    hdr.append(l0)
                    h -= 1
                hdr.reverse()
                j = i + 1
                body = []
                empty_ok = None
                while j < n:
                    l2 = lines[j]
                    if l2.strip() == "":
                        if top_rule and _tbl_empty_row(l2):
                            # D13b: NBSP-only line = all-empty body row (5 real
                            # tables in one candidate doc: header + empty rows +
                            # bottom rule leaked as text). Absorb only when the
                            # remaining block region is terminated by a dash
                            # rule (the table's bottom rule) — a stray NBSP-only
                            # line after a real paragraph must not become a row.
                            if empty_ok is None:
                                empty_ok = _tbl_empty_region_capped(lines, j, n, col1)
                            if not empty_ok:
                                break
                            body.append(l2)
                            j += 1
                            continue
                        k = j + 1
                        if (top_rule and k < n
                                and (_tbl_row_like(lines[k], col1)
                                     or _tbl_empty_row(lines[k]))
                                and not _tbl_is_sep_line(lines[k])):
                            body.append("")
                            j = k
                            continue
                        if top_rule and k < n and _TBL_DASHRULE.match(lines[k]):
                            j = k + 1          # consume bottom rule after blank
                        break
                    if _TBL_DASHRULE.match(l2):
                        j += 1                 # bottom rule directly after body
                        break
                    if not _tbl_row_like(l2, col1) or _tbl_is_sep_line(l2):
                        break
                    body.append(l2)
                    j += 1
                # a single-run separator with no body is a bottom rule, not a table
                if hdr and (len(runs0) >= 2 or body):
                    block = hdr + [ln] + body
                    indent = " " * col1   # structural indent = first column start
                    res = _tbl_convert_simple(block, indent, multiline=top_rule)
                    if res and len(res) >= 2:
                        # header (and top rule) lines were already emitted
                        # line-by-line -> retract them
                        del out[-(len(hdr) + (1 if top_rule else 0)):]
                        out.extend(res)
                        i = j
                        continue
        out.append(ln)
        i += 1
    return "\n".join(out)


def _display_dollars(seg):
    """Offsets of true display `$$` delimiters in a non-code segment.

    Inline-aware (wave-1 residual root-cause): pandoc renders two ADJACENT
    inline oMath as `$A$$B$`; the boundary `$$` is inline-close + inline-open,
    NOT a display delimiter. Naive `$$` pairing misreads it, flips display
    parity for the rest of the file and shatters the following blocks
    (the two docs that kept warning after F1)."""
    toks = []
    in_inline = False
    i, n = 0, len(seg)
    while i < n:
        c = seg[i]
        if c == "\\" and i + 1 < n:
            i += 2
            continue
        if c == "$":
            j = i
            while j < n and seg[j] == "$":
                j += 1
            L = j - i
            if in_inline:
                i += 1                   # first $ closes the inline span
                L -= 1
                in_inline = False
            while L >= 2:                # remaining pairs: display delimiters
                toks.append(i)
                i += 2
                L -= 2
            if L == 1:
                in_inline = True
                i += 1
            continue
        i += 1
    return toks


def normalize_display_math(md):
    """Fix display-math delimiter jams outside code (F1, wave-1 redesign).

    - Pass 1 splits a jammed `$$$` **orientation-aware**, driven by the global
      `$$` parity (count of display delimiters seen so far, outside code):
      parity 0 (outside a display block) => inline-close + display-open
      (`$` + `$$`, a corpus doc's 7x shape) -> `$\\n$$`;
      parity 1 (inside a display block) => display-close + inline-open
      (`$$` + `$`, the shape seen in 5 corpus docs, pandoc jamming an
      oMathPara closer with the following inline math) -> `$$\\n$`.
      A line-position heuristic cannot work: a mid-line legit open and a
      line-start destructive close coexist in one corpus doc.
    - Pass 2 splits detached `$$` jammed with prose on the same line
      (`text$$` open -> `text\\n\\n$$`, `$$text` close -> `$$\\n\\ntext`),
      pairing sequential over the whole segment. A token whose partner
      `$$` sits on the SAME line is a self-contained `$$x$$` pair (e.g. a
      grid-table cell `  $$O(1)$$   Constant`) and is SKIPPED, else the split
      shatters the row (5 corpus docs).
    - Pass 3 (F-A1, wave-2) un-jams display blocks whose delimiters are NOT
      on own lines (W2-A: `w:br` inside `m:oMathPara` makes pandoc emit
      `$$content\\n$$` / `$$\\ncontent$$` / `$$content$$`-across-lines;
      Obsidian renders such a block as raw text). For every multi-line block:
      content after the open `$$` moves to its own line, content before the
      close `$$` likewise, keeping the line's leading prefix (indent / `> `)
      so list- and blockquote-nested blocks stay nested (RV-4). If the block
      then has >= 2 content lines and the joined content has no `\\begin{`
      env, the lines are joined with ` \\\\ ` and wrapped in
      `\\begin{gathered}…\\end{gathered}` — KaTeX 0.16.25 probe (verifier):
      top-level `\\\\` alone does nothing in display mode, gathered stacks
      the rows (user ruling Q5). Blocks with an env keep internal newlines.
      Self-contained same-line pairs (table cells) are left alone; pipe-table
      rows are never split.
    """
    # Pass 1: orientation-aware triple split (outside code only)
    def split_triples(seg, state):
        out, i = [], 0
        for m in re.finditer(r"(?<!\\)(\$+)", seg):
            out.append(seg[i:m.start()])
            i = m.end()
            L = len(m.group(1))
            if L == 3:
                if state["par"] == 0:      # inline-close + display-open
                    out.append("$\n$$")
                    state["par"] = 1
                else:                      # display-close + inline-open
                    out.append("$$\n$")
                    state["par"] = 0
            else:
                if L % 2 == 0:             # display delimiters flip parity
                    state["par"] ^= (L // 2) & 1
                elif L > 3:                # pathological run: emit as-is
                    state["par"] ^= ((L - 1) // 2) & 1
                out.append(m.group(1))
        out.append(seg[i:])
        return "".join(out)

    state = {"par": 0}
    parts = re.split(r"(```.*?```|`[^`\n]*`)", md, flags=re.S)
    for k in range(0, len(parts), 2):
        parts[k] = split_triples(parts[k], state)
    md2 = "".join(parts)
    # Pass 2: line-based jam split using global $$ pairing (outside code),
    # inline-aware token scan (see _display_dollars).
    pieces = re.split(r"(```.*?```|`[^`\n]*`)", md2, flags=re.S)
    for k in range(0, len(pieces), 2):
        seg = pieces[k]
        toks = _display_dollars(seg)
        if not toks:
            continue
        n = len(toks) - (len(toks) % 2)  # ignore unpaired trailing $$
        # line index of each $$ token (for the same-line-pair guard)
        line_of, li, pos = [], 0, 0
        for t in toks:
            li += seg.count("\n", pos, t)
            pos = t
            line_of.append(li)
        lines = seg.split("\n")
        starts, off = [], 0
        for ln in lines:
            starts.append(off)
            off += len(ln) + 1
        by_line = {}
        for gidx, t in enumerate(toks):
            by_line.setdefault(line_of[gidx], []).append(gidx)
        new_lines = list(lines)
        for lno in sorted(by_line, reverse=True):
            cur = lines[lno]
            for gidx in reversed(by_line[lno]):
                if gidx >= n:
                    continue
                partner = gidx + 1 if gidx % 2 == 0 else gidx - 1
                if 0 <= partner < n and line_of[partner] == line_of[gidx]:
                    continue             # self-contained $$x$$ pair: keep
                s_ = toks[gidx] - starts[lno]
                e_ = s_ + 2
                before = cur[:s_]
                after = cur[e_:]
                if gidx % 2 == 1:  # close
                    if after.strip() != "":
                        cur = cur[:e_] + "\n\n" + after.lstrip(" \t")
                else:  # open
                    # a blockquote/list prefix alone is nesting, not jammed
                    # prose (F-A1: `> $$content` is handled by pass 3)
                    if re.sub(r"^[ \t]*(?:>[ \t]*)*", "", before).strip() != "":
                        cur = before.rstrip(" \t") + "\n\n$$" + cur[e_:]
            new_lines[lno] = cur
        pieces[k] = "\n".join(new_lines)
    # Pass 3 (F-A1): un-jam multi-line display blocks (delimiters not on own
    # lines). Operates per non-code segment, pairs processed bottom-up so
    # line insertions never shift an unprocessed pair's indices.
    for k in range(0, len(pieces), 2):
        pieces[k] = _unjam_display_segment(pieces[k])
    # Pass 4 (WL-A1): trailing hard-break `\` at a display block's end
    return _strip_display_close_hardbreak("".join(pieces))


def _strip_display_close_hardbreak(md):
    """WL-A1 (S2-3/S11-1/S14-1/2/3/S15-1): a single trailing `\\` on the LAST
    content line of a display block (the line directly before the closing lone
    `$$`) makes KaTeX throw 'Unexpected character' (probed 0.16.25) — pandoc
    emits it when a `w:br` sits at the end of the `m:oMathPara`. Strip it,
    incl. `\\right.\\` / `\\end{env}\\` shapes and F-A1-gathered blocks.
    A `\\` before an OPENING `$$` is a legitimate prose hard break (adjudicated
    S14/S15/S16) and is NOT touched; a LaTeX row break `\\\\` is kept."""
    lines = md.split("\n")
    out, in_fence = [], False
    in_disp = False
    lone = re.compile(r"[ \t]*(?:>[ \t]*)*\$\$[ \t]*$")
    for ln in lines:
        if ln.lstrip().startswith("```"):
            in_fence = not in_fence
            out.append(ln)
            continue
        if not in_fence and lone.fullmatch(ln):
            if in_disp:                       # this $$ CLOSES a block
                # bare trailing `\` only: a `\ ` control space at line end is
                # valid KaTeX (probe) and must keep its content.
                if out and re.search(r"(?<!\\)\\$", out[-1]):
                    out[-1] = out[-1][:-1]
            in_disp = not in_disp
        out.append(ln)
    return "\n".join(out)


def fix_gathered_rowbreaks(md):
    """WL-B3 (F-A1 regression, 12 register rows): a `\\\\` row break INSIDE a
    `{…}` group (or `\\text{…}`) of a gathered block is a no-op (KaTeX
    'newLineInDisplayMode' — probed 0.16.25), so the rows render on ONE line.
    Move the break outside the closing brace: `\\\\ }{` -> `} \\\\ {`,
    `\\\\ }(` -> `} \\\\ (`, `\\\\` at the end of `\\text{…}` -> after the `}`.
    Runs after normalize_display_math (incl. the WL-A1 pass) so joined lines
    are final; only gathered-block lines are touched (all corpus sites are)."""
    def fn(seg):
        if "\\begin{gathered}" not in seg:
            return seg
        lines = seg.split("\n")
        for i, ln in enumerate(lines):
            if "\\begin{gathered}" not in ln:
                continue
            # `\\ }` = row break trapped inside the closing group -> move it
            # after the brace (`} \\ `). Covers `\\ }{`, `\\ }(`, `\\ }\boxed`,
            # `\\ } \end{gathered}` and the `\\text{… \\ }` shape uniformly.
            ln = re.sub(r"\\\\ \}", r"} \\\\", ln)
            lines[i] = ln
        return "\n".join(lines)
    return _apply_outside_code(md, fn)


# ---------------------------------------------------------------------------
# R4-2 (WL-E8): $$x$$ inside pipe-table cells -> $x$
# ---------------------------------------------------------------------------

_R42_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)*\|?\s*$")


def _r42_code_spans(line):
    """(start,end) spans of inline code in one line: a run of k backticks
    closes at the next run of EXACTLY k backticks (CommonMark)."""
    spans, i, n = [], 0, len(line)
    while i < n:
        if line[i] != "`":
            i += 1
            continue
        j = i
        while j < n and line[j] == "`":
            j += 1
        k = j - i
        close = -1
        p = j
        while p < n:
            if line[p] != "`":
                p += 1
                continue
            q = p
            while q < n and line[q] == "`":
                q += 1
            if q - p == k:              # exactly-k run closes the span
                close = p
                break
            p = q
        if close == -1:
            i = j                       # unclosed run: not code
            continue
        spans.append((i, close + k))
        i = close + k
    return spans


def _r42_display_tokens(line):
    """Offsets of display `$$` delimiters in one line, inline-aware (same
    semantics as _display_dollars, line-local): a `$$` closing or reopening an
    inline `$…$` span is an adjacent-inline boundary, not a display delimiter.
    Returns (token list, inline-open-at-EOL flag)."""
    toks, in_inline, i, n = [], False, 0, len(line)
    while i < n:
        c = line[i]
        if c == "\\":
            i += 2
            continue
        if c == "$":
            j = i
            while j < n and line[j] == "$":
                j += 1
            L = j - i
            if in_inline:
                i += 1                    # first $ closes the inline span
                L -= 1
                in_inline = False
            while L >= 2:                 # remaining pairs: display delimiters
                toks.append(i)
                i += 2
                L -= 2
            if L == 1:
                in_inline = True
                i += 1
            continue
        i += 1
    return toks, in_inline


def _r42_convert_row(line, stats):
    """One pipe-table row: same-line `$$…$$` pairs -> `$…$` (content verbatim;
    `$ x $` padding is tightened later by fix_inline_math). Conservative skips
    keep the row verbatim and count it in stats."""
    scan = line
    for a, b in _r42_code_spans(line):   # `$$`/`$` inside inline code is inert
        scan = scan[:a] + " " * (b - a) + scan[b:]
    toks, open_inline = _r42_display_tokens(scan)
    if not toks:
        return line
    if open_inline or len(toks) % 2:
        stats["skipped_rows"] += 1        # unbalanced $ / $$ on a row: leave
        return line
    out, nconv = line, 0
    for a, b in reversed(list(zip(toks[0::2], toks[1::2]))):
        content = out[a + 2:b]
        if ("$" in content or "\\\\" in content
                or "\\begin{gathered}" in content):
            # display-only construct: inline $…$ cannot stack it -> keep $$
            stats["kept_display_only"] += 1
            continue
        out = out[:a] + "$" + content + "$" + out[b + 2:]
        nconv += 1
    if nconv:
        stats["converted"] += nconv
        stats["rows"] += 1
    return out


def fix_cell_display_math(md, stats=None):
    """R4-2 (WL-E8, user-confirmed 2026-11-03: 'Some tables/
    Matrices don't render properly'): Obsidian renders a table cell as a
    single-line INLINE context — a same-line `$$x$$` pair inside a pipe-table
    cell shows as raw text, not math. Convert every same-line `$$…$$` pair in
    a valid pipe-table row (header + separator + body lines, ``` fences
    skipped) to inline `$…$`; the content is moved verbatim (padding `$ x $`
    is then tightened by the existing fix_inline_math pass, so no duplicate
    rule). Guards (corpus probe 2026-11-03: 301 pairs / 105 rows / 12 docs,
    all clean): a row with an unbalanced `$`/`$$`, a `$$` inside inline code,
    or a pair whose content holds a display-only construct (`\\\\` row break
    or `\\begin{gathered}`) is left verbatim and counted in `stats`.
    Column counts never change (only `$$`->`$` at delimiter positions).
    Idempotent: converted rows hold no `$$` anymore."""
    if stats is None:
        stats = {}
    for k in ("converted", "rows", "kept_display_only", "skipped_rows"):
        stats.setdefault(k, 0)
    lines = md.split("\n")
    in_fence = False
    i, n = 0, len(lines)
    while i < n:
        ln = lines[i]
        if ln.lstrip().startswith("```"):
            in_fence = not in_fence
            i += 1
            continue
        if (not in_fence and ln.lstrip().startswith("|") and i + 1 < n
                and "|" in lines[i + 1] and _R42_SEP.match(lines[i + 1])):
            lines[i] = _r42_convert_row(ln, stats)
            j = i + 2
            while j < n and lines[j].lstrip().startswith("|"):
                lines[j] = _r42_convert_row(lines[j], stats)
                j += 1
            i = j
            continue
        i += 1
    return "\n".join(lines)


def fix_cell_math_pipes(md, stats=None):
    """M11/V-1 follow-up (Y4; W-B10 residual, YBatch-verify F-1): a raw `|`
    inside a pipe-table cell's math can SPLIT the GFM row — Obsidian's table
    splitter's math-awareness is unverified and pandoc -f gfm already rejects
    a candidate doc's row (its `$…\\ | =$` trailing-space span is not math to
    the pandoc tokenizer, so the raw pipes act as cell separators; the row parsed
    pre-Y3 only because the old `\\|` escape kept pipes out of the splitter —
    that escape corrupted KaTeX rendering and was correctly reverted by W-B10).
    Ship the documented fallback: rewrite pipes inside `$…$` spans of valid
    pipe-table rows to pipe-free KaTeX-valid equivalents — bare `|` -> `\\vert`,
    `\\left|` -> `\\left\\lvert`, `\\right|` -> `\\right\\rvert`. KaTeX 0.16.25
    dukpy probe: all three render BYTE-IDENTICAL HTML to the originals (only
    the MathML source annotation differs; `\\vert` keeps the mord class, the
    `\\left\\lvert` pair keeps delimcenter auto-sizing) — zero visual delta.
    Row walk + inline-code masking reuse the R4-2 machinery; a row whose
    unescaped-`$` count is ODD is skipped (pairing would cross a real cell
    boundary — the false span could eat a column separator). Runs right after
    fix_cell_display_math so R4-2-converted `$x$` cells are covered.
    Corpus: 4 spans / 2 lines in one doc (`$O(|E| + |V|)$` family);
    candidates: 1 row. Idempotent: converted spans hold no raw `|`."""
    if stats is None:
        stats = {}
    for k in ("converted", "skipped_rows"):
        stats.setdefault(k, 0)

    def fix_row(line):
        scan = line
        for a, b in _r42_code_spans(line):        # `$` inside inline code is inert
            scan = scan[:a] + " " * (b - a) + scan[b:]
        dollars = [i for i, c in enumerate(scan)
                   if c == "$" and (i == 0 or scan[i - 1] != "\\")]
        if len(dollars) % 2:
            stats["skipped_rows"] += 1
            return line
        out = line
        for a, b in reversed(list(zip(dollars[0::2], dollars[1::2]))):
            span = out[a + 1:b]
            if not re.search(r"(?<!\\)\|", span):
                continue
            new = (span.replace("\\left|", r"\left\lvert")
                       .replace("\\right|", r"\right\rvert"))
            new = re.sub(r"(?<!\\)\|", r"\\vert", new)
            # a letter directly after the inserted command would extend it into
            # an undefined control sequence (`|E|` -> `\vertE` KaTeX throw) —
            # terminate with a space (math-mode-irrelevant, probe-rendered-OK).
            new = re.sub(r"\\(lvert|rvert|vert)(?=[A-Za-z0-9])", r"\\\1 ", new)
            out = out[:a + 1] + new + out[b:]
            stats["converted"] += 1
        return out

    lines = md.split("\n")
    in_fence = False
    i, n = 0, len(lines)
    while i < n:
        ln = lines[i]
        if ln.lstrip().startswith("```"):
            in_fence = not in_fence
            i += 1
            continue
        if (not in_fence and ln.lstrip().startswith("|") and i + 1 < n
                and "|" in lines[i + 1] and _R42_SEP.match(lines[i + 1])):
            lines[i] = fix_row(ln)
            j = i + 2
            while j < n and lines[j].lstrip().startswith("|"):
                lines[j] = fix_row(lines[j])
                j += 1
            i = j
            continue
        i += 1
    return "\n".join(lines)


def _unjam_display_segment(seg):
    toks = _display_dollars(seg)
    n = len(toks) - (len(toks) % 2)      # ignore unpaired trailing $$
    if n < 2:
        return seg
    lines = seg.split("\n")
    starts, off = [], 0
    for ln in lines:
        starts.append(off)
        off += len(ln) + 1

    def line_of_pos(p):
        lo, hi = 0, len(starts) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if starts[mid] <= p:
                lo = mid
            else:
                hi = mid - 1
        return lo

    def prefix_of(line):
        return re.match(r"[ \t]*(?:>[ \t]*)*", line).group(0)

    touched = set()
    for g in range(n // 2 - 1, -1, -1):
        o, c = toks[2 * g], toks[2 * g + 1]
        lo, lc = line_of_pos(o), line_of_pos(c)
        if lo == lc:
            continue                     # self-contained $$x$$ pair (table cell)
        if lo in touched or lc in touched:
            continue                     # line already rewritten by another pair
        if lines[lo].lstrip().startswith("|") or lines[lc].lstrip().startswith("|"):
            continue                     # pipe-table row: never shatter
        pre_o = prefix_of(lines[lo])
        pre_c = prefix_of(lines[lc])
        # a blockquote prefix survives on whichever delimiter line kept it
        # (pass 2 may have moved a `> text$$` open `$$` to column 0)
        prefix = pre_o if ">" in pre_o else (pre_c if ">" in pre_c else pre_o)
        # (b) close jam: content before the closing $$ moves off its line
        col_c = c - starts[lc]
        before = lines[lc][:col_c]
        body_b = re.sub(r"^[ \t]*(?:>[ \t]*)*", "", before).strip()
        if body_b:
            lines[lc] = before.rstrip(" \t")
            lines.insert(lc + 1, (prefix_of(lines[lc]) or prefix) + "$$")
            lc += 1
            touched.add(lc)
        else:
            lines[lc] = prefix + "$$"    # delimiter-only line: normalize prefix
            touched.add(lc)
        # (a) open jam: content after the opening $$ moves off its line
        col_o = o - starts[lo]
        after = lines[lo][col_o + 2:]
        if after.strip():
            lines[lo] = prefix + "$$"
            lines.insert(lo + 1, prefix + after.strip())
            lc += 1
            touched.add(lo)
            touched.add(lo + 1)
        else:
            lines[lo] = prefix + "$$"
            touched.add(lo)
        # (c) stacked content: >=2 content lines without a \begin{env}
        idx = []
        for i in range(lo + 1, lc):
            b = re.sub(r"^[ \t]*(?:>[ \t]*)*", "", lines[i]).strip() if ">" in prefix else lines[i].strip()
            if b:
                idx.append(b)
        parts = [re.sub(r"\\+\s*$", "", b) for b in idx]
        parts = [p for p in parts if p]
        if len(parts) >= 2:
            joined = " ".join(parts)
            if not re.search(r"(?<!\\)\\begin\{", joined):
                lines[lo + 1:lc] = [prefix + "\\begin{gathered} "
                                    + " \\\\ ".join(parts)
                                    + " \\end{gathered}"]
    return "\n".join(lines)


def _split_outside_code_and_display(md):
    """Split into (is_code_or_display, text) chunks.

    Code (fenced/inline) and display-math `$$...$$` chunks are marked True
    (skip); everything else False (apply fix). Display pairing is inline-
    aware (C3/W-B3: naive sequential `$$` pairing misreads an
    adjacent-inline `$A$$B$` boundary, flips parity and exposes real display
    blocks to the text-context rules — fix_sub_sup corrupted a corpus doc);
    an unpaired trailing `$$` leaves the rest as non-display."""
    code_pat = re.compile(r"```.*?```|`[^`\n]*`", re.S)
    out, last = [], 0
    for m in code_pat.finditer(md):
        if m.start() > last:
            out.extend(_display_chunks(md[last:m.start()]))
        out.append((True, m.group(0)))
        last = m.end()
    if last < len(md):
        out.extend(_display_chunks(md[last:]))
    return out


def _display_chunks(seg):
    """C3: display pairing using the inline-aware _display_dollars scan
    (wave-1 F1 mechanism) — an adjacent-inline `$A$$B$` boundary is NOT a
    display delimiter; naive `$$` pairing flipped parity and exposed real
    display blocks to the text-context rules (fix_sub_sup corruption)."""
    toks = _display_dollars(seg)
    if not toks:
        return [(False, seg)] if seg else []
    out, last = [], 0
    for a, b in zip(toks[0::2], toks[1::2]):
        if a > last:
            out.append((False, seg[last:a]))
        out.append((True, seg[a:b + 2]))
        last = b + 2
    if last < len(seg):
        out.append((False, seg[last:]))
    return out


def remove_empty_delims_across_lines(md):
    """Delete empty markers split across a single line break.

    Word `<w:br/>` inside an empty bold/strike/highlight run makes Pandoc emit
    `**\\` + newline + `**` (etc.); the same-line `remove_empty_delims` never
    fires. Remove `**\\n**`, `~~\\n~~`, `==\\n==`, `*\\n*` (markers adjacent
    with only whitespace/newline between), keeping the line break so
    `$a$**\\n**$b$` stays two inlines (`$a$\\n$b$`) instead of jamming to
    `$$`. Only strip when the first marker OPENS a span: if an odd number of
    the same delimiter precedes it on its line, that marker CLOSES a span and
    the pair is two adjacent spans (`**Parameters:**\\` + `**x:**`) which must
    NOT be merged (two corpus docs). `**foo\\nbar**` (non-empty) always survives.
    Skips code and display math; inline math is single-line after collapsing
    so it cannot match."""
    def _count(delim, text):
        if delim == "*":
            return len(re.findall(r"(?<!\*)\*(?!\*)", text))
        return text.count(delim)

    def fn(seg):
        def strip_pair(text, delim, pat):
            def repl(m):
                line_start = text.rfind("\n", 0, m.start()) + 1
                before = text[line_start:m.start()]
                if _count(delim, before) % 2:
                    return m.group(0)      # first marker is a closer: keep both
                if before and not before[-1].isspace():
                    return m.group(0)      # marker glued to a word: not a lone
                                           # empty-span opener (keeps `***a:**
                                           # b*\` + `  *c*` italic pairs)
                return "\n"
            return re.sub(pat, repl, text)

        seg = strip_pair(seg, "**", r"\*\*[ \t]*\\?[ \t]*\n[ \t]*\*\*")
        seg = strip_pair(seg, "~~", r"~~[ \t]*\\?[ \t]*\n[ \t]*~~")
        seg = strip_pair(seg, HL, HLE + r"[ \t]*\\?[ \t]*\n[ \t]*" + HLE)
        seg = strip_pair(seg, "*", r"(?<!\*)\*[ \t]*\\?[ \t]*\n[ \t]*\*(?!\*)")
        return seg
    chunks = _split_outside_code_and_display(md)
    return "".join(t if is_skip else fn(t) for is_skip, t in chunks)


def reattach_images(md):
    """Reattach images split from heading/list text by fix_images' newline.

    - `### ![[img]]` + `Text` -> `### ![[img]] Text`
    - `- ![[img]]` + `Text` -> `- ![[img]] Text`
    Plain `![[img]]` + paragraph blocks are left alone (matches the verified
    test-doc pattern for floating figures). Skips fenced code.
    F-E1 (W2-E): a heading paragraph carrying MULTIPLE drawings
    gets one embed per line from fix_images; loop over consecutive embed-only
    lines (they belong to the same heading — a separate figure paragraph is
    blank-line separated) and then reattach the trailing text, so the heading
    is not demoted to body text.
    R4-4: bullet branch accepts `[-*]` — `separate_merged_lists` flips the
    second of two merging lists to `*` markers, and those embed-only items
    must reattach exactly as `-` items did (7 corpus sites in 3 docs)."""
    lines = md.split("\n")
    out, in_fence = [], False
    i = 0
    embed_only = re.compile(r"^\s*!\[\[.*\]\]\s*$")
    while i < len(lines):
        ln = lines[i]
        if ln.lstrip().startswith("```"):
            in_fence = not in_fence
            out.append(ln); i += 1; continue
        if not in_fence:
            m_h = re.match(r"^(#{1,6}\s+)!\[\[.*\]\]\s*$", ln)
            m_b = re.match(r"^(\s*[-*]\s+)!\[\[.*\]\]\s*$", ln)
            if m_h or m_b:
                merged = ln.rstrip()
                j = i + 1
                while j < len(lines) and embed_only.match(lines[j]):
                    merged += " " + lines[j].strip()
                    j += 1
                if j < len(lines):
                    nxt = lines[j]
                    if nxt.strip() != "" and not nxt.lstrip().startswith("```") \
                       and not embed_only.match(nxt.strip()):
                        merged += " " + nxt.strip()
                        j += 1
                out.append(merged)
                i = j
                continue
        out.append(ln); i += 1
    return "\n".join(out)


def _slugify_heading_text(s):
    """Pandoc/GFM-style auto-identifier: lowercase, keep unicode alnum +
    '-'/'_'/space, spaces -> '-', collapse '-' (matches verified pipeline
    slugs, incl. umlauts like ahnlichkeit-similarity)."""
    t = s.replace(HL, "").lower()   # T2: sentinel is a marker, not content
    out = []
    for ch in t:
        if ch.isalnum() or ch in ('-', '_', ' '):
            out.append(ch)
    t = ''.join(out)
    t = re.sub(r'\s+', '-', t.strip())
    t = re.sub(r'-+', '-', t)
    return t.strip('-')


def _plain_heading_text(md_heading):
    """Strip Obsidian/markdown wrappers to plain text for slug matching."""
    p = re.sub(r'!\[\[.*?\]\]', '', md_heading)          # Obsidian embeds
    p = re.sub(r'\[([^\]]*)\]\([^)]*\)', r'\1', p)       # [text](url) -> text
    p = re.sub(r'<[^>]+>', '', p)                        # <u>, html tags
    return p


_STOP_WORDS = frozenset([
    'von', 'der', 'die', 'das', 'den', 'dem', 'des', 'zur', 'zum', 'und',
    'see', 'siehe', 'the', 'a', 'an',
])


def _content_words(s):
    """Lowercase alnum words (len>=2), '_'/'-' -> space, stop words dropped.
    F-F1(a): pure-digit tokens are kept (len>=1) — Word bookmarks like
    `_Algo_2_(…)` carry meaningful digits that must not be dropped."""
    t = s.replace(HL, "").lower().replace('_', ' ').replace('-', ' ')  # T2
    words = []
    for w in re.findall(r'[^\W_]+', t, flags=re.UNICODE):
        # re.findall [^\W_] = unicode alnum runs (keeps umlauts, drops '_' )
        if len(w) < 2 and not w.isdigit():
            continue                                    # math vars like e
        if w in _STOP_WORDS:
            continue
        words.append(w)
    return words


def _strip_lead_digits(words):
    """F-F1(a): pandoc's createIdentifier DROPS leading digits when it builds
    heading ids (`1D elliptic` -> `d-elliptic`, `1st order condition` ->
    `st-order-condition`, `0/1 Knapsack` -> `knapsack-problem`), so a
    pandoc-emitted dest can lack digits the heading text keeps (Obsidian keeps
    digits: its anchor matcher strips only punctuation, see the Wave2-B2 Q1
    finding). Variant token list for matching: strip leading digits from mixed
    tokens; a token reduced to a single non-digit char is dropped (mirrors
    _content_words); pure-digit tokens are dropped as enumeration noise
    (`0/1` tokenizes to 0,1 while pandoc folds them into `01`)."""
    out = []
    for w in words:
        if w.isdigit():
            continue
        m = re.match(r"^\d+([^\W\d].*)$", w)
        if m:
            if len(m.group(1)) >= 2:
                out.append(m.group(1))
        else:
            out.append(w)
    return out


def _norm_word(w):
    """German/EN root: x-plural zen/ces -> x, then one suffix strip."""
    if w.endswith('zen') and len(w) > 4:            # Matrizen -> Matrix
        return w[:-3] + 'x'
    if w.endswith('ces') and len(w) > 4:            # Matrices -> Matrix
        return w[:-3] + 'x'
    for suf in ('heit', 'keit', 'tion', 'sion', 'ung', 'bar',
                'te', 'en', 'er', 'es', 'e', 'n', 's'):
        if w.endswith(suf) and len(w) > len(suf) + 2:
            return w[:-len(suf)]
    return w


def _stem5(w):
    return w[:5] if len(w) >= 5 else w


def _heading_matches(query_words, heading_words, strip_digits=False):
    """True on exact root agreement (DE/EN plurals, compounds covered).

    Roots via _norm_word (zen/ces->x, ung/heit/tion/bar/te/en/... strip).
    Single-word German compounds match by concatenation
    (Blockmatrizen -> block+matrix == Block Matrices); all other cases need
    identical multisets (unrelated German/English roots do not match).
    F-F1(a): strip_digits=True compares leading-digit-stripped token variants
    (`1d`<->`d`, `1st`<->`st`) — pandoc's createIdentifier drops leading digits
    from the ids it emits into destinations, Obsidian's matcher keeps them.
    """
    if not heading_words or not query_words:
        return False
    qw = _strip_lead_digits(query_words) if strip_digits else query_words
    hw = _strip_lead_digits(heading_words) if strip_digits else heading_words
    if not qw or not hw:
        return False
    qn = [_norm_word(w) for w in qw]
    hn = [_norm_word(w) for w in hw]
    if len(qn) == 1 and len(hn) > 1:
        return ''.join(hn) == qn[0]
    return sorted(qn) == sorted(hn)


# The three manual cross-ref maps (_MANUAL_LINK_TARGETS, _MANUAL_UNWRAP_DESTS,
# _MANUAL_DEST_OVERRIDES, declared at the top and rebound in _apply_config)
# are config-driven: links.manual_link_targets / manual_unwrap_dests /
# manual_dest_overrides (see config.py for the F-F1/WL-C6/C7 provenance of
# each class). Populated via config for corpus-specific bookmarks; empty by
# default, in which case the branches below are inert. Semantics:
# - link targets: fallback after the link-text exact match — bookmark dest ->
#   heading slug for cross-refs with no dedicated heading (content-justified,
#   keeps the reader in the source section instead of dangling nowhere) and
#   for bookmark names whose plain-root match is ambiguous.
# - unwrap dests: malformed `#_…(…)` dests with NO matching heading -> unwrap
#   the link keeping its text (checked AFTER the F-F1 chain).
# - dest overrides: adjudicated misroute fixes, keyed (raw-dest,
#   link-text-lower), applied before every generic match stage.


def _build_heading_inventory(md):
    """Headings in document order, skipping fenced code (`````python #...`
    comments are not headings). Returns (entries, slug_to_entry) with pandoc
    duplicate suffixes (-1, -2, ...)."""
    entries = []          # (slug, level, text, base, words)
    lines = md.split('\n')
    in_fence = False
    for ln in lines:
        if ln.lstrip().startswith('```'):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = re.match(r'^(#{1,6})\s+(.*)$', ln)
        if not m:
            continue
        lvl, txt = len(m.group(1)), m.group(2).strip()
        base = _slugify_heading_text(_plain_heading_text(txt))
        if not base:
            continue
        entries.append([base, lvl, txt])
    counts = {}
    slug_to_entry = {}
    ordered = []          # (slug, level, text, base, words)
    for base, lvl, txt in entries:
        c = counts.get(base, 0)
        slug = base if c == 0 else '%s-%d' % (base, c)
        counts[base] = c + 1
        words = _content_words(_plain_heading_text(txt))
        ordered.append((slug, lvl, txt, base, words))
        slug_to_entry[slug] = (lvl, txt, base)
    return ordered, slug_to_entry


def _find_heading_for_query(query_words, ordered, strip_digits=False):
    """All headings (in doc order) whose every content word is covered."""
    hits = []
    for idx, (slug, lvl, txt, base, hwords) in enumerate(ordered):
        if _heading_matches(query_words, hwords, strip_digits):
            hits.append((idx, slug, lvl, txt, base))
    return hits


def _find_heading_subset(query_words, ordered, strip_digits=False):
    """F6(a) unique-subset fallback: headings whose roots CONTAIN all query
    roots (norm(query) ⊆ norm(heading)). Accepted by the caller only when
    UNIQUE — covers anchors that are a prefix of the heading text
    (a stale bookmark whose words are a prefix of the longer heading title,
    with extra trailing qualifiers on the heading).
    Runs AFTER the link-text exact match: a stale anchor name that subset-
    matches some other heading must not beat an exact link-text target
    (one corpus doc has a bookmark sitting on a differently-named heading;
    anchor-subset would mis-route it to the bookmark's own words).
    F-F1(a): strip_digits=True compares leading-digit-stripped variants."""
    if not query_words:
        return []
    qw = _strip_lead_digits(query_words) if strip_digits else query_words
    qn = {_norm_word(w) for w in qw}
    sub = []
    for idx, (slug, lvl, txt, base, hwords) in enumerate(ordered):
        hw = _strip_lead_digits(hwords) if strip_digits else hwords
        hn = {_norm_word(w) for w in hw}
        if hwords and qn <= hn:
            sub.append((idx, slug, lvl, txt, base))
    return sub


def _find_heading_prefix(query_words, ordered):
    """F-F1(c): truncated Word bookmarks — Word cuts bookmark names at 31/40
    chars (a bookmark truncated mid-word at the limit). A query root of >=8
    chars may be a PREFIX of a heading root; every other root must match
    exactly. Accepted by the caller only when UNIQUE."""
    if not query_words:
        return []
    qn = [_norm_word(w) for w in query_words]
    hits = []
    for idx, (slug, lvl, txt, base, hwords) in enumerate(ordered):
        hn = [_norm_word(w) for w in hwords]
        if not hn:
            continue
        if all(any(q == h or (len(q) >= 8 and h.startswith(q)) for h in hn)
               for q in qn):
            hits.append((idx, slug, lvl, txt, base))
    return hits


def _split_anchor_suffix(anchor):
    """Word duplicate suffix '_1' -> (base_anchor, num); else (anchor, None)."""
    m = re.match(r'^(.*)_(\d+)$', anchor)
    if m:
        return m.group(1), int(m.group(2))
    return anchor, None


def _strip_md_markers(s):
    return re.sub(r'[\*`~=_<>]', '', s)


def _match_slug(slg, link_text, ordered, slug_to_entry, num_override=None):
    """F6 chain: anchor exact (+_N order) -> link-text exact /
    manual map -> unique subset. Returns new_slug or None.
    F-F1: each stage is tried with digit-KEPT words first (a numbered
    bookmark needs its digit to disambiguate) and then with
    pure-digit tokens dropped (the pre-F-F1 behaviour — needed by
    section-number bookmarks
    whose digits are not in the heading text); the strip_digits
    variants cover pandoc's digit-dropped ids (F-F1a)."""
    base_anchor, num = _split_anchor_suffix(slg)
    if num is None:
        # F-F1(d): pandoc `-N` duplicate suffix in the dest
        # (`#d-elliptic-1`, `#d-convolution-based-architectures-1`)
        m2 = re.match(r"^(.+)-(\d+)$", slg)
        if m2:
            base_anchor, num = m2.group(1), int(m2.group(2))
    if num_override is not None:
        num = num_override
    qwords = _content_words(base_anchor)
    qvars = [qwords]
    qnod = [w for w in qwords if not w.isdigit()]
    if qnod != qwords:
        qvars.append(qnod)
    # 1) anchor-name match (strip Word duplicate _N, handle order)
    for qw in qvars:
        hits = _find_heading_for_query(qw, ordered) if qw else []
        if len(hits) == 1:
            return hits[0][1]
        if len(hits) > 1 and all(h[4] == hits[0][4] for h in hits):
            pick = num if num is not None and num < len(hits) else 0
            return hits[pick][1]
        # F-F1(a): pandoc digit-dropped dest (`#d-elliptic` <- "1D elliptic")
        vhits = _find_heading_for_query(qw, ordered, strip_digits=True) if qw else []
        if len(vhits) == 1:
            return vhits[0][1]
        if len(vhits) > 1:
            pick = num if num is not None and num < len(vhits) else 0
            return vhits[pick][1]
    # 2) link-text fallback (covers math anchors, stale names)
    tqwords = _content_words(_strip_md_markers(link_text))
    thits = _find_heading_for_query(tqwords, ordered) if tqwords else []
    new = None
    if len(thits) == 1:
        new = thits[0][1]
    elif slg in _MANUAL_LINK_TARGETS and \
            _MANUAL_LINK_TARGETS[slg] in slug_to_entry:
        new = _MANUAL_LINK_TARGETS[slg]
    if new is not None:
        return new
    # 3) unique-subset fallback (F6a): anchor words first,
    # then link-text words; only when exactly one heading
    # contains all of them.
    for qw0 in qvars:
        for qw in (qw0, tqwords):
            shits = _find_heading_subset(qw, ordered) if qw else []
            if len(shits) == 1:
                return shits[0][1]
            # F-F1(a): digit-stripped subset (numbered-bookmark case)
            shits = _find_heading_subset(qw, ordered, strip_digits=True) if qw else []
            if len(shits) == 1:
                return shits[0][1]
    return None


def _resolve_anchor(slug, link_text, ordered, slug_to_entry):
    """WL-F1 refactor (behaviour identical to the old inline code): resolve an
    internal dest slug (no `#`) to a heading slug in this document's inventory,
    or None. Order: WL-C6 adjudicated override > direct hit > WL-C8 alt-text
    tail (pandoc built the dest from an image alt that fix_images stripped from
    the heading) > F-F1 chain > `_(…)` suffix strip > truncated bookmark root."""
    ov = _MANUAL_DEST_OVERRIDES.get((slug, link_text.strip().lower()))
    if ov and ov in slug_to_entry:      # WL-C6 adjudicated misroute
        return ov
    if slug in slug_to_entry:
        return slug
    if "automatically-generated" in slug:
        cand = slug.rsplit("automatically-generated", 1)[1]
        if cand in slug_to_entry:
            return cand
    new_slug = _match_slug(slug, link_text, ordered, slug_to_entry)
    if new_slug is None:
        # F-F1(b): trailing `_(…)` bookmark suffix (incl. bookmarks truncated
        # mid-word at Word's length limit)
        a2 = re.sub(r"_\(.*$", "", slug)
        if a2 and a2 != slug:
            new_slug = _match_slug(a2, link_text, ordered, slug_to_entry)
    if new_slug is None:
        # F-F1(c): truncated bookmark root (>=8 chars) that is a prefix
        # of exactly one heading's roots
        qwords = _content_words(re.sub(r"_\(.*$", "", slug))
        phits = _find_heading_prefix(qwords, ordered) if qwords else []
        if len(phits) == 1:
            new_slug = phits[0][1]
    return new_slug



def fix_internal_links(md):
    """Remap dangling internal links (``](#_WordBookmark)`` with no heading
    id) to the slug of the heading they name.

    Pandoc keeps a raw ``#_Bookmark`` when the bookmark sits in body text or
    is missing, so the link dangles (no heading id). Matching is by heading
    text: every heading content word must be covered (stem/substring, DE
    compounds + plural z/x handled); duplicates resolve in document order
    (``_1`` -> second occurrence, mirroring Word anchor numbering). Link
    display text is the fallback (e.g. math anchors like ``_,e-At.`` whose
    bookmark name carries no words). Code spans/blocks are skipped. Links
    with no confident single heading (e.g. the test doc's cross-doc refs) are
    left untouched."""
    ordered, slug_to_entry = _build_heading_inventory(md)
    if not ordered:
        return md

    def fn(seg):
        out = []
        i = 0
        n = len(seg)
        while i < n:
            j = seg.find('](', i)
            if j == -1:
                out.append(seg[i:])
                break
            if j > 0 and seg[j - 1] == ']':
                # V-1: `]](` is a wikilink's close + paren (links_to_wikilinks
                # output), not a markdown link — skip (idempotence guard for
                # postprocess re-run on md).
                out.append(seg[i:j + 2])
                i = j + 2
                continue
            if j > 0 and seg[j - 1] == '\\':
                # W-B7: `\](` — an escaped `]` is literal
                # text (pandoc escaped the author's literal brackets in an
                # annotation), not a link close (F-S2/D12
                # precedent) — without this guard the WL-C7 malformed-dest
                # unwrap ate the annotation.
                out.append(seg[i:j + 2])
                i = j + 2
                continue
            k = seg.rfind('[', i, j)
            if k == -1 or (k > 0 and seg[k - 1] == '\\'):
                # W-B7: no link opener — none found, or the `[` is escaped
                # (`\[` is a literal bracket, never a link start).
                out.append(seg[i:j + 2])
                i = j + 2
                continue
            if k > 0 and seg[k - 1] == '!':
                out.append(seg[i:j + 2])   # image, not a link
                i = j + 2
                continue
            depth, end = 0, -1             # balanced close paren
            cut = False
            for p in range(j + 1, n):
                c = seg[p]
                if c == '(':
                    depth += 1
                elif c == ')':
                    depth -= 1
                    if depth == 0:
                        end = p
                        break
            # F-F1 scan bound: a Word bookmark destination `#_…` never
            # contains whitespace; when the balanced-paren scan runs past the
            # real link end (unbalanced parens inside the bookmark name —
            # the runaway-paren family) or never closes at all, cut the destination
            # at the first whitespace. The remainder of the runaway span is
            # re-scanned as text, so links living INSIDE it (one corpus doc:
            # a link inside a runaway bookmark dest) still get processed.
            # WL-F1 hardening (U2, U1 class M): a well-formed titled dest
            # `#dest "title"` (pandoc 3.12+ ScreenTip titles) is NOT a
            # runaway — the whitespace belongs to the title. Split dest and
            # title, resolve the BARE dest (a title-polluted slug must not
            # reach the fuzzy chain), and re-emit WITHOUT the title (strip-on-
            # resolve — matches the pre-hardening 3.14 corpus shape where the
            # title was consumed by the rewrite; Obsidian wikilinks have no
            # title slot anyway). Never strands ` "title")` as text (the old
            # F-F1 whitespace-cut path did on `#_dest "title"`). Unresolvable
            # titled links are left as clean markdown (original text kept).
            titled = None
            if end != -1 and seg.startswith("#", j + 2):
                titled = _TITLED_DEST_RE.match(seg[j + 2:end])
            if seg.startswith("#_", j + 2) and titled is None:
                wsm = _WS_RE.search(seg, j + 2)
                if wsm and (end == -1 or wsm.start() < end):
                    end = wsm.start()
                    cut = True
            if end == -1:
                out.append(seg[i:])
                break
            target = seg[j + 2:end]
            if titled is not None:
                target = titled.group(1)
            link_text = seg[k + 1:j]
            if not target.startswith('#'):
                # WL-C7 (S6-4): a malformed Word link whose
                # destination holds raw whitespace and is no URL scheme
                # (pandoc kept a whole `param = value # comment` string as the
                # dest) can never navigate -> unwrap keeping the link text.
                # Title forms (`dest "title"`) and schemes are kept.
                if (_WS_RE.search(target)
                        and not re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", target)
                        and not re.match(r"^[^ \t]+\s+[\"'(]", target)):
                    out.append(seg[i:k] + link_text)
                    i = end + 1
                    continue
                out.append(seg[i:end + 1])  # external/url link, keep
                i = end + 1
                continue
            slug = target[1:]
            # a cut dest may carry trailing sentence punctuation (`_(AWP).`);
            # it is not part of the bookmark — keep it outside the rewrite
            trail_punct = ""
            if cut:
                m3 = re.match(r"^(.*?)([.,;:!?]+)$", slug)
                if m3 and m3.group(2):
                    slug, trail_punct = m3.group(1), m3.group(2)
            new_slug = _resolve_anchor(slug, link_text, ordered, slug_to_entry)
            if new_slug is not None:
                out.append(seg[i:k + 1] + link_text + '](#' + new_slug +
                           ')' + trail_punct)
            elif slug in _MANUAL_UNWRAP_DESTS:
                # WL-C7 (S1-5): malformed `#_…(…)` dest that no heading matches
                # (checked AFTER the F-F1 chain so a link-text-resolvable
                # bookmark reuse, e.g. reused bookmarks with generic link
                # text, keeps
                # its remap) -> unwrap keeping the link text.
                out.append(seg[i:k] + link_text + trail_punct)
            else:
                out.append(seg[i:end + 1])  # unresolvable, leave + report
            # a whitespace-cut dest ended BEFORE the whitespace: keep it as text
            i = end if (cut and new_slug is not None) else end + 1
        return ''.join(out)
    return _apply_outside_code(md, fn)


# ---------------------------------------------------------------------------
# WL-F1 — internal [text](#slug) links -> Obsidian wikilinks (user ruling
# 2026-11-01: "Internal links -> Obsidian wikilinks"; kills the whole Q1
# slug-mismatch class: Obsidian `[[#Heading]]` subpaths match the raw
# whitespace-normalised heading TEXT, not a slug). Runs LAST in main(): every
# earlier pass (F-F1 remap, WL-C5/6/7/8/11, WL-D1/D7/D8/D11/D12) is written
# against the markdown-link shape and may still edit heading lines; emitting
# wikilinks only once the heading text is final guarantees targets match the
# shipped headings verbatim. Resolution machinery is unchanged (_resolve_anchor
# + heading inventory); only the OUTPUT format changes. Unresolvable `#_…`
# danglers (accepted E3 class) and external links are left as-is.
# ---------------------------------------------------------------------------

def _wl_target(txt):
    """Literal heading text -> wikilink target fragment. Embeds are stripped
    (ruling: text-only form — Obsidian raw-line matching of embed headings is
    unverified, flagged for spot-check); trailing pandoc {…} attrs stripped;
    whitespace runs collapsed (Obsidian normalises whitespace when matching)
    EXCEPT NBSP — W-B8: a heading carrying French-typography
    U+00A0 must produce the SAME text,
    collapsing NBSP to a space made the one wikilink targeting it dead.
    Returns None when the text cannot be a wikilink target (empty, or contains
    characters that break [[…]] parsing: | # [ ] or starts with ^)."""
    t = re.sub(r"!\[\[.*?\]\]", "", txt)
    t = re.sub(r"\s*\{[^{}]*\}\s*$", "", t)
    t = re.sub(r"[^\S\xa0]+", " ", t).strip(" \t\r\n\v\f")
    if (not t or "|" in t or "#" in t or "[" in t or "]" in t
            or t.startswith("^")):
        return None
    return t


def _wl_inventory(md):
    """(ordered, slug_to_entry, targets, slug2idx, compact) — heading inventory
    for wikilink emission. targets[i] = wikilink target of entry i (None =
    unlinkable; plain-text fallback covers link/html-bearing headings).
    compact maps punctuation-stripped heading text -> entry indices: the
    digit/punct-slug fallback for pandoc-id dests the F-F1 chain misses
    (`newton--rhapson-method-nrm`, `vapnikchervonenkis-vc-dimension`,
    `diffed-w.r.t-scalars` — the residual Q1 class WL-F1 closes)."""
    ordered, slug_to_entry = _build_heading_inventory(md)
    targets = []
    for _, _, txt, _, _ in ordered:
        t = _wl_target(txt)
        if t is None:
            t = _wl_target(_plain_heading_text(txt))
        targets.append(t)
    slug2idx = {}
    compact = {}
    for i, e in enumerate(ordered):
        slug2idx[e[0]] = i                      # last wins == slug_to_entry
        c = re.sub(r"[^0-9a-z]", "", _plain_heading_text(e[2]).replace(HL, "").lower())  # T2
        if c:
            compact.setdefault(c, []).append(i)
    return ordered, slug_to_entry, targets, slug2idx, compact


def _wl_simulate(ordered, targets, parts):
    """Simulate Obsidian `[[#P1#P2#…]]` subpath resolution over the inventory:
    each part = first heading at/after the current position whose target
    matches (case-insensitive); the next part must lie inside that heading's
    section (before the next heading of level <= the matched one). Returns the
    landing entry index, or None."""
    pos, end = 0, len(ordered)
    for pi, part in enumerate(parts):
        low = part.lower()
        found = None
        for i in range(pos, end):
            t = targets[i]
            if t is not None and t.lower() == low:
                found = i
                break
        if found is None:
            return None
        if pi == len(parts) - 1:
            return found
        lvl = ordered[found][1]
        pos = found + 1
        end = len(ordered)
        for j in range(found + 1, len(ordered)):
            if ordered[j][1] <= lvl:
                end = j
                break
    return None


def _wl_parent_chain(ordered, idx):
    """Ancestor entry indices [root..parent] of ordered[idx], by heading level."""
    chain = []
    cur = ordered[idx][1]
    j = idx - 1
    while j >= 0:
        if ordered[j][1] < cur:
            chain.append(j)
            cur = ordered[j][1]
            if cur == 1:
                break
        j -= 1
    chain.reverse()
    return chain


def _wl_path(ordered, targets, idx):
    """(parts, ok) — wikilink path parts for heading entry idx: the plain form
    when Obsidian's first-match lands on idx, else the shortest ancestor path
    [[#Parent#Child]] verified by simulation (WL-F1 duplicate rule). ok=False
    when no path lands exactly on idx (duplicate H1 — no parent context):
    plain form emitted, flagged for spot-check."""
    child = targets[idx]
    low = child.lower()
    first = next(i for i, t in enumerate(targets)
                 if t is not None and t.lower() == low)
    if first == idx:
        return [child], True
    chain = _wl_parent_chain(ordered, idx) + [idx]
    for s in range(len(chain) - 2, -1, -1):
        parts = [targets[k] for k in chain[s:]]
        if any(p is None for p in parts):
            continue
        if _wl_simulate(ordered, targets, parts) == idx:
            return parts, True
    return [child], False


def links_to_wikilinks(md, outdir=None, selfname=None):
    """Convert internal `[text](#slug)` links to `[[#Heading]]` /
    `[[#Heading|text]]`, and cross-doc `file:///…/<Name>.docx(#anchor)?` links
    to `[[Name#Heading]]` when a note <Name> exists in the vault and the
    anchor resolves inside it. The alias is omitted only when the link text
    equals the heading target EXACTLY (case/emphasis differences keep the
    alias — the author's visible text is preserved); multi-part paths and
    cross-doc links always keep an alias (Obsidian would otherwise display the
    path). Dangling `#_…`, unresolvable dests, unlinkable targets and empty-
    text links are left untouched. Code fences/inline code are skipped."""
    ent_self = _wl_inventory(md)
    if not ent_self[0]:
        return md
    sib = {}

    def _sibling(name):
        if name not in sib:
            e = None
            if name == selfname:
                e = ent_self
            elif outdir:
                p = os.path.join(outdir, name + ".md")
                if os.path.isfile(p):
                    cand = _wl_inventory(open(p, encoding="utf-8").read())
                    if cand[0]:
                        e = cand
            sib[name] = e
        return sib[name]

    def _resolve_idx(dest, text, ent):
        o, s2e, t, si, c = ent
        slug = dest[1:] if dest.startswith("#") else dest
        if slug.startswith("_"):
            # cross-doc Word bookmark `_Name_N` = Nth heading whose text equals
            # the bookmark root verbatim (Word duplicate numbering). Exact-name
            # preference beats the fuzzy chain when it hits (one corpus doc's
            # numbered-bookmark case: the fuzzy chain's hit list also
            # contains a reordered heading and would pick the wrong one).
            root, num = _split_anchor_suffix(slug[1:])
            norm = re.sub(r"\s+", " ", root.replace("_", " ")).strip().lower()
            hits = [i for i, e2 in enumerate(o)
                    if re.sub(r"\s+", " ",
                              _plain_heading_text(e2[2])).strip().lower() == norm]
            if hits:
                return hits[min(num, len(hits) - 1)] if num is not None else hits[0]
            # exact-name miss: fall through to the fuzzy chain
        r = _resolve_anchor(slug, text, o, s2e)
        if r is not None and r in si:
            return si[r]
        k = re.sub(r"[^0-9a-z]", "", slug.lower())
        hits = c.get(k) if k else None
        if hits and len(hits) == 1:
            return hits[0]
        return None

    def _emit(ent, idx, text, note=""):
        o, s2e, t, si, c = ent
        alias = text.strip()
        if not alias and not note:
            return None                       # empty-text link: leave (spec)
        parts, _ok = _wl_path(o, t, idx)
        if len(parts) == 1 and not note and alias == parts[0]:
            return "[[#%s]]" % parts[0]
        a = alias if alias else parts[-1]
        head = (note + "#" if note else "#")
        return "[[" + head + "#".join(parts) + "|" + a + "]]"

    INT = re.compile(r"(?<!\!)\[([^\[\]]*)\]\(#([^)\s]+)\)")
    # `\[[text](#slug)\]` — a link wrapped in escaped literal brackets (1 site,
    # one corpus doc): absorb the brackets into the alias (`[[#H|\[text\]]`) so the output
    # never contains a `[[[#` triple-bracket sequence.
    WRAP = re.compile(r"\\\[(?<!\!)\[([^\[\]]*)\]\(#([^)\s]+)\)\\\]")
    XDOC = re.compile(r"(?<!\!)\[([^\[\]]*)\]\((file:///[^)]*?\.docx)(?:#([^)]*))?\)",
                      re.IGNORECASE)

    def fn(seg):
        def _sub(m):
            text, dest = m.group(1), m.group(2)
            if "\n" in text:
                return m.group(0)             # wikilinks are single-line; a
                # link text spanning a hard break stays markdown (1 site, the
                # corpus doc's `kkt-proof` direct hit still resolves in Obsidian)
            if seg.startswith("](", m.end()):
                return m.group(0)             # F-W2 (D2): this link is the
                # TEXT of an outer markdown link (`[[Method 2](#method)](#method)`
                # — Word PAGEREF inside a TOC-entry hyperlink; the leftmost-match
                # INT regex can only see the inner link). Converting it nests
                # `[[[#` inside the outer text (broken). Leave as markdown —
                # the F-P6 preprocess TOC strip removes the known source; this
                # guard is defense for future docs. Corpus: 0 nested links.
            if dest.startswith("_"):
                return m.group(0)             # accepted dangler class — leave
            idx = _resolve_idx(dest, text, ent_self)
            if idx is None or ent_self[2][idx] is None:
                return m.group(0)
            link = _emit(ent_self, idx, text)
            if link is None:
                return m.group(0)
            ls = seg.rfind("\n", 0, m.start()) + 1
            if seg[ls:m.start()].lstrip().startswith("|"):
                link = link.replace("|", "\\|")   # pipe-table row guard
            return link

        def _subw(m):
            text, dest = m.group(1), m.group(2)
            if "\n" in text or dest.startswith("_"):
                return m.group(0)
            idx = _resolve_idx(dest, text, ent_self)
            if idx is None or ent_self[2][idx] is None:
                return m.group(0)
            link = _emit(ent_self, idx, "\\[" + text + "\\]")
            return link if link else m.group(0)

        def _subx(m):
            text, url, anchor = m.group(1), m.group(2), m.group(3)
            base = unquote(re.split(r"[\\/]", url)[-1])
            if base.lower().endswith(".docx"):
                base = base[:-5]
            ent = _sibling(base)
            if ent is None:
                return m.group(0)             # no such vault note — leave
            if not anchor:
                alias = text.strip()
                return "[[%s]]" % base if alias == base \
                    else "[[%s|%s]]" % (base, alias)
            idx = _resolve_idx(anchor, text, ent)
            if idx is None or ent[2][idx] is None:
                return m.group(0)
            link = _emit(ent, idx, text, note=base)
            return link if link else m.group(0)

        seg = WRAP.sub(_subw, seg)
        seg = INT.sub(_sub, seg)
        return XDOC.sub(_subx, seg)
    return _apply_outside_code(md, fn)


def escape_literal_highlights(md):
    r"""T2 (WL-E5 reopened 2026-11-02): escape source-literal `==` so Obsidian
    cannot parse them as highlight delimiters.

    Pipeline cyan markers are the HL sentinel at this point (restored AFTER
    this pass and after links_to_wikilinks), so every `={2,}` run seen here is
    author text. Escape form: a run of k `=` becomes `=` + (`\=`) x (k-1) —
    no two `=` stay adjacent, so the run can neither OPEN a highlight (the
    escape tokenizer consumes `\=` first) nor be consumed as a CLOSER by an
    open span (the mark rule scans the raw source for an adjacent `==` pair
    and finds none). Obsidian 1.14.5 evidence: app.js/worker.js bundle the
    remark-7 parser with globalOptions {breaks:true, commonmark:true}; its
    escape tokenizer accepts every char of the CommonMark punctuation set
    which INCLUDES `=` (escape-set module: commonmark list = default set +
    `~ | \n " $ % & ' , / : ; < = ? @ ^`), and the `==` mark tokenizer is
    registered before `text` with locator indexOf("=="). Forum corroboration:
    https://forum.obsidian.md/t/how-do-i-change-the-highlight-symbol/94074/9
    (user-confirmed `\=` neutralizes a stray `=` next to a highlight).

    Protected (NOT escaped): ``` fences + inline code + `$$…$$` display math
    (via _split_outside_code_and_display), inline `$…$` (the math tokenizer
    consumes the span raw — no inline markdown inside), `[[wikilink]]`/embed
    interiors (targets must stay raw for heading matching) and markdown link
    destinations. Corpus probe: all 70 source runs sit in prose/list/heading
    context — 0 in math/code/table/callout — the guards are future-proofing.
    Idempotent: escaped runs contain no adjacent `==` anymore."""

    def _esc_line(ln):
        mask = _span_mask(ln, (r"\$[^$\n]*\$", r"!?\[\[[^\]\n]*\]\]",
                               r"\]\([^)\n]*\)"))
        res, last = [], 0
        for m in re.finditer(r"={2,}", ln):
            if mask[m.start()]:
                continue
            res.append(ln[last:m.start()])
            res.append("=" + "\\=" * (len(m.group(0)) - 1))
            last = m.end()
        res.append(ln[last:])
        return "".join(res)

    parts = []
    for is_skip, chunk in _split_outside_code_and_display(md):
        if is_skip:
            parts.append(chunk)
        else:
            parts.append("\n".join(_esc_line(ln) for ln in chunk.split("\n")))
    return "".join(parts)


def restore_highlight_markers(md):
    """T2: turn the HL sentinel back into `==` (last content pass — nothing
    downstream may look at highlight markers)."""
    return md.replace(HL, "==")


def normalize_nfc(md):
    """NFC (B7, 2026-11-29): normalize the final output to Unicode NFC.

    Word autocorrect leaves non-NFC codepoints in author text — corpus: 41
    U+2126 OHM SIGN sites (6 docs) plus one decomposed `Y` + U+0302 (composes
    to U+0176 LATIN CAPITAL LETTER Y WITH CIRCUMFLEX). Obsidian search and
    tooling expect NFC, so the vault must not carry the decomposed/compat
    forms (grep 'Ω' misses U+2126 — same grep-ability class as A5).

    Slot: very late — after restore_highlight_markers (the last content
    pass), before hardbreaks_to_two_spaces. Every content pass keeps seeing
    exactly the shapes it was tuned on; NFC only rewrites OHM->OMEGA and
    combining sequences, none of which any pass matches on. Proven no
    markdown-syntax interaction: applied to the FINAL corpus md the diff is
    exactly those 42 characters (sentinels §§HL§§ / ZZZ* / `==` are ASCII +
    U+00A7, all NFC-stable); hardbreaks_to_two_spaces and the final
    check_unmatched_math only act on ASCII (`\\`, `$`), so running before
    them is inert. Idempotent: NFC is a fixpoint.

    KaTeX note (probe): inside MATH the two codepoints do NOT render
    byte-identically — 0.16.25 falls back U+2126 to <mtext> with no metrics
    (0-height strut, degraded), while U+03A9 gets <mi mathvariant="normal">
    with proper metrics. Moot for the corpus: 0 of the 41 OHM sites sit
    inside math spans (all prose, where the codepoints are canonically
    equivalent and render identically); if a future corpus ever puts OHM in
    math, NFC moves it to the better-rendered form (documented judgment
    call, report §1.3/§6)."""
    return unicodedata.normalize("NFC", md)


def strip_trailing_hardbreak(md):
    """Remove a STRAY trailing backslash (Pandoc hard line break) only when it
    ends a block: the next line is blank (or an empty `>` callout line) or the
    file ends. Intra-paragraph breaks (next line continues the paragraph) are
    KEPT: they carry the Word `<w:br/>` line structure — enumerations, list
    continuations, emphasis spans (4 corpus docs: the old blanket strip
    deleted every hard break, 41–1465 per doc). The kept `\\` endings are turned
    into two-space endings by the final pass hardbreaks_to_two_spaces (R4-1).
    Skips fenced code blocks and
    never touches a `\\\\` (LaTeX row break)."""
    lines = md.split("\n")
    out, in_fence = [], False
    for i, ln in enumerate(lines):
        if ln.lstrip().startswith("```"):
            in_fence = not in_fence
            out.append(ln); continue
        if not in_fence:
            nxt = lines[i + 1] if i + 1 < len(lines) else ""
            if nxt.strip() in ("", ">"):               # block-final (or EOF)
                ln = re.sub(r"(?<!\\)\\[ \t]*$", "", ln)
        out.append(ln)
    return "\n".join(out)


def hardbreaks_to_two_spaces(md):
    """R4-1 (user report 2026-11-03): Obsidian's Live Preview renders pandoc's
    trailing-`\\` hard break as a LITERAL backslash (official help documents only
    two-space / Shift+Enter breaks; the bundled Reading-view remark parser DOES
    consume `\\`+LF — its commonmark escape set includes `\\n`, app.js modules
    470/4982 — but the editor does not). Convert every KEPT intra-paragraph hard
    break (strip_trailing_hardbreak) to the canonical two-space line ending,
    which breaks identically in both views and under both Strict-line-breaks
    settings. LAST content pass (after restore_highlight_markers) so every
    upstream pass keeps seeing `\\` unchanged.
    Exclusions (corpus-probed): ``` fence content (bash/python continuations —
    5 `\\\\`-ending lines); `$$…$$` display blocks (LaTeX row breaks — 615 `\\\\`
    lines, 0 single-`\\`); EVEN trailing-backslash runs (`\\\\` = LaTeX/escaped
    backslash); ODD runs ≥3 convert only the last `\\` (CommonMark `\\\\\\` =
    literal `\\` + hard break — 1 corpus site); lines whose only content is
    `\\` (6 paragraph-initial double-break solos — two spaces would make them
    blank lines and SPLIT the paragraph, a structural change); a `\\` inside an
    open inline `$…$` span (odd unescaped-`$` parity on the line — 0 corpus
    sites, defensive). Idempotent: converted lines end in spaces, not `\\`."""
    lines = md.split("\n")
    out, in_fence, in_disp = [], False, False
    for ln in lines:
        if ln.lstrip().startswith("```"):
            in_fence = not in_fence
            out.append(ln); continue
        if not in_fence:
            if ln.strip() == "$$":
                in_disp = not in_disp
                out.append(ln); continue
            m = re.search(r"(\\+)$", ln)
            if m and len(m.group(1)) % 2 == 1 and not in_disp \
                    and not re.fullmatch(r"(?:>[ \t]*)*[ \t]*\\", ln):
                # lone-`\` line (WL-D4 residual class): two spaces would make it
                # a blank line and SPLIT the paragraph — keep the `\` as-is
                body = ln[:m.end() - 1]                # line minus the break `\\`
                no_code = re.sub(r"`[^`\n]*`", "", body)
                if len(re.findall(r"(?<!\\)\$", no_code)) % 2 == 0:
                    ln = body + "  "                   # Obsidian-canonical break
        out.append(ln)
    return "\n".join(out)


CHART_SENTINEL_RE = re.compile(r"ZZZCHART([0-9a-f]+)ZZZ")


def render_chart_placeholders(md):
    """W-P8 (C2, HddVerify Q1 ruling: BOTH a visible-loss callout AND the data
    table where the chart's numCache parses): preprocess_docx.placeholder_charts_ole
    replaced every chart drawing (and every preview-less OLE object) with a
    standalone paragraph `ZZZCHART<hex-of-utf8>ZZZ` — hex is alphanumeric, so
    Pandoc cannot markdown-escape it (probed) — carrying the pre-rendered
    markdown block (`> [!missing] Diagramm „…" — Daten:` + GFM pipe table from
    the cached series values, cells pre-escaped). Decode and insert here, as
    the LAST structural content pass: the emitted table is already pipe-form
    and inert (no upstream pass ever sees it). Corpus: 0 charts / 0 w:object
    -> no-op (verifier shape-absence scan)."""
    out = []
    for line in md.split("\n"):
        if "ZZZCHART" not in line:
            out.append(line)
            continue
        segs = CHART_SENTINEL_RE.split(line)
        rebuilt = []
        for k in range(0, len(segs) - 1, 2):
            before, hexpayload = segs[k], segs[k + 1]
            try:
                payload = bytes.fromhex(hexpayload).decode("utf-8")
            except ValueError:
                rebuilt.append(before + "ZZZCHART" + hexpayload + "ZZZ")
                continue
            if before.strip():
                rebuilt.append(before.rstrip())
                rebuilt.append("")
            rebuilt.extend(payload.split("\n"))
        if segs[-1].strip():
            rebuilt.append("")
            rebuilt.append(segs[-1].strip())
        out.extend(rebuilt)
    return "\n".join(out)


def main(inp, outp, prefix):
    md = open(inp, encoding="utf-8").read()
    md = separate_merged_lists(md)                     # R4-4: `<!-- -->` sep -> marker flip (invisible)
    md = strip_html_comments(md)                       # <!-- --> + `<!-- -->`{=html}
    if _CFG["behaviors"]["unfence_mono_prose"]:
        md = unfence_mono_prose(md)                    # R4-5 (T4): prose fences/callouts -> plain prose
    md = strip_empty_html_blocks(md)                   # empty ```{=html} blocks
    md = strip_empty_inline_html(md)                   # empty ``{=html} (BUG7b)
    md = fix_math_close_artifact(md)                   # `\right.\$` closer escape
    md = tables_to_pipe(md)                            # F-T1: grid/simple/multiline -> pipe (WL-B1 rows)
    md = drop_empty_table_rules(md)                    # empty 1×1 table -> stray dash-rule pair
    md = drop_empty_display(md)                        # F-A3 (D8-def): lone `$$$$` (silent-empty OMML) dropped
    md = normalize_display_math(md)                    # BUG2 + F-A1 pass 3 + WL-A1 pass 4
    md = fix_gathered_rowbreaks(md)                    # WL-B3: `\\` inside gathered groups -> outside
    md = fix_cell_display_math(md)                     # R4-2 (WL-E8): cell `$$x$$` -> `$x$` in pipe rows
    md = fix_cell_math_pipes(md)                       # M11/V-1 (Y4): raw `|` inside cell math -> `\vert`/`\left\lvert` (GFM row integrity, KaTeX-render-identical)
    check_unmatched_math(md, label=prefix)
    md = collapse_math_outside_code(md)                # inline-math tighten #3 + WL-A2/A3 in fix_latex
    md = strip_anchor_spans(md)                        # []{#_X .anchor} leftovers + F-H2 TOC-Heading span; before fix_images (alt `{#…}` broke the alt regex)
    md = fix_images(md, prefix)
    md = reattach_images(md)                           # heading/bullet + text (BUG4)
    md = remove_empty_delims(md)                       # #2 same-line
    md = strip_dir_spans(md)                           # F-R1 (D7): [x]{dir="rtl"} -> x
    md = remove_empty_delims_across_lines(md)          # **\n** etc. (BUG1)
    md = merge_emphasis_around_math(md)                # emphasis spanning inline math
    md = fix_trapped_emphasis(md)                      # Z1-A: emphasis markers out of ^…^/~…~ spans (trapped sentinel/==/**/~~)
    md = merge_math_adjacent_sup(md)                   # Z1-B: $X$^th^ -> $X^{\text{th}}$ (BEFORE the ordinal rule eats ^th^ -> th)
    md = remove_ordinal_superscripts(md)               # 1^st^ -> 1st (+te, BUG8b) + F-I2 German family
    md = fix_underlines(md)                            # [x]{.underline} -> <u> (BUG5, WL-C3 widened)
    md = fix_underline_hardbreak(md)                   # WL-C12: `\` inside <u>…</u> -> after tag
    md = fix_mark_spans(md)                            # M5 (Y4): `[x]{.mark}` -> ==x== (w:highlight channel; sentinel until restore)
    md = fix_marker_link_crossing(md)                  # WL-C5: == crossing link/<u> boundaries
    md = unwrap_font_macros(md)                        # W2-B font-macro unwrap (supersedes F9/WL-B2)
    md = fix_supquote(md)                              # ^{'} -> ' (BUG6b)
    md = fix_dollar_dash_digit(md)                     # $- 1$ -> $-1$ (BUG6c)
    md = fix_mu_in_math(md)                            # Q4: µ -> \mu inside math only
    md = fix_internal_links(md)                        # dangling #_Bookmark -> slug (F-F1, WL-C6/7/8)
    md = fix_word_split_links(md)                      # WL-C11: bookmark mid-word -> absorb into text
    md = fix_sub_sup(md)                               # F-S1: ~x~/^x^ -> <sub>/<sup> (text, WL-C4)
    md = fix_ligatures(md)                             # F-I1: Word ligature chars (W2-H)
    md = fix_empty_highlight(md)                       # F-M1: *==* interleaving garbage
    md = fix_fence_nbsp(md)                            # WL-D2: nbsp -> space inside ``` fences
    md = drop_empty_headings(md)                       # WL-D6: content-free `# ` heading lines
    md = md.lstrip("\n")                               # file-leading blanks left behind by WL-D6 (empty Title headings)
    md = normalize_heading_spaces(md)                  # WL-D7: `#  X` double space / trailing space
    md = drop_lone_hardbreak_lines(md)                 # WL-D4: lone `\` line after a `\`-terminated line
    md = fix_emphasis_nbsp(md)                         # WL-D5(a-d)+D9: emphasis markers hugging nbsp
    md = fix_punct_emphasis(md)                        # WL-D5(e): literal punctuation-only emphasis pairs
    md = fix_stray_bold_in_links(md)                   # WL-D8(b): stray `**` inside link labels
    md = fix_emphasis_marker_move(md)                  # WL-D8(c): flanking-invalid `word*, ` markers
    md = fix_space_punct(md)                           # WL-D11: space before `.` (close-preceded) / EOL `:`
    md = fix_math_glue(md)                             # WL-D1: prose<->math word-char glue (F-M5 extension)
    md = merge_author_annotations(md)                  # R4-3: annotation `*` toggles -> one italic span
    md = drop_empty_list_items(md)                     # F-J1: empty - / N. items (lvlText="")
    md = escape_literal_enumerations(md)               # ST-4: literal enumeration renumber guard
    md = unify_enumeration_escapes(md)                 # WL-C9: mixed escaped/promoted enumeration blocks
    md = wrap_pseudo_callouts(md)
    md = escape_hashtag_chips(md)                      # WL-D12: author-literal #word -> \\# (after wrap)
    md = strip_trailing_hardbreak(md)                  # #1
    # second cross-line pass: hardbreak stripping can expose new **\n** splits
    md = remove_empty_delims_across_lines(md)
    # WL-F1: internal links -> Obsidian wikilinks. LAST content pass: needs the
    # final heading text (D1/D6/D7 edit headings) and every earlier pass is
    # written against the markdown-link shape (C11/D8b/D11/D1 mask `](#dest)`).
    md = escape_literal_highlights(md)             # T2: source-literal == -> =\==
    md = render_chart_placeholders(md)             # W-P8 (C2): chart/OLE sentinel -> callout + numCache pipe table
    md = links_to_wikilinks(md, os.path.dirname(outp) or None, selfname=prefix)
    md = normalize_omml_brackets(md)                   # A5 (B7): \left\lbrack-class macros -> ASCII (KaTeX byte-identical, proven; MUST stay after every link-shape consumer — see its docstring)
    if _CFG["behaviors"]["comments_as_footnotes"]:
        md = restore_comments(md)                # F-C1: ZZZCMT sentinels -> [^cN] footnotes (comments ruling)
    md = restore_highlight_markers(md)             # T2: sentinel -> == (LAST content pass)
    md = normalize_nfc(md)                         # NFC (B7): OHM SIGN + decomposed sequences -> canonical (proven: final-md diff = 42 chars, all prose)
    md = hardbreaks_to_two_spaces(md)              # R4-1: kept `\` breaks -> two-space (LAST)
    check_unmatched_math(md, label=prefix + ":final")  # F10: warn on FINAL text
    open(outp, "w", encoding="utf-8").write(md)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(
        description="Post-process Pandoc markdown for Obsidian "
                    "(run after preprocess_docx.py + pandoc).")
    ap.add_argument("--config", metavar="PATH", default=None,
                    help="JSON config file deep-merged over the built-in "
                         "convention defaults (see config.py)")
    ap.add_argument("--version", action="version",
                    version="postprocess.py " + _config.__version__)
    ap.add_argument("inp", help="input .md (raw pandoc output)")
    ap.add_argument("outp", help="output .md (Obsidian markdown)")
    ap.add_argument("prefix", help="note filename prefix (basename without .docx)")
    args = ap.parse_args()
    if args.config:
        _apply_config(args.config)
    main(args.inp, args.outp, args.prefix)
