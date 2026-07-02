from __future__ import annotations

import re
from copy import deepcopy
from typing import Any

from .templates import select_template


SIMIO_MCP_PROCESS_FRAGMENT_NOT_FOUND = "SIMIO_MCP_PROCESS_FRAGMENT_NOT_FOUND"
SIMIO_MCP_PROCESS_FRAGMENT_UNSAFE = "SIMIO_MCP_PROCESS_FRAGMENT_UNSAFE"

_VARIABLE_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_ALLOWED_OPERATION_TYPES = {"scalar_property_update", "assignment_append", "extension_reference"}


def list_process_fragments(
    template_registry: dict[str, Any] | None,
    *,
    template_id: str | None = None,
    template_version: str | None = None,
) -> dict[str, Any]:
    selected_key, template_record, warnings = select_template(
        template_registry,
        template_id=template_id,
        template_version=template_version,
    )
    fragments = _normalize_fragments(template_record.get("process_fragments") if template_record else None)
    return {
        "schema": "simio.process_fragments.v1",
        "template_key": selected_key,
        "template_found": template_record is not None,
        "fragment_count": len(fragments),
        "fragments": [_fragment_public(fragment) for fragment in fragments],
        "warnings": warnings,
    }


def get_process_fragment(
    template_registry: dict[str, Any] | None,
    *,
    fragment_id: str,
    template_id: str | None = None,
    template_version: str | None = None,
) -> dict[str, Any]:
    fragment, template_record, template_key, warnings = select_process_fragment(
        template_registry,
        fragment_id=fragment_id,
        template_id=template_id,
        template_version=template_version,
    )
    if fragment is None:
        return {
            "found": False,
            "template_key": template_key,
            "error": _error(
                SIMIO_MCP_PROCESS_FRAGMENT_NOT_FOUND,
                "Process fragment is not registered for this template.",
                {"fragment_id": fragment_id, "template_key": template_key},
            )["error"],
            "warnings": warnings,
        }
    return {
        "found": True,
        "template_key": template_key,
        "template": {
            "template_id": template_record.get("template_id") if template_record else template_id,
            "template_version": template_record.get("template_version") if template_record else template_version,
        },
        "fragment": fragment,
        "warnings": warnings,
    }


def select_process_fragment(
    template_registry: dict[str, Any] | None,
    *,
    fragment_id: str,
    template_id: str | None = None,
    template_version: str | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str | None, list[str]]:
    selected_key, template_record, warnings = select_template(
        template_registry,
        template_id=template_id,
        template_version=template_version,
    )
    fragments = _normalize_fragments(template_record.get("process_fragments") if template_record else None)
    fragment = next((item for item in fragments if item.get("fragment_id") == fragment_id), None)
    return fragment, template_record, selected_key, warnings


def render_process_fragment(fragment: dict[str, Any], variables: dict[str, Any] | None = None) -> dict[str, Any]:
    defaults = fragment.get("defaults") if isinstance(fragment.get("defaults"), dict) else {}
    merged_variables = {str(key): value for key, value in defaults.items()}
    if isinstance(variables, dict):
        merged_variables.update({str(key): value for key, value in variables.items()})
    missing = sorted(_required_variables(fragment) - set(merged_variables))
    if missing:
        return _error(
            "SIMIO_MCP_ARGUMENT_ERROR",
            "Process fragment variables are missing.",
            {"fragment_id": fragment.get("fragment_id"), "missing_variables": missing},
        )
    rendered = _render_value(fragment, merged_variables)
    validation = validate_process_fragment(rendered)
    if validation.get("ok") is False:
        return validation
    rendered["variables"] = merged_variables
    rendered["required_variables"] = sorted(_required_variables(fragment))
    return rendered


