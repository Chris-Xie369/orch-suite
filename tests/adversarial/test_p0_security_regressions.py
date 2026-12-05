"""Adversarial regression tests for P0 (v0.2.5) security & contract hardening (F1-F12)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import stage_plan
from core import evidence, guard, ledger, worktree

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def _init_git(repo: Path) -> None:
    subprocess.run(["git", "init"], cwd=str(repo), check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    subprocess.run(["git", "config", "user.email", "adv@example.com"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.name", "Adversarial Runner"], cwd=str(repo), check=True)
    (repo / "src").mkdir(parents=True, exist_ok=True)
    (repo / "tests").mkdir(parents=True, exist_ok=True)
    (repo / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "src" / "b.py").write_text("y = 2\n", encoding="utf-8")
    (repo / "tests" / "test_a.py").write_text("def test_a():\n    assert 1 + 1 == 2\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=str(repo), check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(repo), check=True, stdout=subprocess.PIPE)


def _pre(host: str, cwd: Path, tool: str, args: dict, worker_id: str = "") -> tuple:
    if host == "antigravity":
        payload = {"cwd": str(cwd), "toolCall": {"id": "adv-1", "name": tool, "args": args}}
    else:
        payload = {"cwd": str(cwd), "tool_name": tool, "tool_input": args}
    if worker_id:
        payload["worker_id"] = worker_id
    return guard.process_hook_stdin(host, "PreToolUse", json.dumps(payload))


# ---------------------------------------------------------------------------
# F1: Guard must defer rather than auto-approving host permission prompts
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("host", ["antigravity", "claude-code", "codex", "hermes"])
def test_f1_idle_and_active_pretooluse_never_auto_allows(tmp_path: Path, host: str) -> None:
    tool = "run_command" if host == "antigravity" else "Bash"
    args = {"CommandLine": "rm -rf /"} if host == "antigravity" else {"command": "rm -rf /"}

    out_idle, dec_idle = _pre(host, tmp_path, tool, args)
    assert dec_idle.action == "defer"
    if host in ("claude-code", "codex"):
        assert out_idle == {}
    elif host == "antigravity":
        assert out_idle != {}
        assert out_idle["decision"] == "allow"
    elif host == "hermes":
        assert out_idle["action"] == "defer"

    run = ledger.init_run(str(tmp_path), "orch-loop", run_id="f1-run")
    stage_plan(run)
    run.transition_phase("EXECUTING", reason="go")
    read_tool = "read_file" if host == "antigravity" else "Read"
    out_exec, dec_exec = _pre(host, tmp_path, read_tool, {"Path": "src/a.py"})
    assert dec_exec.action == "defer"
    if host in ("claude-code", "codex"):
        assert out_exec == {}
    elif host == "antigravity":
        assert out_exec["decision"] == "allow"


# ---------------------------------------------------------------------------
# F2: Segmented orchctl exemption blocks chained / redirected / substituted cmds
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "cmd",
    [
        "python3 core/orchctl.py status; rm -rf src",
        "python3 core/orchctl.py status && touch src/evil.py",
        "python3 core/orchctl.py status || rm -rf src",
        "python3 core/orchctl.py status\nrm -rf src",
        "python3 core/orchctl.py status > src/a.py",
        "python3 core/orchctl.py status --workspace $(rm -rf src)",
        "python3 core/orchctl.py verify -- rm -rf src",
        "python3 core/orchctl.py verify -- sh -c 'rm -rf src'",
    ],
)
def test_f2_chained_or_redirected_orchctl_blocked_in_planning(tmp_path: Path, cmd: str) -> None:
    ledger.init_run(str(tmp_path), "orch-loop", run_id="f2-run")
    _, dec = _pre("antigravity", tmp_path, "run_command", {"CommandLine": cmd})
    assert dec.allowed is False
    assert dec.action == "deny"


@pytest.mark.parametrize(
    "cmd",
    [
        "python3 core/orchctl.py status",
        "python3 core/orchctl.py phase --to EXECUTING --reason 'ok'",
        "python3 core/orchctl.py status && python3 core/orchctl.py audit-tests",
        "python3 core/orchctl.py verify -- pytest tests/ -v",
    ],
)
def test_f2_pure_orchctl_commands_still_permitted_in_planning(tmp_path: Path, cmd: str) -> None:
    ledger.init_run(str(tmp_path), "orch-loop", run_id="f2-ok")
    _, dec = _pre("antigravity", tmp_path, "run_command", {"CommandLine": cmd})
    assert dec.allowed is True
    assert dec.action == "defer"


# ---------------------------------------------------------------------------
# F3: .orch/ core-owned files cannot be mutated directly; artifacts/ is allowed
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("phase", ["PLANNING", "EXECUTING"])
def test_f3_core_owned_orch_paths_blocked_and_artifacts_allowed(tmp_path: Path, phase: str) -> None:
    run = ledger.init_run(
        str(tmp_path),
        "orch-loop",
        run_id="f3-run",
        allowed_write_paths=["src/a.py"],
    )
    if phase == "EXECUTING":
        stage_plan(run)
        run.transition_phase("EXECUTING", reason="go")

    blocked_targets = [
        str(run.state_path),
        str(run.events_path),
        str(run.run_dir / "evidence.jsonl"),
        str(run.run_dir / "baselines" / "manifest.json"),
        str(run.active_path),
    ]
    for target in blocked_targets:
        _, dec = _pre("antigravity", tmp_path, "write_file", {"Path": target, "Content": "{}"})
        assert dec.allowed is False, target

    _, dec_shell = _pre(
        "antigravity",
        tmp_path,
        "run_command",
        {"CommandLine": "echo '{}' > .orch/active_run.json"},
    )
    assert dec_shell.allowed is False

    artifact_path = str(run.run_dir / "artifacts" / "plan.json")
    _, dec_art = _pre("antigravity", tmp_path, "write_file", {"Path": artifact_path, "Content": "{}"})
    assert dec_art.allowed is True
    assert dec_art.action == "defer"


# ---------------------------------------------------------------------------
# F4: close_run preconditions and human-only unhalt
# ---------------------------------------------------------------------------

def test_f4_close_completed_enforces_state_machine_and_human_only_unhalt(tmp_path: Path) -> None:
    run = ledger.init_run(str(tmp_path), "orch-loop", run_id="f4-run")

    # Cannot close COMPLETED directly from PLANNING
    with pytest.raises(ledger.InvalidTransitionError):
        run.close_run(status="COMPLETED", reason="skip")

    # Trip HALTED
    stage_plan(run)
    run.transition_phase("EXECUTING", reason="go")
    run.trigger_replan("scope_drift", "e1")
    run.transition_phase("PLANNING", reason="p1")
    stage_plan(run)
    run.transition_phase("EXECUTING", reason="go2")
    run.trigger_replan("scope_drift", "e2")
    run.transition_phase("PLANNING", reason="p2")
    stage_plan(run)
    run.transition_phase("EXECUTING", reason="go3")
    halted = run.trigger_replan("scope_drift", "e3")
    assert halted["phase"] == "HALTED"

    # Cannot close HALTED run as COMPLETED
    with pytest.raises(ledger.CircuitBreakerTrippedError):
        run.close_run(status="COMPLETED", reason="bypass")

    # Guard blocks agent from executing unhalt or close while HALTED (even wrapped in sh -c)
    for blocked_cmd in (
        "python3 core/orchctl.py unhalt --run-id f4-run --confirm f4-run",
        "sh -c 'python3 core/orchctl.py unhalt --run-id f4-run --confirm f4-run'",
        "python3 core/orchctl.py close --status COMPLETED --reason bypass",
    ):
        _, dec = _pre("antigravity", tmp_path, "run_command", {"CommandLine": blocked_cmd})
        assert dec.allowed is False, blocked_cmd

    # Wrong confirm ID fails
    with pytest.raises(ledger.LedgerError):
        run.unhalt(confirm_run_id="wrong-id", note="human")

    # Direct human CLI unhalt succeeds, resets counters, preserves escalation_history
    proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "core" / "orchctl.py"),
            "--workspace",
            str(tmp_path),
            "unhalt",
            "--run-id",
            "f4-run",
            "--confirm",
            "f4-run",
            "--note",
            "reviewed in human terminal",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    recovered = json.loads(proc.stdout)
    assert recovered["phase"] == "PLANNING"
    assert recovered["circuit_breaker"]["tripped"] is False
    assert recovered["counters"]["escalations"] == 0
    assert len(recovered["escalation_history"]) == 3

    # Even in PLANNING after recovery, agent still cannot call unhalt
    _, dec_unhalt_plan = _pre(
        "antigravity",
        tmp_path,
        "run_command",
        {"CommandLine": "python3 core/orchctl.py unhalt --run-id f4-run --confirm f4-run"},
    )
    assert dec_unhalt_plan.allowed is False


# ---------------------------------------------------------------------------
# F5: Guard works inside swarm worktrees, infers worker ID, isolates lock
# ---------------------------------------------------------------------------

def test_f5_worktree_cwd_enforces_guard_and_infers_worker(tmp_path: Path) -> None:
    _init_git(tmp_path)
    run = ledger.init_run(
        str(tmp_path),
        "orch-swarm",
        run_id="f5-run",
        integrity_mode="benchmark",
        locked_tests=["tests/test_a.py"],
    )
    evidence.capture_baselines(tmp_path, run.run_dir, ["tests/test_a.py"])
    assert (tmp_path / ".orch" / ".gitignore").read_text(encoding="utf-8") == "*\n"

    # Lock stored in run_dir/parallel-lock.json
    lock_path = run.run_dir / "parallel-lock.json"
    worktree.write_parallel_lock(
        tmp_path,
        {"worker-a": ["src/a.py"], "worker-b": ["src/b.py"]},
        lock_path=lock_path,
    )
    assert lock_path.is_file()
    assert not (tmp_path / ".parallel-lock.json").exists()

    wt_a = worktree.create_worktree(tmp_path, "worker-a")
    wt_b = worktree.create_worktree(tmp_path, "worker-b")
    run.register_worktree("worker-a", wt_a["path"])
    run.register_worktree("worker-b", wt_b["path"])
    run.update_scope(allowed_write_paths=["src/a.py", "src/b.py"])
    stage_plan(run)
    run.transition_phase("EXECUTING", reason="wave 1")

    wt_a_path = Path(wt_a["path"])
    wt_a_sub = wt_a_path / "src"

    # From worktree root & subdir, find_workspace_orch_root resolves main repo
    assert ledger.find_workspace_orch_root(str(wt_a_path)) == tmp_path.resolve()
    assert ledger.find_workspace_orch_root(str(wt_a_sub)) == tmp_path.resolve()

    # Without ORCH_WORKER_ID: worker-a can edit src/a.py in its worktree
    _, dec_own = _pre("antigravity", wt_a_path, "edit_file", {"Path": "src/a.py"})
    assert dec_own.allowed is True
    assert dec_own.action == "defer"

    # Without ORCH_WORKER_ID: worker-a is blocked from editing src/b.py
    _, dec_other = _pre("antigravity", wt_a_path, "edit_file", {"Path": "src/b.py"})
    assert dec_other.allowed is False

    # Benchmark locked test blocked inside worktree
    _, dec_test = _pre("antigravity", wt_a_path, "edit_file", {"Path": "tests/test_a.py"})
    assert dec_test.allowed is False

    # Cross-worktree write from worker-a into worker-b blocked
    _, dec_cross = _pre(
        "antigravity",
        wt_a_path,
        "edit_file",
        {"Path": str(Path(wt_b["path"]) / "src" / "b.py")},
    )
    assert dec_cross.allowed is False


# ---------------------------------------------------------------------------
# F12: HALTED allows user prompts across all 4 hosts with diagnostic guidance
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("host", ["antigravity", "claude-code", "codex", "hermes"])
def test_f12_halted_allows_user_prompt_with_diagnostics(tmp_path: Path, host: str) -> None:
    run = ledger.init_run(str(tmp_path), "orch-loop", run_id="f12-run")
    stage_plan(run)
    run.transition_phase("EXECUTING", reason="go")
    run.trigger_replan("decision_ambiguity", "q1")
    run.transition_phase("PLANNING", reason="p1")
    stage_plan(run)
    run.transition_phase("EXECUTING", reason="go2")
    run.trigger_replan("decision_ambiguity", "q2")
    run.transition_phase("PLANNING", reason="p2")
    stage_plan(run)
    run.transition_phase("EXECUTING", reason="go3")
    run.trigger_replan("decision_ambiguity", "q3")

    raw_event = "PreInvocation" if host == "antigravity" else "UserPromptSubmit"
    payload = {"cwd": str(tmp_path), "prompt": "what happened?"}
    if host == "antigravity":
        payload = {"cwd": str(tmp_path), "lastUserInput": "what happened?"}

    out, dec = guard.process_hook_stdin(host, raw_event, json.dumps(payload))
    assert dec.allowed is True
    assert "HALTED" in (dec.injected_context or "")
    assert "unhalt" in (dec.injected_context or "")
    if host == "antigravity":
        assert out["terminationBehavior"] == ""
    elif host == "claude-code":
        assert out["continue"] is True
    elif host == "codex":
        assert out["continue"] is True
    elif host == "hermes":
        assert out["action"] == "allow"


# ---------------------------------------------------------------------------
# Tracked P1 items (WP0.7): expected to fail until v0.3.0
# ---------------------------------------------------------------------------

def test_f6_shell_write_outside_allowed_scope_detected(tmp_path: Path) -> None:
    run = ledger.init_run(str(tmp_path), "orch-loop", allowed_write_paths=["src/a.py"])
    stage_plan(run)
    run.transition_phase("EXECUTING", reason="go")
    args = [sys.executable, "-c", "from pathlib import Path; Path('other.py').write_text('changed')"]
    import shlex
    payload = json.dumps({
        "cwd": str(tmp_path),
        "toolCall": {"id": "effect1", "name": "run_command", "args": {"CommandLine": shlex.join(args)}},
    })
    assert guard.process_hook_stdin("antigravity", "PreToolUse", payload)[1].allowed
    subprocess.run(args, cwd=tmp_path, check=True)
    _, post = guard.process_hook_stdin("antigravity", "PostToolUse", payload)
    assert post.replan_trigger == "scope_drift"
    assert run.load()["phase"] == "REPLAN_REQUIRED"


def test_f7_trivial_verify_does_not_satisfy_stop_gate(tmp_path: Path) -> None:
    run = ledger.init_run(str(tmp_path), "orch-loop")
    stage_plan(run)
    run.transition_phase("EXECUTING", reason="go")
    run.transition_phase("REVIEWING", reason="done")
    assert run.verify([sys.executable, "-c", "pass"], timeout=10, adhoc=True)[0] == 0
    _, dec = guard.process_hook_stdin("antigravity", "Stop", json.dumps({"cwd": str(tmp_path)}))
    assert dec.allowed is False


def test_f8_executing_requires_valid_recorded_plan(tmp_path: Path) -> None:
    run = ledger.init_run(str(tmp_path), "orch-loop")
    with pytest.raises(ledger.LedgerError):
        run.transition_phase("EXECUTING", reason="no plan")


def test_f9_readonly_calls_do_not_exhaust_execution_budget(tmp_path: Path) -> None:
    run = ledger.init_run(str(tmp_path), "orch-loop")
    stage_plan(run)
    run.transition_phase("EXECUTING", reason="go")
    for _ in range(15):
        guard.process_hook_stdin(
            "antigravity",
            "PostToolUse",
            json.dumps({"cwd": str(tmp_path), "toolCall": {"name": "view_file", "args": {"Path": "x"}}}),
        )
    assert run.load()["phase"] == "EXECUTING"


def test_f10_grep_nomatch_does_not_trigger_consecutive_failures(tmp_path: Path) -> None:
    run = ledger.init_run(str(tmp_path), "orch-loop")
    for _ in range(2):
        guard.process_hook_stdin(
            "antigravity",
            "PostToolUse",
            json.dumps(
                {
                    "cwd": str(tmp_path),
                    "toolCall": {"name": "run_command", "args": {"CommandLine": "grep foo x"}},
                    "error": "exit status 1",
                }
            ),
        )
    assert run.load()["phase"] == "PLANNING"


def test_f11_grep_arrow_allowed_in_planning(tmp_path: Path) -> None:
    ledger.init_run(str(tmp_path), "orch-loop")
    _, dec = _pre("antigravity", tmp_path, "run_command", {"CommandLine": "grep -rn '->' src"})
    assert dec.allowed is True
