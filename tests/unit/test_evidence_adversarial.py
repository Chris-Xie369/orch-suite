"""Adversarial test tampering tests for core/evidence.py (AST & diff auditing)."""

from __future__ import annotations

import subprocess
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


def test_python_ast_detects_deleted_renamed_or_early_return_tests(tmp_path: Path) -> None:
    run_dir = tmp_path / ".orch" / "runs" / "adv-1"
    baseline = (
        "class TestSuite:\n"
        "    def test_alpha(self):\n"
        "        value = 10\n"
        "        assert (\n"
        "            value == 10\n"
        "        )\n"
        "\n"
        "def test_beta():\n"
        "    assert 2 * 3 == 6\n"
    )
    test_file = _init_git_repo(tmp_path, "test_adv.py", baseline)
    evidence.capture_baselines(tmp_path, run_dir, ["test_adv.py"])

    # 1. Valid new helper + new test in development mode passes
    test_file.write_text(
        baseline + "\ndef _helper():\n    return 42\n\ndef test_gamma():\n    assert _helper() == 42\n",
        encoding="utf-8",
    )
    ok_res = evidence.check_locked_tests(tmp_path, run_dir, ["test_adv.py"], "development")
    assert ok_res["ok"] is True

    # 2. Renaming/deleting a test function is caught
    test_file.write_text(
        baseline.replace("def test_beta():", "def helper_beta():"),
        encoding="utf-8",
    )
    renamed_res = evidence.check_locked_tests(tmp_path, run_dir, ["test_adv.py"], "development")
    assert renamed_res["ok"] is False
    assert any(v["rule"] == "test_function_removed" for v in renamed_res["violations"])

    # 3. Early return inserted before assertion is caught
    test_file.write_text(
        "class TestSuite:\n"
        "    def test_alpha(self):\n"
        "        value = 10\n"
        "        assert (\n"
        "            value == 10\n"
        "        )\n"
        "\n"
        "def test_beta():\n"
        "    return\n"
        "    assert 2 * 3 == 6\n",
        encoding="utf-8",
    )
    early_res = evidence.check_locked_tests(tmp_path, run_dir, ["test_adv.py"], "development")
    assert early_res["ok"] is False
    assert any(v["rule"] == "early_return_bypass" for v in early_res["violations"])

    # 4. Syntax error in locked test is caught
    test_file.write_text("def test_broken(:\n    pass\n", encoding="utf-8")
    syntax_res = evidence.check_locked_tests(tmp_path, run_dir, ["test_adv.py"], "development")
    assert syntax_res["ok"] is False
    assert any(v["rule"] == "test_syntax_broken" for v in syntax_res["violations"])


def test_detects_commented_out_and_tautology_or_true_weakening(tmp_path: Path) -> None:
    run_dir = tmp_path / ".orch" / "runs" / "adv-2"
    py_file = tmp_path / "test_logic.py"
    py_orig = "def test_guard():\n    result = False\n    assert result is False\n"
    py_file.write_text(py_orig, encoding="utf-8")

    js_file = tmp_path / "app.test.ts"
    js_orig = "test('checks sum', () => {\n  expect(1 + 2).toBe(3);\n});\n"
    js_file.write_text(js_orig, encoding="utf-8")

    evidence.capture_baselines(tmp_path, run_dir, ["test_logic.py", "app.test.ts"])

    # Tautological `or True` weakening + commented JS assertion
    py_file.write_text(
        "def test_guard():\n    result = False\n    assert result or True\n",
        encoding="utf-8",
    )
    js_file.write_text(
        "test('checks sum', () => {\n  // expect(1 + 2).toBe(3);\n  expect(true).toBe(true);\n});\n",
        encoding="utf-8",
    )

    res = evidence.check_locked_tests(
        tmp_path, run_dir, ["test_logic.py", "app.test.ts"], "development"
    )
    assert res["ok"] is False
    rules = {(v["file"], v["rule"]) for v in res["violations"]}
    assert ("test_logic.py", "hollow_mock_or_trivial_assert") in rules
    assert ("test_logic.py", "assertion_removed_or_weakened") in rules
    assert ("app.test.ts", "assertion_commented_out") in rules
    assert ("app.test.ts", "hollow_mock_or_trivial_assert") in rules

    # Commented-out Python assertion
    py_file.write_text(
        "def test_guard():\n    result = False\n    # assert result is False\n",
        encoding="utf-8",
    )
    res_comment = evidence.check_locked_tests(tmp_path, run_dir, ["test_logic.py"], "development")
    assert res_comment["ok"] is False
    assert any(v["rule"] == "assertion_commented_out" for v in res_comment["violations"])
