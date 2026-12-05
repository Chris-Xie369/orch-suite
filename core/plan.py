"""Validate and normalize the execution plan before freezing a run."""
from __future__ import annotations

import datetime
import fnmatch
import hashlib
import json
import re
import shlex
from pathlib import Path, PureWindowsPath
from typing import Any, Dict, List, Optional, TypedDict


_SCHEMA = Path(__file__).resolve().parent.parent / "schemas" / "plan.schema.json"
_TYPES = {"object": dict, "array": list, "string": str, "integer": int, "boolean": bool}


class PlanScope(TypedDict):
    allowed_files: List[str]
    forbidden_files: List[str]
    locked_tests: List[str]


class PlannedCommand(TypedDict):
    command: str
    argv: List[str]
    expected_exit_code: int
    required: bool


class ValidatedPlan(TypedDict):
    plan_id: str
    sha256: str
    scope: PlanScope
    commands: List[PlannedCommand]
    negative_constraints: List[str]
    test_collection: Optional[List[str]]
    verification_inputs: List[str]


def _validate(value: Any, spec: Dict[str, Any], field: str) -> None:
    """Check the schema keywords used by plan.schema.json."""
    supported = {
        "$schema", "$id", "title", "description", "default", "type", "const", "enum",
        "required", "properties", "additionalProperties", "items", "minLength", "minItems", "format",
    }
    if set(spec) - supported:
        raise ValueError("Unsupported plan schema keyword at " + field)
    if type(value) is not _TYPES[spec["type"]]:
        raise ValueError(field + " must be " + spec["type"])
    if ("const" in spec and value != spec["const"]) or ("enum" in spec and value not in spec["enum"]):
        raise ValueError(field + " has an unsupported value")
    if isinstance(value, dict):
        properties = spec["properties"]
        missing = set(spec.get("required", [])) - value.keys()
        extra = value.keys() - properties.keys()
        if missing or (extra and spec.get("additionalProperties") is False):
            raise ValueError("{} missing {} or unexpected {}".format(field, sorted(missing), sorted(extra)))
        for key in value.keys() & properties.keys():
            _validate(value[key], properties[key], field + "." + key)
    elif isinstance(value, list):
        if len(value) < spec.get("minItems", 0):
            raise ValueError(field + " has too few items")
        for index, item in enumerate(value):
            _validate(item, spec["items"], "{}[{}]".format(field, index))
    elif isinstance(value, str):
        if len(value.strip()) < spec.get("minLength", 0):
            raise ValueError(field + " must not be blank")
        if spec.get("format") == "date-time":
            if not re.fullmatch(r"\d{4}-\d\d-\d\d[Tt]\d\d:\d\d:\d\d(?:\.\d+)?(?:[Zz]|[+-]\d\d:\d\d)", value):
                raise ValueError(field + " must be a date-time with a time zone")
            datetime.datetime.fromisoformat(value[:-1] + "+00:00" if value[-1] in "Zz" else value)


def normalize_paths(workspace: Path, paths: List[str], patterns: bool = False) -> List[str]:
    result: List[str] = []
    for raw in paths:
        path = Path(raw.replace("\\", "/"))
        if (not path.parts or path.is_absolute() or PureWindowsPath(raw).drive
                or ".." in path.parts or path.parts[0].lower() in (".git", ".orch")
                or any(part in (".git", ".orch") for part in path.parts)
                or (not patterns and any(char in raw for char in "*?["))):
            raise ValueError("Invalid workspace scope path: " + raw)
        try:
            (workspace / path).resolve().relative_to(workspace)
        except ValueError as exc:
            raise ValueError("Scope path leaves workspace: " + raw) from exc
        result.append(path.as_posix())
    return list(dict.fromkeys(result))


def matches_path(path: str, patterns: List[str]) -> bool:
    for pattern in patterns:
        if path == pattern or path.startswith(pattern.rstrip("/") + "/") or fnmatch.fnmatchcase(path, pattern):
            return True
    return False


def load(workspace: Path, path: str, run_id: str) -> ValidatedPlan:
    plan_path = (workspace / path).resolve()
    plan_path.relative_to(workspace)
    raw = plan_path.read_bytes()
    data = json.loads(raw)
    _validate(data, json.loads(_SCHEMA.read_text(encoding="utf-8")), "plan")
    if data["run_id"] != run_id:
        raise ValueError("plan.run_id does not match the active run")
    scope = data["scope"]
    for key in ("allowed_files", "forbidden_files", "locked_tests"):
        scope[key] = normalize_paths(workspace, scope[key], patterns=key != "locked_tests")
    if set(scope["allowed_files"]) & set(scope["forbidden_files"]):
        raise ValueError("plan.scope assigns the same path to allowed_files and forbidden_files")
    for step in data["steps"]:
        for file in normalize_paths(workspace, step["files"]):
            if not matches_path(file, scope["allowed_files"]) or matches_path(file, scope["forbidden_files"]):
                raise ValueError("Plan step refers to a file outside its write scope: " + file)
    commands = data["verification_commands"]
    seen = []
    for command in commands:
        argv = shlex.split(command["command"])
        if not argv or not argv[0].strip() or argv in seen:
            raise ValueError("plan verification commands must be executable and distinct")
        seen.append(argv)
        command["argv"] = argv
    if not any(command["required"] for command in commands):
        raise ValueError("plan must include at least one required verification command")
    collection = shlex.split(data["test_collection"]) if "test_collection" in data else None
    if collection is not None and (not collection or not collection[0].strip()):
        raise ValueError("plan.test_collection must name an executable command")
    return {
        "test_collection": collection,
        "verification_inputs": normalize_paths(workspace, data.get("verification_inputs", []), patterns=True),
        "plan_id": data["plan_id"],
        "sha256": hashlib.sha256(raw).hexdigest(),
        "scope": scope,
        "commands": commands,
        "negative_constraints": data["negative_constraints"],
    }
