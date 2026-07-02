from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from .templates import select_template, template_public


SIMIO_MCP_PROCESS_CAPABILITY_NOT_ALLOWED = "SIMIO_MCP_PROCESS_CAPABILITY_NOT_ALLOWED"
SIMIO_MCP_PROCESS_CAPABILITY_UNVERIFIED = "SIMIO_MCP_PROCESS_CAPABILITY_UNVERIFIED"
SIMIO_MCP_PROCESS_WRITE_UNSAFE = "SIMIO_MCP_PROCESS_WRITE_UNSAFE"


PROCESS_STEPS = (
    "discovered",
    "readable",
    "writable",
    "save_verified",
    "reload_verified",
    "run_verified",
    "evidence_verified",
)


DEFAULT_PROCESS_CAPABILITIES: tuple[dict[str, Any], ...] = (
    {
        "capability_id": "processing_time",
        "kind": "scalar_property",
        "property_name": "ProcessingTime",
        "write_policy": "controlled",
        "safe_probe_value": "1",
        "requires_run_verification": True,
    },
    {
        "capability_id": "process_type",
        "kind": "scalar_property",
        "property_name": "ProcessType",
        "write_policy": "read_only_until_verified",
    },
    {
        "capability_id": "before_processing_addon_process",
        "kind": "addon_process_ref",
        "property_name": "BeforeProcessingAddOnProcess",
        "write_policy": "read_only",
    },
    {
        "capability_id": "after_processing_addon_process",
        "kind": "addon_process_ref",
        "property_name": "AfterProcessingAddOnProcess",
        "write_policy": "read_only",
    },
    {
        "capability_id": "processing_addon_process",
        "kind": "addon_process_ref",
        "property_name": "ProcessingAddOnProcess",
        "write_policy": "read_only",
    },
    {
        "capability_id": "entered_addon_process",
        "kind": "addon_process_ref",
        "property_name": "EnteredAddOnProcess",
        "write_policy": "read_only",
    },
    {
        "capability_id": "exited_addon_process",
        "kind": "addon_process_ref",
        "property_name": "ExitedAddOnProcess",
        "write_policy": "read_only",
    },
    {
        "capability_id": "assignments_before_processing",
        "kind": "assignment_collection",
        "property_name": "AssignmentsBeforeProcessing",
        "write_policy": "read_only",
    },
    {
        "capability_id": "assignments_after_processing",
        "kind": "assignment_collection",
        "property_name": "AssignmentsAfterProcessing",
        "write_policy": "read_only",
    },
    {
        "capability_id": "assignments_on_entering",
        "kind": "assignment_collection",
        "property_name": "AssignmentsOnEntering",
        "write_policy": "read_only",
    },
    {
        "capability_id": "assignments_before_exiting",
        "kind": "assignment_collection",
        "property_name": "AssignmentsBeforeExiting",
        "write_policy": "read_only",
    },
    {
        "capability_id": "processing_tasks",
        "kind": "task_collection",
        "property_name": "ProcessingTasks",
        "write_policy": "read_only",
    },
    {
        "capability_id": "secondary_resources_for_processing",
        "kind": "task_collection",
        "property_name": "SecondaryResourcesForProcessing",
        "write_policy": "read_only",
    },
)


@dataclass(frozen=True)
class CapabilitySelection:
    selected_template_key: str | None
    template_record: dict[str, Any] | None
    capabilities: list[dict[str, Any]]
    warnings: list[str]


def select_process_capabilities(
    template_registry: dict[str, Any] | None,
    *,
    template_id: str | None = None,
    template_version: str | None = None,
) -> CapabilitySelection:
    selected_key, template_record, warnings = select_template(
        template_registry,
        template_id=template_id,
        template_version=template_version,
    )
    capabilities = _normalize_capabilities(template_record.get("process_capabilities") if template_record else None)
    if template_record is None:
        warnings.append("No matching template process_capabilities were configured; using conservative default candidates.")
    elif not template_record.get("process_capabilities"):
        warnings.append("Template does not define process_capabilities; using conservative default candidates.")
    return CapabilitySelection(selected_key, template_record, capabilities, warnings)


