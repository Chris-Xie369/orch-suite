"""Unit tests for core/evidence.py (command evidence and locked test anti-tampering)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from core import evidence


def _init_git_repo(repo_dir: Path, filename: str, content: str) -> Path:
    subprocess.run(["git", "init"], cwd=str(repo_dir), check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=str(repo_dir), check=True)
    fpath = repo_dir / filename
    fpath.write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", filename], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "commit", "-m", "initial"], cwd=str(repo_dir), check=True, stdout=subprocess.PIPE)
    return fpath


def test_run_and_record_captures_real_exit_code_and_digests(tmp_path: Path) -> None:
    run_dir = tmp_path / ".orch" / "runs" / "r1"
    run_dir.mkdir(parents=True)

    ok_rec = evidence.run_and_record(
        tmp_path, run_dir, [sys.executable, "-c", "print('hello evidence')"]
    )
    assert ok_rec["exit_code"] == 0
    assert ok_rec["passed"] is True
    assert len(ok_rec["stdout_sha256"]) == 64
    assert "hello evidence" in ok_rec["stdout_summary"]
    assert evidence.has_passing_verification(run_dir) is True

    fail_rec = evidence.run_and_record(
        tmp_path, run_dir, [sys.executable, "-c", "import sys; sys.exit(3)"]
    )
    assert fail_rec["exit_code"] == 3
    assert fail_rec["passed"] is False
    assert evidence.has_passing_verification(run_dir) is False


def test_locked_tests_detects_assertion_deletion_and_skips_in_git_repo(tmp_path: Path) -> None:
    run_dir = tmp_path / ".orch" / "runs" / "r2"
    original = (
        "def test_addition():\n"
        "    assert 2 + 2 == 4\n"
        "    assert 3 + 3 == 6\n"
    )
    test_file = _init_git_repo(tmp_path, "test_math.py", original)
    evidence.capture_baselines(tmp_path, run_dir, ["test_math.py"])

    # Adding a new valid test in development mode is allowed
    test_file.write_text(
        original + "\ndef test_sub():\n    assert 5 - 2 == 3\n",
        encoding="utf-8",
    )
    res_add = evidence.check_locked_tests(tmp_path, run_dir, ["test_math.py"], "development")
    assert res_add["ok"] is True

    # Deleting an assertion is blocked
    test_file.write_text("def test_addition():\n    assert 2 + 2 == 4\n", encoding="utf-8")
    res_del_assert = evidence.check_locked_tests(tmp_path, run_dir, ["test_math.py"], "development")
    assert res_del_assert["ok"] is False
    assert any(v["rule"] == "assertion_removed_or_weakened" for v in res_del_assert["violations"])

    # Replacing assertion with assert True is blocked
    test_file.write_text("def test_addition():\n    assert True\n", encoding="utf-8")
    res_hollow = evidence.check_locked_tests(tmp_path, run_dir, ["test_math.py"], "development")
    assert res_hollow["ok"] is False
    assert any(v["rule"] == "hollow_mock_or_trivial_assert" for v in res_hollow["violations"])

    # Injecting @pytest.mark.skip is blocked
    test_file.write_text(
        "import pytest\n\n@pytest.mark.skip(reason='broken')\n" + original,
        encoding="utf-8",
    )
    res_skip = evidence.check_locked_tests(tmp_path, run_dir, ["test_math.py"], "development")
    assert res_skip["ok"] is False
    assert any(v["rule"] == "test_skip_injected" for v in res_skip["violations"])


def test_locked_tests_snapshot_fallback_and_benchmark_and_demo_modes(tmp_path: Path) -> None:
    run_dir = tmp_path / ".orch" / "runs" / "r3"
    test_file = tmp_path / "test_suite.py"
    original = "def test_contract():\n    assert 'ok' == 'ok'\n"
    test_file.write_text(original, encoding="utf-8")
    evidence.capture_baselines(tmp_path, run_dir, ["test_suite.py"])

    # In benchmark mode, even adding a comment or extra test is forbidden
    test_file.write_text(original + "# harmless comment\n", encoding="utf-8")
    res_bench = evidence.check_locked_tests(tmp_path, run_dir, ["test_suite.py"], "benchmark")
    assert res_bench["ok"] is False
    assert res_bench["violations"][0]["rule"] == "benchmark_readonly_violation"

    # In demo mode, fake-pass bypass flags are blocked
    test_file.write_text(original + "DEMO_MODE = True\n", encoding="utf-8")
    res_demo = evidence.check_locked_tests(tmp_path, run_dir, ["test_suite.py"], "demo")
    assert res_demo["ok"] is False
    assert any(v["rule"] == "demo_bypass_detected" for v in res_demo["violations"])

    # Deleting the locked test file is blocked
    test_file.unlink()
    res_deleted = evidence.check_locked_tests(tmp_path, run_dir, ["test_suite.py"], "development")
    assert res_deleted["ok"] is False
    assert res_deleted["violations"][0]["rule"] == "locked_test_deleted"
