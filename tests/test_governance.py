from __future__ import annotations

import json
from pathlib import Path

from simio_mcp.server import handle_request


def _write_config(path: Path, **overrides: object) -> Path:
    config = {
        "read_roots": ["."],
        "write_roots": ["runs", ".tmp"],
        "import_roots": ["."],
        "audit_path": ".tmp/audit.jsonl",
        "enabled_tool_classes": ["read", "derive_model", "run_simulation", "structural_mutation", "admin"],
        "allow_overwrite": False,
        "max_rows": 10,
        "max_import_file_bytes": 32,
        "max_table_updates": 2,
        "max_scenario_table_updates": 1,
        "max_timeout_seconds": 20,
        "max_concurrent_runs": 1,
        "max_queue_size": 2,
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


def test_path_policy_rejects_read_outside_configured_roots(tmp_path: Path, monkeypatch) -> None:
    config_path = _write_config(tmp_path, read_roots=["model"], write_roots=["runs"])
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SIMIO_MCP_CONFIG", str(config_path))

    result = _call_tool("simio_inspect_package", {"model_path": "outside/demo.spfx"})

    assert result["error"]["code"] == "SIMIO_MCP_PATH_DENIED"


def test_tool_class_can_be_disabled_without_disabling_read_tools(tmp_path: Path, monkeypatch) -> None:
    config_path = _write_config(tmp_path, enabled_tool_classes=["read", "admin"])
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SIMIO_MCP_CONFIG", str(config_path))

    run_result = _call_tool("simio_run_plan", {"model_path": "model/demo.spfx"})
    read_result = _call_tool("simio_object_modeling_capabilities", {})

    assert run_result["error"]["code"] == "SIMIO_MCP_TOOL_CLASS_DISABLED"
    assert read_result["supported"] is True


def test_output_overwrite_requires_policy_and_argument(tmp_path: Path, monkeypatch) -> None:
    model_dir = tmp_path / "model"
    runs_dir = tmp_path / "runs"
    model_dir.mkdir()
    runs_dir.mkdir()
    source = model_dir / "demo.spfx"
    output = runs_dir / "demo-out.spfx"
    source.write_bytes(b"not-a-real-zip")
    output.write_bytes(b"existing")
    config_path = _write_config(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SIMIO_MCP_CONFIG", str(config_path))

    result = _call_tool(
        "simio_update_table_rows",
        {
            "source_model_path": str(source),
            "output_model_path": str(output),
            "table_name": "Orders",
            "updates": [{"where": {"Id": "1"}, "set": {"Qty": "2"}}],
        },
    )

    assert result["error"]["code"] == "SIMIO_MCP_OUTPUT_EXISTS"


def test_limits_and_audit_log_are_enforced(tmp_path: Path, monkeypatch) -> None:
    config_path = _write_config(tmp_path, max_rows=3)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SIMIO_MCP_CONFIG", str(config_path))

    result = _call_tool("simio_extract_results", {"model_path": "runs/missing.spfx", "max_rows": 4})
    audit_path = tmp_path / ".tmp" / "audit.jsonl"

    assert result["error"]["code"] == "SIMIO_MCP_LIMIT_EXCEEDED"
    assert audit_path.exists()
    audit = json.loads(audit_path.read_text(encoding="utf-8").splitlines()[-1])
    assert audit["tool_name"] == "simio_extract_results"
    assert audit["error_code"] == "SIMIO_MCP_LIMIT_EXCEEDED"
    assert "max_rows" not in audit


def test_import_file_size_limit_is_enforced(tmp_path: Path, monkeypatch) -> None:
    model_dir = tmp_path / "model"
    runs_dir = tmp_path / "runs"
    data_dir = tmp_path / "data"
    model_dir.mkdir()
    runs_dir.mkdir()
    data_dir.mkdir()
    source = model_dir / "demo.spfx"
    import_file = data_dir / "large.csv"
    source.write_bytes(b"zip")
    import_file.write_text("A\n" + ("x" * 64), encoding="utf-8")
    config_path = _write_config(tmp_path, max_import_file_bytes=8)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SIMIO_MCP_CONFIG", str(config_path))

    result = _call_tool(
        "simio_import_table_from_excel",
        {
            "source_model_path": str(source),
            "output_model_path": "runs/out.spfx",
            "table_name": "Orders",
            "import_file_path": str(import_file),
        },
    )

    assert result["error"]["code"] == "SIMIO_MCP_LIMIT_EXCEEDED"


def test_host_context_required_and_role_policy(tmp_path: Path, monkeypatch) -> None:
    config_path = _write_config(
        tmp_path,
        require_host_context=True,
        allowed_tenants=["tenant-a"],
        tool_class_roles={"read": ["simio_reader"]},
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SIMIO_MCP_CONFIG", str(config_path))

    missing = _call_tool("simio_object_modeling_capabilities", {})
    wrong_tenant = _call_tool(
        "simio_object_modeling_capabilities",
        {"_context": {"caller_id": "u1", "tenant_id": "tenant-b", "roles": ["simio_reader"]}},
    )
    wrong_role = _call_tool(
        "simio_object_modeling_capabilities",
        {"_context": {"caller_id": "u1", "tenant_id": "tenant-a", "roles": ["viewer"]}},
    )
    allowed = _call_tool(
        "simio_object_modeling_capabilities",
        {"_context": {"caller_id": "u1", "tenant_id": "tenant-a", "roles": ["simio_reader"]}},
    )

    assert missing["error"]["code"] == "SIMIO_MCP_AUTH_REQUIRED"
    assert wrong_tenant["error"]["code"] == "SIMIO_MCP_TENANT_DENIED"
    assert wrong_role["error"]["code"] == "SIMIO_MCP_ROLE_DENIED"
    assert allowed["supported"] is True


def test_audit_records_host_context_summary(tmp_path: Path, monkeypatch) -> None:
    config_path = _write_config(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SIMIO_MCP_CONFIG", str(config_path))

    _call_tool(
        "simio_object_modeling_capabilities",
        {"_context": {"caller_id": "user-1", "tenant_id": "tenant-a", "session_id": "s1", "roles": ["simio_reader"]}},
    )
    audit_path = tmp_path / ".tmp" / "audit.jsonl"
    audit = json.loads(audit_path.read_text(encoding="utf-8").splitlines()[-1])

    assert audit["caller_summary"]["caller_id"] == "user-1"
    assert audit["caller_summary"]["tenant_id"] == "tenant-a"
    assert audit["caller_summary"]["roles"] == ["simio_reader"]
