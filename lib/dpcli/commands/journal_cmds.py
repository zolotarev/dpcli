"""event, decide, log, inbox, questions, answer."""
import argparse
import json
import os
import sys
from pathlib import Path

from .. import config, context, notify
from ..journal import (EVENT_KINDS, ID_RE, add_event, all_modules, by_default, ensure_module, find_task, module_home,
                       open_questions, qtext, question_answers, resolve_target, running, task_cards, task_states)
from ..util import CLI, DpError, age, append_jsonl, hm, locked, now, read_jsonl, short
from .feedback import progress
from .plan import DEFAULT_SECTION, plan_edit


def cmd_event(a):
    mod, home, task = resolve_target(a.target)
    if task is None and a.kind != "note":
        raise DpError("for a module only note; for a task use ID")
    ev = task_states(home)
    last = a.kind == "merged" and {t for t in task_cards(home) if (s := ev.get(t, {})).get("status") != "cancelled"
                                   and "merged" not in s.get("seen", ())} == {task}
    add_event(home, task, a.kind, by_default(a), note=a.note or "", commits=a.commit)
    print(f"{task or mod}: {a.kind}" + (handover(mod, home) if a.kind == "merged" else waiters(task) if a.kind == "cancelled" else "") + (f"\n{progress(mod, home)}" if a.kind != "note" else ""))
    if last:
        notify.send(f"{config.project()}/{mod}: all cards merged")


def waiters(task):
    """Not started cards (any module) whose `after` names the cancelled task: nothing else would say why they never get ready."""
    return "".join(f"\n{t} waits for cancelled {task}: {CLI} task set {t} after-={task}" for h in all_modules().values()
                   for st in [task_states(h)] for t, c in task_cards(h).items()
                   if task in ((c or {}).get("after") or []) and st.get(t, {}).get("status", "created") == "created")


def handover(mod, home):
    """After a merge, the point where nothing is lost: a coordinator with a long context is told to hand the module over.
    Not the last line — that one goes to the main session."""
    n, limit = context.coordinator(mod), context.limit(context.COORDINATOR_MAX)
    if n <= limit:
        return ""
    left = ", ".join(running(home))
    return (f"\nyour context is {n // 1000}k > {limit // 1000}k tokens, re-read on every turn — "
            + (f"start no new tasks, finish {left}, then " if left else "") + f"hand over: {CLI} event {mod} note --note "
            f"\"wave done; next: <IDs>\", journal commit, to main `{mod}: wave <n> done`")


def ask_items(a):
    """Questions of decide --ask: the text with --option, or --from FILE|- (a JSON list of "text" or {text, options, why, task})."""
    if not a.from_:
        return [{"text": a.text, **({"options": a.option} if a.option else {})}]
    try:
        raw = json.loads(sys.stdin.read() if a.from_ == "-" else Path(a.from_).read_text())
    except (OSError, ValueError) as e:
        raise DpError(f"--from {a.from_}: {e}")
    out = [{"text": x} if isinstance(x, str) else x for x in raw] if isinstance(raw, list) else []
    if not out or any(not isinstance(x, dict) or not x.get("text") or not isinstance(x.get("options", []), list) for x in out):
        raise DpError('--from: a JSON list of "text" or {"text": …, "options": […], "why": …, "task": …}')
    return [{k: x[k] for k in ("text", "options", "why", "task") if x.get(k)} for x in out]


