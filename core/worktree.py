"""Git worktree lifecycle, static import fan-in analysis, and .parallel-lock.json scope guard."""

from __future__ import annotations

import ast
import datetime
import fnmatch
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

PARALLEL_LOCK_FILENAME = ".parallel-lock.json"
JS_IMPORT_RE = re.compile(
    r"""(?:import\s+(?:[^'"]+from\s+)?|require\s*\(\s*)['"]([^'"]+)['"]"""
)


class WorktreeError(Exception):
    """Base error for worktree and parallel lock operations."""


class DirtyWorktreeError(WorktreeError):
    """Raised when attempting to remove a worktree with uncommitted changes without force."""


class LockOverlapError(WorktreeError):
    """Raised when two parallel workers are assigned overlapping write paths."""


def _utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _strip_dot_slash(value: str) -> str:
    value = value.replace("\\", "/")
    while value.startswith("./"):
        value = value[2:]
    return value


def _normalize_rel(workspace: Path, raw_path: str) -> str:
    ws = workspace.resolve()
    candidate = Path(raw_path.replace("\\", "/"))
    resolved = candidate.resolve() if candidate.is_absolute() else (ws / candidate).resolve()
    try:
        return _strip_dot_slash(resolved.relative_to(ws).as_posix())
    except ValueError:
        return resolved.as_posix()


def _build_python_module_index(rel_files: List[str]) -> Dict[str, str]:
    index: Dict[str, str] = {}
    for rel in rel_files:
        if not rel.endswith(".py"):
            continue
        p = Path(rel)
        if p.name == "__init__.py":
            mod = ".".join(p.parent.parts)
        else:
            mod = ".".join(p.with_suffix("").parts)
        if mod:
            index[mod] = rel
    return index


def _resolve_python_imports(
    source_rel: str, source_path: Path, mod_index: Dict[str, str]
) -> Set[str]:
    deps: Set[str] = set()
    if not source_path.is_file():
        return deps
    try:
        tree = ast.parse(source_path.read_text(encoding="utf-8", errors="replace"), filename=source_rel)
    except SyntaxError:
        return deps

    src_parts = list(Path(source_rel).parent.parts)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                name = alias.name
                while name:
                    if name in mod_index and mod_index[name] != source_rel:
                        deps.add(mod_index[name])
                        break
                    if "." not in name:
                        break
                    name = name.rsplit(".", 1)[0]
        elif isinstance(node, ast.ImportFrom):
            level = node.level or 0
            mod_name = node.module or ""
            candidates: List[str] = []
            if level > 0:
                base_parts = src_parts[: max(0, len(src_parts) - (level - 1))]
                if mod_name:
                    candidates.append(".".join(base_parts + mod_name.split(".")))
                else:
                    for alias in node.names:
                        candidates.append(".".join(base_parts + [alias.name]))
            elif mod_name:
                candidates.append(mod_name)
                for alias in node.names:
                    candidates.append("{0}.{1}".format(mod_name, alias.name))

            for cand in candidates:
                cur = cand
                while cur:
                    if cur in mod_index and mod_index[cur] != source_rel:
                        deps.add(mod_index[cur])
                        break
                    if "." not in cur:
                        break
                    cur = cur.rsplit(".", 1)[0]
    return deps


def _resolve_js_imports(
    workspace: Path, source_rel: str, source_path: Path, target_set: Set[str]
) -> Set[str]:
    deps: Set[str] = set()
    if not source_path.is_file():
        return deps
    text = source_path.read_text(encoding="utf-8", errors="replace")
    src_dir = (workspace / source_rel).parent
    for spec in JS_IMPORT_RE.findall(text):
        if not spec.startswith("."):
            continue
        base = (src_dir / spec).resolve()
        for suffix in ("", ".ts", ".tsx", ".js", ".jsx", "/index.ts", "/index.js"):
            cand = Path(str(base) + suffix)
            try:
                rel_cand = cand.relative_to(workspace.resolve()).as_posix()
            except ValueError:
                continue
            if rel_cand in target_set and rel_cand != source_rel:
                deps.add(rel_cand)
                break
    return deps


