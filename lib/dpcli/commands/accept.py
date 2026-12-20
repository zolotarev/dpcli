"""accept: run the card checks (optionally in the background via job)."""
import concurrent.futures as cf
import fnmatch
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from .. import agents, baseline, complexity, config, copies, gitx, reexec
from ..journal import add_event, by_default, expect_arg, find_task
from ..util import CLI, TIMED_OUT, DpError, die, now, read_json, read_jsonl, rel, run_bash, short, write_json
from .feedback import progress
from .jobs import job_start, qualify, tmux_args, tmux_opts


def parse_expect(exp):
    if exp is None:
        return {"exit": 0}
    if isinstance(exp, dict):
        return exp
    s = str(exp).strip()
    if s.startswith("{"):
        return expect_arg(s)
    if s.startswith("exit="):
        return {"exit": int(s[5:])}
    if s.startswith("!re:"):
        return {"not_re": s[4:]}
    if s.startswith("re:"):
        return {"re": s[3:]}
    if s == "tests":
        return {"tests": True}
    if s.startswith("num:"):
        body, _, cond = s[4:].rpartition(" ")
        m = re.fullmatch(r"(>=|<=|==|<|>)(-?[\d.eE+-]+)", cond)
        if not m:
            raise DpError(f"expect «{s}»: expected 'num:<regex> <op><number>'")
        key = {">=": "min", "<=": "max", "==": "eq", ">": "gt", "<": "lt"}[m[1]]
        return {"num": body, key: float(m[2])}
    raise DpError(f"expect «{s}»: not understood (exit=N | re:… | !re:… | num:<regex> <op>N | tests)")


TESTS_SUMMARY = r"(?P<total>\d+) (?:тестов|tests?), (?P<failed>\d+) (?:упало|failed)(?:, (?P<skipped>\d+) (?:пропущено|skipped))?"
EMPTY_RUN = r"No projects matched the filters"


def tests_summary_rx():
    """Regex for the test-run summary: checks.tests_summary (groups total, failed; skipped optional)."""
    src = config.get("checks.tests_summary") or TESTS_SUMMARY
    try:
        rx = re.compile(src, re.M)
    except re.error as e:
        raise DpError(f"checks.tests_summary «{src}»: invalid regex ({e})")
    if not {"total", "failed"} <= set(rx.groupindex):
        raise DpError(f"checks.tests_summary «{src}»: groups (?P<total>…) and (?P<failed>…) required")
    return rx


def judge(exp, code, out):
    """(pass, value)."""
    ok, vals = True, []
    if "exit" in exp:
        ok &= code == exp["exit"]
        vals.append(f"exit {code}")
    if exp.get("tests"):
        m = list(tests_summary_rx().finditer(out))
        if m:
            g = m[-1].groupdict()
            tot, fail, skip = (int(g.get(k) or 0) for k in ("total", "failed", "skipped"))
            # with a passed group the total may count skipped tests: a filter matching nothing must not pass
            ran = int(g.get("passed") or 0) + fail if "passed" in g else tot
            ok &= fail == 0 and ran > 0
            vals.append(f"{tot - fail}/{tot}" + (f" (skipped {skip})" if skip else ""))
            if fail:
                names = re.findall(r"^\s*FAIL (\S+)", out, re.M)
                vals.append("FAIL " + ",".join(n.split("::")[-1] for n in names[:3]))
        else:  # summary (checks.tests_summary) not printed: judge by the runner's exit code
            ok &= code == 0
            if "exit" not in exp:
                vals.append(f"exit {code}")
    if exp.get("re"):
        m = re.search(exp["re"], out, re.M)
        ok &= bool(m)
        vals.append(short(m[0], 40) if m else "no match")
    if exp.get("not_re"):
        m = re.search(exp["not_re"], out, re.M)
        ok &= not m
        if m:
            vals.append("found: " + short(m[0], 40))
    if exp.get("num"):
        m = list(re.finditer(exp["num"], out, re.M))
        if not m:
            return False, "number not found"
        g = m[-1]
        try:
            v = float((g.group(1) if g.groups() else g.group(0)).replace(",", "."))
        except ValueError:
            return False, f"not a number: {short(g[0], 30)}"
        for k, f in (("min", lambda x, y: x >= y), ("max", lambda x, y: x <= y), ("eq", lambda x, y: abs(x - y) < 1e-12),
                     ("gt", lambda x, y: x > y), ("lt", lambda x, y: x < y)):
            if k in exp:
                ok &= f(v, float(exp[k]))
        vals.append(f"{v:g}")
    # a filter that matches no package exits 0 having done nothing: `pnpm --filter <typo> build` must not pass
    # skipped when the expectation already tests the output; checks.empty_run: '' disables it
    src = config.get("checks.empty_run")
    src = EMPTY_RUN if src is None else str(src)
    if src and not any(exp.get(k) for k in ("re", "not_re", "num")):
        try:
            m = re.search(src, out, re.M)
        except re.error as e:
            raise DpError(f"checks.empty_run «{src}»: invalid regex ({e})")
        if m:
            ok, vals = False, vals + ["ran nothing: " + short(m[0], 40)]
    return bool(ok), "; ".join(vals) or f"exit {code}"


