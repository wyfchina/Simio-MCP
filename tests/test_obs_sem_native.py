from __future__ import annotations

import json
import sqlite3
import zipfile
from pathlib import Path

from simio_mcp.metrics import reset_metrics_for_tests
from simio_mcp.package import generate_simulation_evidence, inspect_runtime_logs
from simio_mcp.server import handle_request


def _write_config(path: Path, **overrides: object) -> Path:
    config = {
        "read_roots": ["."],
        "write_roots": [".tmp", "runs"],
        "import_roots": ["."],
        "audit_path": ".tmp/obs-audit.jsonl",
        "log_path": ".tmp/obs-product.jsonl",
        "enabled_tool_classes": ["read", "derive_model", "run_simulation", "structural_mutation", "admin"],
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


def _counter(snapshot: dict[str, object], name: str, **labels: str) -> float:
    for item in snapshot.get("counters", []):
        if item["name"] == name and all(item.get("labels", {}).get(key) == value for key, value in labels.items()):
            return float(item["value"])
    return 0.0


def test_metrics_json_prometheus_and_disabled_config(tmp_path: Path, monkeypatch) -> None:
    reset_metrics_for_tests()
    config_path = _write_config(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SIMIO_MCP_CONFIG", str(config_path))

    _call_tool("simio_explain_result", {"result": {"statuses": {"plan_run_completed": True}}})
    _call_tool("simio_missing", {})
    metrics = _call_tool("simio_get_metrics", {})
    prometheus = _call_tool("simio_get_metrics", {"format": "prometheus"})

    snapshot = metrics["snapshot"]
    assert snapshot["enabled"] is True
    assert _counter(snapshot, "simio_mcp_tool_calls_total", tool_name="simio_explain_result", status="succeeded") == 1
    assert _counter(snapshot, "simio_mcp_tool_failures_total", tool_name="simio_missing", error_code="SIMIO_MCP_TOOL_NOT_FOUND") == 1
    assert "simio_mcp_tool_calls_total" in prometheus["text"]

    disabled_config = _write_config(tmp_path, metrics_enabled=False)
    monkeypatch.setenv("SIMIO_MCP_CONFIG", str(disabled_config))
    disabled = _call_tool("simio_get_metrics", {})
    assert disabled["snapshot"]["enabled"] is False
    assert disabled["snapshot"]["status"] == "disabled"


def test_queue_wip_station_semantics_from_table_states(tmp_path: Path) -> None:
    db_path = tmp_path / "TableStates.sqlite"
    with sqlite3.connect(db_path) as conn:
        conn.execute("create table QueueStats_PlanValues (QueueLength real, QueueTime real)")
        conn.executemany("insert into QueueStats_PlanValues values (?, ?)", [(2.0, 5.0), (4.0, 7.0)])
        conn.execute("create table WipStats_PlanValues (AverageWip real)")
        conn.executemany("insert into WipStats_PlanValues values (?)", [(3.0,), (9.0,)])
        conn.execute("create table StationContent_PlanValues (AverageStationContent real)")
        conn.execute("insert into StationContent_PlanValues values (6.0)")

    model = tmp_path / "result.spfx"
    with zipfile.ZipFile(model, "w") as archive:
        archive.write(db_path, "Results/Model/TableStates.sqlite")

    logs = inspect_runtime_logs(model)
    evidence = generate_simulation_evidence(model, model_id="queue-demo")

    assert logs["queue_semantics"]["coverage"] == "decoded"
    assert logs["queue_semantics"]["queue_length"]["mean"] == 3.0
    assert evidence["coverage"]["queue_semantics"] == "decoded"
    assert evidence["coverage"]["wip_semantics"] == "decoded"
    assert evidence["coverage"]["station_content"] == "decoded"
    assert evidence["kpis"]["queue_time_minutes"]["mean"] == 6.0
    assert evidence["kpis"]["wip_statistics"]["max"] == 9.0
    assert evidence["kpis"]["station_content"]["mean"] == 6.0


def test_station_content_does_not_claim_queue_length(tmp_path: Path) -> None:
    db_path = tmp_path / "TableStates.sqlite"
    with sqlite3.connect(db_path) as conn:
        conn.execute("create table StationContent_PlanValues (AverageStationContent real)")
        conn.execute("insert into StationContent_PlanValues values (11.0)")

    model = tmp_path / "station-only.spfx"
    with zipfile.ZipFile(model, "w") as archive:
        archive.write(db_path, "Results/Model/TableStates.sqlite")

    evidence = generate_simulation_evidence(model, model_id="station-only")

    assert evidence["coverage"]["station_content"] == "decoded"
    assert evidence["coverage"]["queue_semantics"] != "decoded"
    assert evidence["kpis"]["queue_length"] is None
    assert evidence["kpis"]["station_content"]["mean"] == 11.0


def test_stats_text_semantics_and_native_decoder_attempts(tmp_path: Path) -> None:
    stats_model = tmp_path / "stats-result.spfx"
    stats_text = "Metric,Value\naverage_queue_time,4\naverage_wip,8\naverage_station_content,5\n"
    with zipfile.ZipFile(stats_model, "w") as archive:
        archive.writestr("Results/Model/Interactive_Results.stats", stats_text)

    evidence = generate_simulation_evidence(stats_model, model_id="stats-demo")
    assert evidence["coverage"]["queue_semantics"] == "decoded"
    assert evidence["coverage"]["wip_semantics"] == "decoded"
    assert evidence["coverage"]["station_content"] == "decoded"

    binary_model = tmp_path / "binary-result.spfx"
    with zipfile.ZipFile(binary_model, "w") as archive:
        archive.writestr("Results/Model/Interactive_Results.stats", b"\x00\x01\x02opaque-native")
        archive.writestr("Results/Model/ResourceState.log", b"\x00\x01\x02opaque-native")

    logs = inspect_runtime_logs(binary_model)
    assert logs["stats"][0]["format"] == "binary_unsupported"
    assert logs["logs"][0]["format"] == "binary_unsupported"
    assert logs["decoder_attempts"]
    assert logs["decoder_attempts"][0]["error_code"] == "SIMIO_MCP_NATIVE_DECODER_UNAVAILABLE"
