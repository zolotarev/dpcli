"""status (summary, --since) and digest (basis for a diary entry)."""
import datetime as dt
from collections import Counter
import re
from pathlib import Path

from .. import config, gitx
from ..journal import FINAL, all_modules, module_meta, open_questions, open_remarks, qtext, question_answers, ready, state_label, task_cards, task_states, unmerged
from .feedback import _m, module_tokens, over_limit, safe_usage
from ..util import CLI, DpError, age, pretty, read_jsonl, rel, short


def remark_lines(home, st):
    return [f"  ! {tid} review remark {n}: {short(i['file'], 50)} — {short(i['what'], 90)}: "
            f"{CLI} review {tid} --resolve {n} \"<task ID | commit | why not>\"" for tid, n, i in open_remarks(home, st)]


def module_status(mod, home, a, lines, use):
    st = task_states(home)
    cards = task_cards(home)
    for tid in cards:
        st.setdefault(tid, {"status": "created", "t": None, "last_t": None, "commits": [], "note": "", "rev": "", "seen": set()})
    wt = {b: p for p, b in gitx.worktrees()}
    meta = module_meta(mod, home)
    cnt = Counter(map(state_label, st.values()))
    mwt, mlast = gitx.branch_info(meta["branch"], wt)
    evs = read_jsonl(home / "events.jsonl")
    last_ev = f" | event {age(evs[-1]['t'])} ago" if evs else ""
    use = use.get(mod, {})
    tok, tasks = module_tokens(use), use.get("tasks", {})
    last_ev += f" | {tok}" if tok else ""
    lines.append(f"{mod}: " + " ".join(f"{k} {v}" for k, v in sorted(cnt.items())) + last_ev +
                 (f" | {meta['branch']} {mlast}" if mlast else "") + (f" @ {rel(mwt)}" if mwt else ""))
    lines += [f"  ready: {', '.join(rd)}" for rd in [ready(cards, st)] if rd]
    stale_min = a.stale
    main = config.main_branch()
    for tid, s in st.items():
        card = cards.get(tid) or {}
        left = unmerged(card, s, meta["branch"])
        if s["status"] in FINAL and not a.full and not left:
            continue
        br = card.get("branch", "")
        bwt, blast = gitx.branch_info(br, wt) if br else ("", "")
        old = ""
        if s["status"] not in FINAL and s["last_t"]:
            last = dt.datetime.fromisoformat(s["last_t"])
            cts = gitx.branch_last_ts(br, main) if br and gitx.branch_exists(br) else None
            if cts and cts > last:
                last = cts  # quiet = no events and no task-branch commits
            mins = (dt.datetime.now() - last).total_seconds() / 60
            if mins > stale_min:
                old = f" ⚠quiet {age(last.isoformat())}"
        extra = f" {br} {blast}" if blast else ""
        note = f" — {short(s['note'], 60)}" if s["note"] and s["status"] in ("blocked", "checked") else ""
        note += f" — {left} commit(s) not merged: {CLI} merge {card['branch']}" if left else ""
        rv = f" {s['rev']}" if s.get("rev") else ""
        rv += f" {_m(tasks[tid])} tokens" if tasks.get(tid) else ""
        lines.append(f"  {tid} {state_label(s)} {age(s['t'])} {card.get('type', '').removeprefix('dp-')}{rv}{extra}{old}{note}")
    lines += [f"  {w}" for w in [over_limit(st, use)] if w] + remark_lines(home, st)
    for q in open_questions(home):
        lines.append(f"  ? {q['id']} awaits decision ({age(q['t'])}): {short(qtext(q), 200)}")


def cmd_status(a):
    if a.html or a.serve is not None:
        from .. import page
        return page.serve(a.serve) if a.serve is not None else print(page.render(all_modules()), end="")
    if a.md and (a.since or a.full):
        raise DpError(f"--md is the current summary, without --since/--full: {CLI} status --since 2h | {CLI} status --full")
    if a.since:
        return status_since(a)
    mods = all_modules()
    if a.module and a.module not in mods:
        raise DpError(f"module {a.module} not found (have: {', '.join(mods) or 'none'})")
    if a.md:
        from .. import page
        return print(page.markdown({a.module: mods[a.module]} if a.module else mods), end="")
    lines = []
    use = safe_usage(mods)[0]
    if a.module:
        module_status(a.module, mods[a.module], a, lines, use)
    else:
        for m, h in mods.items():
            module_status(m, h, a, lines, use)
        feats = [(p, config.module_of_branch(b)) for p, b in gitx.worktrees()]
        feats = [(p, m) for p, m in feats if m and m not in mods and Path(p) != gitx.toplevel()
                 and (Path(p) / config.plan_dir()).is_dir()]
        if feats:
            lines.append("copies without a dpcli journal: " + ", ".join(m for p, m in feats))
        if not lines:
            lines.append("no dpcli modules")
    print("\n".join(lines))


def parse_since(s):
    s = s.strip().lower()
    t0 = dt.datetime.now()
    if s == "today":
        return t0.replace(hour=0, minute=0, second=0, microsecond=0)
    m = re.fullmatch(r"(\d+)([mhd])", s)
    if m:
        return t0 - dt.timedelta(**{{"m": "minutes", "h": "hours", "d": "days"}[m[2]]: int(m[1])})
    try:
        return dt.datetime.fromisoformat(s)
    except ValueError:
        raise DpError(f"--since «{s}»: expected 30m | 2h | 1d | today | YYYY-MM-DD")


