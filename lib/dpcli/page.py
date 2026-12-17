"""Status page: the whole project as one read-only HTML page (status --html), served on localhost (status --serve)."""
import datetime as dt
import http.server
import subprocess
import sys
import threading
from html import escape

from . import config, gitx, reexec
from .commands.feedback import _log_ctx, _m, agent_usage, stages
from .journal import LIFECYCLE, open_questions, qtext, state_label, task_cards, task_states
from .util import CLI, DpError, read_json, read_jsonl, short, write_json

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


def usage(mods):
    """agent_usage with the totals of unchanged logs kept: they reach hundreds of MB and the page asks every 12 s.
    shortcut: a log that grew is read whole; read from the old end if a build gets slow."""
    path = config.expand("~/.cache/dpcli/{project}/usage.json")
    try:
        old = read_json(path) or {}
    except DpError:
        old = {}
    new = {}

    def read(f, since):
        st = f.stat()
        key = [st.st_size, st.st_mtime_ns]
        hit = old.get(str(f))
        if not hit or hit[0] != key:
            first, ctx, peak = _log_ctx(f, since)
            hit = [key, [(first or "")[:200], ctx, peak]]
        new[str(f)] = hit
        return hit[1]
    out = agent_usage({t: m for m, h in mods.items() for t in task_cards(h)}, read=read)
    if new != old:
        write_json(path, new)
    return out


def module_html(mod, home, use):
    """(open?, html)."""
    cards, st, qs = task_cards(home), task_states(home), open_questions(home)
    for t in cards:
        st.setdefault(t, {"status": "created", "last_t": None, "seen": set()})
    done = {t for t, s in st.items() if s["status"] == "cancelled" or "merged" in s["seen"]}
    rows, count = "", {}
    for t, s in sorted(st.items(), key=lambda kv: (kv[0] in done, -LIFECYCLE.index(kv[1]["status"]))):
        stage, tok = state_label(s), use.get("tasks", {}).get(t)
        count[stage] = count.get(stage, 0) + 1
        live = t not in done and s["status"] != "created"
        note = f'<br><span class="dim">{escape(short(s["note"], 200))}</span>' if s.get("note") and s["status"] == "blocked" else ""
        cells = (escape(t), escape((cards.get(t) or {}).get("title") or "") + note, escape(f"{stage} {s.get('rev') or ''}"),
                 ago(s["last_t"], live), _m(tok) if tok else "")
        rows += "<tr>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>\n"
    roles = " · ".join(f"{r} {_m(use[r][0])} ({use[r][1]})" for r in ("executors", "reviewers", "coordinators") if r in use)
    info = [stages(read_jsonl(home / "events.jsonl")).strip(), f"tokens: {roles}" if roles else ""]
    head = f"<b>{escape(mod)}</b> " + escape(" · ".join(f"{k} {n}" for k, n in count.items()))
    body = f'<p class="dim">{escape(" | ".join(x for x in info if x))}</p>' + (
        f"<table><tr><th>task<th>title<th>stage<th>last event<th>tokens</tr>\n{rows}</table>" if rows else "")
    if len(done) < len(st) or qs:
        return True, f"<section><h2>{head}</h2>{body}</section>\n"
    return False, f'<details id="m-{escape(mod)}"><summary>{head}</summary>{body}</details>\n'


def render(mods):
    use, main = usage(mods)
    parts = [module_html(m, h, use.get(m, {})) for m, h in mods.items()]
    qs = "".join(f"<li><b>{escape(m)}/{escape(q['id'])}</b> {escape(qtext(q))} <span class=dim>{ago(q['t'])}</span></li>\n"
                 for m, h in mods.items() for q in open_questions(h))
    name = escape(config.project())
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{name} · dpcli</title>\n<style>{CSS}</style>\n'
            f'<script>{JS}</script></head><body>\n<h1>{name} <span id="stuck" class="warn"></span> <span id="off" class="warn"></span></h1>\n'
            f'<p class="dim">built {ago(dt.datetime.now().isoformat(timespec="seconds"))} ago'
            + (f" · main sessions {_m(main[0])} tokens in {main[1]}" if main else "") + "</p>\n"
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
