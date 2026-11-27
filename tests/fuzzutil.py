"""Shared harness for the B2 randomized property (fuzz) modules.

Design notes (B2):
  * postprocess runs IN-PROCESS via ``postprocess.main(inp, outp, prefix)``
    on temp files — the same stage-3 contract as ``pipeline.postprocess_md``
    (tests/pipeline.py) minus the subprocess spawn, so a 100-example fuzz run
    stays inside the CI budget. An exception from ``main`` == converter crash
    (the "rc != 0 + traceback" failure mode).
  * Checker helpers ($-parity, math-span extraction, pipe-block extraction,
    §§HL§§ re-sentinel contract) are REUSED from tests/test_properties.py —
    single source of truth for the established invariants.
  * KaTeX 0.16.25 (vendored) runs in ONE persistent dukpy JSInterpreter with
    a per-span parse cache: the bundle is evaluated once per session and each
    batch call is ~ms. ``strict: false`` silences KaTeX's warn chatter for
    deliberately-malformed fuzz spans; only throw/no-throw is the oracle.
  * GFM table validation is two-tier: a fast structural check per example
    (column uniformity + delimiter row) plus ONE batched
    ``pandoc -f gfm -t html`` call per module (accumulated blocks) that also
    counts ``<table`` elements — pandoc never errors on a malformed pipe
    table, it silently demotes it to a paragraph, so the element count is the
    real parse oracle. pandoc is resolved via PATH (``shutil.which``) so the
    3.14 PATH-override gate exercises it too.

Stdlib + hypothesis + dukpy only; nothing outside the temp dir is written.
"""

