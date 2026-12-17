---
name: dp-deliver
description: "dpcli: deliver a finished module into its base branch"
argument-hint: "<module>"
disable-model-invocation: true
allowed-tools: Bash({{cli}} *)
---
!`{{cli}} deliver $ARGUMENTS --dry 2>&1 || true`

The user approved this delivery by typing the command. A plan above → run `{{cli}} deliver $ARGUMENTS`, then list `{{cli}} gc`. A refusal → explain what is open and how to close it; never `--force` on your own. No push.
