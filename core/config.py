"""Deterministic cross-host role model and thinking effort configuration."""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

CONFIG_SCHEMA_VERSION = "1.0.0"

VALID_ROLES: Tuple[str, ...] = ("planner", "executor")

VALID_EFFORTS: Tuple[str, ...] = (
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
    "inherit",
)

DEFAULT_ROLE_CONFIG: Dict[str, Dict[str, str]] = {
    "planner": {"model": "inherit", "effort": "high"},
    "executor": {"model": "inherit", "effort": "medium"},
}

SUPPORTED_DISCOVERY_HOSTS: Tuple[str, ...] = (
    "auto",
    "claude-code",
    "codex",
    "opencode",
    "hermes",
    "antigravity",
    "generic",
)

_EFFORT_RANK_ORDER: Tuple[str, ...] = ("low", "medium", "high", "xhigh", "max")

_MODEL_NAME_RE = re.compile(r"^[A-Za-z0-9._:/@+\[\]-]{1,128}$")


class ConfigError(ValueError):
    """Raised when configuration input or config JSON is invalid."""


def global_config_path(home: Optional[Path] = None) -> Path:
    """Return global user config path, respecting ORCH_SUITE_CONFIG_HOME override."""
    if home is None:
        env_home = os.environ.get("ORCH_SUITE_CONFIG_HOME", "").strip()
        if env_home:
            return Path(env_home).expanduser().resolve() / "config.json"
        base_home = Path.home()
    else:
        base_home = home
    return base_home.expanduser().resolve() / ".orch-suite" / "config.json"


def project_config_path(workspace: str) -> Path:
    """Return project-local config path under <workspace>/.orch/config.json."""
    return Path(workspace).resolve() / ".orch" / "config.json"


def validate_model_name(model: str) -> str:
    """Validate and normalize an open model identifier."""
    cleaned = str(model).strip()
    if not cleaned or not _MODEL_NAME_RE.match(cleaned):
        raise ConfigError(
            "Invalid model name '{0}'. Must be 1-128 chars matching [A-Za-z0-9._:/@+[]-] without whitespace.".format(
                model
            )
        )
    return cleaned


def validate_effort(effort: str) -> str:
    """Validate and normalize a thinking effort level."""
    cleaned = str(effort).strip().lower()
    if cleaned not in VALID_EFFORTS:
        raise ConfigError(
            "Invalid effort '{0}'. Expected one of: {1}".format(
                effort, ", ".join(VALID_EFFORTS)
            )
        )
    return cleaned


def parse_role_spec(spec: str) -> Tuple[Optional[str], Optional[str]]:
    """Parse '<model>', '<model>:<effort>', or ':<effort>' safely."""
    cleaned = str(spec).strip()
    if not cleaned:
        raise ConfigError("Role specification cannot be empty.")

    if cleaned.startswith(":"):
        effort_part = cleaned[1:].strip()
        if not effort_part:
            raise ConfigError("Missing effort after ':' in '{0}'.".format(spec))
        return None, validate_effort(effort_part)

    if ":" in cleaned:
        prefix, suffix = cleaned.rsplit(":", 1)
        if suffix.strip().lower() in VALID_EFFORTS:
            if not prefix.strip():
                raise ConfigError("Missing model name before ':{0}'.".format(suffix))
            return validate_model_name(prefix), validate_effort(suffix)

    return validate_model_name(cleaned), None