def validate_process_fragment(fragment: dict[str, Any]) -> dict[str, Any]:
    operations = fragment.get("operations")
    if not isinstance(operations, list) or not operations:
        return _error(
            SIMIO_MCP_PROCESS_FRAGMENT_UNSAFE,
            "Process fragment must contain at least one operation.",
            {"fragment_id": fragment.get("fragment_id")},
        )
    for index, operation in enumerate(operations):
        if not isinstance(operation, dict):
            return _error(
                SIMIO_MCP_PROCESS_FRAGMENT_UNSAFE,
                "Process fragment operation must be an object.",
                {"fragment_id": fragment.get("fragment_id"), "operation_index": index},
            )
        operation_type = operation.get("type")
        if operation_type not in _ALLOWED_OPERATION_TYPES:
            return _error(
                SIMIO_MCP_PROCESS_FRAGMENT_UNSAFE,
                "Process fragment operation type is not supported.",
                {
                    "fragment_id": fragment.get("fragment_id"),
                    "operation_index": index,
                    "operation_type": operation_type,
                    "allowed_operation_types": sorted(_ALLOWED_OPERATION_TYPES),
                },
            )
        if operation_type == "extension_reference":
            required = fragment.get("required_extension")
            has_extension = bool(operation.get("extension_id")) or (
                isinstance(required, dict) and bool(required.get("extension_id"))
            ) or isinstance(required, str)
            if not has_extension:
                return _error(
                    SIMIO_MCP_PROCESS_FRAGMENT_UNSAFE,
                    "extension_reference operation requires extension_id or fragment required_extension.",
                    {"fragment_id": fragment.get("fragment_id"), "operation_index": index},
                )
            continue
        if not operation.get("capability_id"):
            return _error(
                SIMIO_MCP_PROCESS_FRAGMENT_UNSAFE,
                "Process fragment operation requires capability_id.",
                {"fragment_id": fragment.get("fragment_id"), "operation_index": index},
            )
        if operation_type == "scalar_property_update" and "value" not in operation:
            return _error(
                SIMIO_MCP_PROCESS_FRAGMENT_UNSAFE,
                "scalar_property_update operation requires value.",
                {"fragment_id": fragment.get("fragment_id"), "operation_index": index},
            )
        if operation_type == "assignment_append" and not isinstance(operation.get("assignment"), dict):
            return _error(
                SIMIO_MCP_PROCESS_FRAGMENT_UNSAFE,
                "assignment_append operation requires assignment object.",
                {"fragment_id": fragment.get("fragment_id"), "operation_index": index},
            )
    return {"ok": True}


def _normalize_fragments(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    fragments: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        record = deepcopy(item)
        fragment_id = str(record.get("fragment_id") or record.get("id") or "").strip()
        if not fragment_id:
            continue
        record["fragment_id"] = fragment_id
        record["fragment_version"] = str(record.get("fragment_version") or record.get("version") or "")
        record["name"] = str(record.get("name") or fragment_id)
        record["description"] = str(record.get("description") or "")
        record["defaults"] = record.get("defaults") if isinstance(record.get("defaults"), dict) else {}
        record["operations"] = record.get("operations") if isinstance(record.get("operations"), list) else []
        record["required_variables"] = sorted(_required_variables(record))
        fragments.append(record)
    return fragments


def _fragment_public(fragment: dict[str, Any]) -> dict[str, Any]:
    return {
        "fragment_id": fragment.get("fragment_id"),
        "fragment_version": fragment.get("fragment_version"),
        "name": fragment.get("name"),
        "description": fragment.get("description"),
        "operation_count": len(fragment.get("operations", [])),
        "operation_types": [operation.get("type") for operation in fragment.get("operations", []) if isinstance(operation, dict)],
        "required_variables": list(fragment.get("required_variables", [])),
        "defaults": deepcopy(fragment.get("defaults", {})),
        "required_extension": deepcopy(fragment.get("required_extension")),
        "known_limitations": list(fragment.get("known_limitations", [])) if isinstance(fragment.get("known_limitations"), list) else [],
    }


def _required_variables(value: Any) -> set[str]:
    variables: set[str] = set()
    if isinstance(value, str):
        variables.update(match.group(1) for match in _VARIABLE_PATTERN.finditer(value))
    elif isinstance(value, dict):
        for item in value.values():
            variables.update(_required_variables(item))
    elif isinstance(value, list):
        for item in value:
            variables.update(_required_variables(item))
    return variables


def _render_value(value: Any, variables: dict[str, Any]) -> Any:
    if isinstance(value, str):
        def replace(match: re.Match[str]) -> str:
            replacement = variables.get(match.group(1), "")
            return str(replacement)

        return _VARIABLE_PATTERN.sub(replace, value)
    if isinstance(value, dict):
        return {key: _render_value(item, variables) for key, item in value.items()}
    if isinstance(value, list):
        return [_render_value(item, variables) for item in value]
    return deepcopy(value)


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