def analyze_dependencies(
    workspace: Path, files: List[str], fan_in_threshold: int = 2
) -> Dict[str, Any]:
    """Classify candidate files into sequential shared_base vs parallel_leaves using static imports."""
    ws = workspace.resolve()
    rel_files: List[str] = []
    seen: Set[str] = set()
    for raw in files:
        norm = _normalize_rel(ws, raw)
        if norm not in seen:
            seen.add(norm)
            rel_files.append(norm)

    target_set = set(rel_files)
    py_index = _build_python_module_index(rel_files)
    edges: Dict[str, List[str]] = {}
    fan_in: Dict[str, int] = {f: 0 for f in rel_files}

    for rel in rel_files:
        abs_path = ws / rel
        if rel.endswith(".py"):
            deps = _resolve_python_imports(rel, abs_path, py_index)
        elif rel.endswith((".js", ".jsx", ".ts", ".tsx")):
            deps = _resolve_js_imports(ws, rel, abs_path, target_set)
        else:
            deps = set()
        sorted_deps = sorted(deps)
        edges[rel] = sorted_deps
        for dep in sorted_deps:
            fan_in[dep] = fan_in.get(dep, 0) + 1

    shared_base = [f for f in rel_files if fan_in.get(f, 0) >= fan_in_threshold]
    shared_set = set(shared_base)
    parallel_leaves = [f for f in rel_files if f not in shared_set]

    return {
        "shared_base": shared_base,
        "parallel_leaves": parallel_leaves,
        "edges": edges,
        "fan_in": fan_in,
        "fan_in_threshold": fan_in_threshold,
    }


