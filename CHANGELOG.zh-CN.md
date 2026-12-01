[English](CHANGELOG.md) | 简体中文

# 更新日志（Changelog）

本文件记录 `orch-suite` 的所有重要变更。

## [0.1.0] - 2026-12-01

### 新增
- **Monorepo 骨架与契约**：根目录 `plugin.json`、`hooks.json`、`rules/AGENTS.md`、`.agents/rules/spec-compliance.md`、`assets/logo.svg`、`pyproject.toml`，以及 JSON Schema 契约（`ledger.schema.json`、`plan.schema.json`、`handoff.schema.json`）。
- **零依赖确定性内核（`core/`，Python 3.8+ 纯标准库）**：
  - `ledger.py`：原子化运行账本、`active_mode` 四模式互斥锁、五类自动回弹触发器与硬熔断（`max_escalations=3`、`max_challenge_rounds=3`、`max_verifier_rejections=2`）。
  - `evidence.py`：真实命令验证取证留痕（`evidence.jsonl` SHA-256 摘要），以及基于 Git diff、Python AST 与基线快照的锁定测试防篡改审计（支持 `development`、`demo`、`benchmark` 三档诚信模式）。
  - `guard.py`：统一生命周期门控引擎与四宿主 Hook 线协议适配器（`antigravity`、`claude-code`、`codex`、`hermes`）。
  - `router.py`：确定性中英双语意图路由器。
  - `worktree.py`、`board.py`、`teamwork.py`、`mcp_bridge.py` 与 `orchctl.py`：静态导入波次分析、`.parallel-lock.json` 写范围锁、受保护 Git Worktree 生命周期、SQLite WAL 共享消息板、四门禁里程碑轮换与 stdio MCP 桥接服务。
- **五大可移植技能（`skills/`）**：`orch-route`、`orch-loop`、`orch-boost`、`orch-swarm` 与 `orch-teamwork` 及其参考文档 `references/`。
- **四大平台适配层（`adapters/`）**：`claude-code`、`codex`、`opencode` 与 `hermes`。
- **工具链与测试**：`scripts/validate_all.py`、`scripts/install.py`（`install` + `doctor`）、87 项单元/Hook/触发/无头 E2E 回归测试，以及 GitHub Actions 多版本 Python CI 工作流。