import contextlib
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from collections import Counter
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
REPO = TESTS_DIR.parent
for _p in (str(REPO), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import postprocess as pp  # noqa: E402  (repo-root module)

# Reuse the established checker helpers from the property suite (task B2:
# "reuse the existing checker helper"). Importing the module is cheap: it
# only globs fixture names at import time.
from test_properties import (_extract_math_spans, _parity_problems,  # noqa: E402
                             _resentinelize)

KATEX_JS = TESTS_DIR / "vendor" / "katex-0.16.25.min.js"
HAS_DUKPY = True
try:
    import dukpy  # noqa: F401
except ImportError:  # pragma: no cover
    HAS_DUKPY = False
HAS_KATEX = HAS_DUKPY and KATEX_JS.exists()
PANDOC = shutil.which("pandoc") or "pandoc"


# ---------------------------------------------------------------------------
# stage-3 runner
# ---------------------------------------------------------------------------

def postprocess_once(md_text):
    """Run postprocess.main() on temp files; return (output_text, stderr_text).
    Raises on any converter exception — that IS the no-crash invariant."""
    with tempfile.TemporaryDirectory(prefix="d2m-fuzz-") as d:
        inp = Path(d) / "fuzz_in.md"
        outp = Path(d) / "fuzz_out.md"
        inp.write_text(md_text, encoding="utf-8")
        err = io.StringIO()
        try:
            with contextlib.redirect_stderr(err):
                pp.main(str(inp), str(outp), "fuzz")
        finally:
            pp._apply_config()  # defensive: never leak mutated globals
        return outp.read_text(encoding="utf-8"), err.getvalue()


# ---------------------------------------------------------------------------
# KaTeX 0.16.25 parse oracle (cached, batched)
# ---------------------------------------------------------------------------

_KATEX_RT = None
_KATEX_CACHE = {}
_KATEX_CHECK = """var spans = %s;
var out = [];
for (var k = 0; k < spans.length; k++) {
  try { katex.renderToString(spans[k], {throwOnError: true, strict: "ignore"});
        out.push(1); }
  catch (e) { out.push(0); }
}
JSON.stringify(out);"""


def _katex_rt():
    """The one persistent KaTeX interpreter (created on first use)."""
    global _KATEX_RT
    if _KATEX_RT is None:
        import dukpy
        _KATEX_RT = dukpy.JSInterpreter()
        _KATEX_RT.evaljs(KATEX_JS.read_text(encoding="utf-8"))
        # deliberately-malformed fuzz spans make KaTeX console.warn-chat
        # even under strict:"ignore" (character-metrics notes); the
        # oracle is throw/no-throw only -> silence.
        # (the trailing `0;` matters: dukpy cannot marshal a function
        # as the eval result -> "Invalid Result Value")
        _KATEX_RT.evaljs("console.warn = function() {}; 0;")
    return _KATEX_RT


def katex_parseable_count(spans):
    """Number of spans KaTeX 0.16.25 renders without throwing. Duplicates are
    collapsed per call and cached across the whole session (derandomized
    examples repeat spans heavily)."""
    uniq = list(dict.fromkeys(spans))
    todo = [s for s in uniq if s not in _KATEX_CACHE]
    if todo:
        res = json.loads(_katex_rt().evaljs(_KATEX_CHECK % json.dumps(todo)))
        # strict=True: the oracle returns exactly one verdict per span; a
        # length mismatch means a broken harness and must fail loudly, not
        # silently cache fewer spans (test weakening).
        _KATEX_CACHE.update(dict(zip(todo, res, strict=True)))
    return sum(_KATEX_CACHE[s] for s in spans)


_KATEX_UCS = """var spans = %s;
var out = [];
for (var k = 0; k < spans.length; k++) {
  try { katex.renderToString(spans[k], {throwOnError: true, strict: "ignore"});
        out.push(""); }
  catch (e) { out.push(String(e && e.message ? e.message : e)); }
}
JSON.stringify(out);"""


def katex_undefined_control_sequences(spans):
    """The spans among `spans` that KaTeX 0.16.25 rejects with 'Undefined
    control sequence' — the glue class (a rewritten `\\mu` fusing with a
    following letter into `\\mum`, BUG-MU-1). Other throw kinds (double
    superscript, unexpected EOF, ...) are NOT reported: this helper exists to
    catch macro-name fusion, where a pass emitted a letter-terminated command
    with no junction guard."""
    msgs = json.loads(_katex_rt().evaljs(_KATEX_UCS % json.dumps(list(spans))))
    return [s for s, m in zip(spans, msgs, strict=True)
            if "Undefined control sequence" in m]


def math_spans(md):
    """(display + inline) math span contents, outside code — the
    test_properties extraction."""
    disp, inline = _extract_math_spans(md)
    return disp + inline


# ---------------------------------------------------------------------------
# pipe-table structural checker
# ---------------------------------------------------------------------------

_DELIM_CELL = re.compile(r":?-+:?")


def pipe_cells(line):
    """Cells of a pipe row, split on UNESCAPED | only (\\| is literal)."""
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return re.split(r"(?<!\\)\|", s)


def is_delimiter_row(line):
    cells = pipe_cells(line)
    return bool(cells) and all(_DELIM_CELL.fullmatch(c.strip()) for c in cells)


def raw_pipe_blocks(md):
    """Maximal runs of physical pipe-row lines OUTSIDE ``` fences. Unlike
    test_properties._pipe_table_blocks this must NOT go through the
    code/display chunker: a cell containing `$$…$$` is still ONE physical
    row for GFM purposes, and the chunker would split it into three."""
    blocks, cur, in_fence = [], [], False
    for ln in md.split("\n"):
        if ln.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if re.match(r"^\s*\|", ln):
            cur.append(ln)
        elif cur:
            blocks.append("\n".join(cur))
            cur = []
    if cur:
        blocks.append("\n".join(cur))
    return blocks


def pipe_block_problems(block):
    """Structural validity of an output pipe-table block. Blocks of <2 lines
    are paragraphs (not tables) -> exempt. Blocks whose 2nd line is not a
    delimiter row are leftover non-pipe shapes (grid rows survive as
    single-line blocks) -> exempt. Everything else must be a uniform table."""
    lines = block.split("\n")
    if len(lines) < 2 or not is_delimiter_row(lines[1]):
        return []
    counts = [len(pipe_cells(ln)) for ln in lines]
    probs = []
    if len(set(counts)) != 1:
        probs.append("ragged column counts %s in block:\n%s" % (counts, block))
    if not all(c.strip() for c in pipe_cells(lines[1])):
        probs.append("empty delimiter cell in:\n%s" % lines[1])
    return probs


def all_block_problems(md):
    out = []
    for block in raw_pipe_blocks(md):
        out.extend(pipe_block_problems(block))
    return out


def parity_clean_input(md):
    """Stricter 'clean' precondition for the fuzz parity invariant: the
    established global checker says balanced AND every physical line outside
    code carries an EVEN number of unescaped `$` (each `$$` = 2). Pandoc's
    markdown writer (--wrap=none) can only emit per-line-balanced math
    (literal $ is escaped `\\$`), so odd-$ lines — e.g. `$a$a$` pairing with a
    later `$$$` through the line-agnostic global checker — are out-of-contract
    input and exempt from the clean-in/clean-out guarantee."""
    if _parity_problems(md, label="fuzz-in") != "":
        return False
    in_fence = False
    for ln in md.split("\n"):
        if ln.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        stripped = re.sub(r"`[^`\n]*`", " ", ln)   # inline code: $ doesn't count
        if len(re.findall(r"(?<!\\)\$", stripped)) % 2:
            return False
    return True


# ---------------------------------------------------------------------------
# GFM batch oracle (one pandoc call per module)
# ---------------------------------------------------------------------------

def pandoc_gfm_table_check(blocks):
    """Every accumulated block must parse as a real GFM table: rc 0, empty
    stderr, and exactly one <table> element per block. Returns failure
    strings (empty list = pass). Per-block attribution only on failure."""
    blocks = list(dict.fromkeys(blocks))
    if not blocks:
        return []
    doc = "\n\n".join(blocks)
    r = subprocess.run([PANDOC, "-f", "gfm", "-t", "html"],
                       input=doc, capture_output=True, text=True,
                       timeout=60)
    fails = []
    if r.returncode != 0:
        fails.append("batch rc=%d stderr=%s" % (r.returncode, r.stderr))
    if r.stderr:
        fails.append("batch stderr=%s" % r.stderr)
    if r.stdout.count("<table") != len(blocks):
        for b in blocks:  # attribute
            rr = subprocess.run([PANDOC, "-f", "gfm", "-t", "html"],
                                input=b, capture_output=True, text=True,
                                timeout=60)
            if rr.returncode != 0 or rr.stderr or rr.stdout.count("<table") != 1:
                fails.append("block not parsed as table:\n%s" % b)
    return fails


# ---------------------------------------------------------------------------
# content-token multiset (table fuzz: no content loss modulo transforms)
# ---------------------------------------------------------------------------

def content_tokens(text):
    """Multiset of word tokens after undoing the DOCUMENTED transforms the
    pipeline may apply to tables: ``\\vert`` (cell-math pipe escape, M11/V-1),
    ``<br>`` joins (multi-line grid cells), backslash escapes (``\\|``,
    ``1\\.``, ``\\%`` …), ligature fixes (NFKC) and the Q4 µ -> ``\\mu`` rule.
    Everything else that vanishes from the output is content loss."""
    t = text.replace("\\vert", "|").replace("<br>", " ")
    t = t.replace("\\", "")
    t = unicodedata.normalize("NFKC", t)
    t = t.replace("\u03bc", "mu")          # µ (NFKC -> U+03BC) == \mu
    return Counter(re.findall(r"\w+", t))


def lost_tokens(md_in, md_out):
    """Tokens strictly more frequent in the input than the output."""
    ci, co = content_tokens(md_in), content_tokens(md_out)
    return {tok: ci[tok] - co.get(tok, 0)
            for tok in ci if ci[tok] > co.get(tok, 0)}


# convenience re-export so the fuzz modules import from one place
def parity_problems(md):
    """Clean-input parity check with the established checker; '' = balanced."""
    return _parity_problems(md, label="fuzz")


resentinelize = _resentinelize
