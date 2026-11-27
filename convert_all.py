#!/usr/bin/env python3
"""
Batch orchestrator: convert a folder of .docx into an Obsidian vault.

Usage:
    python3 convert_all.py SRC VAULT [--config PATH] [--pandoc PATH]
                           [--install-pandoc] [--version]

Stdlib-only, OS-agnostic port of the bash orchestrator it replaces (that script
is gone; this file is now the only entry point). The behaviour contract is that
script, stage for stage and message for message: same order, same stdout/stderr
text, same per-file isolation (a failing document is reported and skipped, the
run continues, exit status stays 0), same fatal checks. Only the shell
constructs were replaced by python equivalents, so the pipeline needs no
bash / mktemp / find / sort / uniq / stat / mv and runs unchanged on Windows:

    mktemp -d + trap 'rm -rf'     -> tempfile.mkdtemp + shutil.rmtree (finally)
    command -v X                  -> shutil.which(X)
    eval "$(config.py --emit-env)" -> build_env(cfg) from config.ENV_KNOBS
    find -type f -iname '*.emf'   -> Path.rglob + suffix.lower() test
    find|sort|uniq -d             -> collections.Counter over basenames
    mv -f                         -> unlink-if-exists + shutil.move
    python3 script.py             -> [sys.executable, ...] subprocess, no shell
    "$SRC"/*.docx glob            -> sorted(Path(src).glob("*.docx"))

`--install-pandoc` is the one addition over the shell script: it bootstraps the
pandoc release pinned in config.py (download -> SHA256 verify -> extract into a
user-local tool dir, no sudo) when the resolved pandoc is missing or is not the
pinned version.

fence.lua is NOT replaced: pandoc bundles Lua, so the filter stays a plain file
argument and keeps reading DOCX2MD_CODE_LANG from the environment (exported
here exactly as the shell exported it from the config).
"""

import argparse
import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request
import zipfile
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import config as _config  # noqa: E402  (repo-root module)

USAGE = """usage: convert_all.py SRC VAULT [--config PATH] [--pandoc PATH] [--install-pandoc] [--version]

Convert every .docx in SRC to Obsidian markdown in VAULT (media in
VAULT/<media.assets_folder>).

  SRC, VAULT        source folder / target vault folder (defaults: ./docx, ./vault)
  --config PATH     JSON convention config, deep-merged over config.py DEFAULTS
  --pandoc PATH     pandoc binary to use (default: first `pandoc` on PATH)
  --install-pandoc  if the resolved pandoc is missing or is not the pinned
                    version, download + SHA256-verify + extract the pinned
                    release into a user-local tool folder and use it
  --version         print version and exit
"""

METAFILE_SUFFIXES = (".emf", ".wmf")  # W-S1: EMF/WMF do not render in Obsidian


def _err(msg):
    """echo ... >&2"""
    try:
        print(msg, file=sys.stderr)
    except BrokenPipeError:
        _sigpipe()


def _out(msg):
    """echo ... — flushed, so the orchestrator's progress lines stay
    interleaved with the stages' own stdout (bash wrote straight to the fd;
    a buffered python parent would flush them all at exit)."""
    try:
        print(msg, flush=True)
    except BrokenPipeError:
        _sigpipe()


def _sigpipe():
    """Reader went away (`convert_all.py … | head`): bash would have died on
    SIGPIPE here — reproduce that status instead of a python traceback. The
    caller's `finally` still removes the temp dir."""
    for stream in (sys.stdout, sys.stderr):
        try:
            fd = os.open(os.devnull, os.O_WRONLY)
            os.dup2(fd, stream.fileno())
        except OSError:
            pass
    raise SystemExit(141)


