# Orchestration Suite Rules

These rules apply whenever `orch-suite` is active in a workspace.

## 1. Deterministic Ledger First

- Before executing any multi-step orchestration workflow, inspect or initialize `.orch/active_run.json` via `python3 core/orchctl.py`.
- Only one orchestration mode (`orch-loop`, `orch-boost`, `orch-swarm`, `orch-teamwork`) may hold the active run lock at a time. Never bypass `ModeConflictError`.

## 2. Read-Only Planning & Replan Gate

- During `PLANNING`, `REPLAN_REQUIRED`, and `REVIEWING` phases, treat the workspace as strictly read-only for implementation code and tests.
- Only transition to `EXECUTING` via `python3 core/orchctl.py phase --to EXECUTING` after a structured plan conforming to `schemas/plan.schema.json` is recorded.

## 3. Locked Test Integrity & Honest Evidence

- Never delete, weaken, skip (`pytest.mark.skip`, `xfail`, `unittest.skip`), or hollow-mock assertions in `locked_tests`.
- In `benchmark` integrity mode, `locked_tests` are strictly byte-level read-only.
- Never claim verification passed without running `python3 core/orchctl.py verify -- ...` and observing exit code `0`.

## 4. Hard Circuit Breakers

- Respect hard circuit breaker thresholds (`max_escalations = 3`, `max_challenge_rounds = 3`, `max_verifier_rejections = 2`).
- When a run enters `HALTED`, stop execution immediately and surface the diagnostic report for human review. Never reset or overwrite a `HALTED` ledger automatically to retry.
