#!/usr/bin/env python3
r"""Reproducible competitive comparison: docx2obsidian vs pandoc-raw vs
Microsoft MarkItDown vs mammoth, on the synthetic showcase docs in demo/docs/.

For every demo document this runs all four converters, stores each output
under demo/output/<doc>/<converter>.md, and measures a scorecard against the
ground-truth manifest the showcase generator wrote (demo/docs/manifest.json).
Metrics are GRADED: the unit of measurement is the object (table, math region,
link, comment, colour run, vertAlign run), not the document, so a converter
that handles some objects of a class and not others scores an intermediate
percentage instead of an all-or-nothing 0 %/100 %.

  katex_parseable_pct   share of extracted $…$/$$…$$ spans that KaTeX
                        (vendored 0.16.25, throwOnError) parses without a throw
  math_preserved_pct    math spans present in output vs OMML objects in source
                        (a span that fails to pair, e.g. pandoc's `$x\$`,
                        counts as lost)
  math_semantics_pct    ground-truth semantic markers found / total markers
                        (e.g. mathbb{P}; "a|b" means either spelling counts)
  math_jam_free         no `$$$`/`$$$$` delimiter jams outside code fences
  gfm_tables_pct        source tables that arrived as valid GFM pipe tables:
                        header + separator + every body row pipe-balanced
  colour_markers_pct    colour-semantics markers (==/**/~~/*) matching ground
                        truth, per coloured run
  code_fences_pct       expected ``` fences detected / expected blocks
  pseudo_callouts_pct   expected Obsidian [!pseudo] callouts detected
  wikilinks_pct         internal links emitted as [[#Heading]] resolving to a
                        heading that exists in the same output, over the total
                        internal links INCLUDING dangling bookmarks (no
                        converter can resolve those; they count for everyone)
  comments_pct          Word comment bodies preserved in the output, per comment
  toc_clean             cached TOC field entries absent from the output
  tracked_ok            tracked insertions present AND deletions gone
  hardbreaks_pct        w:cr hard breaks kept as separate lines (not glued),
                        per break pair
  ordinals_clean_pct    Word vertAlign objects handled per object: superscript
                        ordinals de-superscripted (1st, not 1^st^) AND genuine
                        super/subscripts preserved (m<sup>2</sup> or m^2^);
                        flattening every superscript no longer scores 100 %

Competitor installation is isolated: a throwaway venv (default
$TMPDIR/docx2obsidian-comp-env) created automatically on first run with uv
(if available) or python -m venv + pip. Nothing is installed into the system
python. pandoc-raw uses the same pandoc binary as docx2obsidian's internal
stage (PATH by default, --pandoc to override) so the comparison is fair.
lxml is pinned < 6: markitdown 0.1.9's docx pre-pass re-serializes document.xml
through BeautifulSoup, and lxml 6 drops the namespace prefixes in that round
trip, making markitdown fail on every docx. We measure the working
configuration (same reasoning as the markitdown[docx] extra above).

Usage:
  python3 scripts/make_comparison.py [--pandoc PATH] [--venv PATH]
                                     [--setup] [--skip-competitors]

Stdlib + subprocess only (KaTeX parsing is delegated to a dukpy subprocess
when dukpy is importable; otherwise that one metric reports null and the
rest of the scorecard is unaffected).
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DOCS_DIR = REPO / "demo" / "docs"
MANIFEST = DOCS_DIR / "manifest.json"
OUT_ROOT = REPO / "demo" / "output"
SCORE_PATH = REPO / "demo" / "SCORECARD.json"
KATEX_JS = REPO / "tests" / "vendor" / "katex-0.16.25.min.js"
CONVERTERS = ["pandoc-raw", "markitdown", "mammoth", "docx2obsidian"]

# --------------------------------------------------------------------------
# competitor venv bootstrap
# --------------------------------------------------------------------------
def default_venv():
    return Path(tempfile.gettempdir()) / "docx2obsidian-comp-env"


def venv_python(venv):
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def setup_venv(venv):
    """Create the isolated competitor venv (markitdown + mammoth + markdownify).
    Prefers uv (can fetch a wheel-friendly CPython); falls back to system venv+pip."""
    uv = shutil.which("uv") or (Path.home() / ".local/bin/uv")
    py = venv_python(venv)
    # markitdown[docx] matters: the extra pulls lxml, without which markitdown
    # SILENTLY drops every OMML equation (verified — bare markitdown emits
    # prose with the math removed). We measure the capable configuration.
    # lxml is pinned < 6: markitdown 0.1.9 re-serializes document.xml through
    # BeautifulSoup during its OMML pre-pass, and lxml 6 drops the namespace
    # prefixes in that round trip, so markitdown then fails on EVERY docx with
    # an ExpatError. Measuring that would say nothing about markitdown itself.
    pkgs = ["markitdown[docx]", "mammoth", "markdownify", "lxml<6"]
    if Path(uv).exists():
        subprocess.run([str(uv), "venv", "--python", "3.12", str(venv)], check=True)
        subprocess.run([str(uv), "pip", "install", "--python", str(py), *pkgs],
                       check=True)
    else:
        subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
        pip = venv / ("Scripts/pip.exe" if os.name == "nt" else "bin/pip")
        subprocess.run([str(pip), "install", "-q", "--upgrade", "pip"], check=True)
        subprocess.run([str(pip), "install", "-q", *pkgs], check=True)


def competitor_versions(venv):
    code = ("import json,importlib.metadata as m;"
            "print(json.dumps({k: m.version(k) for k in "
            "['markitdown','mammoth','markdownify','lxml','beautifulsoup4']}))")
    try:
        r = subprocess.run([str(venv_python(venv)), "-c", code],
                           capture_output=True, text=True, check=True)
        return json.loads(r.stdout)
    except Exception:
        return {}


# --------------------------------------------------------------------------
# converters
# --------------------------------------------------------------------------
def run_pandoc_raw(pandoc, docx):
    r = subprocess.run([pandoc, str(docx), "-t", "markdown", "--wrap=none"],
                       capture_output=True, text=True, check=True)
    return r.stdout


MARKITDOWN_SRC = (
    "import sys; from markitdown import MarkItDown; "
    "sys.stdout.write(MarkItDown().convert(sys.argv[1]).text_content)")

MAMMOTH_SRC = (
    "import sys, mammoth; "
    "sys.stdout.write(mammoth.convert_to_markdown(open(sys.argv[1],'rb')).value)")


def run_in_venv(venv, src, docx):
    r = subprocess.run([str(venv_python(venv)), "-c", src, str(docx)],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"competitor failed on {docx.name}: "
                           f"{r.stderr.strip().splitlines()[-1][:160]}")
    return r.stdout


def run_docx2obsidian(docx, pandoc=None):
    """Full public pipeline on default config (the shipped behaviour)."""
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "src"
        src.mkdir()
        shutil.copy(docx, src / docx.name)
        out = Path(td) / "out"
        cmd = [sys.executable, str(REPO / "convert_all.py"), str(src), str(out)]
        if pandoc:
            cmd += ["--pandoc", pandoc]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"convert_all.py failed: {r.stderr[-400:]}")
        return (out / (docx.stem + ".md")).read_text(encoding="utf-8")


# --------------------------------------------------------------------------
# measurement helpers
# --------------------------------------------------------------------------
FENCE_RE = re.compile(r"^(?:`{3,}|~{3,}).*$\n(?:.*\n)*?^(?:`{3,}|~{3,})\s*$",
                      re.M)


def strip_fences(md):
    return FENCE_RE.sub("\n", md)


def extract_math(md):
    """[(kind, latex)] — display $$…$$ first (non-greedy, so jammed
    `$$a$$$$b$$` yields two spans), then inline $…$ on the residue."""
    spans = []
    def grab(m):
        spans.append(("display", m.group(1)))
        return " "
    rest = re.sub(r"\$\$(.+?)\$\$", grab, md, flags=re.S)
    for m in re.finditer(r"(?<![\\$])\$(?![\s$])((?:[^$\\\n]|\\.)+?)(?<![\s\\])\$(?!\$)", rest):
        spans.append(("inline", m.group(1)))
    return spans


KATEX_PROBE_SRC = r'''
import json, sys
try:
    import dukpy
except Exception:
    print("NO_DUKPY")
    sys.exit(0)
spans = json.load(open(sys.argv[1], encoding="utf-8"))
js = open(sys.argv[2], encoding="utf-8").read()
script = js + "\nvar spans = " + json.dumps(spans) + """
;var out = [];
for (var k = 0; k < spans.length; k++) {
  try { katex.renderToString(spans[k], {throwOnError: true}); out.push(1); }
  catch (e) { out.push(0); }
}
JSON.stringify(out);"""
print(dukpy.evaljs(script))
'''


def katex_parse_flags(spans):
    """[bool] per span via dukpy + vendored KaTeX; None if dukpy unavailable."""
    if not spans:
        return []
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False,
                                     encoding="utf-8") as tf:
        json.dump(spans, tf)
        path = tf.name
    try:
        r = subprocess.run([sys.executable, "-c", KATEX_PROBE_SRC, path,
                            str(KATEX_JS)], capture_output=True, text=True)
        if r.stdout.strip() == "NO_DUKPY" or r.returncode != 0:
            return None
        return [bool(x) for x in json.loads(r.stdout)]
    finally:
        os.unlink(path)


GFM_SEP_RE = re.compile(r"^\s*\|?[\s:|-]+\|[\s:|-]*$")


def _pipes(row):
    """Column-separator pipes in a table row (escaped \\| does not count)."""
    return len(re.findall(r"(?<!\\)\|", row))


def gfm_tables(md):
    """Count valid GFM pipe tables: header + separator with balanced pipes,
    and every body row with the same pipe count as the header. A row whose
    cell text contains an unescaped `|` (markitdown) breaks the table."""
    md = strip_fences(md)
    lines = md.split("\n")
    count = i = 0
    while i + 1 < len(lines):
        head, sep = lines[i].strip(), lines[i + 1].strip()
        if (head.startswith("|") and _pipes(head) >= 2
                and GFM_SEP_RE.match(sep) and "-" in sep and "|" in sep
                and _pipes(head) == _pipes(sep)):
            j = i + 2
            ok = True
            while j < len(lines) and lines[j].strip().startswith("|"):
                if _pipes(lines[j].strip()) != _pipes(head):
                    ok = False
                    break
                j += 1
            if ok:
                count += 1
            i = j
            continue
        i += 1
    return count


def pct(found, expected):
    return None if not expected else round(100.0 * min(found, expected) / expected, 1)


def colour_found(md, truth_colors):
    found = 0
    total = 0
    wrap = {
        "highlight": lambda t: f"=={t}==",
        "bold": lambda t: f"**{t}**",
        "strike": lambda t: f"~~{t}~~",
        "italic": lambda t: rf"(?<!\*)\*{re.escape(t)}\*(?!\*)",
    }
    for cls, texts in truth_colors.items():
        for t in texts:
            total += 1
            pat = wrap[cls](t)
            if re.search(pat, md) if cls == "italic" else (pat in md):
                found += 1
    return found, total


def headings_of(md):
    return {re.sub(r"^\s*#{1,6}\s+|\s*\{.*\}\s*$", "", ln).strip()
            for ln in md.split("\n") if re.match(r"^\s*#{1,6}\s", ln)}


def wikilinks_found(md, expected_texts):
    heads = headings_of(md)
    found = 0
    for text in expected_texts:
        for m in re.finditer(r"\[\[#([^\]|]+)(?:\|([^\]]+))?\]\]", md):
            target, label = m.group(1).strip(), (m.group(2) or m.group(1)).strip()
            if label == text and target in heads:
                found += 1
                break
    return found


def score_doc(md, truth):
    s = {}
    plain = md.replace("\\", "")   # escape-agnostic substring checks
    # (mammoth/markitdown-style backslash escaping must not fake a "missing" string)
    spans = extract_math(strip_fences(md))
    expected_math = truth.get("math_objects", 0)
    if expected_math:
        s["math_preserved_pct"] = pct(len(spans), expected_math)
        flags = katex_parse_flags([t for _, t in spans])
        s["katex_parseable_pct"] = (None if (flags is None or not spans)
                                    else round(100.0 * sum(flags) / len(flags), 1))
        sem = truth.get("math_semantics", [])
        if sem:
            # escape-agnostic; "a|b" lists acceptable alternative spellings
            # of the same semantic marker (e.g. \bar{AB} vs \overline{AB})
            found = sum(any(alt.replace("\\", "") in plain
                            for alt in marker.split("|"))
                        for marker in sem)
            s["math_semantics_pct"] = pct(found, len(sem))
        s["math_jam_free"] = not re.search(r"\$\$\$", strip_fences(md))
    if truth.get("tables"):
        s["gfm_tables_pct"] = pct(gfm_tables(md), truth["tables"])
    if truth.get("colors"):
        f, t = colour_found(md, truth["colors"])
        s["colour_markers_pct"] = pct(f, t)
    if truth.get("fences"):
        s["code_fences_pct"] = pct(len(re.findall(r"^```", md, re.M)) // 2,
                                   truth["fences"])
    if truth.get("pseudo_callouts"):
        s["pseudo_callouts_pct"] = pct(md.count("[!pseudo]"),
                                       truth["pseudo_callouts"])
    if truth.get("wikilinks") or truth.get("dangling_links"):
        # denominator: every internal link in the source, dangling included
        # (a bookmark with no heading resolves in no converter; docx2obsidian
        # leaves those as plain markdown links, see README limitations)
        total = len(truth.get("wikilinks", [])) + len(truth.get("dangling_links", []))
        s["wikilinks_pct"] = pct(wikilinks_found(md, truth.get("wikilinks", [])),
                                 total)
    if truth.get("comments"):
        s["comments_pct"] = pct(sum(c in plain for c in truth["comments"]),
                                len(truth["comments"]))
    if truth.get("toc_entries"):
        s["toc_clean"] = not any(t in md for t in truth["toc_entries"])
    tr = truth.get("tracked")
    if tr:
        s["tracked_ok"] = (all(x in plain for x in tr["inserted"])
                           and not any(x in plain for x in tr["deleted"]))
    if truth.get("hardbreaks"):
        lines = [ln.strip() for ln in md.split("\n")]
        found = 0
        for a, b in truth["hardbreaks"]:
            glued = any(a in ln and b in ln for ln in lines)
            split = any(lines[i] == a and i + 1 < len(lines) and lines[i + 1] == b
                        for i in range(len(lines)))
            if split and not glued:
                found += 1
        s["hardbreaks_pct"] = pct(found, len(truth["hardbreaks"]))
    if (truth.get("ordinals") or truth.get("superscripts")
            or truth.get("subscripts")):
        # graded per vertAlign object: ordinals must be de-superscripted,
        # genuine super/subscripts must SURVIVE as superscript markup
        # (HTML <sup>/<sub> or pandoc ^..^/~..~); flattening them to plain
        # text (mammoth/markitdown) no longer earns the point
        found = total = 0
        for o in truth.get("ordinals", []):
            total += 1
            if o in plain and f"{o[0]}^{o[1:]}^" not in md:
                found += 1
        for base, sfx in truth.get("superscripts", []):
            total += 1
            if (f"{base}<sup>{sfx}</sup>" in md or f"{base}^{sfx}^" in md
                    or f"{base}^{{{sfx}}}^" in md):
                found += 1
        for base, sfx in truth.get("subscripts", []):
            total += 1
            if (f"{base}<sub>{sfx}</sub>" in md or f"{base}~{sfx}~" in md):
                found += 1
        s["ordinals_clean_pct"] = pct(found, total)
    return s


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(
        description="Measure docx2obsidian vs pandoc-raw / MarkItDown / mammoth "
                    "on the synthetic demo/docs showcase set.")
    ap.add_argument("--pandoc", default=None,
                    help="pandoc binary for BOTH pandoc-raw and docx2obsidian "
                         "(default: first pandoc on PATH)")
    ap.add_argument("--venv", default=None,
                    help="competitor venv location (default: $TMPDIR/"
                         "docx2obsidian-comp-env, auto-created on first run)")
    ap.add_argument("--setup", action="store_true",
                    help="(re)create the competitor venv and exit")
    ap.add_argument("--skip-competitors", action="store_true",
                    help="only run pandoc-raw + docx2obsidian (no venv needed)")
    args = ap.parse_args()

    pandoc = args.pandoc or shutil.which("pandoc")
    if not pandoc:
        sys.exit("error: no pandoc on PATH (use --pandoc PATH or "
                 "python3 convert_all.py --install-pandoc)")
    pandoc_ver = subprocess.run([pandoc, "--version"], capture_output=True,
                                text=True).stdout.splitlines()[0]
    venv = Path(args.venv) if args.venv else default_venv()
    if args.setup:
        setup_venv(venv)
        print(f"competitor venv ready: {venv}")
        return 0
    if not venv_python(venv).exists():
        print(f"first run: creating competitor venv at {venv} ...")
        setup_venv(venv)
    versions = competitor_versions(venv)

    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    docs = sorted(p for p in DOCS_DIR.glob("*.docx"))
    if not docs:
        sys.exit(f"error: no showcase docs in {DOCS_DIR} (run demo/gen/gen_showcase.py)")

    results = {}
    for docx in docs:
        name = docx.stem
        truth = manifest.get(name, {})
        outs = {
            "pandoc-raw": run_pandoc_raw(pandoc, docx),
            "docx2obsidian": run_docx2obsidian(docx, args.pandoc),
        }
        if not args.skip_competitors:
            outs["markitdown"] = run_in_venv(venv, MARKITDOWN_SRC, docx)
            outs["mammoth"] = run_in_venv(venv, MAMMOTH_SRC, docx)
        per_doc = {}
        for conv, md in outs.items():
            outdir = OUT_ROOT / name
            outdir.mkdir(parents=True, exist_ok=True)
            (outdir / f"{conv}.md").write_text(md, encoding="utf-8")
            per_doc[conv] = score_doc(md, truth)
        results[name] = per_doc
        print(f"scored {name}")

    # headline: mean of each metric across docs where it applies
    headline = {}
    for conv in CONVERTERS:
        acc = {}
        for per_doc in results.values():
            if conv not in per_doc:
                continue
            for k, v in per_doc[conv].items():
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    acc.setdefault(k, []).append(v)
        headline[conv] = {k: round(sum(v) / len(v), 1) for k, v in sorted(acc.items())}

    score = {
        "environment": {
            "pandoc": pandoc_ver,
            "python": sys.version.split()[0],
            "katex": "0.16.25 (vendored, throwOnError)",
            "competitors": versions,
        },
        "docs": results,
        "headline": headline,
    }
    SCORE_PATH.write_text(json.dumps(score, indent=2, sort_keys=True) + "\n",
                          encoding="utf-8")

    # console table
    metrics = sorted({k for per_doc in results.values()
                      for sc in per_doc.values() for k in sc})
    convs = [c for c in CONVERTERS if c in next(iter(results.values()))]
    w = 22
    print()
    print(f"{'doc / metric':<{w}}" + "".join(f"{c:>{18}}" for c in convs))
    print("-" * (w + 18 * len(convs)))
    for name in results:
        for m in metrics:
            vals = [results[name].get(c, {}).get(m) for c in convs]
            if all(v is None for v in vals):
                continue
            row = f"{name[:10]}/{m.replace('_pct','')}"
            print(f"{row:<{w}}" + "".join(
                f"{('n/a' if v is None else (f'{v:.0f}%' if isinstance(v,(int,float)) and not isinstance(v,bool) else ('yes' if v else 'NO'))):>{18}}"
                for v in vals))
    print()
    print("HEADLINE (mean across docs)")
    print(f"{'metric':<{w}}" + "".join(f"{c:>{18}}" for c in convs))
    for m in metrics:
        vals = [headline[c].get(m) for c in convs]
        if all(v is None for v in vals):
            continue
        print(f"{m.replace('_pct',''):<{w}}" + "".join(
            f"{('n/a' if v is None else f'{v:.0f}%'):>{18}}" for v in vals))
    print(f"\nwrote {SCORE_PATH.relative_to(REPO)} + outputs under "
          f"{OUT_ROOT.relative_to(REPO)}/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
