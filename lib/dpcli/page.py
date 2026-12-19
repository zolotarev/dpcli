"""Status page: the whole project as one read-only HTML page (status --html), served on localhost (status --serve)."""
import datetime as dt
import http.server
import subprocess
import sys
import threading
from html import escape

from . import config, gitx, reexec
from .commands.feedback import _m, module_tokens, over_limit, safe_usage, span, stages, task_times
from .journal import LIFECYCLE, open_questions, qtext, ready, state_label, task_cards, task_states
from .util import CLI, DpError, age, read_json, read_jsonl, short

STALE_MIN = 40
CSS = """:root{color-scheme:light dark;--dim:light-dark(#666,#999);--line:light-dark(#ddd,#444);--warn:light-dark(#b00020,#ff8a80)}
body{font:15px/1.45 system-ui,sans-serif;max-width:1100px;margin:1.5em auto;padding:0 1em}
h1{font-size:1.4em}h2{font-size:1.1em}section,details{border-top:1px solid var(--line);padding:.6em 0}summary{cursor:pointer}
table{border-collapse:collapse;width:100%}td,th{text-align:left;padding:.2em .8em .2em 0;vertical-align:top}th{font-weight:400;color:var(--dim)}
td:nth-child(2){width:45%;overflow-wrap:anywhere}.dim{color:var(--dim)}.stuck,.warn{color:var(--warn);font-weight:600}"""
# the age is counted here, from epoch ms: the page may be open for hours and in another time zone than the journal
JS = """const STALE=%d;let seen=Date.now(),bad=false;
function tick(){for(const e of document.querySelectorAll('[data-t]')){const m=Math.max(0,Math.floor((Date.now()-e.dataset.t)/6e4));
const stuck=e.hasAttribute('data-live')&&m>=STALE;e.classList.toggle('stuck',stuck);
e.textContent=(stuck?'stuck ':'')+(m<60?m+' min':m<1440?Math.floor(m/60)+' h':Math.floor(m/1440)+' d')}
const n=document.querySelectorAll('.stuck').length;document.getElementById('stuck').textContent=n?n+' stuck':'';
document.getElementById('off').textContent=(bad||Date.now()-seen>3e4)&&!document.hidden?'no connection to dpcli, data is old':''}
async function load(){if(document.hidden||location.protocol==='file:')return;try{const r=await fetch(location.href);if(!r.ok)throw 0;
const d=new DOMParser().parseFromString(await r.text(),'text/html');
for(const o of document.querySelectorAll('details[open]')){const x=d.getElementById(o.id);if(x)x.open=true}
document.body.replaceWith(document.adoptNode(d.body));seen=Date.now();bad=false}catch(e){bad=true}tick()}
addEventListener('DOMContentLoaded',()=>{tick();setInterval(load,12000);document.addEventListener('visibilitychange',load)})""" % STALE_MIN


def ago(t, live=False):
    """Cell with the time of a journal record; the browser turns it into an age."""
    try:
        ms = int(dt.datetime.fromisoformat(t).timestamp() * 1000)
    except (TypeError, ValueError):
        return ""
    return f'<span data-t="{ms}"{" data-live" if live else ""}>{escape(t)}</span>'


def commit(br):
    """Cell with the task branch's last commit, as status shows it: executors commit between journal events."""
    return escape(gitx.branch_info(br, {})[1]) if br else ""


def module_state(home):
    """(cards, states with unstarted cards, done: merged or cancelled)."""
    cards, st = task_cards(home), task_states(home)
    for t in cards:
        st.setdefault(t, {"status": "created", "last_t": None, "seen": set()})
    return cards, st, {t for t, s in st.items() if s["status"] == "cancelled" or "merged" in s["seen"]}


def merged(st):
    """(merged, cards) without cancelled ones, as the progress line counts."""
    live = [s for s in st.values() if s["status"] != "cancelled"]
    return sum("merged" in s["seen"] for s in live), len(live)


def bar(n, total, w=20):
    f = n * w // total if total else 0
    return "[" + "#" * f + "." * (w - f) + "]"


