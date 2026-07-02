from __future__ import annotations

import json
import sqlite3
import zipfile
from pathlib import Path

from simio_mcp.package import generate_simulation_evidence
from simio_mcp.server import handle_request


def _write_config(path: Path, **overrides: object) -> Path:
    config = {
        "read_roots": ["."],
        "write_roots": ["runs", ".tmp"],
        "import_roots": ["."],
        "audit_path": ".tmp/template-audit.jsonl",
        "enabled_tool_classes": ["read", "derive_model", "run_simulation", "structural_mutation", "admin"],
        "template_registry": {
            "bicycle-template": {
                "template_id": "bicycle-template",
                "template_version": "2026.06",
                "source_model_path": "model/bicycle.spfx",
                "supported_tables": ["ManufacturingOrders", "Routings"],
                "expected_outputs": ["ManufacturingOrdersOutput"],
                "time_unit_policy": {"default_time_unit": "Minutes", "date_policy": "absolute"},
                "known_limitations": ["No Desktop visual validation."],
                "validation_checklist": ["TableStates.sqlite present", "ManufacturingOrdersOutput parsed"],
                "result_mapping_id": "bicycle-map",
                "process_fragments": [
                    {
                        "fragment_id": "priority_assignment",
                        "operations": [
                            {
                                "type": "assignment_append",
                                "capability_id": "assignments_before_processing",
                                "assignment": {"state": "ModelEntity.Priority", "expression": "0"},
                            }
                        ],
                    }
                ],
            }
        },
    }
    config.update(overrides)
    config_path = path / "simio_mcp_config.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    return config_path


def _call_tool(name: str, arguments: dict[str, object]) -> dict[str, object]:
    response = handle_request(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        }
    )
    assert response is not None
    return response["result"]["structuredContent"]


def test_template_registry_tools(tmp_path: Path, monkeypatch) -> None:
    config_path = _write_config(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SIMIO_MCP_CONFIG", str(config_path))

    listed = _call_tool("simio_list_templates", {})
    template = _call_tool("simio_get_template", {"template_id": "bicycle-template"})

    assert listed["schema"] == "simio.template_registry.v1"
    assert listed["template_count"] == 1
    assert template["found"] is True
    assert template["template"]["template_version"] == "2026.06"
    assert template["template"]["expected_outputs"] == ["ManufacturingOrdersOutput"]
    assert template["template"]["process_fragments"][0]["fragment_id"] == "priority_assignment"


def test_evidence_freezes_template_registry_metadata(tmp_path: Path) -> None:
    db_path = tmp_path / "TableStates.sqlite"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            create table Table_ManufacturingOrdersOutput_States_PlanValues (
                ScheduledResource text,
                ScheduledStartTime text,
                ScheduledEndTime text,
                ScheduledQuantity real
            )
            """
        )
        conn.execute(
            "insert into Table_ManufacturingOrdersOutput_States_PlanValues values (?, ?, ?, ?)",
            ("Cell-A", "2026-01-01 08:00:00", "2026-01-01 09:00:00", 2.0),
        )

    result_model = tmp_path / "result.spfx"
    with zipfile.ZipFile(result_model, "w") as archive:
        archive.write(db_path, "Results/Model/TableStates.sqlite")
        archive.writestr("Models/Model/TableData/ManufacturingOrders.xml", "<Fragment />")
        archive.writestr("Models/Model/TableData/Routings.xml", "<Fragment />")

    evidence = generate_simulation_evidence(
        result_model,
        template_id="bicycle-template",
        source_model_path="model/bicycle.spfx",
        template_registry={
            "bicycle-template": {
                "template_id": "bicycle-template",
                "template_version": "2026.06",
                "source_model_path": "model/bicycle.spfx",
                "supported_tables": ["ManufacturingOrders", "Routings"],
                "expected_outputs": ["ManufacturingOrdersOutput"],
                "time_unit_policy": {"default_time_unit": "Minutes"},
                "known_limitations": ["No Desktop visual validation."],
                "validation_checklist": ["TableStates.sqlite present"],
                "result_mapping": {"tables": {"output_table": "ManufacturingOrdersOutput"}},
            }
        },
    )

    assert evidence["context"]["template_id"] == "bicycle-template"
    assert evidence["context"]["template_version"] == "2026.06"
    assert evidence["model_ref"]["template_id"] == "bicycle-template"
    assert evidence["raw_evidence_summary"]["template"]["source_model_path"] == "model/bicycle.spfx"
    assert evidence["semantic_evidence"]["template_validation"]["status"] == "validated"
    assert evidence["semantic_evidence"]["template_validation"]["checks"]
    assert evidence["coverage"]["manufacturing_orders_output"] == "parsed"


def test_incomplete_template_registry_record_is_visible_in_evidence(tmp_path: Path) -> None:
    result_model = tmp_path / "result.spfx"
    with zipfile.ZipFile(result_model, "w") as archive:
        archive.writestr("Project.xml", "<Project />")

    evidence = generate_simulation_evidence(
        result_model,
        template_id="incomplete",
        template_registry={"incomplete": {"template_id": "incomplete"}},
    )

    validation = evidence["semantic_evidence"]["template_validation"]
    assert validation["status"] == "incomplete"
    assert "template_version" in validation["missing_required_fields"]
    assert "Template registry record is missing required field" in evidence["warnings"][0]