def _atomic_write_json(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_cfg_", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, str(path))
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def _read_config_file(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError("Malformed JSON in config file '{0}': {1}".format(path, exc))
    if not isinstance(raw, dict):
        raise ConfigError("Config file '{0}' must contain a JSON object.".format(path))
    return raw


def _apply_role_layer(
    resolved: Dict[str, Dict[str, str]],
    layer: Any,
    source_label: str,
) -> None:
    if layer is None:
        return
    if not isinstance(layer, dict):
        raise ConfigError("Role mapping in {0} config must be an object.".format(source_label))
    for role in VALID_ROLES:
        entry = layer.get(role)
        if entry is None:
            continue
        if not isinstance(entry, dict):
            raise ConfigError(
                "Entry for role '{0}' in {1} config must be an object.".format(role, source_label)
            )
        if entry.get("model") is not None:
            resolved[role]["model"] = validate_model_name(str(entry["model"]))
            resolved[role]["model_source"] = source_label
        if entry.get("effort") is not None:
            resolved[role]["effort"] = validate_effort(str(entry["effort"]))
            resolved[role]["effort_source"] = source_label


def resolve_config(
    workspace: str,
    mode: str = "orch-loop",
    overrides: Optional[Dict[str, Dict[str, Optional[str]]]] = None,
    home: Optional[Path] = None,
    host: str = "auto",
) -> Dict[str, Any]:
    """Resolve effective planner/executor model & effort with strict 3-tier precedence."""
    g_path = global_config_path(home=home)
    p_path = project_config_path(workspace)

    resolved: Dict[str, Dict[str, str]] = {
        role: {
            "model": DEFAULT_ROLE_CONFIG[role]["model"],
            "effort": DEFAULT_ROLE_CONFIG[role]["effort"],
            "model_source": "default",
            "effort_source": "default",
        }
        for role in VALID_ROLES
    }

    g_data = _read_config_file(g_path)
    _apply_role_layer(resolved, g_data.get("roles"), "global")
    g_modes = g_data.get("modes")
    if isinstance(g_modes, dict) and mode in g_modes:
        _apply_role_layer(resolved, g_modes.get(mode), "global")

    p_data = _read_config_file(p_path)
    _apply_role_layer(resolved, p_data.get("roles"), "project")
    p_modes = p_data.get("modes")
    if isinstance(p_modes, dict) and mode in p_modes:
        _apply_role_layer(resolved, p_modes.get(mode), "project")

    if overrides:
        _apply_role_layer(resolved, overrides, "override")

    active_host = detect_active_host() if host == "auto" else host
    if active_host not in SUPPORTED_DISCOVERY_HOSTS or active_host == "auto":
        raise ConfigError(
            "Invalid host '{0}'. Expected one of: {1}".format(
                host, ", ".join(SUPPORTED_DISCOVERY_HOSTS)
            )
        )

    return {
        "schema_version": CONFIG_SCHEMA_VERSION,
        "mode": mode,
        "host": active_host,
        "planner": resolved["planner"],
        "executor": resolved["executor"],
        "discovered_models": discover_host_models(home=home, host=active_host),
        "sources": {
            "global_path": str(g_path),
            "global_exists": g_path.is_file(),
            "project_path": str(p_path),
            "project_exists": p_path.is_file(),
        },
    }


def detect_active_host(env: Optional[Dict[str, str]] = None) -> str:
    """Detect the currently running agent host from environment markers."""
    environ = env if env is not None else os.environ
    keys = set(environ.keys())
    if "CLAUDE_PLUGIN_ROOT" in keys or "CLAUDECODE" in keys or any(
        k.startswith("CLAUDE_CODE_") for k in keys
    ):
        return "claude-code"
    if (
        "CODEX_HOME" in keys
        or "CODEX_SANDBOX" in keys
        or "CODEX_THREAD_ID" in keys
        or any(k.startswith("CODEX_") for k in keys)
    ):
        return "codex"
    if (
        "ANTIGRAVITY_LS_ADDRESS" in keys
        or "ANTIGRAVITY_CSRF_TOKEN" in keys
        or any(k.startswith("ANTIGRAVITY_") for k in keys)
    ):
        return "antigravity"
    if any(k.startswith("OPENCODE_") for k in keys):
        return "opencode"
    if any(k.startswith("HERMES_") for k in keys):
        return "hermes"
    return "generic"


def get_effort_options_for_model(
    model_id: str,
    discovered_models: List[Dict[str, Any]],
    host: str = "generic",
) -> List[str]:
    """Return supported effort levels for a given model and host."""
    target = str(model_id or "").strip()
    for item in discovered_models:
        if target and (target == item.get("id") or target == item.get("label")):
            efforts = item.get("supported_efforts")
            if isinstance(efforts, list) and efforts:
                return [str(e) for e in efforts]
    if host == "antigravity":
        return ["inherit"]
    if host == "codex":
        return ["low", "medium", "high", "xhigh", "inherit"]
    return list(VALID_EFFORTS)


def discover_host_models(home: Optional[Path] = None, host: str = "auto") -> List[Dict[str, Any]]:
    """Discover real configured models and effort capabilities for the active host."""
    active_host = detect_active_host() if host == "auto" else host
    if active_host not in SUPPORTED_DISCOVERY_HOSTS or active_host == "auto":
        raise ConfigError(
            "Invalid host '{0}'. Expected one of: {1}".format(
                host, ", ".join(SUPPORTED_DISCOVERY_HOSTS)
            )
        )

    if home is not None:
        base_home = home.expanduser().resolve()
    elif os.environ.get("ORCH_SUITE_CONFIG_HOME", "").strip():
        return []
    else:
        base_home = Path.home().resolve()

    by_id: Dict[str, Dict[str, Any]] = {}
    ordered_ids: List[str] = []

    def _add_model(
        model_id: str,
        label: str,
        slot: str,
        model_host: str,
        supports_effort: bool = True,
        supported_efforts: Optional[List[str]] = None,
    ) -> None:
        mid = model_id.strip()
        if not mid:
            return
        efforts = list(supported_efforts or VALID_EFFORTS)
        if mid not in by_id:
            by_id[mid] = {
                "id": mid,
                "label": label.strip() or mid,
                "slots": [slot],
                "host": model_host,
                "supports_effort": bool(supports_effort),
                "supported_efforts": efforts,
            }
            ordered_ids.append(mid)
        else:
            if slot not in by_id[mid]["slots"]:
                by_id[mid]["slots"].append(slot)
            if by_id[mid]["label"] == mid and label.strip() and label.strip() != mid:
                by_id[mid]["label"] = label.strip()

    if active_host in ("claude-code", "generic"):
        env_map: Dict[str, str] = {}
        max_effort: str = ""
        claude_settings = base_home / ".claude" / "settings.json"
        if claude_settings.is_file():
            try:
                raw = json.loads(claude_settings.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    if isinstance(raw.get("maxEffortLevel"), str):
                        max_effort = raw["maxEffortLevel"].strip().lower()
                    if isinstance(raw.get("env"), dict):
                        for k, v in raw["env"].items():
                            if isinstance(v, str) and v.strip():
                                env_map[str(k)] = v.strip()
            except Exception:
                pass

        if home is None:
            for k, v in os.environ.items():
                if k.startswith(("ANTHROPIC_", "CLAUDE_CODE_")) and v.strip():
                    env_map[k] = v.strip()
                if k == "CLAUDE_CODE_MAX_EFFORT_LEVEL" and v.strip():
                    max_effort = v.strip().lower()

        claude_efforts: List[str] = list(_EFFORT_RANK_ORDER)
        if max_effort in _EFFORT_RANK_ORDER:
            claude_efforts = claude_efforts[: _EFFORT_RANK_ORDER.index(max_effort) + 1]
        claude_efforts.append("inherit")

        slots_order = (
            ("opus", "ANTHROPIC_DEFAULT_OPUS_MODEL", "ANTHROPIC_DEFAULT_OPUS_MODEL_NAME"),
            ("fable", "ANTHROPIC_DEFAULT_FABLE_MODEL", "ANTHROPIC_DEFAULT_FABLE_MODEL_NAME"),
            ("sonnet", "ANTHROPIC_DEFAULT_SONNET_MODEL", "ANTHROPIC_DEFAULT_SONNET_MODEL_NAME"),
            ("haiku", "ANTHROPIC_DEFAULT_HAIKU_MODEL", "ANTHROPIC_DEFAULT_HAIKU_MODEL_NAME"),
            ("default", "ANTHROPIC_MODEL", ""),
            ("subagent", "CLAUDE_CODE_SUBAGENT_MODEL", ""),
        )
        for slot, model_key, name_key in slots_order:
            mid = env_map.get(model_key, "")
            if not mid:
                continue
            lbl = env_map.get(name_key, "") if name_key else ""
            _add_model(
                mid,
                lbl or mid,
                slot,
                "claude-code",
                supports_effort=True,
                supported_efforts=claude_efforts,
            )

    if active_host in ("codex", "generic"):
        codex_cfg = base_home / ".codex" / "config.toml"
        codex_efforts = ["low", "medium", "high", "xhigh", "inherit"]
        if codex_cfg.is_file():
            try:
                current_section = ""
                for raw_line in codex_cfg.read_text(encoding="utf-8").splitlines():
                    stripped = raw_line.strip()
                    if not stripped or stripped.startswith("#"):
                        continue
                    sec_match = re.match(r"^\[([^\]]+)\]$", stripped)
                    if sec_match:
                        current_section = sec_match.group(1).strip()
                        continue
                    m_match = re.match(r'^model\s*=\s*"([^"]+)"', stripped)
                    if m_match:
                        if current_section.startswith("profiles."):
                            slot_name = "profile:" + current_section[len("profiles.") :]
                        elif not current_section:
                            slot_name = "codex"
                        else:
                            slot_name = current_section
                        _add_model(
                            m_match.group(1),
                            m_match.group(1),
                            slot_name,
                            "codex",
                            supports_effort=True,
                            supported_efforts=codex_efforts,
                        )
            except Exception:
                pass

    if active_host in ("opencode", "generic"):
        oc_cfg = base_home / ".config" / "opencode" / "opencode.json"
        if oc_cfg.is_file():
            try:
                raw_oc = json.loads(oc_cfg.read_text(encoding="utf-8"))
                if isinstance(raw_oc, dict):
                    for key in ("model", "small_model"):
                        val = raw_oc.get(key)
                        if isinstance(val, str) and val.strip():
                            _add_model(
                                val.strip(),
                                val.strip(),
                                key,
                                "opencode",
                                supports_effort=True,
                                supported_efforts=list(VALID_EFFORTS),
                            )
            except Exception:
                pass

    if active_host in ("hermes", "generic"):
        hermes_cfg = base_home / ".hermes" / "config.json"
        if hermes_cfg.is_file():
            try:
                raw_hm = json.loads(hermes_cfg.read_text(encoding="utf-8"))
                if isinstance(raw_hm, dict) and isinstance(raw_hm.get("model"), str):
                    mid = raw_hm["model"].strip()
                    if mid:
                        _add_model(
                            mid,
                            mid,
                            "hermes",
                            "hermes",
                            supports_effort=True,
                            supported_efforts=list(VALID_EFFORTS),
                        )
            except Exception:
                pass

    if active_host == "antigravity":
        for tier in ("pro", "flash", "flash_lite"):
            _add_model(
                tier,
                tier,
                "subagent",
                "antigravity",
                supports_effort=False,
                supported_efforts=["inherit"],
            )

    return [by_id[mid] for mid in ordered_ids]


def update_config(
    scope: str,
    workspace: str,
    updates: Dict[str, Dict[str, Optional[str]]],
    mode: Optional[str] = None,
    home: Optional[Path] = None,
) -> Dict[str, Any]:
    """Persist validated role/mode updates atomically to global or project config."""
    if scope not in ("global", "project"):
        raise ConfigError("Update scope must be 'global' or 'project', got '{0}'.".format(scope))

    path = global_config_path(home=home) if scope == "global" else project_config_path(workspace)
    data = _read_config_file(path)
    if not data:
        data = {"schema_version": CONFIG_SCHEMA_VERSION}
    else:
        data["schema_version"] = CONFIG_SCHEMA_VERSION

    if mode:
        modes = data.setdefault("modes", {})
        if not isinstance(modes, dict):
            raise ConfigError("Invalid 'modes' field in {0}.".format(path))
        target = modes.setdefault(mode, {})
    else:
        target = data.setdefault("roles", {})

    if not isinstance(target, dict):
        raise ConfigError("Invalid role section in {0}.".format(path))

    changed = False
    for role in VALID_ROLES:
        patch = updates.get(role)
        if not patch:
            continue
        role_obj = target.setdefault(role, {})
        if not isinstance(role_obj, dict):
            raise ConfigError("Invalid role object for '{0}' in {1}.".format(role, path))
        if patch.get("model") is not None:
            role_obj["model"] = validate_model_name(str(patch["model"]))
            changed = True
        if patch.get("effort") is not None:
            role_obj["effort"] = validate_effort(str(patch["effort"]))
            changed = True

    if not changed:
        raise ConfigError("No planner or executor updates specified.")

    _atomic_write_json(path, data)
    effective_mode = mode or "orch-loop"
    return {
        "scope": scope,
        "path": str(path),
        "saved": data,
        "resolved": resolve_config(workspace, mode=effective_mode, home=home),
    }


def reset_config(
    scope: str,
    workspace: str,
    mode: Optional[str] = None,
    home: Optional[Path] = None,
) -> Dict[str, Any]:
    """Reset global, project, or all config files (or a single mode override)."""
    if scope not in ("global", "project", "all"):
        raise ConfigError("Reset scope must be 'global', 'project', or 'all', got '{0}'.".format(scope))

    targets: List[Path] = []
    if scope in ("global", "all"):
        targets.append(global_config_path(home=home))
    if scope in ("project", "all"):
        targets.append(project_config_path(workspace))

    removed: List[str] = []
    for path in targets:
        if not path.is_file():
            continue
        if mode:
            data = _read_config_file(path)
            modes = data.get("modes")
            if isinstance(modes, dict) and mode in modes:
                del modes[mode]
                if not modes:
                    data.pop("modes", None)
                if "roles" not in data and "modes" not in data:
                    path.unlink()
                else:
                    _atomic_write_json(path, data)
                removed.append("{0}#{1}".format(path, mode))
        else:
            path.unlink()
            removed.append(str(path))

    effective_mode = mode or "orch-loop"
    return {
        "scope": scope,
        "removed": removed,
        "resolved": resolve_config(workspace, mode=effective_mode, home=home),
    }


def _print_resolved_table(resolved: Dict[str, Any], output_fn: Any) -> None:
    output_fn("")
    output_fn("Current effective orchestrator config (mode={0}):".format(resolved["mode"]))
    for role in VALID_ROLES:
        entry = resolved[role]
        output_fn(
            "  - {0:<8} model={1} ({2})  effort={3} ({4})".format(
                role + ":",
                entry["model"],
                entry["model_source"],
                entry["effort"],
                entry["effort_source"],
            )
        )
    output_fn("")


def _prompt_menu_choice(
    title: str,
    options: List[Tuple[str, str]],
    default_key: str,
    input_fn: Any,
    output_fn: Any,
    allow_custom: bool = False,
    validator: Any = None,
) -> Optional[str]:
    output_fn(title)
    for idx, (label, _val) in enumerate(options, 1):
        suffix = " [default]" if str(idx) == default_key else ""
        output_fn("  {0}) {1}{2}".format(idx, label, suffix))
    hint = "Select [1-{0}] or enter custom value".format(len(options)) if allow_custom else "Select [1-{0}]".format(len(options))
    while True:
        try:
            raw = str(input_fn("{0} (default {1}): ".format(hint, default_key))).strip()
        except (EOFError, KeyboardInterrupt):
            return None
        choice = raw or default_key
        if choice.isdigit():
            idx_num = int(choice)
            if 1 <= idx_num <= len(options):
                return options[idx_num - 1][1]
        if allow_custom and raw:
            try:
                return validator(raw) if validator is not None else raw
            except ConfigError as exc:
                output_fn("Invalid input: {0}".format(exc))
                continue
        output_fn("Please enter a number between 1 and {0}.".format(len(options)))


def run_config_wizard(
    workspace: str,
    mode: Optional[str] = None,
    home: Optional[Path] = None,
    host: str = "auto",
    input_fn: Any = input,
    output_fn: Any = print,
) -> Dict[str, Any]:
    """Zero-LLM interactive terminal wizard for role model and effort settings."""
    effective_mode = mode or "orch-loop"
    current = resolve_config(workspace, mode=effective_mode, home=home, host=host)
    active_host = current["host"]
    _print_resolved_table(current, output_fn)

    action = _prompt_menu_choice(
        "Choose action / target scope:",
        [
            ("Global (~/.orch-suite/config.json)", "global"),
            ("Project (.orch/config.json)", "project"),
            ("Reset config to defaults", "reset"),
            ("Exit (no changes)", "exit"),
        ],
        default_key="1",
        input_fn=input_fn,
        output_fn=output_fn,
    )
    if action in (None, "exit"):
        return {"action": "noop", "resolved": current}

    if action == "reset":
        reset_scope = _prompt_menu_choice(
            "Reset which config scope?",
            [
                ("Global (~/.orch-suite/config.json)", "global"),
                ("Project (.orch/config.json)", "project"),
                ("All (global + project)", "all"),
            ],
            default_key="3",
            input_fn=input_fn,
            output_fn=output_fn,
        )
        if reset_scope is None:
            return {"action": "noop", "resolved": current}
        res = reset_config(reset_scope, workspace, mode=mode, home=home)
        _print_resolved_table(res["resolved"], output_fn)
        return {"action": "reset", "result": res}

    cur_p = current["planner"]
    cur_e = current["executor"]
    discovered = list(current.get("discovered_models") or [])

    def _build_model_menu_options(cur_model: str) -> List[Tuple[str, str]]:
        opts: List[Tuple[str, str]] = [
            ("keep current ({0})".format(cur_model), ""),
            ("inherit (follow active session)", "inherit"),
        ]
        for item in discovered:
            slots_str = "/".join(item.get("slots") or [])
            lbl = item.get("label") or item["id"]
            if lbl != item["id"]:
                text = "{0} [{1}] ({2})".format(lbl, item["id"], slots_str)
            else:
                text = "{0} ({1})".format(item["id"], slots_str)
            opts.append((text, item["id"]))
        return opts

    def _build_effort_menu_options(cur_effort: str, supported: List[str]) -> List[Tuple[str, str]]:
        opts: List[Tuple[str, str]] = [("keep current ({0})".format(cur_effort), "")]
        for eff in supported:
            opts.append((eff, eff))
        return opts

    p_model = _prompt_menu_choice(
        "Planner model (host={0}):".format(active_host),
        _build_model_menu_options(cur_p["model"]),
        default_key="1",
        input_fn=input_fn,
        output_fn=output_fn,
        allow_custom=True,
        validator=validate_model_name,
    )
    if p_model is None:
        return {"action": "noop", "resolved": current}

    p_efforts = get_effort_options_for_model(p_model or cur_p["model"], discovered, host=active_host)
    if p_efforts == ["inherit"]:
        output_fn("Planner effort: host/model manages effort automatically (inherit).")
        p_effort = "inherit" if cur_p["effort"] != "inherit" else ""
    else:
        p_effort = _prompt_menu_choice(
            "Planner effort:",
            _build_effort_menu_options(cur_p["effort"], p_efforts),
            default_key="1",
            input_fn=input_fn,
            output_fn=output_fn,
        )
        if p_effort is None:
            return {"action": "noop", "resolved": current}

    e_model = _prompt_menu_choice(
        "Executor model (host={0}):".format(active_host),
        _build_model_menu_options(cur_e["model"]),
        default_key="1",
        input_fn=input_fn,
        output_fn=output_fn,
        allow_custom=True,
        validator=validate_model_name,
    )
    if e_model is None:
        return {"action": "noop", "resolved": current}

    e_efforts = get_effort_options_for_model(e_model or cur_e["model"], discovered, host=active_host)
    if e_efforts == ["inherit"]:
        output_fn("Executor effort: host/model manages effort automatically (inherit).")
        e_effort = "inherit" if cur_e["effort"] != "inherit" else ""
    else:
        e_effort = _prompt_menu_choice(
            "Executor effort:",
            _build_effort_menu_options(cur_e["effort"], e_efforts),
            default_key="1",
            input_fn=input_fn,
            output_fn=output_fn,
        )
        if e_effort is None:
            return {"action": "noop", "resolved": current}

    updates: Dict[str, Dict[str, Optional[str]]] = {}
    if p_model or p_effort:
        updates["planner"] = {
            "model": p_model or None,
            "effort": p_effort or None,
        }
    if e_model or e_effort:
        updates["executor"] = {
            "model": e_model or None,
            "effort": e_effort or None,
        }

    if not updates:
        output_fn("No changes selected.")
        return {"action": "noop", "resolved": current}

    res = update_config(action, workspace, updates, mode=mode, home=home)
    _print_resolved_table(res["resolved"], output_fn)
    return {"action": "updated", "result": res}

