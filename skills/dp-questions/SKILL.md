---
name: dp-questions
description: "dpcli: answer the open questions of all modules"
argument-hint: "[--module m]"
disable-model-invocation: true
allowed-tools: Bash({{cli}} *)
---
!`{{cli}} questions $ARGUMENTS`

Ask the user these questions as one list in {{language_text}}: options and your recommendation for each. Record every answer: `{{cli}} answer <Qn> "…"` (an option — by its number); the coordinator reads it in its inbox.
