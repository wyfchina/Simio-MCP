from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


DEFAULT_HISTOGRAM_BUCKETS_MS = (10.0, 50.0, 100.0, 250.0, 500.0, 1000.0, 5000.0, 15000.0, 60000.0)


def _labels_key(labels: dict[str, Any] | None) -> tuple[tuple[str, str], ...]:
    return tuple(sorted((str(key), str(value)) for key, value in (labels or {}).items() if value is not None))


def _labels_dict(labels: tuple[tuple[str, str], ...]) -> dict[str, str]:
    return {key: value for key, value in labels}


@dataclass
class _Histogram:
    buckets: tuple[float, ...]
    counts: dict[float, int] = field(default_factory=dict)
    count: int = 0
    total: float = 0.0

    def observe(self, value: float) -> None:
        self.count += 1
        self.total += value
        for bucket in self.buckets:
            if value <= bucket:
                self.counts[bucket] = self.counts.get(bucket, 0) + 1

    def public(self) -> dict[str, Any]:
        return {
            "count": self.count,
            "sum": self.total,
            "buckets": [{"le": bucket, "count": self.counts.get(bucket, 0)} for bucket in self.buckets],
        }


class MetricsRegistry:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: dict[tuple[str, tuple[tuple[str, str], ...]], float] = {}
        self._gauges: dict[tuple[str, tuple[tuple[str, str], ...]], float] = {}
        self._histograms: dict[tuple[str, tuple[tuple[str, str], ...]], _Histogram] = {}
        self._recent: list[dict[str, Any]] = []

    def increment(self, name: str, labels: dict[str, Any] | None = None, value: float = 1.0) -> None:
        key = (name, _labels_key(labels))
        with self._lock:
            self._counters[key] = self._counters.get(key, 0.0) + value

    def gauge(self, name: str, value: float, labels: dict[str, Any] | None = None) -> None:
        key = (name, _labels_key(labels))
        with self._lock:
            self._gauges[key] = value

    def observe(self, name: str, value: float, labels: dict[str, Any] | None = None, buckets: tuple[float, ...] = DEFAULT_HISTOGRAM_BUCKETS_MS) -> None:
        key = (name, _labels_key(labels))
        with self._lock:
            histogram = self._histograms.setdefault(key, _Histogram(tuple(sorted(buckets))))
            histogram.observe(value)

    def event(self, event_type: str, **fields: Any) -> None:
        with self._lock:
            self._recent.append({"timestamp": datetime.now(timezone.utc).isoformat(), "event_type": event_type, **fields})
            if len(self._recent) > 500:
                self._recent = self._recent[-500:]

    def snapshot(self, *, enabled: bool = True, include_recent: bool = False, recent_limit: int = 100) -> dict[str, Any]:
        if not enabled:
            return {"enabled": False, "status": "disabled", "message": "Metrics collection is disabled by configuration."}
        with self._lock:
            counters = [
                {"name": name, "labels": _labels_dict(labels), "value": value}
                for (name, labels), value in sorted(self._counters.items())
            ]
            gauges = [
                {"name": name, "labels": _labels_dict(labels), "value": value}
                for (name, labels), value in sorted(self._gauges.items())
            ]
            histograms = [
                {"name": name, "labels": _labels_dict(labels), **histogram.public()}
                for (name, labels), histogram in sorted(self._histograms.items())
            ]
            payload = {
                "enabled": True,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "counters": counters,
                "gauges": gauges,
                "histograms": histograms,
            }
            if include_recent:
                payload["recent_events"] = list(self._recent[-max(0, recent_limit):])
            return payload

    def reset(self) -> None:
        with self._lock:
            self._counters.clear()
            self._gauges.clear()
            self._histograms.clear()
            self._recent.clear()


REGISTRY = MetricsRegistry()


def record_tool_call(tool_name: str, tool_class: str | None, status: str, error_code: str | None, duration_ms: float) -> None:
    labels = {"tool_name": tool_name, "tool_class": tool_class or "unknown", "status": status}
    REGISTRY.increment("simio_mcp_tool_calls_total", labels)
    if status == "failed":
        REGISTRY.increment("simio_mcp_tool_failures_total", {**labels, "error_code": error_code or "unknown"})
    REGISTRY.observe("simio_mcp_tool_duration_ms", duration_ms, labels)


def record_job_event(tool_name: str, status: str) -> None:
    REGISTRY.increment("simio_mcp_job_events_total", {"tool_name": tool_name, "status": status})


def record_job_gauges(*, known_jobs: int, queued_jobs: int, running_jobs: int, max_queue_size: int, max_concurrent_runs: int) -> None:
    REGISTRY.gauge("simio_mcp_jobs_known", known_jobs)
    REGISTRY.gauge("simio_mcp_jobs_queued", queued_jobs)
    REGISTRY.gauge("simio_mcp_jobs_running", running_jobs)
    REGISTRY.gauge("simio_mcp_job_queue_capacity", max_queue_size)
    REGISTRY.gauge("simio_mcp_job_concurrency_capacity", max_concurrent_runs)


def record_bridge_call(action: str, status: str, error_code: str | None, duration_ms: float) -> None:
    labels = {"action": action, "status": status, "error_code": error_code or "none"}
    REGISTRY.increment("simio_mcp_bridge_calls_total", labels)
    REGISTRY.observe("simio_mcp_bridge_duration_ms", duration_ms, {"action": action, "status": status})


def record_artifact_decode(artifact_type: str, decoded: bool, artifact_format: str | None) -> None:
    REGISTRY.increment(
        "simio_mcp_artifact_decode_total",
        {"artifact_type": artifact_type, "status": "decoded" if decoded else "not_decoded", "format": artifact_format or "unknown"},
    )


def record_parse_duration(operation: str, duration_ms: float) -> None:
    REGISTRY.increment("simio_mcp_parse_operations_total", {"operation": operation})
    REGISTRY.observe("simio_mcp_parse_duration_ms", duration_ms, {"operation": operation})


def to_prometheus(snapshot: dict[str, Any]) -> str:
    if not snapshot.get("enabled", True):
        return "# Simio MCP metrics disabled\n"
    lines: list[str] = []
    for counter in snapshot.get("counters", []):
        lines.append(_prom_line(counter["name"], counter.get("labels", {}), counter.get("value", 0)))
    for gauge in snapshot.get("gauges", []):
        lines.append(_prom_line(gauge["name"], gauge.get("labels", {}), gauge.get("value", 0)))
    for histogram in snapshot.get("histograms", []):
        base_labels = histogram.get("labels", {})
        for bucket in histogram.get("buckets", []):
            lines.append(_prom_line(f"{histogram['name']}_bucket", {**base_labels, "le": bucket["le"]}, bucket["count"]))
        lines.append(_prom_line(f"{histogram['name']}_count", base_labels, histogram.get("count", 0)))
        lines.append(_prom_line(f"{histogram['name']}_sum", base_labels, histogram.get("sum", 0)))
    return "\n".join(lines) + ("\n" if lines else "")


def _prom_line(name: str, labels: dict[str, Any], value: Any) -> str:
    if labels:
        rendered = ",".join(f'{key}="{str(val).replace(chr(34), chr(92) + chr(34))}"' for key, val in sorted(labels.items()))
        return f"{name}{{{rendered}}} {value}"
    return f"{name} {value}"


def reset_metrics_for_tests() -> None:
    REGISTRY.reset()
