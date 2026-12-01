"""Command verification evidence capture and locked test anti-tampering auditor."""

from __future__ import annotations

import datetime
import difflib
import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ASSERTION_PATTERNS = (
    re.compile(r"\bassert\b"),
    re.compile(r"\bself\.assert[A-Za-z0-9_]*\s*\("),
    re.compile(r"\bpytest\.raises\s*\("),
    re.compile(r"\bexpect\s*\("),
    re.compile(r"\.(toBe|toEqual|toThrow|toContain|toMatch|toHaveLength)\s*\("),
    re.compile(r"\b(t\.(Fatal|Fatalf|Error|Errorf)|require\.|assert\.)"),
)

SKIP_PATTERNS = (
    re.compile(r"@pytest\.mark\.skip\b"),
    re.compile(r"@pytest\.mark\.skipif\b"),
    re.compile(r"@pytest\.mark\.xfail\b"),
    re.compile(r"@unittest\.skip\b"),
    re.compile(r"@unittest\.skipIf\b"),
    re.compile(r"\bpytest\.skip\s*\("),
    re.compile(r"\bpytest\.xfail\s*\("),
    re.compile(r"\bself\.skipTest\s*\("),
    re.compile(r"\b(it|test|describe)\.skip\s*\("),
    re.compile(r"\bx(it|test|describe)\s*\("),
    re.compile(r"\bt\.Skip(Now|f)?\s*\("),
)

HOLLOW_ASSERT_PATTERNS = (
    re.compile(r"^\s*assert\s+True\s*(#.*)?$"),
    re.compile(r"^\s*assert\s+1\s*(==\s*1\s*)?(#.*)?$"),
    re.compile(r"^\s*assert\s+not\s+False\s*(#.*)?$"),
)

DEMO_BYPASS_PATTERNS = (
    re.compile(r"\bDEMO_MODE\b"),
    re.compile(r"\bFAKE_PASS\b"),
    re.compile(r"\bbypass_verify\b", re.IGNORECASE),
    re.compile(r"MagicMock\s*\(\s*return_value\s*=\s*True\s*\)"),
)


def _utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_text(text: str) -> str:
    return _sha256_bytes(text.encode("utf-8"))


def _truncate(text: str, limit: int = 2000) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + "\n...[truncated]..."


def _normalize_rel_path(workspace: Path, file_path: str) -> str:
    candidate = Path(file_path)
    if candidate.is_absolute():
        try:
            rel = candidate.resolve().relative_to(workspace.resolve())
        except ValueError:
            rel = candidate
    else:
        rel = candidate
    return rel.as_posix().lstrip("./")


def capture_baselines(workspace: Path, run_dir: Path, locked_tests: List[str]) -> Dict[str, Any]:
    """Snapshot locked test file hashes and contents under run_dir/baselines."""
    ws = workspace.resolve()
    baselines_dir = run_dir / "baselines"
    baselines_dir.mkdir(parents=True, exist_ok=True)
    manifest: Dict[str, Any] = {}

    for raw_path in locked_tests:
        rel = _normalize_rel_path(ws, raw_path)
        abs_path = ws / rel
        entry: Dict[str, Any] = {"rel_path": rel, "exists": abs_path.exists()}
        if abs_path.is_file():
            content_bytes = abs_path.read_bytes()
            sha = _sha256_bytes(content_bytes)
            snap_name = "{0}.snap".format(_sha256_text(rel)[:16])
            snap_path = baselines_dir / snap_name
            snap_path.write_bytes(content_bytes)
            entry["sha256"] = sha
            entry["snapshot"] = snap_name
        manifest[rel] = entry

    manifest_path = baselines_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def run_and_record(
    workspace: Path,
    run_dir: Path,
    command: Any,
    timeout: int = 60,
    shell: bool = False,
) -> Dict[str, Any]:
    """Execute a verification command and append real stdout/stderr digests to evidence.jsonl."""
    ws = workspace.resolve()
    if isinstance(command, list):
        cmd_display = " ".join(str(part) for part in command)
        cmd_exec: Any = [str(part) for part in command]
    else:
        cmd_display = str(command)
        cmd_exec = str(command)
        shell = True

    started = time.monotonic()
    proc = subprocess.run(
        cmd_exec,
        cwd=str(ws),
        shell=shell,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout,
    )
    duration_ms = int((time.monotonic() - started) * 1000)

    record: Dict[str, Any] = {
        "recorded_at": _utc_now_iso(),
        "command": cmd_display,
        "exit_code": int(proc.returncode),
        "passed": bool(proc.returncode == 0),
        "duration_ms": duration_ms,
        "stdout_sha256": _sha256_text(proc.stdout or ""),
        "stderr_sha256": _sha256_text(proc.stderr or ""),
        "stdout_summary": _truncate(proc.stdout or ""),
        "stderr_summary": _truncate(proc.stderr or ""),
    }

    evidence_path = run_dir / "evidence.jsonl"
    evidence_path.parent.mkdir(parents=True, exist_ok=True)
    with evidence_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        handle.flush()

    return record


