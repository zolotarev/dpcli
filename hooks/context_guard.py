#!/usr/bin/env python3
"""UserPromptSubmit hook: the main session's context (last turn, from transcript_path) over the limit (dpcli/context.py)
→ one line asking for a fresh session. Fails open."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))


def main():
    try:
        from dpcli import context
        n, limit = context.last_turn(json.load(sys.stdin)["transcript_path"]), context.limit(context.MAIN_MAX)
    except (ImportError, OSError, ValueError, KeyError, TypeError):
        return 0
    if n > limit:  # stdout of UserPromptSubmit goes into the model's context
        print(f"dpcli: main session context {n // 1000}k > {limit // 1000}k tokens, re-read on every turn — finish "
              f"this step, then tell the user to start a new session (/clear); the state is in the journal.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