# a pager waits for a key, progress bars flood the log
QUIET_ENV = {"PAGER": "cat", "GIT_PAGER": "cat", "MANPAGER": "cat", "PIP_PROGRESS_BAR": "off", "TQDM_DISABLE": "1",
             "npm_config_progress": "false"}


def check_env(tid):
    """Check environment: QUIET_ENV, DPCLI_TASK, over them checks.env ({tmpdir} is a fresh temp dir per check)."""
    env = {**os.environ, **QUIET_ENV, "DPCLI_TASK": tid}
    tmp = None
    for k, v in (config.get("checks.env") or {}).items():
        v = str(v)
        if "{tmpdir}" in v and tmp is None:
            tmp = tempfile.mkdtemp(prefix="dpcli-")
        env[str(k)] = os.path.expanduser(config.subst(v.replace("{tmpdir}", tmp or ""), task=tid))
    return env


def run_check(c, cwd, logdir, idx, tid):
    name = c.get("name", f"check{idx}")
    cmd = c.get("cmd")
    if not cmd and c.get("tests"):
        tpl = config.get("checks.tests")
        if not tpl:
            return name, False, "tests check unavailable: no checks.tests template in config", "", 0
        cmd = str(tpl).replace("{filter}", str(c["tests"]))
    if not cmd:
        return name, False, "no cmd", "", 0
    exp = parse_expect({"tests": True} if c.get("tests") and "expect" not in c else c.get("expect"))
    wd = Path(os.path.expanduser(c.get("cwd") or cwd))
    if not wd.is_absolute():
        wd = Path(cwd) / wd
    env = check_env(tid)
    safe = re.sub(r"[^\w.-]+", "_", name)
    if len(safe.encode()) > 120:  # NAME_MAX is 255 bytes; a filter with several paths overflows it
        safe = safe.encode()[:100].decode(errors="ignore") + "-" + hashlib.sha1(name.encode()).hexdigest()[:10]
    log = logdir / f"{safe}.log"  # by name: --only or a re-created check must not leave stale logs under other numbers
    waiting = (logdir / f"{safe}.waiting").resolve()
    env["DPCLI_WAITING"] = str(waiting)
    t0 = time.time()
    code, out = run_bash(cmd, c.get("timeout", 900), paused=waiting, cwd=wd, env=env, stdin=subprocess.DEVNULL)  # `prettier --check` reads stdin
    waiting.unlink(missing_ok=True)
    dur = time.time() - t0
    log.write_text(f"$ cd {wd}\n$ {cmd}\n[exit {code}, {dur:.0f} s]\n\n{out}")
    ok, val = judge(exp, code, out) if code != 124 else (False, "exit 124")
    if code == 124 and TIMED_OUT in out[-60:]:  # else the command's own 124, e.g. lock --timeout
        val = f"timeout {c.get('timeout', 900)} s (--check-timeout)"
    if not ok and "exit" in val and len(val) < 12:
        tail = [x for x in out.strip().splitlines() if x.strip()][-1:] or [""]
        val += " · " + short(tail[0], 60)
    return name, ok, val, str(log), dur


ERR_LINE = re.compile(r"(?<!\b0 )(?:error|fail|exception|traceback)", re.I)


def fail_tail(log, n=15):
    """Why a check failed: the last lines of its output, indented, and the first 3 error lines above them with their
    numbers in the log (the first error is often near the start)."""
    lines = [x.rstrip("\r").rsplit("\r", 1)[-1].rstrip() for x in Path(log).read_text(errors="replace").split("\n")]
    start = next((i for i, x in enumerate(lines) if x.startswith("[exit ")), 0) + 1  # after the header
    body = [(i, x) for i, x in enumerate(lines[start:], start + 1) if x.strip()]
    if len(body) < 2:  # a single line is already in the result
        return ""
    head = [f"{i}: {x}" for i, x in body[:-n] if ERR_LINE.search(x)][:3]
    head += [f"… last {n} of {len(body)} lines"] if len(body) > n else []
    return "".join(f"    {short(x, 200)}\n" for x in head + [x for _, x in body[-n:]])


_NOTE = re.compile(r"\s+(?:—|–|-|\(|:)(?:\s|$)")


