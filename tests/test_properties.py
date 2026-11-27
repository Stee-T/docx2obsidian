"""(b) Property tests applied to every fixture output (and to the corpus docs
when DOCX2MD_CORPUS_DIR + DOCX2MD_GATE_CONFIG are set):

  - stderr empty except the designed classes (dup_media ERROR guard,
    emf_wmf soffice WARN placeholder)
  - `$` parity outside code fences, inline-aware (adjacent inline `$A$$B$`
    is NOT a display delimiter) — reuses postprocess.check_unmatched_math
  - every pipe table parses via `pandoc -f gfm -t html` with 0 errors
  - KaTeX dual vendor (U4): 0.16.25 (vendored, via dukpy) renders every
    extracted display block and inline span with throwOnError — 0 throws
    (parity gate); 0.19.1 (vendored, `forward_compat` marker) must add no
    NEW throws vs that baseline (Obsidian 1.15.x bundle version unknown)
  - md->md double-run byte-identity (see _resentinelize note)
  - postprocess._split_outside_code_and_display round-trip join == input

The full-pipeline docx re-run identity lives in test_idempotence.py
(marker: idempotence).
"""

import contextlib
import io
import json
import re
import subprocess

import pytest

import pipeline
import postprocess as pp
from conftest import (DESIGNED_STDERR, KATEX_JS, KATEX_JS_NEW,
                      fixture_names)

NAMES = fixture_names()
HAS_DUKPY = True
try:
    import dukpy
except ImportError:  # pragma: no cover
    HAS_DUKPY = False

pytestmark = pytest.mark.property


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _pipe_table_blocks(md):
    """Maximal runs of pipe-row lines, taken from NON-code chunks only."""
    blocks = []
    for skip, chunk in pp._split_outside_code_and_display(md):
        if skip:
            continue
        cur = []
        for ln in chunk.split("\n"):
            if re.match(r"^\s*\|", ln):
                cur.append(ln)
            elif cur:
                blocks.append("\n".join(cur))
                cur = []
        if cur:
            blocks.append("\n".join(cur))
    return blocks


def _extract_math_spans(md):
    """(display, inline) math contents — the corpus-harness pattern: lone-$$
    delimited blocks (skip-chunks of the chunker) + `$...$` outside fences and
    inline code (non-skip chunks)."""
    disp, inline = [], []
    for skip, chunk in pp._split_outside_code_and_display(md):
        if skip:
            if chunk.startswith("$$") and chunk.endswith("$$") and len(chunk) > 4:
                disp.append(chunk[2:-2])
            continue
        for m in re.finditer(r"(?<!\\)\$([^$\n]+?)(?<!\\)\$", chunk):
            inline.append(m.group(1))
    return disp, inline


def _resentinelize(final_md):
    """postprocess's input contract is RAW pandoc md: pipeline cyan markers
    are the §§HL§§ sentinel there, and escape_literal_highlights must not see
    them as author text. Re-feeding a FINAL md therefore has to re-sentinel
    the restored `==` markers first — a naive re-feed would (correctly per
    its contract) escape the pipeline's own highlight markers and is NOT the
    idempotence property under test. Author-literal `==` already sits escaped
    (`=\\=`) in the final md and survives untouched."""
    return final_md.replace("==", pp.HL)


def _katex_check(spans, js_path=KATEX_JS):
    """Render every span with a vendored KaTeX bundle in one dukpy batch;
    returns list of (index, span, result)."""
    js = (js_path.read_text(encoding="utf-8")
          + "\nvar spans = " + json.dumps(spans) + """;
var out = [];
for (var k = 0; k < spans.length; k++) {
  try { katex.renderToString(spans[k], {throwOnError: true}); out.push("OK"); }
  catch (e) { out.push("THROW: " + String(e && e.message ? e.message : e)); }
}
JSON.stringify(out);""")
    return json.loads(dukpy.evaljs(js))


def _corpus_math_spans(runs_iter):
    """(spans, owners) over an iterable of Run objects."""
    spans, owners = [], []
    for name, md in runs_iter:
        d, i = _extract_math_spans(md)
        spans.extend(d + i)
        owners.extend([name] * (len(d) + len(i)))
    return spans, owners


def _parity_problems(md, label):
    buf = io.StringIO()
    with contextlib.redirect_stderr(buf):
        pp.check_unmatched_math(md, label=label)
    return buf.getvalue()


# --------------------------------------------------------------------------
# stderr classes
# --------------------------------------------------------------------------

