"""Deterministic CLI controller for orch-suite runs, ledger, evidence, and hooks."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from core import evidence, guard, ledger, router  # noqa: E402


def _print_json(data: Dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _require_ledger(workspace: str, run_id: Optional[str] = None) -> ledger.RunLedger:
    if run_id:
        return ledger.RunLedger(Path(workspace), run_id)
    active = ledger.load_active_run(workspace)
    if active is None:
        raise ledger.RunNotFoundError("No active orch-suite run in workspace: {0}".format(workspace))
    return active


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="orchctl", description="orch-suite deterministic CLI")
    parser.add_argument("--workspace", default=".", help="Workspace root directory")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Initialize a new active run with mode mutex lock")
    p_init.add_argument("--mode", required=True, choices=list(ledger.VALID_MODES))
    p_init.add_argument("--run-id", default=None)
    p_init.add_argument(
        "--integrity", default="development", choices=list(ledger.VALID_INTEGRITY_MODES)
    )
    p_init.add_argument("--lock-test", action="append", default=[], dest="locked_tests")
    p_init.add_argument("--allow-write", action="append", default=[], dest="allowed_write_paths")
    p_init.add_argument("--constraint", action="append", default=[], dest="negative_constraints")

    p_status = sub.add_parser("status", help="Show active run diagnostic status")
    p_status.add_argument("--run-id", default=None)

    p_scope = sub.add_parser("scope", help="Update plan path, write scope, and locked tests")
    p_scope.add_argument("--run-id", default=None)
    p_scope.add_argument("--plan-path", default=None)
    p_scope.add_argument("--lock-test", action="append", default=None, dest="locked_tests")
    p_scope.add_argument("--allow-write", action="append", default=None, dest="allowed_write_paths")
    p_scope.add_argument("--constraint", action="append", default=None, dest="negative_constraints")

    p_phase = sub.add_parser("phase", help="Transition active run phase")
    p_phase.add_argument("--to", required=True, choices=list(ledger.VALID_PHASES))
    p_phase.add_argument("--reason", default="")
    p_phase.add_argument("--run-id", default=None)

    p_replan = sub.add_parser("replan", help="Trigger an automatic/manual replan escalation")
    p_replan.add_argument("--trigger", required=True, choices=list(ledger.VALID_TRIGGERS))
    p_replan.add_argument("--reason", required=True)
    p_replan.add_argument("--run-id", default=None)

    p_res = sub.add_parser("record-result", help="Record tool execution success or failure")
    p_res.add_argument("--success", action="store_true")
    p_res.add_argument("--failure", action="store_true")
    p_res.add_argument("--cmd", default="")
    p_res.add_argument("--error", default="")
    p_res.add_argument("--run-id", default=None)

    p_ver = sub.add_parser("verify", help="Run verification command, capture evidence, and audit tests")
    p_ver.add_argument("--run-id", default=None)
    p_ver.add_argument("--timeout", type=int, default=120)
    p_ver.add_argument("verify_cmd", nargs=argparse.REMAINDER)

    p_audit = sub.add_parser("audit-tests", help="Audit locked tests for tampering")
    p_audit.add_argument("--run-id", default=None)

    p_close = sub.add_parser("close", help="Close active run as COMPLETED or HALTED")
    p_close.add_argument("--status", default="COMPLETED", choices=["COMPLETED", "HALTED"])
    p_close.add_argument("--reason", default="")
    p_close.add_argument("--keep-active", action="store_true")
    p_close.add_argument("--run-id", default=None)

    p_guard = sub.add_parser("guard", help="Run hook guard wire adapter")
    p_guard.add_argument("--host", required=True, choices=list(guard.SUPPORTED_HOSTS))
    p_guard.add_argument("--event", required=True, choices=list(guard.SUPPORTED_EVENTS))
    p_guard.add_argument("--fail-closed-exit", action="store_true")

    p_challenge = sub.add_parser(
        "challenge", help="Record an adversarial challenge round (trips HALTED at 3)"
    )
    p_challenge.add_argument("--reason", required=True)
    p_challenge.add_argument("--run-id", default=None)

    p_vrej = sub.add_parser(
        "verifier-reject", help="Record a verifier rejection (trips HALTED at 2)"
    )
    p_vrej.add_argument("--reason", required=True)
    p_vrej.add_argument("--run-id", default=None)

    p_route = sub.add_parser("route", help="Classify prompt intent into an orchestration mode")
    p_route.add_argument("--prompt", required=True)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    ws = str(Path(args.workspace).resolve())

    try:
        if args.command == "init":
            run_ledger = ledger.init_run(
                workspace=ws,
                mode=args.mode,
                run_id=args.run_id,
                integrity_mode=args.integrity,
                locked_tests=args.locked_tests,
                allowed_write_paths=args.allowed_write_paths,
                negative_constraints=args.negative_constraints,
            )
            if args.locked_tests:
                evidence.capture_baselines(Path(ws), run_ledger.run_dir, args.locked_tests)
            _print_json(run_ledger.load())
            return 0

        if args.command == "status":
            run_ledger = _require_ledger(ws, args.run_id)
            _print_json(run_ledger.get_diagnostic_report())
            return 0

        if args.command == "scope":
            run_ledger = _require_ledger(ws, args.run_id)
            state = run_ledger.update_scope(
                plan_path=args.plan_path,
                allowed_write_paths=args.allowed_write_paths,
                locked_tests=args.locked_tests,
                negative_constraints=args.negative_constraints,
            )
            if args.locked_tests:
                evidence.capture_baselines(Path(ws), run_ledger.run_dir, args.locked_tests)
            _print_json(state)
            return 0

        if args.command == "phase":
            run_ledger = _require_ledger(ws, args.run_id)
            state = run_ledger.transition_phase(args.to, reason=args.reason)
            _print_json(state)
            return 0

        if args.command == "replan":
            run_ledger = _require_ledger(ws, args.run_id)
            state = run_ledger.trigger_replan(args.trigger, reason=args.reason)
            _print_json(state)
            return 2 if state["phase"] == "HALTED" else 0

        if args.command == "record-result":
            if args.success == args.failure:
                raise ledger.LedgerError("Specify exactly one of --success or --failure.")
            run_ledger = _require_ledger(ws, args.run_id)
            state = run_ledger.record_tool_result(
                success=bool(args.success), command=args.cmd, error=args.error
            )
            _print_json(state)
            return 2 if state["phase"] == "HALTED" else 0

        if args.command == "verify":
            cmd_parts = list(args.verify_cmd or [])
            if cmd_parts and cmd_parts[0] == "--":
                cmd_parts = cmd_parts[1:]
            if not cmd_parts:
                raise ledger.LedgerError("Missing verification command after 'verify --'.")
            run_ledger = _require_ledger(ws, args.run_id)
            state = run_ledger.load()
            audit = evidence.check_locked_tests(
                Path(ws),
                run_ledger.run_dir,
                list(state.get("locked_tests") or []),
                integrity_mode=state["integrity_mode"],
            )
            if not audit["ok"]:
                updated = run_ledger.trigger_replan(
                    "integrity_violation",
                    "Verification blocked due to locked test tampering.",
                    details={"violations": audit["violations"]},
                )
                _print_json({"ok": False, "audit": audit, "state": updated})
                return 3

            ev_record = evidence.run_and_record(
                Path(ws), run_ledger.run_dir, cmd_parts, timeout=args.timeout
            )
            updated = run_ledger.update_verification(ev_record)
            _print_json({"ok": ev_record["passed"], "evidence": ev_record, "audit": audit, "phase": updated["phase"]})
            return 0 if ev_record["passed"] else 1

        if args.command == "audit-tests":
            run_ledger = _require_ledger(ws, args.run_id)
            state = run_ledger.load()
            audit = evidence.check_locked_tests(
                Path(ws),
                run_ledger.run_dir,
                list(state.get("locked_tests") or []),
                integrity_mode=state["integrity_mode"],
            )
            _print_json(audit)
            return 0 if audit["ok"] else 3

        if args.command == "close":
            run_ledger = _require_ledger(ws, args.run_id)
            clear_active = not args.keep_active and args.status == "COMPLETED"
            if args.status == "COMPLETED" and args.keep_active:
                clear_active = False
            elif not args.keep_active:
                clear_active = True
            state = run_ledger.close_run(
                status=args.status, reason=args.reason, clear_active=clear_active
            )
            _print_json(state)
            return 0

        if args.command == "guard":
            guard_argv = ["--host", args.host, "--event", args.event, "--cwd", ws]
            if args.fail_closed_exit:
                guard_argv.append("--fail-closed-exit")
            return guard.main(guard_argv)

        if args.command == "challenge":
            run_ledger = _require_ledger(ws, args.run_id)
            state = run_ledger.record_challenge_round(reason=args.reason)
            _print_json(state)
            return 2 if state["phase"] == "HALTED" else 0

        if args.command == "verifier-reject":
            run_ledger = _require_ledger(ws, args.run_id)
            state = run_ledger.record_verifier_rejection(reason=args.reason)
            _print_json(state)
            return 2 if state["phase"] == "HALTED" else 0

        if args.command == "route":
            _print_json(router.classify_intent(args.prompt))
            return 0

    except ledger.LedgerError as exc:
        _print_json({"error": type(exc).__name__, "message": str(exc)})
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