def _pat(entry):
    """Patterns from a scope entry: path/glob. The path may contain spaces ("docs/My notes/Contract.md") and be followed by
    a note ("src/x.py — function f"): take the backtick-quoted text, else everything before " — "/" - "/" ("/": ";
    with no note, both the whole line and its first word qualify (legacy behaviour). -> list of patterns."""
    e = str(entry).strip()
    q = re.match(r"^`([^`]+)`", e)
    if q:
        return [q.group(1).strip()]
    m = _NOTE.search(e)
    head = (e[:m.start()] if m else e).strip().strip("'\"")
    first = e.split()[0].strip("`'\"") if e.split() else ""
    return [x for x in dict.fromkeys([head, first]) if x]


def _hit(path, pat):
    p = pat.rstrip("/").removeprefix("./")
    if path == p or path.startswith(p + "/"):  # literal first: router directories like [slug] are names
        return True
    return any(ch in pat for ch in "*?[") and any(fnmatch.fnmatch(path, g) for g in (pat, pat.replace("**/", ""), p + "/*"))


def path_in(path, pats):
    """Path matches a pattern (glob: * ? [, ** = any directories; or a file/directory prefix) and no `!pattern`."""
    pats = [p for p in pats if p]
    return (any(_hit(path, p) for p in pats if not p.startswith("!"))
            and not any(_hit(path, p[1:]) for p in pats if p.startswith("!")))


EXCLUDE_WORDS = {"кроме", "except", "excluding"}  # unambiguous only: notes like "(but only f())" are fine


def check_bounds(card):
    """scope/dont_touch are paths or globs; exclusions are `!pattern` entries, not prose; scope must not lie inside
    dont_touch — both made accept fail on files the card itself requires. Prose is detected by an exclusion word
    after the first word of the path part or at the start of a note (so `docs/My notes except.md` needs backticks)."""
    for key in ("scope", "dont_touch"):
        for e in card.get(key) or []:
            if str(e).lstrip().startswith("`"):
                continue  # `a path with spaces` — the path is explicit
            m = _NOTE.search(str(e))  # the path part, and a note that *starts* with an exception ("(except a.py)")
            words = (str(e)[:m.start()] if m else str(e)).lower().split()[1:]
            note = str(e)[m.end():].strip(" (").lower().split()[:1] if m else []
            if EXCLUDE_WORDS & {w.strip("()[],;:") for w in words + note}:
                raise DpError(f"{key} \"{e}\": write exclusions as separate entries `!<path>`, not as text "
                              f"(e.g. --dont-touch src/api/ --dont-touch '!src/api/a.py'); an old entry: remove it with "
                              f"task set <ID> '{key}-={e}'")
    dont = [p for x in card.get("dont_touch") or [] for p in _pat(x)]
    for e in card.get("scope") or []:
        for s in _pat(e):
            fixed = re.split(r"[*?\[]", s)[0].rsplit("/", 1)[0] if any(ch in s for ch in "*?[") else s  # glob's fixed dir
            if s and not s.startswith("!") and fixed and f"!{s}" not in dont and path_in(fixed.rstrip("/"), dont):
                raise DpError(f"scope \"{s}\" lies inside dont_touch: add --dont-touch '!{s}' or narrow dont_touch")


def changed_files(cwd, base):
    """Net changes of the branch (base...HEAD) made by its own commits, plus uncommitted (incl. untracked).
    Files only brought in by merges are not the task's work; a file added and reverted is no change. Accepted
    limitation: edits made while resolving a merge, or work merged from a sub-branch, are not checked."""
    q = ("-c", "core.quotepath=off")
    net = gitx.gitr(*q, "diff", "--name-only", "-z", f"{base}...HEAD", cwd=cwd)
    own = gitx.gitr(*q, "log", "--first-parent", "--no-merges", "--format=", "--name-only", "-z", f"{base}..HEAD", cwd=cwd)
    if net.returncode or own.returncode:
        raise DpError(f"git diff/log {base}...HEAD: {gitx.gerr(net if net.returncode else own)}")
    files = set(net.stdout.split("\0")) & {f.strip("\n") for f in own.stdout.split("\0")}
    files.update(f for _xy, f in gitx.status_entries(cwd, "--untracked-files=all"))
    return sorted(f for f in files if f)