def parse_args(argv):
    """Hand-rolled to keep the shell's argument semantics exactly: unknown
    words are positionals (not option errors), the third positional is a fatal
    `unexpected argument`, and a missing --config/--pandoc value is fatal."""
    ns = argparse.Namespace(src=None, vault=None, config=None, pandoc=None,
                            install_pandoc=False)
    positional = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--config":
            if i + 1 >= len(argv):
                _err("ERROR: --config needs a path")
                raise SystemExit(1)
            ns.config = argv[i + 1]
            i += 2
        elif arg == "--pandoc":
            if i + 1 >= len(argv):
                _err("ERROR: --pandoc needs a path")
                raise SystemExit(1)
            ns.pandoc = argv[i + 1]
            i += 2
        elif arg == "--install-pandoc":
            ns.install_pandoc = True
            i += 1
        elif arg == "--version":
            _out("convert_all.py " + _config.__version__)
            raise SystemExit(0)
        elif arg in ("-h", "--help"):
            print(USAGE)
            raise SystemExit(0)
        else:
            if len(positional) >= 2:
                _err("ERROR: unexpected argument: %s" % arg)
                raise SystemExit(1)
            positional.append(arg)
            i += 1
    if len(positional) > 0:
        ns.src = positional[0]
    if len(positional) > 1:
        ns.vault = positional[1]
    return ns


# --------------------------------------------------------------------------
# config -> environment (the shell's `eval "$(config.py --emit-env)"`)
# --------------------------------------------------------------------------

def _knob_str(val):
    """String form of a knob value for the environment (bools -> true/false);
    same conversion config.py uses for --emit-env."""
    if isinstance(val, bool):
        return "true" if val else "false"
    return str(val)


def build_env(cfg):
    """Child environment carrying every DOCX2MD_* knob. fence.lua reads
    DOCX2MD_CODE_LANG; the rest are exported for parity with the shell script
    (the python stages take --config and do not read them)."""
    env = dict(os.environ)
    for dotted, var in _config.ENV_KNOBS:
        env[var] = _knob_str(_config.get(cfg, dotted))
    return env


# --------------------------------------------------------------------------
# pandoc resolution + --install-pandoc bootstrap
# --------------------------------------------------------------------------

