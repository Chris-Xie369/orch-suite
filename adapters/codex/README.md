# OpenAI Codex CLI Adapter (`orch-suite`)

This directory provides Codex CLI profile templates, hook mappings, and workspace instructions backed by `core/guard.py --host codex`.

## Contents

- `config.toml`: Defines `orch-planner` (`read-only`, high reasoning) and `orch-executor` (`workspace-write`, medium reasoning) profiles.
- `hooks.json`: Maps `PreToolUse`, `PostToolUse`, `UserPromptSubmit`, and `Stop` to `core/guard.py --host codex`.
- `AGENTS.md`: Workspace instruction bridge referencing `skills/orchestrator/SKILL.md` and `core/orchctl.py`.