def task_files(card, cwd, mod):
    """(the task's changed files without the journal, logs, generated and ignored ones, the revision they are compared
    with); None — cwd is not on the task's branch."""
    br, base = card.get("branch"), card.get("base") or config.module_branch(mod)
    cur = gitx.git("branch", "--show-current", cwd=cwd)
    no_copy = not (card.get("copy") and Path(card["copy"]).expanduser().is_dir())
    if br and cur != br and not no_copy:
        return None
    # a --no-copy card's work is the uncommitted changes of the copy it runs in
    loose = br and cur != br
    files = sorted({f for _xy, f in gitx.status_entries(cwd, "--untracked-files=all")}) if loose else changed_files(cwd, base)
    skip = [f"{config.plan_dir()}/{mod}/", str(config.get("checks.log_dir") or "build/dpcli")]
    skip += [str(d) for d in config.get("gc.ignore_dirs") or []]
    hp = copies.hooks_dir(cwd)
    skip += [hp] if hp else []  # hooks dir (.husky/_) is copy setup, not task work
    globs = [str(g) for g in config.get("gc.ignore_globs") or []]
    # a submodule pointer drifts with the copy's checkout; a deliberate pointer move also skips dont_touch
    subs = {e.split("\t", 1)[1] for e in gitx.git("ls-files", "--stage", "-z", "--", *files, cwd=cwd).split("\0")
            if e.startswith("160000")} if files else set()
    files = [f for f in files if f not in subs and not path_in(f, skip) and not any(fnmatch.fnmatch(f.rsplit("/", 1)[-1], g) for g in globs)
             and not any(f"/{d}/" in f"/{f}" for d in config.get("gc.ignore_dirs") or [])]
    return files, "HEAD" if loose else gitx.git("merge-base", base, "HEAD", cwd=cwd) or "HEAD"


def scope_check(card, cwd, mod):
    """(True | "warn" = files outside scope | False = dont_touch | None = skipped, value)."""
    scope = [p for x in card.get("scope") or [] for p in _pat(x)]
    if not any(scope):
        return None, "skipped: empty scope"
    base = card.get("base") or config.module_branch(mod)
    try:
        work = task_files(card, cwd, mod)
    except DpError as e:
        return False, str(e)
    if work is None:
        return None, f"skipped: {rel(cwd)} is not on task branch {card.get('branch')}"
    files = work[0]
    dont = [p for x in card.get("dont_touch") or [] for p in _pat(x)]
    out = [f for f in files if not path_in(f, scope)]
    bad = [f for f in files if path_in(f, dont)]
    merges = gitx.git("rev-list", "--count", "--merges", "--first-parent", f"{base}..HEAD", cwd=cwd)
    note = f" ({merges} merge commit(s): conflict resolutions not checked)" if merges not in ("", "0") else ""
    if not out and not bad:
        return True, f"{len(files)} file(s) within bounds{note}"
    lst = lambda xs: ", ".join(xs[:10]) + (f" … (+{len(xs) - 10})" if len(xs) > 10 else "")
    if bad:
        return False, f"in dont_touch: {lst(bad)}" + (f"; outside scope: {lst(out)}" if out else "") + note
    # a warning, not FAIL: a needed file the card forgot cost a rework round; dont_touch guards what must not move
    return "warn", f"outside scope: {lst(out)}{note}"


def complexity_check(card, cwd, mod):
    """complexity.check of the task's files; None — nothing to check (no code, turned off, not the task's branch)."""
    limit = config.get("checks.complexity")
    if not str(limit).isdigit():
        raise DpError(f"checks.complexity «{limit}»: a number expected (0 — off)")
    try:
        work = task_files(card, cwd, mod) if int(limit) else None
    except DpError:  # reported by the scope check
        return None
    if not work:
        return None
    files, rev = work

    def new(f):
        p = Path(cwd) / f
        return p.read_bytes() if p.is_file() and not p.is_symlink() else None

    def old(f):
        r = subprocess.run(["git", "show", f"{rev}:{f}"], cwd=cwd, capture_output=True)
        return None if r.returncode else r.stdout
    touched = gitx.git("-c", "core.quotepath=off", "diff", "--no-renames", "--name-only", "-z", rev, cwd=cwd).split("\0")
    return complexity.check([f for f in files if (Path(cwd) / f).is_file()], new, old, touched, int(limit))


def row(ok):
    return "SKIP" if ok is None else "WARN" if ok == "warn" else "PASS" if ok else "FAIL"


TEST_PATH = re.compile(r"(^|[/._-])(tests?|specs?|conftest)([/._-]|$)|[a-z0-9](Tests?|Spec)\.\w+$")


def changed_tests(card, cwd, mod):
    """Test files of the card's base where the task itself removed or rewrote lines (deleted, renamed): a check may pass
    because of it. shortcut: added lines alone (a skip marker) are not seen; match the markers if that shows up."""
    br, base = card.get("branch"), card.get("base") or config.module_branch(mod)
    if gitx.git("branch", "--show-current", cwd=cwd) != br:
        if card.get("copy") and Path(card["copy"]).expanduser().is_dir():
            return []  # not the task's work
        base = "HEAD"  # --no-copy: the work is the uncommitted changes
    diff = ("-c", "core.quotepath=off", "diff", "--no-renames", "--diff-filter=MDT", "-z")
    stat = gitx.git(*diff, "--numstat", "--ignore-space-at-eol", gitx.git("merge-base", base, "HEAD", cwd=cwd) or "HEAD", cwd=cwd).split("\0")
    old = {x[2] for x in (r.split("\t", 2) for r in stat) if len(x) == 3 and x[1] != "0"}  # added, removed, path
    own = gitx.git("-c", "core.quotepath=off", "log", "--first-parent", "--no-merges", "--no-renames", "--format=",
                   "--name-only", "-z", f"{base}..HEAD", cwd=cwd).split("\0") + gitx.git(*diff, "--name-only", "HEAD", cwd=cwd).split("\0")
    return sorted(f for f in old & {x.strip("\n") for x in own} if TEST_PATH.search(f))


