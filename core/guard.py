"""Unified lifecycle policy engine and four-host hook wire-protocol adapter."""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from core import evidence, ledger, worktree  # noqa: E402

SUPPORTED_HOSTS = ("antigravity", "claude-code", "codex", "hermes")
SUPPORTED_EVENTS = (
    "PreToolUse",
    "PostToolUse",
    "Stop",
    "UserPromptSubmit",
    "PreInvocation",
)

WRITE_TOOL_NAMES = frozenset(
    {
        "write_file",
        "edit_file",
        "replace_file_content",
        "multi_replace_file_content",
        "delete_file",
        "create_file",
        "write",
        "edit",
        "multiedit",
        "notebookedit",
        "apply_patch",
        "patch_file",
        "file_write",
        "file_edit",
    }
)

SHELL_TOOL_NAMES = frozenset(
    {
        "run_command",
        "bash",
        "shell",
        "exec_command",
        "terminal",
        "execute_command",
        "powershell",
        "pwsh",
        "cmd",
    }
)

MUTATING_SHELL_PATTERNS = (
    re.compile(
        r"(?:^|(?:[;&|]|[\"'])\s*)(rm|mv|cp|mkdir|rmdir|touch|chmod|chown|truncate|dd|tee)\b"
    ),
    re.compile(
        r"(?:^|(?:[;&|]|[\"'])\s*)(del|erase|rd|md|move|copy|xcopy|robocopy|ren|rename)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(Set-Content|Add-Content|Out-File|Remove-Item|Move-Item|Copy-Item|New-Item|Clear-Content|Rename-Item)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bsed\s+-[a-zA-Z]*i\b"),
    re.compile(r"\bperl\s+-[a-zA-Z]*i\b"),
    re.compile(r"(?:^|[^0-9])>{1,2}\s*[^\s&]"),
    re.compile(r"<<-?\s*['\"]?[A-Za-z0-9_]+"),
    re.compile(
        r"\bgit\s+(commit|reset|checkout|clean|rebase|merge|apply|am|push|stash\s+(?:drop|pop|apply|clear))\b"
    ),
    re.compile(r"\bapply_patch\b"),
    re.compile(r"\bopen\s*\([^)]*['\"][wax+]['\"]"),
)

ORCHCTL_RE = re.compile(
    r"^\s*(?:(?:python3?(?:\.\d+)?|py(?:\s+-3(?:\.\d+)?)?)\s+)?(?:[^\s]*[/\\])?orchctl\.py\b"
)


class GuardDecision:
    """Normalized internal policy decision translated into host-specific wire payloads."""

    def __init__(
        self,
        allowed: bool,
        reason: str,
        action: Optional[str] = None,
        replan_trigger: Optional[str] = None,
        injected_context: Optional[str] = None,
    ) -> None:
        self.allowed = allowed
        self.reason = reason
        self.action = action or ("allow" if allowed else "deny")
        self.replan_trigger = replan_trigger
        self.injected_context = injected_context


def normalize_event_name(event: str) -> str:
    """Map host-specific event aliases to canonical logical event names."""
    if event == "PreInvocation":
        return "UserPromptSubmit"
    return event


def _extract_tool_name(raw: Dict[str, Any]) -> str:
    tool_call = raw.get("toolCall")
    if isinstance(tool_call, dict) and tool_call.get("name"):
        return str(tool_call["name"])
    for key in ("tool_name", "toolName", "name", "tool"):
        val = raw.get(key)
        if isinstance(val, str) and val:
            return val
    return ""


def _extract_tool_args(raw: Dict[str, Any]) -> Dict[str, Any]:
    tool_call = raw.get("toolCall")
    if isinstance(tool_call, dict) and isinstance(tool_call.get("args"), dict):
        return dict(tool_call["args"])
    for key in ("tool_input", "toolInput", "args", "arguments", "input"):
        val = raw.get(key)
        if isinstance(val, dict):
            return dict(val)
    return {}


def _extract_command(args: Dict[str, Any], raw: Dict[str, Any]) -> str:
    for container in (args, raw):
        for key in ("CommandLine", "command", "cmd", "script"):
            val = container.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return ""


def _extract_target_path(args: Dict[str, Any], raw: Dict[str, Any]) -> str:
    for container in (args, raw):
        for key in (
            "Path",
            "path",
            "TargetFile",
            "target_file",
            "file_path",
            "filePath",
            "filename",
        ):
            val = container.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return ""


