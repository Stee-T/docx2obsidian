"""(c) CONFIG battery — the 24 JSON knobs of config.py and their wiring into
the pipeline stages (CLI --config contract, deep-merge, --emit-env, and the
five knob classes named in the release plan: annotations, colors, code,
media).

Module-level _apply_config() mutations are always restored (fixture).
"""

import json
import subprocess
import sys

import pytest

import config as cfgmod
import pipeline
import postprocess as pp
from conftest import FIXTURES_DIR, REPO

pytestmark = pytest.mark.config


@pytest.fixture
def restore_pp_config():
    yield
    pp._apply_config(None)


def _tmp_config(tmp_path, obj):
    p = tmp_path / "cfg.json"
    p.write_text(json.dumps(obj), encoding="utf-8")
    return p


# ---------------------------------------------------------------------------
# deep merge + CLI surface
# ---------------------------------------------------------------------------

def test_deep_merge_partial_overrides_one_key(tmp_path):
    p = _tmp_config(tmp_path, {"colors": {"highlight_hex": ["ABCDEF"]}})
    cfg = cfgmod.load(str(p))
    assert cfg["colors"]["highlight_hex"] == ["ABCDEF"]
    # every sibling / unrelated section keeps its default
    assert cfg["colors"]["bold_hex"] == cfgmod.DEFAULTS["colors"]["bold_hex"]
    assert cfg["colors"]["strike_hex"] == cfgmod.DEFAULTS["colors"]["strike_hex"]
    assert cfg["fonts"] == cfgmod.DEFAULTS["fonts"]
    assert cfg["annotations"] == cfgmod.DEFAULTS["annotations"]
    assert cfg["media"] == cfgmod.DEFAULTS["media"]
    assert cfg["behaviors"] == cfgmod.DEFAULTS["behaviors"]


def test_deep_merge_list_replaces_wholesale():
    out = cfgmod._deep_merge({"a": {"b": [1, 2, 3]}}, {"a": {"b": [9]}})
    assert out == {"a": {"b": [9]}}


def test_load_none_is_defaults_copy():
    cfg = cfgmod.load(None)
    assert cfg == cfgmod.DEFAULTS
    cfg["colors"]["highlight_hex"].append("LEAK")
    assert "LEAK" not in cfgmod.DEFAULTS["colors"]["highlight_hex"]


def test_emit_env_parses_as_shell():
    r = subprocess.run([sys.executable, str(REPO / "config.py"), "--emit-env"],
                       capture_output=True, text=True)
    assert r.returncode == 0 and r.stderr == ""
    check = subprocess.run(
        ["bash", "-c",
         'set -euo pipefail; eval "$1"; '
         'test "$DOCX2MD_CODE_LANG" = python; '
         'test "$DOCX2MD_ASSETS_FOLDER" = assets; '
         'test "$DOCX2MD_PER_NOTE_SUBFOLDER" = true; '
         'test "$DOCX2MD_PATH_QUALIFIED_EMBEDS" = true; '
         'test "$DOCX2MD_CONVERT_METAFILES" = true; '
         'test "$DOCX2MD_SOFFICE" = soffice',
         "_", r.stdout],
        capture_output=True, text=True)
    assert check.returncode == 0, check.stderr


def test_emit_env_follows_config(tmp_path):
    p = _tmp_config(tmp_path, {"code": {"fence_language": "rust"}})
    r = subprocess.run([sys.executable, str(REPO / "config.py"),
                        "--emit-env", "--config", str(p)],
                       capture_output=True, text=True)
    assert "export DOCX2MD_CODE_LANG=rust" in r.stdout
    # untouched knobs keep defaults
    assert "export DOCX2MD_ASSETS_FOLDER=assets" in r.stdout


# ---------------------------------------------------------------------------
# annotations.merge_starters
# ---------------------------------------------------------------------------

ANN = r"\[*A: hello* $y$ *world*\]"


def test_annotations_dormant_by_default():
    assert pp.ANNOT_START is None
    assert cfgmod.DEFAULTS["annotations"]["merge_starters"] == []
    assert pp.merge_author_annotations(ANN) == ANN