def on_base(a, card, by_name, cwd, mod, res, logdir):
    """Rows [(state, label, text)] from runs on the code before the task: `--baseline` — is a failure older than the task;
    a check marked `proves` that passed — does it fail with the task's tests but without its change. Results are kept in
    baseline.json for the same base, check and tests."""
    jobs = [("baseline", n, log) for n, ok, _, log, _ in res if a.baseline and not ok and log]
    jobs += [("proves", n, log) for n, ok, _, log, _ in res if ok and by_name[n].get("proves")]
    work = task_files(card, cwd, mod) if jobs else None
    if not work or not work[0]:  # merged or another branch: there is no "before"
        return [("SKIP", k, f"{n}: no changes of the task in {rel(cwd)}") for k, n, _ in jobs]
    files, rev = work
    tests = [f for f in files if TEST_PATH.search(f)]
    body = {f: (Path(cwd) / f).read_bytes() if (Path(cwd) / f).is_file() else b"" for f in tests}
    stamp = {"baseline": "", "proves": hashlib.sha1(b"".join(f.encode() + b"\0" + body[f] for f in sorted(tests))).hexdigest()}
    path = logdir / "baseline.json"
    store = read_json(path) or {}
    key = lambda kind, n: [gitx.git("rev-parse", rev, cwd=cwd), check_key(by_name[n]), stamp[kind]]
    kept = lambda r, k, n: r.get("key") == key(k, n) and Path(r["log"]).is_file()  # logs may have been cleaned up
    todo = [(k, n) for k, n, _ in jobs if a.fresh or not kept(store.get(f"{k}:{n}") or {}, k, n)]
    if todo:
        try:
            with baseline.base_copy(config.task_copy(mod, a.id), key(*todo[0])[0]) as copy:
                for kind, n in todo:  # baseline first: proves puts the task's tests over the copy
                    if kind == "proves":
                        baseline.overlay(tests, cwd, copy)
                    print(f"… {n} on the base", file=sys.stderr, flush=True)
                    (logdir / kind).mkdir(exist_ok=True)
                    _, ok, val, log, _ = run_check(baseline.moved(by_name[n], cwd, copy), copy, logdir / kind, 0, a.id)
                    store[f"{kind}:{n}"] = {"key": key(kind, n), "ok": ok, "val": val, "log": log, "tests": len(tests)}
        except DpError as e:
            return [("SKIP", k, f"{n}: {e}") for k, n, _ in jobs]
        write_json(path, store)
    return [base_row(k, n, log, store[f"{k}:{n}"]) for k, n, log in jobs]


def print_on_base(rows, w):
    """Prints the rows of on_base -> their part of the event note."""
    for state, label, text in rows:
        print(f"{state} {label:<{w}} {text}")
    return "".join(f"; {label}={state}:{short(text, 60)}" for state, label, text in rows if state != "PASS")


def baseline_hint(a, failed):
    return f"; failing before the task? {CLI} accept {a.id} --baseline" if failed and not a.baseline else ""


def base_row(kind, name, log, r):
    if kind == "baseline":
        return "BASE", kind, f"{name}: {baseline.verdict(r['ok'], r['val'], log, r['log'], ERR_LINE)[1]}  [{rel(r['log'])}]"
    if r["ok"]:
        return "WARN", kind, f"{name}: passes without the change too: the tests prove nothing, make one fail on the old code"
    if r["val"].startswith("timeout"):
        return "SKIP", kind, f"{name}: {r['val']} on the base"
    return "PASS", kind, f"{name}: fails without the change ({r['val']})" + ("" if r["tests"] else "; the task changed no test files")


def accept_bg(a, cwd, logdir):
    """Background run (long checks) via job; the job re-runs the same command (accept, land, report --check) to its end."""
    skip = {"--bg", "--fg", "--tmux", "--no-tmux"}
    argv, it = [], iter(sys.argv[1:])
    for x in it:
        if x in skip or x.startswith(("--tmux-session=", "--timeout=")):
            continue
        if x in ("--timeout", "--tmux-session"):
            next(it, None)
            continue
        argv.append(x)
    short_name = f"dp-accept-{a.id}"  # job names are per copy; `job wait` from this copy finds it by the short name
    name = qualify(short_name)
    try:
        job_start(name, a.timeout, [*reexec.self_cmd(), *argv, "--fg", *([] if a.resume else ["--cwd", str(cwd)])], tmux_opts(a))
    except DpError as e:
        die(str(e))
    wait = f"{CLI} job wait {short_name} {a.timeout}"
    if a.resume:  # an executor took the exit for the end and answered "reported" with no report filed
        print(f"NOT done yet: {argv[0]} {a.id} goes on in the job. Answer only after its result: {wait}")
    else:
        print(f"wait: {wait}; result in events ({CLI} log {a.id}), logs in {rel(logdir)}")
    sys.exit(0)