def _extract_error_and_success(raw: Dict[str, Any]) -> Tuple[bool, str]:
    err = raw.get("error")
    if isinstance(err, str) and err.strip():
        return False, err.strip()
    if err and isinstance(err, dict):
        return False, json.dumps(err)

    tool_resp = raw.get("tool_response") or raw.get("toolResponse") or raw.get("result")
    if isinstance(tool_resp, dict):
        if tool_resp.get("isError") is True or tool_resp.get("success") is False:
            msg = str(tool_resp.get("error") or tool_resp.get("stderr") or "tool reported failure")
            return False, msg
        exit_code = tool_resp.get("exit_code")
        if exit_code is None:
            exit_code = tool_resp.get("exitCode")
        if isinstance(exit_code, int) and exit_code != 0:
            msg = str(tool_resp.get("stderr") or "exit status {0}".format(exit_code))
            return False, msg

    exit_code_top = raw.get("exit_code")
    if exit_code_top is None:
        exit_code_top = raw.get("exitCode")
    if isinstance(exit_code_top, int) and exit_code_top != 0:
        return False, "exit status {0}".format(exit_code_top)

    if raw.get("success") is False:
        return False, "tool execution failed"
    return True, ""


def parse_host_payload(
    host: str, event: str, raw_payload: Dict[str, Any], cwd_override: Optional[str] = None
) -> Dict[str, Any]:
    """Normalize Antigravity, Claude Code, Codex, and Hermes payloads into one structure."""
    if host not in SUPPORTED_HOSTS:
        raise ValueError("Unsupported host: {0}".format(host))
    canonical_event = normalize_event_name(event)
    if canonical_event not in ("PreToolUse", "PostToolUse", "Stop", "UserPromptSubmit"):
        raise ValueError("Unsupported hook event: {0}".format(event))

    cwd = cwd_override or raw_payload.get("cwd")
    if not cwd:
        ws_paths = raw_payload.get("workspacePaths")
        if isinstance(ws_paths, list) and ws_paths:
            cwd = str(ws_paths[0])
    if not cwd:
        cwd = os.getcwd()

    args = _extract_tool_args(raw_payload)
    tool_name = _extract_tool_name(raw_payload)
    command = _extract_command(args, raw_payload)
    target_path = _extract_target_path(args, raw_payload)
    success, error_text = _extract_error_and_success(raw_payload)
    continuation_active = bool(
        raw_payload.get("continuationActive")
        or raw_payload.get("stop_hook_active")
        or raw_payload.get("stopHookActive")
    )
    prompt = str(
        raw_payload.get("prompt")
        or raw_payload.get("lastUserInput")
        or raw_payload.get("userMessage")
        or ""
    )

    return {
        "host": host,
        "raw_event": event,
        "event": canonical_event,
        "cwd": str(cwd),
        "tool_name": tool_name,
        "tool_args": args,
        "command": command,
        "target_path": target_path,
        "success": success,
        "error": error_text,
        "continuation_active": continuation_active,
        "prompt": prompt,
        "worker_id": str(raw_payload.get("worker_id") or os.environ.get("ORCH_WORKER_ID") or "").strip(),
    }


def _is_mutating_tool(tool_name: str, command: str) -> bool:
    norm_tool = tool_name.strip().lower()
    if norm_tool in WRITE_TOOL_NAMES:
        return True
    if norm_tool in SHELL_TOOL_NAMES or (not norm_tool and command):
        if not command:
            return False
        if ORCHCTL_RE.match(command):
            return False
        for pattern in MUTATING_SHELL_PATTERNS:
            if pattern.search(command):
                return True
    return False


def _strip_dot_slash(value: str) -> str:
    value = value.replace("\\", "/")
    while value.startswith("./"):
        value = value[2:]
    return value


def _normalize_rel_path(workspace_root: Path, raw_path: str) -> str:
    ws_resolved = workspace_root.resolve()
    norm_raw = raw_path.replace("\\", "/")
    candidate = Path(norm_raw)
    if candidate.is_absolute():
        resolved = candidate.resolve()
    else:
        resolved = (ws_resolved / candidate).resolve()
    try:
        return _strip_dot_slash(resolved.relative_to(ws_resolved).as_posix())
    except ValueError:
        return resolved.as_posix()


def _path_matches_any(rel_path: str, patterns: List[str]) -> bool:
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


def _is_orch_internal_path(rel_path: str) -> bool:
    norm = _strip_dot_slash(rel_path)
    if norm.startswith(".orch/worktrees/"):
        return False
    return norm == ".orch" or norm.startswith(".orch/")


def _unwrap_worktree_rel_path(rel_path: str) -> str:
    norm = _strip_dot_slash(rel_path)
    prefix = ".orch/worktrees/"
    if norm.startswith(prefix):
        rest = norm[len(prefix) :]
        if "/" in rest:
            return rest.split("/", 1)[1]
    return norm