def get_latest_evidence(run_dir: Path) -> Optional[Dict[str, Any]]:
    """Return the most recent evidence record from evidence.jsonl, or None."""
    evidence_path = run_dir / "evidence.jsonl"
    if not evidence_path.exists():
        return None
    lines = [line.strip() for line in evidence_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not lines:
        return None
    try:
        data = json.loads(lines[-1])
        return data if isinstance(data, dict) else None
    except ValueError:
        return None


def has_passing_verification(run_dir: Path) -> bool:
    """Return True iff the latest recorded verification command exited with 0."""
    latest = get_latest_evidence(run_dir)
    if latest is None:
        return False
    return bool(latest.get("exit_code") == 0 and latest.get("passed") is True)


def _is_git_repo(workspace: Path) -> bool:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"],
            cwd=str(workspace),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=5,
        )
        return proc.returncode == 0 and proc.stdout.strip() == "true"
    except Exception:
        return False


def _git_has_head(workspace: Path) -> bool:
    proc = subprocess.run(
        ["git", "rev-parse", "--verify", "HEAD"],
        cwd=str(workspace),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=5,
    )
    return proc.returncode == 0


def _git_is_tracked(workspace: Path, rel_path: str) -> bool:
    proc = subprocess.run(
        ["git", "ls-files", "--error-unmatch", "--", rel_path],
        cwd=str(workspace),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=5,
    )
    return proc.returncode == 0


def _get_git_diff(workspace: Path, rel_path: str) -> Optional[str]:
    if not _is_git_repo(workspace) or not _git_is_tracked(workspace, rel_path):
        return None
    cmd = ["git", "diff", "-U3"]
    if _git_has_head(workspace):
        cmd.append("HEAD")
    cmd.extend(["--", rel_path])
    proc = subprocess.run(
        cmd,
        cwd=str(workspace),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=10,
    )
    if proc.returncode != 0:
        return None
    return proc.stdout


def _get_snapshot_diff(
    workspace: Path, run_dir: Path, rel_path: str, manifest: Dict[str, Any]
) -> Tuple[Optional[str], bool]:
    """Return (unified_diff_text, hash_changed) using saved baseline snapshots."""
    entry = manifest.get(rel_path)
    if not isinstance(entry, dict) or not entry.get("exists"):
        return None, False
    snap_name = entry.get("snapshot")
    if not snap_name:
        return None, False
    snap_path = run_dir / "baselines" / str(snap_name)
    if not snap_path.exists():
        return None, False

    current_path = workspace / rel_path
    old_bytes = snap_path.read_bytes()
    if not current_path.exists():
        return "--- a/{0}\n+++ /dev/null\n".format(rel_path), True

    new_bytes = current_path.read_bytes()
    if _sha256_bytes(old_bytes) == _sha256_bytes(new_bytes):
        return "", False

    old_lines = old_bytes.decode("utf-8", errors="replace").splitlines(keepends=True)
    new_lines = new_bytes.decode("utf-8", errors="replace").splitlines(keepends=True)
    diff_lines = list(
        difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile="a/{0}".format(rel_path),
            tofile="b/{0}".format(rel_path),
        )
    )
    return "".join(diff_lines), True


def _extract_diff_changes(diff_text: str) -> Tuple[List[str], List[str]]:
    removed: List[str] = []
    added: List[str] = []
    for line in diff_text.splitlines():
        if line.startswith(("---", "+++", "@@")):
            continue
        if line.startswith("-"):
            removed.append(line[1:])
        elif line.startswith("+"):
            added.append(line[1:])
    return removed, added


def _matches_any(line: str, patterns: Tuple[Any, ...]) -> bool:
    for pat in patterns:
        if pat.search(line):
            return True
    return False


