from __future__ import annotations

import json
from pathlib import Path

from simio_mcp import server
from simio_mcp.extensions import (
    SIMIO_MCP_EXTENSION_UNAVAILABLE,
    get_extension_registry_entry,
    list_extension_registry,
    validate_extension_fragment,
)
from simio_mcp.process_fragments import render_process_fragment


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
                    "fragment_id": "extension_wip_logger",
                    "fragment_version": "2026.07",
                    "required_extension": {"extension_id": "wip_logger"},
                    "defaults": {"target_table": "WipLog"},
                    "operations": [
                        {
                            "operation_id": "validate_extension",
                            "type": "extension_reference",
                            "extension_id": "wip_logger",
                            "parameters": {"target_table": "${target_table}"},
                        }
                    ],
                }
            ],
        }
    }


def _extensions(path: str = "extensions/missing.dll") -> dict:
    return {
        "wip_logger": {
            "extension_id": "wip_logger",
            "name": "WipLoggerStep",
            "assembly_name": "Company.Simio.WipLogger.dll",
            "extension_type": "IStepDefinition",
            "required_interfaces": ["SimioAPI.Extensions.IStepDefinition"],
            "install_paths": [path],
        }
    }


def test_extension_registry_list_and_get() -> None:
    listed = list_extension_registry(_extensions())
    entry = get_extension_registry_entry(_extensions(), "wip_logger")

    assert listed["schema"] == "simio.extension_registry.v1"
    assert listed["extension_count"] == 1
    assert listed["extensions"][0]["extension_id"] == "wip_logger"
    assert entry["found"] is True
    assert entry["extension"]["required_interfaces"] == ["SimioAPI.Extensions.IStepDefinition"]


def test_extension_reference_fragment_renders_without_capability_id() -> None:
    fragment = _registry()["bicycle-template"]["process_fragments"][0]
    rendered = render_process_fragment(fragment, {"target_table": "CustomWipLog"})

    assert rendered["operations"][0]["type"] == "extension_reference"
    assert rendered["operations"][0]["parameters"]["target_table"] == "CustomWipLog"


def test_validate_extension_fragment_reports_missing_dll(tmp_path: Path) -> None:
    result = validate_extension_fragment(
        _registry(),
        _extensions("extensions/missing.dll"),
        fragment_id="extension_wip_logger",
        template_id="bicycle-template",
        base_dir=tmp_path,
    )

    assert result["ok"] is False
    assert result["status"] == "unavailable"
    assert result["error"]["code"] == SIMIO_MCP_EXTENSION_UNAVAILABLE
    assert any(check["id"] == "extension.install_path" and check["status"] == "failed" for check in result["checks"])


def test_validate_extension_fragment_accepts_matching_probe(tmp_path: Path) -> None:
    dll = tmp_path / "extensions" / "Company.Simio.WipLogger.dll"
    dll.parent.mkdir()
    dll.write_bytes(b"fixture")
    probe_result = {
        "ok": True,
        "detected_extensions": [
            {
                "assembly_name": "Company.Simio.WipLogger.dll",
                "name": "WipLoggerStep",
                "interfaces": ["SimioAPI.Extensions.IStepDefinition"],
            }
        ],
    }

    result = validate_extension_fragment(
        _registry(),
        _extensions("extensions/Company.Simio.WipLogger.dll"),
        fragment_id="extension_wip_logger",
        template_id="bicycle-template",
        probe_result=probe_result,
        base_dir=tmp_path,
    )

    assert result["ok"] is True
    assert result["status"] == "available"
    assert any(check["id"] == "extension.probe" and check["status"] == "passed" for check in result["checks"])


def test_server_extension_tools_use_config(tmp_path: Path, monkeypatch) -> None:
    config = {
        "read_roots": ["."],
        "write_roots": ["runs", ".tmp"],
        "import_roots": ["."],
        "audit_path": ".tmp/audit.jsonl",
        "template_registry": _registry(),
        "extension_registry": _extensions("extensions/missing.dll"),
    }
    config_path = tmp_path / "simio_mcp_config.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SIMIO_MCP_CONFIG", str(config_path))

    listed = server.tool_list_extension_registry({})
    validated = server.tool_validate_extension_fragment(
        {"template_id": "bicycle-template", "fragment_id": "extension_wip_logger"}
    )

    assert listed["extension_count"] == 1
    assert validated["error"]["code"] == SIMIO_MCP_EXTENSION_UNAVAILABLE
