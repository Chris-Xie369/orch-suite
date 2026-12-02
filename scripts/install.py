"""Cross-platform installer (single-skill or full bundle) and doctor health probe."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

SUPPORTED_INSTALL_HOSTS = (
    "antigravity",
    "claude-code",
    "codex",
    "opencode",
    "hermes",
    "all",
)

HOOK_PROBE_HOSTS = ("antigravity", "claude-code", "codex", "hermes")


def available_skills() -> List[str]:
    skills_dir = REPO_ROOT / "skills"
    return sorted(p.parent.name for p in skills_dir.glob("*/SKILL.md"))


def _resolve_selected_skills(skills_arg: str) -> List[str]:
    all_sk = available_skills()
    if not skills_arg or skills_arg.strip().lower() == "all":
        return all_sk
    requested = [item.strip() for item in skills_arg.split(",") if item.strip()]
    unknown = [item for item in requested if item not in all_sk]
    if unknown:
        raise ValueError(
            "Unknown skill(s): {0}. Available: {1}".format(
                ", ".join(unknown), ", ".join(all_sk)
            )
        )
    return requested


def _ignore_pycache(_dir: str, names: List[str]) -> List[str]:
    return [n for n in names if n in ("__pycache__", ".DS_Store") or n.endswith(".pyc")]


def _copy_tree(src: Path, dst: Path, dry_run: bool, copied: List[str]) -> None:
    if not src.exists():
        return
    if src.is_file():
        copied.append(str(dst))
        if not dry_run:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(src), str(dst))
        return

    for item in sorted(src.rglob("*")):
        if item.is_dir():
            continue
        if "__pycache__" in item.parts or item.name == ".DS_Store" or item.suffix == ".pyc":
            continue
        rel = item.relative_to(src)
        target = dst / rel
        copied.append(str(target))
        if not dry_run:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(item), str(target))


def _default_dest(host: str) -> Path:
    home = Path.home()
    mapping = {
        "antigravity": home / ".gemini" / "config" / "plugins" / "orch-suite",
        "claude-code": home / ".claude" / "plugins" / "orch-suite",
        "codex": home / ".codex" / "orch-suite",
        "opencode": home / ".config" / "opencode" / "orch-suite",
        "hermes": home / ".hermes" / "plugins" / "orch-suite",
        "all": home / ".orch-suite",
    }
    return mapping[host]


def install_bundle(
    host: str,
    skills: List[str],
    dest: Path,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Install selected skills, shared core, schemas, and host adapter files into dest."""
    copied: List[str] = []
    dest = dest.resolve()

    # Always install shared deterministic core & schemas
    _copy_tree(REPO_ROOT / "core", dest / "core", dry_run, copied)
    _copy_tree(REPO_ROOT / "schemas", dest / "schemas", dry_run, copied)

    # Install only selected skills
    for skill_name in skills:
        _copy_tree(REPO_ROOT / "skills" / skill_name, dest / "skills" / skill_name, dry_run, copied)

    if host in ("antigravity", "all"):
        for fname in ("plugin.json", "hooks.json"):
            _copy_tree(REPO_ROOT / fname, dest / fname, dry_run, copied)
        _copy_tree(REPO_ROOT / "rules", dest / "rules", dry_run, copied)
        _copy_tree(REPO_ROOT / "assets", dest / "assets", dry_run, copied)

    if host == "claude-code":
        cc_root = REPO_ROOT / "adapters" / "claude-code"
        _copy_tree(cc_root / "agents", dest / "agents", dry_run, copied)
        _copy_tree(cc_root / "README.md", dest / "README.md", dry_run, copied)

        cc_manifest = json.loads((cc_root / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        cc_manifest["skills"] = "./skills"
        manifest_dest = dest / ".claude-plugin" / "plugin.json"
        copied.append(str(manifest_dest))
        if not dry_run:
            manifest_dest.parent.mkdir(parents=True, exist_ok=True)
            manifest_dest.write_text(json.dumps(cc_manifest, indent=2) + "\n", encoding="utf-8")

        hooks_text = (cc_root / "hooks" / "hooks.json").read_text(encoding="utf-8")
        hooks_text = hooks_text.replace("${CLAUDE_PLUGIN_ROOT}/../../core/guard.py", "${CLAUDE_PLUGIN_ROOT}/core/guard.py")
        hooks_dest = dest / "hooks" / "hooks.json"
        copied.append(str(hooks_dest))
        if not dry_run:
            hooks_dest.parent.mkdir(parents=True, exist_ok=True)
            hooks_dest.write_text(hooks_text, encoding="utf-8")

    elif host in ("codex", "opencode", "hermes"):
        _copy_tree(REPO_ROOT / "adapters" / host, dest, dry_run, copied)
        _copy_tree(REPO_ROOT / "rules", dest / "rules", dry_run, copied)
        if not dry_run:
            guard_abs = (dest / "core" / "guard.py").as_posix()
            mcp_abs = (dest / "core" / "mcp_bridge.py").as_posix()
            ctl_abs = (dest / "core" / "orchctl.py").as_posix()
            for cfg_name in ("hooks.json", "config.json", "opencode.json"):
                cfg_path = dest / cfg_name
                if cfg_path.is_file():
                    text = cfg_path.read_text(encoding="utf-8")
                    text = text.replace("core/guard.py", guard_abs)
                    text = text.replace("core/mcp_bridge.py", mcp_abs)
                    text = text.replace("core/orchctl.py", ctl_abs)
                    text = text.replace("../../skills/", "./skills/")
                    text = text.replace("../../rules/", "./rules/")
                    cfg_path.write_text(text, encoding="utf-8")

    elif host == "all":
        _copy_tree(REPO_ROOT / "adapters", dest / "adapters", dry_run, copied)

    if os.name == "nt" and not dry_run:
        for cfg_rel in (
            "hooks.json",
            "config.json",
            "opencode.json",
            "hooks/hooks.json",
        ):
            cfg_path = dest / cfg_rel
            if cfg_path.is_file():
                text = cfg_path.read_text(encoding="utf-8")
                text = text.replace('"python3 ', '"python ').replace('["python3",', '["python",')
                cfg_path.write_text(text, encoding="utf-8")

    return {
        "host": host,
        "skills": skills,
        "dest": str(dest),
        "dry_run": dry_run,
        "files_count": len(copied),
        "files": copied,
    }


def _probe_hook(host: str, event: str, cwd: Path) -> Dict[str, Any]:
    raw_event = "PreInvocation" if (host == "antigravity" and event == "UserPromptSubmit") else event
    if host == "antigravity":
        payload: Dict[str, Any] = {"cwd": str(cwd), "hookEventName": raw_event}
        if raw_event in ("PreToolUse", "PostToolUse"):
            payload["toolCall"] = {"id": "doc-1", "name": "read_file", "args": {"Path": "plugin.json"}}
        elif raw_event == "PreInvocation":
            payload["lastUserInput"] = "doctor probe"
        elif raw_event == "Stop":
            payload["terminationReason"] = "NO_TOOL_CALL"
    else:
        payload = {"cwd": str(cwd), "hook_event_name": raw_event}
        if raw_event in ("PreToolUse", "PostToolUse"):
            payload["tool_name"] = "read_file"
            payload["tool_input"] = {"Path": "plugin.json"}
        elif raw_event == "UserPromptSubmit":
            payload["prompt"] = "doctor probe"

    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "core" / "guard.py"), "--host", host, "--event", raw_event],
        cwd=str(REPO_ROOT),
        input=json.dumps(payload),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=10,
    )
    if proc.returncode != 0:
        return {"ok": False, "detail": "exit={0}: {1}".format(proc.returncode, proc.stderr.strip())}
    try:
        parsed = json.loads(proc.stdout)
    except Exception as exc:
        return {"ok": False, "detail": "invalid JSON: {0}".format(exc)}

    if not isinstance(parsed, dict) or parsed == {}:
        return {"ok": False, "detail": "empty {} output"}

    if host == "antigravity" and parsed.get("decision") != "allow":
        return {"ok": False, "detail": "unexpected antigravity output: {0}".format(parsed)}
    if host == "claude-code":
        if raw_event == "PreToolUse" and parsed.get("hookSpecificOutput", {}).get("permissionDecision") != "allow":
            return {"ok": False, "detail": "unexpected claude-code output: {0}".format(parsed)}
        if raw_event != "PreToolUse" and parsed.get("continue") is not True:
            return {"ok": False, "detail": "unexpected claude-code output: {0}".format(parsed)}
    if host == "codex" and parsed.get("decision") != "approve":
        return {"ok": False, "detail": "unexpected codex output: {0}".format(parsed)}
    if host == "hermes" and parsed.get("action") != "allow":
        return {"ok": False, "detail": "unexpected hermes output: {0}".format(parsed)}

    return {"ok": True, "output": parsed}