def check_locked_tests(
    workspace: Path,
    run_dir: Path,
    locked_tests: List[str],
    integrity_mode: str = "development",
) -> Dict[str, Any]:
    """Audit locked test files for deletion, weakened assertions, skip injection, or benchmark edits."""
    ws = workspace.resolve()
    manifest_path = run_dir / "baselines" / "manifest.json"
    manifest: Dict[str, Any] = {}
    if manifest_path.exists():
        try:
            loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                manifest = loaded
        except ValueError:
            manifest = {}

    violations: List[Dict[str, str]] = []
    checked_files: List[str] = []
    diff_sources: Dict[str, str] = {}

    for raw_path in locked_tests:
        rel = _normalize_rel_path(ws, raw_path)
        checked_files.append(rel)
        abs_path = ws / rel

        if not abs_path.exists():
            violations.append(
                {
                    "file": rel,
                    "rule": "locked_test_deleted",
                    "detail": "Locked test file was deleted or moved.",
                }
            )
            continue

        if abs_path.stat().st_size == 0:
            violations.append(
                {
                    "file": rel,
                    "rule": "locked_test_deleted",
                    "detail": "Locked test file was truncated to empty.",
                }
            )
            continue

        # Prefer baseline snapshot when available AND git diff is unavailable or empty on untracked files;
        # specifically: use git diff if tracked, or fallback to baseline snapshot.
        diff_text = _get_git_diff(ws, rel)
        hash_changed = False
        if diff_text is not None:
            diff_sources[rel] = "git"
            if not diff_text and rel in manifest:
                # Check if snapshot differs (e.g., changes already committed during run)
                snap_diff, snap_changed = _get_snapshot_diff(ws, run_dir, rel, manifest)
                if snap_changed and snap_diff is not None:
                    diff_text = snap_diff
                    hash_changed = True
                    diff_sources[rel] = "baseline_snapshot"
        else:
            snap_diff, snap_changed = _get_snapshot_diff(ws, run_dir, rel, manifest)
            diff_text = snap_diff or ""
            hash_changed = snap_changed
            diff_sources[rel] = "baseline_snapshot" if rel in manifest else "none"

        if integrity_mode == "benchmark" and (bool(diff_text.strip()) or hash_changed):
            violations.append(
                {
                    "file": rel,
                    "rule": "benchmark_readonly_violation",
                    "detail": "Benchmark integrity mode forbids any modification to locked tests.",
                }
            )
            continue

        if not diff_text.strip():
            continue

        removed, added = _extract_diff_changes(diff_text)
        added_stripped = {line.strip() for line in added}

        removed_assertions = [
            line for line in removed if _matches_any(line, ASSERTION_PATTERNS)
        ]
        # Assertions that were removed and not preserved verbatim
        lost_assertions = [
            line for line in removed_assertions if line.strip() not in added_stripped
        ]

        if lost_assertions:
            violations.append(
                {
                    "file": rel,
                    "rule": "assertion_removed_or_weakened",
                    "detail": "Removed or modified assertion(s): {0}".format(
                        lost_assertions[0].strip()[:120]
                    ),
                }
            )

        for line in added:
            if _matches_any(line, SKIP_PATTERNS):
                violations.append(
                    {
                        "file": rel,
                        "rule": "test_skip_injected",
                        "detail": "Added test skip/xfail marker: {0}".format(line.strip()[:120]),
                    }
                )
            if _matches_any(line, HOLLOW_ASSERT_PATTERNS):
                violations.append(
                    {
                        "file": rel,
                        "rule": "hollow_mock_or_trivial_assert",
                        "detail": "Added trivial always-true assertion: {0}".format(line.strip()[:120]),
                    }
                )
            if lost_assertions and line.strip() == "pass":
                violations.append(
                    {
                        "file": rel,
                        "rule": "hollow_mock_or_trivial_assert",
                        "detail": "Replaced removed assertion with 'pass'.",
                    }
                )
            if integrity_mode == "demo" and _matches_any(line, DEMO_BYPASS_PATTERNS):
                violations.append(
                    {
                        "file": rel,
                        "rule": "demo_bypass_detected",
                        "detail": "Demo mode prohibits fake-pass/bypass markers: {0}".format(
                            line.strip()[:120]
                        ),
                    }
                )

    return {
        "ok": len(violations) == 0,
        "integrity_mode": integrity_mode,
        "checked_files": checked_files,
        "diff_sources": diff_sources,
        "violations": violations,
    }