def pandoc_version(pandoc):
    """First version token of `pandoc --version`, or None if it cannot run."""
    if not pandoc:
        return None
    try:
        r = subprocess.run([pandoc, "--version"], capture_output=True,
                           text=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    for line in (r.stdout or "").splitlines():
        parts = line.split()
        if parts and parts[0].lower().startswith("pandoc") and len(parts) > 1:
            return parts[1]
    return None


def resolve_pandoc(args):
    """--pandoc PATH > PATH lookup (bash: command -v pandoc)."""
    if args.pandoc:
        return shutil.which(args.pandoc)
    return shutil.which("pandoc")


def _pandoc_asset_key():
    """(sysname, machine) key of config.PANDOC_ASSETS for this host."""
    sysname = {"linux": "linux", "windows": "windows", "darwin": "darwin"} \
        .get(sys.platform)
    if sysname is None:
        raise RuntimeError("unsupported platform %r for --install-pandoc"
                           % sys.platform)
    machine = (platform.machine() or "").lower()
    if machine in ("amd64", "x86_64"):
        machine = "x86_64"
    elif machine in ("arm64", "aarch64"):
        # pandoc names the macOS arm build arm64, the linux one aarch64
        machine = "arm64" if sysname == "darwin" else "aarch64"
    key = (sysname, machine)
    if key not in _config.PANDOC_ASSETS:
        raise RuntimeError("no pinned pandoc asset for platform %s %s "
                           "(--pandoc PATH instead)" % key)
    return key


def _tool_dir(version):
    """User-local tool dir (no sudo): $XDG_DATA_HOME or ~/.local/share on
    POSIX, %LOCALAPPDATA% on Windows, under docx2obsidian/pandoc-<ver>/."""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    else:
        base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "docx2obsidian" / ("pandoc-" + version)


def _sha256(path):
    h = hashlib.sha256()
    with open(str(path), "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _find_pandoc_binary(tool, version):
    """Locate the pandoc executable inside an extracted release tree."""
    name = "pandoc.exe" if os.name == "nt" else "pandoc"
    for cand in (tool / ("pandoc-%s" % version) / "bin" / name,
                 tool / "bin" / name,
                 tool / name):
        if cand.is_file():
            return str(cand)
    for p in sorted(tool.rglob(name)):
        if p.is_file():
            return str(p)
    return None


def _extract(archive, dest):
    """tar.gz / zip into dest, refusing path-traversal members."""
    dest.mkdir(parents=True, exist_ok=True)
    if str(archive).lower().endswith(".zip"):
        with zipfile.ZipFile(str(archive)) as zf:
            for m in zf.infolist():
                name = m.filename.replace("\\", "/")
                if name.startswith("/") or ".." in Path(name).parts:
                    raise RuntimeError("unsafe member in %s: %s"
                                       % (archive.name, m.filename))
            zf.extractall(str(dest))
    else:
        with tarfile.open(str(archive), "r:gz") as tf:
            # filter="data" (py>=3.12) drops absolute paths / .. / device nodes
            tf.extractall(str(dest), filter="data")


def install_pandoc(version):
    """Download, SHA256-verify and extract the pinned pandoc release into the
    user-local tool dir; returns the binary path. Idempotent: an existing
    archive whose sha256 matches plus an extracted binary short-circuits the
    download. Raises RuntimeError on any failure (caller turns it into ERROR).
    """
    asset, digest = _config.PANDOC_ASSETS[_pandoc_asset_key()]
    tool = _tool_dir(version)
    archive = tool / asset
    binary = _find_pandoc_binary(tool, version)
    if binary is not None and archive.is_file() and _sha256(archive) == digest:
        _out("pandoc %s already installed -> %s (sha256 verified, "
             "download skipped)" % (version, binary))
        return binary
    url = "https://github.com/jgm/pandoc/releases/download/%s/%s" % (version, asset)
    tool.mkdir(parents=True, exist_ok=True)
    _out("Downloading %s" % url)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "docx2obsidian"})
        with urllib.request.urlopen(req, timeout=180) as resp, \
                open(str(archive), "wb") as out:
            shutil.copyfileobj(resp, out)
    except (urllib.error.URLError, OSError) as exc:
        _unlink(archive)
        raise RuntimeError("download failed: %s (%s)" % (url, exc)) from exc
    got = _sha256(archive)
    if got != digest:
        _unlink(archive)
        raise RuntimeError("sha256 mismatch for %s: expected %s, got %s "
                           "(archive deleted)" % (asset, digest, got))
    _out("sha256 verified: %s  %s" % (got, asset))
    try:
        _extract(archive, tool)
    except (OSError, tarfile.TarError, zipfile.BadZipFile) as exc:
        _unlink(archive)
        raise RuntimeError("extraction failed: %s (%s)" % (archive, exc)) from exc
    binary = _find_pandoc_binary(tool, version)
    if binary is None:
        raise RuntimeError("pandoc binary not found under %s after extraction" % tool)
    try:  # chmod best-effort (no-op semantics on Windows)
        os.chmod(binary, 0o755)
    except OSError:
        pass
    _out("Installed pandoc %s -> %s" % (version, binary))
    return binary


def _unlink(path):
    try:
        os.unlink(str(path))
    except OSError:
        pass


# --------------------------------------------------------------------------
# one document
# --------------------------------------------------------------------------

def _run(cmd, env):
    """Run a stage with stdout/stderr inherited (exactly like the shell)."""
    return subprocess.run(cmd, env=env).returncode


