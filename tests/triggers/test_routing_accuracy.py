"""Routing accuracy evaluation tests for core/router.py and orchctl.py route."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import List, Optional, Tuple

from core import router

REPO_ROOT = Path(__file__).resolve().parent.parent.parent

# (prompt, expected_target, expected_boost_track)
GOLDEN_CASES: List[Tuple[str, str, Optional[str]]] = [
    # direct (8)
    ("What is the difference between ThreadPoolExecutor and ProcessPoolExecutor?", "direct", None),
    ("Explain how core/ledger.py stores events.", "direct", None),
    ("Summarize the contents of README.md.", "direct", None),
    ("解释一下 orch-loop 的状态机有哪些阶段", "direct", None),
    ("Fix a typo in the CLI help string.", "direct", None),
    ("How does SQLite WAL mode improve concurrency?", "direct", None),
    ("帮我看看状态，或者总结一下 schemas/plan.schema.json 的字段", "direct", None),
    ("Rename one variable in scripts/validate_all.py", "direct", None),
    # orch-loop (8)
    ("Plan and implement a CSV export endpoint with unit tests.", "orch-loop", None),
    ("Perform a scoped refactor of the config loader and add unit tests.", "orch-loop", None),
    ("规划并实现一个新的用户导出功能并补齐单测", "orch-loop", None),
    ("Fix the pagination bug in list_users and verify with tests.", "orch-loop", None),
    ("单会话闭环实现日志脱敏中间件并验证测试通过", "orch-loop", None),
    ("Implement a new CLI flag for audit-tests and write unit tests.", "orch-loop", None),
    ("分步实现配额校验模块，先规划再修改并补齐单测", "orch-loop", None),
    ("Build a helper module with replan triggers and verified test coverage.", "orch-loop", None),
    # orch-boost DeepInvestigator (6)
    ("Debug this flaky test that only fails intermittently under load.", "orch-boost", "DeepInvestigator"),
    ("Investigate the race condition causing random deadlocks in the worker pool.", "orch-boost", "DeepInvestigator"),
    ("Find the root cause of the memory leak in the streaming parser.", "orch-boost", "DeepInvestigator"),
    ("深度排查偶现竞态与死锁问题，定位内存泄漏根因", "orch-boost", "DeepInvestigator"),
    ("Trace the heisenbug causing a latency spike on connection reset.", "orch-boost", "DeepInvestigator"),
    ("定位偶现的性能骤降疑难 bug，找出阻塞锁的根因", "orch-boost", "DeepInvestigator"),
    # orch-boost DeepCoder (6)
    ("Do a high-risk refactor of the locking engine with adversarial red-team checks.", "orch-boost", "DeepCoder"),
    ("Core engine rewrite requiring formal invariants and security hardening.", "orch-boost", "DeepCoder"),
    ("对核心调度引擎进行高难重构与对抗式边界击穿测试", "orch-boost", "DeepCoder"),
    ("Algorithm optimization for the graph scheduler with adversarial edge-case verification.", "orch-boost", "DeepCoder"),
    ("对权限校验模块进行安全加固与边界击穿对抗演练", "orch-boost", "DeepCoder"),
    ("Red-team the parser state machine to verify formal invariants under malformed input.", "orch-boost", "DeepCoder"),
    # orch-swarm (6)
    ("Fan-out this refactor in parallel across 12 modules using git worktrees and a shared board.", "orch-swarm", None),
    ("使用 worktree 隔离与共享看板对多个模块执行多文件并行改造", "orch-swarm", None),
    ("Coordinate multi-worker parallel updates across all service adapters.", "orch-swarm", None),
    ("Split the adapter updates into parallel workers with a shared message board.", "orch-swarm", None),
    ("将 8 个独立模块拆分成多个子任务并行开发并由看板汇总", "orch-swarm", None),
    ("Run concurrent workers across multiple packages using isolated worktrees.", "orch-swarm", None),
    # orch-teamwork (6)
    ("Deliver this multi-milestone platform migration across a multi-day roadmap with gate audits.", "orch-teamwork", None),
    ("先做范围访谈锁定规范，再按里程碑和四道门禁推进跨天迁移交付", "orch-teamwork", None),
    ("Run a long-horizon multi-milestone rewrite with scope interview and milestone handoffs.", "orch-teamwork", None),
    ("Execute a multi-day sprint delivery with milestone roadmap audits and strict gate handoffs.", "orch-teamwork", None),
    ("长周期跨阶段重构项目，需要范围访谈、跨天轮换与四门禁验收", "orch-teamwork", None),
    ("Full-project delivery across three milestones with scope interview and gate audits.", "orch-teamwork", None),
]


def test_routing_accuracy_meets_threshold() -> None:
    total = len(GOLDEN_CASES)
    correct = 0
    failures = []

    for prompt, expected_target, expected_track in GOLDEN_CASES:
        res = router.classify_intent(prompt)
        ok = res["target"] == expected_target and res["boost_track"] == expected_track
        if ok:
            correct += 1
        else:
            failures.append((prompt, expected_target, expected_track, res))

    accuracy = correct / float(total)
    assert accuracy >= 0.90, "Routing accuracy {0:.2%} < 90%; failures: {1}".format(
        accuracy, failures
    )
    assert correct == total, "Unexpected misclassifications: {0}".format(failures)


def test_orchctl_route_cli_output() -> None:
    proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "core" / "orchctl.py"),
            "route",
            "--prompt",
            "Investigate intermittent deadlock and race condition in queue",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    payload = json.loads(proc.stdout)
    assert payload["target"] == "orch-boost"
    assert payload["boost_track"] == "DeepInvestigator"
    assert payload["confidence"] >= 0.6


def test_equivalent_english_and_chinese_refactor_requests_follow_same_flow():
    from core.router import classify_intent

    english = "Refactor the user authentication module, extract the session logic and add tests"
    chinese = "帮我重构用户认证模块，把 session 逻辑拆出来并补充测试"
    assert classify_intent(english)["target"] == classify_intent(chinese)["target"] == "orch-loop"
