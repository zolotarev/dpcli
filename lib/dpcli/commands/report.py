"""report (executor report) and review (reviewer verdict)."""
import argparse
import difflib
import json
import sys
from pathlib import Path

from .. import config, gitx
from ..journal import (ID_RE, SEVERITY, add_event, all_modules, by_default, count_sev, find_task, module_meta, open_remarks,
                       rev_tag, task_states)
from .feedback import rework_cap
from ..util import CLI, DpError, now, read_json, rel, short, write_json

REPORT_STATUS = {"done", "partial", "blocked", "failed"}
VERDICTS = ("accept", "rework")
MAX_ISSUES = 7


def stdin_redirected():
    """`< file` only; pipes need an explicit `-` (an idle open pipe in agent shells must not block)."""
    import os
    import stat
    try:
        return stat.S_ISREG(os.fstat(0).st_mode)
    except OSError:
        return False


def report_file(tid):
    """Per-task report file in the copy: a shared path (/tmp/r.json) let parallel agents overwrite each other."""
    return config.repo_path(config.get("checks.log_dir", "build/dpcli")) / tid / "report.json"


def report_template():
    return {
        "id": "<task ID>",
        "status": "done | partial | blocked | failed",
        "summary": "1-3 sentences: what was done",
        "commits": ["abc1234 short description"],
        "checks": [{"name": "check name from the card or your own", "value": "number/result", "pass": True}],
        "not_done": ["what failed and why"],
        "questions": ["open question for the coordinator"],
        "images": [f"{config.get('artifacts_dir', 'build/artifacts')}/<task>/01_….png"],
        "how_to_check": f"command or {CLI} accept <ID>",
        "uncertain": [{"where": "file:line", "why": "what you are unsure about, or how you deviated from the card", "checked": "what you already checked"}],
        "dp_feedback": "process friction: what dpcli lacked, which rule/card/permission got in the way, where extra rounds went (may be empty)",
        "extra": {"your_number": "free-form object for your own numbers/tables (may be omitted)"},
    }


def validate_report(r, card):
    errs = []
    if not isinstance(r, dict):
        return ["report must be a JSON object"]
    if r.get("status") not in REPORT_STATUS:
        errs.append(f"status ∈ {sorted(REPORT_STATUS)}")
    if not isinstance(r.get("summary"), str) or not r.get("summary"):
        errs.append("summary must be a non-empty string")
    for k in ("commits", "not_done", "questions", "images"):
        if k in r and not isinstance(r[k], list):
            errs.append(f"{k} must be a list")
    if r.get("status") == "done" and not r.get("commits"):
        errs.append("status=done without commits")
    for i, c in enumerate(r.get("checks", []) or []):
        if not isinstance(c, dict) or "name" not in c or "pass" not in c:
            errs.append(f"checks[{i}]: name, value, pass required")
    names = {c.get("name") for c in r.get("checks", []) or [] if isinstance(c, dict)}
    miss = [c["name"] for c in (card or {}).get("accept", []) if c.get("name") not in names]
    if miss and r.get("status") == "done":
        errs.append(f"missing check results: {', '.join(miss)} (no PASS on the committed code; report <ID> --check runs them)")
    if "extra" in r and not isinstance(r["extra"], dict):
        errs.append("extra must be an object")
    want = [k for k in (card or {}).get("report_extra", []) or [] if isinstance(k, str)]
    for k in want:
        if k in r:
            continue
        alt = match_extra_key(k, [x for x in r if x not in want])
        if alt:  # case/unique prefix: rename to the card key
            r[k] = r.pop(alt)
            continue
        near = difflib.get_close_matches(k, [x for x in r if x not in want], n=1, cutoff=0.5)
        errs.append(f"missing field \"{k}\" (report_extra)" + (f"; similar \"{near[0]}\" exists: rename it" if near else "")
                    + ("" if len(want) < 2 else f"; expected: {', '.join(want)}"))
    return errs


