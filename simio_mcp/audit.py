from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from .config import MCPConfig


def write_audit_event(
    config: MCPConfig,
    *,
    request_id: Any,
    tool_name: str,
    tool_class: str | None,
    status: str,
    error_code: str | None,
    duration_ms: float,
    path_summary: dict[str, str] | None = None,
    job_id: str | None = None,
    caller_summary: dict[str, Any] | None = None,
) -> None:
    event = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "request_id": request_id,
        "tool_name": tool_name,
        "tool_class": tool_class,
        "status": status,
        "error_code": error_code,
        "duration_ms": round(duration_ms, 3),
        "path_summary": path_summary or {},
        "job_id": job_id,
        "caller_summary": caller_summary or {},
    }
    try:
        config.audit_path.parent.mkdir(parents=True, exist_ok=True)
        with config.audit_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")
    except OSError:
        pass