def cmd_decide(a):
    if (a.from_ or a.option) and not a.ask or a.ask and a.answers:
        raise DpError("--from and --option go with --ask, --answers without it")
    if not (a.text or a.from_):
        raise DpError(f'{CLI} decide <m> "text" [--ask [--option A --option B]] | --ask --from FILE|-')
    asked = ask_items(a) if a.ask else []
    mods = all_modules()
    home = mods.get(a.module) or module_home(a.module)
    ensure_module(a.module, home)
    d = {"t": a.date or now(), "by": a.by or by_default(a), "text": a.text}
    plan_note = ""
    if a.plan is not None:
        if a.ask:
            raise DpError("--plan is for decisions, not --ask")
        line = f"- **{a.text}** ({d['t'][:10]})" + (f" — {a.why}" if a.why else "")
        _, title, what = plan_edit(a.module, a.plan, append=line, create=a.plan == DEFAULT_SECTION, skip_if=a.text)
        plan_note = f"; plan {short(title, 40)}: " + ("line already there, not duplicated" if what is None else "added")
    if a.why:
        d["why"] = a.why
    if a.task:
        d["task"] = a.task
    with locked(home / "decisions.jsonl"):  # two asking at once must not both get Qn
        n = 1 + sum(1 for x in read_jsonl(home / "decisions.jsonl") if x.get("kind") == "question")
        recs = [{**d, **x, "kind": "question", "id": f"Q{n + i}"} for i, x in enumerate(asked)] or \
            [{**d, "kind": "decision", **({"answers": a.answers} if a.answers else {})}]
        for r in recs:
            append_jsonl(home / "decisions.jsonl", r)
    ids = ", ".join(r.get("id", "decision") for r in recs)
    print(f"{a.module}: {ids} recorded ({d['by']}){plan_note}")
    if a.ask:
        print(progress(a.module, home))
        notify.send(f"{config.project()}/{a.module}: {ids} wait{'s' * (len(recs) == 1)} for you")


def mark(e):
    """Journal line tail: unparsed marker and source (entries migrated from old journals)."""
    return (" [unparsed]" if e.get("unparsed") else "") + (f" [{e['src']}]" if e.get("src") else "")


def cmd_log(a):
    mod, home, task = resolve_target(a.target)
    rows = [(e.get("t", ""), "ev", e) for e in read_jsonl(home / "events.jsonl") if task is None or e.get("task") == task]
    if not a.no_decisions:
        rows += [(d.get("t", ""), "dec", d) for d in read_jsonl(home / "decisions.jsonl") if task is None or d.get("task") == task]
    rows.sort(key=lambda r: r[0])
    for t, kind, e in rows[-a.n:]:
        if kind == "ev":
            c = (" " + ",".join(e["commits"])) if e.get("commits") else ""
            n = (" — " + short(e["note"], 100 if not a.full else 10000)) if e.get("note") else ""
            print(f"{t[5:16].replace('T', ' ')} {e.get('task') or '·'} {e['ev']} ({e.get('by', '-')}){c}{n}{mark(e)}")
        else:
            tag = ("question " + str(e.get("id", ""))) if e.get("kind") == "question" else (
                "decision" + (f" (answer to {e['answers']})" if e.get("answers") else ""))
            why = f" — why: {short(e['why'], 100 if not a.full else 10000)}" if e.get("why") else ""
            print(f"{t[5:16].replace('T', ' ')} {e.get('task') or '·'} {tag} ({e.get('by', '-')}): "
                  f"{short(e.get('text', ''), 100 if not a.full else 10000)}{why}{mark(e)}")


def unread(stamp_p, *journals):
    """([unread records per journal], new marker): the marker counts records read (journals are append-only; a time
    marker missed what was written in the second of a read); a legacy time marker reads records from that time on."""
    mark = stamp_p.read_text().split() if stamp_p.exists() else []
    recs = [read_jsonl(j) for j in journals]
    if len(mark) == len(journals) and all(x.isdigit() for x in mark):
        new = [r[int(n):] for r, n in zip(recs, mark)]
    else:
        new = [[x for x in r if x.get("t", "") >= (mark or [""])[0]] for r in recs]
    return new, " ".join(str(len(r)) for r in recs) + "\n"