def evaluate_policy(norm_event: Dict[str, Any]) -> GuardDecision:
    """Evaluate deterministic orchestration guard rules for a normalized hook event."""
    cwd = norm_event["cwd"]
    event = norm_event["event"]

    try:
        run_ledger = ledger.load_active_run(cwd)
    except ledger.CorruptedLedgerError as exc:
        return GuardDecision(
            allowed=False,
            action="deny",
            reason="Fail-closed: corrupted orchestration ledger ({0}).".format(exc),
        )

    if run_ledger is None:
        return GuardDecision(
            allowed=True,
            action="allow",
            reason="No active orch-suite run; allowing explicitly.",
        )

    try:
        state = run_ledger.load()
    except ledger.LedgerError as exc:
        return GuardDecision(
            allowed=False,
            action="deny",
            reason="Fail-closed: unable to load active run state ({0}).".format(exc),
        )

    phase = state["phase"]
    cb = state["circuit_breaker"]
    ws_root = Path(state["workspace_root"]).resolve()
    locked_tests = list(state.get("locked_tests") or [])
    allowed_write_paths = list(state.get("allowed_write_paths") or [])
    integrity_mode = str(state.get("integrity_mode") or "development")
    neg_constraints = list(state.get("negative_constraints") or [])

    if cb.get("tripped") or phase == "HALTED":
        reason = cb.get("reason") or "Hard circuit breaker tripped; run is HALTED."
        if event == "Stop":
            return GuardDecision(
                allowed=True,
                action="allow",
                reason="Allowing stop because run is HALTED: {0}".format(reason),
            )
        if event == "PreToolUse":
            if _is_mutating_tool(norm_event["tool_name"], norm_event["command"]):
                return GuardDecision(
                    allowed=False,
                    action="deny",
                    reason="Blocked: run '{0}' is HALTED ({1}).".format(
                        state["run_id"], reason
                    ),
                )
            return GuardDecision(
                allowed=True,
                action="allow",
                reason="Read-only inspection allowed while run is HALTED.",
            )
        return GuardDecision(
            allowed=False,
            action="deny",
            reason="Blocked: run '{0}' is HALTED ({1}).".format(state["run_id"], reason),
        )

    if event == "UserPromptSubmit":
        summary = "Active orch-suite run '{0}' (mode={1}, phase={2}, escalations={3}/{4}".format(
            state["run_id"],
            state["active_mode"],
            phase,
            state["counters"]["escalations"],
            state["limits"]["max_escalations"],
        )
        if state["active_mode"] == "orch-boost":
            summary += ", challenge_rounds={0}/{1}".format(
                state["counters"]["challenge_rounds"],
                state["limits"]["max_challenge_rounds"],
            )
        summary += ")."
        if neg_constraints:
            summary += " Constraints: " + "; ".join(neg_constraints[:5])
        return GuardDecision(
            allowed=True,
            action="allow",
            reason="Active run context injected.",
            injected_context=summary,
        )

    if event == "PreToolUse":
        tool_name = norm_event["tool_name"]
        command = norm_event["command"]
        target_raw = norm_event["target_path"]
        mutating = _is_mutating_tool(tool_name, command)

        if target_raw:
            rel_target = _normalize_rel_path(ws_root, target_raw)
        else:
            rel_target = ""

        effective_target = _unwrap_worktree_rel_path(rel_target) if rel_target else ""

        if phase in ledger.READ_ONLY_PHASES and mutating:
            if rel_target and _is_orch_internal_path(rel_target):
                return GuardDecision(
                    allowed=True,
                    action="allow",
                    reason="Internal .orch artifact write allowed.",
                )
            return GuardDecision(
                allowed=False,
                action="deny",
                reason="Blocked in read-only phase '{0}': tool '{1}' attempts mutation.".format(
                    phase, tool_name or "shell"
                ),
            )

        if mutating and effective_target and not _is_orch_internal_path(rel_target):
            if integrity_mode == "benchmark" and locked_tests and _path_matches_any(effective_target, locked_tests):
                return GuardDecision(
                    allowed=False,
                    action="deny",
                    reason="Blocked in benchmark integrity mode: locked test '{0}' is read-only.".format(
                        effective_target
                    ),
                )
            worker_id = str(norm_event.get("worker_id") or "").strip()
            if phase == "EXECUTING" and worker_id:
                ok_lock, lock_reason = worktree.check_worker_write_allowed(
                    ws_root, worker_id, effective_target
                )
                if not ok_lock:
                    return GuardDecision(
                        allowed=False,
                        action="deny",
                        reason=lock_reason,
                    )
            if phase == "EXECUTING" and allowed_write_paths and not _path_matches_any(
                effective_target, allowed_write_paths
            ):
                return GuardDecision(
                    allowed=False,
                    action="deny",
                    reason="Blocked by write-scope lock: '{0}' is outside allowed_write_paths.".format(
                        effective_target
                    ),
                )

        return GuardDecision(
            allowed=True,
            action="allow",
            reason="PreToolUse policy passed (phase={0}).".format(phase),
        )

    if event == "PostToolUse":
        if locked_tests and phase in ("EXECUTING", "REVIEWING"):
            audit = evidence.check_locked_tests(
                ws_root, run_ledger.run_dir, locked_tests, integrity_mode=integrity_mode
            )
            if not audit["ok"]:
                first = audit["violations"][0]
                detail = "{0}: {1} ({2})".format(
                    first["file"], first["rule"], first["detail"]
                )
                updated = run_ledger.trigger_replan(
                    "integrity_violation",
                    "Locked test integrity violation detected: {0}".format(detail),
                    details={"violations": audit["violations"]},
                )
                return GuardDecision(
                    allowed=False,
                    action="replan",
                    replan_trigger="integrity_violation",
                    reason="Blocked: locked test integrity violation ({0}); run phase is now {1}.".format(
                        detail, updated["phase"]
                    ),
                )

        if not norm_event["success"]:
            updated = run_ledger.record_tool_result(
                False,
                command=norm_event["command"] or norm_event["tool_name"],
                error=norm_event["error"],
            )
            if updated["phase"] in ("REPLAN_REQUIRED", "HALTED"):
                return GuardDecision(
                    allowed=False,
                    action="replan",
                    replan_trigger="consecutive_failures",
                    reason="Replan triggered by consecutive failures (phase={0}, escalations={1}/{2}).".format(
                        updated["phase"],
                        updated["counters"]["escalations"],
                        updated["limits"]["max_escalations"],
                    ),
                )
            return GuardDecision(
                allowed=True,
                action="allow",
                reason="Recorded tool failure ({0}/{1} before consecutive_failures replan).".format(
                    updated["counters"]["consecutive_failures"],
                    updated["limits"]["max_consecutive_failures"],
                ),
            )

        updated = run_ledger.record_tool_result(
            True, command=norm_event["command"] or norm_event["tool_name"]
        )
        if phase == "EXECUTING":
            updated = run_ledger.record_step(
                tool_name=norm_event["tool_name"], summary=norm_event["command"][:120]
            )
            if updated["phase"] in ("REPLAN_REQUIRED", "HALTED"):
                return GuardDecision(
                    allowed=False,
                    action="replan",
                    replan_trigger="budget_or_stall",
                    reason="Replan triggered by execution step budget exhaustion (phase={0}).".format(
                        updated["phase"]
                    ),
                )

        return GuardDecision(
            allowed=True,
            action="allow",
            reason="PostToolUse checks passed.",
        )

    if event == "Stop":
        if norm_event["continuation_active"] and phase in ("REPLAN_REQUIRED", "HALTED"):
            return GuardDecision(
                allowed=True,
                action="allow",
                reason="Allowing stop to hand back control during {0}.".format(phase),
            )

        if phase in ("EXECUTING", "REVIEWING"):
            if locked_tests:
                audit = evidence.check_locked_tests(
                    ws_root, run_ledger.run_dir, locked_tests, integrity_mode=integrity_mode
                )
                if not audit["ok"]:
                    first = audit["violations"][0]
                    return GuardDecision(
                        allowed=False,
                        action="replan",
                        replan_trigger="integrity_violation",
                        reason="Cannot stop: locked test violation in {0} ({1}).".format(
                            first["file"], first["rule"]
                        ),
                    )

            latest_ver = state.get("latest_verification")
            has_ledger_pass = isinstance(latest_ver, dict) and latest_ver.get("passed") is True
            has_disk_pass = evidence.has_passing_verification(run_ledger.run_dir)
            if not (has_ledger_pass or has_disk_pass):
                return GuardDecision(
                    allowed=False,
                    action="deny",
                    reason="Cannot stop in phase '{0}' without passing verification evidence recorded via orchctl.py verify.".format(
                        phase
                    ),
                )

        return GuardDecision(
            allowed=True,
            action="allow",
            reason="Stop condition satisfied (phase={0}).".format(phase),
        )

    return GuardDecision(allowed=True, action="allow", reason="Allowed.")


