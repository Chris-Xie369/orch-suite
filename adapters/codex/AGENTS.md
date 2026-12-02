# Codex CLI Orchestration Instructions (`orch-suite`)

When operating under `orch-suite` in Codex CLI:

1. Follow `skills/orchestrator/SKILL.md` for single-session read-only planning (`orch-planner` profile), scoped execution (`orch-executor` profile), automatic replan triggers, and evidence-gated review.
2. Manage `.orch/runs/<run-id>/state.json` exclusively through `python3 core/orchctl.py`.
3. Never weaken or skip `locked_tests`, and never claim completion without running `python3 core/orchctl.py verify -- <test-command>`.
4. If `core/orchctl.py` reports `phase == "HALTED"`, halt immediately and present the diagnostic output to the user.
