---
name: dp-update
description: "dpcli: update to the latest release, what is new"
argument-hint: "[--check] [--pin vN | --unpin]"
disable-model-invocation: true
allowed-tools: Bash({{cli}} *)
---
!`{{cli}} update $ARGUMENTS`

Tell the user in {{language_text}}: old → new version, what changed for them, what is left to do (skipped, not committed, not sent) and how. Only facts from the output; fix or commit nothing without asking.