def format_host_response(host: str, event: str, decision: GuardDecision) -> Dict[str, Any]:
    """Translate a GuardDecision into the exact wire protocol of the target host."""
    canonical = normalize_event_name(event)

    if host == "antigravity":
        if event in ("PreInvocation", "UserPromptSubmit"):
            if not decision.allowed:
                return {
                    "decision": "deny",
                    "terminationBehavior": "terminate",
                    "injectSteps": [
                        {"errorMessage": {"userMessage": decision.reason}}
                    ],
                }
            steps: List[Dict[str, Any]] = []
            if decision.injected_context:
                steps.append(
                    {"systemMessage": {"systemMessage": decision.injected_context}}
                )
            return {
                "decision": "allow",
                "reason": decision.reason,
                "terminationBehavior": "",
                "injectSteps": steps,
            }
        if canonical == "Stop":
            if decision.allowed:
                return {"decision": "allow", "reason": decision.reason}
            return {"decision": "continue", "reason": decision.reason}
        return {
            "decision": "allow" if decision.allowed else "deny",
            "reason": decision.reason,
        }

    if host == "claude-code":
        if canonical == "PreToolUse":
            return {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "allow" if decision.allowed else "deny",
                    "permissionDecisionReason": decision.reason,
                }
            }
        if canonical == "PostToolUse":
            ctx = decision.reason
            payload: Dict[str, Any] = {
                "hookSpecificOutput": {
                    "hookEventName": "PostToolUse",
                    "additionalContext": ctx,
                }
            }
            if decision.allowed:
                payload["continue"] = True
            else:
                payload["decision"] = "block"
                payload["reason"] = decision.reason
            return payload
        if canonical == "Stop":
            if decision.allowed:
                return {"continue": True, "reason": decision.reason}
            return {"decision": "block", "reason": decision.reason}
        # UserPromptSubmit
        if decision.allowed:
            return {
                "continue": True,
                "hookSpecificOutput": {
                    "hookEventName": "UserPromptSubmit",
                    "additionalContext": decision.injected_context or decision.reason,
                },
            }
        return {"decision": "block", "reason": decision.reason}

    if host == "codex":
        payload = {
            "hookEventName": canonical,
            "decision": "approve" if decision.allowed else "block",
            "continue": bool(decision.allowed),
            "reason": decision.reason,
        }
        if decision.injected_context:
            payload["systemMessage"] = decision.injected_context
        return payload

    if host == "hermes":
        return {
            "event": canonical,
            "action": "allow" if decision.allowed else decision.action,
            "fail_closed": True,
            "reason": decision.reason,
            "replan_trigger": decision.replan_trigger,
        }

    raise ValueError("Unsupported host: {0}".format(host))


