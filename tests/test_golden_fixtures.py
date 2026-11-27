"""(a) Golden-file tests: one byte-exact comparison per fixture.

The expected md / asset list / stderr under tests/golden/<fixture>/ were
generated from the current code with tests/gen_goldens.py (determinism
verified by a double generation + diff). The pipeline is executed through
tests/pipeline.py directly on the python modules — convert_all.py is NOT a
dependency (the orchestrator has its own end-to-end gate,
testfixtures/gen/run_fixtures.py).

dup_media's golden is the fail-loud guard behavior: no md, ERROR on stderr.
emf_wmf's golden includes the soffice-converted PNG asset name; it is skipped
when LibreOffice is absent (the W-S1 block degrades to a different WARN then).
"""

import shutil

import pytest

from conftest import DESIGNED_STDERR, GOLDEN_DIR, fixture_names

NAMES = fixture_names()


@pytest.mark.golden
@pytest.mark.parametrize("name", NAMES)
def test_golden(name, runs):
    if name == "emf_wmf" and shutil.which("soffice") is None:
        pytest.skip("emf_wmf golden assumes soffice metafile conversion")
    gdir = GOLDEN_DIR / name
    assert gdir.is_dir(), ("golden dir missing — regenerate: python3 "
                           "tests/gen_goldens.py")
    run = runs[name]

    # stderr: exact bytes
    assert run.stderr == (gdir / "stderr.txt").read_text(encoding="utf-8")

    # assets: exact filename list
    expected_assets = [ln for ln in (gdir / "assets.txt").read_text(
        encoding="utf-8").splitlines() if ln]
    assert run.assets == expected_assets

    # md: byte-exact (or absent for the guard fixture)
    exp_md = gdir / "expected.md"
    if run.md is None:
        assert not exp_md.exists(), "golden expects md, pipeline produced none"
        assert run.rc != 0
        assert DESIGNED_STDERR.get(name, "") in run.stderr
    else:
        assert exp_md.exists(), "pipeline produced md, golden has none"
        assert run.md == exp_md.read_bytes()
        assert run.rc == 0
