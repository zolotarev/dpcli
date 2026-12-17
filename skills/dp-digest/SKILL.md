---
name: dp-digest
description: "dpcli: what was decided and done (default: today)"
argument-hint: "[--since 2h|1d|YYYY-MM-DD]"
disable-model-invocation: true
allowed-tools: Bash({{cli}} *)
---
!`{{cli}} digest $ARGUMENTS`

Summarize for the user in {{language_text}}: decisions, accepted tasks, commits. Only facts from the output.
