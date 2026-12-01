"""Scope interview lock, four-gate milestone auditing, and compact commander rotation."""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

FOUR_GATES = (
    "spec_conformance",
    "test_integrity",
    "security_and_regressions",
    "handoff_completeness",
)


class TeamworkError(Exception):
    """Base error for milestone teamwork operations."""


class ScopeLockedError(TeamworkError):
    """Raised when attempting to overwrite an immutable scope_lock.json without allow_amend."""


class GateAuditError(TeamworkError):
    """Raised when rotating a milestone with missing or failed gates."""


def _utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _atomic_write_json(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_tw_", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(serialized)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, str(path))
    except Exception:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
        raise


def _read_json(path: Path) -> Dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def lock_scope(
    run_dir: Path, scope_spec: Dict[str, Any], allow_amend: bool = False
) -> Dict[str, Any]:
    """Lock the interview-derived scope specification immutably under run_dir/scope_lock.json."""
    for req in ("goal", "milestones", "in_scope", "out_of_scope"):
        if req not in scope_spec:
            raise TeamworkError("scope_spec missing required field '{0}'.".format(req))

    milestones = list(scope_spec.get("milestones") or [])
    if not milestones:
        raise TeamworkError("scope_spec 'milestones' must be a non-empty list.")

    lock_path = run_dir / "scope_lock.json"
    if lock_path.exists() and not allow_amend:
        raise ScopeLockedError(
            "scope_lock.json already exists at {0}; cannot overwrite without allow_amend=True.".format(
                lock_path
            )
        )

    canonical = json.dumps(scope_spec, sort_keys=True, ensure_ascii=False)
    scope_sha256 = hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    lock_payload: Dict[str, Any] = {
        "schema_version": "1.0.0",
        "locked_at": _utc_now_iso(),
        "scope_sha256": scope_sha256,
        "goal": str(scope_spec["goal"]),
        "milestones": [str(m) for m in milestones],
        "in_scope": list(scope_spec["in_scope"]),
        "out_of_scope": list(scope_spec["out_of_scope"]),
        "acceptance_criteria": list(scope_spec.get("acceptance_criteria") or []),
    }
    _atomic_write_json(lock_path, lock_payload)

    milestones_path = run_dir / "milestones.json"
    if not milestones_path.exists() or allow_amend:
        existing_gates: Dict[str, Any] = {}
        existing_completed: List[str] = []
        if milestones_path.exists():
            prev = _read_json(milestones_path)
            existing_gates = dict(prev.get("gates") or {})
            existing_completed = list(prev.get("completed_milestones") or [])
        m_state: Dict[str, Any] = {
            "schema_version": "1.0.0",
            "current_milestone": lock_payload["milestones"][0],
            "completed_milestones": existing_completed,
            "gates": existing_gates,
        }
        _atomic_write_json(milestones_path, m_state)

    return lock_payload


def load_scope_lock(run_dir: Path) -> Dict[str, Any]:
    lock_path = run_dir / "scope_lock.json"
    if not lock_path.is_file():
        raise TeamworkError("scope_lock.json not found in {0}".format(run_dir))
    return _read_json(lock_path)


def _load_or_init_milestones(run_dir: Path) -> Dict[str, Any]:
    path = run_dir / "milestones.json"
    if path.is_file():
        return _read_json(path)
    return {
        "schema_version": "1.0.0",
        "current_milestone": None,
        "completed_milestones": [],
        "gates": {},
    }


def record_gate_verdict(
    run_dir: Path,
    milestone_id: str,
    gate: str,
    passed: bool,
    reviewer: str,
    evidence_ref: str = "",
    notes: str = "",
) -> Dict[str, Any]:
    """Record an independent gate audit verdict for a milestone."""
    if gate not in FOUR_GATES:
        raise TeamworkError(
            "Unknown gate '{0}'. Expected one of: {1}".format(gate, ", ".join(FOUR_GATES))
        )
    if not milestone_id:
        raise TeamworkError("milestone_id is required.")
    if not reviewer:
        raise TeamworkError("reviewer identity is required.")

    verdict: Dict[str, Any] = {
        "milestone_id": milestone_id,
        "gate": gate,
        "passed": bool(passed),
        "reviewer": reviewer,
        "evidence_ref": evidence_ref,
        "notes": notes,
        "recorded_at": _utc_now_iso(),
    }

    gates_log = run_dir / "gates.jsonl"
    gates_log.parent.mkdir(parents=True, exist_ok=True)
    with gates_log.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(verdict, ensure_ascii=False) + "\n")
        handle.flush()

    m_state = _load_or_init_milestones(run_dir)
    m_gates = m_state.setdefault("gates", {}).setdefault(milestone_id, {})
    m_gates[gate] = verdict
    _atomic_write_json(run_dir / "milestones.json", m_state)
    return verdict


