[English](README.md) | 简体中文

# `orch-suite` — 跨平台多智能体编排技能套件

基于**零第三方依赖 Python 3.8+ 确定性内核**、符合 `agentskills.io` 开放规范的可移植技能集，以及面向 **Antigravity、Claude Code、OpenAI Codex CLI、OpenCode 与 Hermes-Agent** 的薄适配层所构建的厂商中立多智能体编排套件。

## 三层架构

1. **可移植技能层（`skills/`）**：5 个可组合技能，严格遵循 `agentskills.io` 的 6 个可移植 YAML Frontmatter 字段（正文均控制在 500 行以内）。
2. **确定性共享内核层（`core/`）**：100% 仅使用 Python 3.8+ 标准库（零第三方运行时依赖），负责运行互斥锁、状态账本计数、硬熔断、AST/Diff 测试防篡改、SQLite WAL 共享消息板、Git Worktree 波次隔离、四门禁审计与四端 Hook 线协议适配。
3. **平台适配层（`adapters/` 及根目录 `plugin.json`/`hooks.json`）**：针对 Antigravity、Claude Code、Codex CLI、OpenCode 与 Hermes-Agent 的轻量原生映射。

## 五大技能矩阵

| 技能 | 定位 | 核心保障机制 |
| :--- | :--- | :--- |
| [`orch-route`](skills/orch-route/SKILL.md) | 双语意图路由器 | 将任务准确分流至 `direct`、`orch-loop`、`orch-boost`、`orch-swarm` 或 `orch-teamwork`（`core/router.py`）。 |
| [`orchestrator`](skills/orchestrator/SKILL.md)（内核模式 `orch-loop`） | 双角色规划执行闭环 | 只读 `PLANNING`、写作用域受限 `EXECUTING`、五类自动回弹触发器、`max_escalations = 3` 硬熔断。 |
| [`orch-boost`](skills/orch-boost/SKILL.md) | 纵向对抗攻坚流水线 | `DeepInvestigator` / `DeepCoder` 双轨、基线锁定、红队对抗轮次受 `max_challenge_rounds = 3` 熔断上限保护。 |
| [`orch-swarm`](skills/orch-swarm/SKILL.md) | 横向共享看板并行 | 非编码指挥官、静态导入 Wave 0/1 拆分、`.parallel-lock.json`、Git Worktree 隔离、SQLite WAL 看板、`@verifier`（`max_verifier_rejections = 2`）与 `@monitor`。 |
| [`orch-teamwork`](skills/orch-teamwork/SKILL.md) | 长周期里程碑审计交付 | 不可变 `scope_lock.json`、四道独立审计门禁、`development`/`demo`/`benchmark` 三档诚信模式、紧凑交棒轮换。 |

## 快速开始

### 安装部署

**Agent 内官方一键安装（推荐）：**
```text
# 在 Claude Code 对话框内直接执行
/plugin install orch-suite --marketplace Chris-Xie369/orch-suite

# 或使用 Antigravity CLI 安装
agy plugin install https://github.com/Chris-Xie369/orch-suite
```

**使用 `scripts/install.py` 本地安装：**
```bash
# 预演安装（不写入磁盘）
python3 scripts/install.py install --host claude-code --skills orch-loop,orch-boost --dry-run

# 按宿主全量安装到目标目录
python3 scripts/install.py install --host antigravity --all --dest /path/to/plugin-dir
python3 scripts/install.py install --host claude-code --all --dest /path/to/claude-plugin
python3 scripts/install.py install --host codex --all --dest /path/to/codex-orch
python3 scripts/install.py install --host opencode --all --dest /path/to/opencode-orch
python3 scripts/install.py install --host hermes --all --dest /path/to/hermes-orch
```

### 环境体检（`doctor`）

```bash
python3 scripts/install.py doctor
```

### 统一控制器（`core/orchctl.py`）

```bash
python3 core/orchctl.py route --prompt "排查工作线程池偶现死锁与竞态问题"
python3 core/orchctl.py init --mode orch-loop --lock-test tests/unit/test_target.py --allow-write src/target.py
python3 core/orchctl.py phase --to EXECUTING --reason "计划已确认"
python3 core/orchctl.py verify -- pytest tests/ -v
python3 core/orchctl.py close --status COMPLETED --reason "已验证通过"
```

## 验证与合规检查

```bash
pytest tests/unit/ tests/hooks/ tests/triggers/ tests/e2e/ -v
python3 scripts/validate_all.py
python3 scripts/install.py doctor
agy plugin validate --strict .
```
