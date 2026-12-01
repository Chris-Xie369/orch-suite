# Hermes-Agent Adapter (`orch-suite`)

This directory adapts `orch-suite` for Hermes-Agent with fail-closed lifecycle hooks and stdio MCP bridge support.

## Files

- `hooks.json`: Maps `PreToolUse`, `PostToolUse`, `UserPromptSubmit`, and `Stop` to `core/guard.py --host hermes --fail-closed-exit` with `fail_closed: true`.
- `config.json`: Bridges Hermes delegation, `core/orchctl.py`, and `core/mcp_bridge.py`.
