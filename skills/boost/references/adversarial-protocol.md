# `orch-boost` Adversarial Challenge Protocol

Every `orch-boost` candidate solution MUST survive structured falsification
before moving from `EXECUTING` to `REVIEWING`.

## Track Checklists

### `DeepInvestigator` (Root-Cause & Concurrency Hunts)

1. **Deterministic Reproducer**: Confirm the failure reproduces before applying
   the fix (or prove exact trigger conditions statically if non-deterministic).
2. **Competing Hypotheses**: List at least two plausible root causes and show
   concrete evidence falsifying the alternatives.
3. **Timing & Resource Boundaries**: Stress-test under empty input, timeout,
   concurrent contention, partial failure, and repeated iteration.

### `DeepCoder` (High-Risk Refactors & Core Rewrites)

1. **Invariant Preservation**: Verify public contracts, error types, and schema
   guarantees hold across all call sites.
2. **Negative & Boundary Matrix**: Test malformed input, path traversal,
   idempotency, partial state recovery, and resource cleanup on exceptions.
3. **Zero Test Weakening**: Confirm `core/evidence.py` AST & diff audit finds
   zero deleted tests, lowered assertion counts, early returns, or tautologies.

## Recording Challenge Rounds & Hard Stop

Record every failed adversarial probe or design flaw:

```bash
python3 core/orchctl.py challenge --reason "Round <N>: <concrete failure or edge case>"
```

When `counters.challenge_rounds == 3` (`max_challenge_rounds`):
- `core/ledger.py` sets `phase = "HALTED"` and `circuit_breaker.tripped = true`.
- `core/guard.py` blocks further workspace mutations across all four host protocols.
- Run `python3 core/orchctl.py status` and report the unresolved flaw plus all
  challenge rounds to the user for human decision.