def all_checks(card):
    """The card's checks plus the project's `checks.always`; a card check with the same name replaces the common one."""
    from .task import validate_checks  # lazy: task imports this module
    own, always = card.get("accept") or [], config.get("checks.always") or []
    try:
        validate_checks(always)
    except DpError as e:
        raise DpError(f"config checks.always: {e}")
    names = {c.get("name") for c in own}
    return own + [c for c in always if c["name"] not in names]


def check_key(c):
    """A stored result counts only for the same check definition (task set may change cmd/expect)."""
    return hashlib.sha1(json.dumps(c, sort_keys=True).encode()).hexdigest()[:12]


def code_tree(cwd, mod):
    """Hash of HEAD's files without the module journal: the task branch and its merge into the module branch differ by it."""
    files = gitx.gitr("ls-tree", "-r", "-z", "--full-tree", "HEAD", cwd=cwd).stdout.split("\0")
    code = [f for f in files if not f.partition("\t")[2].startswith(f"{config.plan_dir()}/{mod}/")]
    return hashlib.sha1("\0".join(code).encode()).hexdigest() if files[0] else ""


def clean_tree(cwd, mod):
    """code_tree, or "" when the copy has uncommitted work: a result on it belongs to no commit."""
    skip = [f"{config.plan_dir()}/{mod}/", str(config.get("checks.log_dir") or "build/dpcli")]
    dirty = any(not path_in(f, skip) for _xy, f in gitx.status_entries(cwd, "--untracked-files=all"))
    return "" if dirty else code_tree(cwd, mod)


def reusable(tree, stores):
    """{check name: stored result} that passed on this code (clean_tree)."""
    out = {}
    for s in stores:
        for n, v in (read_json(s) or {}).items():
            if v.get("ok") and tree and v.get("tree") == tree:
                out.setdefault(n, v)
    return out


def last_durations(logdir, home, tid):
    """{check: seconds last time}: results.json of this copy, else the journal's `durs`."""
    last = {}
    for e in read_jsonl(home / "events.jsonl"):
        if e.get("task") == tid and isinstance(e.get("durs"), dict):
            last.update(e["durs"])
    return last | {n: v["dur"] for n, v in (read_json(logdir / "results.json") or {}).items() if v.get("dur") is not None}


def expected_seconds(last, checks, jobs, base=False):
    """Duration of the same checks last time: sum, or the longest one when run in parallel; runs on the base
    (`proves`, with base — any) go one by one on top."""
    durs = [float(last.get(c.get("name")) or 0) for c in checks]
    again = sum(d for d, c in zip(durs, checks) if base or c.get("proves"))
    return (max(durs, default=0) if jobs > 1 else sum(durs)) + again


def run_checks(checks, last, jobs, stop, cwd, logdir, tid):
    """(results, names not run): the quickest last time first, those without history after them in the card's order;
    stop — after a FAIL no more are started, the ones running finish."""
    failed = threading.Event()

    def one(ic):
        i, c = ic
        if stop and failed.is_set():
            return None
        nm = c.get("name", f"check{i}")
        print(f"… {nm}", file=sys.stderr, flush=True)  # progress to stderr, result table to stdout
        r = run_check(c, cwd, logdir, i, tid)
        if not r[1]:
            failed.set()
        print(f"{'PASS' if r[1] else 'FAIL'} {nm} {r[4]:.0f} s", file=sys.stderr, flush=True)
        return r
    order = sorted(enumerate(checks, 1), key=lambda ic: last.get(ic[1].get("name"), float("inf")))
    with cf.ThreadPoolExecutor(max_workers=max(1, jobs)) as ex:
        res = list(ex.map(one, order))
    return [r for r in res if r], [c.get("name", f"check{i}") for (i, c), r in zip(order, res) if not r]


def cmd_accept(a):
    sys.exit(0 if run_accept(a) else 1)


def accept_within(tid, *args):
    """accept as a step of land or report --check -> all PASS? Long checks: the whole command goes on in a job."""
    from ..cli import build
    a = build().parse_args(["accept", tid, *args])
    a.resume = True
    return run_accept(a)


