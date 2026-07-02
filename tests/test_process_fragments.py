from __future__ import annotations

import json
from pathlib import Path

from simio_mcp import server
from simio_mcp.process_fragments import (
    SIMIO_MCP_PROCESS_FRAGMENT_UNSAFE,
    get_process_fragment,
    list_process_fragments,
    render_process_fragment,
)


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
            "process_fragments": [
                {
                    "fragment_id": "priority_assignment",
                    "fragment_version": "2026.07",
                    "name": "Priority Assignment",
                    "defaults": {"state": "ModelEntity.Priority", "expression": "0"},
                    "operations": [
                        {
                            "operation_id": "append_assignment",
                            "type": "assignment_append",
                            "capability_id": "assignments_before_processing",
                            "assignment": {"state": "${state}", "expression": "${expression}"},
                        }
                    ],
                },
                {
                    "fragment_id": "unsafe",
                    "operations": [{"type": "freeform_step_generation", "capability_id": "x"}],
                },
            ],
        }
    }


def test_list_and_get_process_fragments() -> None:
    listed = list_process_fragments(_registry(), template_id="bicycle-template")
    fragment = get_process_fragment(_registry(), template_id="bicycle-template", fragment_id="priority_assignment")

    assert listed["schema"] == "simio.process_fragments.v1"
    assert listed["fragment_count"] == 2
    assert listed["fragments"][0]["fragment_id"] == "priority_assignment"
    assert fragment["found"] is True
    assert fragment["fragment"]["operations"][0]["type"] == "assignment_append"


def test_render_process_fragment_replaces_variables_and_rejects_unsafe_operation() -> None:
    fragment = get_process_fragment(_registry(), template_id="bicycle-template", fragment_id="priority_assignment")["fragment"]
    rendered = render_process_fragment(fragment, {"expression": "1"})

    assert rendered["operations"][0]["assignment"] == {"state": "ModelEntity.Priority", "expression": "1"}
    assert rendered["required_variables"] == ["expression", "state"]

    unsafe = get_process_fragment(_registry(), template_id="bicycle-template", fragment_id="unsafe")["fragment"]
    error = render_process_fragment(unsafe, {})

    assert error["ok"] is False
    assert error["error"]["code"] == SIMIO_MCP_PROCESS_FRAGMENT_UNSAFE


def test_apply_process_fragment_orchestrates_controlled_operations(tmp_path: Path, monkeypatch) -> None:
    config = {
        "read_roots": ["."],
        "write_roots": ["runs", ".tmp"],
        "import_roots": ["."],
        "audit_path": ".tmp/audit.jsonl",
        "allow_overwrite": True,
        "template_registry": _registry(),
    }
    config_path = tmp_path / "simio_mcp_config.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SIMIO_MCP_CONFIG", str(config_path))

    calls: list[dict[str, object]] = []

    def fake_assignment_update(args: dict[str, object]) -> dict[str, object]:
        calls.append(args)
        return {"ok": True, "action": "apply-controlled-assignment-update", "output_model_path": args["output_model_path"]}

    def fake_run(args: dict[str, object], output_model_path: str) -> dict[str, object]:
        return {
            "ok": True,
            "result_model_path": args.get("result_model_path") or "runs/out.result.spfx",
            "statuses": {"plan_run_completed": True},
            "parsed_results": {"coverage": ["Runtime table states were found."]},
        }

    monkeypatch.setattr(server, "tool_apply_controlled_assignment_update", fake_assignment_update)
    monkeypatch.setattr(server, "_run_process_update_verification", fake_run)

    result = server.tool_apply_process_fragment(
        {
            "model_path": "model/bicycle.spfx",
            "output_model_path": "runs/fragment.spfx",
            "result_model_path": "runs/fragment.result.spfx",
            "template_id": "bicycle-template",
            "fragment_id": "priority_assignment",
            "variables": {"expression": "2"},
            "run_verification": True,
        }
    )

    assert result["ok"] is True
    assert calls[0]["assignment"] == {"state": "ModelEntity.Priority", "expression": "2"}
    assert calls[0]["capability_id"] == "assignments_before_processing"
    assert result["fragment"]["operation_count"] == 1
    assert result["evidence_summary"] == ["Runtime table states were found."]
