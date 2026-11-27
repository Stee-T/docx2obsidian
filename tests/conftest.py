"""Shared fixtures: repo paths, the 26 synthetic fixtures, one cached
full-pipeline run per fixture (session-scoped — the pipeline is the thing
under test, running it 5x per fixture would be wasteful), and the optional
private-corpus runs behind DOCX2MD_CORPUS_DIR / DOCX2MD_GATE_CONFIG.

The corpus fixtures are EMPTY (tests skip cleanly) unless both env vars are
set; nothing in the repo references the private corpus path.

Also wires SUBPROCESS-AWARE COVERAGE (U4): the pipeline stages and the
orchestrator run as child python processes, which plain --cov cannot see.
When pytest-cov is active, pytest_configure points the children at a
generated coverage config via COVERAGE_PROCESS_START and puts a `.pth`
calling coverage.process_startup() on their PYTHONPATH. pytest-cov's
Central controller combines every `.coverage.*` data file (parent +
children) before reporting, so `--cov-report=term` shows real numbers for
preprocess_docx.py / convert_all.py. Without --cov nothing is touched.
"""

import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
REPO = TESTS_DIR.parent
for p in (str(REPO), str(TESTS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

FIXTURES_DIR = REPO / "testfixtures" / "fixtures"
GOLDEN_DIR = TESTS_DIR / "golden"
# KaTeX parity gate = the bundle Obsidian 1.14.5 shipped (primary). The
# forward-compat probe = current upstream KaTeX (user's 1.15.1 no longer
# exposes the bundled version in its asar, so both ends matter). Provenance
# + sha256 in tests/vendor/README.txt.
KATEX_JS = TESTS_DIR / "vendor" / "katex-0.16.25.min.js"
KATEX_JS_NEW = TESTS_DIR / "vendor" / "katex-0.19.1.min.js"

CORPUS_DIR = os.environ.get("DOCX2MD_CORPUS_DIR", "")
GATE_CONFIG = os.environ.get("DOCX2MD_GATE_CONFIG", "")
# corpus smoke cap: the orchestrator runs the full corpus separately; the
# property tests only need a few docs to prove the corpus path works.
CORPUS_LIMIT = int(os.environ.get("DOCX2MD_CORPUS_LIMIT", "3"))


# ---------------------------------------------------------------------------
# subprocess-aware coverage (U4)
# ---------------------------------------------------------------------------

def pytest_configure(config):
    """When pytest-cov is active (--cov given), arm coverage for every child
    python process the suite spawns (pipeline stages, convert_all.py,
    inspect_docx.py). No-op for a plain `pytest tests` run."""
    if not getattr(config.option, "cov_source", None):
        return
    try:
        import coverage  # noqa: F401  (children must be able to import it too)
    except ImportError:  # pragma: no cover
        return
    topdir = Path.cwd()
    d = Path(tempfile.mkdtemp(prefix="cov-", dir="/tmp/u4"
                              if Path("/tmp/u4").is_dir() else None))
    ini = d / "coverage-subproc.ini"
    ini.write_text(
        "[run]\n"
        "parallel = true\n"
        "source = %s\n"
        "data_file = %s\n" % (topdir, topdir / ".coverage"),
        encoding="utf-8")
    # site.py executes `import` lines of every .pth on PYTHONPATH at child
    # interpreter start -> coverage.process_startup() arms the child.
    (d / "docx2md_cov_subproc.pth").write_text(
        "import coverage; coverage.process_startup()\n", encoding="utf-8")
    old_pp = os.environ.get("PYTHONPATH", "")
    os.environ["PYTHONPATH"] = str(d) + (os.pathsep + old_pp if old_pp else "")
    os.environ["COVERAGE_PROCESS_START"] = str(ini)

    def _cleanup():
        os.environ.pop("COVERAGE_PROCESS_START", None)
        if old_pp is None:
            os.environ.pop("PYTHONPATH", None)
        else:
            os.environ["PYTHONPATH"] = old_pp
        shutil.rmtree(d, ignore_errors=True)

    atexit.register(_cleanup)


# fixtures whose designed stderr is non-empty (class -> substring)
DESIGNED_STDERR = {
    "dup_media": "ERROR: duplicate media basenames",
    "emf_wmf": "WARN:",
}


def fixture_names():
    return sorted(p.stem for p in FIXTURES_DIR.glob("*.docx"))


@pytest.fixture(scope="session")
def pipeline_root(tmp_path_factory):
    return tmp_path_factory.mktemp("pipeline")


@pytest.fixture(scope="session")
def runs(pipeline_root):
    """fixture name -> Run (default config), one pipeline execution each."""
    from pipeline import run_pipeline
    out = {}
    for name in fixture_names():
        out[name] = run_pipeline(FIXTURES_DIR / (name + ".docx"),
                                 pipeline_root / name)
    return out


@pytest.fixture(scope="session")
def corpus_runs(pipeline_root):
    """Up to CORPUS_LIMIT smallest corpus docs -> list of Run (gate config).
    Empty when the env vars are unset (CI runs repo-only)."""
    from pipeline import run_pipeline
    if not CORPUS_DIR or not GATE_CONFIG:
        return []
    docs = sorted(Path(CORPUS_DIR).glob("*.docx"),
                  key=lambda p: p.stat().st_size)[:CORPUS_LIMIT]
    out = []
    for i, d in enumerate(docs):
        out.append(run_pipeline(d, pipeline_root / ("corpus_%d" % i),
                                config_path=Path(GATE_CONFIG)))
    return out
