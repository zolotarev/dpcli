# Roadmap

Goal: a self-improving network with a single hub. Every project using dpcli logs the frictions its agents hit, fixes project-specific ones locally and sends dpcli-level fixes here as pull requests; CI reviews and merges them; every project picks them up on its next update.

```mermaid
flowchart LR
  A[project A] -- PR / issue 'feedback' --> H[(zolotarev/dpcli)]
  B[project B] -- PR / issue 'feedback' --> H
  H -- CI: tests · budgets · AI review --> M{verdict}
  M -- accept: merge + tag vN --> U[dpcli update in every project]
  M -- rework / reject + arguments --> A
  N[nightly: measure & shrink] --> H
```

## Done
- v4–v9: English and language settings, project layer `.dpcli-local/`, friction ledger (`feedback`, `stats`, `contribute`), auto-update, installer, fast tools.
- Hub CI: tests, lightness budgets, AI review with verdict, automatic merge/rework/reject and release, PRs synced with main before review, nightly simplification (a nightly PR sent back for rework is replaced by a fresh one).
- v10–v17: fixes from the first project's ledger — 8 of 10 friction clusters closed (155 of 186 reports): truncated addenda, plan sections, shared report files, false scope failures, long accept, lock output, job names, `git stash` rule.
- v18: agents read less — `task show` carries the "General rules" section (≈460 instead of ≈3300 tokens of the process description); a re-review looks only at the previous issues and what changed since; one coordinator per wave.

- Quality and speed over prompt size: agents on the main session's model, "correct and finished" instead of "don't polish", passing checks reused, scope as a warning, fewer coordinator hand-offs, update check on every task start; the hub finishes PRs itself (CI rework, label `hub` + the hub-triage skill), senders are never waited for.
- No silent false success (found by probing a temporary project: agents do not report a false PASS): `deliver` refuses and `status` shows accepted but unmerged tasks, `merge` warns about unaccepted or later changed work, `accept` names changed tests and records a skipped scope check.
- Old failures told from new ones (`accept --baseline`), tests that must fail without the change (`--proves`).

## Next (open frictions, by frequency)
| Friction | Reports | Direction |
|---|---|---|
| shared test database and ports between parallel copies | 15 | project matter; dpcli can offer per-task slots (`{slot}`, `{port}` in `checks.env`); decide by the stage times in `stats` |

Experiment: the "General rules" line about `ast-grep outline` (file structure instead of whole files: 4–14% of their size; `cat`/`sed` were 52% of subagents' Bash output in measured logs). Compare `stats --tokens` per task before and after; no visible gain — delete the line.

Experiment: known steps in one call — `land` and `report --check` (the idea of HarnessMM, arXiv 2610.32813: no model turn for a step already decided). Before, in measured logs (3 coordinators, 15 executors): steps between acceptance and `merged` took 33 of 163 coordinator turns, about 25% of their context tokens; writing and filing the report — about 8% of the executors'. Compare `stats --tokens` per task and rework rounds over the next two modules; no visible gain or more rework — delete them.

Order follows the ledgers of projects using dpcli: `feedback` issues and their `+1`s. A fix is confirmed when the same friction stops coming back (`⚠ after fix`).