def build_process_capability_matrix(
    probe_result: dict[str, Any],
    template_registry: dict[str, Any] | None,
    *,
    template_id: str | None = None,
    template_version: str | None = None,
    verification_results: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    selection = select_process_capabilities(
        template_registry,
        template_id=template_id,
        template_version=template_version,
    )
    inventory = _inventory_names(probe_result)
    verification_results = verification_results or {}
    rows = [
        _matrix_row(capability, inventory, verification_results.get(str(capability.get("capability_id"))))
        for capability in selection.capabilities
    ]
    return {
        "schema": "simio.process_capability_matrix.v1",
        "status": "ok" if probe_result.get("ok") is not False else "probe_failed",
        "template_key": selection.selected_template_key,
        "template": template_public(selection.template_record) if selection.template_record else None,
        "model_selection": probe_result.get("model_selection"),
        "source_probe": {
            "ok": probe_result.get("ok"),
            "action": probe_result.get("action"),
            "model_path": probe_result.get("model_path"),
            "intelligent_objects": probe_result.get("intelligent_objects"),
        },
        "steps": list(PROCESS_STEPS),
        "capabilities": rows,
        "summary": _summary(rows),
        "warnings": selection.warnings + list(probe_result.get("warnings", [])),
    }


def get_capability_for_update(
    template_registry: dict[str, Any] | None,
    *,
    capability_id: str,
    template_id: str | None = None,
    template_version: str | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str | None, dict[str, Any] | None]:
    selection = select_process_capabilities(
        template_registry,
        template_id=template_id,
        template_version=template_version,
    )
    capability = next((item for item in selection.capabilities if item.get("capability_id") == capability_id), None)
    if capability is None:
        return None, selection.template_record, selection.selected_template_key, _error(
            SIMIO_MCP_PROCESS_CAPABILITY_NOT_ALLOWED,
            "Process capability is not registered for this template.",
            {"capability_id": capability_id, "template_key": selection.selected_template_key},
        )
    if selection.template_record is None:
        return capability, None, selection.selected_template_key, _error(
            SIMIO_MCP_PROCESS_CAPABILITY_NOT_ALLOWED,
            "A template registry match is required for controlled Process updates.",
            {"capability_id": capability_id, "template_key": selection.selected_template_key},
        )
    if capability.get("write_policy") != "controlled":
        return capability, selection.template_record, selection.selected_template_key, _error(
            SIMIO_MCP_PROCESS_WRITE_UNSAFE,
            "Process capability is not marked controlled for writes.",
            {
                "capability_id": capability_id,
                "write_policy": capability.get("write_policy"),
                "kind": capability.get("kind"),
            },
        )
    if capability.get("kind") != "scalar_property":
        return capability, selection.template_record, selection.selected_template_key, _error(
            SIMIO_MCP_PROCESS_CAPABILITY_UNVERIFIED,
            "V1 only permits controlled scalar_property updates.",
            {"capability_id": capability_id, "kind": capability.get("kind")},
        )
    return capability, selection.template_record, selection.selected_template_key, None


def get_assignment_capability_for_update(
    template_registry: dict[str, Any] | None,
    *,
    capability_id: str,
    template_id: str | None = None,
    template_version: str | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str | None, dict[str, Any] | None]:
    selection = select_process_capabilities(
        template_registry,
        template_id=template_id,
        template_version=template_version,
    )
    capability = next((item for item in selection.capabilities if item.get("capability_id") == capability_id), None)
    if capability is None:
        return None, selection.template_record, selection.selected_template_key, _error(
            SIMIO_MCP_PROCESS_CAPABILITY_NOT_ALLOWED,
            "Assignment capability is not registered for this template.",
            {"capability_id": capability_id, "template_key": selection.selected_template_key},
        )
    if selection.template_record is None:
        return capability, None, selection.selected_template_key, _error(
            SIMIO_MCP_PROCESS_CAPABILITY_NOT_ALLOWED,
            "A template registry match is required for controlled Assignment updates.",
            {"capability_id": capability_id, "template_key": selection.selected_template_key},
        )
    if capability.get("kind") != "assignment_collection":
        return capability, selection.template_record, selection.selected_template_key, _error(
            SIMIO_MCP_PROCESS_CAPABILITY_UNVERIFIED,
            "Controlled Assignment update requires an assignment_collection capability.",
            {"capability_id": capability_id, "kind": capability.get("kind")},
        )
    if capability.get("write_policy") != "controlled":
        return capability, selection.template_record, selection.selected_template_key, _error(
            SIMIO_MCP_PROCESS_WRITE_UNSAFE,
            "Assignment capability is not marked controlled for writes.",
            {
                "capability_id": capability_id,
                "write_policy": capability.get("write_policy"),
                "kind": capability.get("kind"),
            },
        )
    allowed_fields = capability.get("allowed_assignment_fields")
    field_map = capability.get("assignment_field_map")
    if not isinstance(allowed_fields, list) and not isinstance(field_map, dict):
        return capability, selection.template_record, selection.selected_template_key, _error(
            SIMIO_MCP_PROCESS_CAPABILITY_UNVERIFIED,
            "Controlled Assignment update requires allowed_assignment_fields or assignment_field_map in the template.",
            {"capability_id": capability_id},
        )
    return capability, selection.template_record, selection.selected_template_key, None


def _normalize_capabilities(raw: Any) -> list[dict[str, Any]]:
    source = raw if isinstance(raw, list) and raw else list(DEFAULT_PROCESS_CAPABILITIES)
    normalized: list[dict[str, Any]] = []
    for item in source:
        if not isinstance(item, dict):
            continue
        record = deepcopy(item)
        property_name = str(record.get("property_name") or record.get("name") or "").strip()
        if not property_name:
            continue
        record["property_name"] = property_name
        record["capability_id"] = str(record.get("capability_id") or _capability_id(property_name))
        record["kind"] = str(record.get("kind") or _infer_kind(property_name))
        record["write_policy"] = str(record.get("write_policy") or "read_only")
        record["requires_run_verification"] = bool(record.get("requires_run_verification", False))
        normalized.append(record)
    return normalized


def _inventory_names(probe_result: dict[str, Any]) -> set[str]:
    names: set[str] = set()
    inventory = probe_result.get("candidate_inventory") if isinstance(probe_result, dict) else None
    if isinstance(inventory, dict):
        for key in ("direct_property_names", "collection_item_names"):
            values = inventory.get(key)
            for item in values if isinstance(values, list) else []:
                if isinstance(item, dict) and item.get("name"):
                    names.add(str(item["name"]))

    object_surfaces = probe_result.get("object_surfaces")
    for surface in object_surfaces if isinstance(object_surfaces, list) else []:
        _collect_surface_names(surface, names)
    _collect_surface_names(probe_result.get("model_surface"), names)
    return names


def _collect_surface_names(surface: Any, names: set[str]) -> None:
    if not isinstance(surface, dict):
        return
    process_like_properties = surface.get("process_like_properties")
    for item in process_like_properties if isinstance(process_like_properties, list) else []:
        if isinstance(item, dict) and item.get("name"):
            names.add(str(item["name"]))
    process_like_collections = surface.get("process_like_collections")
    for collection in process_like_collections if isinstance(process_like_collections, list) else []:
        if isinstance(collection, dict) and collection.get("name"):
            names.add(str(collection["name"]))
        matching_items = collection.get("matching_items") if isinstance(collection, dict) else None
        for item in matching_items if isinstance(matching_items, list) else []:
            if isinstance(item, dict) and item.get("name"):
                names.add(str(item["name"]))


def _matrix_row(capability: dict[str, Any], inventory: set[str], verification: dict[str, Any] | None) -> dict[str, Any]:
    property_name = str(capability.get("property_name"))
    discovered = property_name in inventory
    steps = {step: False for step in PROCESS_STEPS}
    steps["discovered"] = discovered
    steps["readable"] = discovered
    evidence: dict[str, Any] = {"inventory_match": discovered}
    if verification:
        statuses = verification.get("statuses") if isinstance(verification.get("statuses"), dict) else {}
        steps["writable"] = bool(statuses.get("property_written") or statuses.get("row_values_written"))
        steps["save_verified"] = bool(statuses.get("result_saved"))
        steps["reload_verified"] = bool(statuses.get("saved_model_reloaded"))
        run = verification.get("run") if isinstance(verification.get("run"), dict) else {}
        run_statuses = run.get("statuses") if isinstance(run.get("statuses"), dict) else {}
        steps["run_verified"] = bool(run_statuses.get("plan_run_completed")) and not bool(run.get("design_errors_allowed"))
        parsed = run.get("parsed_results") if isinstance(run.get("parsed_results"), dict) else {}
        steps["evidence_verified"] = bool(parsed.get("coverage") or parsed.get("xml_result_tables") or parsed.get("sqlite_tables"))
        evidence["verification"] = {
            "ok": verification.get("ok"),
            "output_model_path": verification.get("output_model_path"),
            "result_model_path": run.get("result_model_path"),
            "write_method": verification.get("write_method") or verification.get("add_row_method"),
        }
    return {
        "capability_id": capability.get("capability_id"),
        "kind": capability.get("kind"),
        "property_name": property_name,
        "write_policy": capability.get("write_policy"),
        "safe_probe_value": capability.get("safe_probe_value"),
        "requires_run_verification": bool(capability.get("requires_run_verification")),
        "steps": steps,
        "status": _status(steps, capability),
        "evidence": evidence,
    }


def _status(steps: dict[str, bool], capability: dict[str, Any]) -> str:
    if all(steps.values()):
        return "proven"
    if steps["writable"] and steps["save_verified"] and steps["reload_verified"]:
        return "writable"
    if steps["readable"]:
        return "readable" if capability.get("write_policy") == "controlled" else "discovered"
    if steps["discovered"]:
        return "discovered"
    if capability.get("write_policy") not in {"controlled", "read_only", "read_only_until_verified"}:
        return "unsafe_to_write"
    return "unsupported"


def _summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    by_status: dict[str, int] = {}
    for row in rows:
        status = str(row.get("status"))
        by_status[status] = by_status.get(status, 0) + 1
    return {
        "capability_count": len(rows),
        "by_status": by_status,
        "proven_capabilities": [row["capability_id"] for row in rows if row.get("status") == "proven"],
        "controlled_writable_candidates": [
            row["capability_id"]
            for row in rows
            if row.get("write_policy") == "controlled" and row.get("kind") in {"scalar_property", "assignment_collection"}
        ],
    }


def _capability_id(property_name: str) -> str:
    chars: list[str] = []
    for index, char in enumerate(property_name):
        if char.isupper() and index > 0:
            chars.append("_")
        chars.append(char.lower() if char.isalnum() else "_")
    return "".join(chars).strip("_")


def _infer_kind(property_name: str) -> str:
    lower = property_name.lower()
    if "addonprocess" in lower or "add_on_process" in lower:
        return "addon_process_ref"
    if "assignment" in lower:
        return "assignment_collection"
    if "task" in lower or "resource" in lower:
        return "task_collection"
    return "scalar_property"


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
