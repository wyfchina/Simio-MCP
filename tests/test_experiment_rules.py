from __future__ import annotations

import json
from pathlib import Path

from simio_mcp.package import normalize_experiment_results
from simio_mcp.server import handle_request


def _write_config(path: Path, **overrides: object) -> Path:
    config = {
        "read_roots": ["."],
        "write_roots": ["runs", ".tmp"],
        "import_roots": ["."],
        "audit_path": ".tmp/experiment-audit.jsonl",
        "enabled_tool_classes": ["read", "derive_model", "run_simulation", "structural_mutation", "admin"],
        "experiment_mappings": {
            "business-v1": {
                "experiment_id_keys": ["ScenarioName"],
                "name_keys": ["DisplayName", "ScenarioName"],
                "replications_key": "Runs",
                "response_registry": {
                    "cost": {"source_keys": ["TotalCost"], "sense": "minimize", "unit": "USD", "weight": 0.7, "thresholds": {"max": 100.0}},
                    "throughput": {"source_keys": ["CompletedOrders"], "sense": "maximize", "unit": "orders", "weight": 0.3, "thresholds": {"min": 20.0}},
                },
                "objectives": [
                    {"response_key": "cost", "sense": "minimize", "weight": 0.7},
                    {"response_key": "throughput", "sense": "maximize", "weight": 0.3},
                ],
                "confidence_interval": {"min_replications": 2},
            }
        },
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


def test_experiment_rules_map_responses_ci_thresholds_and_multi_objective() -> None:
    contract = normalize_experiment_results(
        [
            {
                "ScenarioName": "base",
                "Runs": [
                    {"TotalCost": 100, "CompletedOrders": 20},
                    {"TotalCost": 104, "CompletedOrders": 22},
                    {"TotalCost": 96, "CompletedOrders": 21},
                ],
            },
            {
                "ScenarioName": "alt",
                "Runs": [
                    {"TotalCost": 80, "CompletedOrders": 25},
                    {"TotalCost": 82, "CompletedOrders": 26},
                    {"TotalCost": 78, "CompletedOrders": 24},
                ],
            },
        ],
        objective_key="cost",
        objective_sense="minimize",
        baseline_id="base",
        result_mapping={
            "experiment_id_keys": ["ScenarioName"],
            "replications_key": "Runs",
            "response_registry": {
                "cost": {"source_keys": ["TotalCost"], "sense": "minimize", "unit": "USD", "weight": 0.7, "thresholds": {"max": 90}},
                "throughput": {"source_keys": ["CompletedOrders"], "sense": "maximize", "unit": "orders", "weight": 0.3, "thresholds": {"min": 24}},
            },
            "objectives": [
                {"response_key": "cost", "sense": "minimize", "weight": 0.7},
                {"response_key": "throughput", "sense": "maximize", "weight": 0.3},
            ],
            "confidence_interval": {"min_replications": 2},
        },
    )

    assert contract["schema"] == "simio.experiment_comparison.v1"
    assert contract["experiments"][1]["response_summaries"]["cost"]["mean"] == 80.0
    assert contract["experiments"][0]["business_thresholds"]["cost"]["status"] == "fail"
    assert contract["experiments"][1]["business_thresholds"]["throughput"]["status"] == "pass"
    assert contract["confidence_interpretation"][1]["status"] == "better_than_baseline"
    assert contract["multi_objective_ranking"][0]["experiment_id"] == "alt"
    assert contract["ranking"][0]["experiment_id"] == "alt"


def test_experiment_mapping_can_be_loaded_from_config(tmp_path: Path, monkeypatch) -> None:
    config_path = _write_config(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SIMIO_MCP_CONFIG", str(config_path))

    result = _call_tool(
        "simio_normalize_experiment_results",
        {
            "experiment_mapping_id": "business-v1",
            "objective_key": "cost",
            "objective_sense": "minimize",
            "baseline_id": "base",
            "experiments": [
                {"ScenarioName": "base", "Runs": [{"TotalCost": 95, "CompletedOrders": 21}, {"TotalCost": 97, "CompletedOrders": 22}]},
                {"ScenarioName": "alt", "Runs": [{"TotalCost": 85, "CompletedOrders": 25}, {"TotalCost": 86, "CompletedOrders": 24}]},
            ],
        },
    )

    assert result["response_registry"]["cost"]["source_keys"] == ["TotalCost"]
    assert result["experiments"][0]["experiment_id"] == "base"
    assert result["experiments"][1]["business_thresholds"]["cost"]["status"] == "pass"
    assert result["multi_objective_ranking"][0]["experiment_id"] == "alt"
