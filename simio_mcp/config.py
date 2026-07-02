from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any


DEFAULT_CONFIG_FILE = "simio_mcp_config.json"
CONFIG_ENV_VAR = "SIMIO_MCP_CONFIG"


@dataclass(frozen=True)
class MCPConfig:
    base_dir: Path
    read_roots: tuple[Path, ...]
    write_roots: tuple[Path, ...]
    import_roots: tuple[Path, ...]
    audit_path: Path
    log_path: Path
    job_store_path: Path
    enabled_tool_classes: frozenset[str]
    allow_overwrite: bool
    health_write_probe: bool
    readiness_deep_probe: bool
    retention_days: int
    cleanup_roots: tuple[Path, ...]
    log_level: str
    result_mappings: dict[str, Any]
    template_registry: dict[str, Any]
    extension_registry: dict[str, Any]
    experiment_mappings: dict[str, Any]
    desktop_validation_rules: dict[str, Any]
    metrics_enabled: bool
    metrics_recent_limit: int
    metrics_histogram_buckets_ms: tuple[float, ...]
    require_host_context: bool
    allowed_tenants: tuple[str, ...]
    tool_class_roles: dict[str, tuple[str, ...]]
    max_rows: int
    max_import_file_bytes: int
    max_table_updates: int
    max_scenario_table_updates: int
    max_timeout_seconds: int
    max_concurrent_runs: int
    max_queue_size: int


def _resolve_path(value: str | Path, base_dir: Path) -> Path:
    path = Path(value)
    if not path.is_absolute():
        path = base_dir / path
    return path.resolve(strict=False)


def _path_tuple(values: list[str] | tuple[str, ...] | None, defaults: list[str], base_dir: Path) -> tuple[Path, ...]:
    raw_values = values if values is not None else defaults
    return tuple(_resolve_path(value, base_dir) for value in raw_values)


def _load_raw_config(base_dir: Path) -> dict[str, Any]:
    config_path = os.environ.get(CONFIG_ENV_VAR)
    path = Path(config_path) if config_path else base_dir / DEFAULT_CONFIG_FILE
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError(f"Simio MCP config must be a JSON object: {path}")
    return data


def load_config(base_dir: str | Path | None = None) -> MCPConfig:
    base = Path(base_dir or Path.cwd()).resolve(strict=False)
    raw = _load_raw_config(base)
    default_classes = ["read", "derive_model", "run_simulation", "structural_mutation", "admin"]
    return MCPConfig(
        base_dir=base,
        read_roots=_path_tuple(raw.get("read_roots"), [".", "model", "runs"], base),
        write_roots=_path_tuple(raw.get("write_roots"), ["runs", ".tmp"], base),
        import_roots=_path_tuple(raw.get("import_roots"), ["."], base),
        audit_path=_resolve_path(raw.get("audit_path", ".tmp/simio_mcp_audit.jsonl"), base),
        log_path=_resolve_path(raw.get("log_path", ".tmp/simio_mcp_product.jsonl"), base),
        job_store_path=_resolve_path(raw.get("job_store_path", ".tmp/simio_mcp_jobs.sqlite"), base),
        enabled_tool_classes=frozenset(raw.get("enabled_tool_classes", default_classes)),
        allow_overwrite=bool(raw.get("allow_overwrite", False)),
        health_write_probe=bool(raw.get("health_write_probe", True)),
        readiness_deep_probe=bool(raw.get("readiness_deep_probe", False)),
        retention_days=max(1, int(raw.get("retention_days", 30))),
        cleanup_roots=_path_tuple(raw.get("cleanup_roots"), ["runs", ".tmp"], base),
        log_level=str(raw.get("log_level", "info")),
        result_mappings=dict(raw.get("result_mappings", {})),
        template_registry=dict(raw.get("template_registry", raw.get("templates", {}))),
        extension_registry=dict(raw.get("extension_registry", {})),
        experiment_mappings=dict(raw.get("experiment_mappings", {})),
        desktop_validation_rules=dict(raw.get("desktop_validation_rules", {})),
        metrics_enabled=bool(raw.get("metrics_enabled", True)),
        metrics_recent_limit=max(0, int(raw.get("metrics_recent_limit", 100))),
        metrics_histogram_buckets_ms=tuple(float(value) for value in raw.get("metrics_histogram_buckets_ms", [10, 50, 100, 250, 500, 1000, 5000, 15000, 60000])),
        require_host_context=bool(raw.get("require_host_context", False)),
        allowed_tenants=tuple(str(value) for value in raw.get("allowed_tenants", [])),
        tool_class_roles={
            str(tool_class): tuple(str(role) for role in roles)
            for tool_class, roles in dict(raw.get("tool_class_roles", {})).items()
            if isinstance(roles, list)
        },
        max_rows=int(raw.get("max_rows", 5000)),
        max_import_file_bytes=int(raw.get("max_import_file_bytes", 25 * 1024 * 1024)),
        max_table_updates=int(raw.get("max_table_updates", 1000)),
        max_scenario_table_updates=int(raw.get("max_scenario_table_updates", 20)),
        max_timeout_seconds=int(raw.get("max_timeout_seconds", 3600)),
        max_concurrent_runs=max(1, int(raw.get("max_concurrent_runs", 1))),
        max_queue_size=max(0, int(raw.get("max_queue_size", 10))),
    )