def convert_metafiles(media, out_md, base, cfg, env, tmp):
    """W-S1 (HddVerify M4, user ruling: convert-at-extract): EMF/WMF metafiles
    do not render in Obsidian (Chromium). Convert each to PNG with headless
    LibreOffice right after extraction, rewrite the embed reference in the raw
    pandoc md (.emf/.wmf -> .png), and delete the metafile — embed and file
    change together, so the R4-6 0-orphan invariant holds. ONE soffice
    invocation per doc (batch: process startup dominates the ~0.2s/file
    conversion), isolated profile dir. Graceful degradation (release without
    LibreOffice): no soffice, a failed conversion, or a name collision
    (<stem>.png already extracted) -> keep the metafile + stderr warning, the
    embed stays as pandoc wrote it. Corpus: 0 EMF/WMF -> zero invocations.
    media.convert_metafiles=false skips this whole block (metafiles kept
    silently); the LibreOffice binary is media.soffice_binary."""
    if not _config.get(cfg, "media.convert_metafiles") or not media.is_dir():
        return
    metas = sorted(p for p in media.rglob("*")
                   if p.is_file() and p.suffix.lower() in METAFILE_SUFFIXES)
    if not metas:
        return
    soffice = str(_config.get(cfg, "media.soffice_binary"))
    if shutil.which(soffice) is None:
        _err("WARN: %s not found — %d EMF/WMF metafile(s) kept unconverted [%s]"
             % (soffice, len(metas), base))
        return
    conv = []
    for mf in metas:
        if _png_of(mf).exists():
            _err("WARN: kept metafile %s unconverted — %s.png already exists [%s]"
                 % (mf.name, mf.stem, base))
        else:
            conv.append(mf)
    if not conv:
        return
    # stdout/stderr swallowed, failure tolerated (shell: ... >/dev/null 2>&1 || true)
    try:
        subprocess.run([soffice, "--headless",
                        "-env:UserInstallation=" + file_url(tmp / "lo"),
                        "--convert-to", "png", "--outdir", str(conv[0].parent)]
                       + [str(m) for m in conv],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       env=env)
    except OSError:
        pass
    pairs = []
    for mf in conv:
        png = _png_of(mf)
        if png.is_file() and png.stat().st_size > 0:
            _unlink(mf)
            pairs.append((mf.name, png.name))
        else:
            _err("WARN: %s could not convert %s — kept metafile [%s]"
                 % (soffice, mf.name, base))
    if pairs:
        # literal (non-regex) rewrite of the embed references in the raw md
        text = out_md.read_text(encoding="utf-8")
        for old, new in pairs:
            text = text.replace(old, new)
        out_md.write_text(text, encoding="utf-8", newline="")


def _png_of(metafile):
    """${mf%.*}.png — last suffix swapped, name kept (no with_suffix() edge
    cases on suffix-less names)."""
    return metafile.parent / (metafile.stem + ".png")


def file_url(path):
    """file:// URL for a local path (LibreOffice's -env:UserInstallation).
    Path.as_uri() is what makes this OS-agnostic: on POSIX it yields exactly the
    `file://` + absolute-path string the bash orchestrator built (verified
    byte-identical), on Windows it produces the required file:///C:/… form
    instead of the malformed file://C:\\… — and it percent-encodes spaces.
    Falls back to the naive concatenation for a relative path (as_uri() raises
    ValueError; nothing in the pipeline passes one)."""
    p = Path(path)
    try:
        return p.as_uri()
    except ValueError:
        return "file://" + str(p)


def move_media(media, base, attach, cfg):
    """R4-6: per-note subfolder assets/<note>/<file> (original filenames — the
    folder disambiguates; matches the vault's obsidian-custom-attachment-location
    convention `./assets/${noteFileName}`). media.per_note_subfolder=false
    puts everything flat into the assets folder instead. Guard (BOTH modes):
    same-name files inside one doc's media dir would silently overwrite
    (corpus: 0 — pandoc media basenames are unique per docx), so fail loudly."""
    qualified = bool(_config.get(cfg, "media.per_note_subfolder"))
    dest = Path(attach) / base if qualified else Path(attach)
    if qualified:
        os.makedirs(str(dest), exist_ok=True)
    files = sorted(p for p in media.rglob("*") if p.is_file())
    counts = Counter(p.name for p in files)
    if any(c > 1 for c in counts.values()):
        _err("ERROR: duplicate media basenames in %s's extracted media dir" % base)
        return False
    try:
        for p in files:
            target = dest / p.name
            if target.exists():  # mv -f
                target.unlink()
            shutil.move(str(p), str(target))
    except OSError as exc:
        _err("ERROR: could not move media: %s" % exc)
        return False
    return True


