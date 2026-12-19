#!/usr/bin/env python3
"""SubagentStop hook: a dpcli executor (its first message is a task brief, context.BRIEF) stopping with neither a
reported/blocked event nor commits on its task branch is sent back once (exit 2) with the command to finish.
Reviewers, coordinators and other agents pass; any error allows the stop."""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))


def missing(data):
    """The line to block with, or "" to allow."""
    from dpcli import context, gitx, journal
    from dpcli.util import CLI
    if data.get("stop_hook_active"):  # the agent already went on because of this hook: never loop
        return ""
    m = context.BRIEF.match(context.first_message(data.get("agent_transcript_path") or data["transcript_path"]))
    if not m or m.group(1) or not m.group(2):  # not a brief, a review or a module coordinator
        return ""
    tid = m.group(2)
    if data.get("cwd"):
        os.chdir(data["cwd"])
    mod, home = journal.find_task(tid)
    if journal.task_states(home).get(tid, {}).get("status", "created") not in ("created", "started"):
        return ""  # reported, blocked or later
    card = journal.task_cards(home)[tid]
    base = card.get("base") or journal.module_meta(mod, home)["branch"]
    if int(gitx.git("rev-list", "--count", f"{base}..{card['branch']}") or 0):
        return ""
    return (f"dpcli: {tid} has no report and no commits on {card['branch']} — finish the task, commit, then "
            f"{CLI} report {tid} --check; or, if stuck: {CLI} event {tid} blocked --note '<reason>'")


def main():
    try:
        line = missing(json.load(sys.stdin))
    except Exception:  # a guard only: a broken input, a lost journal or git never keep an agent running
        return 0
    if line:
        print(line, file=sys.stderr)  # exit 2: the stop is blocked and stderr goes to the agent
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
