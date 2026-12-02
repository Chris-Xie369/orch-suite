---
name: orchestrator
description: >-
  Alias for orch-loop: single-session, dual-role planning and execution loop
  with read-only PLANNING, scoped EXECUTING, five automatic replan triggers,
  hard circuit breakers, and evidence-gated review delivery.
license: MIT
compatibility: Cross-platform (Agent Skills 1.0, Claude Code, Codex CLI, OpenCode, Hermes-Agent, Antigravity)
metadata:
  version: "0.1.0"
  alias_of: orch-loop
  schema_version: "1.0.0"
allowed-tools: Bash Read Grep Glob Edit Write
---

# `orchestrator` (Alias of `orch-loop`)

`orchestrator` is the unified entry alias for **`orch-loop`** (matching the
Antigravity Orchestrator dual-model workflow).

Follow the exact procedure in `skills/orch-loop/SKILL.md` and
`skills/orch-loop/references/replan-triggers.md`:

1. Initialize the ledger with `--mode orch-loop`:
   ```bash
   python3 core/orchctl.py init --mode orch-loop --integrity development --lock-test <test_file> --allow-write <src_file>
   ```
2. Stay strictly read-only in `PLANNING`, transition via `python3 core/orchctl.py phase --to EXECUTING`, escalate on any of the 5 replan triggers (`max_escalations = 3`), and verify via `python3 core/orchctl.py verify -- <test_cmd>` before closing.
