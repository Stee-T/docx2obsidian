#!/usr/bin/env python3
"""Regenerate the golden files under tests/golden/ from the CURRENT code.

    python3 tests/gen_goldens.py            # write tests/golden/
    python3 tests/gen_goldens.py --out DIR  # write elsewhere (determinism check)

Per fixture <name> writes:
    golden/<name>/expected.md   final postprocessed markdown (only if produced)
    golden/<name>/assets.txt    sorted asset paths rel. to the assets root
    golden/<name>/stderr.txt    exact combined pipeline stderr (may be empty)

Deterministic by construction: every stage is a subprocess on the repo
modules + pandoc; no timestamps or temp paths leak into the md (verified by
running this twice into two dirs and diffing — see P3 report).
"""

import argparse
import sys
import tempfile
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
REPO = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))

from pipeline import run_pipeline  # noqa: E402

FIXTURES_DIR = REPO / "testfixtures" / "fixtures"


def generate(out_root: Path) -> None:
    for docx in sorted(FIXTURES_DIR.glob("*.docx")):
        name = docx.stem
        with tempfile.TemporaryDirectory(prefix="goldgen_") as td:
            run = run_pipeline(docx, Path(td) / name)
        gdir = out_root / name
        gdir.mkdir(parents=True, exist_ok=True)
        if run.md is not None:
            (gdir / "expected.md").write_bytes(run.md)
        elif (gdir / "expected.md").exists():
            (gdir / "expected.md").unlink()
        (gdir / "assets.txt").write_text(
            "".join(a + "\n" for a in run.assets), encoding="utf-8")
        (gdir / "stderr.txt").write_text(run.stderr, encoding="utf-8")
        print("%-24s rc=%d md=%sB assets=%d stderr=%dB"
              % (name, run.rc, len(run.md) if run.md is not None else "None",
                 len(run.assets), len(run.stderr.encode("utf-8"))))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default=str(TESTS_DIR / "golden"),
                    help="output directory (default: tests/golden)")
    args = ap.parse_args()
    generate(Path(args.out))


if __name__ == "__main__":
    main()