def match_extra_key(k, keys):
    """Report key matching a card key: case-insensitive or unique prefix (either direction, 3+ chars)."""
    kl = k.lower()
    ci = [x for x in keys if isinstance(x, str) and x.lower() == kl]
    if len(ci) == 1:
        return ci[0]
    pre = [x for x in keys if isinstance(x, str) and len(x) >= 3 and len(kl) >= 3
           and (kl.startswith(x.lower()) or x.lower().startswith(kl))]
    return pre[0] if len(pre) == 1 else None


def fill_report(r, card, mod):
    """What dpcli knows itself: the checks that passed on the committed code, the commits of the task branch."""
    from .accept import check_key, clean_tree, reusable
    cp = Path(card.get("copy") or "").expanduser()
    cwd = cp if card.get("copy") and cp.is_dir() else gitx.toplevel()
    log = Path(config.get("checks.log_dir", "build/dpcli")) / card["id"] / "results.json"
    ready = reusable(clean_tree(cwd, mod), [config.repo_path(log), config.repo_path(log, root=cwd)])
    checks = r.get("checks") or []
    if isinstance(checks, list):
        have = {c.get("name") for c in checks if isinstance(c, dict)}
        r["checks"] = checks + [{"name": c["name"], "value": ready[c["name"]].get("val"), "pass": True} for c in card.get("accept") or []
                                if c["name"] not in have and (ready.get(c["name"]) or {}).get("key") == check_key(c)]
    if not r.get("commits") and gitx.git("branch", "--show-current", cwd=cwd) == card.get("branch"):
        r["commits"] = gitx.git("log", "--first-parent", "--no-merges", "--reverse", "--format=%h %s", f"{card['base']}..HEAD", cwd=cwd).splitlines()


def finish_checks(a, card):
    """report --check: merge the fresh module branch, run the card's checks; a failure files no report."""
    from .accept import accept_within
    from .task import cmd_task_sync
    if gitx.copy_of(card.get("branch") or ""):
        cmd_task_sync(argparse.Namespace(id=a.id, message=None, trailer=None))
    if not accept_within(a.id, "--dry", *(["--fg"] if a.fg else [])):
        raise DpError(f"{a.id}: report not filed: fix and run again, or status partial|blocked and {CLI} report {a.id}")


