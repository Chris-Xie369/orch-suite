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
  version: "0.2.0"
  mode: orch-loop
  schema_version: "1.0.0"
allowed-tools: Bash Read Grep Glob Edit Write AskUserQuestion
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

## Locating `orchctl.py` Across Hosts & External Repos

When running inside any workspace (including external projects), resolve `ORCHCTL` first instead of assuming `./core/orchctl.py` exists in the current directory:

```bash
for p in \
  "${CLAUDE_PLUGIN_ROOT:-}/core/orchctl.py" \
  "$HOME/.claude/plugins/orch-suite/core/orchctl.py" \
  "$HOME/.gemini/config/plugins/orch-suite/core/orchctl.py" \
  "$HOME/.codex/orch-suite/core/orchctl.py" \
  "./core/orchctl.py"; do
  if [ -n "$p" ] && [ -f "$p" ]; then ORCHCTL="$p"; break; fi
done
```

## Model & Effort Configuration (Cross-Host)

Built-in vendor-neutral defaults are `planner: inherit (effort=high)` and `executor: inherit (effort=medium)`. Precedence is strictly: **single-run override > project config (`.orch/config.json`) > global config (`~/.orch-suite/config.json`) > defaults**. Open model IDs (e.g. `opus`, `sonnet`, `haiku`, `inherit`, `glm-5.3-flash`, `openrouter:deepseek-r1`) and efforts (`low`, `medium`, `high`, `xhigh`, `max`, `inherit`) are supported.

### 1. Chat-Based Config Inspection & Persistence (No Manual File Edits)
Never tell the user to manually edit config files. Execute via `orchctl.py config`:
- `/orch-suite:orchestrator config` (without `set` or `reset`):
  1. Run `python3 "$ORCHCTL" config show` first to retrieve BOTH the currently saved `planner`/`executor` config (`model`, `effort`, `model_source`) AND `discovered_models` (the user's actual host-configured models, e.g. `glm-5.3[1M]`, `glm-5.4`, `glm-5.3-flash`).
  2. Immediately invoke the host's native interactive selector (`AskUserQuestion` on Claude Code, `ask_question` on Antigravity; numbered fallback only if no interactive selector exists). **Use the exact `discovered_models` list symmetrically for BOTH Planner and Executor** (never hardcode `opus`/`sonnet`/`haiku` when `discovered_models` is non-empty), and **place the currently active saved model/effort as the first option**:
     - **Round 1 (4 questions)**:
       1. Scope/Action (state current config in question): `Global (~/.orch-suite/config.json)` | `Project (.orch/config.json)` | `Reset to defaults` | `View only`
       2. Planner model: `Keep current (<cur>)` + discovered host models (e.g. `glm-5.3[1M] (opus)`, `glm-5.4 (fable)`, `glm-5.3-flash (sonnet)`) / `inherit` *(Other = any custom ID)*
       3. Planner effort: `Keep current (<cur>)` | `high` | `max` | `medium` *(Other = `xhigh`, `low`, `inherit`)*
       4. Executor model: `Keep current (<cur>)` + the **same discovered host models** / `inherit` *(Other = any custom ID)*
     - **Round 2 (1 question, only when saving Global/Project)**:
       - Executor effort: `Keep current (<cur>)` | `medium` | `low` | `high` *(Other = `xhigh`, `max`, `inherit`)*
  3. Apply via `python3 "$ORCHCTL" config set ...` (or `reset`) and display the updated effective config table.
  - *Tip*: For instant zero-LLM terminal setup, users can run `orch-config` or `python3 "$ORCHCTL" config ui`.
- `/orch-suite:orchestrator config set ...` or natural-language requests (e.g. "remember my global planner as opus:high and executor as sonnet:medium") → parse flags (`--scope global|project`, default `global`, optional `--mode orch-loop`, `--planner <model[:effort]>`, `--executor <model[:effort]>`, `--planner-effort`, `--executor-effort`) and run `python3 "$ORCHCTL" config set ...`.
- `/orch-suite:orchestrator config reset [--global|--project|--all]` → run `python3 "$ORCHCTL" config reset --scope <scope>`.

### 2. Single-Run Overrides & Ledger Recording
Before planning, parse optional leading args before `<task>`:
- Positional: `<planner[:effort]> <executor[:effort]> <task>` (e.g. `sonnet:high haiku:low <task>` or `glm-5.3-flash:xhigh glm-5.3-flash:low <task>`)
- Key-value: `planner=<model[:effort]> executor=<model[:effort]> <task>`
- No model args: omit flags so resolved global/project/default config applies.

Pass any single-run overrides to `init` (`--planner ... --executor ...`) and report the resolved `model_config` (`model`, `effort`, and source) to the user.

### 3. Cross-Host Runtime Dispatch Matrix
- **Claude Code**: Delegate `PLANNING` / `REVIEWING` to `orch-planner` (or a read-only subagent if the named agent is unavailable) and `EXECUTING` to `orch-executor` (or the general-purpose subagent) via the `Agent` tool, passing `model` (when `!= "inherit"`) and `effort` (when `!= "inherit"`). If the provider rejects or ignores `effort`, proceed and note the graceful degradation.
- **Antigravity**: Delegate via `invoke_subagent` passing `Model` where mapped (`inherit`, `pro`, `flash`, `flash_lite`); note explicitly that subagent `effort` degrades to host defaults.
- **Codex CLI**: Map to `[profiles.orch-planner]` / `[profiles.orch-executor]` and `model_reasoning_effort`.
- **OpenCode / Hermes / Other Agents**: Pass native subagent model/effort parameters if supported; otherwise inherit current session settings and report degraded fields without failing.

## Mode Mutex & Initialization

Only one orchestration mode (`orch-loop`, `orch-boost`, `orch-swarm`,
`orch-teamwork`) may hold `.orch/active_run.json` at a time.

Initialize the run before making any workspace edits:

```bash
python3 "$ORCHCTL" init \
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
