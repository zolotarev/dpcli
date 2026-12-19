#!/usr/bin/env python3
"""Token usage of this project's Claude Code sessions: turns, context, main vs subagents, models.
re-billed: context of the previous turn that was not read from the prompt cache (a pause over its lifetime, another model).
weighted: input tokens by price: cache read ×0.1, cache write ×1.25 (1 h: ×2), output ×5; the models' own prices are not in it."""
import argparse
import json
import re
from collections import defaultdict
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--since", default="", help="YYYY-MM-DD — only turns from this date")
ap.add_argument("--dir", default=str(Path.cwd()), help="project root")
a = ap.parse_args()

# ~/.claude/projects/<path, every non-alphanumeric character replaced by -> (as dpcli's feedback.claude_logs)
logs = Path.home() / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", a.dir)
if not logs.is_dir():
    raise SystemExit(f"no logs: {logs}")


def agent_type(f):
    try:
        return json.loads(f.with_suffix(".meta.json").read_text()).get("agentType") or "?"
    except (OSError, ValueError):
        return "?"


weights, agents = defaultdict(lambda: [0, 0]), defaultdict(int)


def turns(f, who="main"):
    agents[who] += 1
    last, prev = None, 0
    for line in f.open(errors="replace"):
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if r.get("subtype") == "compact_boundary":
            prev = 0  # the context was replaced, not re-billed
        if r.get("type") != "assistant":
            continue
        mid = r.get("message", {}).get("id")
        if mid and mid == last:  # one answer is logged as several lines, each with the whole usage
            continue
        last = mid
        u = r.get("message", {}).get("usage") or {}
        ctx = u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0) + u.get("cache_creation_input_tokens", 0)
        miss = min(prev, ctx) - u.get("cache_read_input_tokens", 0)
        prev = ctx or prev
        if r.get("timestamp", "") >= a.since:  # up to 1k is cache block rounding
            w = u.get("cache_creation_input_tokens", 0)
            hour = (u.get("cache_creation") or {}).get("ephemeral_1h_input_tokens", 0)
            weights[who][0] += 1
            weights[who][1] += (u.get("input_tokens", 0) + 0.1 * u.get("cache_read_input_tokens", 0) + 1.25 * (w - hour) + 2 * hour
                                + 5 * u.get("output_tokens", 0))
            yield r.get("message", {}).get("model", "?"), ctx, u.get("output_tokens", 0), r.get("timestamp", ""), miss if miss > 1024 else 0


sess, kinds = [], defaultdict(lambda: [0, 0, 0, 0])
for f in sorted(logs.glob("*.jsonl")):
    t = list(turns(f))
    if t:
        c = [x[1] for x in t]
        sess.append((f.stem[:8], len(t), sum(c) / len(t), max(c), sum(c), t[0][3][:16], t[-1][3][:16]))
    for m, ctx, out, _, miss in t:
        k = kinds["main " + m]
        k[0] += 1; k[1] += ctx; k[2] += out; k[3] += miss
    for sf in (logs / f.stem / "subagents").glob("*.jsonl"):
        for m, ctx, out, _, miss in turns(sf, agent_type(sf)):
            k = kinds["sub  " + m]
            k[0] += 1; k[1] += ctx; k[2] += out; k[3] += miss

total = sum(k[1] for k in kinds.values()) or 1
print("who/model                        turns  avg.context  context,M  re-billed,M  output,M  share")
for name, (n, ctx, out, miss) in sorted(kinds.items(), key=lambda kv: -kv[1][1]):
    print(f"{name:32} {n:6} {ctx / n / 1e3:10.0f}k {ctx / 1e6:11.1f} {miss / 1e6:12.1f} {out / 1e6:8.1f} {ctx / total:5.0%}")
every = sum(w for _, w in weights.values()) or 1
print("\nagent type                         logs  turns  weighted,M  share")
for who, (n, w) in sorted(weights.items(), key=lambda kv: -kv[1][1]):
    print(f"{who:32} {agents[who]:6} {n:6} {w / 1e6:11.1f} {w / every:6.0%}")
print("\nmain sessions                    turns  avg.context   max  context,M  period")
for s, n, avg, mx, tot, t0, t1 in sorted(sess, key=lambda x: -x[4]):
    print(f"{s:32} {n:6} {avg / 1e3:10.0f}k {mx / 1e3:5.0f}k {tot / 1e6:11.0f}  {t0}..{t1}")
