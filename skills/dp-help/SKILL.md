---
name: dp-help
description: "dpcli: how to work with it in the chat"
argument-hint: "[question]"
disable-model-invocation: true
---
Question: $ARGUMENTS

Answer in {{language_text}}. A question above → answer it from `.dpcli/docs/guide.md` (search it, read only the section). No question → show this, briefly:

- Start: in plain words, "plan module X from <file>"; you run the coordinator and executors, the user answers questions and approves the result.
- `/dp-status [module]` — in progress, stalled, waiting for the user
- `/dp-questions` — answer open questions
- `/dp-digest [--since 1d]` — decided and done
- `/dp-deliver <module>` — deliver a finished module
- `/dp-retro` — process review, fix frictions
- `/dp-update [--check]` — update dpcli
- `/dp-help <question>` — anything else about dpcli
