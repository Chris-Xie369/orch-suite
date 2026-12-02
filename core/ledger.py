"""Deterministic run ledger, mode mutex lock, escalation counters, and hard circuit breakers."""

from __future__ import annotations

import contextlib
import datetime
import json
import os
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None  # type: ignore

try:
    import msvcrt
except ImportError:  # pragma: no cover - POSIX fallback
    msvcrt = None  # type: ignore

SCHEMA_VERSION = "1.0.0"

VALID_MODES = (
    "orch-loop",
    "orch-boost",
    "orch-swarm",
    "orch-teamwork",
)

VALID_PHASES = (
    "PLANNING",
    "EXECUTING",
    "REPLAN_REQUIRED",
    "REVIEWING",
    "COMPLETED",
    "HALTED",
)

TERMINAL_PHASES = ("COMPLETED", "HALTED")
READ_ONLY_PHASES = ("PLANNING", "REPLAN_REQUIRED", "REVIEWING")

VALID_TRIGGERS = (
    "consecutive_failures",
    "scope_drift",
    "decision_ambiguity",
    "integrity_violation",
    "budget_or_stall",
)

VALID_INTEGRITY_MODES = (
    "development",
    "demo",
    "benchmark",
)

DEFAULT_LIMITS: Dict[str, int] = {
    "max_consecutive_failures": 2,
    "max_escalations": 3,
    "max_challenge_rounds": 3,
    "max_verifier_rejections": 2,
    "max_steps_per_execution": 15,
}

ALLOWED_TRANSITIONS: Dict[str, Tuple[str, ...]] = {}
# Populated below using tuple literals for Python 3.8+ clarity
ALLOWED_TRANSITIONS = {
    "PLANNING": ("EXECUTING", "HALTED"),
    "EXECUTING": ("REPLAN_REQUIRED", "REVIEWING", "HALTED"),
    "REPLAN_REQUIRED": ("PLANNING", "HALTED"),
    "REVIEWING": ("COMPLETED", "PLANNING", "REPLAN_REQUIRED", "HALTED"),
    "COMPLETED": (),
    "HALTED": (),
}

REQUIRED_STATE_KEYS = (
    "schema_version",
    "run_id",
    "workspace_root",
    "created_at",
    "updated_at",
    "active_mode",
    "phase",
    "integrity_mode",
    "counters",
    "limits",
    "circuit_breaker",
    "escalation_history",
)


class LedgerError(Exception):
    """Base error for run ledger operations."""


class ModeConflictError(LedgerError):
    """Raised when initializing a run while another active run holds the mutex lock."""


class CircuitBreakerTrippedError(LedgerError):
    """Raised when an operation is blocked because a hard circuit breaker tripped."""


class InvalidTransitionError(LedgerError):
    """Raised on an illegal state machine transition."""


class RunNotFoundError(LedgerError):
    """Raised when no active run or requested run ID exists."""