def write_parallel_lock(
    workspace: Path,
    assignments: Dict[str, List[str]],
    shared_base: Optional[List[str]] = None,
    lock_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Write .parallel-lock.json after verifying disjoint write scopes across workers."""
    ws = workspace.resolve()
    norm_workers: Dict[str, List[str]] = {}
    owner_by_path: Dict[str, str] = {}

    for worker_id, paths in assignments.items():
        clean_list: List[str] = []
        for raw in paths:
            norm = _normalize_rel(ws, raw)
            if not norm or norm == "." or Path(norm).is_absolute():
                raise WorktreeError("Worker assignment must stay within the workspace: " + raw)
            overlap = next((
                other for other, owner in owner_by_path.items() if owner != worker_id
                and (_matches_pattern(norm, [other]) or _matches_pattern(other, [norm]))
            ), None)
            if overlap is not None:
                raise LockOverlapError(
                    "Path '{0}' assigned to both '{1}' and '{2}'.".format(
                        norm, owner_by_path[overlap], worker_id
                    )
                )
            owner_by_path[norm] = worker_id
            if norm not in clean_list:
                clean_list.append(norm)
        norm_workers[worker_id] = clean_list

    payload: Dict[str, Any] = {
        "schema_version": "1.0.0",
        "created_at": _utc_now_iso(),
        "shared_base": [_normalize_rel(ws, p) for p in (shared_base or [])],
        "workers": norm_workers,
    }

    target = lock_path or (ws / PARALLEL_LOCK_FILENAME)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_lock_", suffix=".json", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, indent=2) + "\n")
            handle.flush()
        os.replace(tmp_name, str(target))
    except Exception:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
        raise
    return payload


def load_parallel_lock(
    workspace: Path,
    lock_path: Optional[Path] = None,
    run_dir: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    if lock_path is not None:
        target = lock_path
    elif run_dir is not None and (Path(run_dir) / "parallel-lock.json").is_file():
        target = Path(run_dir) / "parallel-lock.json"
    else:
        target = workspace.resolve() / PARALLEL_LOCK_FILENAME
    if not target.is_file():
        return None
    data = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise WorktreeError("Malformed .parallel-lock.json: expected JSON object.")
    return data


def _matches_pattern(rel_path: str, patterns: List[str]) -> bool:
    norm = _strip_dot_slash(rel_path)
    for raw_pat in patterns:
        pat = _strip_dot_slash(raw_pat.strip())
        if not pat:
            continue
        if norm == pat:
            return True
        if pat.endswith("/") and norm.startswith(pat):
            return True
        if norm.startswith(pat.rstrip("/") + "/"):
            return True
        if fnmatch.fnmatch(norm, pat):
            return True
    return False


def check_worker_write_allowed(
    workspace: Path,
    worker_id: str,
    target_path: str,
    lock_path: Optional[Path] = None,
    run_dir: Optional[Path] = None,
) -> Tuple[bool, str]:
    """Verify whether worker_id holds write ownership over target_path in .parallel-lock.json."""
    ws = workspace.resolve()
    lock_data = load_parallel_lock(ws, lock_path=lock_path, run_dir=run_dir)
    if lock_data is None:
        return True, "No .parallel-lock.json active."

    rel_target = _normalize_rel(ws, target_path)
    if Path(rel_target).is_absolute():
        return False, "Blocked by .parallel-lock.json: '{0}' escapes workspace root.".format(
            target_path
        )

    workers = lock_data.get("workers") or {}
    if worker_id not in workers:
        return False, "Blocked by .parallel-lock.json: unknown worker '{0}'.".format(worker_id)

    allowed = list(workers.get(worker_id) or [])
    if _matches_pattern(rel_target, allowed):
        return True, "Worker '{0}' owns write lock for '{1}'.".format(worker_id, rel_target)

    return False, "Blocked by .parallel-lock.json: '{0}' is outside worker '{1}' scope.".format(
        rel_target, worker_id
    )


def _run_git(workspace: Path, args: List[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git"] + args,
        cwd=str(workspace.resolve()),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=20,
    )


def has_uncommitted_changes(worktree_path: Path) -> bool:
    """Return True if worktree_path has staged, unstaged, or untracked files."""
    proc = _run_git(worktree_path, ["status", "--porcelain", "--untracked-files=all", "--ignore-submodules=none"])
    if proc.returncode != 0:
        raise WorktreeError("Failed to inspect git status in {0}: {1}".format(worktree_path, proc.stderr))
    return bool(proc.stdout.strip())


def list_worktrees(workspace: Path) -> List[Dict[str, str]]:
    """List git worktrees registered for workspace."""
    proc = _run_git(workspace, ["worktree", "list", "--porcelain"])
    if proc.returncode != 0:
        raise WorktreeError("Failed to list git worktrees: {0}".format(proc.stderr))

    items: List[Dict[str, str]] = []
    current: Dict[str, str] = {}
    for line in proc.stdout.splitlines():
        if not line.strip():
            if current:
                items.append(current)
                current = {}
            continue
        if line.startswith("worktree "):
            current["path"] = str(Path(line.split(" ", 1)[1].strip()).resolve())
        elif line.startswith("HEAD "):
            current["head"] = line.split(" ", 1)[1].strip()
        elif line.startswith("branch "):
            current["branch"] = line.split(" ", 1)[1].strip()
        elif line == "bare":
            current["bare"] = "true"
    if current:
        items.append(current)
    return items


def create_worktree(
    workspace: Path,
    worker_id: str,
    base_ref: str = "HEAD",
    branch_prefix: str = "orch",
) -> Dict[str, Any]:
    """Create an isolated git worktree under .orch/worktrees/<worker_id>."""
    ws = workspace.resolve()
    safe_worker = re.sub(r"[^a-zA-Z0-9_-]", "-", worker_id)
    wt_path = (ws / ".orch" / "worktrees" / safe_worker).resolve()
    if wt_path.exists():
        raise WorktreeError("Worktree path already exists: {0}".format(wt_path))
    wt_path.parent.mkdir(parents=True, exist_ok=True)
    branch_name = "{0}/{1}".format(branch_prefix, safe_worker)

    base_commit = commit_id(ws, base_ref)
    proc = _run_git(ws, ["worktree", "add", "-b", branch_name, str(wt_path), base_commit])
    if proc.returncode != 0:
        raise WorktreeError("Failed to create worktree '{0}': {1}".format(safe_worker, proc.stderr.strip()))

    return {
        "worker_id": safe_worker,
        "base_commit": base_commit,
        "path": str(wt_path),
        "branch": branch_name,
    }


def remove_worktree(
    workspace: Path, worker_id: str, force: bool = False
) -> Dict[str, Any]:
    """Remove a worker's git worktree, protecting uncommitted changes unless force=True."""
    ws = workspace.resolve()
    safe_worker = re.sub(r"[^a-zA-Z0-9_-]", "-", worker_id)
    wt_path = (ws / ".orch" / "worktrees" / safe_worker).resolve()
    if not wt_path.exists():
        raise WorktreeError("Worktree does not exist: {0}".format(wt_path))

    if not force and has_uncommitted_changes(wt_path):
        raise DirtyWorktreeError(
            "Refusing to remove worktree '{0}' with uncommitted changes; commit/stash or pass force=True.".format(
                safe_worker
            )
        )

    cmd = ["worktree", "remove"]
    if force:
        cmd.append("--force")
    cmd.append(str(wt_path))
    proc = _run_git(ws, cmd)
    if proc.returncode != 0:
        raise WorktreeError("Failed to remove worktree '{0}': {1}".format(safe_worker, proc.stderr.strip()))

    return {"removed": True, "worker_id": safe_worker, "path": str(wt_path)}


def commit_id(workspace: Path, ref: str) -> str:
    proc = _run_git(workspace, ["rev-parse", "--verify", "--end-of-options", ref + "^{commit}"])
    if proc.returncode:
        raise WorktreeError("Cannot resolve Git commit: " + ref)
    return proc.stdout.strip()


def checked_out_branch(workspace: Path) -> Optional[str]:
    checked_out = _run_git(workspace, ["symbolic-ref", "--quiet", "HEAD"])
    ref = checked_out.stdout.strip()
    if checked_out.returncode or not ref.startswith("refs/heads/"):
        return None
    return ref[len("refs/heads/"):]


def is_checked_out_branch(workspace: Path, branch: str, commit: str) -> bool:
    return checked_out_branch(workspace) == branch and commit_id(workspace, "refs/heads/" + branch) == commit


def includes_commit(workspace: Path, commit: str, head: str) -> bool:
    return _run_git(workspace, ["merge-base", "--is-ancestor", commit, head]).returncode == 0


def changed_paths(workspace: Path, base: str, head: str) -> List[str]:
    """List both sides of a rename by treating it as delete plus add."""
    proc = subprocess.run(
        ["git", "diff", "--name-only", "--no-renames", "-z", base, head, "--"],
        cwd=str(workspace), capture_output=True, check=False, timeout=20,
    )
    if proc.returncode:
        raise WorktreeError("Could not compare worker commit with its base.")
    return [os.fsdecode(name) for name in proc.stdout.split(b"\0") if name]


def create_integration(workspace: Path, run_id: str, base: str) -> Dict[str, Any]:
    path = workspace / ".orch" / "integration" / run_id
    branch = "orch/integration-" + run_id
    path.parent.mkdir(parents=True, exist_ok=True)
    proc = _run_git(workspace, ["worktree", "add", "-b", branch, str(path), base])
    if proc.returncode:
        raise WorktreeError("Could not create integration worktree: " + proc.stderr.strip())
    return {"path": str(path), "base_commit": base, "branch": branch, "merged": {}}


def integrate_commit(path: Path, commit: str) -> str:
    if has_uncommitted_changes(path):
        raise DirtyWorktreeError("Preserve or commit local changes in the integration worktree before merging.")
    old_head = commit_id(path, "HEAD")
    proc = _run_git(path, ["merge", "--no-edit", "--no-ff", commit])
    if proc.returncode:
        conflicts = _run_git(path, ["diff", "--name-only", "--diff-filter=U"]).stdout.splitlines()
        merge_head = _run_git(path, ["rev-parse", "-q", "--verify", "MERGE_HEAD"])
        if merge_head.returncode == 0:
            abort = _run_git(path, ["merge", "--abort"])
            if abort.returncode or commit_id(path, "HEAD") != old_head:
                raise WorktreeError("Merge stopped and could not restore the integration worktree: " + str(path))
        raise WorktreeError("Integration merge failed in {}: {}".format(path, ", ".join(conflicts) or proc.stderr.strip()))
    return commit_id(path, "HEAD")
