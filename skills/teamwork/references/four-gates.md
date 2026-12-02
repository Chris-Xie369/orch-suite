# `orch-teamwork` Four-Gate Audit & Integrity Tier Reference

## Four Independent Milestone Gates

A milestone cannot rotate (`teamwork --action rotate`) unless all four gates in
`core/teamwork.py` (`FOUR_GATES`) record `"passed": true`:

| Gate ID | Audit Focus | Required Evidence |
| :--- | :--- | :--- |
| `spec_conformance` | Deliverables match `scope_lock.json` `in_scope` & acceptance criteria | Spec diff / checklist |
| `test_integrity` | `orchctl.py audit-tests` & `orchctl.py verify` pass with zero tampered assertions | `evidence.jsonl` SHA-256 + `ok: true` |
| `security_and_regressions` | No regressions, secret leaks, unsafe shell/path handling, or skipped error checks | Regression test output |
| `handoff_completeness` | `completed_steps`, `remaining_steps`, `modified_files`, and `negative_constraints` captured concisely | Compact `schemas/handoff.schema.json` payload |

## Three Integrity Tiers

- **`development`**: Protects existing assertions, blocks skips/hollow mocks/early returns, allows adding new tests.
- **`demo`**: Adds strict blocking of `DEMO_MODE`, `FAKE_PASS`, `bypass_verify`, and `MagicMock(return_value=True)`.
- **`benchmark`**: Locks all `locked_tests` read-only at the byte level; any change fails `PreToolUse` and `audit-tests`.

## Compact Handoff & Rotation Rules

`rotate_milestone` writes `<run_dir>/handoffs/<milestone_id>.json` conforming to
`schemas/handoff.schema.json`, marks the milestone completed in
`milestones.json`, and advances `current_milestone` to the next milestone (or
`null` after the final milestone).
