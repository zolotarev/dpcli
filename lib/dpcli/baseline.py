"""A task's checks on the code before the task: which failures are old, which tests pass without the change."""
import contextlib
import json
import os
import re
import shutil
from pathlib import Path

from . import copies
from .util import DpError, pretty, short

# what differs between two runs of the same failure: colours, durations, addresses, line numbers
NOISE = re.compile(r"\x1b\[[\d;]*m|\b\d+(?:[.,]\d+)?\s?m?s\b|0x[0-9a-f]+|(?<=:)\d+(?::\d+)?|(?<=\()\d+,\d+(?=\))|(?<=line )\d+")


def _alive(pid):
    try:
        os.kill(int(pid), 0)
    except (ValueError, ProcessLookupError):
        return False
    except OSError:
        pass
    return True


@contextlib.contextmanager
def base_copy(near, rev):
    """Temporary set-up copy of rev next to `near`, removed afterwards; copies left by killed runs are removed too."""
    for old in near.parent.glob(f"{near.name}-base-*"):
        if not _alive(old.name.rpartition("-")[2]):
            copies.rollback(old)
    path = near.with_name(f"{near.name}-base-{os.getpid()}")
    copies.create(path, None, rev)
    try:
        bad = [x for x in copies.setup(path, keep_bg=False) if "ERROR" in x or "not decrypted" in x]
        if bad:
            raise DpError(f"copy of the base not set up: {short(bad[0], 120)}")
        yield path
    finally:
        copies.rollback(path)


def moved(check, cwd, path):
    """The check with absolute paths of the task's copy turned into the base copy's."""
    out = json.dumps(check)
    for p in (str(cwd), pretty(cwd)):
        out = re.sub(re.escape(json.dumps(p)[1:-1]) + r"(?![\w.-])", lambda _: json.dumps(str(path))[1:-1], out)
    return json.loads(out)


def overlay(files, cwd, path):
    """The task's version of files over the base copy (a file the task deleted is deleted)."""
    for f in files:
        src, dst = Path(cwd) / f, path / f
        if src.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.unlink(missing_ok=True)  # may be a hard link into another copy
            shutil.copy2(src, dst)
        else:
            dst.unlink(missing_ok=True)


def new_errors(log, base_log, err):
    """Error lines of log that base_log does not have; None — log has no error lines to compare."""
    def lines(p):
        body = Path(p).read_text(errors="replace").partition("\n[exit ")[2].splitlines()[1:]
        return {NOISE.sub("", x).strip(): x.strip() for x in body if err.search(x)}
    mine = lines(log)
    return [x for k, x in mine.items() if k not in lines(base_log)] if mine else None


def verdict(base_ok, base_val, log, base_log, err):
    """(new | old | mixed | unclear, text) for a check that fails with the task. A check can fail on the base for another
    reason (the test file is not there yet), so the error lines are compared, not only the results."""
    if base_ok:
        return "new", "new: passes on the base"
    fresh = new_errors(log, base_log, err)
    if fresh is None or base_val.startswith("timeout"):
        return "unclear", f"fails on the base too ({base_val}); compare the logs"
    if not fresh:
        return "old", "not new: the base fails with the same errors"
    return "mixed", f"fails on the base too, but {len(fresh)} error line(s) are new: " + " | ".join(short(x, 100) for x in fresh[:3])
