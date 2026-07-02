from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

from .extensions import validate_extension_fragment
from .process_fragments import render_process_fragment, select_process_fragment


SIMIO_MCP_PROCESS_CONTRACT_INVALID = "SIMIO_MCP_PROCESS_CONTRACT_INVALID"
SIMIO_MCP_PROCESS_CONTRACT_UNSAFE = "SIMIO_MCP_PROCESS_CONTRACT_UNSAFE"
SIMIO_MCP_PROCESS_CONTRACT_UNSUPPORTED = "SIMIO_MCP_PROCESS_CONTRACT_UNSUPPORTED"

ALLOWED_TRIGGERS = {
    "BeforeProcessing",
    "AfterProcessing",
    "Entered",
    "Exited",
    "Processing",
    "RunInitialized",
    "RunEnding",
}

UNSAFE_FIELDS = {
    "steps",
    "process_steps",
    "token_flow",
    "addon_process_xml",
    "process_xml",
    "freeform_process",
    "internal_process_logic",
}


def validate_process_design_contract(
    contract: dict[str, Any],
    template_registry: dict[str, Any] | None,
    extension_registry: dict[str, Any] | None,
    *,
    template_id: str | None = None,
    template_version: str | None = None,
    fragment_id: str | None = None,
    variables: dict[str, Any] | None = None,
    probe_result: dict[str, Any] | None = None,
    require_extension_available: bool = False,
    base_dir: str | Path | None = None,
) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    warnings: list[str] = []
    if not isinstance(contract, dict):
        return _failed(
            SIMIO_MCP_PROCESS_CONTRACT_INVALID,
            "Process design contract must be an object.",
            {"actual_type": type(contract).__name__},
            checks,
            warnings,
        )

    unsafe_present = sorted(field for field in UNSAFE_FIELDS if field in contract)
    if unsafe_present:
        checks.append({"id": "contract.no_freeform_process_logic", "status": "failed", "fields": unsafe_present})
        return _failed(
            SIMIO_MCP_PROCESS_CONTRACT_UNSAFE,
            "Process design contract contains free-form internal Process logic fields.",
            {"unsafe_fields": unsafe_present},
            checks,
            warnings,
        )
    checks.append({"id": "contract.no_freeform_process_logic", "status": "passed"})

    resolved_template_id = template_id or str(contract.get("template_id") or "")
    resolved_template_version = template_version or str(contract.get("template_version") or "")
    implementation = contract.get("implementation") if isinstance(contract.get("implementation"), dict) else {}
    implementation_kind = str(implementation.get("kind") or contract.get("implementation_kind") or "extension_backed_fragment")
    if implementation_kind != "extension_backed_fragment":
        checks.append({"id": "contract.implementation_kind", "status": "failed", "actual": implementation_kind})
        return _failed(
            SIMIO_MCP_PROCESS_CONTRACT_UNSUPPORTED,
            "Only extension_backed_fragment implementation is supported in this phase.",
            {"implementation_kind": implementation_kind},
            checks,
            warnings,
        )
    checks.append({"id": "contract.implementation_kind", "status": "passed", "kind": implementation_kind})

    resolved_fragment_id = fragment_id or str(implementation.get("fragment_id") or contract.get("fragment_id") or "")
    if not resolved_fragment_id:
        checks.append({"id": "contract.fragment_id", "status": "failed"})
        return _failed(
            SIMIO_MCP_PROCESS_CONTRACT_INVALID,
            "Process design contract must reference a fragment_id.",
            {},
            checks,
            warnings,
        )
    checks.append({"id": "contract.fragment_id", "status": "passed", "fragment_id": resolved_fragment_id})

    trigger = contract.get("trigger")
    trigger_name = str(trigger.get("event") if isinstance(trigger, dict) else trigger or "")
    if not trigger_name:
        checks.append({"id": "contract.trigger", "status": "failed", "message": "Missing trigger."})
        return _failed(
            SIMIO_MCP_PROCESS_CONTRACT_INVALID,
            "Process design contract must declare a trigger.",
            {},
            checks,
            warnings,
        )
    if trigger_name not in ALLOWED_TRIGGERS:
        checks.append({"id": "contract.trigger", "status": "failed", "trigger": trigger_name, "allowed": sorted(ALLOWED_TRIGGERS)})
        return _failed(
            SIMIO_MCP_PROCESS_CONTRACT_INVALID,
            "Process design contract trigger is not recognized.",
            {"trigger": trigger_name, "allowed": sorted(ALLOWED_TRIGGERS)},
            checks,
            warnings,
        )
    checks.append({"id": "contract.trigger", "status": "passed", "trigger": trigger_name})

    parameters = contract.get("parameters") if isinstance(contract.get("parameters"), dict) else {}
    merged_variables: dict[str, Any] = {}
    merged_variables.update(parameters)
    if isinstance(variables, dict):
        merged_variables.update(variables)

    fragment, template_record, template_key, fragment_warnings = select_process_fragment(
        template_registry,
        fragment_id=resolved_fragment_id,
        template_id=resolved_template_id or None,
        template_version=resolved_template_version or None,
    )
    warnings.extend(fragment_warnings)
    if fragment is None:
        checks.append({"id": "fragment.exists", "status": "failed", "fragment_id": resolved_fragment_id})
        return _failed(
            "SIMIO_MCP_PROCESS_FRAGMENT_NOT_FOUND",
            "Referenced process fragment is not registered for this template.",
            {"fragment_id": resolved_fragment_id, "template_key": template_key},
            checks,
            warnings,
        )
    checks.append({"id": "fragment.exists", "status": "passed", "fragment_id": resolved_fragment_id})

    rendered = render_process_fragment(fragment, merged_variables)
    if rendered.get("ok") is False:
        checks.append({"id": "fragment.variables", "status": "failed", "error": rendered.get("error")})
        return _failed(
            SIMIO_MCP_PROCESS_CONTRACT_INVALID,
            "Process design contract parameters do not satisfy the fragment variables.",
            {"fragment_id": resolved_fragment_id, "render_error": rendered.get("error")},
            checks,
            warnings,
        )
    checks.append({"id": "fragment.variables", "status": "passed", "required_variables": rendered.get("required_variables", [])})

    extension_validation = validate_extension_fragment(
        template_registry,
        extension_registry,
        fragment_id=resolved_fragment_id,
        template_id=resolved_template_id or None,
        template_version=resolved_template_version or None,
        probe_result=probe_result,
        base_dir=base_dir,
    )
    extension_ok = bool(extension_validation.get("ok"))
    extension_status = extension_validation.get("status")
    extension_check_status = "passed" if extension_ok else ("failed" if require_extension_available else "warning")
    checks.append(
        {
            "id": "extension.fragment_available",
            "status": extension_check_status,
            "extension_status": extension_status,
            "error": extension_validation.get("error"),
        }
    )
    if require_extension_available and not extension_ok:
        return _failed(
            extension_validation.get("error", {}).get("code") or "SIMIO_MCP_EXTENSION_UNAVAILABLE",
            "Required extension-backed fragment is not available.",
            {"fragment_id": resolved_fragment_id, "extension_validation": extension_validation},
            checks,
            warnings,
        )

    output_contract = {
        "schema": "simio.process_design_contract.validation.v1",
        "ok": True,
        "status": "valid" if extension_ok else "valid_extension_unavailable",
        "contract": {
            "contract_id": contract.get("contract_id"),
            "contract_version": contract.get("contract_version"),
            "trigger": trigger_name,
            "implementation_kind": implementation_kind,
            "fragment_id": resolved_fragment_id,
            "template_id": template_record.get("template_id") if template_record else resolved_template_id or None,
            "template_version": template_record.get("template_version") if template_record else resolved_template_version or None,
        },
        "template_key": template_key,
        "rendered_fragment": {
            "fragment_id": rendered.get("fragment_id"),
            "fragment_version": rendered.get("fragment_version"),
            "name": rendered.get("name"),
            "variables": rendered.get("variables", {}),
            "required_variables": rendered.get("required_variables", []),
            "operation_types": [
                operation.get("type")
                for operation in rendered.get("operations", [])
                if isinstance(operation, dict)
            ],
        },
        "extension_validation": extension_validation,
        "checks": checks,
        "warnings": warnings,
        "conservative_interpretation": (
            "This contract validates intent, parameters, and extension-backed fragment availability. "
            "It is not a free-form Process editor and does not encode Simio internal Step/token-flow logic."
        ),
    }
    return output_contract


def _failed(
    code: str,
    message: str,
    details: dict[str, Any],
    checks: list[dict[str, Any]],
    warnings: list[str],
) -> dict[str, Any]:
    return {
        "schema": "simio.process_design_contract.validation.v1",
        "ok": False,
        "status": "failed",
        "checks": checks,
        "warnings": warnings,
        "error": {
            "code": code,
            "message": message,
            "details": deepcopy(details),
        },
    }
