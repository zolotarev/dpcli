#!/usr/bin/env python3
"""The test suite, one process per test file, in parallel: the same tests as `unittest discover -s tests`, ~8x faster.

  python3 tools/test.py                  # every tests/test_*.py
  python3 tools/test.py test_flow.py ...  # only these files
Exit 1 if any file fails; its full output is printed."""
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run(name):
    r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", name],
                       cwd=ROOT, capture_output=True, text=True)
    return name, r.returncode, r.stdout + r.stderr


def main(names):
    names = names or sorted(p.name for p in (ROOT / "tests").glob("test_*.py"))
    t0, ran, bad = time.time(), 0, []
    with ThreadPoolExecutor(os.cpu_count() or 4) as ex:
        for name, rc, out in ex.map(run, names):
            ran += sum(int(n) for n in re.findall(r"^Ran (\d+) test", out, re.M))
            if rc or not re.search(r"^Ran [1-9]", out, re.M):  # a file that ran no test is a typo, not a pass
                bad.append(name)
                print(f"=== {name}\n{out}")
    print(f"Ran {ran} tests from {len(names)} files in {time.time() - t0:.0f} s: " + (f"FAILED {' '.join(bad)}" if bad else "OK"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
