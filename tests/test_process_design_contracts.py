from __future__ import annotations

import json
import zipfile
from pathlib import Path

from jsonschema import Draft202012Validator

from simio_mcp import server
from simio_mcp.package import read_table
from simio_mcp.process_design_contracts import (
    SIMIO_MCP_PROCESS_CONTRACT_UNSAFE,
    validate_process_design_contract,
)


def _registry() -> dict:
    return {
        "bicycle-template": {
            "template_id": "bicycle-template",
            "template_version": "2026.06",
            "source_model_path": "model/bicycle.spfx",
            "supported_tables": ["ExtensionParameters"],
            "expected_outputs": ["WipLog"],
            "time_unit_policy": {"default_time_unit": "Minutes"},
            "known_limitations": ["Desktop validation is separate."],
            "validation_checklist": ["Plan run without design-error tolerance"],
            "process_fragments": [
                {
                    "fragment_id": "extension_wip_logger",
                    "fragment_version": "2026.07",
                    "required_extension": {"extension_id": "wip_logger"},
                    "defaults": {"target_table": "WipLog", "entity_state": "ModelEntity.Priority"},
                    "parameter_table": {
                        "model_name": "Model",
                        "table_name": "ExtensionParameters",
                        "key_field": "ParameterName",
                        "value_field": "Value",
                        "allowed_parameters": ["target_table", "entity_state"],
                    },
                    "operations": [
                        {
                            "operation_id": "validate_extension",
                            "type": "extension_reference",
                            "extension_id": "wip_logger",
                            "parameters": {"target_table": "${target_table}", "entity_state": "${entity_state}"},
                        }
                    ],
                }
            ],
        }
    }


def _extensions(path: str) -> dict:
    return {
        "wip_logger": {
            "extension_id": "wip_logger",
            "name": "WipLoggerStep",
            "assembly_name": "Company.Simio.WipLogger.dll",
            "required_interfaces": ["SimioAPI.Extensions.IStepDefinition"],
            "install_paths": [path],
        }
    }


def _probe() -> dict:
    return {
        "ok": True,
        "detected_extensions": [
            {
                "assembly_name": "Company.Simio.WipLogger.dll",
                "name": "WipLoggerStep",
                "interfaces": ["SimioAPI.Extensions.IStepDefinition"],
            }
        ],
    }


def _contract() -> dict:
    return {
        "schema": "simio.process_design_contract.v1",
        "contract_id": "wip-contract",
        "contract_version": "2026.07",
        "trigger": "BeforeProcessing",
        "implementation": {"kind": "extension_backed_fragment", "fragment_id": "extension_wip_logger"},
        "parameters": {"target_table": "WipLog", "entity_state": "ModelEntity.Priority"},
    }


def _write_model(path: Path) -> None:
    xml = """<Table><Row><Properties><Property Name="ParameterName">target_table</Property><Property Name="Value">Old</Property></Properties></Row><Row><Properties><Property Name="ParameterName">entity_state</Property><Property Name="Value">OldState</Property></Properties></Row></Table>"""
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("Models/Model/TableData/ExtensionParameters.xml", xml)


def test_process_design_contract_example_matches_schema() -> None:
    schema = json.loads(Path("schemas/process-design-contract-v1.schema.json").read_text(encoding="utf-8"))
    example = json.loads(Path("extension_authoring_kit/process-design-contract.example.json").read_text(encoding="utf-8"))

    Draft202012Validator(schema).validate(example)


def test_validate_process_design_contract_accepts_extension_backed_contract(tmp_path: Path) -> None:
    dll = tmp_path / "extensions" / "Company.Simio.WipLogger.dll"
    dll.parent.mkdir()
    dll.write_bytes(b"fixture")

    result = validate_process_design_contract(
        _contract(),
        _registry(),
        _extensions("extensions/Company.Simio.WipLogger.dll"),
        template_id="bicycle-template",
        fragment_id="extension_wip_logger",
        probe_result=_probe(),
        require_extension_available=True,
        base_dir=tmp_path,
    )

    assert result["ok"] is True
    assert result["status"] == "valid"
    assert result["rendered_fragment"]["variables"]["target_table"] == "WipLog"


def test_validate_process_design_contract_rejects_freeform_steps() -> None:
    contract = {**_contract(), "steps": [{"type": "Assign"}]}

    result = validate_process_design_contract(
        contract,
        _registry(),
        _extensions("extensions/Company.Simio.WipLogger.dll"),
        template_id="bicycle-template",
        fragment_id="extension_wip_logger",
    )

    assert result["ok"] is False
    assert result["error"]["code"] == SIMIO_MCP_PROCESS_CONTRACT_UNSAFE


def test_apply_extension_fragment_updates_only_parameter_table(tmp_path: Path, monkeypatch) -> None:
    dll = tmp_path / "extensions" / "Company.Simio.WipLogger.dll"
    dll.parent.mkdir()
    dll.write_bytes(b"fixture")
    model_path = tmp_path / "model" / "source.spfx"
    output_path = tmp_path / "runs" / "extension.spfx"
    model_path.parent.mkdir()
    output_path.parent.mkdir()
    _write_model(model_path)

    config = {
        "read_roots": ["."],
        "write_roots": ["runs", ".tmp"],
        "import_roots": ["."],
        "audit_path": ".tmp/audit.jsonl",
        "allow_overwrite": True,
        "template_registry": _registry(),
        "extension_registry": _extensions("extensions/Company.Simio.WipLogger.dll"),
    }
    config_path = tmp_path / "simio_mcp_config.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SIMIO_MCP_CONFIG", str(config_path))

    result = server.tool_apply_extension_fragment(
        {
            "model_path": str(model_path),
            "output_model_path": str(output_path),
            "template_id": "bicycle-template",
            "fragment_id": "extension_wip_logger",
            "contract": _contract(),
            "probe_result": _probe(),
            "require_extension_available": True,
            "run_verification": False,
        }
    )
    rows = read_table(output_path, "ExtensionParameters", limit=10)["rows"]

    assert result["ok"] is True
    assert result["parameter_update"]["updated_rows"] == 2
    assert {row["ParameterName"]: row["Value"] for row in rows} == {
        "target_table": "WipLog",
        "entity_state": "ModelEntity.Priority",
    }
