English | [简体中文](README.zh-CN.md)

# `orch-suite` — Multi-Agent Orchestration Suite

A vendor-neutral, cross-platform multi-agent orchestration skill suite built on a **zero-dependency Python 3.8+ deterministic core**, portable `agentskills.io` skills, and thin host adapters for **Antigravity**, **Claude Code**, **OpenAI Codex CLI**, **OpenCode**, and **Hermes-Agent**.

## Architecture

1. **Portable Skill Layer (`skills/`)**: Five composable skills strictly conforming to the 6 portable `agentskills.io` YAML frontmatter fields (`<= 500` lines each).
2. **Deterministic Core (`core/`)**: Pure Python 3.8+ standard-library modules (zero third-party runtime dependencies) governing run mutex locks, ledger counters, hard circuit breakers, AST/diff test anti-tampering, SQLite WAL message boards, Git Worktree wave isolation, four-gate milestone auditing, and four-host hook wire protocols.
3. **Platform Adapters (`adapters/` & root `plugin.json`/`hooks.json`)**: Thin native mappings for Antigravity, Claude Code, Codex CLI, OpenCode, and Hermes-Agent.

## Skills

| Skill | Role | Core Guarantees |
| :--- | :--- | :--- |
| [`route`](skills/route/SKILL.md) | Bilingual intent router | Routes prompts to `direct`, `orch-loop`, `orch-boost`, `orch-swarm`, or `orch-teamwork` (`core/router.py`). |
| [`orchestrator`](skills/orchestrator/SKILL.md) | Dual-role planning & execution loop | Read-only `PLANNING`, scoped `EXECUTING`, 5 automatic replan triggers, `max_escalations = 3` circuit breaker. |
| [`boost`](skills/boost/SKILL.md) | Vertical adversarial pipeline | `DeepInvestigator` / `DeepCoder` tracks, baseline locks, red-team rounds capped at `max_challenge_rounds = 3`. |
| [`swarm`](skills/swarm/SKILL.md) | Horizontal shared-board parallelism | Non-coding commander, static import Wave 0/1 split, `.parallel-lock.json`, Git Worktrees, SQLite WAL board, `@verifier` (`max_verifier_rejections = 2`) & `@monitor`. |
| [`teamwork`](skills/teamwork/SKILL.md) | Long-horizon milestone delivery | Immutable `scope_lock.json`, four independent audit gates, `development`/`demo`/`benchmark` integrity tiers, compact handoffs. |

## Quickstart

### Install

**Official In-Agent Install (Recommended):**
```text
# Inside Claude Code
/plugin install orch-suite --marketplace Chris-Xie369/orch-suite

# Or via Antigravity CLI
agy plugin install https://github.com/Chris-Xie369/orch-suite
```

**Via `scripts/install.py`:**
```bash
# Preview installation without modifying disk
python3 scripts/install.py install --host claude-code --skills orchestrator,boost --dry-run

# Install full bundle for a target host
python3 scripts/install.py install --host antigravity --all --dest /path/to/plugin-dir
python3 scripts/install.py install --host claude-code --all --dest /path/to/claude-plugin
python3 scripts/install.py install --host codex --all --dest /path/to/codex-orch
python3 scripts/install.py install --host opencode --all --dest /path/to/opencode-orch
python3 scripts/install.py install --host hermes --all --dest /path/to/hermes-orch
```

### Health Check (`doctor`)

```bash
python3 scripts/install.py doctor
```

### CLI Controller (`core/orchctl.py`)

```bash
python3 core/orchctl.py route --prompt "Debug intermittent race condition in worker queue"
python3 core/orchctl.py config show
python3 core/orchctl.py config ui
python3 core/orchctl.py config set --scope global --planner <planner-model>:high --executor <executor-model>:medium
python3 core/orchctl.py init --mode orch-loop --lock-test tests/unit/test_target.py --allow-write src/target.py
python3 core/orchctl.py phase --to EXECUTING --reason "Plan approved"
python3 core/orchctl.py verify -- pytest tests/ -v
python3 core/orchctl.py close --status COMPLETED --reason "Verified"
```

In chat, `/orch-suite:orchestrator` also supports `config` inspection/updates (`config`, `config set ...`, `config reset`) using your active host's live discovered models and per-run overrides (e.g. `/orch-suite:orchestrator <planner-model>:high <executor-model>:low <task>`). Defaults are vendor-neutral (`planner: inherit/high`, `executor: inherit/medium`) with 3-tier precedence (`override > .orch/config.json > ~/.orch-suite/config.json > defaults`).

## Verification & Compliance

```bash
pytest tests/unit/ tests/hooks/ tests/triggers/ tests/e2e/ -v
python3 scripts/validate_all.py
python3 scripts/install.py doctor
agy plugin validate --strict .
```
