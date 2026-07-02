from __future__ import annotations

import json
from pathlib import Path

from simio_mcp.server import handle_request


def call_tool(name: str, arguments: dict[str, object]) -> dict[str, object]:
    response = handle_request(
        {
            "jsonrpc": "2.0",
            "id": f"demo-{name}",
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        }
    )
    if response is None:
        raise RuntimeError("MCP server returned no response.")
    result = response["result"]["structuredContent"]
    if result.get("status") == "failed":
        raise RuntimeError(json.dumps(result["error"], ensure_ascii=False))
    return result


def mock_llm_explain(evidence: dict[str, object]) -> str:
    kpis = evidence.get("kpis", {})
    if not isinstance(kpis, dict):
        return "Simulation evidence is available, but no KPI object was returned."
    count = kpis.get("scheduled_operation_count")
    conclusion = evidence.get("feasibility", {}).get("conclusion") if isinstance(evidence.get("feasibility"), dict) else None
    return f"Conclusion={conclusion}; scheduled_operation_count={count}. Store the evidence JSON with the host transaction."


def main() -> int:
    result_model = Path("runs/SchedulingBicycleAssembly.result.spfx")
    evidence = call_tool(
        "simio_generate_simulation_evidence",
        {
            "result_model_path": str(result_model),
            "model_id": "host-demo",
            "run_id": "host-demo-run-1",
            "external_refs": {"host_app": "demo", "case_id": "case-001"},
        },
    )
    host_record = {
        "case_id": "case-001",
        "evidence_id": evidence["evidence_id"],
        "evidence": evidence,
        "llm_explanation": mock_llm_explain(evidence),
    }
    print(json.dumps(host_record, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