def cmd_report(a):
    if a.template:
        t = report_template()
        if a.id:  # the card's check names, its report_extra keys as top-level fields
            _, home = find_task(a.id)
            card = read_json(home / "tasks" / f"{a.id}.json") or {}
            t["id"] = a.id
            t["checks"] = [{**t["checks"][0], "name": c["name"]} for c in card.get("accept") or []] or t["checks"]
            for k in card.get("report_extra") or []:
                t[k] = "… (required card field)"
        print(json.dumps(t, ensure_ascii=False, indent=2))
        return
    if not a.id:
        raise DpError("task ID required")
    mod, home = find_task(a.id)
    card = read_json(home / "tasks" / f"{a.id}.json")
    p = home / "tasks" / f"{a.id}.report.json"
    if a.show:
        r = read_json(p)
        if not r:
            raise DpError(f"{a.id}: no report")
        if a.full:
            print(json.dumps(r, ensure_ascii=False, indent=2))
            return
        L = [f"{a.id} {r.get('status')}: {short(r.get('summary', ''), 300)}"]
        if r.get("commits"):
            L.append("commits: " + "; ".join(short(c, 60) for c in r["commits"]))
        for c in r.get("checks", []) or []:
            L.append(f"  {'PASS' if c.get('pass') else 'FAIL'} {c.get('name')} {short(c.get('value', ''), 80)}")
        for k, t in (("not_done", "not done"), ("questions", "question")):
            L += [f"{t}: {short(x, 200)}" for x in r.get(k, []) or []]
        if r.get("images"):
            L.append(f"images: {len(r['images'])} ({rel(Path(r['images'][0]).parent)})")
        for u in r.get("uncertain", []) or []:
            if isinstance(u, dict):
                L.append(f"uncertain: {u.get('where', '')} — {short(u.get('why', ''), 120)}"
                         + (f" (checked: {short(u.get('checked', ''), 80)})" if u.get("checked") else ""))
            else:
                L.append("uncertain: " + short(str(u), 200))
        if isinstance(r.get("extra"), dict) and r["extra"]:
            L.append("extra: " + short("; ".join(f"{k}={json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v}"
                                                 for k, v in r["extra"].items()), 300) + "  (--full: whole)")
        if r.get("dp_feedback"):
            L.append("dpcli: " + short(r["dp_feedback"], 200))
        print("\n".join(L))
        return
    from_file = not (a.file == "-" or (a.file is None and stdin_redirected()))  # explicit input beats a stale file
    if not from_file:
        src = sys.stdin.read()
    else:
        f = Path(a.file) if a.file else report_file(a.id)
        if not f.is_file():
            raise DpError(f"no report file {rel(f)}: write it there ({CLI} report --template {a.id}), or pass FILE, "
                          f"`< FILE` or `- ` for a pipe")
        src = f.read_text()
    try:
        r = json.loads(src)
    except json.JSONDecodeError as e:
        raise DpError(f"report: invalid JSON ({e}); schema: {CLI} report --template")
    if isinstance(r, dict) and r.get("id") not in (None, "", a.id, "<task ID>"):
        raise DpError(f"this report is for {r['id']}, not {a.id} — a file shared with another agent? use {rel(report_file(a.id))}")
    if from_file and isinstance(r, dict) and not r.get("id"):
        print(f"dpcli: warning: the report has no \"id\" — make sure it is {a.id}'s", file=sys.stderr)
    if a.check:
        if not from_file:
            raise DpError(f"--check reads a file: {rel(report_file(a.id))}")
        finish_checks(a, card)
    if isinstance(r, dict):
        fill_report(r, card, mod)
    errs = validate_report(r, card)
    if errs:
        raise DpError(f"{a.id}: report rejected: " + "; ".join(errs))
    r["t"] = now()
    r["by"] = by_default(a)
    write_json(p, r)
    commits = [c.split()[0] for c in r.get("commits", []) if c]
    add_event(home, a.id, "reported", r["by"], note=f"{r['status']}: {short(r['summary'], 120)}", commits=commits,
              dp_feedback=r.get("dp_feedback", ""))
    print(f"{a.id}: report {r['status']} → {rel(p)}")


REVIEW_TEMPLATE = {
    "verdict": "accept | rework",
    "summary": "1-3 lines: review outcome",
    "issues": [{"file": "src/module/file.py", "line": 42, "severity": "blocker | major | minor",
                "what": "what is wrong (contract, scope, test-fitting, bug, report != fact)",
                "fix": "what to do"}],
    "rerun": [{"name": "check rerun by the reviewer", "value": "number/result", "pass": True}],
    "harness": "process frictions you noticed: vague card, weak checks, missing command (optional)",
}


def validate_review(r):
    errs = []
    if not isinstance(r, dict):
        return ["review must be a JSON object"]
    if r.get("verdict") not in VERDICTS:
        errs.append(f"verdict ∈ {list(VERDICTS)}")
    sm = r.get("summary")
    if not isinstance(sm, str) or not sm.strip():
        errs.append("summary must be a non-empty string")
    elif len(sm.strip().splitlines()) > 3:
        errs.append("summary must be at most 3 lines")
    iss = r.get("issues", [])
    if not isinstance(iss, list):
        errs.append("issues must be a list")
        iss = []
    if len(iss) > MAX_ISSUES:
        errs.append(f"issues: at most {MAX_ISSUES} (nitpicks and style are not issues)")
    for n, i in enumerate(iss):
        if not isinstance(i, dict):
            errs.append(f"issues[{n}] must be an object")
            continue
        miss = [k for k in ("file", "severity", "what", "fix") if not i.get(k)]
        if miss:
            errs.append(f"issues[{n}]: missing {', '.join(miss)}")
        if i.get("severity") and i["severity"] not in SEVERITY:
            errs.append(f"issues[{n}].severity ∈ {list(SEVERITY)}")
        if "line" in i and i["line"] not in (None, "") and not isinstance(i["line"], (int, str)):
            errs.append(f"issues[{n}].line must be a number or a string like \"12-30\"")
    if r.get("verdict") == "accept" and any(isinstance(i, dict) and i.get("severity") == "blocker" for i in iss):
        errs.append("verdict=accept with a blocker is contradictory")
    if "rerun" in r and not isinstance(r["rerun"], list):
        errs.append("rerun must be a list")
    return errs