class CorruptedLedgerError(LedgerError):
    """Raised when active_run.json or state.json is malformed or incomplete."""


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp with Z suffix."""
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _atomic_write_json(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(payload, indent=2, sort_keys=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(serialized)
            handle.flush()
            os.fsync(handle.fileno())
        for attempt in range(5):
            try:
                os.replace(tmp_name, str(path))
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.02)
    except Exception:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
        raise


def _append_jsonl(path: Path, record: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False) + "\n"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(line)
        handle.flush()


@contextlib.contextmanager
def _orch_lock(orch_dir: Path) -> Iterator[None]:
    orch_dir.mkdir(parents=True, exist_ok=True)
    lock_path = orch_dir / ".ledger.lock"
    handle = lock_path.open("a+b")
    locked_win = False
    try:
        if msvcrt is not None:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            deadline = time.monotonic() + 15.0
            while True:
                handle.seek(0)
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    locked_win = True
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.01)
        elif fcntl is not None:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        if locked_win and msvcrt is not None:
            try:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
        elif fcntl is not None:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        handle.close()


def find_workspace_orch_root(cwd: Optional[str] = None) -> Optional[Path]:
    """Walk up from cwd to find the workspace root containing .orch/active_run.json."""
    current = Path(cwd or os.getcwd()).resolve()
    if current.is_file():
        current = current.parent
    while True:
        if (current / ".orch" / "active_run.json").exists():
            return current
        if (current / ".git").exists() or current.parent == current:
            return None
        current = current.parent


def _validate_state_shape(state: Any) -> Dict[str, Any]:
    if not isinstance(state, dict):
        raise CorruptedLedgerError("Ledger state must be a JSON object.")
    for key in REQUIRED_STATE_KEYS:
        if key not in state:
            raise CorruptedLedgerError("Ledger state missing required key: {0}".format(key))
    if state.get("active_mode") not in VALID_MODES:
        raise CorruptedLedgerError("Invalid active_mode in ledger state.")
    if state.get("phase") not in VALID_PHASES:
        raise CorruptedLedgerError("Invalid phase in ledger state.")
    if state.get("integrity_mode") not in VALID_INTEGRITY_MODES:
        raise CorruptedLedgerError("Invalid integrity_mode in ledger state.")
    if not isinstance(state.get("counters"), dict) or not isinstance(state.get("limits"), dict):
        raise CorruptedLedgerError("Ledger counters and limits must be JSON objects.")
    if not isinstance(state.get("circuit_breaker"), dict):
        raise CorruptedLedgerError("Ledger circuit_breaker must be a JSON object.")
    return state


def _read_json_strict(path: Path, label: str) -> Dict[str, Any]:
    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except Exception as exc:
        raise CorruptedLedgerError("Failed to parse {0} at {1}: {2}".format(label, path, exc))
    if not isinstance(data, dict):
        raise CorruptedLedgerError("{0} at {1} is not a JSON object.".format(label, path))
    return data


class RunLedger:
    """Manages state transitions, counters, and circuit breakers for a single run."""

    def __init__(self, workspace_root: Path, run_id: str) -> None:
        self.workspace_root = workspace_root.resolve()
        self.orch_dir = self.workspace_root / ".orch"
        self.run_id = run_id
        self.run_dir = self.orch_dir / "runs" / run_id
        self.state_path = self.run_dir / "state.json"
        self.events_path = self.run_dir / "events.jsonl"
        self.active_path = self.orch_dir / "active_run.json"

    def load(self) -> Dict[str, Any]:
        if not self.state_path.exists():
            raise RunNotFoundError("Run state not found: {0}".format(self.state_path))
        state = _read_json_strict(self.state_path, "state.json")
        return _validate_state_shape(state)

    def _save(self, state: Dict[str, Any]) -> Dict[str, Any]:
        state["updated_at"] = utc_now_iso()
        _atomic_write_json(self.state_path, state)
        if self.active_path.exists():
            try:
                active = _read_json_strict(self.active_path, "active_run.json")
            except CorruptedLedgerError:
                active = {}
            if active.get("run_id") == self.run_id:
                active["phase"] = state["phase"]
                active["updated_at"] = state["updated_at"]
                _atomic_write_json(self.active_path, active)
        return state

    def _log_event(self, event_type: str, payload: Optional[Dict[str, Any]] = None) -> None:
        entry: Dict[str, Any] = {
            "timestamp": utc_now_iso(),
            "run_id": self.run_id,
            "event": event_type,
        }
        if payload:
            entry["data"] = payload
        _append_jsonl(self.events_path, entry)

    def assert_mode(self, expected_mode: str) -> Dict[str, Any]:
        state = self.load()
        actual = state["active_mode"]
        if actual != expected_mode:
            raise ModeConflictError(
                "Active run '{0}' holds mode '{1}', cannot run '{2}'.".format(
                    self.run_id, actual, expected_mode
                )
            )
        return state

    def update_scope(
        self,
        plan_path: Optional[str] = None,
        allowed_write_paths: Optional[List[str]] = None,
        locked_tests: Optional[List[str]] = None,
        negative_constraints: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        with _orch_lock(self.orch_dir):
            state = self.load()
            if plan_path is not None:
                state["plan_path"] = plan_path
            if allowed_write_paths is not None:
                state["allowed_write_paths"] = list(allowed_write_paths)
            if locked_tests is not None:
                state["locked_tests"] = list(locked_tests)
            if negative_constraints is not None:
                state["negative_constraints"] = list(negative_constraints)
            self._log_event(
                "scope_updated",
                {
                    "plan_path": state["plan_path"],
                    "allowed_write_paths": state["allowed_write_paths"],
                    "locked_tests": state["locked_tests"],
                },
            )
            return self._save(state)

    def transition_phase(self, target_phase: str, reason: str = "") -> Dict[str, Any]:
        if target_phase not in VALID_PHASES:
            raise InvalidTransitionError("Unknown phase: {0}".format(target_phase))
        with _orch_lock(self.orch_dir):
            state = self.load()
            current = state["phase"]
            if state["circuit_breaker"].get("tripped") or current == "HALTED":
                raise CircuitBreakerTrippedError(
                    "Run '{0}' is HALTED: {1}".format(
                        self.run_id, state["circuit_breaker"].get("reason") or "circuit breaker tripped"
                    )
                )
            allowed = ALLOWED_TRANSITIONS.get(current, ())
            if target_phase not in allowed:
                raise InvalidTransitionError(
                    "Illegal transition from '{0}' to '{1}' (allowed: {2}).".format(
                        current, target_phase, ", ".join(allowed) or "none"
                    )
                )
            state["phase"] = target_phase
            if current == "PLANNING" and target_phase == "EXECUTING":
                state["counters"]["execution_steps"] = 0
                state["counters"]["consecutive_failures"] = 0
            self._log_event(
                "phase_transition",
                {"from_phase": current, "to_phase": target_phase, "reason": reason},
            )
            return self._save(state)

    def _trip_circuit_breaker(
        self, state: Dict[str, Any], trigger: str, reason: str
    ) -> Dict[str, Any]:
        now = utc_now_iso()
        state["phase"] = "HALTED"
        state["circuit_breaker"] = {
            "tripped": True,
            "reason": reason,
            "trigger": trigger,
            "tripped_at": now,
        }
        self._log_event(
            "circuit_breaker_tripped",
            {"trigger": trigger, "reason": reason, "counters": dict(state["counters"])},
        )
        return self._save(state)

    def trigger_replan(
        self,
        trigger: str,
        reason: str,
        details: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        if trigger not in VALID_TRIGGERS:
            raise LedgerError(
                "Unknown replan trigger '{0}'. Must be one of: {1}".format(
                    trigger, ", ".join(VALID_TRIGGERS)
                )
            )
        with _orch_lock(self.orch_dir):
            state = self.load()
            if state["circuit_breaker"].get("tripped") or state["phase"] == "HALTED":
                raise CircuitBreakerTrippedError(
                    "Run '{0}' is already HALTED.".format(self.run_id)
                )
            from_phase = state["phase"]
            state["counters"]["escalations"] += 1
            esc_num = state["counters"]["escalations"]
            entry: Dict[str, Any] = {
                "escalation_number": esc_num,
                "trigger": trigger,
                "reason": reason,
                "from_phase": from_phase,
                "timestamp": utc_now_iso(),
            }
            if details:
                entry["details"] = details
            state["escalation_history"].append(entry)
            self._log_event("replan_triggered", entry)

            max_esc = int(state["limits"]["max_escalations"])
            if esc_num >= max_esc:
                return self._trip_circuit_breaker(
                    state,
                    trigger,
                    "Hard circuit breaker tripped: escalations reached {0}/{1} on trigger '{2}' ({3}).".format(
                        esc_num, max_esc, trigger, reason
                    ),
                )

            if state["phase"] != "COMPLETED":
                state["phase"] = "REPLAN_REQUIRED"
            return self._save(state)

    def record_step(self, tool_name: str = "", summary: str = "") -> Dict[str, Any]:
        with _orch_lock(self.orch_dir):
            state = self.load()
            if state["circuit_breaker"].get("tripped") or state["phase"] == "HALTED":
                return state
            state["counters"]["execution_steps"] += 1
            steps = state["counters"]["execution_steps"]
            max_steps = int(state["limits"]["max_steps_per_execution"])
            self._log_event(
                "execution_step",
                {"step": steps, "tool": tool_name, "summary": summary},
            )
            state = self._save(state)
        if steps >= max_steps and state["phase"] == "EXECUTING":
            return self.trigger_replan(
                "budget_or_stall",
                "Execution step budget reached ({0}/{1}) without completion.".format(
                    steps, max_steps
                ),
                details={"tool": tool_name, "steps": steps},
            )
        return state

    def record_tool_result(
        self, success: bool, command: str = "", error: str = ""
    ) -> Dict[str, Any]:
        with _orch_lock(self.orch_dir):
            state = self.load()
            if state["circuit_breaker"].get("tripped") or state["phase"] == "HALTED":
                return state
            if success:
                state["counters"]["consecutive_failures"] = 0
                self._log_event("tool_succeeded", {"command": command})
                return self._save(state)

            state["counters"]["consecutive_failures"] += 1
            failures = state["counters"]["consecutive_failures"]
            max_failures = int(state["limits"]["max_consecutive_failures"])
            self._log_event(
                "tool_failed",
                {
                    "consecutive_failures": failures,
                    "command": command,
                    "error": error[:500],
                },
            )
            if failures >= max_failures:
                state["counters"]["consecutive_failures"] = 0
            state = self._save(state)

        if not success and failures >= max_failures:
            return self.trigger_replan(
                "consecutive_failures",
                "Consecutive failures reached {0}/{1} (last error: {2}).".format(
                    failures, max_failures, error[:200] or "unknown error"
                ),
                details={"command": command, "failures": failures},
            )
        return state

    def record_challenge_round(self, reason: str = "") -> Dict[str, Any]:
        with _orch_lock(self.orch_dir):
            state = self.load()
            if state["circuit_breaker"].get("tripped") or state["phase"] == "HALTED":
                raise CircuitBreakerTrippedError("Run '{0}' is already HALTED.".format(self.run_id))
            state["counters"]["challenge_rounds"] += 1
            rounds = state["counters"]["challenge_rounds"]
            max_rounds = int(state["limits"]["max_challenge_rounds"])
            self._log_event("challenge_round", {"round": rounds, "reason": reason})
            if rounds >= max_rounds:
                return self._trip_circuit_breaker(
                    state,
                    "max_challenge_rounds",
                    "Hard circuit breaker tripped: challenge_rounds reached {0}/{1} ({2}).".format(
                        rounds, max_rounds, reason
                    ),
                )
            return self._save(state)

    def record_verifier_rejection(self, reason: str = "") -> Dict[str, Any]:
        with _orch_lock(self.orch_dir):
            state = self.load()
            if state["circuit_breaker"].get("tripped") or state["phase"] == "HALTED":
                raise CircuitBreakerTrippedError("Run '{0}' is already HALTED.".format(self.run_id))
            state["counters"]["verifier_rejections"] += 1
            rejections = state["counters"]["verifier_rejections"]
            max_rej = int(state["limits"]["max_verifier_rejections"])
            self._log_event("verifier_rejection", {"rejection": rejections, "reason": reason})
            if rejections >= max_rej:
                return self._trip_circuit_breaker(
                    state,
                    "max_verifier_rejections",
                    "Hard circuit breaker tripped: verifier_rejections reached {0}/{1} ({2}).".format(
                        rejections, max_rej, reason
                    ),
                )
            return self._save(state)

    def update_verification(self, verification: Dict[str, Any]) -> Dict[str, Any]:
        with _orch_lock(self.orch_dir):
            state = self.load()
            state["latest_verification"] = {
                "command": verification.get("command", ""),
                "exit_code": int(verification.get("exit_code", 1)),
                "passed": bool(verification.get("exit_code", 1) == 0),
                "stdout_sha256": verification.get("stdout_sha256", ""),
                "stderr_sha256": verification.get("stderr_sha256", ""),
                "recorded_at": verification.get("recorded_at") or utc_now_iso(),
            }
            self._log_event("verification_recorded", state["latest_verification"])
            return self._save(state)

    def close_run(
        self, status: str = "COMPLETED", reason: str = "", clear_active: bool = True
    ) -> Dict[str, Any]:
        if status not in TERMINAL_PHASES:
            raise LedgerError("Close status must be COMPLETED or HALTED.")
        with _orch_lock(self.orch_dir):
            state = self.load()
            state["phase"] = status
            if status == "HALTED" and not state["circuit_breaker"].get("tripped"):
                state["circuit_breaker"] = {
                    "tripped": True,
                    "reason": reason or "Run manually halted.",
                    "trigger": None,
                    "tripped_at": utc_now_iso(),
                }
            self._log_event("run_closed", {"status": status, "reason": reason})
            state = self._save(state)
            if clear_active and self.active_path.exists():
                try:
                    active = _read_json_strict(self.active_path, "active_run.json")
                except CorruptedLedgerError:
                    active = {"run_id": self.run_id}
                if active.get("run_id") == self.run_id:
                    self.active_path.unlink()
            return state

    def get_diagnostic_report(self) -> Dict[str, Any]:
        state = self.load()
        report: Dict[str, Any] = {
            "run_id": state["run_id"],
            "active_mode": state["active_mode"],
            "phase": state["phase"],
            "integrity_mode": state["integrity_mode"],
            "counters": state["counters"],
            "limits": state["limits"],
            "circuit_breaker": state["circuit_breaker"],
            "escalation_history": state["escalation_history"],
            "latest_verification": state["latest_verification"],
        }
        if state.get("model_config") is not None:
            report["model_config"] = state["model_config"]
        return report


def init_run(
    workspace: str,
    mode: str,
    run_id: Optional[str] = None,
    integrity_mode: str = "development",
    locked_tests: Optional[List[str]] = None,
    allowed_write_paths: Optional[List[str]] = None,
    negative_constraints: Optional[List[str]] = None,
    limits: Optional[Dict[str, int]] = None,
    model_config: Optional[Dict[str, Any]] = None,
) -> RunLedger:
    """Initialize a new orchestration run while enforcing the active_mode mutex lock."""
    if mode not in VALID_MODES:
        raise LedgerError("Invalid mode '{0}'. Expected one of: {1}".format(mode, ", ".join(VALID_MODES)))
    if integrity_mode not in VALID_INTEGRITY_MODES:
        raise LedgerError(
            "Invalid integrity_mode '{0}'. Expected one of: {1}".format(
                integrity_mode, ", ".join(VALID_INTEGRITY_MODES)
            )
        )

    ws_root = Path(workspace).resolve()
    orch_dir = ws_root / ".orch"
    active_path = orch_dir / "active_run.json"

    with _orch_lock(orch_dir):
        if active_path.exists():
            active = _read_json_strict(active_path, "active_run.json")
            existing_id = active.get("run_id")
            if not existing_id:
                raise CorruptedLedgerError("active_run.json missing run_id.")
            existing_ledger = RunLedger(ws_root, str(existing_id))
            existing_state = existing_ledger.load()
            existing_phase = existing_state["phase"]
            if existing_phase == "HALTED" or existing_state["circuit_breaker"].get("tripped"):
                raise CircuitBreakerTrippedError(
                    "Active run '{0}' is HALTED. Inspect diagnostics and clear explicitly before starting a new run.".format(
                        existing_id
                    )
                )
            if existing_phase != "COMPLETED":
                raise ModeConflictError(
                    "Active run '{0}' (mode '{1}', phase '{2}') holds the mutex lock.".format(
                        existing_id, existing_state["active_mode"], existing_phase
                    )
                )

        new_run_id = run_id or "{0}-{1}".format(
            datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d%H%M%S"),
            uuid.uuid4().hex[:6],
        )
        merged_limits = dict(DEFAULT_LIMITS)
        if limits:
            for k, v in limits.items():
                if k in merged_limits:
                    merged_limits[k] = int(v)

        now = utc_now_iso()
        state: Dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "run_id": new_run_id,
            "workspace_root": str(ws_root),
            "created_at": now,
            "updated_at": now,
            "active_mode": mode,
            "phase": "PLANNING",
            "integrity_mode": integrity_mode,
            "plan_path": None,
            "locked_tests": list(locked_tests or []),
            "allowed_write_paths": list(allowed_write_paths or []),
            "negative_constraints": list(negative_constraints or []),
            "counters": {
                "consecutive_failures": 0,
                "escalations": 0,
                "challenge_rounds": 0,
                "verifier_rejections": 0,
                "execution_steps": 0,
            },
            "limits": merged_limits,
            "circuit_breaker": {
                "tripped": False,
                "reason": None,
                "trigger": None,
                "tripped_at": None,
            },
            "escalation_history": [],
            "latest_verification": None,
        }
        if model_config is not None:
            state["model_config"] = model_config

        ledger = RunLedger(ws_root, new_run_id)
        _atomic_write_json(ledger.state_path, state)
        _atomic_write_json(
            active_path,
            {
                "run_id": new_run_id,
                "active_mode": mode,
                "phase": "PLANNING",
                "updated_at": now,
            },
        )
        init_payload: Dict[str, Any] = {
            "active_mode": mode,
            "integrity_mode": integrity_mode,
            "locked_tests": state["locked_tests"],
            "allowed_write_paths": state["allowed_write_paths"],
        }
        if model_config is not None:
            init_payload["model_config"] = model_config
        ledger._log_event("run_initialized", init_payload)
        return ledger


def load_active_run(cwd: Optional[str] = None) -> Optional[RunLedger]:
    """Locate and load the active RunLedger for cwd, or return None if none exists."""
    ws_root = find_workspace_orch_root(cwd)
    if ws_root is None:
        return None
    active_path = ws_root / ".orch" / "active_run.json"
    active = _read_json_strict(active_path, "active_run.json")
    run_id = active.get("run_id")
    if not isinstance(run_id, str) or not run_id:
        raise CorruptedLedgerError("active_run.json missing valid run_id.")
    ledger = RunLedger(ws_root, run_id)
    ledger.load()
    return ledger
