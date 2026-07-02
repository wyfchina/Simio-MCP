from __future__ import annotations

from pathlib import Path
from typing import Any

from . import __version__
from .config import MCPConfig
from .jobs import get_job_manager
from .simio_api import environment_check


def _path_state(path: Path, *, writable: bool = False, write_probe: bool = True) -> dict[str, Any]:
    exists = path.exists()
    state = {
        "path": str(path),
        "exists": exists,
        "is_dir": path.is_dir() if exists else False,
        "writable_probe": None,
        "write_probe_skipped": writable and not write_probe,
    }
    if writable and write_probe:
        probe_dir = path if path.suffix == "" else path.parent
        try:
            probe_dir.mkdir(parents=True, exist_ok=True)
            probe = probe_dir / ".simio_mcp_write_probe"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink(missing_ok=True)
            state["writable_probe"] = True
        except OSError:
            state["writable_probe"] = False
    return state


def build_health_check(
    config: MCPConfig,
    *,
    simio_install_path: str | None = None,
    deep_probe: bool | None = None,
    write_probe: bool | None = None,
) -> dict[str, Any]:
    env = environment_check(simio_install_path)
    manager = get_job_manager(config)
    jobs = manager.list_jobs()
    do_write_probe = config.health_write_probe if write_probe is None else bool(write_probe)
    path_checks = {
        "read_roots": [_path_state(path) for path in config.read_roots],
        "write_roots": [_path_state(path, writable=True, write_probe=do_write_probe) for path in config.write_roots],
        "import_roots": [_path_state(path) for path in config.import_roots],
        "cleanup_roots": [_path_state(path) for path in config.cleanup_roots],
        "audit_path": _path_state(config.audit_path, writable=True, write_probe=do_write_probe),
        "log_path": _path_state(config.log_path, writable=True, write_probe=do_write_probe),
        "job_store_path": _path_state(config.job_store_path, writable=True, write_probe=do_write_probe),
    }
    checks = []
    if not any(item["exists"] for item in path_checks["read_roots"]):
        checks.append({"name": "read_roots", "status": "not_ready", "message": "No configured read root exists."})
    if any(item["writable_probe"] is False for item in path_checks["write_roots"]):
        checks.append({"name": "write_roots", "status": "not_ready", "message": "At least one write root is not writable."})
    if path_checks["audit_path"]["writable_probe"] is False:
        checks.append({"name": "audit_log", "status": "degraded", "message": "Audit log path is not writable."})
    if path_checks["log_path"]["writable_probe"] is False:
        checks.append({"name": "product_log", "status": "degraded", "message": "Product log path is not writable."})
    if not env.get("simio_install_found"):
        checks.append({"name": "simio_install", "status": "degraded", "message": "Simio install was not found at the probed path."})
    if env.get("rlm_running") is False:
        checks.append({"name": "rlm_license", "status": "degraded", "message": "RLM licensing process was not detected."})
    if not checks:
        checks.append({"name": "baseline", "status": "ready", "message": "Configured local MCP prerequisites are available."})

    worst = "ready"
    if any(check["status"] == "not_ready" for check in checks):
        worst = "not_ready"
    elif any(check["status"] == "degraded" for check in checks):
        worst = "degraded"

    return {
        "status": worst,
        "server": {"name": "simio-local-mcp", "version": __version__},
        "config": {
            "base_dir": str(config.base_dir),
            "enabled_tool_classes": sorted(config.enabled_tool_classes),
            "allow_overwrite": config.allow_overwrite,
            "max_concurrent_runs": config.max_concurrent_runs,
            "max_queue_size": config.max_queue_size,
            "retention_days": config.retention_days,
            "readiness_deep_probe": config.readiness_deep_probe if deep_probe is None else bool(deep_probe),
            "health_write_probe": do_write_probe,
            "job_store_path": str(config.job_store_path),
        },
        "checks": checks,
        "paths": path_checks,
        "queue": {
            "known_jobs": len(jobs),
            "active_jobs": sum(1 for job in jobs if job.get("status") in {"queued", "running"}),
            "max_concurrent_runs": config.max_concurrent_runs,
            "max_queue_size": config.max_queue_size,
            "durable_store": str(config.job_store_path),
        },
        "environment": env,
    }
