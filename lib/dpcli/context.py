"""Context size of a Claude Code session or subagent from its log: every turn re-reads the whole context, so a long one
pays for a fresh start within about ten turns."""
import json
import os
import re
import time
from pathlib import Path

MAIN_MAX, COORDINATOR_MAX = 200_000, 150_000  # tokens; $DPCLI_CONTEXT_MAX overrides both
TAIL = 1 << 21  # the last turn is near the end; logs grow to hundreds of MB
LIVE = 600  # s: a caller's log is written up to its current call; an older one is a finished agent's
# a dpcli agent's first message is its brief: "<ID> <type>: …", "Review <ID>: …", "Module <m>: …" (or older Russian ones)
BRIEF = re.compile(r"\s*(?:(Review|Ревью) )?([A-Z]{2,4}-[A-Z]?\d+[a-z]?)\b|\s*(?:Module|Модуль) (\S+?):")


def tokens(usage):  # one turn's context, cached or not
    return sum(usage.get(k, 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))


def limit(default):
    v = os.environ.get("DPCLI_CONTEXT_MAX") or ""
    return int(v) if v.isdigit() else default  # "300k" must not break a merge that is already journaled


def last_turn(path, subagent=False):
    """Context tokens of the last turn (0 — unknown); in a main session's log subagent turns are skipped."""
    with open(path, "rb") as f:
        f.seek(max(0, os.path.getsize(path) - TAIL))
        lines = f.read().decode(errors="replace").splitlines()
    for ln in reversed(lines):
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        u = (r.get("message") or {}).get("usage") if r.get("type") == "assistant" and (subagent or not r.get("isSidechain")) else None
        if u:
            return tokens(u)
    return 0


def first_message(path):
    with open(path, errors="replace") as f:
        for ln in f:
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if r.get("type") == "user":
                c = (r.get("message") or {}).get("content")
                return c if isinstance(c, str) else " ".join(x.get("text", "") for x in c or [] if isinstance(x, dict))
    return ""


def coordinator(mod):
    """Context tokens of the module's coordinator running in this Claude Code session; 0 — none, or the log is unreadable."""
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID") or ""
    if not re.fullmatch(r"[\w-]+", sid):
        return 0
    try:
        logs = [(p.stat().st_mtime, p) for p in (Path.home() / ".claude" / "projects").glob(f"*/{sid}/subagents/*.jsonl")]
        for t, p in sorted(logs, reverse=True):
            if time.time() - t > LIVE:
                break
            if (BRIEF.match(first_message(p)) or [None] * 4)[3] == mod:
                return last_turn(p, subagent=True)
    except (OSError, TypeError, AttributeError):
        pass  # a hint only
    return 0
