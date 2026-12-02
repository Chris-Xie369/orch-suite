# `orch-swarm` Board, Worktree & Verifier Protocol

## 1. Static Wave Pre-Check

`core/worktree.py` (`analyze_dependencies`) parses Python AST imports and JS/TS
relative imports across target files:
- Files with `fan_in >= fan_in_threshold` (default `2`) enter `shared_base` and
  run sequentially in Wave 0.
- Remaining files enter `parallel_leaves` and are assigned disjointly in
  `.parallel-lock.json`. Overlapping assignments fail fast with
  `LockOverlapError`.

## 2. Shared Message Board (SQLite WAL)

`core/board.py` opens `board.sqlite` in `PRAGMA journal_mode=WAL` mode for
concurrent append-only reads and writes:
- **Addressing**: `@all` (broadcast), `@<worker>` (direct), `@<group>` or
  `@group:<group>` (group broadcast).
- **Four Worker States**: `waiting`, `working`, `blocked`, `done`.
- **Stall Detection**: `detect_stalls(timeout_seconds)` flags workers in
  `working` or `blocked` state whose latest state update and latest sent board
  message are both older than `timeout_seconds`.

## 3. `@verifier` Two-Strike Circuit Breaker

- Independent `@verifier` reviews each worker's changes against locked tests
  and acceptance criteria.
- Record rejections with `python3 core/orchctl.py verifier-reject --reason "..."`.
- At `verifier_rejections == 2`, `core/ledger.py` trips the hard circuit
  breaker (`phase = "HALTED"`) and halts the swarm for human triage.

## 4. Worktree Cleanup Protection

`remove_worktree` checks `git status --porcelain` inside `.orch/worktrees/<id>`.
Uncommitted changes raise `DirtyWorktreeError` to prevent silent data loss.
