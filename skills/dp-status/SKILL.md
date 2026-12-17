---
name: dp-status
description: "dpcli: tasks, branches, stalls, open questions"
argument-hint: "[module] [--full] [--since today]"
disable-model-invocation: true
allowed-tools: Bash({{cli}} *)
---
!`{{cli}} status $ARGUMENTS`

Retell it to the user in {{language_text}}, ≤ 10 lines: in progress, stalled (`⚠quiet`), waiting for the user, the next step. Only facts from the output.
