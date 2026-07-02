from __future__ import annotations

import threading
import uuid
from contextvars import ContextVar
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .config import MCPConfig
from .governance import MCPPolicyError, SIMIO_MCP_JOB_CANCELLED, SIMIO_MCP_JOB_INTERRUPTED, SIMIO_MCP_JOB_NOT_FOUND, SIMIO_MCP_QUEUE_FULL
from .job_store import JobStore
from .metrics import record_job_event, record_job_gauges


JobCallable = Callable[[], dict[str, Any]]
_CURRENT_JOB: ContextVar["JobRecord | None"] = ContextVar("simio_mcp_current_job", default=None)


@dataclass
class JobRecord:
    job_id: str
    tool_name: str
    arguments: dict[str, Any]
    status: str = "queued"
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    started_at: str | None = None
    ended_at: str | None = None
    result: dict[str, Any] | None = None
    error_code: str | None = None
    error_message: str | None = None
    cancel_requested: bool = False
    phase: str = "queued"
    progress_percent: int = 0
    message: str = "Queued."
    events: list[dict[str, Any]] = field(default_factory=list)
    future: Future[dict[str, Any]] | None = field(default=None, repr=False)

    def report(self, phase: str, progress_percent: int, message: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        self.phase = phase
        self.progress_percent = max(0, min(100, int(progress_percent)))
        self.message = message
        self.events.append(
            {
                "timestamp": now,
                "phase": self.phase,
                "progress_percent": self.progress_percent,
                "message": self.message,
            }
        )
        if len(self.events) > 50:
            self.events = self.events[-50:]

    def public(self, include_result: bool = True) -> dict[str, Any]:
        payload = {
            "job_id": self.job_id,
            "tool_name": self.tool_name,
            "status": self.status,
            "phase": self.phase,
            "progress_percent": self.progress_percent,
            "message": self.message,
            "events": list(self.events),
            "created_at": self.created_at,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "error_code": self.error_code,
            "error_message": self.error_message,
            "cancel_requested": self.cancel_requested,
        }
        if include_result:
            payload["result"] = self.result
        return payload


class JobManager:
    def __init__(self, max_workers: int, max_queue_size: int, job_store_path: str | None = None) -> None:
        self._executor = ThreadPoolExecutor(max_workers=max_workers)
        self._max_queue_size = max_queue_size
        self._jobs: dict[str, JobRecord] = {}
        self._store = JobStore(Path(job_store_path)) if job_store_path else None
        self._lock = threading.Lock()
        self._load_persisted_jobs()

    def _load_persisted_jobs(self) -> None:
        if self._store is None:
            return
        for payload in self._store.load():
            job_id = payload.get("job_id")
            tool_name = payload.get("tool_name")
            if not isinstance(job_id, str) or not isinstance(tool_name, str):
                continue
            record = JobRecord(job_id, tool_name, payload.get("arguments") if isinstance(payload.get("arguments"), dict) else {})
            for field_name in (
                "status",
                "created_at",
                "started_at",
                "ended_at",
                "result",
                "error_code",
                "error_message",
                "cancel_requested",
                "phase",
                "progress_percent",
                "message",
                "events",
            ):
                if field_name in payload:
                    setattr(record, field_name, payload[field_name])
            if record.status in {"queued", "running"}:
                record.status = "interrupted"
                record.phase = "interrupted"
                record.progress_percent = min(record.progress_percent, 99)
                record.error_code = SIMIO_MCP_JOB_INTERRUPTED
                record.error_message = "MCP server restarted before this job completed."
                record.ended_at = datetime.now(timezone.utc).isoformat()
                record.report("interrupted", record.progress_percent, "Server restarted before job completion.")
            self._jobs[job_id] = record
            self._persist_locked(record)

    def _record_gauges_locked(self) -> None:
        queued = sum(1 for job in self._jobs.values() if job.status == "queued")
        running = sum(1 for job in self._jobs.values() if job.status == "running")
        record_job_gauges(
            known_jobs=len(self._jobs),
            queued_jobs=queued,
            running_jobs=running,
            max_queue_size=self._max_queue_size,
            max_concurrent_runs=getattr(self._executor, "_max_workers", 0),
        )

    def _persist_locked(self, record: JobRecord) -> None:
        if self._store is not None:
            self._store.save(record.public(include_result=True))

    def submit(self, tool_name: str, arguments: dict[str, Any], func: JobCallable, job_id: str | None = None) -> JobRecord:
        with self._lock:
            queued_or_running = sum(1 for job in self._jobs.values() if job.status in {"queued", "running"})
            if queued_or_running >= self._max_queue_size:
                raise MCPPolicyError(SIMIO_MCP_QUEUE_FULL, "Job queue is full.", {"max_queue_size": self._max_queue_size})
            actual_id = job_id or f"simio_job_{uuid.uuid4().hex[:12]}"
            if actual_id in self._jobs:
                raise MCPPolicyError("SIMIO_MCP_ARGUMENT_ERROR", "job_id already exists.", {"job_id": actual_id})
            record = JobRecord(actual_id, tool_name, dict(arguments))
            self._jobs[actual_id] = record
            record_job_event(tool_name, "submitted")
            self._record_gauges_locked()
            record.future = self._executor.submit(self._run_job, record, func)
            self._persist_locked(record)
            return record

    def _run_job(self, record: JobRecord, func: JobCallable) -> dict[str, Any]:
        with self._lock:
            if record.cancel_requested:
                record.status = "cancelled"
                record.error_code = SIMIO_MCP_JOB_CANCELLED
                record.ended_at = datetime.now(timezone.utc).isoformat()
                record.report("cancelled", 100, "Cancelled before start.")
                self._persist_locked(record)
                return record.public()
            record.status = "running"
            record.started_at = datetime.now(timezone.utc).isoformat()
            record.report("loading", 5, "Job started.")
            record_job_event(record.tool_name, "running")
            self._record_gauges_locked()
            self._persist_locked(record)
        token = _CURRENT_JOB.set(record)
        try:
            result = func()
            with self._lock:
                if record.cancel_requested:
                    record.status = "cancelled"
                    record.error_code = SIMIO_MCP_JOB_CANCELLED
                    record.error_message = "Cancellation was requested while the job was running."
                    record.report("cancelled", 100, "Cancellation was requested while running.")
                else:
                    record.status = "failed" if isinstance(result, dict) and result.get("ok") is False else "completed"
                    final_phase = "failed" if record.status == "failed" else "completed"
                    final_message = "Job failed." if record.status == "failed" else "Job completed."
                    record.report(final_phase, 100, final_message)
                record.result = result
                record.ended_at = datetime.now(timezone.utc).isoformat()
                record_job_event(record.tool_name, record.status)
                self._record_gauges_locked()
                self._persist_locked(record)
                return record.public()
        except Exception as exc:
            with self._lock:
                record.status = "failed"
                record.error_code = type(exc).__name__
                record.error_message = str(exc)
                record.ended_at = datetime.now(timezone.utc).isoformat()
                record.report("failed", 100, str(exc))
                record_job_event(record.tool_name, "failed")
                self._record_gauges_locked()
                self._persist_locked(record)
                return record.public()
        finally:
            _CURRENT_JOB.reset(token)

    def get(self, job_id: str) -> JobRecord:
        with self._lock:
            if job_id not in self._jobs:
                raise MCPPolicyError(SIMIO_MCP_JOB_NOT_FOUND, "Job was not found.", {"job_id": job_id})
            return self._jobs[job_id]

    def cancel(self, job_id: str) -> JobRecord:
        with self._lock:
            if job_id not in self._jobs:
                raise MCPPolicyError(SIMIO_MCP_JOB_NOT_FOUND, "Job was not found.", {"job_id": job_id})
            record = self._jobs[job_id]
            record.cancel_requested = True
            if record.status == "queued" and record.future is not None and record.future.cancel():
                record.status = "cancelled"
                record.error_code = SIMIO_MCP_JOB_CANCELLED
                record.ended_at = datetime.now(timezone.utc).isoformat()
                record.report("cancelled", 100, "Cancelled while queued.")
                record_job_event(record.tool_name, "cancelled")
                self._record_gauges_locked()
                self._persist_locked(record)
            elif record.status == "running":
                record.report(record.phase, record.progress_percent, "Cancellation requested.")
                self._persist_locked(record)
            return record

    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            self._record_gauges_locked()
            return [record.public(include_result=False) for record in self._jobs.values()]

    def summary(self) -> dict[str, Any]:
        with self._lock:
            queued = sum(1 for job in self._jobs.values() if job.status == "queued")
            running = sum(1 for job in self._jobs.values() if job.status == "running")
            self._record_gauges_locked()
            return {
                "known_jobs": len(self._jobs),
                "queued_jobs": queued,
                "running_jobs": running,
                "max_queue_size": self._max_queue_size,
                "max_concurrent_runs": getattr(self._executor, "_max_workers", 0),
            }

    def shutdown(self, wait: bool = True) -> None:
        self._executor.shutdown(wait=wait, cancel_futures=True)


_MANAGER: JobManager | None = None
_MANAGER_KEY: tuple[int, int, str] | None = None
_MANAGER_LOCK = threading.Lock()


def get_job_manager(config: MCPConfig) -> JobManager:
    global _MANAGER, _MANAGER_KEY
    key = (config.max_concurrent_runs, config.max_queue_size, str(config.job_store_path))
    with _MANAGER_LOCK:
        if _MANAGER is None or _MANAGER_KEY != key:
            if _MANAGER is not None:
                _MANAGER.shutdown(wait=False)
            _MANAGER = JobManager(config.max_concurrent_runs, config.max_queue_size, str(config.job_store_path))
            _MANAGER_KEY = key
        return _MANAGER


def shutdown_job_manager() -> None:
    global _MANAGER, _MANAGER_KEY
    with _MANAGER_LOCK:
        if _MANAGER is not None:
            _MANAGER.shutdown(wait=False)
        _MANAGER = None
        _MANAGER_KEY = None


def report_job_progress(phase: str, progress_percent: int, message: str) -> None:
    record = _CURRENT_JOB.get()
    if record is not None:
        record.report(phase, progress_percent, message)
