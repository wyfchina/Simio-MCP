from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MODEL = ROOT / "model" / "SchedulingBicycleAssembly.spfx"
DEFAULT_RESULT = ROOT / "runs" / "demo.result.spfx"


def _read_message(stream) -> dict[str, Any]:
    first = stream.readline()
    if not first:
        raise RuntimeError("MCP server closed stdout.")
    if not first.lower().startswith(b"content-length:"):
        raise RuntimeError(f"Expected Content-Length frame, got: {first!r}")
    length = int(first.split(b":", 1)[1].strip())
    while True:
        line = stream.readline()
        if not line or not line.strip():
            break
    return json.loads(stream.read(length).decode("utf-8"))


def _write_message(stream, payload: dict[str, Any]) -> None:
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    stream.write(f"Content-Length: {len(body)}\r\n\r\n".encode("ascii"))
    stream.write(body)
    stream.flush()


class McpClient:
    def __init__(self) -> None:
        self._next_id = 1
        self.process = subprocess.Popen(
            [sys.executable, "-m", "simio_mcp.server"],
            cwd=ROOT,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

    def close(self) -> None:
        self.process.terminate()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()

    def call_method(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if self.process.stdin is None or self.process.stdout is None:
            raise RuntimeError("MCP server pipes are not available.")
        request_id = self._next_id
        self._next_id += 1
        _write_message(
            self.process.stdin,
            {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params or {}},
        )
        response = _read_message(self.process.stdout)
        if "error" in response:
            raise RuntimeError(json.dumps(response["error"], ensure_ascii=False))
        return response["result"]

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        result = self.call_method("tools/call", {"name": name, "arguments": arguments or {}})
        if result.get("isError"):
            raise RuntimeError(json.dumps(result.get("structuredContent"), ensure_ascii=False, indent=2))
        return result["structuredContent"]


def _first_plan_rows(result: dict[str, Any]) -> list[dict[str, Any]]:
    fallback: list[dict[str, Any]] = []
    for database in result.get("sqlite_tables", []):
        for table in database.get("tables", []):
            if table.get("name") == "Table_ManufacturingOrdersOutput_States_PlanValues":
                rows = table.get("sample", [])
                if rows:
                    return rows
            if table.get("name") == "Table_ManufacturingOrdersOutput_States_InteractiveValues":
                fallback = table.get("sample", [])
    return fallback


def main() -> int:
    parser = argparse.ArgumentParser(description="Run a small Simio MCP demo flow.")
    parser.add_argument("--model", default=str(DEFAULT_MODEL))
    parser.add_argument("--result", default=str(DEFAULT_RESULT))
    parser.add_argument("--run-plan", action="store_true", help="Run Simio Plan.RunPlan before extracting results.")
    parser.add_argument("--order-id", default="Order_SG_1", help="Order to update when --quantity is provided.")
    parser.add_argument("--quantity", help="Create and run a derived scenario with this order quantity.")
    args = parser.parse_args()

    client = McpClient()
    try:
        init = client.call_method("initialize")
        client.call_method("ping")
        env = client.call_tool("simio_environment_check")
        package = client.call_tool("simio_inspect_package", {"model_path": args.model, "include_table_details": False})
        if args.quantity:
            scenario_model = str(ROOT / "runs" / f"demo_{args.order_id}_{args.quantity}.spfx")
            run = client.call_tool(
                "simio_run_scenario",
                {
                    "source_model_path": args.model,
                    "scenario_model_path": scenario_model,
                    "result_model_path": args.result,
                    "model_name": "Model",
                    "table_updates": [
                        {
                            "table_name": "ManufacturingOrders",
                            "updates": [
                                {
                                    "where": {"OrderId": args.order_id},
                                    "set": {"Quantity": args.quantity},
                                }
                            ],
                        }
                    ],
                    "timeout_seconds": 900,
                    "max_rows": 3,
                },
            )
            extracted = run.get("run", {}).get("parsed_results", {})
        elif args.run_plan:
            run = client.call_tool(
                "simio_run_plan",
                {
                    "model_path": args.model,
                    "model_name": "Model",
                    "result_model_path": args.result,
                    "timeout_seconds": 900,
                    "max_rows": 3,
                },
            )
            extracted = run.get("parsed_results", {})
        else:
            extracted = client.call_tool("simio_extract_results", {"model_path": args.model, "max_rows": 3})

        summary = {
            "server": init.get("serverInfo"),
            "simio_install_found": env.get("simio_install_found"),
            "rlm_running": env.get("rlm_running"),
            "model_count": len(package.get("models", [])),
            "table_count": len(package.get("tables", [])),
            "coverage": extracted.get("coverage", []),
            "first_plan_rows": _first_plan_rows(extracted),
        }
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
