# `orch-loop` Replan Triggers & Hard Circuit Breaker Reference

This reference defines the five deterministic replan triggers tracked in
`.orch/runs/<run-id>/state.json` (`escalation_history`) and enforced by
`core/ledger.py` and `core/guard.py`.

## Five Standardized Replan Triggers

| Trigger ID | Default Threshold / Signal | Auto-Enforced By | Required Action |
| :--- | :--- | :--- | :--- |
| `consecutive_failures` | `counters.consecutive_failures >= 2` | `ledger.record_tool_result` & `guard.py` (`PostToolUse`) | Reset consecutive counter, increment `escalations`, enter `REPLAN_REQUIRED` |
| `scope_drift` | Edit targets path outside `allowed_write_paths` or plan assumption breaks | `guard.py` (`PreToolUse`) or executor via `orchctl.py replan` | Stop editing, record missing files/assumptions in handoff, re-scope in `PLANNING` |
| `decision_ambiguity` | Unspecified design/API choice discovered during execution | Executor via `orchctl.py replan` | Escalate options and trade-offs to planner (or user) before editing |
| `integrity_violation` | Assertion removed/weakened, `skip`/`xfail` injected, hollow mock, or benchmark edit | `evidence.check_locked_tests` & `guard.py` (`PostToolUse`/`Stop`) | Block tool/stop immediately, record violation details, force planner review |
| `budget_or_stall` | `counters.execution_steps >= 15` without entering `REVIEWING` | `ledger.record_step` & `guard.py` (`PostToolUse`) | Pause execution, inspect why steps are looping, simplify or split plan |

## Triggering & Handoff Protocol

When a trigger fires manually or via `guard.py`:

```bash
python3 "$ORCHCTL" replan \
  --trigger <trigger_id> \
  --reason "<concise root cause>"
```

Before transitioning back to `PLANNING`, assemble a compact handoff payload
matching `schemas/handoff.schema.json`:

```json
{
  "schema_version": "1.0.0",
  "run_id": "20261201120000-ab12cd",
  "from_phase": "EXECUTING",
  "to_phase": "REPLAN_REQUIRED",
  "timestamp": "2026-12-01T12:05:00Z",
  "status": "replan_requested",
  "trigger": "scope_drift",
  "summary": "Parser fix requires updating shared tokenizer schema.",
  "completed_steps": ["step-1"],
  "remaining_steps": ["step-2", "step-3"],
  "modified_files": ["src/parser.py"],
  "evidence_refs": [],
  "blockers": ["src/tokenizer.py is outside allowed_write_paths"],
  "negative_constraints": ["Do not alter public CLI flags"]
}
```

Then return the ledger to read-only `PLANNING`:

```bash
python3 "$ORCHCTL" phase --to PLANNING --reason "Handoff ready for planner review"
```

## Hard Circuit Breaker (`HALTED`)

Hard thresholds are immutable during a run:
- `max_escalations = 3`
- `max_challenge_rounds = 3`
- `max_verifier_rejections = 2`

When `counters.escalations >= 3`:
1. `core/ledger.py` sets `circuit_breaker.tripped = true` and `phase = "HALTED"`.
2. `core/guard.py` blocks recognized mutating tool calls. User prompts still receive diagnostic context, and read-only inspection can continue.
3. Inspect diagnostics:
   ```bash
   python3 "$ORCHCTL" status
   ```
4. Present the escalation history, last verification record, and unresolved blockers to the user. After reviewing the diagnostics, the operator can recover the run to `PLANNING` from their terminal:
   ```bash
   python3 "$ORCHCTL" unhalt --run-id <run-id> --confirm <run-id> --note "Recovery approved"
   ```
