"""Integration tests for scripts/install.py (install + doctor) and .parallel-lock.json guard."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

from core import guard, ledger, worktree

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def test_install_selective_skills_claude_code_and_dry_run(tmp_path: Path) -> None:
    dry_dest = tmp_path / "dry-install"
    dry_proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "install.py"),
            "install",
            "--host",
            "claude-code",
            "--skills",
            "orchestrator,orch-boost",
            "--dest",
            str(dry_dest),
            "--dry-run",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    assert dry_proc.returncode == 0
    assert not dry_dest.exists()

    cc_dest = tmp_path / "cc-install"
    cc_proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "install.py"),
            "install",
            "--host",
            "claude-code",
            "--skills",
            "orchestrator,orch-boost",
            "--dest",
            str(cc_dest),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    assert cc_proc.returncode == 0
    assert (cc_dest / "skills" / "orchestrator" / "SKILL.md").is_file()
    assert (cc_dest / "skills" / "orch-boost" / "SKILL.md").is_file()
    assert not (cc_dest / "skills" / "orch-swarm").exists()
    assert (cc_dest / "core" / "guard.py").is_file()
    assert (cc_dest / ".claude-plugin" / "plugin.json").is_file()
    assert (cc_dest / "agents" / "orch-planner.md").is_file()

    codex_dest = tmp_path / "codex-install"
    codex_proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "install.py"),
            "install",
            "--host",
            "codex",
            "--all",
            "--dest",
            str(codex_dest),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    assert codex_proc.returncode == 0
    codex_hooks = (codex_dest / "hooks.json").read_text(encoding="utf-8")
    assert (codex_dest.resolve() / "core" / "guard.py").as_posix() in codex_hooks


def test_install_antigravity_bundle_passes_agy_strict_validate(tmp_path: Path) -> None:
    agy_dest = tmp_path / "agy-install"
    proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "install.py"),
            "install",
            "--host",
            "antigravity",
            "--all",
            "--dest",
            str(agy_dest),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    for expected in (
        "plugin.json",
        "hooks.json",
        "rules/AGENTS.md",
        "assets/logo.svg",
        "core/guard.py",
        "skills/orchestrator/SKILL.md",
    ):
        assert (agy_dest / expected).is_file()

    if shutil.which("agy"):
        val = subprocess.run(
            ["agy", "plugin", "validate", "--strict", str(agy_dest)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        assert val.returncode == 0, val.stdout + "\n" + val.stderr


def test_install_doctor_passes_all_probes() -> None:
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "install.py"), "doctor", "--json"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    report = json.loads(proc.stdout)
    assert report["ok"] is True
    assert all(c["ok"] is True for c in report["checks"])


def test_guard_enforces_parallel_lock_for_worker_id(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    run = ledger.init_run(str(tmp_path), "orch-swarm", run_id="swarm-lock-test")
    run.transition_phase("EXECUTING", reason="wave 1")
    worktree.write_parallel_lock(
        tmp_path,
        {"worker-a": ["src/a.py"], "worker-b": ["src/b.py"]},
        shared_base=["src/base.py"],
    )

    # worker-a writing src/b.py -> denied
    payload_bad = {
        "cwd": str(tmp_path),
        "worker_id": "worker-a",
        "toolCall": {"id": "1", "name": "write_file", "args": {"Path": "src/b.py"}},
    }
    out_bad, dec_bad = guard.process_hook_stdin(
        "antigravity", "PreToolUse", json.dumps(payload_bad)
    )
    assert dec_bad.allowed is False
    assert out_bad["decision"] == "deny"

    # worker-a writing inside its worktree path to src/a.py -> allowed
    payload_good = {
        "cwd": str(tmp_path),
        "worker_id": "worker-a",
        "toolCall": {
            "id": "2",
            "name": "write_file",
            "args": {"Path": ".orch/worktrees/worker-a/src/a.py"},
        },
    }
    out_good, dec_good = guard.process_hook_stdin(
        "antigravity", "PreToolUse", json.dumps(payload_good)
    )
    assert dec_good.allowed is True
    assert out_good["decision"] == "allow"
