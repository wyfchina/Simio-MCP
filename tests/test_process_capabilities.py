from __future__ import annotations

from simio_mcp.process_capabilities import (
    SIMIO_MCP_PROCESS_CAPABILITY_NOT_ALLOWED,
    SIMIO_MCP_PROCESS_WRITE_UNSAFE,
    build_process_capability_matrix,
    get_assignment_capability_for_update,
    get_capability_for_update,
)


def _probe() -> dict:
    return {
        "ok": True,
        "action": "probe-object-process-api",
        "model_path": "model/bicycle.spfx",
        "candidate_inventory": {
            "collection_item_names": [
                {"name": "ProcessingTime", "count": 3},
                {"name": "AssignmentsBeforeProcessing", "count": 2},
                {"name": "BeforeProcessingAddOnProcess", "count": 2},
            ]
        },
    }


def _registry() -> dict:
    return {
        "bicycle-template": {
            "template_id": "bicycle-template",
            "template_version": "2026.06",
            "source_model_path": "model/bicycle.spfx",
            "supported_tables": ["Routings"],
            "expected_outputs": ["ManufacturingOrdersOutput"],
            "time_unit_policy": {"default_time_unit": "Minutes"},
            "known_limitations": ["Desktop validation is separate."],
            "validation_checklist": ["Plan run without design-error tolerance"],
            "process_capabilities": [
                {
                    "capability_id": "processing_time",
                    "kind": "scalar_property",
                    "property_name": "ProcessingTime",
                    "write_policy": "controlled",
                    "safe_probe_value": "1",
                    "requires_run_verification": True,
                },
                {
                    "capability_id": "assignments_before_processing",
                    "kind": "assignment_collection",
                    "property_name": "AssignmentsBeforeProcessing",
                    "write_policy": "controlled",
                    "assignment_field_map": {
                        "state": "AssignmentsBeforeProcessingStateVariableName",
                        "expression": "AssignmentsBeforeProcessingNewValue",
                    },
                    "allowed_assignment_fields": [
                        "AssignmentsBeforeProcessingStateVariableName",
                        "AssignmentsBeforeProcessingNewValue",
                    ],
                },
                {
                    "capability_id": "assignments_after_processing",
                    "kind": "assignment_collection",
                    "property_name": "AssignmentsAfterProcessing",
                    "write_policy": "read_only",
                },
            ],
        }
    }


def test_process_capability_matrix_uses_template_registry() -> None:
    matrix = build_process_capability_matrix(_probe(), _registry(), template_id="bicycle-template")

    assert matrix["schema"] == "simio.process_capability_matrix.v1"
    assert matrix["template"]["template_id"] == "bicycle-template"
    rows = {row["capability_id"]: row for row in matrix["capabilities"]}
    assert rows["processing_time"]["steps"]["discovered"] is True
    assert rows["processing_time"]["steps"]["readable"] is True
    assert rows["processing_time"]["status"] == "readable"
    assert rows["assignments_before_processing"]["status"] == "readable"
    assert rows["assignments_before_processing"]["steps"]["writable"] is False


def test_missing_template_uses_default_candidates_with_warning() -> None:
    matrix = build_process_capability_matrix(_probe(), {}, template_id="missing")

    assert matrix["template"] is None
    assert any("default candidates" in warning for warning in matrix["warnings"])
    rows = {row["capability_id"]: row for row in matrix["capabilities"]}
    assert "processing_time" in rows


def test_processing_time_can_be_marked_proven_by_verification() -> None:
    verification = {
        "processing_time": {
            "ok": True,
            "output_model_path": "runs/probe.spfx",
            "write_method": "W.Wr.Value",
            "statuses": {
                "property_written": True,
                "result_saved": True,
                "saved_model_reloaded": True,
            },
            "run": {
                "ok": True,
                "result_model_path": "runs/probe.result.spfx",
                "design_errors_allowed": False,
                "statuses": {"plan_run_completed": True},
                "parsed_results": {"coverage": ["Runtime table states were found."]},
            },
        }
    }

    matrix = build_process_capability_matrix(
        _probe(),
        _registry(),
        template_id="bicycle-template",
        verification_results=verification,
    )

    row = {item["capability_id"]: item for item in matrix["capabilities"]}["processing_time"]
    assert row["status"] == "proven"
    assert all(row["steps"].values())


def test_assignment_capability_can_be_marked_proven_by_verification() -> None:
    verification = {
        "assignments_before_processing": {
            "ok": True,
            "output_model_path": "runs/assignment_probe.spfx",
            "add_row_method": "SimioAPI.IProperties AddRow()",
            "statuses": {
                "row_values_written": True,
                "result_saved": True,
                "saved_model_reloaded": True,
            },
            "run": {
                "ok": True,
                "result_model_path": "runs/assignment_probe.result.spfx",
                "design_errors_allowed": False,
                "statuses": {"plan_run_completed": True},
                "parsed_results": {"coverage": ["Runtime table states were found."]},
            },
        }
    }

    matrix = build_process_capability_matrix(
        _probe(),
        _registry(),
        template_id="bicycle-template",
        verification_results=verification,
    )

    row = {item["capability_id"]: item for item in matrix["capabilities"]}["assignments_before_processing"]
    assert row["status"] == "proven"
    assert row["steps"]["writable"] is True
    assert row["evidence"]["verification"]["write_method"] == "SimioAPI.IProperties AddRow()"


def test_controlled_update_rejects_unknown_and_read_only_capabilities() -> None:
    _, _, _, unknown = get_capability_for_update(
        _registry(),
        capability_id="unknown",
        template_id="bicycle-template",
    )
    assert unknown is not None
    assert unknown["error"]["code"] == SIMIO_MCP_PROCESS_CAPABILITY_NOT_ALLOWED

    _, _, _, read_only = get_capability_for_update(
        _registry(),
        capability_id="assignments_after_processing",
        template_id="bicycle-template",
    )
    assert read_only is not None
    assert read_only["error"]["code"] == SIMIO_MCP_PROCESS_WRITE_UNSAFE


def test_controlled_assignment_update_requires_assignment_collection_allowlist() -> None:
    capability, _, _, error = get_assignment_capability_for_update(
        _registry(),
        capability_id="assignments_before_processing",
        template_id="bicycle-template",
    )
    assert error is None
    assert capability is not None
    assert capability["assignment_field_map"]["state"] == "AssignmentsBeforeProcessingStateVariableName"

    _, _, _, scalar_error = get_assignment_capability_for_update(
        _registry(),
        capability_id="processing_time",
        template_id="bicycle-template",
    )
    assert scalar_error is not None
    assert scalar_error["error"]["code"] != SIMIO_MCP_PROCESS_WRITE_UNSAFE

    _, _, _, read_only = get_assignment_capability_for_update(
        _registry(),
        capability_id="assignments_after_processing",
        template_id="bicycle-template",
    )
    assert read_only is not None
    assert read_only["error"]["code"] == SIMIO_MCP_PROCESS_WRITE_UNSAFE


def test_controlled_update_requires_matching_template() -> None:
    _, _, _, error = get_capability_for_update({}, capability_id="processing_time", template_id="missing")

    assert error is not None
    assert error["error"]["code"] == SIMIO_MCP_PROCESS_CAPABILITY_NOT_ALLOWED
