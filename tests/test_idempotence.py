"""(b, second half) Full-pipeline double-run byte-identity: running the whole
three-stage pipeline again on the same .docx must reproduce the first run's
md, asset list and stderr byte-for-byte. Marked `idempotence` (gate 2).
"""

import pytest

from pipeline import run_pipeline
from conftest import FIXTURES_DIR, fixture_names

pytestmark = [pytest.mark.idempotence, pytest.mark.property]


@pytest.mark.parametrize("name", fixture_names())
def test_full_pipeline_rerun_identical(name, runs, tmp_path):
    first = runs[name]
    second = run_pipeline(FIXTURES_DIR / (name + ".docx"),
                          tmp_path / "rerun")
    assert second.md == first.md
    assert second.assets == first.assets
    assert second.stderr == first.stderr
    assert second.rc == first.rc
