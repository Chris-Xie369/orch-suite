"""Headless subprocess end-to-end tests across all four orchestration modes & installer."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def _run_orchctl(workspace: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(REPO_ROOT / "core" / "orchctl.py"), "--workspace", str(workspace)]
        + list(args),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )


def _run_guard(host: str, event: str, payload: Dict[str, Any]) -> subprocess.CompletedProcess:
    return subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "core" / "guard.py"),
            "--host",
            host,
            "--event",
            event,
        ],
        input=json.dumps(payload),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )


def _init_git(repo: Path, files: Dict[str, str]) -> None:
    subprocess.run(["git", "init"], cwd=str(repo), check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    subprocess.run(["git", "config", "user.email", "e2e@example.com"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.name", "E2E Runner"], cwd=str(repo), check=True)
    for rel, content in files.items():
        fpath = repo / rel
        fpath.parent.mkdir(parents=True, exist_ok=True)
        fpath.write_text(content, encoding="utf-8")
        subprocess.run(["git", "add", rel], cwd=str(repo), check=True)
    subprocess.run(["git", "commit", "-m", "initial"], cwd=str(repo), check=True, stdout=subprocess.PIPE)


def test_e2e_orch_loop_full_lifecycle(tmp_path: Path) -> None:
    _init_git(
        tmp_path,
        {
            "src/calc.py": "def add(a, b):\n    return a - b\n",
            "tests/test_calc.py": "from src.calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n",
        },
    )

    # 1. Route intent
    route_res = _run_orchctl(
        tmp_path, "route", "--prompt", "Plan and implement fix for add() bug with unit tests"
    )
    assert route_res.returncode == 0
    assert json.loads(route_res.stdout)["target"] == "orch-loop"

    # 2. Initialize orch-loop run with locked test & write scope
    init_res = _run_orchctl(
        tmp_path,
        "init",
        "--mode",
        "orch-loop",
        "--lock-test",
        "tests/test_calc.py",
        "--allow-write",
        "src/calc.py",
    )
    assert init_res.returncode == 0

    # 3. PreToolUse blocks mutation while in PLANNING
    g_plan = _run_guard(
        "antigravity",
        "PreToolUse",
        {
            "cwd": str(tmp_path),
            "toolCall": {"id": "1", "name": "write_file", "args": {"Path": "src/calc.py"}},
        },
    )
    assert json.loads(g_plan.stdout)["decision"] == "deny"

    # 4. Transition to EXECUTING and apply fix
    assert _run_orchctl(tmp_path, "phase", "--to", "EXECUTING", "--reason", "plan approved").returncode == 0
    (tmp_path / "src" / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")

    # 5. Stop is blocked before verification evidence is recorded
    g_stop_fail = _run_guard("antigravity", "Stop", {"cwd": str(tmp_path), "terminationReason": "NO_TOOL_CALL"})
    assert json.loads(g_stop_fail.stdout)["decision"] == "continue"

    # 6. Verify with real python test execution -> passes
    ver_res = _run_orchctl(
        tmp_path,
        "verify",
        "--",
        sys.executable,
        "-c",
        "from src.calc import add; assert add(2, 3) == 5; print('PASS')",
    )
    assert ver_res.returncode == 0
    assert json.loads(ver_res.stdout)["ok"] is True

    # 7. Transition to REVIEWING, Stop allowed, close COMPLETED
    assert _run_orchctl(tmp_path, "phase", "--to", "REVIEWING", "--reason", "verified").returncode == 0
    g_stop_ok = _run_guard("antigravity", "Stop", {"cwd": str(tmp_path), "terminationReason": "NO_TOOL_CALL"})
    assert json.loads(g_stop_ok.stdout)["decision"] == "allow"
    assert _run_orchctl(tmp_path, "close", "--status", "COMPLETED", "--reason", "done").returncode == 0


def test_e2e_orch_boost_tamper_and_circuit_breaker(tmp_path: Path) -> None:
    _init_git(
        tmp_path,
        {
            "tests/test_inv.py": "def test_invariant():\n    assert 10 == 10\n",
        },
    )
    assert (
        _run_orchctl(
            tmp_path,
            "init",
            "--mode",
            "orch-boost",
            "--lock-test",
            "tests/test_inv.py",
        ).returncode
        == 0
    )
    assert _run_orchctl(tmp_path, "phase", "--to", "EXECUTING", "--reason", "baseline locked").returncode == 0

    # Tamper locked test -> PostToolUse blocks and triggers integrity_violation
    (tmp_path / "tests" / "test_inv.py").write_text("def test_invariant():\n    pass\n", encoding="utf-8")
    g_post = _run_guard(
        "hermes",
        "PostToolUse",
        {"cwd": str(tmp_path), "tool_name": "Edit"},
    )
    post_out = json.loads(g_post.stdout)
    assert post_out["action"] == "replan"
    assert post_out["replan_trigger"] == "integrity_violation"

    # Restore test, re-enter EXECUTING, and hit max_challenge_rounds=3 -> HALTED
    (tmp_path / "tests" / "test_inv.py").write_text("def test_invariant():\n    assert 10 == 10\n", encoding="utf-8")
    assert _run_orchctl(tmp_path, "phase", "--to", "PLANNING", "--reason", "fix test").returncode == 0
    assert _run_orchctl(tmp_path, "phase", "--to", "EXECUTING", "--reason", "retry").returncode == 0
    assert _run_orchctl(tmp_path, "challenge", "--reason", "round 1").returncode == 0
    assert _run_orchctl(tmp_path, "challenge", "--reason", "round 2").returncode == 0
    c3 = _run_orchctl(tmp_path, "challenge", "--reason", "round 3")
    assert c3.returncode == 2
    assert json.loads(c3.stdout)["phase"] == "HALTED"

    # HALTED blocks Claude Code PreToolUse fail-closed
    g_halted = _run_guard(
        "claude-code",
        "PreToolUse",
        {"cwd": str(tmp_path), "tool_name": "Edit", "tool_input": {"file_path": "src/a.py"}},
    )
    assert json.loads(g_halted.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_e2e_orch_swarm_wave_lock_board_and_worktree(tmp_path: Path) -> None:
    _init_git(
        tmp_path,
        {
            "pkg/__init__.py": "",
            "pkg/base.py": "BASE = 1\n",
            "pkg/leaf_a.py": "from pkg.base import BASE\n",
            "pkg/leaf_b.py": "from pkg.base import BASE\n",
        },
    )
    assert _run_orchctl(tmp_path, "init", "--mode", "orch-swarm").returncode == 0

    analyze_res = _run_orchctl(
        tmp_path,
        "worktree",
        "--action",
        "analyze",
        "--files",
        "pkg/base.py",
        "pkg/leaf_a.py",
        "pkg/leaf_b.py",
    )
    assert analyze_res.returncode == 0
    assert json.loads(analyze_res.stdout)["shared_base"] == ["pkg/base.py"]

    lock_res = _run_orchctl(
        tmp_path,
        "worktree",
        "--action",
        "lock",
        "--assignments-json",
        json.dumps({"worker-a": ["pkg/leaf_a.py"], "worker-b": ["pkg/leaf_b.py"]}),
        "--shared-base",
        "pkg/base.py",
    )
    assert lock_res.returncode == 0

    wt_res = _run_orchctl(tmp_path, "worktree", "--action", "create", "--worker", "worker-a")
    assert wt_res.returncode == 0
    wt_path = Path(json.loads(wt_res.stdout)["path"])

    assert _run_orchctl(tmp_path, "phase", "--to", "EXECUTING", "--reason", "wave 1").returncode == 0
    assert _run_orchctl(tmp_path, "board", "--action", "register", "--name", "worker-a", "--state", "working").returncode == 0
    assert _run_orchctl(tmp_path, "board", "--action", "post", "--sender", "worker-a", "--body", "@verifier ready").returncode == 0

    read_res = _run_orchctl(tmp_path, "board", "--action", "read", "--recipient", "verifier")
    assert len(json.loads(read_res.stdout)["messages"]) == 1

    # Dirty worktree removal is blocked without --force, succeeds with --force
    (wt_path / "dirty.txt").write_text("wip\n", encoding="utf-8")
    assert _run_orchctl(tmp_path, "worktree", "--action", "remove", "--worker", "worker-a").returncode == 1
    assert _run_orchctl(tmp_path, "worktree", "--action", "remove", "--worker", "worker-a", "--force").returncode == 0


def test_e2e_orch_teamwork_scope_four_gates_and_rotation(tmp_path: Path) -> None:
    _init_git(
        tmp_path,
        {
            "src/mod.py": "def ok():\n    return True\n",
            "tests/test_mod.py": "from src.mod import ok\n\ndef test_ok():\n    assert ok() is True\n",
        },
    )
    assert (
        _run_orchctl(
            tmp_path,
            "init",
            "--mode",
            "orch-teamwork",
            "--integrity",
            "benchmark",
            "--lock-test",
            "tests/test_mod.py",
        ).returncode
        == 0
    )
    scope_json = json.dumps(
        {
            "goal": "Benchmark-audited delivery",
            "milestones": ["M1", "M2"],
            "in_scope": ["src/mod.py"],
            "out_of_scope": ["docs/"],
        }
    )
    assert _run_orchctl(tmp_path, "teamwork", "--action", "lock-scope", "--scope-json", scope_json).returncode == 0
    assert _run_orchctl(tmp_path, "phase", "--to", "EXECUTING", "--reason", "start M1").returncode == 0

    # Benchmark mode blocks modifying locked test via PreToolUse
    g_bench = _run_guard(
        "codex",
        "PreToolUse",
        {"cwd": str(tmp_path), "tool_name": "write_file", "tool_input": {"path": "tests/test_mod.py"}},
    )
    assert json.loads(g_bench.stdout)["decision"] == "block"

    assert _run_orchctl(tmp_path, "phase", "--to", "REVIEWING", "--reason", "audit M1").returncode == 0
    assert (
        _run_orchctl(
            tmp_path,
            "verify",
            "--",
            sys.executable,
            "-c",
            "from src.mod import ok; assert ok() is True",
        ).returncode
        == 0
    )

    for gate in ("spec_conformance", "test_integrity", "security_and_regressions", "handoff_completeness"):
        assert (
            _run_orchctl(
                tmp_path,
                "teamwork",
                "--action",
                "gate",
                "--milestone",
                "M1",
                "--gate",
                gate,
                "--passed",
                "--reviewer",
                "auditor",
            ).returncode
            == 0
        )

    rot = _run_orchctl(tmp_path, "teamwork", "--action", "rotate", "--milestone", "M1", "--summary", "M1 complete")
    assert rot.returncode == 0
    assert json.loads(rot.stdout)["current_milestone"] == "M2"
    assert _run_orchctl(tmp_path, "close", "--status", "COMPLETED", "--reason", "done").returncode == 0


def test_e2e_installer_full_antigravity_and_doctor(tmp_path: Path) -> None:
    dest = tmp_path / "full-plugin"
    inst = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "install.py"),
            "install",
            "--host",
            "antigravity",
            "--all",
            "--dest",
            str(dest),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    assert inst.returncode == 0
    summary = json.loads(inst.stdout)
    assert len(summary["skills"]) == 5
    assert "orchestrator" in summary["skills"]
    for expected in (
        "plugin.json",
        "hooks.json",
        "rules/AGENTS.md",
        "assets/logo.svg",
        "core/guard.py",
    ):
        assert (dest / expected).is_file()

    if shutil.which("agy"):
        agy = subprocess.run(
            ["agy", "plugin", "validate", "--strict", str(dest)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        assert agy.returncode == 0, agy.stdout + "\n" + agy.stderr

    doc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "install.py"), "doctor", "--json"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    assert doc.returncode == 0
    assert json.loads(doc.stdout)["ok"] is True