@pytest.mark.parametrize("name", NAMES)
def test_fixture_stderr_designed(name, runs):
    err = runs[name].stderr
    if name in DESIGNED_STDERR:
        assert DESIGNED_STDERR[name] in err, err
    else:
        assert err == "", "unexpected stderr for %s:\n%s" % (name, err)


def test_corpus_stderr_empty(corpus_runs):
    if not corpus_runs:
        pytest.skip("DOCX2MD_CORPUS_DIR / DOCX2MD_GATE_CONFIG not set")
    for r in corpus_runs:
        assert r.stderr == "", "corpus doc %s stderr:\n%s" % (r.name, r.stderr)


# --------------------------------------------------------------------------
# $ parity
# --------------------------------------------------------------------------

@pytest.mark.parametrize("name", NAMES)
def test_dollar_parity(name, runs):
    if runs[name].md is None:
        pytest.skip("no md (guard fixture)")
    problem = _parity_problems(runs[name].md.decode("utf-8"), name)
    assert problem == "", problem


def test_dollar_parity_corpus(corpus_runs):
    if not corpus_runs:
        pytest.skip("DOCX2MD_CORPUS_DIR / DOCX2MD_GATE_CONFIG not set")
    for r in corpus_runs:
        problem = _parity_problems(r.md.decode("utf-8"), r.name)
        assert problem == "", "%s: %s" % (r.name, problem)


# --------------------------------------------------------------------------
# pipe tables
# --------------------------------------------------------------------------

@pytest.mark.parametrize("name", NAMES)
def test_pipe_tables_parse(name, runs):
    if runs[name].md is None:
        pytest.skip("no md (guard fixture)")
    md = runs[name].md.decode("utf-8")
    for block in _pipe_table_blocks(md):
        r = subprocess.run(["pandoc", "-f", "gfm", "-t", "html"],
                           input=block, capture_output=True, text=True)
        assert r.returncode == 0, "%s table rc=%d:\n%s\n%s" % (name, r.returncode, block, r.stderr)
        assert r.stderr == "", "%s table warnings:\n%s\n%s" % (name, block, r.stderr)


def test_pipe_tables_parse_corpus(corpus_runs):
    if not corpus_runs:
        pytest.skip("DOCX2MD_CORPUS_DIR / DOCX2MD_GATE_CONFIG not set")
    for r in corpus_runs:
        for block in _pipe_table_blocks(r.md.decode("utf-8")):
            res = subprocess.run(["pandoc", "-f", "gfm", "-t", "html"],
                                 input=block, capture_output=True, text=True)
            assert res.returncode == 0 and res.stderr == "", \
                "%s table failed:\n%s\n%s" % (r.name, block, res.stderr)


# --------------------------------------------------------------------------
# KaTeX
# --------------------------------------------------------------------------
# DUAL-BUNDLE CONTRACT (U4):
#   * katex-0.16.25.min.js is the PARITY GATE — the bundle Obsidian 1.14.5
#     shipped. Every extracted span must render with throwOnError: 0 throws.
#   * katex-0.19.1.min.js is the FORWARD-COMPAT probe — current upstream
#     KaTeX. The user's Obsidian 1.15.1 no longer exposes the bundled version
#     in its asar ([[unsure]] what 1.15.x ships), so a span that throws on
#     0.19.1 but NOT on 0.16.25 is a regression signal for a future Obsidian
#     bump and fails the `forward_compat` test. Spans that throw on BOTH are
#     already the primary gate's business (handled/known), not new-throw
#     deltas — the forward-compat test stays silent on those.

@pytest.mark.skipif(not HAS_DUKPY, reason="dukpy not installed")
@pytest.mark.skipif(not KATEX_JS.exists(), reason="vendored KaTeX missing")
def test_katex_fixtures(runs):
    spans, owners = _corpus_math_spans(
        (n, runs[n].md.decode("utf-8")) for n in NAMES if runs[n].md is not None)
    assert spans, "no math spans found"
    results = _katex_check(spans)
    bad = [(owners[k], spans[k], res) for k, res in enumerate(results)
           if res != "OK"]
    assert not bad, "KaTeX throws:\n" + "\n".join(repr(b) for b in bad[:10])


@pytest.mark.skipif(not HAS_DUKPY, reason="dukpy not installed")
@pytest.mark.skipif(not KATEX_JS.exists(), reason="vendored KaTeX missing")
def test_katex_corpus(corpus_runs):
    if not corpus_runs:
        pytest.skip("DOCX2MD_CORPUS_DIR / DOCX2MD_GATE_CONFIG not set")
    spans, owners = _corpus_math_spans(
        (r.name, r.md.decode("utf-8")) for r in corpus_runs)
    if not spans:
        pytest.skip("no math spans in corpus sample")
    results = _katex_check(spans)
    bad = [(owners[k], spans[k][:80], res) for k, res in enumerate(results)
           if res != "OK"]
    assert not bad, "KaTeX throws:\n" + "\n".join(repr(b) for b in bad[:10])


