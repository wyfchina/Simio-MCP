from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

from .process_fragments import SIMIO_MCP_PROCESS_FRAGMENT_NOT_FOUND, select_process_fragment


SIMIO_MCP_EXTENSION_NOT_FOUND = "SIMIO_MCP_EXTENSION_NOT_FOUND"
SIMIO_MCP_EXTENSION_UNAVAILABLE = "SIMIO_MCP_EXTENSION_UNAVAILABLE"
SIMIO_MCP_EXTENSION_FRAGMENT_UNSAFE = "SIMIO_MCP_EXTENSION_FRAGMENT_UNSAFE"


def list_extension_registry(extension_registry: dict[str, Any] | None) -> dict[str, Any]:
    entries = _normalize_extension_registry(extension_registry)
    return {
        "schema": "simio.extension_registry.v1",
        "extension_count": len(entries),
        "extensions": [_public_extension(entry) for entry in entries],
    }


def get_extension_registry_entry(extension_registry: dict[str, Any] | None, extension_id: str) -> dict[str, Any]:
    entry = _find_extension(extension_registry, extension_id)
    if entry is None:
        return {
            "found": False,
            "error": _error(
                SIMIO_MCP_EXTENSION_NOT_FOUND,
                "Extension is not registered.",
                {"extension_id": extension_id},
            )["error"],
        }
    return {"found": True, "extension": _public_extension(entry)}


def validate_extension_fragment(
    template_registry: dict[str, Any] | None,
    extension_registry: dict[str, Any] | None,
    *,
    fragment_id: str,
    template_id: str | None = None,
    template_version: str | None = None,
    probe_result: dict[str, Any] | None = None,
    base_dir: str | Path | None = None,
) -> dict[str, Any]:
    fragment, template_record, template_key, warnings = select_process_fragment(
        template_registry,
        fragment_id=fragment_id,
        template_id=template_id,
        template_version=template_version,
    )
    if fragment is None:
        return {
            "ok": False,
            "schema": "simio.extension_fragment_validation.v1",
            "status": "failed",
            "template_key": template_key,
            "error": _error(
                SIMIO_MCP_PROCESS_FRAGMENT_NOT_FOUND,
                "Process fragment is not registered for this template.",
                {"fragment_id": fragment_id, "template_key": template_key},
            )["error"],
            "warnings": warnings,
        }

    extension_id = _required_extension_id(fragment)
    if not extension_id:
        return {
            "ok": False,
            "schema": "simio.extension_fragment_validation.v1",
            "status": "not_extension_backed",
            "template_key": template_key,
            "fragment": _fragment_summary(fragment),
            "checks": [
                {
                    "id": "fragment.required_extension",
                    "status": "failed",
                    "message": "Fragment does not declare required_extension or extension_reference operation.",
                }
            ],
            "error": _error(
                SIMIO_MCP_EXTENSION_FRAGMENT_UNSAFE,
                "Process fragment is not extension-backed.",
                {"fragment_id": fragment_id},
            )["error"],
            "warnings": warnings,
        }

    entry = _find_extension(extension_registry, extension_id)
    checks: list[dict[str, Any]] = [
        {"id": "fragment.exists", "status": "passed"},
        {"id": "fragment.extension_contract", "status": "passed", "extension_id": extension_id},
    ]
    if entry is None:
        return {
            "ok": False,
            "schema": "simio.extension_fragment_validation.v1",
            "status": "unavailable",
            "template_key": template_key,
            "template": _template_summary(template_record),
            "fragment": _fragment_summary(fragment),
            "required_extension": {"extension_id": extension_id},
            "checks": checks
            + [
                {
                    "id": "extension.registry",
                    "status": "failed",
                    "message": "Required extension is not registered.",
                }
            ],
            "error": _error(
                SIMIO_MCP_EXTENSION_NOT_FOUND,
                "Required extension is not registered.",
                {"extension_id": extension_id, "fragment_id": fragment_id},
            )["error"],
            "warnings": warnings,
        }

    base = Path(base_dir or Path.cwd()).resolve(strict=False)
    path_checks = _check_extension_paths(entry, base)
    probe_checks = _check_probe_result(entry, probe_result)
    all_checks = checks + [{"id": "extension.registry", "status": "passed"}] + path_checks + probe_checks
    unavailable = any(check.get("status") == "failed" for check in all_checks)
    status = "unavailable" if unavailable else "available"
    result: dict[str, Any] = {
        "ok": not unavailable,
        "schema": "simio.extension_fragment_validation.v1",
        "status": status,
        "template_key": template_key,
        "template": _template_summary(template_record),
        "fragment": _fragment_summary(fragment),
        "required_extension": _public_extension(entry),
        "checks": all_checks,
        "warnings": warnings,
        "conservative_interpretation": (
            "Extension-backed Process fragments are enabled only when the required precompiled Simio User "
            "Extension is registered, installed, and probe evidence shows a matching official extension type. "
            "MCP still does not generate free-form internal Process or Step token-flow logic."
        ),
    }
    if unavailable:
        result["error"] = _error(
            SIMIO_MCP_EXTENSION_UNAVAILABLE,
            "Required extension is registered but not currently available.",
            {"extension_id": extension_id, "fragment_id": fragment_id},
        )["error"]
    return result