def inbox_task(a):
    """inbox <ID>: card addenda, edits and reviews since last read (marker per reader and task)."""
    mod, home = find_task(a.module)
    reader = a.by or os.environ.get("DPCLI_ROLE") or "executor"
    stamp_p = home / f".read_{reader}.{a.module}"
    (evs,), mark = unread(stamp_p, home / "events.jsonl")
    items = []
    for e in evs:
        by, note = e.get("by", "-"), e.get("note", "")
        what = (f"addendum ({by}): {note}" if e.get("addendum") else
                f"card edited ({by}): {note} — {CLI} task show {a.module} --diff" if e.get("ev") == "edited" else
                f"review {e.get('verdict')} ({by}): {note} — {CLI} review {a.module} --show" if e.get("ev") == "reviewed" else "")
        if what and e.get("task") == a.module and by != reader:
            items.append((e["t"], what))
    if not items:
        print(f"{a.module}: nothing new")
    for t, what in items[-a.max:]:
        print(f"{hm(t)} {short(what, 400 if not a.full else 10000)}")
    if not a.peek:
        stamp_p.write_text(mark)


def cmd_inbox(a):
    mods = all_modules()
    if a.module not in mods and ID_RE.match(a.module):
        return inbox_task(a)
    if a.module not in mods:
        raise DpError(f"module {a.module} not found (have: {', '.join(mods) or 'none'})")
    home = mods[a.module]
    reader = a.by or os.environ.get("DPCLI_ROLE") or "coordinator"
    stamp_p = home / f".read_{reader}"
    (new_decs, evs), mark = unread(stamp_p, home / "decisions.jsonl", home / "events.jsonl")
    asked = {d.get("id"): d.get("text", "") for d in read_jsonl(home / "decisions.jsonl") if d.get("kind") == "question"}
    items = []
    for d in new_decs:
        if d.get("by") == reader:
            continue
        if d.get("kind") == "question":
            what = f"question {d['id']}: {qtext(d)}"
        elif d.get("answers"):
            what = f"answer to {d['answers']} «{short(asked.get(d['answers'], ''), 60)}»: {d['text']}"
        else:
            what = f"decision: {d['text']}"
        items.append((d["t"], f"{what}" + (f" — {d['why']}" if d.get("why") else "") + f" ({d.get('by', '-')})"))
    for e in evs:
        if e.get("ev") in ("plan", "note") and e.get("by") != reader:
            items.append((e["t"], f"{'plan edit' if e['ev'] == 'plan' else 'note'} ({e.get('by', '-')}): {e.get('note', '')}"))
    items.sort()
    if not items:
        print(f"{a.module}: nothing new")
    else:
        skipped = max(0, len(items) - a.max)
        if skipped:
            print(f"… {skipped} more older")
        for t, what in items[-a.max:]:
            print(f"{hm(t)} {short(what, 400 if not a.full else 10000)}")
    if not a.peek:
        stamp_p.write_text(mark)


def find_open_question(qid, module=None):
    """(module, home, question) by Qn or module/Qn."""
    if "/" in qid:
        module, _, qid = qid.partition("/")
    mods = all_modules()
    hits = []
    for m, h in mods.items():
        if module and m != module:
            continue
        hits += [(m, h, q) for q in open_questions(h) if q.get("id") == qid]
    if not hits:
        raise DpError(f"no open question {qid}" + (f" in module {module}" if module else "") + f" ({CLI} questions)")
    if len(hits) > 1:
        raise DpError(f"{qid} is open in several modules ({', '.join(m for m, _, _ in hits)}): --module")
    return hits[0]


def cmd_questions(a):
    n, lim = 0, 200 if not a.full else 10000
    mods = all_modules()
    if a.module:
        if a.module not in mods:
            raise DpError(f"module {a.module} not found (have: {', '.join(mods) or 'none'})")
        mods = {a.module: mods[a.module]}
    for m, h in mods.items():
        if not (a.all or a.module):
            for q in open_questions(h):
                n += 1
                print(f"{q['id']} [{m}] ({age(q['t'])}): {short(qtext(q), lim)}")
            continue
        ans = question_answers(h)
        for q in read_jsonl(h / "decisions.jsonl"):
            if q.get("kind") != "question":
                continue
            n += 1
            d = ans.get(q.get("id"))
            print(f"{q['id']} [{m}] ({age(q['t'])}) {'✓' if d else '?'} {short(qtext(q), lim)}"
                  + (f"\n    → {short(d['text'], lim)} ({d.get('by', '-')}, {hm(d['t'])})" if d else ""))
    if not n:
        print("no open questions" if not (a.all or a.module) else "no questions")


