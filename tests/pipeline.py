"""Pipeline harness: run the three converter stages directly on the python
modules (NOT via convert_all.py — the orchestrator is not a test dependency).

Stages (mirrors convert_all.py's convert_one() logic, minus the process
spawning):
  1. preprocess_docx.py  docx -> docx (XML rewrite)
  2. pandoc              pre.docx -> raw md (-t markdown --wrap=none
                         --lua-filter=fence.lua --extract-media)
  2b. EMF/WMF -> PNG     via soffice at extract time (W-S1 mirror)
  2c. duplicate-media-basename guard (R4-6 mirror, fail-loud)
  3. postprocess.py      raw md -> Obsidian md

Returns a Run with the final md bytes, the raw pandoc md (for md->md
idempotence), the sorted asset filename list and the combined stderr.
Stdlib only; no network.
"""

import os
import shutil
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
REPO = TESTS_DIR.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

import config as _config  # noqa: E402  (repo-root module)

PANDOC = shutil.which("pandoc") or "pandoc"
FENCE_LUA = REPO / "fence.lua"


def file_url(path):
    """file:// URL for a local path — same rule as convert_all.file_url (kept
    local: this harness must not import the orchestrator). as_uri() is identical
    to `"file://" + str(abs path)` on POSIX and correct on Windows."""
    p = Path(path)
    try:
        return p.as_uri()
    except ValueError:
        return "file://" + str(p)


@dataclass
class Run:
    name: str
    rc: int
    stderr: str
    md: "bytes | None"          # final postprocessed markdown (None if skipped)
    raw_md: str                 # pandoc output before postprocess ("" if N/A)
    assets: "list[str]" = field(default_factory=list)  # rel. to assets root
    outdir: "Path | None" = None


def _stage(cmd, env=None, timeout=300):
    r = subprocess.run(cmd, capture_output=True, text=True, env=env,
                       timeout=timeout)
    return r.returncode, r.stderr


def run_pipeline(docx, workdir, config_path=None):
    """Run all three stages on one .docx into `workdir`. `config_path` is an
    optional JSON config file (deep-merged over DEFAULTS, same contract as the
    CLI --config flag). Never touches anything outside `workdir`."""
    docx = Path(docx)
    workdir = Path(workdir)
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True)
    base = docx.stem
    cfg = _config.load(str(config_path) if config_path else None)
    cfg_args = ["--config", str(config_path)] if config_path else []
    err = []

    # -- stage 1: preprocess ------------------------------------------------
    pre = workdir / "pre.docx"
    rc, e = _stage([sys.executable, str(REPO / "preprocess_docx.py")]
                   + cfg_args + [str(docx), str(pre)])
    err.append(e)
    if rc != 0:
        return Run(base, rc, "".join(err), None, "", [], workdir / "out")

    # -- stage 2: pandoc ------------------------------------------------------
    media = workdir / "media"
    raw = workdir / "raw.md"
    env = dict(os.environ, DOCX2MD_CODE_LANG=str(cfg["code"]["fence_language"]))
    rc, e = _stage([PANDOC, str(pre), "-t", "markdown", "--wrap=none",
                    "--lua-filter=" + str(FENCE_LUA),
                    "--extract-media=" + str(media),
                    "-o", str(raw)], env=env)
    err.append(e)
    if rc != 0:
        return Run(base, rc, "".join(err), None, "", [], workdir / "out")
    raw_md = raw.read_text(encoding="utf-8")

    # -- stage 2b: EMF/WMF -> PNG at extract time (W-S1 mirror) --------------
    if cfg["media"]["convert_metafiles"] and media.is_dir():
        metas = sorted(p for p in media.rglob("*")
                       if p.suffix.lower() in (".emf", ".wmf"))
        if metas:
            soffice = str(cfg["media"]["soffice_binary"])
            if shutil.which(soffice) is None:
                err.append("WARN: %s not found — %d EMF/WMF metafile(s) "
                           "kept unconverted [%s]\n" % (soffice, len(metas), base))
            else:
                conv = []
                for mf in metas:
                    if mf.with_suffix(".png").exists():
                        err.append("WARN: kept metafile %s unconverted — %s.png "
                                   "already exists [%s]\n" % (mf.name, mf.stem, base))
                    else:
                        conv.append(mf)
                if conv:
                    subprocess.run(
                        [soffice, "--headless",
                         "-env:UserInstallation=" + file_url(workdir / "lo"),
                         "--convert-to", "png", "--outdir", str(conv[0].parent)]
                        + [str(m) for m in conv],
                        capture_output=True, text=True,
                        timeout=180)
                    pairs = []
                    for mf in conv:
                        png = mf.with_suffix(".png")
                        if png.exists() and png.stat().st_size > 0:
                            mf.unlink()
                            pairs.append((mf.name, png.name))
                        else:
                            err.append("WARN: %s could not convert %s — kept "
                                       "metafile [%s]\n" % (soffice, mf.name, base))
                    if pairs:
                        for old, new in pairs:
                            raw_md = raw_md.replace(old, new)
                        raw.write_text(raw_md, encoding="utf-8")

    # -- stage 2c: duplicate-basename guard (R4-6 mirror, fail-loud) ---------
    files = sorted(p for p in media.rglob("*") if p.is_file()) \
        if media.is_dir() else []
    counts = Counter(p.name for p in files)
    if any(c > 1 for c in counts.values()):
        err.append("ERROR: duplicate media basenames in %s's extracted "
                   "media dir\n" % base)
        return Run(base, 1, "".join(err), None, raw_md, [], workdir / "out")

    # -- media -> assets/<note>/ (or flat) ------------------------------------
    outdir = workdir / "out"
    outdir.mkdir(parents=True, exist_ok=True)
    assets_root = outdir / str(cfg["media"]["assets_folder"])
    qualified = cfg["media"]["per_note_subfolder"]
    dest = assets_root / base if qualified else assets_root
    if files:
        dest.mkdir(parents=True, exist_ok=True)
    for p in files:
        shutil.move(str(p), str(dest / p.name))
    assets = sorted((base + "/" if qualified else "") + p.name for p in files)

    # -- stage 3: postprocess --------------------------------------------------
    final = outdir / (base + ".md")
    rc, e = _stage([sys.executable, str(REPO / "postprocess.py")]
                   + cfg_args + [str(raw), str(final), base])
    err.append(e)
    md = final.read_bytes() if final.exists() else None
    return Run(base, rc, "".join(err), md, raw_md, assets, outdir)


def postprocess_md(md_text, workdir, name, config_path=None):
    """Run stage 3 alone on a markdown string; returns the output text."""
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    inp = workdir / (name + ".in.md")
    outp = workdir / (name + ".out.md")
    inp.write_text(md_text, encoding="utf-8")
    cfg_args = ["--config", str(config_path)] if config_path else []
    rc, e = _stage([sys.executable, str(REPO / "postprocess.py")]
                   + cfg_args + [str(inp), str(outp), name])
    if rc != 0:
        raise RuntimeError("postprocess failed rc=%d: %s" % (rc, e))
    return outp.read_text(encoding="utf-8")
