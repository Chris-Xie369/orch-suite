"""Unit tests for core/ledger.py and core/orchctl.py."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import stage_plan
from core import ledger

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def test_mode_mutex_lock_blocks_concurrent_modes(tmp_path: Path) -> None:
    run1 = ledger.init_run(str(tmp_path), "orch-loop", run_id="run-1")
    assert run1.load()["active_mode"] == "orch-loop"

    with pytest.raises(ledger.ModeConflictError):
        ledger.init_run(str(tmp_path), "orch-boost", run_id="run-2")

    with pytest.raises(ledger.ModeConflictError):
        run1.assert_mode("orch-swarm")

    stage_plan(run1)
    run1.transition_phase("EXECUTING", reason="approved")
    run1.transition_phase("REVIEWING", reason="ready")
    assert run1.verify([sys.executable, "-c", "print('verified')"], timeout=10)[0] == 0
    run1.close_run(status="COMPLETED", reason="done")
    run2 = ledger.init_run(str(tmp_path), "orch-boost", run_id="run-2")
    assert run2.load()["active_mode"] == "orch-boost"


def test_five_replan_triggers_and_hard_circuit_breaker(tmp_path: Path) -> None:
    run = ledger.init_run(str(tmp_path), "orch-loop", run_id="run-triggers")
    stage_plan(run)
    run.transition_phase("EXECUTING", reason="plan approved")

    # Trigger 1: scope_drift
    state1 = run.trigger_replan("scope_drift", "Needed edit outside allowed_write_paths")
    assert state1["phase"] == "REPLAN_REQUIRED"
    assert state1["counters"]["escalations"] == 1
    assert state1["circuit_breaker"]["tripped"] is False

    run.transition_phase("PLANNING", reason="replan")
    stage_plan(run)
    run.transition_phase("EXECUTING", reason="re-approved")

    # Trigger 2: decision_ambiguity
    state2 = run.trigger_replan("decision_ambiguity", "Conflicting CLI flag behavior")
    assert state2["phase"] == "REPLAN_REQUIRED"
    assert state2["counters"]["escalations"] == 2
    assert state2["circuit_breaker"]["tripped"] is False

    run.transition_phase("PLANNING", reason="replan 2")
    stage_plan(run)
    run.transition_phase("EXECUTING", reason="re-approved 2")

    # Trigger 3: integrity_violation -> hits max_escalations (3) -> HALTED
    state3 = run.trigger_replan("integrity_violation", "Locked test assertion weakened")
    assert state3["counters"]["escalations"] == 3
    assert state3["phase"] == "HALTED"
    assert state3["circuit_breaker"]["tripped"] is True
    assert state3["circuit_breaker"]["trigger"] == "integrity_violation"
    assert len(state3["escalation_history"]) == 3

    with pytest.raises(ledger.CircuitBreakerTrippedError):
        run.transition_phase("PLANNING", reason="illegal escape from HALTED")

    with pytest.raises(ledger.CircuitBreakerTrippedError):
        ledger.init_run(str(tmp_path), "orch-loop", run_id="run-new")


def test_consecutive_failures_auto_replan_and_reset(tmp_path: Path) -> None:
    run = ledger.init_run(str(tmp_path), "orch-loop", run_id="run-fail")
    stage_plan(run)
    run.transition_phase("EXECUTING", reason="start")

    s1 = run.record_tool_result(False, command="pytest", error="AssertionError")
    assert s1["counters"]["consecutive_failures"] == 1
    assert s1["phase"] == "EXECUTING"

    # Success resets consecutive failures
    s2 = run.record_tool_result(True, command="pytest")
    assert s2["counters"]["consecutive_failures"] == 0
    assert s2["counters"]["escalations"] == 0

    # Two consecutive failures trigger consecutive_failures replan automatically
    run.record_tool_result(False, command="pytest", error="err 1")
    s3 = run.record_tool_result(False, command="pytest", error="err 2")
    assert s3["phase"] == "REPLAN_REQUIRED"
    assert s3["counters"]["consecutive_failures"] == 0
    assert s3["counters"]["escalations"] == 1
    assert s3["escalation_history"][0]["trigger"] == "consecutive_failures"


def test_budget_or_stall_auto_replan(tmp_path: Path) -> None:
    run = ledger.init_run(
        str(tmp_path),
        "orch-loop",
        run_id="run-budget",
        limits={"max_steps_per_execution": 3},
    )
    stage_plan(run)
    run.transition_phase("EXECUTING", reason="start")
    run.record_step("edit_file", "step 1")
    s2 = run.record_step("edit_file", "step 2")
    assert s2["phase"] == "EXECUTING"

    s3 = run.record_step("edit_file", "step 3")
    assert s3["phase"] == "REPLAN_REQUIRED"
    assert s3["escalation_history"][0]["trigger"] == "budget_or_stall"


def test_challenge_and_verifier_circuit_breakers(tmp_path: Path) -> None:
    run_ch = ledger.init_run(str(tmp_path), "orch-boost", run_id="run-ch")
    run_ch.record_challenge_round("round 1")
    run_ch.record_challenge_round("round 2")
    halted_ch = run_ch.record_challenge_round("round 3")
    assert halted_ch["phase"] == "HALTED"
    assert halted_ch["circuit_breaker"]["trigger"] == "max_challenge_rounds"
    run_ch.close_run(status="HALTED", clear_active=True)

    run_ver = ledger.init_run(str(tmp_path), "orch-swarm", run_id="run-ver")
    run_ver.record_verifier_rejection("rejection 1")
    halted_ver = run_ver.record_verifier_rejection("rejection 2")
    assert halted_ver["phase"] == "HALTED"
    assert halted_ver["circuit_breaker"]["trigger"] == "max_verifier_rejections"


def test_invalid_transition_rejected(tmp_path: Path) -> None:
    run = ledger.init_run(str(tmp_path), "orch-loop", run_id="run-trans")
    with pytest.raises(ledger.InvalidTransitionError):
        run.transition_phase("COMPLETED", reason="skip planning and executing")


def test_orchctl_cli_lifecycle(tmp_path: Path) -> None:
    test_file = tmp_path / "test_sample.py"
    test_file.write_text("def test_ok():\n    assert 1 + 1 == 2\n", encoding="utf-8")

    def run_cli(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(REPO_ROOT / "core" / "orchctl.py"), "--workspace", str(tmp_path)]
            + list(args),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )

    res_init = run_cli("init", "--mode", "orch-loop", "--lock-test", "test_sample.py")
    assert res_init.returncode == 0
    assert json.loads(res_init.stdout)["phase"] == "PLANNING"

    stage_plan(ledger.load_active_run(str(tmp_path)))
    res_phase = run_cli("phase", "--to", "EXECUTING", "--reason", "approved")
    assert res_phase.returncode == 0
    assert json.loads(res_phase.stdout)["phase"] == "EXECUTING"

    res_verify = run_cli("verify", "--", sys.executable, "-c", "print('verified')")
    assert res_verify.returncode == 0
    ver_payload = json.loads(res_verify.stdout)
    assert ver_payload["ok"] is True
    assert ver_payload["evidence"]["exit_code"] == 0

    res_rev = run_cli("phase", "--to", "REVIEWING", "--reason", "ready")
    assert res_rev.returncode == 0

    res_close = run_cli("close", "--status", "COMPLETED", "--reason", "done")
    assert res_close.returncode == 0
    assert json.loads(res_close.stdout)["phase"] == "COMPLETED"
