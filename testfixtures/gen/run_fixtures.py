#!/usr/bin/env python3
"""Run the full docx2md pipeline on every fixture in ../fixtures, into /tmp.

Usage: python3 run_fixtures.py [name ...]   (default: all)
Results land in /tmp/fixrun/<name>/out/<name>.md, logs in
/tmp/fixrun/logs/<name>.{out,err}.

Stdlib-only, OS-agnostic port of the former shell fixture runner: same directory
layout, same one-line-per-fixture summary format
(`%-26s rc=%d  %5.1fs  err=%dB  md=%s`), same per-fixture isolation (every
fixture is run, the script itself always exits 0 — a failing document is
convert_all.py's own `FAILED: ... (skipped)` contract, not a fixture-runner
error).
"""

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

PIPE = Path(__file__).resolve().parents[2]          # <repo>/testfixtures/gen
FIX = PIPE / "testfixtures" / "fixtures"
CONVERT_ALL = PIPE / "convert_all.py"
# /tmp on POSIX (the documented scratch root), the OS temp dir on Windows
RUN = Path(tempfile.gettempdir() if os.name == "nt" else "/tmp") / "fixrun"


def fixture_names():
    return sorted(p.stem for p in FIX.glob("*.docx"))


def _size(path):
    try:
        return os.path.getsize(str(path))
    except OSError:
        return 0


def run_one(name, logs):
    """One fixture: fresh in/ + out/, convert_all.py, summary line."""
    run = RUN / name
    shutil.rmtree(str(run), ignore_errors=True)
    (run / "in").mkdir(parents=True)
    src = FIX / (name + ".docx")
    try:
        shutil.copy2(str(src), str(run / "in" / src.name))
    except OSError as exc:
        print("ERROR: %s" % exc, file=sys.stderr)
    with open(str(logs / (name + ".out")), "wb") as out_log, \
            open(str(logs / (name + ".err")), "wb") as err_log:
        t0 = time.time()
        rc = subprocess.run([sys.executable, str(CONVERT_ALL),
                             str(run / "in"), str(run / "out")],
                            stdout=out_log, stderr=err_log).returncode
    dt = time.time() - t0
    md = run / "out" / (name + ".md")
    # byte-for-byte the shell's printf '%-26s rc=%d  %5.1fs  err=%dB  md=%s\n'
    return ("%-26s rc=%d  %5.1fs  err=%dB  md=%s"
            % (name, rc, dt, _size(logs / (name + ".err")),
               _size(md) if md.exists() else "MISSING"))


def main(argv=None):
    names = list(sys.argv[1:] if argv is None else argv) or fixture_names()
    logs = RUN / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    for name in names:
        print(run_one(name, logs), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