def status_since(a):
    cut = parse_since(a.since)
    iso = cut.isoformat()
    main = config.main_branch()
    mods = all_modules()
    if a.module:
        if a.module not in mods:
            raise DpError(f"module {a.module} not found (have: {', '.join(mods) or 'none'})")
        mods = {a.module: mods[a.module]}
    wt = {b: p for p, b in gitx.worktrees()}
    feats = [b for b in gitx.local_branches() if config.module_of_branch(b)]
    seen, L = set(), []
    for mod, home in mods.items():
        cards = task_cards(home)
        brs = [config.module_branch(mod)] + [c["branch"] for c in cards.values() if c and c.get("branch")]
        evs = [e for e in read_jsonl(home / "events.jsonl") if e.get("t", "") >= iso]
        qs = [q for q in read_jsonl(home / "decisions.jsonl") if q.get("kind") == "question" and q.get("t", "") >= iso]
        blines, ncom = [], 0
        for b in dict.fromkeys(brs):
            seen.add(b)
            if gitx.branch_exists(b):
                cs = gitx.log_since(cut, b, "--no-merges", "--not", main)
                if cs:
                    ncom += len(cs)
                    blines.append(f"  {b} {len(cs)}c: {short(cs[0], 70)}" + (f" @ {pretty(wt[b])}" if b in wt else ""))
        if not (evs or qs or blines):
            continue
        ans = question_answers(home)
        nopen = sum(1 for q in qs if q.get("id") not in ans)
        L.append(f"{mod}: events {len(evs)}, commits {ncom}, new questions {len(qs)}" + (f" ({nopen} open)" if qs else ""))
        L += blines
        L += [f"  {'✓' if q.get('id') in ans else '?'} {q['id']}: {short(q['text'], 80)}"
              + (f" → {short(ans[q['id']]['text'], 50)}" if q.get("id") in ans else "") for q in qs]
        for e in evs[-5:]:
            L.append(f"  {str(e['t'])[11:16]} {e.get('task') or '·'} {e['ev']} ({e.get('by', '-')})"
                     + (f" — {short(e['note'], 80)}" if e.get("note") else ""))
        if len(evs) > 5:
            L.append(f"  … {len(evs) - 5} more events ({CLI} log {mod})")
    if not a.module:
        for b in feats:
            if b not in seen:
                cs = gitx.log_since(cut, b, "--no-merges", "--not", main)
                if cs:
                    L.append(f"{b} (no journal): {len(cs)}c: {short(cs[0], 70)}" + (f" @ {pretty(wt[b])}" if b in wt else ""))
        mc = gitx.log_since(cut, main, "--first-parent")
        if mc:
            L.append(f"{main}: {len(mc)} commits, latest {short(mc[0], 80)}")
    print("\n".join(L) if L else f"since {iso[:16].replace('T', ' ')} quiet")


def cmd_digest(a):
    cut = parse_since(a.since)
    iso = cut.isoformat()
    main = config.main_branch()
    L = [f"# since {iso[:16].replace('T', ' ')}"]
    dec, acc, plans = [], [], []
    for mod, home in all_modules().items():
        for d in read_jsonl(home / "decisions.jsonl"):
            if d.get("t", "") >= iso and d.get("kind") != "question" and d.get("by") == "user":
                dec.append(f"- [{mod}] {d['text']}" + (f" — {d['why']}" if d.get("why") else "")
                           + (f" (answer to {d['answers']})" if d.get("answers") else ""))
        cards = task_cards(home)
        for e in read_jsonl(home / "events.jsonl"):
            if e.get("t", "") < iso:
                continue
            if e.get("ev") == "accepted" and e.get("task"):
                acc.append(f"- [{mod}] {e['task']} {short((cards.get(e['task']) or {}).get('title', ''), 80)}")
            elif e.get("ev") == "plan":
                plans.append(f"- [{mod}] {e.get('note', '')}")
    for title, items in (("User decisions", dec), ("Accepted tasks", acc), ("Plan edits", plans)):
        if items:
            L += ["", f"## {title}"] + list(dict.fromkeys(items))
    mc = gitx.log_since(cut, main, "--first-parent")
    if mc:
        L += ["", f"## Commits {main} ({len(mc)})"] + [f"- {short(c, 120)}" for c in mc[:30]]
        if len(mc) > 30:
            L.append(f"- … {len(mc) - 30} more")
    if len(L) == 1:
        L.append("nothing new")
    print("\n".join(L))


def register(sp):
    q = sp.add_parser("status", help="summary: tasks, branches, quiet, questions to the user")
    q.add_argument("module", nargs="?"); q.add_argument("--full", action="store_true", help="also closed tasks")
    q.add_argument("--stale", type=int, default=40, metavar="MIN", help="«quiet» threshold (40)")
    q.add_argument("--since", metavar="30m|2h|today", help="for a period: branch commits, events, new questions (all modules and copies)")
    q.add_argument("--md", action="store_true", help="markdown summary with the next step (/dp-status shows it as is)")
    q.add_argument("--html", action="store_true", help="the whole project as one HTML page, to stdout")
    q.add_argument("--serve", nargs="?", type=int, const=8377, metavar="PORT",
                   help="that page on localhost (8377), refreshed while it is open")
    q.set_defaults(func=cmd_status)

    q = sp.add_parser("digest", help="basis for a diary entry: decisions, accepted tasks, plan edits, main branch commits")
    q.add_argument("--since", default="today", metavar="today|DATE|2h")
    q.set_defaults(func=cmd_digest)