def run_accept(a):
    """-> no FAIL."""
    mod, home = find_task(a.id)
    card = read_json(home / "tasks" / f"{a.id}.json")
    card["accept"] = all_checks(card)
    allnames = [c.get("name") for c in card["accept"]]
    wrong = [n for n in a.only or [] if n not in allnames]
    checks = [c for c in card["accept"] if not a.only or c.get("name") in a.only]
    if wrong or not checks:
        raise DpError(f"{a.id}: no checks {', '.join(wrong)}; the card has: {', '.join(map(str, allnames)) or 'none'}")
    cwd = a.cwd
    if not cwd:
        cp = Path(os.path.expanduser(card.get("copy", ""))) if card.get("copy") else None
        cwd = str(cp) if cp and cp.is_dir() and not a.here else str(gitx.toplevel())
        base = card.get("base") or config.module_branch(mod)
        cur = gitx.git("branch", "--show-current", cwd=cwd)
        if a.here and cp and cp.is_dir() and cur not in (base, card.get("branch")):  # a merged task re-checked on main: false PASS
            raise DpError(f"{a.id}: --here runs the checks on {cur or 'a detached HEAD'}, not on {base}; "
                          f"{CLI} accept {a.id} --cwd <copy on {base}>")
    logdir = config.repo_path(config.get("checks.log_dir", "build/dpcli")) / a.id
    logdir.mkdir(parents=True, exist_ok=True)
    if a.bg:
        return accept_bg(a, cwd, logdir)
    stores = [logdir / "results.json", config.repo_path(config.get("checks.log_dir", "build/dpcli"), root=cwd) / a.id / "results.json"]
    clean = clean_tree(cwd, mod)  # before the checks: they may write files
    old = {} if a.fresh or not clean else reusable(clean, stores)
    reused = [c for c in checks if (old.get(c.get("name")) or {}).get("key") == check_key(c)]
    checks = [c for c in checks if c not in reused]
    last = last_durations(logdir, home, a.id)
    # a result taken ready costs nothing, except the run of `proves` on the base
    est = expected_seconds(last, checks, a.jobs, a.baseline) + sum(last.get(c["name"]) or 0 for c in reused if c.get("proves") and not a.here)
    limit = int(config.get("checks.bg_after", 100) or 0)
    if not a.fg and limit and est > limit:  # a foreground run this long hits the agent's tool timeout
        print(f"{a.id}: last run took ~{est:.0f} s > {limit} s — running in the background ({CLI} accept … --fg to wait here)")
        return accept_bg(a, cwd, logdir)
    # --baseline tells old failures from new ones: an old one must not hide the rest
    res, not_run = run_checks(checks, last, a.jobs, not (a.all or a.baseline), cwd, logdir, a.id)
    defs = {c.get("name", f"check{i}"): c for i, c in enumerate(checks, 1)}
    keys = {n: check_key(c) for n, c in defs.items()}
    defs.update((c["name"], c) for c in reused)
    reused_names = {c["name"] for c in reused}
    for c in reused:
        v = old[c["name"]]
        res.append((c["name"], True, f"{v.get('val')} · reused ({v.get('head')}, --fresh re-runs)", "", 0))
        keys[c["name"]] = v["key"]
    sc_ok, sc_val = scope_check(card, cwd, mod)
    tests = changed_tests(card, cwd, mod)
    cx = complexity_check(card, cwd, mod)
    w = max(len(r[0]) for r in res + [("changed-tests" if tests else "complexity" if cx else "scope",)])
    for name, ok, val, log, dur in res:
        print(f"{'PASS' if ok else 'FAIL'} {name:<{w}} {val}" + (f"  [{rel(log)}]" if log and (not ok or a.full) else ""))
        if not ok and log:
            print(fail_tail(log), end="")
    if not_run:
        print(f"NOT RUN {len(not_run)}: {', '.join(not_run)} (stopped at the first FAIL; --all runs every check)")
    print(f"{row(sc_ok)} {'scope':<{w}} {sc_val}")
    if cx:
        print(f"{row(cx[0])} {'complexity':<{w}} {cx[1]}")
    if tests:
        tests = ", ".join(tests[:10]) + (f" … (+{len(tests) - 10})" if len(tests) > 10 else "")
        print(f"WARN {'changed-tests':<{w}} {tests}")
    base_note = print_on_base(on_base(a, card, defs, cwd, mod, res, logdir), w)
    npass = sum(r[1] for r in res)
    failed = [n for n, ok in (("scope", sc_ok), ("complexity", cx and cx[0])) if ok is False]
    allok = npass == len(res) and not failed
    stash = gitx.git("stash", "list", cwd=cwd).splitlines()
    if stash:  # refs/stash is shared by all worktrees: a pop in one copy takes another task's changes
        print(f"warning: git stash has {len(stash)} entr{'y' if len(stash) == 1 else 'ies'} shared by all copies — "
              f"commit instead of stashing; check `git stash list` before any pop", file=sys.stderr)
    print(f"{a.id}: {npass}/{len(res) + len(not_run)}{''.join(f' + FAIL {n}' for n in failed)} in {rel(cwd)}"
          + ("" if allok else "; logs " + rel(logdir))
          + baseline_hint(a, npass < len(res)))
    # summary over all card checks: latest result of each (for the copy's current HEAD)
    head = gitx.gitr("rev-parse", "--short", "HEAD", cwd=cwd).stdout.strip()
    tree = code_tree(cwd, mod)
    resf = logdir / "results.json"
    store = read_json(resf) or {}
    for name, ok, val, log, dur in res:
        if name in reused_names:  # reused: its record, possibly from the task copy's store
            store[name] = old[name]
            continue
        store[name] = {"ok": ok, "val": val, "t": now(), "head": clean and head, "tree": clean, "key": keys.get(name), "dur": round(dur)}
    for name in not_run:  # an older result, maybe of other uncommitted work: only its duration is of use
        if name in store:
            store[name].update(head=None, tree=None)
    write_json(resf, store)
    cur = {n: store[n] for n in allnames if n in {r[0] for r in res} or n in store and (store[n].get("tree") or store[n].get("head")) in (tree, head)}
    n_ok = sum(1 for v in cur.values() if v["ok"])
    if a.only or len(cur) + len(not_run) < len(allnames):
        gaps = [f"{n}={'FAIL' if n in cur else ('stale' if n in store else 'not run')}"
                for n in allnames if n not in cur or not cur[n]["ok"]]
        print(f"Card total ({head}): {n_ok}/{len(allnames)} PASS" + (f"; missing: {', '.join(gaps)}" if gaps else ""))
    if not a.dry:
        summ = "; ".join(f"{n}={'ok' if cur[n]['ok'] else 'FAIL'}:{short(cur[n]['val'], 30)}" for n in cur)
        if not_run:
            summ += f"; not run: {', '.join(not_run)}"
        if sc_ok is not True:
            summ += f"; scope={row(sc_ok)}:{short(sc_val.removeprefix('skipped: '), 60)}"
        if cx and cx[0] is not True:
            summ += f"; complexity={row(cx[0])}:{short(cx[1].removeprefix('skipped: '), 60)}"
        if tests:
            summ += f"; changed-tests=WARN:{short(tests, 60)}"
        summ += base_note
        full_set = n_ok == len(allnames)
        need_rev = agents.needs_review(card.get("type")) and not a.here and not a.no_review
        kind = "accepted" if allok and full_set and not a.no_accept and not need_rev else "checked"
        add_event(home, a.id, kind, by_default(a), note=f"{n_ok}/{len(allnames)} {summ}", commits=a.commit,
                  head=head if allok and full_set else None,  # merge warns about commits after it
                  durs={name: round(dur) for name, ok, val, log, dur in res if name not in reused_names},
                  reused=len(reused) or None)
        if allok and full_set and need_rev:
            print(f"{a.id}: PASS -> review: {agents.reviewer_name()} (job: {CLI} task brief {a.id} --review), verdict: {CLI} review {a.id}")
        if not a.resume:  # land prints it after `merged`
            print(progress(mod, home))
    return allok