def _normalize_extension_registry(extension_registry: dict[str, Any] | None) -> list[dict[str, Any]]:
    registry = extension_registry or {}
    raw_entries = registry.get("extensions", registry)
    if isinstance(raw_entries, list):
        candidates = [item for item in raw_entries if isinstance(item, dict)]
    elif isinstance(raw_entries, dict):
        candidates = []
        for key, value in raw_entries.items():
            if isinstance(value, dict):
                record = deepcopy(value)
                record.setdefault("extension_id", key)
                candidates.append(record)
    else:
        candidates = []

    entries: list[dict[str, Any]] = []
    for candidate in candidates:
        extension_id = str(candidate.get("extension_id") or candidate.get("id") or "").strip()
        if not extension_id:
            continue
        record = deepcopy(candidate)
        record["extension_id"] = extension_id
        record["version"] = str(record.get("version") or "")
        record["name"] = str(record.get("name") or extension_id)
        record["assembly_name"] = str(record.get("assembly_name") or record.get("assembly") or "")
        record["extension_type"] = str(record.get("extension_type") or record.get("type") or "")
        record["install_paths"] = _as_str_list(record.get("install_paths") or record.get("install_path"))
        record["required_interfaces"] = _as_str_list(record.get("required_interfaces") or record.get("required_interface"))
        record["known_limitations"] = _as_str_list(record.get("known_limitations"))
        entries.append(record)
    return entries


def _find_extension(extension_registry: dict[str, Any] | None, extension_id: str) -> dict[str, Any] | None:
    return next((entry for entry in _normalize_extension_registry(extension_registry) if entry.get("extension_id") == extension_id), None)


def _public_extension(entry: dict[str, Any]) -> dict[str, Any]:
    return {
        "extension_id": entry.get("extension_id"),
        "name": entry.get("name"),
        "version": entry.get("version"),
        "assembly_name": entry.get("assembly_name"),
        "extension_type": entry.get("extension_type"),
        "required_interfaces": list(entry.get("required_interfaces", [])),
        "install_paths": list(entry.get("install_paths", [])),
        "known_limitations": list(entry.get("known_limitations", [])),
    }


def _check_extension_paths(entry: dict[str, Any], base_dir: Path) -> list[dict[str, Any]]:
    install_paths = entry.get("install_paths", [])
    if not install_paths:
        return [{"id": "extension.install_path", "status": "failed", "message": "No install_paths are registered."}]
    checks: list[dict[str, Any]] = []
    for raw_path in install_paths:
        path = Path(str(raw_path))
        if not path.is_absolute():
            path = base_dir / path
        exists = path.exists()
        checks.append(
            {
                "id": "extension.install_path",
                "status": "passed" if exists else "failed",
                "path": str(path),
                "message": None if exists else "Registered extension path does not exist.",
            }
        )
    return checks


def _check_probe_result(entry: dict[str, Any], probe_result: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(probe_result, dict):
        return [{"id": "extension.probe", "status": "not_run"}]
    detected = probe_result.get("detected_extensions")
    if not isinstance(detected, list):
        return [{"id": "extension.probe", "status": "failed", "message": "Probe result did not include detected_extensions."}]

    required_interfaces = set(entry.get("required_interfaces", []))
    assembly_name = str(entry.get("assembly_name") or "")
    expected_name = str(entry.get("name") or "")
    matches: list[dict[str, Any]] = []
    for item in detected:
        if not isinstance(item, dict):
            continue
        interfaces = set(str(value) for value in item.get("interfaces", []) if value)
        item_assembly = str(item.get("assembly_name") or item.get("assembly") or "")
        item_name = str(item.get("name") or "")
        assembly_matches = not assembly_name or item_assembly == assembly_name or item_assembly.endswith(assembly_name)
        interface_matches = not required_interfaces or bool(required_interfaces.intersection(interfaces))
        name_matches = not expected_name or expected_name in {item_name, str(item.get("type") or "").split(".")[-1]}
        if assembly_matches and interface_matches and name_matches:
            matches.append(item)
    return [
        {
            "id": "extension.probe",
            "status": "passed" if matches else "failed",
            "matches": matches[:5],
            "message": None if matches else "No detected extension matched the registry contract.",
        }
    ]


def _required_extension_id(fragment: dict[str, Any]) -> str:
    required = fragment.get("required_extension")
    if isinstance(required, dict) and required.get("extension_id"):
        return str(required["extension_id"])
    if isinstance(required, str) and required:
        return required
    operations = fragment.get("operations") if isinstance(fragment.get("operations"), list) else []
    for operation in operations:
        if isinstance(operation, dict) and operation.get("type") == "extension_reference" and operation.get("extension_id"):
            return str(operation["extension_id"])
    return ""


def _template_summary(template_record: dict[str, Any] | None) -> dict[str, Any] | None:
    if not template_record:
        return None
    return {
        "template_id": template_record.get("template_id"),
        "template_version": template_record.get("template_version"),
        "source_model_path": template_record.get("source_model_path"),
    }


def _fragment_summary(fragment: dict[str, Any]) -> dict[str, Any]:
    return {
        "fragment_id": fragment.get("fragment_id"),
        "fragment_version": fragment.get("fragment_version"),
        "name": fragment.get("name"),
        "operation_count": len(fragment.get("operations", [])) if isinstance(fragment.get("operations"), list) else 0,
        "operation_types": [
            operation.get("type")
            for operation in fragment.get("operations", [])
            if isinstance(operation, dict)
        ],
        "required_extension": deepcopy(fragment.get("required_extension")),
    }


def _as_str_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(item) for item in value if item not in (None, "")]
    return [str(value)]


def _error(code: str, message: str, details: dict[str, Any]) -> dict[str, Any]:
    return {
        "ok": False,
        "status": "failed",
        "error": {
            "code": code,
            "message": message,
            "details": details,
        },
    }