def process_hook_stdin(
    host: str,
    event: str,
    stdin_text: str,
    cwd_override: Optional[str] = None,
) -> Tuple[Dict[str, Any], GuardDecision]:
    """Parse stdin JSON, evaluate policy (failing closed on malformed input), and format output."""
    text = (stdin_text or "").strip()
    if not text:
        raw_payload: Dict[str, Any] = {}
    else:
        try:
            parsed = json.loads(text)
            if not isinstance(parsed, dict):
                raise ValueError("Hook payload must be a JSON object.")
            raw_payload = parsed
        except Exception as exc:
            decision = GuardDecision(
                allowed=False,
                action="deny",
                reason="Fail-closed: malformed hook stdin JSON ({0}).".format(exc),
            )
            return format_host_response(host, event, decision), decision

    try:
        norm = parse_host_payload(host, event, raw_payload, cwd_override=cwd_override)
        decision = evaluate_policy(norm)
    except Exception as exc:
        decision = GuardDecision(
            allowed=False,
            action="deny",
            reason="Fail-closed: guard evaluation error ({0}).".format(exc),
        )
    return format_host_response(host, event, decision), decision


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="orch-suite unified lifecycle hook guard")
    parser.add_argument("--host", required=True, choices=list(SUPPORTED_HOSTS))
    parser.add_argument("--event", required=True, choices=list(SUPPORTED_EVENTS))
    parser.add_argument("--cwd", default=None, help="Optional workspace path override")
    parser.add_argument(
        "--fail-closed-exit",
        action="store_true",
        help="Exit with code 2 when decision is blocked/denied.",
    )
    args = parser.parse_args(argv)

    stdin_text = sys.stdin.read() if not sys.stdin.isatty() else "{}"
    response, decision = process_hook_stdin(
        args.host, args.event, stdin_text, cwd_override=args.cwd
    )
    sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    if args.fail_closed_exit and not decision.allowed:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
