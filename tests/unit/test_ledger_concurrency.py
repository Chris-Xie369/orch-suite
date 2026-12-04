"""Concurrency, process-level mutex contention, and boost/verifier CLI tests for core/ledger.py."""

from __future__ import annotations

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from conftest import stage_plan
from core import ledger

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def test_multiprocess_init_run_mutex_race(tmp_path: Path) -> None:
    modes = ["orch-loop", "orch-boost", "orch-swarm", "orch-teamwork", "orch-loop"]
    procs = [
        subprocess.Popen(
            [
                sys.executable,
                str(REPO_ROOT / "core" / "orchctl.py"),
                "--workspace",
                str(tmp_path),
                "init",
                "--mode",
                mode,
                "--run-id",
                "race-{0}".format(idx),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for idx, mode in enumerate(modes)
    ]

    results = []
    for proc in procs:
        out, err = proc.communicate(timeout=15)
        results.append((proc.returncode, out, err))

    successes = [r for r in results if r[0] == 0]
    failures = [r for r in results if r[0] != 0]

    assert len(successes) == 1
    assert len(failures) == 4
    for _, out, _ in failures:
        payload = json.loads(out)
        assert payload["error"] == "ModeConflictError"

    active = ledger.load_active_run(str(tmp_path))
    assert active is not None
    assert active.load()["run_id"].startswith("race-")


def test_multithread_record_step_preserves_exact_count_and_events(tmp_path: Path) -> None:
    run = ledger.init_run(
        str(tmp_path),
        "orch-loop",
        run_id="thread-race",
        limits={"max_steps_per_execution": 100},
    )
    stage_plan(run)
    run.transition_phase("EXECUTING", reason="approved")

    def worker(worker_id: int) -> None:
        local = ledger.RunLedger(tmp_path, "thread-race")
        for step_idx in range(5):
            local.record_step("edit_file", "worker {0} step {1}".format(worker_id, step_idx))

    with ThreadPoolExecutor(max_workers=10) as pool:
        futures = [pool.submit(worker, wid) for wid in range(10)]
        for fut in futures:
            fut.result()

    final_state = run.load()
    assert final_state["counters"]["execution_steps"] == 50
    step_events = [
        json.loads(line)
        for line in run.events_path.read_text(encoding="utf-8").splitlines()
        if line.strip() and json.loads(line).get("event") == "execution_step"
    ]
    assert len(step_events) == 50


def test_orchctl_challenge_and_verifier_reject_cli_circuit_breakers(tmp_path: Path) -> None:
    def run_cli(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(REPO_ROOT / "core" / "orchctl.py"), "--workspace", str(tmp_path)]
            + list(args),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )

    assert run_cli("init", "--mode", "orch-boost", "--run-id", "boost-1").returncode == 0
    stage_plan(ledger.load_active_run(str(tmp_path)))
    assert run_cli("phase", "--to", "EXECUTING", "--reason", "go").returncode == 0

    assert run_cli("challenge", "--reason", "round 1 flaw").returncode == 0
    assert run_cli("challenge", "--reason", "round 2 flaw").returncode == 0
    res3 = run_cli("challenge", "--reason", "round 3 flaw")
    assert res3.returncode == 2
    state3 = json.loads(res3.stdout)
    assert state3["phase"] == "HALTED"
    assert state3["circuit_breaker"]["tripped"] is True
    assert state3["circuit_breaker"]["trigger"] == "max_challenge_rounds"

    assert run_cli("close", "--status", "HALTED", "--reason", "ack").returncode == 0

    assert run_cli("init", "--mode", "orch-swarm", "--run-id", "swarm-1").returncode == 0
    assert run_cli("verifier-reject", "--reason", "reject 1").returncode == 0
    res_rej2 = run_cli("verifier-reject", "--reason", "reject 2")
    assert res_rej2.returncode == 2
    rej_state = json.loads(res_rej2.stdout)
    assert rej_state["phase"] == "HALTED"
    assert rej_state["circuit_breaker"]["trigger"] == "max_verifier_rejections"
