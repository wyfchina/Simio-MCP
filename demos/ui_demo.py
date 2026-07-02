from __future__ import annotations

import argparse
import json
import os
import sys
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse


ROOT = Path(__file__).resolve().parents[1]
STATIC_ROOT = Path(__file__).resolve().parent / "ui"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from simio_mcp.server import execute_tool_with_policy, list_tools


def _json_default(value: Any) -> str:
    return str(value)


def _spfx_files(directory: str) -> list[dict[str, Any]]:
    root = ROOT / directory
    if not root.exists():
        return []
    return [
        {
            "path": str(path.relative_to(ROOT)),
            "name": path.name,
            "size": path.stat().st_size,
            "modified": path.stat().st_mtime,
        }
        for path in sorted(root.glob("*.spfx"))
    ]


def _preset_experiment_payload() -> dict[str, Any]:
    return {
        "baseline_id": "base",
        "experiments": [
            {
                "Scenario": "base",
                "replications": [
                    {"TotalCost": 11800, "OnTimeRate": 0.93},
                    {"TotalCost": 12100, "OnTimeRate": 0.94},
                    {"TotalCost": 11950, "OnTimeRate": 0.935},
                ],
            },
            {
                "Scenario": "alt",
                "replications": [
                    {"TotalCost": 11200, "OnTimeRate": 0.97},
                    {"TotalCost": 11300, "OnTimeRate": 0.98},
                    {"TotalCost": 11150, "OnTimeRate": 0.975},
                ],
            },
        ],
        "result_mapping": {
            "experiment_id_keys": ["Scenario"],
            "replications_key": "replications",
            "response_registry": {
                "total_cost": {
                    "source_keys": ["TotalCost"],
                    "sense": "minimize",
                    "unit": "USD",
                    "weight": 0.6,
                    "thresholds": {"max": 12000},
                },
                "on_time_rate": {
                    "source_keys": ["OnTimeRate"],
                    "sense": "maximize",
                    "unit": "ratio",
                    "weight": 0.4,
                    "thresholds": {"min": 0.95},
                },
            },
        },
        "objective_key": "total_cost",
        "objective_sense": "minimize",
        "multi_objective": [
            {"response_key": "total_cost", "sense": "minimize", "weight": 0.6},
            {"response_key": "on_time_rate", "sense": "maximize", "weight": 0.4},
        ],
        "confidence_rule": {"min_replications": 2},
    }


def bootstrap_payload() -> dict[str, Any]:
    return {
        "root": str(ROOT),
        "models": _spfx_files("model"),
        "runs": _spfx_files("runs"),
        "tools": [{"name": tool["name"], "description": tool.get("description", "")} for tool in list_tools()],
        "presets": {
            "source_model_path": "model/SchedulingBicycleAssembly.spfx",
            "result_model_path": "runs/SchedulingBicycleAssembly.result.spfx",
            "desktop_model_path": "runs/structure_path.spfx",
            "experiment": _preset_experiment_payload(),
        },
    }


def call_tool(tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    result = execute_tool_with_policy(tool_name, arguments, request_id=f"ui-{int(time.time() * 1000)}")
    return {
        "tool_name": tool_name,
        "is_error": bool(result.get("isError")),
        "structured": result.get("structuredContent"),
    }


class DemoHandler(BaseHTTPRequestHandler):
    server_version = "SimioMcpDemo/0.1"

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path == "/api/bootstrap":
            self._send_json(bootstrap_payload())
            return
        path = "/index.html" if parsed.path in {"", "/"} else parsed.path
        self._send_static(path)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path != "/api/call":
            self.send_error(HTTPStatus.NOT_FOUND, "Unknown endpoint")
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length).decode("utf-8")
            payload = json.loads(body or "{}")
            tool_name = payload.get("tool_name")
            arguments = payload.get("arguments") or {}
            if not isinstance(tool_name, str) or not tool_name:
                raise ValueError("tool_name is required")
            if not isinstance(arguments, dict):
                raise ValueError("arguments must be an object")
            self._send_json(call_tool(tool_name, arguments))
        except Exception as exc:
            self._send_json({"is_error": True, "error": f"{type(exc).__name__}: {exc}"}, status=HTTPStatus.BAD_REQUEST)

    def log_message(self, format: str, *args: Any) -> None:
        print(f"[simio-ui] {self.address_string()} - {format % args}")

    def _send_json(self, payload: dict[str, Any], status: HTTPStatus = HTTPStatus.OK) -> None:
        raw = json.dumps(payload, ensure_ascii=False, default=_json_default).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _send_static(self, request_path: str) -> None:
        relative = Path(unquote(request_path.lstrip("/")))
        if relative.is_absolute() or ".." in relative.parts:
            self.send_error(HTTPStatus.BAD_REQUEST, "Invalid path")
            return
        path = STATIC_ROOT / relative
        if not path.exists() or not path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND, "File not found")
            return
        content_type = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "text/javascript; charset=utf-8",
            ".json": "application/json; charset=utf-8",
        }.get(path.suffix.lower(), "application/octet-stream")
        raw = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the local Simio MCP demo UI.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)

    os.chdir(ROOT)
    server = ThreadingHTTPServer((args.host, args.port), DemoHandler)
    print(f"Simio MCP demo UI: http://{args.host}:{args.port}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping Simio MCP demo UI.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
