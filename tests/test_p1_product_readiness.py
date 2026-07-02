from __future__ import annotations

import json
import os
import time
from pathlib import Path

from simio_mcp.server import handle_request, main


def _write_config(path: Path, **overrides: object) -> Path:
    config = {
        "read_roots": ["."],
        "write_roots": ["runs", ".tmp"],
        "import_roots": ["."],
        "audit_path": ".tmp/audit.jsonl",
        "log_path": ".tmp/product.jsonl",
        "cleanup_roots": ["runs", ".tmp"],
        "enabled_tool_classes": ["read", "derive_model", "run_simulation", "structural_mutation", "admin"],
        "max_concurrent_runs": 1,
        "max_queue_size": 2,
        "retention_days": 7,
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


def test_health_check_and_product_log(tmp_path: Path, monkeypatch) -> None:
    config_path = _write_config(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SIMIO_MCP_CONFIG", str(config_path))

    health = _call_tool("simio_health_check", {})
    result = _call_tool("simio_object_modeling_capabilities", {})
    log_path = tmp_path / ".tmp" / "product.jsonl"
    events = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]

    assert health["status"] in {"ready", "degraded", "not_ready"}
    assert health["server"]["name"] == "simio-local-mcp"
    assert "queue" in health
    assert result["supported"] is True
    assert any(event["event_type"] == "tool_start" for event in events)
    assert any(event["event_type"] == "tool_end" and event["tool_name"] == "simio_object_modeling_capabilities" for event in events)


def test_cli_health_emits_json(tmp_path: Path, monkeypatch, capsys) -> None:
    config_path = _write_config(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SIMIO_MCP_CONFIG", str(config_path))

    assert main(["--health"]) == 0
    body = json.loads(capsys.readouterr().out)

    assert body["server"]["version"]
    assert body["status"] in {"ready", "degraded", "not_ready"}


def test_health_check_can_skip_write_probe(tmp_path: Path, monkeypatch) -> None:
    config_path = _write_config(tmp_path, health_write_probe=False, write_roots=["missing-write-root"])
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SIMIO_MCP_CONFIG", str(config_path))

    health = _call_tool("simio_health_check", {"write_probe": False})
    write_root_state = health["paths"]["write_roots"][0]

    assert write_root_state["write_probe_skipped"] is True
    assert write_root_state["writable_probe"] is None
    assert not (tmp_path / "missing-write-root").exists()


def test_cleanup_dry_run_confirm_and_path_policy(tmp_path: Path, monkeypatch) -> None:
    config_path = _write_config(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SIMIO_MCP_CONFIG", str(config_path))
    runs = tmp_path / "runs"
    runs.mkdir()
    old_file = runs / "old-result.spfx"
    old_file.write_text("old", encoding="utf-8")
    old_time = time.time() - 20 * 24 * 60 * 60
    os.utime(old_file, (old_time, old_time))

    dry_run = _call_tool("simio_cleanup_artifacts", {"dry_run": True})

    assert dry_run["candidate_count"] == 1
    assert old_file.exists()
    confirmed = _call_tool("simio_cleanup_artifacts", {"dry_run": False, "confirm": True})
    rejected = _call_tool("simio_cleanup_artifacts", {"roots": [str(tmp_path.parent)]})

    assert confirmed["deleted_count"] == 1
    assert not old_file.exists()
    assert rejected["error"]["code"] == "SIMIO_MCP_PATH_DENIED"
