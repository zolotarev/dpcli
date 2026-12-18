---
name: dp-status
description: "dpcli: tasks, branches, stalls, open questions"
argument-hint: "[module]"
disable-model-invocation: true
allowed-tools: Bash({{cli}} *)
---
!`{{cli}} status --md $ARGUMENTS`

Show it as is (headings and tables in {{language_text}}, data untouched). dpcli computed it: don't recount, don't add or replace the next step; if something looks wrong, show it and say why in one line.