def resolve_remarks(a, home, p):
    """review ID --resolve N TEXT: what became of a remark — a task ID, a commit or why it is not done."""
    r = read_json(p)
    if not r:
        raise DpError(f"{a.id}: no review")
    issues = r.get("issues") or []
    for n, text in a.resolve:
        if not n.isdigit() or not 1 <= int(n) <= len(issues):
            raise DpError(f"{a.id}: no remark {n} ({CLI} review {a.id} --show)")
        if not text.strip():
            raise DpError(f"--resolve {n}: a task ID, a commit or the reason is required")
        if ID_RE.match(text.strip()):
            find_task(text.strip())  # a mistyped ID would lose the remark
        issues[int(n) - 1]["resolved"] = text.strip()
    write_json(p, r)
    for n, text in a.resolve:
        add_event(home, a.id, "note", by_default(a), note=f"review remark {n} → {text.strip()}")
    left = [n for t, n, _ in open_remarks(home, {}) if t == a.id]
    print(f"{a.id}: resolved {', '.join(n for n, _ in a.resolve)}" + (f"; still open: {', '.join(map(str, left))}" if left else ""))


def show_review(a, p):
    r = read_json(p)
    if not r:
        raise DpError(f"{a.id}: no review")
    if a.full:
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return
    L = [f"{a.id} {rev_tag({'verdict': r.get('verdict'), 'issues': count_sev(r)})} ({r.get('by', '-')}): "
         f"{short(r.get('summary', ''), 300)}"]
    for n, i in enumerate(r.get("issues", []), 1):
        ln = f":{i['line']}" if i.get("line") not in (None, "") else ""
        L.append(f"  {n} [{i.get('severity')}] {i.get('file')}{ln} — {short(i.get('what', ''), 160)} → {short(i.get('fix', ''), 120)}"
                 + (f" · resolved: {i['resolved']}" if i.get("resolved") else ""))
    for c in r.get("rerun", []) or []:
        L.append(f"  rerun: {'PASS' if c.get('pass') else 'FAIL'} {c.get('name')} {short(c.get('value', ''), 60)}")
    print("\n".join(L))


def review_target(a):
    """(module, home, review file, task ID | None: a final module review — a module-level event)."""
    mods = all_modules()
    if ID_RE.match(a.id) or a.id not in mods:
        mod, home = find_task(a.id)
        return mod, home, home / "tasks" / f"{a.id}.review.json", a.id
    if a.resolve:
        raise DpError(f"{a.id}: a module review has no remarks to resolve: rework issues become tasks ({CLI} task new {a.id} …)")
    return a.id, mods[a.id], mods[a.id] / "review.json", None