def _new_throw_delta(spans, owners):
    """Spans that render OK on the 0.16.25 parity bundle but THROW on 0.19.1."""
    base = _katex_check(spans, KATEX_JS)
    new = _katex_check(spans, KATEX_JS_NEW)
    return [(owners[k], spans[k], new[k]) for k in range(len(spans))
            if base[k] == "OK" and new[k] != "OK"]


@pytest.mark.skipif(not HAS_DUKPY, reason="dukpy not installed")
@pytest.mark.skipif(not KATEX_JS.exists(), reason="vendored KaTeX missing")
@pytest.mark.skipif(not KATEX_JS_NEW.exists(),
                    reason="vendored KaTeX 0.19.1 missing")
@pytest.mark.forward_compat
def test_katex_forward_compat_fixtures(runs):
    """No fixture math span may newly break on KaTeX 0.19.1 (vs the 0.16.25
    baseline). Failure output = the new-throw list."""
    spans, owners = _corpus_math_spans(
        (n, runs[n].md.decode("utf-8")) for n in NAMES if runs[n].md is not None)
    assert spans, "no math spans found"
    delta = _new_throw_delta(spans, owners)
    assert not delta, ("KaTeX 0.19.1 NEW throws (OK on 0.16.25):\n"
                       + "\n".join(repr(d) for d in delta[:20]))


@pytest.mark.skipif(not HAS_DUKPY, reason="dukpy not installed")
@pytest.mark.skipif(not KATEX_JS.exists(), reason="vendored KaTeX missing")
@pytest.mark.skipif(not KATEX_JS_NEW.exists(),
                    reason="vendored KaTeX 0.19.1 missing")
@pytest.mark.forward_compat
def test_katex_forward_compat_corpus(corpus_runs):
    if not corpus_runs:
        pytest.skip("DOCX2MD_CORPUS_DIR / DOCX2MD_GATE_CONFIG not set")
    spans, owners = _corpus_math_spans(
        (r.name, r.md.decode("utf-8")) for r in corpus_runs)
    if not spans:
        pytest.skip("no math spans in corpus sample")
    delta = _new_throw_delta(spans, owners)
    assert not delta, ("KaTeX 0.19.1 NEW throws (OK on 0.16.25):\n"
                       + "\n".join(repr(d) for d in delta[:20]))


# --------------------------------------------------------------------------
# md -> md double-run
# --------------------------------------------------------------------------
# SCOPE NOTE (P3 finding, reported to orchestrator): the md->md re-feed is
# asserted on FIXTURE outputs only. Re-feeding a FINAL md through postprocess
# is contract-stable for the 26 fixtures (with the §§HL§§ re-sentinelization
# above), but on the private corpus it is NOT: the raw-md -> final-md passes
# (hard-break joining, annotation toggle->space glue, control-space handling)
# are not all fixed points of their own output shapes — e.g. an inline span
# `$\ X$` produced by fix_latex loses its leading `\ ` when re-fed through
# fix_inline_math's delimiter rule. The release-relevant double-run property
# is FULL-PIPELINE re-run identity (docx -> md twice), which holds (P2 gate;
# test_idempotence.py for fixtures) because the raw md never changes.


@pytest.mark.parametrize("name", NAMES)
def test_md_to_md_idempotence(name, runs, tmp_path):
    run = runs[name]
    if run.md is None:
        pytest.skip("no md (guard fixture)")
    once = run.md.decode("utf-8")
    twice = pipeline.postprocess_md(
        _resentinelize(once), tmp_path / name, name)
    assert twice == once


# --------------------------------------------------------------------------
# chunking invariants
# --------------------------------------------------------------------------

@pytest.mark.parametrize("name", NAMES)
def test_chunk_roundtrip(name, runs):
    if runs[name].md is None:
        pytest.skip("no md (guard fixture)")
    md = runs[name].md.decode("utf-8")
    chunks = pp._split_outside_code_and_display(md)
    assert "".join(t for _, t in chunks) == md


def test_chunk_roundtrip_corpus(corpus_runs):
    if not corpus_runs:
        pytest.skip("DOCX2MD_CORPUS_DIR / DOCX2MD_GATE_CONFIG not set")
    for r in corpus_runs:
        md = r.md.decode("utf-8")
        assert "".join(t for _, t in pp._split_outside_code_and_display(md)) == md