def test_annotations_active_with_starters(tmp_path, restore_pp_config):
    p = _tmp_config(tmp_path, {"annotations": {"merge_starters": ["A"]}})
    pp._apply_config(str(p))
    assert pp.ANNOT_START is not None
    merged = pp.merge_author_annotations(ANN)
    assert merged == r"\[*A: hello $y$ world*\]"
    # idempotent, and dormant again after restore
    assert pp.merge_author_annotations(merged) == merged
    pp._apply_config(None)
    assert pp.merge_author_annotations(ANN) == ANN


# ---------------------------------------------------------------------------
# colors.highlight_hex
# ---------------------------------------------------------------------------

def test_highlight_hex_empty_renders_cyan_plain(tmp_path):
    """tracked_changes.docx carries a cyan run inside w:ins; with the colour
    knob emptied the run must ship as plain text (no == markers)."""
    p = _tmp_config(tmp_path, {"colors": {"highlight_hex": []}})
    run = pipeline.run_pipeline(FIXTURES_DIR / "tracked_changes.docx",
                                tmp_path / "run", config_path=p)
    assert run.rc == 0 and run.stderr == ""
    md = run.md.decode("utf-8")
    assert "Cyan inserted run." in md
    assert "==" not in md
    # default config DOES highlight the same run (control)
    dflt = pipeline.run_pipeline(FIXTURES_DIR / "tracked_changes.docx",
                                 tmp_path / "dflt")
    assert "==Cyan inserted run.==" in dflt.md.decode("utf-8")


# ---------------------------------------------------------------------------
# code.fence_language
# ---------------------------------------------------------------------------

def test_fence_language_rust_tags_fences(tmp_path):
    """End-to-end coupling: config -> DOCX2MD_CODE_LANG -> fence.lua tags the
    untagged code block ``` rust."""
    src = tmp_path / "src.md"
    src.write_text("# T\n\n```python\nx = 1\n```\n\nplain text\n",
                   encoding="utf-8")
    docx = tmp_path / "rusty.docx"
    r = subprocess.run(["pandoc", str(src), "-o", str(docx)],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    p = _tmp_config(tmp_path, {"code": {"fence_language": "rust"}})
    run = pipeline.run_pipeline(docx, tmp_path / "run", config_path=p)
    assert run.rc == 0
    md = run.md.decode("utf-8")
    assert "``` rust" in md
    assert "``` python" not in md


def test_fence_language_rust_unfence_coupling(tmp_path, restore_pp_config):
    """postprocess.FENCE_LANG_RE is rebuilt from the knob, so the unfence
    pass (R4-5/T4) follows the language: a prose block tagged `rust` is
    unfenced only under the rust config; a `python`-tagged one only under
    the default config."""
    prose = "This is a plain sentence with several words here."
    rust_md = "``` rust\n%s\n```\n" % prose
    py_md = "``` python\n%s\n```\n" % prose
    # default: python tagged -> unfenced; rust tagged -> kept
    assert pp.unfence_mono_prose(py_md) == prose + "\n"
    assert pp.unfence_mono_prose(rust_md) == rust_md
    p = _tmp_config(tmp_path, {"code": {"fence_language": "rust"}})
    pp._apply_config(str(p))
    assert pp.unfence_mono_prose(rust_md) == prose + "\n"
    assert pp.unfence_mono_prose(py_md) == py_md


# ---------------------------------------------------------------------------
# media.path_qualified_embeds
# ---------------------------------------------------------------------------

def test_path_qualified_embeds_false(tmp_path):
    p = _tmp_config(tmp_path, {"media": {"path_qualified_embeds": False}})
    run = pipeline.run_pipeline(FIXTURES_DIR / "image_only.docx",
                                tmp_path / "run", config_path=p)
    assert run.rc == 0 and run.stderr == ""
    md = run.md.decode("utf-8")
    assert "![[rId9.png]]" in md
    assert "assets/" not in md
    # control: default config embeds the per-note path
    dflt = pipeline.run_pipeline(FIXTURES_DIR / "image_only.docx",
                                 tmp_path / "dflt")
    assert "![[assets/image_only/rId9.png]]" in dflt.md.decode("utf-8")
