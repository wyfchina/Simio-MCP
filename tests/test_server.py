from __future__ import annotations

import io
import json

from simio_mcp.server import handle_request, iter_jsonrpc_messages, write_jsonrpc_message


def test_initialize_ping_and_tools_list() -> None:
    initialize = handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    ping = handle_request({"jsonrpc": "2.0", "id": 2, "method": "ping", "params": {}})
    tools = handle_request({"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}})

    assert initialize is not None
    assert initialize["result"]["capabilities"] == {"tools": {}}
    assert ping == {"jsonrpc": "2.0", "id": 2, "result": {}}
    assert tools is not None
    tool_names = {tool["name"] for tool in tools["result"]["tools"]}
    assert "simio_environment_check" in tool_names
    assert "simio_run_plan" in tool_names
    assert "simio_run_risk_analysis" in tool_names
    assert "simio_run_experiment" in tool_names
    assert "simio_generate_simulation_evidence" in tool_names
    assert "simio_read_runtime_logs" in tool_names
    assert "simio_import_table_from_excel" in tool_names
    assert "simio_update_schedule" in tool_names
    assert "simio_create_object_or_link" in tool_names
    assert "simio_get_metrics" in tool_names
    assert "simio_probe_native_decoders" in tool_names
    assert "simio_probe_user_extensions" in tool_names
    assert "simio_list_extension_registry" in tool_names
    assert "simio_get_extension_registry_entry" in tool_names
    assert "simio_validate_extension_fragment" in tool_names
    assert "simio_validate_process_design_contract" in tool_names
    assert "simio_apply_extension_fragment" in tool_names
    assert "simio_probe_process_calendar_api" in tool_names
    assert "simio_probe_object_process_api" in tool_names
    assert "simio_probe_object_property_write_api" in tool_names
    assert "simio_get_process_capability_matrix" in tool_names
    assert "simio_apply_controlled_process_update" in tool_names
    assert "simio_apply_controlled_assignment_update" in tool_names
    assert "simio_list_process_fragments" in tool_names
    assert "simio_get_process_fragment" in tool_names
    assert "simio_apply_process_fragment" in tool_names
    assert "simio_list_templates" in tool_names
    assert "simio_get_template" in tool_names
    assert "simio_normalize_experiment_results" in tool_names
    assert "simio_validate_structural_semantics" in tool_names
    assert "simio_validate_desktop_readiness" in tool_names


def test_tool_call_has_structured_content() -> None:
    response = handle_request(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "simio_explain_result",
                "arguments": {"result": {"statuses": {"plan_run_completed": True}}},
            },
        }
    )

    assert response is not None
    result = response["result"]
    assert result["isError"] is False
    assert isinstance(result["structuredContent"], dict)
    assert result["content"][0]["type"] == "text"


def test_unknown_tool_returns_tool_error_result() -> None:
    response = handle_request(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "simio_missing", "arguments": {}},
        }
    )

    assert response is not None
    assert "error" not in response
    assert response["result"]["isError"] is True
    assert response["result"]["structuredContent"]["error"]["code"] == "SIMIO_MCP_TOOL_NOT_FOUND"


def test_content_length_framing_round_trip() -> None:
    payload = {"jsonrpc": "2.0", "id": 7, "method": "ping", "params": {}}
    output = io.BytesIO()

    write_jsonrpc_message(output, payload)
    output.seek(0)

    assert list(iter_jsonrpc_messages(output)) == [payload]


def test_line_delimited_json_is_accepted() -> None:
    payload = {"jsonrpc": "2.0", "id": 7, "method": "ping", "params": {}}
    stream = io.BytesIO(json.dumps(payload).encode("utf-8") + b"\n")

    assert list(iter_jsonrpc_messages(stream)) == [payload]