def next_step(ms, qs, use):
    """(command | "", reason): the one next step, first match wins; the views show it. shortcut: "quiet" reads the journal
    only, not commits as status does (gitx.branch_last_ts); add that if Next points at busy coordinators."""
    if qs:
        n = len(qs)
        return "/dp-questions", f"{n} question{'s wait' if n > 1 else ' waits'} for you: " + ", ".join(f"{m}/{q['id']}" for m, q in qs)
    now = dt.datetime.now()
    for m, (_, st, done) in ms.items():
        for t, s in st.items():
            mins = (now - dt.datetime.fromisoformat(s["last_t"])).total_seconds() // 60 if s.get("last_t") else 0
            if t not in done and s["status"] != "created" and mins >= STALE_MIN:
                return f"{CLI} status {m} --since {int(mins // 60) + 1}h", f"{t} quiet {age(s['last_t'])}: check the {m} coordinator"
    for m, (_, st, _) in ms.items():
        if w := over_limit(st, use.get(m, {})):
            return f"{CLI} status {m}", f"{w}: decide with the {m} coordinator — split, help or stop"
    active = [m for m, (_, st, done) in ms.items() if len(done) < len(st)]
    if active:
        return "", f"work goes on in {', '.join(active)}; nothing waits for you"
    return "", "nothing in progress: /dp-deliver <module> for a finished one, or start a new module"


def board(mods):
    """Everything the summaries show: (usage, main sessions, why tokens are unknown, {mod: module_state}, open questions
    [(mod, q)], next step)."""
    use, main, why = safe_usage(mods)
    ms = {m: module_state(h) for m, h in mods.items()}
    qs = [(m, q) for m, h in mods.items() for q in open_questions(h)]
    return use, main, why, ms, qs, next_step(ms, qs, use)


def markdown(mods):
    """status --md: the summary /dp-status shows as is."""
    use, _, why, ms, qs, (cmd, reason) = board(mods)
    active = [m for m, (_, st, done) in ms.items() if len(done) < len(st)]
    n, total = (sum(x) for x in zip((0, 0), *(merged(st) for _, st, _ in ms.values())))
    L = [f"# {config.project()} — {len(active)} active, {len(ms) - len(active)} done · {n}/{total} cards merged",
         f"{bar(n, total)} {n * 100 // total if total else 0}%"]
    if qs:
        L += ["", "## Waiting for you"] + [f"- {m}/{q['id']} ({age(q['t'])}): {short(qtext(q), 300)}" for m, q in qs]
    for m in active:
        cards, st, done = ms[m]
        u, (k, c) = use.get(m, {}), merged(st)
        L += ["", f"## {m}  {bar(k, c)} {k}/{c}" + (f" · {t}" if (t := module_tokens(u)) else "")]
        L += [w for w in [over_limit(st, u)] + [f"ready: {', '.join(rd)}" for rd in [ready(cards, st)] if rd] if w] + ["| task | title | stage | idle | tokens |", "|---|---|---|---|---|"]
        for t, s in st.items():
            tok = u.get("tasks", {}).get(t)
            cells = (t, short((cards.get(t) or {}).get("title") or "", 60).replace("|", "\\|"), f"{state_label(s)} {s.get('rev') or ''}".strip(),
                     age(s["last_t"]) if s.get("last_t") else "", _m(tok) if tok else "")
            L += [f"| {' | '.join(cells)} |"] if t not in done else []
    fin = [f"{m} {'/'.join(map(str, merged(st)))}" for m, (_, st, _) in ms.items() if m not in active]
    L += ["", "Done: " + ", ".join(fin)] if fin else []
    L += ["", f"Tokens: unknown ({why})"] if why else []
    return "\n".join(L + ["", "## Next", (f"`{cmd}` — " if cmd else "— ") + reason]) + "\n"