def convert_one(docx, base, tmp, vault, attach, cfg, env, pandoc, cfg_args):
    """The shell's convert_one(): preprocess -> pandoc -> W-S1 metafiles ->
    media move -> postprocess. Returns False on the first failing stage."""
    pre = tmp / "pre.docx"
    media = tmp / "media"
    out_md = tmp / "out.md"
    _out("==> %s" % base)
    if _run([sys.executable, str(HERE / "preprocess_docx.py")] + cfg_args
            + [str(docx), str(pre)], env) != 0:
        return False
    if _run([pandoc, str(pre), "-t", "markdown", "--wrap=none",
             "--lua-filter=" + str(HERE / "fence.lua"),
             "--extract-media=" + str(media), "-o", str(out_md)], env) != 0:
        return False
    convert_metafiles(media, out_md, base, cfg, env, tmp)
    if media.is_dir() and not move_media(media, base, attach, cfg):
        return False
    if _run([sys.executable, str(HERE / "postprocess.py")] + cfg_args
            + [str(out_md), str(Path(vault) / (base + ".md")), base], env) != 0:
        return False
    shutil.rmtree(str(media), ignore_errors=True)
    return True


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    src = args.src or "./docx"
    vault = args.vault or "./vault"
    # Convention knobs (code fence language, assets layout, metafile conversion)
    # come from config.py: built-in defaults, or the --config JSON override.
    # Fail loudly if the config is unreadable/invalid.
    try:
        cfg = _config.load(args.config)
    except Exception as exc:  # noqa: BLE001  (any config error is fatal)
        _err("ERROR: config load failed: %s" % exc)
        return 1
    env = build_env(cfg)
    attach = vault + "/" + str(_config.get(cfg, "media.assets_folder"))

    pandoc = resolve_pandoc(args)
    version = pandoc_version(pandoc)
    if args.install_pandoc and version != _config.PANDOC_VERSION:
        try:
            pandoc = install_pandoc(_config.PANDOC_VERSION)
            version = pandoc_version(pandoc)
        except (RuntimeError, OSError) as exc:
            _err("ERROR: --install-pandoc failed: %s" % exc)
            return 1
    if pandoc is None:
        _err("ERROR: pandoc not found in PATH" if not args.pandoc
             else "ERROR: pandoc not found: %s" % args.pandoc)
        return 1
    if version != _config.PANDOC_VERSION:
        _err("WARN: pandoc %s != pinned %s — output is version-sensitive "
             "(see README)" % (version or "unknown", _config.PANDOC_VERSION))
    src_path = Path(src)
    if not src_path.is_dir():
        _err("ERROR: source folder not found: %s" % src)
        return 1
    try:
        os.makedirs(vault, exist_ok=True)
        os.makedirs(attach, exist_ok=True)
    except OSError as exc:
        _err("ERROR: %s" % exc)
        return 1
    cfg_args = ["--config", args.config] if args.config else []

    tmp = Path(tempfile.mkdtemp(prefix="tmp."))
    try:
        for name in sorted(p.name for p in src_path.glob("*.docx")):
            if name.startswith("~$"):
                continue  # skip Word lock files (CA-11)
            # display path built like the shell's "$SRC"/*.docx glob
            shown = src + "/" + name
            if not convert_one(src_path / name, Path(name).stem, tmp, vault,
                               attach, cfg, env, pandoc, cfg_args):
                _err("FAILED: %s (skipped)" % shown)
                shutil.rmtree(str(tmp / "media"), ignore_errors=True)
    finally:
        shutil.rmtree(str(tmp), ignore_errors=True)
    _out("Done -> notes in %s, images in %s" % (vault, attach))
    return 0


if __name__ == "__main__":
    sys.exit(main())
