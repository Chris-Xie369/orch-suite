English | [简体中文](CHANGELOG.zh-CN.md)

# Changelog

All notable changes to `orch-suite` are documented in this file.

## [0.1.0] - 2026-12-01

### Added
- **Monorepo & Contracts**: Root `plugin.json`, `hooks.json`, `rules/AGENTS.md`, `.agents/rules/spec-compliance.md`, `assets/logo.svg`, `pyproject.toml`, and JSON Schemas (`ledger.schema.json`, `plan.schema.json`, `handoff.schema.json`).
- **Zero-Dependency Core (`core/`, Python 3.8+ stdlib)**:
  - `ledger.py`: Atomic run ledger, `active_mode` mutex lock, 5 replan triggers, and hard circuit breakers (`max_escalations=3`, `max_challenge_rounds=3`, `max_verifier_rejections=2`).
  - `evidence.py`: Subprocess SHA-256 verification evidence recorder plus Git diff, Python AST, and snapshot anti-tampering across `development`, `demo`, and `benchmark` modes.
  - `guard.py`: Unified lifecycle hook policy engine and four-host wire adapter (`antigravity`, `claude-code`, `codex`, `hermes`).
  - `router.py`: Deterministic bilingual EN/ZH intent classifier.
  - `worktree.py`, `board.py`, `teamwork.py`, `mcp_bridge.py`, and `orchctl.py`: Static wave analyzer, `.parallel-lock.json`, protected Git Worktrees, SQLite WAL message board, four-gate milestone rotation, and stdio MCP bridge.
- **Five Portable Skills (`skills/`)**: `orch-route`, `orch-loop`, `orch-boost`, `orch-swarm`, and `orch-teamwork` with focused `references/`.
- **Four Platform Adapters (`adapters/`)**: `claude-code`, `codex`, `opencode`, and `hermes`.
- **Tooling & Tests**: `scripts/validate_all.py`, `scripts/install.py` (`install` + `doctor`), unit/hook/trigger/headless E2E suites (87 tests), and GitHub Actions CI.
