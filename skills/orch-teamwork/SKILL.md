---
name: orch-teamwork
description: >-
  Deliver multi-milestone, long-horizon projects using an immutable interview
  scope lock, commander milestone rotation with compact handoffs, four
  independent audit gates, and three integrity modes (development, demo,
  benchmark). Use for multi-day or multi-milestone audited engineering work.
license: MIT
compatibility: Cross-platform (Agent Skills 1.0, Claude Code, Codex CLI, OpenCode, Hermes-Agent, Antigravity)
metadata:
  version: "0.1.0"
  mode: orch-teamwork
  schema_version: "1.0.0"
allowed-tools: Bash Read Grep Glob Edit Write
---

# `orch-teamwork`: Long-Horizon Milestone & Four-Gate Delivery

`orch-teamwork` governs multi-milestone projects through **immutable scope
locks**, **four independent audit gates**, and **compact commander rotation**
backed by `core/teamwork.py` and `core/orchctl.py`.

## Stage 1: Scope Interview & Immutable Scope Lock (`PLANNING`)

Conduct a brief scope interview to confirm goals, milestone boundaries,
explicit `in_scope` / `out_of_scope` lists, and integrity tier (`development`,
`demo`, or `benchmark`), then lock the specification:

```bash
python3 core/orchctl.py init \
  --mode orch-teamwork \
  --integrity benchmark \
  --lock-test tests/unit/test_contract.py

python3 core/orchctl.py teamwork --action lock-scope \
  --scope-json '{"goal":"Platform migration","milestones":["M1","M2"],"in_scope":["core"],"out_of_scope":["ui"]}'
```

`scope_lock.json` records a canonical SHA-256 digest and rejects silent
overwrites (`ScopeLockedError`).

## Stage 2: Milestone Execution (`EXECUTING`)

Transition into `EXECUTING` for the active milestone (`current_milestone`) and
delegate implementation within `allowed_write_paths` and `negative_constraints`.
Use `orchctl.py replan` if `scope_drift` or `decision_ambiguity` occurs.

## Stage 3: Four Independent Audit Gates (`REVIEWING`)

Before rotating to the next milestone, transition to `REVIEWING`, run real
verification via `orchctl.py verify -- <cmd>`, and obtain independent verdicts
across all four gates (see [references/four-gates.md](./references/four-gates.md)):

1. `spec_conformance`
2. `test_integrity`
3. `security_and_regressions`
4. `handoff_completeness`

```bash
python3 core/orchctl.py phase --to REVIEWING --reason "M1 ready for four-gate audit"
python3 core/orchctl.py verify -- pytest tests/ -v
python3 core/orchctl.py teamwork --action gate --milestone M1 --gate spec_conformance --passed --reviewer auditor-1
python3 core/orchctl.py teamwork --action gate --milestone M1 --gate test_integrity --passed --reviewer auditor-2
python3 core/orchctl.py teamwork --action gate --milestone M1 --gate security_and_regressions --passed --reviewer auditor-3
python3 core/orchctl.py teamwork --action gate --milestone M1 --gate handoff_completeness --passed --reviewer auditor-4
```

If a gate fails, fix defects or record `orchctl.py verifier-reject` (hard
circuit breaker trips at `max_verifier_rejections = 2`).

## Stage 4: Compact Rotation & Delivery

Rotate the commander cleanly with a compact `schemas/handoff.schema.json`
record (refused by `GateAuditError` if any gate is missing or failed):

```bash
python3 core/orchctl.py teamwork --action rotate \
  --milestone M1 \
  --summary "M1 delivered and all four gates passed" \
  --completed-step "M1" \
  --remaining-step "M2"
```

When the final milestone finishes rotation, close the run cleanly:

```bash
python3 core/orchctl.py close --status COMPLETED --reason "All milestones audited and delivered"
```