def check_milestone_gates(run_dir: Path, milestone_id: str) -> Dict[str, Any]:
    """Check whether all four independent gates passed for milestone_id."""
    m_state = _load_or_init_milestones(run_dir)
    verdicts = dict((m_state.get("gates") or {}).get(milestone_id) or {})

    missing: List[str] = []
    failed: List[str] = []
    for gate in FOUR_GATES:
        entry = verdicts.get(gate)
        if not isinstance(entry, dict):
            missing.append(gate)
        elif entry.get("passed") is not True:
            failed.append(gate)

    return {
        "milestone_id": milestone_id,
        "all_passed": len(missing) == 0 and len(failed) == 0,
        "missing_gates": missing,
        "failed_gates": failed,
        "verdicts": verdicts,
    }


def rotate_milestone(
    run_dir: Path,
    run_id: str,
    milestone_id: str,
    summary: str,
    completed_steps: List[str],
    remaining_steps: List[str],
    modified_files: List[str],
    evidence_refs: Optional[List[Dict[str, Any]]] = None,
    negative_constraints: Optional[List[str]] = None,
    next_milestone: Optional[str] = None,
) -> Dict[str, Any]:
    """Verify all four gates passed, emit compact handoff.schema.json payload, and advance milestone."""
    gate_report = check_milestone_gates(run_dir, milestone_id)
    if not gate_report["all_passed"]:
        raise GateAuditError(
            "Cannot rotate milestone '{0}': missing_gates={1}, failed_gates={2}.".format(
                milestone_id, gate_report["missing_gates"], gate_report["failed_gates"]
            )
        )

    resolved_next = next_milestone
    if resolved_next is None and (run_dir / "scope_lock.json").is_file():
        scope = load_scope_lock(run_dir)
        ms_list = list(scope.get("milestones") or [])
        if milestone_id in ms_list:
            idx = ms_list.index(milestone_id)
            if idx + 1 < len(ms_list):
                resolved_next = ms_list[idx + 1]

    to_phase = "PLANNING" if resolved_next else "COMPLETED"
    handoff: Dict[str, Any] = {
        "schema_version": "1.0.0",
        "run_id": run_id,
        "from_phase": "REVIEWING",
        "to_phase": to_phase,
        "timestamp": _utc_now_iso(),
        "status": "approved",
        "trigger": None,
        "summary": summary,
        "completed_steps": list(completed_steps),
        "remaining_steps": list(remaining_steps),
        "modified_files": list(modified_files),
        "evidence_refs": list(evidence_refs or []),
        "blockers": [],
        "negative_constraints": list(negative_constraints or []),
    }

    handoff_path = run_dir / "handoffs" / "{0}.json".format(milestone_id)
    _atomic_write_json(handoff_path, handoff)

    m_state = _load_or_init_milestones(run_dir)
    completed = list(m_state.get("completed_milestones") or [])
    if milestone_id not in completed:
        completed.append(milestone_id)
    m_state["completed_milestones"] = completed
    m_state["current_milestone"] = resolved_next
    _atomic_write_json(run_dir / "milestones.json", m_state)

    return {
        "handoff_path": str(handoff_path),
        "handoff": handoff,
        "current_milestone": resolved_next,
        "completed_milestones": completed,
    }
