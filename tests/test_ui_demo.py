from __future__ import annotations

from demos.ui_demo import bootstrap_payload, call_tool


def test_ui_demo_bootstrap_lists_tools_and_presets() -> None:
    payload = bootstrap_payload()

    assert payload["root"]
    assert payload["presets"]["source_model_path"].endswith(".spfx")
    assert any(tool["name"] == "simio_generate_simulation_evidence" for tool in payload["tools"])


def test_ui_demo_call_tool_uses_mcp_policy_path() -> None:
    result = call_tool("simio_explain_result", {"result": {"statuses": {"plan_run_completed": True}}})

    assert result["tool_name"] == "simio_explain_result"
    assert result["is_error"] is False
    assert result["structured"]["conclusion"] == "FeasibleWithAvailableEvidence"