def run_doctor() -> Dict[str, Any]:
    """Run environment, validator, SQLite WAL, and 4-host live hook health checks."""
    checks: List[Dict[str, Any]] = []

    py_ok = sys.version_info >= (3, 8)
    checks.append(
        {
            "name": "python_version",
            "ok": py_ok,
            "detail": sys.version.split()[0],
        }
    )

    git_proc = subprocess.run(
        ["git", "--version"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=5
    )
    checks.append(
        {
            "name": "git_cli",
            "ok": git_proc.returncode == 0,
            "detail": git_proc.stdout.strip() or git_proc.stderr.strip(),
        }
    )

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        db_path = tmp_path / "wal_probe.sqlite"
        conn = sqlite3.connect(str(db_path))
        mode_row = conn.execute("PRAGMA journal_mode=WAL;").fetchone()
        conn.close()
        wal_ok = bool(mode_row and str(mode_row[0]).lower() == "wal")
        checks.append(
            {
                "name": "sqlite_wal",
                "ok": wal_ok,
                "detail": str(mode_row[0]) if mode_row else "unknown",
            }
        )

        val_proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "validate_all.py")],
            cwd=str(REPO_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=20,
        )
        checks.append(
            {
                "name": "validate_all",
                "ok": val_proc.returncode == 0,
                "detail": "exit={0}".format(val_proc.returncode),
            }
        )

        probe_failures: List[str] = []
        probe_count = 0
        for host in HOOK_PROBE_HOSTS:
            for event in ("PreToolUse", "PostToolUse", "Stop", "UserPromptSubmit"):
                probe_count += 1
                res = _probe_hook(host, event, tmp_path)
                if not res["ok"]:
                    probe_failures.append("{0}/{1}: {2}".format(host, event, res["detail"]))
        checks.append(
            {
                "name": "four_host_live_hook_probes",
                "ok": len(probe_failures) == 0,
                "detail": "{0} probes passed".format(probe_count)
                if not probe_failures
                else "; ".join(probe_failures),
            }
        )

    all_ok = all(item["ok"] for item in checks)
    return {"ok": all_ok, "checks": checks}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="orch-suite cross-platform installer and doctor")
    sub = parser.add_subparsers(dest="command", required=True)

    p_inst = sub.add_parser("install", help="Install orch-suite bundle or selected skills")
    p_inst.add_argument("--host", default="antigravity", choices=list(SUPPORTED_INSTALL_HOSTS))
    p_inst.add_argument("--skills", default="all", help="Comma-separated skill names or 'all'")
    p_inst.add_argument("--all", action="store_true", help="Install all skills")
    p_inst.add_argument("--dest", default=None, help="Target installation directory")
    p_inst.add_argument("--dry-run", action="store_true", help="Preview installation without writing")

    p_doc = sub.add_parser("doctor", help="Verify environment, schemas, SQLite WAL, and 4-host hooks")
    p_doc.add_argument("--json", action="store_true", help="Output JSON report")

    args = parser.parse_args(argv)

    if args.command == "install":
        skills_spec = "all" if args.all else args.skills
        selected = _resolve_selected_skills(skills_spec)
        dest_path = Path(args.dest) if args.dest else _default_dest(args.host)
        summary = install_bundle(args.host, selected, dest_path, dry_run=args.dry_run)
        sys.stdout.write(json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
        return 0

    if args.command == "doctor":
        report = run_doctor()
        if args.json:
            sys.stdout.write(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
        else:
            for item in report["checks"]:
                tag = "[PASS]" if item["ok"] else "[FAIL]"
                print("{0} {1}: {2}".format(tag, item["name"], item["detail"]))
        return 0 if report["ok"] else 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
