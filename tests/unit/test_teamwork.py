"""Unit and CLI tests for core/teamwork.py (scope lock, four gates, milestone rotation)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import stage_plan
from core import ledger, teamwork

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def test_scope_lock_immutable_and_four_gates_required_for_rotation(tmp_path: Path) -> None:
    run_dir = tmp_path / ".orch" / "runs" / "tw-1"
    run_dir.mkdir(parents=True)

    spec = {
        "goal": "Deliver core auth rewrite",
        "milestones": ["M1", "M2"],
        "in_scope": ["core/auth.py"],
        "out_of_scope": ["ui/"],
    }
    locked = teamwork.lock_scope(run_dir, spec)
    assert len(locked["scope_sha256"]) == 64

    with pytest.raises(teamwork.ScopeLockedError):
        teamwork.lock_scope(run_dir, spec)

    # Missing gates blocks rotation
    with pytest.raises(teamwork.GateAuditError):
        teamwork.rotate_milestone(
            run_dir,
            run_id="tw-1",
            milestone_id="M1",
            summary="M1 done",
            completed_steps=["M1"],
            remaining_steps=["M2"],
            modified_files=["core/auth.py"],
        )

    # One failed gate still blocks rotation
    for gate in teamwork.FOUR_GATES[:3]:
        teamwork.record_gate_verdict(run_dir, "M1", gate, True, reviewer="auditor")
    teamwork.record_gate_verdict(run_dir, "M1", "handoff_completeness", False, reviewer="auditor")

    report_fail = teamwork.check_milestone_gates(run_dir, "M1")
    assert report_fail["all_passed"] is False
    assert report_fail["failed_gates"] == ["handoff_completeness"]

    with pytest.raises(teamwork.GateAuditError):
        teamwork.rotate_milestone(
            run_dir,
            run_id="tw-1",
            milestone_id="M1",
            summary="M1 done",
            completed_steps=["M1"],
            remaining_steps=["M2"],
            modified_files=["core/auth.py"],
        )

    # Passing the 4th gate unblocks rotation and advances to M2
    teamwork.record_gate_verdict(run_dir, "M1", "handoff_completeness", True, reviewer="auditor")
    rotated = teamwork.rotate_milestone(
        run_dir,
        run_id="tw-1",
        milestone_id="M1",
        summary="M1 audited and delivered",
        completed_steps=["M1"],
        remaining_steps=["M2"],
        modified_files=["core/auth.py"],
        negative_constraints=["Keep token schema backward compatible"],
    )
    assert rotated["current_milestone"] == "M2"
    assert rotated["completed_milestones"] == ["M1"]
    handoff = rotated["handoff"]
    assert handoff["status"] == "approved"
    assert handoff["to_phase"] == "PLANNING"
    assert Path(rotated["handoff_path"]).is_file()


def test_orchctl_teamwork_cli_flow(tmp_path: Path) -> None:
    def run_cli(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(REPO_ROOT / "core" / "orchctl.py"), "--workspace", str(tmp_path)]
            + list(args),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )

    assert run_cli("init", "--mode", "orch-teamwork", "--run-id", "tw-cli").returncode == 0
    scope_json = json.dumps(
        {
            "goal": "Multi-milestone migration",
            "milestones": ["M1", "M2"],
            "in_scope": ["src/"],
            "out_of_scope": ["legacy/"],
        }
    )
    assert (
        run_cli("teamwork", "--action", "lock-scope", "--scope-json", scope_json).returncode == 0
    )
    run = ledger.load_active_run(str(tmp_path))
    argv = [sys.executable, "-c", "print('verified')"]
    stage_plan(run, argv)
    run.transition_phase("EXECUTING")
    run.record_executor("implementer")
    run.transition_phase("REVIEWING")
    evidence = json.loads(run_cli("verify", "--", *argv).stdout)["evidence"]["evidence_id"]
    assert run_cli(
        "teamwork", "--action", "gate", "--gate", "spec_conformance", "--passed",
        "--reviewer", "implementer", "--evidence-ref", evidence,
    ).returncode != 0
    assert run_cli(
        "teamwork", "--action", "gate", "--gate", "spec_conformance", "--passed",
        "--reviewer", "qa", "--evidence-ref", "missing",
    ).returncode != 0
    for gate in teamwork.FOUR_GATES:
        res_gate = run_cli(
            "teamwork",
            "--action",
            "gate",
            "--milestone",
            "M1",
            "--gate",
            gate,
            "--passed",
            "--reviewer",
            "qa",
            "--evidence-ref",
            evidence,
        )
        assert res_gate.returncode == 0

    res_check = run_cli("teamwork", "--action", "check-gates", "--milestone", "M1")
    assert res_check.returncode == 0
    assert json.loads(res_check.stdout)["all_passed"] is True

    res_rot = run_cli(
        "teamwork",
        "--action",
        "rotate",
        "--milestone",
        "M1",
        "--summary",
        "M1 complete",
    )
    assert res_rot.returncode == 0
    rot_payload = json.loads(res_rot.stdout)
    assert rot_payload["current_milestone"] == "M2"
    assert rot_payload["handoff"]["schema_version"] == "1.0.0"