def cmd_review(a):
    if a.template:
        print(json.dumps(REVIEW_TEMPLATE, ensure_ascii=False, indent=2))
        return
    if not a.id:
        raise DpError("task ID or module required")
    mod, home, p, task = review_target(a)
    if a.resolve:
        return resolve_remarks(a, home, p)
    if a.show:
        return show_review(a, p)
    if not a.verdict:
        raise DpError("--verdict accept|rework required (or --show / --template)")
    if a.from_:
        src = sys.stdin.read() if a.from_ == "-" else Path(a.from_).read_text()
        try:
            r = json.loads(src)
        except json.JSONDecodeError as e:
            raise DpError(f"review: invalid JSON ({e}); schema: {CLI} review --template")
        if not isinstance(r, dict):
            raise DpError("review must be a JSON object")
        if r.get("verdict") and r["verdict"] != a.verdict:
            raise DpError(f"verdict in file ({r['verdict']}) != --verdict {a.verdict}")
        r["verdict"] = a.verdict
        if a.note and not r.get("summary"):
            r["summary"] = a.note
    else:
        if not a.note:
            raise DpError("--from review.json or --note \"summary\" required")
        r = {"verdict": a.verdict, "summary": a.note, "issues": []}
    r.setdefault("issues", [])
    errs = validate_review(r)
    if not task and a.verdict == "accept" and not errs and count_sev(r)["major"]:
        errs = ["a module accept with a major issue would lose it: --verdict rework, the issue becomes a task"]
    if errs:
        raise DpError(f"{a.id}: review rejected: " + "; ".join(errs))
    for i in r["issues"]:
        i.pop("resolved", None)  # only --resolve sets it
    r["track"] = True
    r["t"] = now()
    r["by"] = by_default(a)
    card = read_json(home / "tasks" / f"{a.id}.json") or {}
    cp = Path(card.get("copy") or "").expanduser()
    if task and cp.is_dir():  # the next review of a rework looks only at what changed since this commit
        r["head"] = gitx.git("rev-parse", "--short", "HEAD", cwd=cp)
    write_json(p, r)
    cnt = count_sev(r)
    head = None if task else gitx.git("rev-parse", module_meta(mod, home)["branch"])  # deliver: no later commits
    ev = add_event(home, task, "reviewed", r["by"], head=head, note=short(r["summary"], 160), verdict=a.verdict,
                   issues={k: v for k, v in cnt.items() if v}, review=f"{config.plan_dir()}/{mod}/{p.relative_to(home)}")
    print(f"{a.id}: {rev_tag(ev)} → {rel(p)}")
    print("".join(f"{w}\n" for w in rework_cap(home, task_states(home), a.id) if a.verdict == "rework"), end="")
    if a.verdict == "accept" and cnt["major"] and task:
        print(f"{cnt['major']} major remark(s) stay open until: {CLI} review {a.id} --resolve <n> \"<task ID | commit | why not>\"")


def register(sp):
    q = sp.add_parser("report", help=f"executor report: {CLI} report ID [FILE|-] (default <log_dir>/ID/report.json) | --show | --template")
    q.add_argument("id", nargs="?"); q.add_argument("file", nargs="?")
    q.add_argument("--show", action="store_true"); q.add_argument("--template", action="store_true")
    q.add_argument("--full", action="store_true"); q.add_argument("--by")
    q.add_argument("--check", action="store_true", help="first task sync and accept --dry; a FAIL files nothing")
    q.add_argument("--fg", action="store_true", help="with --check: stay in the foreground even if the checks are known to be long")
    q.set_defaults(func=cmd_report)

    q = sp.add_parser("review", help="reviewer verdict: review ID|MODULE --verdict accept|rework --from r.json | --note … | --show | --template")
    q.add_argument("id", nargs="?"); q.add_argument("--verdict", choices=VERDICTS)
    q.add_argument("--from", dest="from_", metavar="FILE", help="review JSON (review --template), - = stdin")
    q.add_argument("--note", help="short review without a file (no issues) or summary for --from")
    q.add_argument("--resolve", action="append", nargs=2, metavar=("N", "TEXT"),
                   help="close remark N (number from --show): a task ID, a commit or why it is not done")
    q.add_argument("--show", action="store_true"); q.add_argument("--template", action="store_true")
    q.add_argument("--full", action="store_true"); q.add_argument("--by")
    q.set_defaults(func=cmd_review)
