from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from simio_mcp.governance import MCPPolicyError
from simio_mcp.job_store import JobStore
from simio_mcp.jobs import JobManager, report_job_progress, shutdown_job_manager
from simio_mcp.metrics import REGISTRY, reset_metrics_for_tests
import simio_mcp.server as server
from simio_mcp.server import handle_request


@pytest.fixture(autouse=True)
def _cleanup_jobs():
    yield
    shutdown_job_manager()


def _write_config(path: Path, **overrides: object) -> Path:
    config = {
        "read_roots": ["."],
        "write_roots": ["runs", ".tmp"],
        "import_roots": ["."],
        "audit_path": ".tmp/jobs-audit.jsonl",
        "enabled_tool_classes": ["read", "derive_model", "run_simulation", "structural_mutation", "admin"],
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


def test_submit_and_query_job(tmp_path: Path, monkeypatch) -> None:
    config_path = _write_config(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SIMIO_MCP_CONFIG", str(config_path))
    description, schema, _handler = server.TOOLS["simio_run_plan"]
    monkeypatch.setitem(server.TOOLS, "simio_run_plan", (description, schema, lambda _args: {"ok": True}))

    submitted = _call_tool(
        "simio_submit_job",
        {
            "job_id": "job-demo",
            "tool_name": "simio_run_plan",
            "arguments": {"model_path": "model/missing.spfx"},
        },
    )
    status = _call_tool("simio_get_job_status", {"job_id": "job-demo"})

    assert submitted["job_id"] == "job-demo"
    assert status["status"] in {"queued", "running", "completed", "failed"}


def test_cancel_unknown_job_returns_stable_error(tmp_path: Path, monkeypatch) -> None:
    config_path = _write_config(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SIMIO_MCP_CONFIG", str(config_path))

    result = _call_tool("simio_cancel_job", {"job_id": "missing"})

    assert result["error"]["code"] == "SIMIO_MCP_JOB_NOT_FOUND"


def test_submit_rejects_unsupported_tool(tmp_path: Path, monkeypatch) -> None:
    config_path = _write_config(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SIMIO_MCP_CONFIG", str(config_path))

    result = _call_tool("simio_submit_job", {"tool_name": "simio_read_table", "arguments": {}})

    assert result["error"]["code"] == "SIMIO_MCP_ARGUMENT_ERROR"


def test_job_manager_queue_full_and_queued_cancel() -> None:
    started = threading.Event()
    release = threading.Event()
    manager = JobManager(max_workers=1, max_queue_size=2)

    def blocking_job() -> dict[str, object]:
        started.set()
        release.wait(timeout=5)
        return {"ok": True}

    first = manager.submit("simio_run_plan", {}, blocking_job, job_id="first")
    assert started.wait(timeout=2)
    second = manager.submit("simio_run_plan", {}, lambda: {"ok": True}, job_id="second")
    with pytest.raises(MCPPolicyError) as exc:
        manager.submit("simio_run_plan", {}, lambda: {"ok": True}, job_id="third")

    cancelled = manager.cancel(second.job_id)
    release.set()
    first.future.result(timeout=5)
    manager.shutdown()

    assert exc.value.code == "SIMIO_MCP_QUEUE_FULL"
    assert cancelled.status == "cancelled"


def test_job_manager_records_progress_events() -> None:
    reset_metrics_for_tests()
    manager = JobManager(max_workers=1, max_queue_size=2)

    def progressing_job() -> dict[str, object]:
        report_job_progress("running", 50, "Halfway through fixture.")
        return {"ok": True}

    record = manager.submit("simio_run_plan", {}, progressing_job, job_id="progress")
    record.future.result(timeout=5)
    status = manager.get("progress").public(include_result=True)
    metrics = REGISTRY.snapshot()
    manager.shutdown()

    assert status["status"] == "completed"
    assert status["phase"] == "completed"
    assert status["progress_percent"] == 100
    assert any(event["message"] == "Halfway through fixture." for event in status["events"])
    assert any(
        counter["name"] == "simio_mcp_job_events_total"
        and counter["labels"].get("tool_name") == "simio_run_plan"
        and counter["labels"].get("status") == "completed"
        for counter in metrics["counters"]
    )
    assert any(gauge["name"] == "simio_mcp_jobs_known" and gauge["value"] == 1 for gauge in metrics["gauges"])


def test_job_manager_persists_completed_jobs(tmp_path: Path) -> None:
    store_path = tmp_path / "jobs.sqlite"
    manager = JobManager(max_workers=1, max_queue_size=2, job_store_path=str(store_path))

    record = manager.submit("simio_run_plan", {"model_path": "model/demo.spfx"}, lambda: {"ok": True}, job_id="persisted")
    record.future.result(timeout=5)
    manager.shutdown()

    recovered = JobManager(max_workers=1, max_queue_size=2, job_store_path=str(store_path))
    status = recovered.get("persisted").public(include_result=True)
    recovered.shutdown()

    assert status["status"] == "completed"
    assert status["result"] == {"ok": True}


def test_job_manager_marks_unfinished_persisted_jobs_interrupted(tmp_path: Path) -> None:
    store_path = tmp_path / "jobs.sqlite"
    JobStore(store_path).save(
        {
            "job_id": "running-before-restart",
            "tool_name": "simio_run_plan",
            "arguments": {"model_path": "model/demo.spfx"},
            "status": "running",
            "phase": "running",
            "progress_percent": 50,
            "message": "Running before restart.",
            "events": [],
            "created_at": "2026-06-30T00:00:00+00:00",
            "started_at": "2026-06-30T00:00:01+00:00",
            "ended_at": None,
            "error_code": None,
            "error_message": None,
            "cancel_requested": False,
            "result": None,
        }
    )

    recovered = JobManager(max_workers=1, max_queue_size=2, job_store_path=str(store_path))
    status = recovered.get("running-before-restart").public(include_result=True)
    recovered.shutdown()

    assert status["status"] == "interrupted"
    assert status["error_code"] == "SIMIO_MCP_JOB_INTERRUPTED"
