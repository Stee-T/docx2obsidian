"""(d) Orchestrator CLI battery — convert_all.py's command-line contract and
its guards, exercised as a subprocess (no corpus access, no network, no shell),
plus a small inspect_docx.py CLI smoke (U4: pulls the read-only inspector into
the coverage net — it is otherwise never executed).

These are the behaviours the python port inherited from the bash orchestrator
it replaced: the fatal checks (ERROR line + rc 1, in the shell's order),
per-file isolation (FAILED line, run continues, overall rc stays 0), the `~$`
lock-file skip (CA-11), the duplicate-media fail-loud guard (R4-6), the two
media knobs the orchestrator itself acts on (media.per_note_subfolder,
media.convert_metafiles), and the pandoc resolution surface (--pandoc,
--version/--help).

Each test runs the real CLI on one small fixture (or a synthetic dir) into
tmp_path; the whole module costs a few seconds.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

import config as cfgmod
from conftest import FIXTURES_DIR, REPO

pytestmark = pytest.mark.orchestrator

CONVERT_ALL = REPO / "convert_all.py"
PANDOC = shutil.which("pandoc")
needs_pandoc = pytest.mark.skipif(PANDOC is None,
                                  reason="convert_all.py resolves pandoc on PATH")

TIMEOUT = 120  # per invocation; every case here is a single small document

# The documented version-pin WARN (README "Version pinning"): convert_all.py
# prints it on stderr whenever the resolved binary is not config.PANDOC_VERSION
# — by design on any machine whose local pandoc differs from the pin. The
# suite is pandoc-version-stable (green under both 3.11 and 3.14), so the
# stderr-equality assertions below strip exactly this line and still fail on
# any other diagnostic.
_PIN_WARN_RE = re.compile(
    r"^WARN: pandoc \S+ != pinned \S+ — output is version-sensitive "
    r"\(see README\)\n", re.M)


def stderr_of(r):
    """captured stderr without the by-design pin WARN."""
    return _PIN_WARN_RE.sub("", r.stderr)


def convert(*args):
    """convert_all.py with list argv (never shell=True), captured output."""
    return subprocess.run([sys.executable, str(CONVERT_ALL)]
                          + [str(a) for a in args],
                          capture_output=True, text=True, timeout=TIMEOUT)


def src_with(tmp_path, *fixture_names):
    """A synthetic SRC dir holding copies of the named fixtures."""
    src = tmp_path / "in"
    src.mkdir(parents=True, exist_ok=True)
    for name in fixture_names:
        shutil.copy2(str(FIXTURES_DIR / (name + ".docx")), str(src / (name + ".docx")))
    return src


def write_cfg(tmp_path, obj):
    p = tmp_path / "cfg.json"
    p.write_text(json.dumps(obj), encoding="utf-8")
    return p


# --------------------------------------------------------------------------
# CLI surface
# --------------------------------------------------------------------------

def test_version_reports_config_version():
    r = convert("--version")
    assert r.returncode == 0
    assert r.stdout.strip() == "convert_all.py " + cfgmod.__version__
    assert r.stderr == ""


def test_help_lists_the_documented_flags():
    r = convert("--help")
    assert r.returncode == 0
    assert r.stdout.startswith("usage: convert_all.py SRC VAULT")
    for flag in ("--config", "--pandoc", "--install-pandoc", "--version"):
        assert flag in r.stdout


def test_unexpected_argument_is_fatal(tmp_path):
    src = src_with(tmp_path)
    r = convert(src, tmp_path / "vault", "extra")
    assert r.returncode == 1
    assert r.stderr.strip() == "ERROR: unexpected argument: extra"


def test_config_without_value_is_fatal(tmp_path):
    src = src_with(tmp_path)
    r = convert(src, tmp_path / "vault", "--config")
    assert r.returncode == 1
    assert r.stderr.strip() == "ERROR: --config needs a path"


def test_bad_config_json_is_a_clean_error(tmp_path):
    """No python traceback: the shell orchestrator shelled out to config.py and
    printed its stack; the port loads in-process and reports one line."""
    src = src_with(tmp_path)
    bad = tmp_path / "bad.json"
    bad.write_text("{ not json", encoding="utf-8")
    r = convert(src, tmp_path / "vault", "--config", bad)
    assert r.returncode == 1
    assert r.stderr.startswith("ERROR: config load failed:")
    assert "Traceback" not in r.stderr


# --------------------------------------------------------------------------
# fatal checks (order: pandoc -> SRC -> mkdir vault)
# --------------------------------------------------------------------------

@needs_pandoc
def test_missing_source_folder_is_fatal(tmp_path):
    r = convert(tmp_path / "nope", tmp_path / "vault")
    assert r.returncode == 1
    assert stderr_of(r).strip() == "ERROR: source folder not found: %s" % (
        tmp_path / "nope")
    # the SRC check precedes the vault mkdir (bash order)
    assert not (tmp_path / "vault").exists()


def test_missing_pandoc_is_fatal(tmp_path):
    src = src_with(tmp_path)
    r = convert(src, tmp_path / "vault", "--pandoc", "/does/not/exist/pandoc")
    assert r.returncode == 1
    assert r.stderr.strip() == "ERROR: pandoc not found: /does/not/exist/pandoc"
    assert not (tmp_path / "vault").exists()


@needs_pandoc
def test_empty_source_folder_is_a_noop(tmp_path):
    src = src_with(tmp_path)          # no .docx at all
    vault = tmp_path / "vault"
    r = convert(src, vault)
    assert r.returncode == 0
    assert stderr_of(r) == ""
    assert r.stdout.strip() == ("Done -> notes in %s, images in %s"
                                % (vault, vault / "assets"))
    # vault holds nothing but the assets root
    assert [p.name for p in vault.iterdir()] == ["assets"]


# --------------------------------------------------------------------------
# per-file isolation + skips
# --------------------------------------------------------------------------

@needs_pandoc
def test_word_lock_files_are_skipped(tmp_path):
    """CA-11: `~$…docx` lock files are never converted (sorted glob, skip)."""
    src = src_with(tmp_path, "empty_document")
    shutil.copy2(str(FIXTURES_DIR / "empty_document.docx"),
                 str(src / "~$x.docx"))
    vault = tmp_path / "vault"
    r = convert(src, vault)
    assert r.returncode == 0
    assert stderr_of(r) == ""
    assert sorted(p.name for p in vault.glob("*.md")) == ["empty_document.md"]
    assert "==> ~$x" not in r.stdout
    assert r.stdout.count("==> ") == 1


@needs_pandoc
def test_dup_media_guard_fails_loud_but_run_survives(tmp_path):
    """R4-6 mirror: duplicate media basenames inside one doc abort THAT doc
    (ERROR + FAILED line, no md) while the batch keeps going with rc 0."""
    src = src_with(tmp_path, "dup_media")
    vault = tmp_path / "vault"
    r = convert(src, vault)
    assert r.returncode == 0
    assert ("ERROR: duplicate media basenames in dup_media's extracted "
            "media dir") in r.stderr
    assert ("FAILED: %s (skipped)" % (src / "dup_media.docx")) in r.stderr
    assert not (vault / "dup_media.md").exists()
    assert "==> dup_media" in r.stdout


@needs_pandoc
def test_broken_docx_isolated_good_doc_still_converts(tmp_path):
    src = src_with(tmp_path, "image_only")
    (src / "a_broken.docx").write_text("not a zip file", encoding="utf-8")
    vault = tmp_path / "vault"
    r = convert(src, vault)
    assert r.returncode == 0
    assert "FAILED: %s (skipped)" % (src / "a_broken.docx") in r.stderr
    assert (vault / "image_only.md").is_file()


# --------------------------------------------------------------------------
# media knobs the orchestrator acts on
# --------------------------------------------------------------------------

@needs_pandoc
def test_flat_assets_mode(tmp_path):
    """media.per_note_subfolder=false -> files land flat in the assets folder
    and the embed drops the <note>/ segment (postprocess sees the same flag)."""
    src = src_with(tmp_path, "image_only")
    cfg = write_cfg(tmp_path, {"media": {"per_note_subfolder": False}})
    vault = tmp_path / "vault"
    r = convert(src, vault, "--config", cfg)
    assert r.returncode == 0 and stderr_of(r) == ""
    assert (vault / "assets" / "rId9.png").is_file()
    assert not (vault / "assets" / "image_only").exists()
    md = (vault / "image_only.md").read_text(encoding="utf-8")
    assert "![[assets/rId9.png]]" in md

    # shape contrast: the default (per-note) run nests the same file
    vault2 = tmp_path / "vault2"
    r2 = convert(src, vault2)
    assert r2.returncode == 0
    assert (vault2 / "assets" / "image_only" / "rId9.png").is_file()
    assert "![[assets/image_only/rId9.png]]" in (
        vault2 / "image_only.md").read_text(encoding="utf-8")


@needs_pandoc
def test_dup_media_guard_also_applies_in_flat_mode(tmp_path):
    """The guard is mode-independent (BOTH modes, per the R4-6 comment)."""
    src = src_with(tmp_path, "dup_media")
    cfg = write_cfg(tmp_path, {"media": {"per_note_subfolder": False}})
    r = convert(src, tmp_path / "vault", "--config", cfg)
    assert r.returncode == 0
    assert ("ERROR: duplicate media basenames in dup_media's extracted "
            "media dir") in r.stderr


@needs_pandoc
def test_convert_metafiles_off_keeps_metafiles_silently(tmp_path):
    """media.convert_metafiles=false skips the whole W-S1 block: metafiles are
    kept, the embeds stay .emf/.wmf and NOTHING is warned (documented
    off-mode — the default mode converts image_emf.emf and warns only about
    the placeholder WMF)."""
    src = src_with(tmp_path, "emf_wmf")
    cfg = write_cfg(tmp_path, {"media": {"convert_metafiles": False}})
    vault = tmp_path / "vault"
    r = convert(src, vault, "--config", cfg)
    assert r.returncode == 0
    assert stderr_of(r) == ""                   # no soffice WARN at all
    assets = sorted(p.name for p in (vault / "assets" / "emf_wmf").iterdir())
    assert assets == ["image_emf.emf", "image_wmf.wmf"]
    md = (vault / "emf_wmf.md").read_text(encoding="utf-8")
    assert "![[assets/emf_wmf/image_emf.emf]]" in md
    assert "![[assets/emf_wmf/image_wmf.wmf]]" in md


# --------------------------------------------------------------------------
# W-S1 soffice profile URL (the Windows fix)
# --------------------------------------------------------------------------

def test_file_url_is_the_shell_string_on_posix(tmp_path):
    """`-env:UserInstallation` must keep the exact bytes the bash orchestrator
    built (file:// + absolute path == file:///…) while being correct on
    Windows, where Path.as_uri() yields the required file:///C:/… form."""
    import convert_all
    if os.name == "nt":
        pytest.skip("POSIX byte-parity check")
    plain = Path(tempfile.mkdtemp(dir=str(tmp_path))) / "lo"
    assert convert_all.file_url(plain) == "file://" + str(plain)
    assert convert_all.file_url(plain).startswith("file:///")
    # a path that needs escaping is percent-encoded (LibreOffice wants a URI)
    assert "%20" in convert_all.file_url(plain.parent / "a b" / "lo")


# --------------------------------------------------------------------------
# inspect_docx.py CLI smoke (U4 — the inspector is otherwise never executed)
# --------------------------------------------------------------------------

INSPECT = REPO / "inspect_docx.py"


def inspect(*args):
    return subprocess.run([sys.executable, str(INSPECT)]
                          + [str(a) for a in args],
                          capture_output=True, text=True, timeout=TIMEOUT)


def test_inspect_version_and_help():
    r = inspect("--version")
    assert r.returncode == 0
    assert r.stdout.strip() == "inspect_docx.py " + cfgmod.__version__
    r = inspect()                       # no args -> usage doc, rc 1
    assert r.returncode == 1
    assert "Inspect one or more .docx" in r.stdout


def test_inspect_fixture_reports_convention_targets():
    """Cross-check the pipeline target sets + structural census on real
    fixtures (tracked_changes carries a CYAN run -> the target check must
    report OK; footnotes/theme sections must render without errors)."""
    r = inspect(FIXTURES_DIR / "tracked_changes.docx",
                FIXTURES_DIR / "footnotes_real.docx")
    assert r.returncode == 0, r.stderr
    assert "FILE:" in r.stdout and "run colours" in r.stdout
    assert "fonts used" in r.stdout and "structure" in r.stdout
    assert "CYAN" in r.stdout and "OK" in r.stdout


def test_inspect_bad_file_is_reported_not_fatal(tmp_path):
    src = src_with(tmp_path)            # empty synthetic dir
    bad = src / "broken.docx"
    bad.write_text("not a zip file", encoding="utf-8")
    r = inspect(bad)
    assert r.returncode == 1
    assert "ERROR reading" in r.stderr