def module_html(mod, home, use, state):
    """(open?, html); state — module_state(home)."""
    (cards, st, done), qs = state, open_questions(home)
    (times, total), rows, count = task_times(home), "", {}
    for t, s in sorted(st.items(), key=lambda kv: (kv[0] in done, -LIFECYCLE.index(kv[1]["status"]))):
        stage, tok = state_label(s), use.get("tasks", {}).get(t)
        count[stage] = count.get(stage, 0) + 1
        live = t not in done and s["status"] != "created"
        note = f'<br><span class="dim">{escape(short(s["note"], 200))}</span>' if s.get("note") and s["status"] == "blocked" else ""
        cells = (escape(t), escape((cards.get(t) or {}).get("title") or "") + note, escape(f"{stage} {s.get('rev') or ''}"),
                 ago(s["last_t"], live), commit((cards.get(t) or {}).get("branch")), span(*times[t]) if t in times else "",
                 _m(tok) if tok else "")
        rows += "<tr>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>\n"
    roles = " · ".join(f"{r} {_m(use[r][0])} ({use[r][1]})" for r in ("executors", "reviewers", "coordinators") if r in use)
    info = [total, stages(read_jsonl(home / "events.jsonl")).strip(), f"tokens: {roles}" if roles else "", f"ready: {', '.join(rd)}" if (rd := ready(cards, st)) else ""]
    warn = over_limit(st, use)
    k, c = merged(st)
    head = f"<b>{escape(mod)}</b> <progress value={k} max={c or 1}></progress> {k}/{c} " + escape(" · ".join(f"{k} {n}" for k, n in count.items()))
    body = (f'<p class="warn">{escape(warn)}</p>' if warn else "") + f'<p class="dim">{escape(" | ".join(x for x in info if x))}</p>' + (
        f"<table><tr><th>task<th>title<th>stage<th>last event<th>last commit<th>time<th>tokens</tr>\n{rows}</table>" if rows else "")
    if len(done) < len(st) or qs:
        return True, f"<section><h2>{head}</h2>{body}</section>\n"
    return False, f'<details id="m-{escape(mod)}"><summary>{head}</summary>{body}</details>\n'


def render(mods):
    use, main, why, ms, _, (cmd, reason) = board(mods)
    parts = [module_html(m, h, use.get(m, {}), ms[m]) for m, h in mods.items()]
    qs = "".join(f"<li><b>{escape(m)}/{escape(q['id'])}</b> {escape(qtext(q))} <span class=dim>{ago(q['t'])}</span></li>\n"
                 for m, h in mods.items() for q in open_questions(h))
    name = escape(config.project())
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{name} · dpcli</title>\n<style>{CSS}</style>\n'
            f'<script>{JS}</script></head><body>\n<h1>{name} <span id="stuck" class="warn"></span> <span id="off" class="warn"></span></h1>\n'
            f'<p class="dim">built {ago(dt.datetime.now().isoformat(timespec="seconds"))} ago'
            + (f" · main sessions {_m(main[0])} tokens in {main[1]}" if main else "")
            + (f" · tokens: unknown ({escape(why)})" if why else "") + "</p>\n"
            + f'<p><b>Next:</b> {f"<code>{escape(cmd)}</code> — " if cmd else ""}{escape(reason)}</p>\n'
            + (f"<h2>Questions to you</h2><ul>{qs}</ul>\n" if qs else "")
            + ("".join(h for o, h in parts if o) or "<p>nothing in progress</p>\n")
            + "".join(h for o, h in parts if not o) + "</body></html>\n")


def serve(port):
    """The page is built by a separate process per request, from the main copy: every working copy is seen the same way,
    nothing is cached for days, an updated dpcli is picked up; journal commands pay nothing."""
    root = gitx.main_worktree() or gitx.toplevel()
    entry = root / ".dpcli" / "dpcli"  # a module copy's dpcli goes away with the copy
    cmd = [sys.executable, str(entry if entry.is_file() else reexec.entry()), "status", "--html"]
    lock, last = threading.Lock(), ["<!doctype html><body></body>"]

    def build():
        with lock:
            try:
                r = subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=60)
                err = "" if r.returncode == 0 else r.stderr.strip()[-300:] or f"exit {r.returncode}"
            except (OSError, subprocess.SubprocessError) as e:
                err = str(e)
            if not err:
                last[0] = r.stdout
                return r.stdout
            return last[0].replace("<body>", f'<body><p class="warn">not updated: {escape(err)}</p>', 1)

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            host = self.headers.get("Host", "").rsplit(":", 1)[0]
            ok = host in ("localhost", "127.0.0.1")  # another name — a site that resolves to us (DNS rebinding)
            code = 403 if not ok else 200 if self.path == "/" else 404
            body = build().encode() if code == 200 else b""
            self.send_response(code)
            for k, v in (("Content-Type", "text/html; charset=utf-8"), ("Content-Length", str(len(body))), ("Cache-Control", "no-store")):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    try:
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
    except (OSError, OverflowError) as e:
        raise DpError(f"port {port}: {e}; another one: {CLI} status --serve PORT")
    print(f"http://localhost:{srv.server_address[1]}/ — Ctrl-C stops; in the background: "
          f"{CLI} job start status-page 604800 {CLI} status --serve {port}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