def cmd_answer(a):
    mod, home, q = find_open_question(a.qid, a.module)
    d = {"t": now(), "by": a.by or "user", "kind": "decision", "text": a.text, "answers": q["id"]}
    opts = q.get("options") or []
    if opts and a.text.strip().isdigit():
        if not 1 <= int(a.text) <= len(opts):
            raise DpError(f"{q['id']}: an option 1–{len(opts)}, or the answer's text")
        d.update(option=int(a.text), text=opts[int(a.text) - 1])
    append_jsonl(home / "decisions.jsonl", d)
    print(f"{mod}: answer to {q['id']} recorded ({d['by']}) → {CLI} inbox {mod}")


def register(sp):
    q = sp.add_parser("event", help="task event (or module note) in events.jsonl")
    q.add_argument("target", metavar="ID|module"); q.add_argument("kind", choices=EVENT_KINDS)
    q.add_argument("--commit", action="append"); q.add_argument("--note"); q.add_argument("--by")
    q.set_defaults(func=cmd_event)

    q = sp.add_parser("decide", help="decision (or --ask: question to the user) in decisions.jsonl")
    q.add_argument("module"); q.add_argument("text", nargs="?")
    q.add_argument("--by", help="user|coordinator|main"); q.add_argument("--why"); q.add_argument("--task")
    q.add_argument("--ask", action="store_true", help="open a question (gate) → Qn")
    q.add_argument("--option", action="append", metavar="TEXT", help="with --ask: an answer option (answer <Qn> <number>)")
    q.add_argument("--from", dest="from_", metavar="FILE|-", help='with --ask: several questions, a JSON list of "text" or {text, options, why, task}')
    q.add_argument("--answers", metavar="Qn", help="closes the question")
    q.add_argument("--plan", nargs="?", const=DEFAULT_SECTION, metavar="SECTION",
                   help=f"append «- **decision** (date) — why» to a plan section (no value — «{DEFAULT_SECTION}»)")
    q.add_argument("--date", help=argparse.SUPPRESS)
    q.set_defaults(func=cmd_decide)

    q = sp.add_parser("log", help="latest events of a module or task")
    q.add_argument("target", metavar="ID|module"); q.add_argument("-n", type=int, default=10)
    q.add_argument("--full", action="store_true")
    q.add_argument("--no-decisions", dest="no_decisions", action="store_true", help="hide decisions/questions")
    q.set_defaults(func=cmd_log)

    q = sp.add_parser("inbox", help="what's new for the reader in a module: decisions, answers, plan edits, notes")
    q.add_argument("module", metavar="module|ID")
    q.add_argument("--by", help="reader (default $DPCLI_ROLE or coordinator; for an ID — executor)")
    q.add_argument("--peek", action="store_true", help="don't mark as read"); q.add_argument("--max", type=int, default=20)
    q.add_argument("--full", action="store_true")
    q.set_defaults(func=cmd_inbox)

    q = sp.add_parser("questions", help="open questions to the user across all modules (--all/--module — incl. answered, with answers)")
    q.add_argument("--full", action="store_true")
    q.add_argument("--all", action="store_true", help="also answered, with answer text")
    q.add_argument("--module", help="only this module (all its questions with answers)")
    q.set_defaults(func=cmd_questions)

    q = sp.add_parser("answer", help="user's answer to question Qn (lands in the module inbox)")
    q.add_argument("qid", metavar="Qn|module/Qn"); q.add_argument("text", help="the answer, or an option's number"); q.add_argument("--module"); q.add_argument("--by")
    q.set_defaults(func=cmd_answer)
