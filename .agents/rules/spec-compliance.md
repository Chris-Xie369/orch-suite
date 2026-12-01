# Specification Compliance Rules (`orch-suite`)

All contributions and generated artifacts in this repository MUST obey these non-negotiable constraints:

1. **Vendor-Neutral Naming**:
   - Plugin `name` and `displayName` in `plugin.json` and adapter manifests MUST NOT start with `Antigravity`, `Gemini`, `Claude`, or `Cursor` (case-insensitive).
2. **Portable `SKILL.md` Frontmatter**:
   - `skills/*/SKILL.md` YAML frontmatter MUST ONLY contain the 6 portable `agentskills.io` fields: `name`, `description`, `license`, `compatibility`, `metadata`, `allowed-tools`.
   - No host-specific private fields in `SKILL.md` frontmatter.
   - `SKILL.md` body MUST NOT exceed 500 lines.
3. **Zero Third-Party Dependencies in `core/` & `scripts/validate_all.py`**:
   - `core/*.py` and `scripts/validate_all.py` MUST use ONLY the Python 3.8+ standard library.
   - Keep full Python 3.8+ syntax compatibility (no `match`/`case`, no unguarded Python 3.10+ `X | Y` union type expressions at runtime; use `from __future__ import annotations` and `typing`).
4. **Adapter Guardrails**:
   - Claude Code subagent markdown files (`adapters/claude-code/agents/*.md`) MUST NOT include `hooks` or `permissionMode` in YAML frontmatter.
   - Antigravity hook responses from `core/guard.py --host antigravity` MUST NEVER output an empty JSON object `{}` on allow or any other event.
5. **Plugin Layout Compliance**:
   - Keep a single root `plugin.json` and place plugin rules under `rules/AGENTS.md` so `agy plugin validate --strict .` passes with 0 errors and 0 warnings.