def register(sp):
    q = sp.add_parser("accept", help="run the card checks -> PASS/FAIL, result goes to events")
    q.add_argument("id"); q.add_argument("--only", action="append", metavar="NAME")
    q.add_argument("--cwd", help="where to run (default: the task copy if any, else the current one)")
    q.add_argument("--here", action="store_true", help="in the current copy (after merging into the module branch)")
    q.add_argument("-j", "--jobs", type=int, default=1); q.add_argument("--commit", action="append")
    q.add_argument("--dry", action="store_true", help="do not write the event")
    q.add_argument("--fresh", action="store_true", help="run every check, even one that passed on this tree")
    q.add_argument("--all", action="store_true", help="don't stop at the first FAIL (default: quickest checks first, stop at a FAIL)")
    q.add_argument("--baseline", action="store_true",
                   help="run the failed checks on the code before the task too: which failures are old (the verdict stays); implies --all")
    q.add_argument("--no-accept", dest="no_accept", action="store_true", help="record checked even if all PASS")
    q.add_argument("--no-review", dest="no_review", action="store_true",
                   help="types with dpcli_review: accepted without review (default: PASS -> checked, awaits reviewer)")
    q.add_argument("--full", action="store_true", help="log paths for PASS too"); q.add_argument("--by")
    q.add_argument("--fg", action="store_true", help="stay in the foreground even if the checks are known to be long")
    q.add_argument("--bg", action="store_true", help=f"in the background via job (long checks); wait with {CLI} job wait dp-accept-<ID>")
    q.add_argument("--timeout", type=int, default=3600, metavar="SEC", help="with --bg: overall background timeout (3600)")
    tmux_args(q)
    q.set_defaults(func=cmd_accept, resume=False)
