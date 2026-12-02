---
name: orchestrator
description: >-
  Run a single-session, dual-role planning and execution loop with a deterministic
  ledger, read-only planning gate, five automatic replan triggers, hard circuit
  breakers, and evidence-gated review delivery. Use when a task benefits from
  strict plan-first execution, automatic escalation on repeated failures or
  scope drift, and verified test integrity before completion.
license: MIT
compatibility: Cross-platform (Agent Skills 1.0, Claude Code, Codex CLI, OpenCode, Hermes-Agent, Antigravity)
metadata:
  version: "0.1.0"
  mode: orch-loop
  schema_version: "1.0.0"
allowed-tools: Bash Read Grep Glob Edit Write
---

# `orchestrator`: Dual-Model Bidirectional Planning & Execution Loop

`orchestrator` enforces the deterministic `orch-loop` four-phase state machine
backed by `core/orchctl.py` and `.orch/runs/<run-id>/state.json`:

1. **`PLANNING` (Read-Only)** — Explore the codebase, lock test baselines,
   define allowed write paths, and emit a structured plan conforming to
   `schemas/plan.schema.json`.
2. **`EXECUTING` (Scoped Write)** — Implement the approved plan inside
   `allowed_write_paths`, tracking tool outcomes and step budget.
3. **`REPLAN_REQUIRED` (Automatic Escalation)** — Any of the five replan
   triggers immediately halts mutation, increments `escalations`, and hands back
   to `PLANNING` via a compact `schemas/handoff.schema.json` payload.
4. **`REVIEWING` → `COMPLETED` (Evidence-Gated Delivery)** — Run real
   verification commands (`orchctl.py verify`), audit locked tests for
   tampering, and obtain planner sign-off before closing the run.

## Mode Mutex & Initialization

Only one orchestration mode (`orch-loop`, `orch-boost`, `orch-swarm`,
`orch-teamwork`) may hold `.orch/active_run.json` at a time.

Initialize the run before making any workspace edits:

```bash
python3 core/orchctl.py init \
  --mode orch-loop \
  --integrity development \
  --lock-test tests/unit/test_target.py \
  --allow-write src/module.py
```

Choose `--integrity`:
- `development`: protects existing assertions, blocks skips/hollow mocks, allows adding new tests.
- `demo`: adds checks against `DEMO_MODE` / `FAKE_PASS` / bypass flags.
- `benchmark`: enforces strict byte-level read-only locks on `locked_tests`.

## State Machine Workflow

### Phase 1: `PLANNING` (Read-Only)

- Do **not** modify implementation files or tests while `phase == "PLANNING"`.
- Inspect files, identify root causes, and draft a plan matching
  `schemas/plan.schema.json` (goal, `scope`, ordered `steps`,
  `verification_commands`, `replan_conditions`, `negative_constraints`).
- Record the scope and transition to `EXECUTING`:

```bash
python3 core/orchctl.py scope \
  --plan-path .orch/runs/<run-id>/plan.json \
  --allow-write src/foo.py \
  --lock-test tests/test_foo.py \
  --constraint "Do not modify public API signatures"

python3 core/orchctl.py phase --to EXECUTING --reason "Plan approved"
```

### Phase 2: `EXECUTING` (Scoped Execution)

- Apply changes strictly within `allowed_write_paths`.
- Keep `negative_constraints` active on every edit and command.
- Record failures or invoke verification commands as steps complete.
- Never delete, weaken, or skip assertions in `locked_tests`.

### Phase 3: `REPLAN_REQUIRED` (Five Automatic Triggers)

Do **not** brute-force past repeated errors or hidden scope assumptions.
Transition to `REPLAN_REQUIRED` whenever any of the five triggers fires (see
[references/replan-triggers.md](./references/replan-triggers.md) for thresholds
and recovery rules):

1. `consecutive_failures` — Two consecutive tool/command failures.
2. `scope_drift` — Needed edit falls outside `allowed_write_paths` or a plan assumption fails.
3. `decision_ambiguity` — Unresolved product/API trade-off not settled in the plan.
4. `integrity_violation` — Locked test tampering or high-risk guard block detected.
5. `budget_or_stall` — Execution step budget (`15`) exhausted without progress.

Trigger command:

```bash
python3 core/orchctl.py replan \
  --trigger scope_drift \
  --reason "Fixing bug requires updating core/helper.py outside allowed_write_paths"
```

Once in `REPLAN_REQUIRED`, produce a compact `schemas/handoff.schema.json`
summary and return to read-only planning:

```bash
python3 core/orchctl.py phase --to PLANNING --reason "Handoff submitted for replan"
```

### Phase 4: `REVIEWING` & Delivery

Before stopping or claiming completion:

1. Transition to `REVIEWING`:
   ```bash
   python3 core/orchctl.py phase --to REVIEWING --reason "Implementation complete; verifying"
   ```
2. Run real verification through the evidence recorder (never paraphrase results):
   ```bash
   python3 core/orchctl.py verify -- pytest tests/ -v
   ```
3. Confirm `audit-tests` reports `ok: true` and `exit_code == 0`.
4. Close the run cleanly:
   ```bash
   python3 core/orchctl.py close --status COMPLETED --reason "All checks verified"
   ```

## Hard Circuit Breaker (`HALTED`)

If `counters.escalations` reaches `max_escalations` (`3`), the ledger
automatically trips the circuit breaker and sets `phase = "HALTED"`.

When `HALTED`:
- Stop all edits immediately.
- Run `python3 core/orchctl.py status` to print the full diagnostic report.
- Present the escalation history and blockers to the user; never clear or
  re-initialize a halted run without explicit user direction.

## Model Selection (Optional Arguments)

Users can optionally pass two model arguments when invoking `/orch-suite:orchestrator` (e.g. `/orch-suite:orchestrator sonnet haiku <task>`):

- **No model arguments**: Use the configured defaults (`opus` for `orch-planner`, `sonnet` for `orch-executor`).
- **Two model arguments** (`<planner_model> <executor_model>`): The first overrides the planning/review model (`orch-planner`) and the second overrides the execution model (`orch-executor`) for this run (valid values: `opus`, `sonnet`, `haiku`, `inherit`). Pass these overrides to the subagent `model` parameter when spawning `orch-planner` and `orch-executor`.
