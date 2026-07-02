from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
import traceback
import uuid
from pathlib import Path
from typing import Any, BinaryIO, Callable, Iterable

from . import __version__
from .audit import write_audit_event
from .cleanup import cleanup_artifacts
from .config import load_config
from .extensions import (
    get_extension_registry_entry,
    list_extension_registry,
    validate_extension_fragment,
)
from .governance import MCPPolicyError, ToolPolicy, caller_summary, path_summary, validate_tool_call
from .health import build_health_check
from .jobs import get_job_manager, report_job_progress
from .metrics import REGISTRY, record_bridge_call, record_tool_call, to_prometheus
from .native_decoders import probe_native_decoders
from .package import (
    compare_summaries,
    extract_results,
    generate_simulation_evidence,
    import_table_from_file,
    inspect_runtime_logs,
    inspect_schedule_artifacts,
    inspect_spfx,
    list_model_packages,
    normalize_experiment_results,
    object_modeling_capabilities,
    read_table,
    to_json,
    update_table_rows,
    validate_desktop_readiness,
    validate_structural_semantics,
)
from .product_log import write_product_log
from .process_capabilities import (
    build_process_capability_matrix,
    get_assignment_capability_for_update,
    get_capability_for_update,
    select_process_capabilities,
)
from .process_design_contracts import validate_process_design_contract
from .process_fragments import (
    get_process_fragment,
    list_process_fragments,
    render_process_fragment,
    select_process_fragment,
)
from .simio_api import call_bridge, environment_check
from .templates import get_template, list_templates


ToolHandler = Callable[[dict[str, Any]], dict[str, Any]]
JSONRPC_VERSION = "2.0"
MCP_PROTOCOL_VERSION = "2024-11-05"


def _tool_payload(data: Any, is_error: bool = False) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": to_json(data)}],
        "structuredContent": data,
        "isError": is_error,
    }


def _tool_error_payload(code: str, message: str, details: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = {
        "status": "failed",
        "error": {
            "code": code,
            "message": message,
            "details": details or {},
        },
    }
    return _tool_payload(payload, is_error=True)


def _call_bridge_recorded(action: str, payload: dict[str, Any], timeout_seconds: int) -> dict[str, Any]:
    started = time.perf_counter()
    result = call_bridge(action, payload, timeout_seconds=timeout_seconds)
    duration_ms = (time.perf_counter() - started) * 1000
    status = "succeeded" if result.get("ok") is not False else "failed"
    error_code = result.get("error_code") if isinstance(result, dict) else None
    record_bridge_call(action, status, error_code, duration_ms)
    return result


def tool_environment_check(args: dict[str, Any]) -> dict[str, Any]:
    return environment_check(args.get("simio_install_path"))


def tool_inspect_package(args: dict[str, Any]) -> dict[str, Any]:
    return inspect_spfx(args["model_path"], bool(args.get("include_table_details", True)))


def tool_list_model_packages(args: dict[str, Any]) -> dict[str, Any]:
    return list_model_packages(args.get("directory", "model"), recursive=bool(args.get("recursive", False)))


def tool_dotnet_probe(args: dict[str, Any]) -> dict[str, Any]:
    return _call_bridge_recorded("probe", args, timeout_seconds=int(args.get("timeout_seconds", 120)))


def tool_run_plan(args: dict[str, Any]) -> dict[str, Any]:
    report_job_progress("loading", 10, "Loading Simio model for plan run.")
    payload = {
        "model_path": args["model_path"],
        "model_name": args.get("model_name"),
        "result_model_path": args.get("result_model_path"),
        "simio_install_path": args.get("simio_install_path"),
        "allow_design_errors": bool(args.get("allow_design_errors", False)),
        "save_result_model": bool(args.get("save_result_model", bool(args.get("result_model_path")))),
    }
    report_job_progress("running", 35, "Running Simio plan.")
    write_product_log(load_config(), "bridge_call", action="run-plan", model_path=args["model_path"])
    result = _call_bridge_recorded("run-plan", payload, timeout_seconds=int(args.get("timeout_seconds", 900)))
    if result.get("result_model_path") and args.get("extract_results", True):
        report_job_progress("parsing_evidence", 80, "Extracting saved result evidence.")
        result["parsed_results"] = extract_results(result["result_model_path"], max_rows=int(args.get("max_rows", 25)))
        write_product_log(
            load_config(),
            "parse_coverage",
            tool_name="simio_run_plan",
            coverage=result["parsed_results"].get("coverage", []),
            result_model_path=result["result_model_path"],
        )
    report_job_progress("saving_result", 90, "Run result processing finished.")
    return result


def tool_run_risk_analysis(args: dict[str, Any]) -> dict[str, Any]:
    report_job_progress("loading", 10, "Loading Simio model for risk analysis.")
    payload = {
        "model_path": args["model_path"],
        "model_name": args.get("model_name"),
        "result_model_path": args.get("result_model_path"),
        "simio_install_path": args.get("simio_install_path"),
        "save_result_model": bool(args.get("save_result_model", bool(args.get("result_model_path")))),
    }
    report_job_progress("running", 35, "Running Simio risk analysis.")
    write_product_log(load_config(), "bridge_call", action="run-risk-analysis", model_path=args["model_path"])
    result = _call_bridge_recorded("run-risk-analysis", payload, timeout_seconds=int(args.get("timeout_seconds", 900)))
    if result.get("result_model_path") and args.get("extract_results", True):
        report_job_progress("parsing_evidence", 80, "Extracting risk-analysis result evidence.")
        result["parsed_results"] = extract_results(result["result_model_path"], max_rows=int(args.get("max_rows", 25)))
    report_job_progress("saving_result", 90, "Risk-analysis result processing finished.")
    return result


def tool_run_experiment(args: dict[str, Any]) -> dict[str, Any]:
    report_job_progress("loading", 10, "Loading Simio model for experiment run.")
    payload = {
        "model_path": args["model_path"],
        "model_name": args.get("model_name"),
        "experiment_name": args.get("experiment_name"),
        "result_model_path": args.get("result_model_path"),
        "simio_install_path": args.get("simio_install_path"),
        "save_result_model": bool(args.get("save_result_model", bool(args.get("result_model_path")))),
    }
    report_job_progress("running", 35, "Running Simio experiment.")
    write_product_log(load_config(), "bridge_call", action="run-experiment", model_path=args["model_path"])
    result = _call_bridge_recorded("run-experiment", payload, timeout_seconds=int(args.get("timeout_seconds", 900)))
    if result.get("result_model_path") and args.get("extract_results", True):
        report_job_progress("parsing_evidence", 80, "Extracting experiment result evidence.")
        result["parsed_results"] = extract_results(result["result_model_path"], max_rows=int(args.get("max_rows", 25)))
    report_job_progress("saving_result", 90, "Experiment result processing finished.")
    return result


def tool_extract_results(args: dict[str, Any]) -> dict[str, Any]:
    return extract_results(args["model_path"], max_rows=int(args.get("max_rows", 25)))


def tool_generate_simulation_evidence(args: dict[str, Any]) -> dict[str, Any]:
    report_job_progress("parsing_evidence", 80, "Generating simulation evidence.")
    evidence = generate_simulation_evidence(
        args["result_model_path"],
        source_model_path=args.get("source_model_path"),
        scenario_model_path=args.get("scenario_model_path"),
        model_id=args.get("model_id"),
        model_name=args.get("model_name", "Model"),
        template_version=args.get("template_version"),
        run_id=args.get("run_id"),
        scenario_id=args.get("scenario_id"),
        external_refs=args.get("external_refs"),
        template_id=args.get("template_id"),
        mapping_id=args.get("mapping_id"),
        result_mappings=load_config().result_mappings,
        template_registry=load_config().template_registry,
        max_rows=int(args.get("max_rows", 5000)),
    )
    write_product_log(
        load_config(),
        "parse_coverage",
        tool_name="simio_generate_simulation_evidence",
        coverage=evidence.get("coverage", {}),
        result_model_path=args["result_model_path"],
        evidence_id=evidence.get("evidence_id"),
    )
    return evidence


def tool_read_runtime_logs(args: dict[str, Any]) -> dict[str, Any]:
    return inspect_runtime_logs(args["model_path"], max_table_rows=int(args.get("max_table_rows", 5)))


def tool_read_table(args: dict[str, Any]) -> dict[str, Any]:
    return read_table(
        args["model_path"],
        args["table_name"],
        model_name=args.get("model_name", "Model"),
        limit=int(args.get("limit", 50)),
        where=args.get("where") or None,
    )


def tool_update_table_rows(args: dict[str, Any]) -> dict[str, Any]:
    return update_table_rows(
        args["source_model_path"],
        args["output_model_path"],
        args["table_name"],
        args.get("updates", []),
        model_name=args.get("model_name", "Model"),
        allow_add_fields=bool(args.get("allow_add_fields", False)),
        overwrite=bool(args.get("overwrite", False)),
    )


def tool_import_table_from_excel(args: dict[str, Any]) -> dict[str, Any]:
    return import_table_from_file(
        args["source_model_path"],
        args["output_model_path"],
        args["table_name"],
        args["import_file_path"],
        model_name=args.get("model_name", "Model"),
        sheet_name=args.get("sheet_name"),
        mode=args.get("mode", "replace"),
        required_fields=args.get("required_fields"),
        overwrite=bool(args.get("overwrite", False)),
        max_import_file_bytes=load_config().max_import_file_bytes,
        max_rows=load_config().max_rows,
    )


def tool_inspect_schedules(args: dict[str, Any]) -> dict[str, Any]:
    return inspect_schedule_artifacts(args["model_path"])


def tool_update_schedule(args: dict[str, Any]) -> dict[str, Any]:
    table_name = args.get("schedule_table_name") or args.get("table_name")
    if not table_name:
        raise ValueError("simio_update_schedule requires schedule_table_name or table_name.")
    result = update_table_rows(
        args["source_model_path"],
        args["output_model_path"],
        table_name,
        args.get("updates", []),
        model_name=args.get("model_name", "Model"),
        allow_add_fields=bool(args.get("allow_add_fields", False)),
        overwrite=bool(args.get("overwrite", False)),
    )
    result["schedule_update_mode"] = "table_data"
    result["note"] = (
        "Only table-driven schedule/calendar rows are updated. Native Simio "
        "calendar object editing is not enabled by this MCP tool."
    )
    return result


def tool_object_modeling_capabilities(args: dict[str, Any]) -> dict[str, Any]:
    return object_modeling_capabilities()


def tool_create_object_or_link(args: dict[str, Any]) -> dict[str, Any]:
    report_job_progress("loading", 10, "Loading Simio model for structural mutation.")
    payload = {
        "model_path": args.get("source_model_path") or args.get("model_path"),
        "output_model_path": args.get("output_model_path") or args.get("result_model_path"),
        "model_name": args.get("model_name", "Model"),
        "operation": args.get("operation") or args.get("type") or "create_object",
        "object_type": args.get("object_type"),
        "node_type": args.get("node_type"),
        "link_type": args.get("link_type"),
        "name": args.get("name"),
        "location": args.get("location"),
        "from_node": args.get("from_node"),
        "to_node": args.get("to_node"),
        "vertices": args.get("vertices") or args.get("locations"),
        "simio_install_path": args.get("simio_install_path"),
        "validate_saved_model": bool(args.get("validate_saved_model", True)),
    }
    payload = {key: value for key, value in payload.items() if value is not None}
    report_job_progress("running", 45, "Applying structural mutation through Simio API.")
    write_product_log(load_config(), "bridge_call", action="modify-structure", model_path=payload.get("model_path"))
    result = _call_bridge_recorded("modify-structure", payload, timeout_seconds=int(args.get("timeout_seconds", 900)))
    if result.get("output_model_path") and args.get("inspect_output", True):
        report_job_progress("saving_result", 85, "Inspecting derived structural model.")
        result["output_package"] = inspect_spfx(result["output_model_path"], include_table_details=False)
    if result.get("output_model_path") and args.get("validate_structural_semantics", True):
        created = result.get("created") if isinstance(result.get("created"), dict) else {}
        names = []
        if created.get("name"):
            names.append(str(created["name"]))
        if args.get("name"):
            names.append(str(args["name"]))
        result["structural_semantics"] = validate_structural_semantics(
            result["output_model_path"],
            object_names=names,
            from_node=args.get("from_node"),
            to_node=args.get("to_node"),
        )
    return result


def tool_run_scenario(args: dict[str, Any]) -> dict[str, Any]:
    report_job_progress("loading", 10, "Preparing scenario model.")
    source_model = args["source_model_path"]
    scenario_model = args["scenario_model_path"]
    result_model = args["result_model_path"]
    table_updates = args.get("table_updates", [])
    update_results = []
    current_source = source_model
    for index, table_update in enumerate(table_updates):
        report_job_progress("loading", 15 + index, f"Applying scenario table update {index + 1}.")
        output = scenario_model
        update_result = update_table_rows(
            current_source,
            output,
            table_update["table_name"],
            table_update.get("updates", []),
            model_name=table_update.get("model_name", args.get("model_name", "Model")),
            allow_add_fields=bool(table_update.get("allow_add_fields", False)),
            overwrite=bool(args.get("overwrite", False)) or index > 0,
        )
        update_results.append(update_result)
        current_source = output
        if update_result.get("warnings"):
            return {
                "ok": False,
                "stage": "update_table_rows",
                "source_model_path": source_model,
                "scenario_model_path": scenario_model,
                "result_model_path": result_model,
                "table_updates": update_results,
                "warnings": update_result["warnings"],
            }
    run_args = {
        "model_path": scenario_model if table_updates else source_model,
        "model_name": args.get("model_name", "Model"),
        "result_model_path": result_model,
        "simio_install_path": args.get("simio_install_path"),
        "allow_design_errors": bool(args.get("allow_design_errors", False)),
        "save_result_model": True,
        "extract_results": bool(args.get("extract_results", True)),
        "timeout_seconds": int(args.get("timeout_seconds", 900)),
        "max_rows": int(args.get("max_rows", 25)),
    }
    report_job_progress("running", 35, "Running derived scenario model.")
    run_result = tool_run_plan(run_args)
    return {
        "ok": bool(run_result.get("ok")),
        "stage": "run_plan",
        "source_model_path": source_model,
        "scenario_model_path": scenario_model if table_updates else source_model,
        "result_model_path": result_model,
        "table_updates": update_results,
        "run": run_result,
    }


def tool_compare_scenarios(args: dict[str, Any]) -> dict[str, Any]:
    return compare_summaries(args.get("scenarios", []))


def tool_explain_result(args: dict[str, Any]) -> dict[str, Any]:
    result = args.get("result", args)
    statuses = result.get("statuses", {})
    parsed = result.get("parsed_results") or result
    warnings = list(result.get("warnings", [])) + list(parsed.get("warnings", []))
    coverage = list(parsed.get("coverage", []))
    conclusion = "ResultUnavailable"
    if statuses.get("plan_run_completed") and not warnings:
        conclusion = "FeasibleWithAvailableEvidence"
    elif statuses.get("plan_run_completed"):
        conclusion = "CompletedWithWarnings"
    elif statuses.get("project_loaded"):
        conclusion = "LoadedButNotRun"

    explanation = [
        f"Conclusion: {conclusion}.",
        f"Project loaded: {bool(statuses.get('project_loaded'))}.",
        f"Model selected: {bool(statuses.get('model_selected'))}.",
        f"Plan run completed: {bool(statuses.get('plan_run_completed'))}.",
        f"Design errors allowed: {bool(result.get('design_errors_allowed'))}.",
    ]
    if coverage:
        explanation.append("Coverage: " + "; ".join(coverage))
    if warnings:
        explanation.append("Warnings: " + "; ".join(warnings[:10]))
    if result.get("design_errors_allowed"):
        explanation.append("This is diagnostic evidence only because design-error tolerance was enabled.")
    return {"conclusion": conclusion, "explanation": "\n".join(explanation), "coverage": coverage, "warnings": warnings}


JOB_SUBMITTABLE_TOOLS = {
    "simio_run_plan",
    "simio_run_risk_analysis",
    "simio_run_experiment",
    "simio_run_scenario",
    "simio_create_object_or_link",
    "simio_apply_extension_fragment",
}


def tool_submit_job(args: dict[str, Any]) -> dict[str, Any]:
    tool_name = args.get("tool_name")
    tool_args = args.get("arguments") or {}
    if not isinstance(tool_name, str) or tool_name not in JOB_SUBMITTABLE_TOOLS:
        raise MCPPolicyError(
            "SIMIO_MCP_ARGUMENT_ERROR",
            "simio_submit_job requires a supported long-running tool_name.",
            {"supported_tools": sorted(JOB_SUBMITTABLE_TOOLS), "tool_name": tool_name},
        )
    if not isinstance(tool_args, dict):
        raise MCPPolicyError("SIMIO_MCP_ARGUMENT_ERROR", "simio_submit_job arguments must be an object.")
    if tool_name not in TOOLS:
        raise MCPPolicyError("SIMIO_MCP_TOOL_NOT_FOUND", f"Unknown submitted tool: {tool_name}", {"tool_name": tool_name})
    config = load_config()
    validate_tool_call(tool_name, tool_args, TOOL_POLICIES[tool_name], config)
    manager = get_job_manager(config)
    record = manager.submit(
        tool_name,
        tool_args,
        lambda: TOOLS[tool_name][2](tool_args),
        job_id=args.get("job_id"),
    )
    return record.public(include_result=False)


def tool_get_job_status(args: dict[str, Any]) -> dict[str, Any]:
    return get_job_manager(load_config()).get(args["job_id"]).public(include_result=True)


def tool_cancel_job(args: dict[str, Any]) -> dict[str, Any]:
    return get_job_manager(load_config()).cancel(args["job_id"]).public(include_result=True)


def tool_list_jobs(args: dict[str, Any]) -> dict[str, Any]:
    return {"jobs": get_job_manager(load_config()).list_jobs()}


def tool_health_check(args: dict[str, Any]) -> dict[str, Any]:
    config = load_config()
    deep_probe = args.get("deep_probe")
    health = build_health_check(
        config,
        simio_install_path=args.get("simio_install_path"),
        deep_probe=bool(deep_probe) if deep_probe is not None else None,
        write_probe=bool(args["write_probe"]) if "write_probe" in args else None,
    )
    REGISTRY.gauge("simio_mcp_health_status", {"ready": 1.0, "degraded": 0.5, "not_ready": 0.0}.get(health.get("status"), 0.0))
    return health


def tool_cleanup_artifacts(args: dict[str, Any]) -> dict[str, Any]:
    return cleanup_artifacts(
        load_config(),
        dry_run=bool(args.get("dry_run", True)),
        confirm=bool(args.get("confirm", False)),
        older_than_days=int(args["older_than_days"]) if args.get("older_than_days") is not None else None,
        roots=args.get("roots"),
    )


def tool_normalize_experiment_results(args: dict[str, Any]) -> dict[str, Any]:
    experiments = args.get("experiments") or args.get("scenarios") or []
    if not isinstance(experiments, list):
        raise ValueError("experiments must be an array.")
    config = load_config()
    mapping_id = args.get("experiment_mapping_id") or args.get("mapping_id") or args.get("template_id")
    result_mapping = args.get("result_mapping")
    if not isinstance(result_mapping, dict):
        result_mapping = {}
    if mapping_id and isinstance(config.experiment_mappings.get(str(mapping_id)), dict):
        result_mapping = {**config.experiment_mappings[str(mapping_id)], **result_mapping}
    return normalize_experiment_results(
        experiments,
        objective_key=args.get("objective_key", "objective_value"),
        objective_sense=args.get("objective_sense", "minimize"),
        baseline_id=args.get("baseline_id"),
        result_mapping=result_mapping,
        response_registry=args.get("response_registry") if isinstance(args.get("response_registry"), dict) else None,
        confidence_rule=args.get("confidence_rule") if isinstance(args.get("confidence_rule"), dict) else None,
        multi_objective=args.get("multi_objective") if isinstance(args.get("multi_objective"), list) else None,
        business_thresholds=args.get("business_thresholds") if isinstance(args.get("business_thresholds"), dict) else None,
    )


def tool_validate_structural_semantics(args: dict[str, Any]) -> dict[str, Any]:
    return validate_structural_semantics(
        args["model_path"],
        object_names=args.get("object_names"),
        from_node=args.get("from_node"),
        to_node=args.get("to_node"),
    )


def tool_validate_desktop_readiness(args: dict[str, Any]) -> dict[str, Any]:
    config = load_config()
    template_id = args.get("template_id")
    rule_id = args.get("desktop_validation_rule_id") or template_id or args.get("validation_rule_id")
    validation_rules = args.get("validation_rules") if isinstance(args.get("validation_rules"), dict) else {}
    if rule_id and isinstance(config.desktop_validation_rules.get(str(rule_id)), dict):
        validation_rules = {**config.desktop_validation_rules[str(rule_id)], **validation_rules}
    return validate_desktop_readiness(
        args["model_path"],
        model_name=args.get("model_name", "Model"),
        template_id=template_id,
        validation_rules=validation_rules,
        template_registry=config.template_registry,
        desktop_probe=args.get("desktop_probe") if isinstance(args.get("desktop_probe"), dict) else None,
        headless_result=args.get("headless_result") if isinstance(args.get("headless_result"), dict) else None,
        object_names=args.get("object_names"),
        strict=bool(args.get("strict", False)),
    )


def tool_list_templates(args: dict[str, Any]) -> dict[str, Any]:
    return list_templates(load_config().template_registry)


def tool_get_template(args: dict[str, Any]) -> dict[str, Any]:
    return get_template(load_config().template_registry, args["template_id"], args.get("template_version"))


def tool_get_metrics(args: dict[str, Any]) -> dict[str, Any]:
    config = load_config()
    manager = get_job_manager(config)
    queue_summary = manager.summary()
    snapshot = REGISTRY.snapshot(
        enabled=config.metrics_enabled,
        include_recent=bool(args.get("include_recent", False)),
        recent_limit=config.metrics_recent_limit,
    )
    snapshot["queue"] = queue_summary
    output_format = args.get("format", "json")
    if output_format == "prometheus":
        return {"format": "prometheus", "text": to_prometheus(snapshot), "snapshot": snapshot}
    return {"format": "json", "snapshot": snapshot}


def tool_probe_native_decoders(args: dict[str, Any]) -> dict[str, Any]:
    return probe_native_decoders(
        args.get("simio_install_path"),
        deep_probe=bool(args.get("deep_probe", False)),
        timeout_seconds=int(args.get("timeout_seconds", 120)),
    )


def tool_probe_user_extensions(args: dict[str, Any]) -> dict[str, Any]:
    return _call_bridge_recorded(
        "probe-user-extensions",
        args,
        timeout_seconds=int(args.get("timeout_seconds", 120)),
    )


def tool_list_extension_registry(args: dict[str, Any]) -> dict[str, Any]:
    return list_extension_registry(load_config().extension_registry)


def tool_get_extension_registry_entry(args: dict[str, Any]) -> dict[str, Any]:
    return get_extension_registry_entry(load_config().extension_registry, str(args["extension_id"]))


def tool_validate_extension_fragment(args: dict[str, Any]) -> dict[str, Any]:
    config = load_config()
    probe_result = args.get("probe_result") if isinstance(args.get("probe_result"), dict) else None
    if probe_result is None and bool(args.get("probe", False)):
        probe_args = {
            "simio_install_path": args.get("simio_install_path"),
            "extension_paths": args.get("extension_paths"),
            "assembly_paths": args.get("assembly_paths"),
            "timeout_seconds": args.get("timeout_seconds", 120),
        }
        probe_result = tool_probe_user_extensions(probe_args)
    return validate_extension_fragment(
        config.template_registry,
        config.extension_registry,
        fragment_id=str(args["fragment_id"]),
        template_id=args.get("template_id"),
        template_version=args.get("template_version"),
        probe_result=probe_result,
        base_dir=config.base_dir,
    )


def tool_probe_process_calendar_api(args: dict[str, Any]) -> dict[str, Any]:
    return _call_bridge_recorded(
        "probe-process-calendar-api",
        args,
        timeout_seconds=int(args.get("timeout_seconds", 120)),
    )


def tool_probe_object_process_api(args: dict[str, Any]) -> dict[str, Any]:
    return _call_bridge_recorded(
        "probe-object-process-api",
        args,
        timeout_seconds=int(args.get("timeout_seconds", 120)),
    )


def tool_probe_object_property_write_api(args: dict[str, Any]) -> dict[str, Any]:
    return _call_bridge_recorded(
        "probe-object-property-write-api",
        args,
        timeout_seconds=int(args.get("timeout_seconds", 120)),
    )


def _default_process_probe_output(config_base: Path, capability_id: str) -> Path:
    return config_base / ".tmp" / "process_capability" / f"{capability_id}_{uuid.uuid4().hex}.spfx"


def _default_process_fragment_output(config_base: Path, fragment_id: str, index: int) -> Path:
    return config_base / ".tmp" / "process_fragments" / f"{fragment_id}_{uuid.uuid4().hex}_{index}.spfx"


def _result_path_for_model(path: str | Path) -> str:
    model_path = Path(path)
    return str(model_path.with_suffix(".result.spfx"))


def _run_process_update_verification(args: dict[str, Any], output_model_path: str) -> dict[str, Any]:
    result_model_path = args.get("result_model_path") or _result_path_for_model(output_model_path)
    if Path(result_model_path).exists() and not bool(args.get("overwrite", False)):
        return {
            "ok": False,
            "status": "failed",
            "error": {
                "code": "SIMIO_MCP_OUTPUT_EXISTS",
                "message": "Verification result model already exists.",
                "details": {"result_model_path": result_model_path},
            },
        }
    return tool_run_plan(
        {
            "model_path": output_model_path,
            "model_name": args.get("model_name"),
            "result_model_path": result_model_path,
            "simio_install_path": args.get("simio_install_path"),
            "allow_design_errors": False,
            "save_result_model": True,
            "extract_results": True,
            "timeout_seconds": int(args.get("timeout_seconds", 900)),
            "max_rows": int(args.get("max_rows", 25)),
        }
    )


def tool_get_process_capability_matrix(args: dict[str, Any]) -> dict[str, Any]:
    config = load_config()
    probe_args = {
        "model_path": args["model_path"],
        "model_name": args.get("model_name"),
        "simio_install_path": args.get("simio_install_path"),
        "timeout_seconds": int(args.get("timeout_seconds", 120)),
        "max_objects": int(args.get("max_objects", 60)),
        "max_properties_per_object": int(args.get("max_properties_per_object", 80)),
        "max_collection_items": int(args.get("max_collection_items", 120)),
        "max_methods_per_object": int(args.get("max_methods_per_object", 20)),
    }
    probe = _call_bridge_recorded("probe-object-process-api", probe_args, timeout_seconds=int(args.get("timeout_seconds", 120)))
    verification_results: dict[str, dict[str, Any]] = {}
    if bool(args.get("run_verification", False)) and probe.get("ok") is not False:
        selection = select_process_capabilities(
            config.template_registry,
            template_id=args.get("template_id"),
            template_version=args.get("template_version"),
        )
        for capability in selection.capabilities:
            if capability.get("write_policy") != "controlled":
                continue
            capability_id = str(capability["capability_id"])
            output = _default_process_probe_output(config.base_dir, capability_id)
            output.parent.mkdir(parents=True, exist_ok=True)
            if capability.get("kind") == "scalar_property":
                write_args = {
                    "model_path": args["model_path"],
                    "model_name": args.get("model_name"),
                    "output_model_path": str(output),
                    "property_name": capability["property_name"],
                    "value": str(capability.get("safe_probe_value", "1")),
                    "simio_install_path": args.get("simio_install_path"),
                    "timeout_seconds": int(args.get("timeout_seconds", 120)),
                }
                write_result = _call_bridge_recorded(
                    "probe-object-property-write-api",
                    write_args,
                    timeout_seconds=int(args.get("timeout_seconds", 120)),
                )
            elif capability.get("kind") == "assignment_collection" and isinstance(capability.get("safe_probe_assignment"), dict):
                allowed_fields, assignment_field_map = _assignment_fields_from_capability(capability)
                write_args = {
                    "model_path": args["model_path"],
                    "model_name": args.get("model_name"),
                    "output_model_path": str(output),
                    "property_name": capability["property_name"],
                    "assignment": capability["safe_probe_assignment"],
                    "allowed_assignment_fields": allowed_fields,
                    "assignment_field_map": assignment_field_map,
                    "simio_install_path": args.get("simio_install_path"),
                    "timeout_seconds": int(args.get("timeout_seconds", 120)),
                }
                write_result = _call_bridge_recorded(
                    "apply-controlled-assignment-update",
                    write_args,
                    timeout_seconds=int(args.get("timeout_seconds", 120)),
                )
            else:
                continue
            if write_result.get("ok"):
                write_result["run"] = _run_process_update_verification(args, str(output))
            verification_results[capability_id] = write_result
    return build_process_capability_matrix(
        probe,
        config.template_registry,
        template_id=args.get("template_id"),
        template_version=args.get("template_version"),
        verification_results=verification_results,
    )


def tool_apply_controlled_process_update(args: dict[str, Any]) -> dict[str, Any]:
    config = load_config()
    capability, template_record, template_key, error = get_capability_for_update(
        config.template_registry,
        capability_id=str(args["capability_id"]),
        template_id=args.get("template_id"),
        template_version=args.get("template_version"),
    )
    if error is not None:
        return error
    assert capability is not None
    write_args = {
        "model_path": args["model_path"],
        "model_name": args.get("model_name"),
        "output_model_path": args["output_model_path"],
        "property_name": capability["property_name"],
        "value": str(args["value"]),
        "object_name": args.get("object_name"),
        "object_index": args.get("object_index"),
        "simio_install_path": args.get("simio_install_path"),
        "overwrite": bool(args.get("overwrite", False)),
        "timeout_seconds": int(args.get("timeout_seconds", 120)),
    }
    write_result = _call_bridge_recorded(
        "probe-object-property-write-api",
        write_args,
        timeout_seconds=int(args.get("timeout_seconds", 120)),
    )
    run_result = None
    if bool(args.get("run_verification", True)) and write_result.get("ok"):
        run_result = _run_process_update_verification(args, args["output_model_path"])
        write_result["run"] = run_result
    return {
        "ok": bool(write_result.get("ok")) and (run_result is None or bool(run_result.get("ok"))),
        "action": "apply-controlled-process-update",
        "template_key": template_key,
        "template": {
            "template_id": template_record.get("template_id") if template_record else args.get("template_id"),
            "template_version": template_record.get("template_version") if template_record else args.get("template_version"),
        },
        "capability": {
            "capability_id": capability.get("capability_id"),
            "kind": capability.get("kind"),
            "property_name": capability.get("property_name"),
            "write_policy": capability.get("write_policy"),
        },
        "update": write_result,
        "run": run_result,
        "evidence_summary": (run_result or {}).get("parsed_results", {}).get("coverage", []) if isinstance(run_result, dict) else [],
        "conservative_interpretation": "Controlled Process update verified only for this template allowlist and derived output model; Desktop-valid evidence remains separate.",
    }


def _assignment_fields_from_capability(capability: dict[str, Any]) -> tuple[list[str], dict[str, str]]:
    allowed = capability.get("allowed_assignment_fields")
    if not isinstance(allowed, list):
        allowed_fields: list[str] = []
    else:
        allowed_fields = [str(item) for item in allowed if isinstance(item, str) and item.strip()]
    field_map = capability.get("assignment_field_map")
    if not isinstance(field_map, dict):
        assignment_field_map: dict[str, str] = {}
    else:
        assignment_field_map = {
            str(key): str(value)
            for key, value in field_map.items()
            if isinstance(key, str) and isinstance(value, str) and key.strip() and value.strip()
        }
    return allowed_fields, assignment_field_map


def tool_apply_controlled_assignment_update(args: dict[str, Any]) -> dict[str, Any]:
    config = load_config()
    capability, template_record, template_key, error = get_assignment_capability_for_update(
        config.template_registry,
        capability_id=str(args["capability_id"]),
        template_id=args.get("template_id"),
        template_version=args.get("template_version"),
    )
    if error is not None:
        return error
    assert capability is not None
    assignment = args.get("assignment")
    if not isinstance(assignment, dict) or not assignment:
        return {
            "ok": False,
            "status": "failed",
            "error": {
                "code": "SIMIO_MCP_ARGUMENT_ERROR",
                "message": "assignment must be a non-empty object.",
                "details": {"capability_id": args.get("capability_id")},
            },
        }
    allowed_fields, assignment_field_map = _assignment_fields_from_capability(capability)
    write_args = {
        "model_path": args["model_path"],
        "model_name": args.get("model_name"),
        "output_model_path": args["output_model_path"],
        "property_name": capability["property_name"],
        "assignment": assignment,
        "allowed_assignment_fields": allowed_fields,
        "assignment_field_map": assignment_field_map,
        "object_name": args.get("object_name"),
        "object_index": args.get("object_index"),
        "simio_install_path": args.get("simio_install_path"),
        "overwrite": bool(args.get("overwrite", False)),
        "timeout_seconds": int(args.get("timeout_seconds", 120)),
    }
    write_result = _call_bridge_recorded(
        "apply-controlled-assignment-update",
        write_args,
        timeout_seconds=int(args.get("timeout_seconds", 120)),
    )
    run_result = None
    if bool(args.get("run_verification", True)) and write_result.get("ok"):
        run_result = _run_process_update_verification(args, args["output_model_path"])
        write_result["run"] = run_result
    return {
        "ok": bool(write_result.get("ok")) and (run_result is None or bool(run_result.get("ok"))),
        "action": "apply-controlled-assignment-update",
        "template_key": template_key,
        "template": {
            "template_id": template_record.get("template_id") if template_record else args.get("template_id"),
            "template_version": template_record.get("template_version") if template_record else args.get("template_version"),
        },
        "capability": {
            "capability_id": capability.get("capability_id"),
            "kind": capability.get("kind"),
            "property_name": capability.get("property_name"),
            "write_policy": capability.get("write_policy"),
            "allowed_assignment_fields": allowed_fields,
            "assignment_field_map": assignment_field_map,
        },
        "update": write_result,
        "run": run_result,
        "evidence_summary": (run_result or {}).get("parsed_results", {}).get("coverage", []) if isinstance(run_result, dict) else [],
        "conservative_interpretation": "Controlled Assignment update appends one allowlisted assignment row to a derived model; free Process or Step generation remains unsupported.",
    }


def tool_list_process_fragments(args: dict[str, Any]) -> dict[str, Any]:
    config = load_config()
    return list_process_fragments(
        config.template_registry,
        template_id=args.get("template_id"),
        template_version=args.get("template_version"),
    )


def tool_get_process_fragment(args: dict[str, Any]) -> dict[str, Any]:
    config = load_config()
    return get_process_fragment(
        config.template_registry,
        fragment_id=str(args["fragment_id"]),
        template_id=args.get("template_id"),
        template_version=args.get("template_version"),
    )


def tool_apply_process_fragment(args: dict[str, Any]) -> dict[str, Any]:
    config = load_config()
    fragment, template_record, template_key, warnings = select_process_fragment(
        config.template_registry,
        fragment_id=str(args["fragment_id"]),
        template_id=args.get("template_id"),
        template_version=args.get("template_version"),
    )
    if fragment is None:
        return {
            "ok": False,
            "status": "failed",
            "error": {
                "code": "SIMIO_MCP_PROCESS_FRAGMENT_NOT_FOUND",
                "message": "Process fragment is not registered for this template.",
                "details": {"fragment_id": args.get("fragment_id"), "template_key": template_key},
            },
            "warnings": warnings,
        }
    rendered = render_process_fragment(fragment, args.get("variables") if isinstance(args.get("variables"), dict) else None)
    if rendered.get("ok") is False:
        rendered.setdefault("warnings", warnings)
        return rendered
    operations = rendered.get("operations")
    if not isinstance(operations, list):
        return {
            "ok": False,
            "status": "failed",
            "error": {
                "code": "SIMIO_MCP_PROCESS_FRAGMENT_UNSAFE",
                "message": "Rendered process fragment does not contain operations.",
                "details": {"fragment_id": args.get("fragment_id")},
            },
        }

    operation_results: list[dict[str, Any]] = []
    current_model_path = str(args["model_path"])
    final_output_path = str(args["output_model_path"])
    for index, operation in enumerate(operations):
        if not isinstance(operation, dict):
            continue
        is_last = index == len(operations) - 1
        output_path = final_output_path if is_last else str(_default_process_fragment_output(config.base_dir, str(rendered.get("fragment_id")), index))
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        base_operation_args = {
            "model_path": current_model_path,
            "output_model_path": output_path,
            "template_id": args.get("template_id"),
            "template_version": args.get("template_version"),
            "model_name": args.get("model_name"),
            "object_name": operation.get("object_name", args.get("object_name")),
            "object_index": operation.get("object_index", args.get("object_index")),
            "simio_install_path": args.get("simio_install_path"),
            "overwrite": bool(args.get("overwrite", False)) or not is_last,
            "run_verification": False,
            "timeout_seconds": int(args.get("timeout_seconds", 900)),
            "max_rows": int(args.get("max_rows", 25)),
        }
        operation_type = operation.get("type")
        if operation_type == "scalar_property_update":
            result = tool_apply_controlled_process_update(
                {
                    **base_operation_args,
                    "capability_id": operation.get("capability_id"),
                    "value": operation.get("value"),
                }
            )
        elif operation_type == "assignment_append":
            result = tool_apply_controlled_assignment_update(
                {
                    **base_operation_args,
                    "capability_id": operation.get("capability_id"),
                    "assignment": operation.get("assignment"),
                }
            )
        else:
            result = {
                "ok": False,
                "status": "failed",
                "error": {
                    "code": "SIMIO_MCP_PROCESS_FRAGMENT_UNSAFE",
                    "message": "Unsupported process fragment operation type.",
                    "details": {"operation_index": index, "operation_type": operation_type},
                },
            }
        operation_results.append(
            {
                "operation_index": index,
                "operation_id": operation.get("operation_id"),
                "operation_type": operation_type,
                "input_model_path": current_model_path,
                "output_model_path": output_path,
                "result": result,
            }
        )
        if not result.get("ok"):
            return {
                "ok": False,
                "status": "failed",
                "action": "apply-process-fragment",
                "template_key": template_key,
                "fragment": {
                    "fragment_id": rendered.get("fragment_id"),
                    "fragment_version": rendered.get("fragment_version"),
                    "name": rendered.get("name"),
                },
                "operation_results": operation_results,
                "warnings": warnings,
                "conservative_interpretation": "Fragment application stopped at the first failed controlled operation; source model was not modified.",
            }
        current_model_path = output_path

    run_result = None
    if bool(args.get("run_verification", True)) and operation_results:
        run_result = _run_process_update_verification(args, final_output_path)
    return {
        "ok": bool(operation_results) and (run_result is None or bool(run_result.get("ok"))),
        "action": "apply-process-fragment",
        "template_key": template_key,
        "template": {
            "template_id": template_record.get("template_id") if template_record else args.get("template_id"),
            "template_version": template_record.get("template_version") if template_record else args.get("template_version"),
        },
        "fragment": {
            "fragment_id": rendered.get("fragment_id"),
            "fragment_version": rendered.get("fragment_version"),
            "name": rendered.get("name"),
            "operation_count": len(operation_results),
            "variables": rendered.get("variables"),
        },
        "output_model_path": final_output_path,
        "operation_results": operation_results,
        "run": run_result,
        "evidence_summary": (run_result or {}).get("parsed_results", {}).get("coverage", []) if isinstance(run_result, dict) else [],
        "warnings": warnings,
        "conservative_interpretation": "Template Process fragment copy applies only registered shallow operations through controlled capability tools; it does not synthesize free-form Process, Step, or token-flow logic.",
    }


def tool_validate_process_design_contract(args: dict[str, Any]) -> dict[str, Any]:
    config = load_config()
    contract = args.get("contract") if isinstance(args.get("contract"), dict) else args
    probe_result = args.get("probe_result") if isinstance(args.get("probe_result"), dict) else None
    if probe_result is None and bool(args.get("probe", False)):
        probe_result = tool_probe_user_extensions(
            {
                "simio_install_path": args.get("simio_install_path"),
                "extension_paths": args.get("extension_paths"),
                "assembly_paths": args.get("assembly_paths"),
                "timeout_seconds": args.get("timeout_seconds", 120),
            }
        )
    return validate_process_design_contract(
        contract,
        config.template_registry,
        config.extension_registry,
        template_id=args.get("template_id"),
        template_version=args.get("template_version"),
        fragment_id=args.get("fragment_id"),
        variables=args.get("variables") if isinstance(args.get("variables"), dict) else None,
        probe_result=probe_result,
        require_extension_available=bool(args.get("require_extension_available", False)),
        base_dir=config.base_dir,
    )


def _parameter_updates_from_fragment(fragment: dict[str, Any], variables: dict[str, Any]) -> tuple[str | None, str, list[dict[str, Any]], bool]:
    parameter_table = fragment.get("parameter_table") if isinstance(fragment.get("parameter_table"), dict) else {}
    table_name = parameter_table.get("table_name")
    if not table_name:
        return None, "Model", [], False
    key_field = str(parameter_table.get("key_field") or "ParameterName")
    value_field = str(parameter_table.get("value_field") or "Value")
    model_name = str(parameter_table.get("model_name") or "Model")
    allow_add_fields = bool(parameter_table.get("allow_add_fields", False))
    allowed = parameter_table.get("allowed_parameters")
    allowed_parameters = {str(item) for item in allowed} if isinstance(allowed, list) else set(variables)
    updates = [
        {
            "where": {key_field: key},
            "set": {value_field: value},
        }
        for key, value in variables.items()
        if key in allowed_parameters
    ]
    return str(table_name), model_name, updates, allow_add_fields


def tool_apply_extension_fragment(args: dict[str, Any]) -> dict[str, Any]:
    config = load_config()
    contract = args.get("contract") if isinstance(args.get("contract"), dict) else {}
    implementation = contract.get("implementation") if isinstance(contract.get("implementation"), dict) else {}
    fragment_id = str(args.get("fragment_id") or contract.get("fragment_id") or implementation.get("fragment_id") or "")
    if not fragment_id:
        return {
            "ok": False,
            "status": "failed",
            "error": {
                "code": "SIMIO_MCP_PROCESS_CONTRACT_INVALID",
                "message": "Extension fragment application requires fragment_id.",
                "details": {},
            },
        }
    probe_result = args.get("probe_result") if isinstance(args.get("probe_result"), dict) else None
    if probe_result is None and bool(args.get("probe", False)):
        probe_result = tool_probe_user_extensions(
            {
                "simio_install_path": args.get("simio_install_path"),
                "extension_paths": args.get("extension_paths"),
                "assembly_paths": args.get("assembly_paths"),
                "timeout_seconds": args.get("timeout_seconds", 120),
            }
        )
    validation_contract = contract or {
        "trigger": args.get("trigger", "BeforeProcessing"),
        "implementation": {"kind": "extension_backed_fragment", "fragment_id": fragment_id},
        "parameters": args.get("variables") if isinstance(args.get("variables"), dict) else {},
    }
    validation = validate_process_design_contract(
        validation_contract,
        config.template_registry,
        config.extension_registry,
        template_id=args.get("template_id"),
        template_version=args.get("template_version"),
        fragment_id=fragment_id,
        variables=args.get("variables") if isinstance(args.get("variables"), dict) else None,
        probe_result=probe_result,
        require_extension_available=bool(args.get("require_extension_available", True)),
        base_dir=config.base_dir,
    )
    if not validation.get("ok"):
        return {
            "ok": False,
            "status": "failed",
            "action": "apply-extension-fragment",
            "validation": validation,
            "error": validation.get("error"),
            "conservative_interpretation": "No derived model was written because the Process design contract or extension availability check failed.",
        }

    fragment, _template_record, template_key, warnings = select_process_fragment(
        config.template_registry,
        fragment_id=fragment_id,
        template_id=args.get("template_id"),
        template_version=args.get("template_version"),
    )
    if fragment is None:
        return {
            "ok": False,
            "status": "failed",
            "error": {
                "code": "SIMIO_MCP_PROCESS_FRAGMENT_NOT_FOUND",
                "message": "Process fragment is not registered for this template.",
                "details": {"fragment_id": fragment_id, "template_key": template_key},
            },
        }

    source_path = Path(str(args["model_path"]))
    output_path = Path(str(args["output_model_path"]))
    if not source_path.exists():
        return {
            "ok": False,
            "status": "failed",
            "error": {
                "code": "SIMIO_MCP_ARGUMENT_ERROR",
                "message": "Source model path does not exist.",
                "details": {"model_path": str(source_path)},
            },
        }
    if output_path.exists() and not bool(args.get("overwrite", False)):
        return {
            "ok": False,
            "status": "failed",
            "error": {
                "code": "SIMIO_MCP_OUTPUT_EXISTS",
                "message": "Output model path already exists.",
                "details": {"output_model_path": str(output_path)},
            },
        }

    variables = validation.get("rendered_fragment", {}).get("variables", {})
    explicit_updates = args.get("parameter_table_updates")
    table_name = args.get("parameter_table_name")
    model_name = str(args.get("model_name") or "Model")
    allow_add_fields = bool(args.get("allow_add_fields", False))
    parameter_updates = explicit_updates if isinstance(explicit_updates, list) else None
    if parameter_updates is None:
        table_name, model_name, parameter_updates, allow_add_fields = _parameter_updates_from_fragment(fragment, variables)

    parameter_update_result = None
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if table_name and parameter_updates:
        parameter_update_result = update_table_rows(
            source_path,
            output_path,
            str(table_name),
            parameter_updates,
            model_name=model_name,
            allow_add_fields=allow_add_fields,
            overwrite=bool(args.get("overwrite", False)),
        )
        if not parameter_update_result.get("output_exists"):
            return {
                "ok": False,
                "status": "failed",
                "action": "apply-extension-fragment",
                "validation": validation,
                "parameter_update": parameter_update_result,
                "error": {
                    "code": parameter_update_result.get("error_code") or "SIMIO_MCP_PROCESS_CONTRACT_INVALID",
                    "message": "Extension fragment parameter table update did not produce a derived model.",
                    "details": {"table_name": table_name, "warnings": parameter_update_result.get("warnings", [])},
                },
            }
    else:
        shutil.copyfile(source_path, output_path)
        parameter_update_result = {
            "copied_without_parameter_table": True,
            "warnings": [
                "No parameter_table or parameter_table_updates were supplied; derived model is a source-model copy after extension availability validation."
            ],
        }

    run_result = None
    if bool(args.get("run_verification", False)):
        run_result = _run_process_update_verification(args, str(output_path))

    desktop_readiness = None
    if bool(args.get("desktop_readiness_check", False)):
        desktop_readiness = validate_desktop_readiness(
            output_path,
            model_name=str(args.get("model_name") or "Model"),
            template_registry=config.template_registry,
            template_id=args.get("template_id"),
            headless_result=run_result if isinstance(run_result, dict) else None,
            strict=bool(args.get("strict_desktop_readiness", False)),
        )

    ok = run_result is None or bool(run_result.get("ok"))
    return {
        "ok": ok,
        "status": "completed" if ok else "failed",
        "action": "apply-extension-fragment",
        "template_key": template_key,
        "fragment_id": fragment_id,
        "source_model_path": str(source_path),
        "output_model_path": str(output_path),
        "validation": validation,
        "parameter_update": parameter_update_result,
        "run": run_result,
        "desktop_readiness": desktop_readiness,
        "warnings": warnings,
        "conservative_interpretation": "The derived model was produced only through source copy and/or controlled parameter-table updates. Deep Process behavior remains owned by the validated precompiled Simio User Extension.",
    }


TOOLS: dict[str, tuple[str, dict[str, Any], ToolHandler]] = {
    "simio_environment_check": (
        "Check local Simio, PowerShell, assemblies, and licensing prerequisites.",
        {
            "type": "object",
            "properties": {"simio_install_path": {"type": "string"}},
        },
        tool_environment_check,
    ),
    "simio_inspect_package": (
        "Inspect a Simio .spfx package and summarize model, table, and result entries.",
        {
            "type": "object",
            "required": ["model_path"],
            "properties": {
                "model_path": {"type": "string"},
                "include_table_details": {"type": "boolean", "default": True},
            },
        },
        tool_inspect_package,
    ),
    "simio_list_model_packages": (
        "List .spfx packages in a directory and summarize their internal Simio models.",
        {
            "type": "object",
            "properties": {
                "directory": {"type": "string", "default": "model"},
                "recursive": {"type": "boolean", "default": False},
            },
        },
        tool_list_model_packages,
    ),
    "simio_dotnet_probe": (
        "Probe the installed Simio .NET API surface through PowerShell reflection.",
        {
            "type": "object",
            "properties": {
                "simio_install_path": {"type": "string"},
                "deep_probe": {"type": "boolean", "default": False},
                "timeout_seconds": {"type": "integer", "default": 120},
            },
        },
        tool_dotnet_probe,
    ),
    "simio_run_plan": (
        "Load a Simio project and run the selected model plan through the local .NET API bridge.",
        {
            "type": "object",
            "required": ["model_path"],
            "properties": {
                "model_path": {"type": "string"},
                "model_name": {"type": "string"},
                "result_model_path": {"type": "string"},
                "simio_install_path": {"type": "string"},
                "allow_design_errors": {"type": "boolean", "default": False},
                "save_result_model": {"type": "boolean"},
                "overwrite": {"type": "boolean", "default": False},
                "extract_results": {"type": "boolean", "default": True},
                "timeout_seconds": {"type": "integer", "default": 900},
                "max_rows": {"type": "integer", "default": 25},
            },
        },
        tool_run_plan,
    ),
    "simio_run_risk_analysis": (
        "Run Simio plan risk analysis through the local .NET API bridge.",
        {
            "type": "object",
            "required": ["model_path"],
            "properties": {
                "model_path": {"type": "string"},
                "model_name": {"type": "string"},
                "result_model_path": {"type": "string"},
                "simio_install_path": {"type": "string"},
                "save_result_model": {"type": "boolean"},
                "overwrite": {"type": "boolean", "default": False},
                "extract_results": {"type": "boolean", "default": True},
                "timeout_seconds": {"type": "integer", "default": 900},
                "max_rows": {"type": "integer", "default": 25},
            },
        },
        tool_run_risk_analysis,
    ),
    "simio_run_experiment": (
        "Run a Simio experiment through the local .NET API bridge.",
        {
            "type": "object",
            "required": ["model_path"],
            "properties": {
                "model_path": {"type": "string"},
                "model_name": {"type": "string"},
                "experiment_name": {"type": "string"},
                "result_model_path": {"type": "string"},
                "simio_install_path": {"type": "string"},
                "save_result_model": {"type": "boolean"},
                "overwrite": {"type": "boolean", "default": False},
                "extract_results": {"type": "boolean", "default": True},
                "timeout_seconds": {"type": "integer", "default": 900},
                "max_rows": {"type": "integer", "default": 25},
            },
        },
        tool_run_experiment,
    ),
    "simio_extract_results": (
        "Extract populated XML result tables and TableStates.sqlite summaries from a result .spfx.",
        {
            "type": "object",
            "required": ["model_path"],
            "properties": {"model_path": {"type": "string"}, "max_rows": {"type": "integer", "default": 25}},
        },
        tool_extract_results,
    ),
    "simio_generate_simulation_evidence": (
        "Convert a Simio result .spfx into an application-neutral simulation evidence JSON contract.",
        {
            "type": "object",
            "required": ["result_model_path"],
            "properties": {
                "result_model_path": {"type": "string"},
                "source_model_path": {"type": "string"},
                "scenario_model_path": {"type": "string"},
                "model_id": {"type": "string"},
                "model_name": {"type": "string", "default": "Model"},
                "template_version": {"type": "string"},
                "run_id": {"type": "string"},
                "scenario_id": {"type": "string"},
                "external_refs": {"type": "object"},
                "template_id": {"type": "string"},
                "mapping_id": {"type": "string"},
                "max_rows": {"type": "integer", "default": 5000},
            },
        },
        tool_generate_simulation_evidence,
    ),
    "simio_read_runtime_logs": (
        "Inspect runtime log, stats, and TableStates artifacts saved in a Simio result .spfx.",
        {
            "type": "object",
            "required": ["model_path"],
            "properties": {
                "model_path": {"type": "string"},
                "max_table_rows": {"type": "integer", "default": 5},
            },
        },
        tool_read_runtime_logs,
    ),
    "simio_read_table": (
        "Read a Simio model table from a .spfx package as flattened row dictionaries.",
        {
            "type": "object",
            "required": ["model_path", "table_name"],
            "properties": {
                "model_path": {"type": "string"},
                "model_name": {"type": "string", "default": "Model"},
                "table_name": {"type": "string"},
                "where": {"type": "object"},
                "limit": {"type": "integer", "default": 50},
            },
        },
        tool_read_table,
    ),
    "simio_update_table_rows": (
        "Create a derived .spfx by updating rows in one Simio table. The source model is not modified.",
        {
            "type": "object",
            "required": ["source_model_path", "output_model_path", "table_name", "updates"],
            "properties": {
                "source_model_path": {"type": "string"},
                "output_model_path": {"type": "string"},
                "model_name": {"type": "string", "default": "Model"},
                "table_name": {"type": "string"},
                "updates": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "required": ["where", "set"],
                        "properties": {"where": {"type": "object"}, "set": {"type": "object"}},
                    },
                },
                "allow_add_fields": {"type": "boolean", "default": False},
                "overwrite": {"type": "boolean", "default": False},
            },
        },
        tool_update_table_rows,
    ),
    "simio_import_table_from_excel": (
        "Import CSV/TSV/XLSX rows into a Simio table in a derived .spfx package.",
        {
            "type": "object",
            "required": ["source_model_path", "output_model_path", "table_name", "import_file_path"],
            "properties": {
                "source_model_path": {"type": "string"},
                "output_model_path": {"type": "string"},
                "model_name": {"type": "string", "default": "Model"},
                "table_name": {"type": "string"},
                "import_file_path": {"type": "string"},
                "sheet_name": {"type": "string"},
                "mode": {"type": "string", "enum": ["replace", "append"], "default": "replace"},
                "required_fields": {"type": "array", "items": {"type": "string"}},
                "overwrite": {"type": "boolean", "default": False},
            },
        },
        tool_import_table_from_excel,
    ),
    "simio_inspect_schedules": (
        "Inspect schedule/calendar-related artifacts in a Simio .spfx package.",
        {
            "type": "object",
            "required": ["model_path"],
            "properties": {"model_path": {"type": "string"}},
        },
        tool_inspect_schedules,
    ),
    "simio_update_schedule": (
        "Update table-driven schedule/calendar rows in a derived .spfx package. The source model is not modified.",
        {
            "type": "object",
            "required": ["source_model_path", "output_model_path", "updates"],
            "properties": {
                "source_model_path": {"type": "string"},
                "output_model_path": {"type": "string"},
                "model_name": {"type": "string", "default": "Model"},
                "schedule_table_name": {"type": "string"},
                "table_name": {"type": "string"},
                "updates": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "required": ["where", "set"],
                        "properties": {"where": {"type": "object"}, "set": {"type": "object"}},
                    },
                },
                "allow_add_fields": {"type": "boolean", "default": False},
                "overwrite": {"type": "boolean", "default": False},
            },
        },
        tool_update_schedule,
    ),
    "simio_object_modeling_capabilities": (
        "Describe available Simio object/link API surfaces and current MCP safety boundary.",
        {"type": "object", "properties": {}},
        tool_object_modeling_capabilities,
    ),
    "simio_create_object_or_link": (
        "Create a physical object/node or path/link in a derived Simio .spfx through the local .NET API.",
        {
            "type": "object",
            "required": ["source_model_path", "output_model_path", "operation"],
            "properties": {
                "operation": {"type": "string", "enum": ["create_object", "create_node", "create_link", "create_path"]},
                "source_model_path": {"type": "string"},
                "output_model_path": {"type": "string"},
                "model_path": {"type": "string"},
                "result_model_path": {"type": "string"},
                "model_name": {"type": "string", "default": "Model"},
                "object_type": {"type": "string"},
                "node_type": {"type": "string"},
                "link_type": {"type": "string"},
                "from_node": {"type": "string"},
                "to_node": {"type": "string"},
                "name": {"type": "string"},
                "location": {
                    "oneOf": [
                        {
                            "type": "object",
                            "properties": {
                                "x": {"type": "number"},
                                "y": {"type": "number"},
                                "z": {"type": "number"},
                            },
                        },
                        {"type": "array", "items": {"type": "number"}},
                    ]
                },
                "vertices": {"type": "array", "items": {"type": "object"}},
                "locations": {"type": "array", "items": {"type": "object"}},
                "simio_install_path": {"type": "string"},
                "validate_saved_model": {"type": "boolean", "default": True},
                "inspect_output": {"type": "boolean", "default": True},
                "validate_structural_semantics": {"type": "boolean", "default": True},
                "overwrite": {"type": "boolean", "default": False},
                "timeout_seconds": {"type": "integer", "default": 900},
            },
        },
        tool_create_object_or_link,
    ),
    "simio_run_scenario": (
        "Create a derived model from table updates, run its plan, save results, and extract evidence.",
        {
            "type": "object",
            "required": ["source_model_path", "scenario_model_path", "result_model_path"],
            "properties": {
                "source_model_path": {"type": "string"},
                "scenario_model_path": {"type": "string"},
                "result_model_path": {"type": "string"},
                "model_name": {"type": "string", "default": "Model"},
                "table_updates": {"type": "array", "items": {"type": "object"}},
                "simio_install_path": {"type": "string"},
                "allow_design_errors": {"type": "boolean", "default": False},
                "extract_results": {"type": "boolean", "default": True},
                "overwrite": {"type": "boolean", "default": False},
                "timeout_seconds": {"type": "integer", "default": 900},
                "max_rows": {"type": "integer", "default": 25},
            },
        },
        tool_run_scenario,
    ),
    "simio_compare_scenarios": (
        "Compare extracted scenario result summaries.",
        {
            "type": "object",
            "required": ["scenarios"],
            "properties": {"scenarios": {"type": "array", "items": {"type": "object"}}},
        },
        tool_compare_scenarios,
    ),
    "simio_explain_result": (
        "Explain a Simio run or extracted result with coverage and caveats.",
        {"type": "object", "properties": {"result": {"type": "object"}}},
        tool_explain_result,
    ),
    "simio_submit_job": (
        "Submit a long-running Simio MCP tool to the local in-process job queue.",
        {
            "type": "object",
            "required": ["tool_name", "arguments"],
            "properties": {
                "tool_name": {"type": "string"},
                "arguments": {"type": "object"},
                "job_id": {"type": "string"},
            },
        },
        tool_submit_job,
    ),
    "simio_get_job_status": (
        "Get the status and result of a submitted Simio MCP job.",
        {"type": "object", "required": ["job_id"], "properties": {"job_id": {"type": "string"}}},
        tool_get_job_status,
    ),
    "simio_cancel_job": (
        "Cancel a queued Simio MCP job or request cancellation of a running job.",
        {"type": "object", "required": ["job_id"], "properties": {"job_id": {"type": "string"}}},
        tool_cancel_job,
    ),
    "simio_list_jobs": (
        "List jobs known to this Simio MCP server process.",
        {"type": "object", "properties": {}},
        tool_list_jobs,
    ),
    "simio_get_metrics": (
        "Return in-process Simio MCP counters, gauges, histograms, and optional Prometheus text exposition.",
        {
            "type": "object",
            "properties": {
                "format": {"type": "string", "enum": ["json", "prometheus"], "default": "json"},
                "include_recent": {"type": "boolean", "default": False},
            },
        },
        tool_get_metrics,
    ),
    "simio_probe_native_decoders": (
        "Probe official Simio assembly/API surfaces that may decode or export opaque native .stats/.log artifacts.",
        {
            "type": "object",
            "properties": {
                "simio_install_path": {"type": "string"},
                "deep_probe": {"type": "boolean", "default": False},
                "timeout_seconds": {"type": "integer", "default": 120},
            },
        },
        tool_probe_native_decoders,
    ),
    "simio_probe_user_extensions": (
        "Probe installed Simio User Extension assemblies and report official extension interface implementations.",
        {
            "type": "object",
            "properties": {
                "simio_install_path": {"type": "string"},
                "extension_paths": {"type": "array", "items": {"type": "string"}},
                "assembly_paths": {"type": "array", "items": {"type": "string"}},
                "timeout_seconds": {"type": "integer", "default": 120},
            },
        },
        tool_probe_user_extensions,
    ),
    "simio_list_extension_registry": (
        "List configured precompiled Simio User Extensions that may back controlled Process fragments.",
        {"type": "object", "properties": {}},
        tool_list_extension_registry,
    ),
    "simio_get_extension_registry_entry": (
        "Return one configured Simio User Extension registry entry.",
        {
            "type": "object",
            "required": ["extension_id"],
            "properties": {"extension_id": {"type": "string"}},
        },
        tool_get_extension_registry_entry,
    ),
    "simio_validate_extension_fragment": (
        "Validate that an extension-backed Process fragment has a registered and installed precompiled Simio User Extension.",
        {
            "type": "object",
            "required": ["fragment_id"],
            "properties": {
                "fragment_id": {"type": "string"},
                "template_id": {"type": "string"},
                "template_version": {"type": "string"},
                "probe": {"type": "boolean", "default": False},
                "probe_result": {"type": "object"},
                "simio_install_path": {"type": "string"},
                "extension_paths": {"type": "array", "items": {"type": "string"}},
                "assembly_paths": {"type": "array", "items": {"type": "string"}},
                "timeout_seconds": {"type": "integer", "default": 120},
            },
        },
        tool_validate_extension_fragment,
    ),
    "simio_validate_process_design_contract": (
        "Validate a Process Design Contract against a template-registered extension-backed Process fragment.",
        {
            "type": "object",
            "properties": {
                "contract": {"type": "object"},
                "template_id": {"type": "string"},
                "template_version": {"type": "string"},
                "fragment_id": {"type": "string"},
                "variables": {"type": "object"},
                "probe": {"type": "boolean", "default": False},
                "probe_result": {"type": "object"},
                "require_extension_available": {"type": "boolean", "default": False},
                "simio_install_path": {"type": "string"},
                "extension_paths": {"type": "array", "items": {"type": "string"}},
                "assembly_paths": {"type": "array", "items": {"type": "string"}},
                "timeout_seconds": {"type": "integer", "default": 120},
            },
        },
        tool_validate_process_design_contract,
    ),
    "simio_apply_extension_fragment": (
        "Apply an extension-backed Process fragment by validating the Process Design Contract, writing only controlled parameter tables or copying a derived model, and optionally running verification.",
        {
            "type": "object",
            "required": ["model_path", "output_model_path", "fragment_id"],
            "properties": {
                "model_path": {"type": "string"},
                "output_model_path": {"type": "string"},
                "result_model_path": {"type": "string"},
                "template_id": {"type": "string"},
                "template_version": {"type": "string"},
                "fragment_id": {"type": "string"},
                "contract": {"type": "object"},
                "variables": {"type": "object"},
                "trigger": {"type": "string", "default": "BeforeProcessing"},
                "parameter_table_name": {"type": "string"},
                "parameter_table_updates": {"type": "array", "items": {"type": "object"}},
                "allow_add_fields": {"type": "boolean", "default": False},
                "model_name": {"type": "string", "default": "Model"},
                "probe": {"type": "boolean", "default": False},
                "probe_result": {"type": "object"},
                "require_extension_available": {"type": "boolean", "default": True},
                "simio_install_path": {"type": "string"},
                "extension_paths": {"type": "array", "items": {"type": "string"}},
                "assembly_paths": {"type": "array", "items": {"type": "string"}},
                "run_verification": {"type": "boolean", "default": False},
                "desktop_readiness_check": {"type": "boolean", "default": False},
                "strict_desktop_readiness": {"type": "boolean", "default": False},
                "overwrite": {"type": "boolean", "default": False},
                "timeout_seconds": {"type": "integer", "default": 900},
                "max_rows": {"type": "integer", "default": 25},
            },
        },
        tool_apply_extension_fragment,
    ),
    "simio_probe_process_calendar_api": (
        "Probe official Simio .NET API surfaces for Process, add-on Process, state assignment, Calendar, Schedule, and work-period editing.",
        {
            "type": "object",
            "properties": {
                "model_path": {"type": "string"},
                "model_name": {"type": "string"},
                "simio_install_path": {"type": "string"},
                "timeout_seconds": {"type": "integer", "default": 120},
                "max_type_candidates": {"type": "integer", "default": 40},
                "max_method_candidates": {"type": "integer", "default": 80},
            },
        },
        tool_probe_process_calendar_api,
    ),
    "simio_probe_object_process_api": (
        "Probe selected-model object instances for Add-on Process, State Assignment, trigger, and Process editing surfaces.",
        {
            "type": "object",
            "required": ["model_path"],
            "properties": {
                "model_path": {"type": "string"},
                "model_name": {"type": "string"},
                "simio_install_path": {"type": "string"},
                "timeout_seconds": {"type": "integer", "default": 120},
                "max_objects": {"type": "integer", "default": 20},
                "max_properties_per_object": {"type": "integer", "default": 80},
                "max_collection_items": {"type": "integer", "default": 30},
                "max_methods_per_object": {"type": "integer", "default": 40},
            },
        },
        tool_probe_object_process_api,
    ),
    "simio_probe_object_property_write_api": (
        "Write-probe one selected-model object property into a derived .spfx, then save and reload to verify the official API setter path.",
        {
            "type": "object",
            "required": ["model_path", "output_model_path"],
            "properties": {
                "model_path": {"type": "string"},
                "output_model_path": {"type": "string"},
                "result_model_path": {"type": "string"},
                "model_name": {"type": "string"},
                "object_name": {"type": "string"},
                "object_index": {"type": "integer"},
                "property_name": {"type": "string", "default": "ProcessingTime"},
                "value": {"type": "string", "default": "1"},
                "simio_install_path": {"type": "string"},
                "overwrite": {"type": "boolean", "default": False},
                "timeout_seconds": {"type": "integer", "default": 120},
            },
        },
        tool_probe_object_property_write_api,
    ),
    "simio_get_process_capability_matrix": (
        "Return the verified/template-governed Process capability matrix for a Simio model.",
        {
            "type": "object",
            "required": ["model_path"],
            "properties": {
                "model_path": {"type": "string"},
                "model_name": {"type": "string"},
                "template_id": {"type": "string"},
                "template_version": {"type": "string"},
                "simio_install_path": {"type": "string"},
                "run_verification": {"type": "boolean", "default": False},
                "timeout_seconds": {"type": "integer", "default": 120},
                "max_objects": {"type": "integer", "default": 60},
                "max_properties_per_object": {"type": "integer", "default": 80},
                "max_collection_items": {"type": "integer", "default": 120},
                "max_methods_per_object": {"type": "integer", "default": 20},
                "max_rows": {"type": "integer", "default": 25},
            },
        },
        tool_get_process_capability_matrix,
    ),
    "simio_apply_controlled_process_update": (
        "Apply one template-allowlisted scalar Process property update to a derived model and optionally run verification.",
        {
            "type": "object",
            "required": ["model_path", "output_model_path", "template_id", "capability_id", "value"],
            "properties": {
                "model_path": {"type": "string"},
                "output_model_path": {"type": "string"},
                "result_model_path": {"type": "string"},
                "template_id": {"type": "string"},
                "template_version": {"type": "string"},
                "capability_id": {"type": "string"},
                "value": {"type": "string"},
                "model_name": {"type": "string"},
                "object_name": {"type": "string"},
                "object_index": {"type": "integer"},
                "simio_install_path": {"type": "string"},
                "run_verification": {"type": "boolean", "default": True},
                "overwrite": {"type": "boolean", "default": False},
                "timeout_seconds": {"type": "integer", "default": 900},
                "max_rows": {"type": "integer", "default": 25},
            },
        },
        tool_apply_controlled_process_update,
    ),
    "simio_apply_controlled_assignment_update": (
        "Append one template-allowlisted Assignment row to a derived model and optionally run verification.",
        {
            "type": "object",
            "required": ["model_path", "output_model_path", "template_id", "capability_id", "assignment"],
            "properties": {
                "model_path": {"type": "string"},
                "output_model_path": {"type": "string"},
                "result_model_path": {"type": "string"},
                "template_id": {"type": "string"},
                "template_version": {"type": "string"},
                "capability_id": {"type": "string"},
                "assignment": {"type": "object"},
                "model_name": {"type": "string"},
                "object_name": {"type": "string"},
                "object_index": {"type": "integer"},
                "simio_install_path": {"type": "string"},
                "run_verification": {"type": "boolean", "default": True},
                "overwrite": {"type": "boolean", "default": False},
                "timeout_seconds": {"type": "integer", "default": 900},
                "max_rows": {"type": "integer", "default": 25},
            },
        },
        tool_apply_controlled_assignment_update,
    ),
    "simio_list_process_fragments": (
        "List template-registered controlled Process fragments available for copy/application.",
        {
            "type": "object",
            "properties": {
                "template_id": {"type": "string"},
                "template_version": {"type": "string"},
            },
        },
        tool_list_process_fragments,
    ),
    "simio_get_process_fragment": (
        "Return one template-registered controlled Process fragment definition.",
        {
            "type": "object",
            "required": ["fragment_id"],
            "properties": {
                "fragment_id": {"type": "string"},
                "template_id": {"type": "string"},
                "template_version": {"type": "string"},
            },
        },
        tool_get_process_fragment,
    ),
    "simio_apply_process_fragment": (
        "Copy/apply one template-registered Process fragment to a derived model through controlled shallow operations.",
        {
            "type": "object",
            "required": ["model_path", "output_model_path", "template_id", "fragment_id"],
            "properties": {
                "model_path": {"type": "string"},
                "output_model_path": {"type": "string"},
                "result_model_path": {"type": "string"},
                "template_id": {"type": "string"},
                "template_version": {"type": "string"},
                "fragment_id": {"type": "string"},
                "variables": {"type": "object"},
                "model_name": {"type": "string"},
                "object_name": {"type": "string"},
                "object_index": {"type": "integer"},
                "simio_install_path": {"type": "string"},
                "run_verification": {"type": "boolean", "default": True},
                "overwrite": {"type": "boolean", "default": False},
                "timeout_seconds": {"type": "integer", "default": 900},
                "max_rows": {"type": "integer", "default": 25},
            },
        },
        tool_apply_process_fragment,
    ),
    "simio_health_check": (
        "Return product readiness for config, paths, queue, Simio install, license, and bridge prerequisites.",
        {
            "type": "object",
            "properties": {
                "simio_install_path": {"type": "string"},
                "deep_probe": {"type": "boolean", "default": False},
                "write_probe": {"type": "boolean"},
            },
        },
        tool_health_check,
    ),
    "simio_cleanup_artifacts": (
        "Dry-run or confirmed cleanup of old run/temp/log artifacts inside configured cleanup roots.",
        {
            "type": "object",
            "properties": {
                "dry_run": {"type": "boolean", "default": True},
                "confirm": {"type": "boolean", "default": False},
                "older_than_days": {"type": "integer"},
                "roots": {"type": "array", "items": {"type": "string"}},
            },
        },
        tool_cleanup_artifacts,
    ),
    "simio_normalize_experiment_results": (
        "Normalize experiment/scenario replication results into a standard comparison contract with confidence intervals, deltas, and ranking.",
        {
            "type": "object",
            "required": ["experiments"],
            "properties": {
                "experiments": {"type": "array", "items": {"type": "object"}},
                "objective_key": {"type": "string", "default": "objective_value"},
                "objective_sense": {"type": "string", "enum": ["minimize", "maximize"], "default": "minimize"},
                "baseline_id": {"type": "string"},
                "experiment_mapping_id": {"type": "string"},
                "mapping_id": {"type": "string"},
                "result_mapping": {"type": "object"},
                "response_registry": {"type": "object"},
                "confidence_rule": {"type": "object"},
                "multi_objective": {"type": "array", "items": {"type": "object"}},
                "business_thresholds": {"type": "object"},
            },
        },
        tool_normalize_experiment_results,
    ),
    "simio_validate_structural_semantics": (
        "Check whether created Simio objects/nodes are referenced by routing, process, or table artifacts.",
        {
            "type": "object",
            "required": ["model_path"],
            "properties": {
                "model_path": {"type": "string"},
                "object_names": {"type": "array", "items": {"type": "string"}},
                "from_node": {"type": "string"},
                "to_node": {"type": "string"},
            },
        },
        tool_validate_structural_semantics,
    ),
    "simio_validate_desktop_readiness": (
        "Validate Desktop-readiness evidence for a Simio model without claiming Desktop validity unless Desktop proof is supplied.",
        {
            "type": "object",
            "required": ["model_path"],
            "properties": {
                "model_path": {"type": "string"},
                "model_name": {"type": "string", "default": "Model"},
                "template_id": {"type": "string"},
                "desktop_validation_rule_id": {"type": "string"},
                "validation_rule_id": {"type": "string"},
                "validation_rules": {"type": "object"},
                "desktop_probe": {"type": "object"},
                "headless_result": {"type": "object"},
                "object_names": {"type": "array", "items": {"type": "string"}},
                "strict": {"type": "boolean", "default": False},
            },
        },
        tool_validate_desktop_readiness,
    ),
    "simio_list_templates": (
        "List configured Simio model templates and their governance metadata.",
        {"type": "object", "properties": {}},
        tool_list_templates,
    ),
    "simio_get_template": (
        "Return one configured Simio model template by template_id and optional template_version.",
        {
            "type": "object",
            "required": ["template_id"],
            "properties": {
                "template_id": {"type": "string"},
                "template_version": {"type": "string"},
            },
        },
        tool_get_template,
    ),
}


TOOL_POLICIES: dict[str, ToolPolicy] = {
    "simio_environment_check": ToolPolicy("read"),
    "simio_inspect_package": ToolPolicy("read", read_paths=("model_path",)),
    "simio_list_model_packages": ToolPolicy("read", read_paths=("directory",)),
    "simio_dotnet_probe": ToolPolicy("read"),
    "simio_run_plan": ToolPolicy("run_simulation", read_paths=("model_path",), write_paths=("result_model_path",)),
    "simio_run_risk_analysis": ToolPolicy("run_simulation", read_paths=("model_path",), write_paths=("result_model_path",)),
    "simio_run_experiment": ToolPolicy("run_simulation", read_paths=("model_path",), write_paths=("result_model_path",)),
    "simio_extract_results": ToolPolicy("read", read_paths=("model_path",)),
    "simio_generate_simulation_evidence": ToolPolicy("read", read_paths=("result_model_path", "source_model_path", "scenario_model_path")),
    "simio_read_runtime_logs": ToolPolicy("read", read_paths=("model_path",)),
    "simio_read_table": ToolPolicy("read", read_paths=("model_path",), limit_keys=("limit",)),
    "simio_update_table_rows": ToolPolicy("derive_model", read_paths=("source_model_path",), write_paths=("output_model_path",)),
    "simio_import_table_from_excel": ToolPolicy(
        "derive_model",
        read_paths=("source_model_path",),
        write_paths=("output_model_path",),
        import_paths=("import_file_path",),
    ),
    "simio_inspect_schedules": ToolPolicy("read", read_paths=("model_path",)),
    "simio_update_schedule": ToolPolicy("derive_model", read_paths=("source_model_path",), write_paths=("output_model_path",)),
    "simio_object_modeling_capabilities": ToolPolicy("read"),
    "simio_create_object_or_link": ToolPolicy(
        "structural_mutation",
        read_paths=("source_model_path", "model_path"),
        write_paths=("output_model_path", "result_model_path"),
    ),
    "simio_run_scenario": ToolPolicy("run_simulation", read_paths=("source_model_path",), write_paths=("scenario_model_path", "result_model_path")),
    "simio_compare_scenarios": ToolPolicy("read"),
    "simio_explain_result": ToolPolicy("read"),
    "simio_submit_job": ToolPolicy("admin"),
    "simio_get_job_status": ToolPolicy("admin"),
    "simio_cancel_job": ToolPolicy("admin"),
    "simio_list_jobs": ToolPolicy("admin"),
    "simio_get_metrics": ToolPolicy("admin"),
    "simio_probe_native_decoders": ToolPolicy("read"),
    "simio_probe_user_extensions": ToolPolicy("read", read_paths=("extension_paths", "assembly_paths")),
    "simio_list_extension_registry": ToolPolicy("read"),
    "simio_get_extension_registry_entry": ToolPolicy("read"),
    "simio_validate_extension_fragment": ToolPolicy("read", read_paths=("extension_paths", "assembly_paths")),
    "simio_validate_process_design_contract": ToolPolicy("read", read_paths=("extension_paths", "assembly_paths")),
    "simio_apply_extension_fragment": ToolPolicy(
        "structural_mutation",
        read_paths=("model_path", "extension_paths", "assembly_paths"),
        write_paths=("output_model_path", "result_model_path"),
    ),
    "simio_probe_process_calendar_api": ToolPolicy("read", read_paths=("model_path",)),
    "simio_probe_object_process_api": ToolPolicy("read", read_paths=("model_path",)),
    "simio_probe_object_property_write_api": ToolPolicy("structural_mutation", read_paths=("model_path",), write_paths=("output_model_path", "result_model_path")),
    "simio_get_process_capability_matrix": ToolPolicy("read", read_paths=("model_path",)),
    "simio_apply_controlled_process_update": ToolPolicy("structural_mutation", read_paths=("model_path",), write_paths=("output_model_path", "result_model_path")),
    "simio_apply_controlled_assignment_update": ToolPolicy("structural_mutation", read_paths=("model_path",), write_paths=("output_model_path", "result_model_path")),
    "simio_list_process_fragments": ToolPolicy("read"),
    "simio_get_process_fragment": ToolPolicy("read"),
    "simio_apply_process_fragment": ToolPolicy("structural_mutation", read_paths=("model_path",), write_paths=("output_model_path", "result_model_path")),
    "simio_health_check": ToolPolicy("admin"),
    "simio_cleanup_artifacts": ToolPolicy("admin"),
    "simio_normalize_experiment_results": ToolPolicy("read"),
    "simio_validate_structural_semantics": ToolPolicy("read", read_paths=("model_path",)),
    "simio_validate_desktop_readiness": ToolPolicy("read", read_paths=("model_path",)),
    "simio_list_templates": ToolPolicy("read"),
    "simio_get_template": ToolPolicy("read"),
}


def list_tools() -> list[dict[str, Any]]:
    return [
        {"name": name, "description": description, "inputSchema": schema}
        for name, (description, schema, _handler) in TOOLS.items()
    ]


def _error_code_from_data(data: Any) -> str | None:
    if not isinstance(data, dict):
        return None
    if isinstance(data.get("error"), dict):
        return data["error"].get("code")
    return data.get("error_code")


def execute_tool_with_policy(name: str, args: dict[str, Any], request_id: Any = None) -> dict[str, Any]:
    config = load_config()
    policy = TOOL_POLICIES.get(name)
    started = time.perf_counter()
    status = "failed"
    error_code: str | None = None
    tool_args = args if isinstance(args, dict) else {}
    job_id = tool_args.get("job_id")
    try:
        if not isinstance(args, dict):
            raise MCPPolicyError("SIMIO_MCP_ARGUMENT_ERROR", "Tool arguments must be a JSON object.", {"tool_name": name})
        if policy is None:
            raise MCPPolicyError("SIMIO_MCP_TOOL_NOT_FOUND", f"Unknown tool: {name}", {"tool_name": name})
        validate_tool_call(name, tool_args, policy, config)
        write_product_log(
            config,
            "tool_start",
            request_id=request_id,
            tool_name=name,
            tool_class=policy.tool_class,
            path_summary=path_summary(tool_args),
            caller_summary=caller_summary(tool_args),
        )
        data = TOOLS[name][2](tool_args)
        error_code = _error_code_from_data(data)
        is_error = isinstance(data, dict) and (data.get("ok") is False or data.get("status") == "failed")
        status = "failed" if is_error else "succeeded"
        return _tool_payload(data, is_error=is_error)
    except MCPPolicyError as exc:
        error_code = exc.code
        return _tool_error_payload(exc.code, exc.message, exc.details)
    except Exception as exc:
        error_code = "SIMIO_MCP_TOOL_ERROR"
        return _tool_error_payload(
            "SIMIO_MCP_TOOL_ERROR",
            f"{type(exc).__name__}: {exc}",
            {"traceback": traceback.format_exc(), "tool_name": name},
        )
    finally:
        duration_ms = (time.perf_counter() - started) * 1000
        write_audit_event(
            config,
            request_id=request_id,
            tool_name=name,
            tool_class=policy.tool_class if policy else None,
            status=status,
            error_code=error_code,
            duration_ms=duration_ms,
            path_summary=path_summary(tool_args),
            job_id=str(job_id) if job_id else None,
            caller_summary=caller_summary(tool_args),
        )
        record_tool_call(
            name,
            policy.tool_class if policy else None,
            status,
            error_code,
            duration_ms,
        )
        write_product_log(
            config,
            "tool_end",
            request_id=request_id,
            tool_name=name,
            tool_class=policy.tool_class if policy else None,
            status=status,
            error_code=error_code,
            duration_ms=round(duration_ms, 3),
            path_summary=path_summary(tool_args),
            job_id=str(job_id) if job_id else None,
            caller_summary=caller_summary(tool_args),
        )


def handle_request(request: dict[str, Any]) -> dict[str, Any] | None:
    method = request.get("method")
    request_id = request.get("id")
    try:
        if "id" not in request:
            return None
        if request.get("jsonrpc") != JSONRPC_VERSION:
            return {
                "jsonrpc": JSONRPC_VERSION,
                "id": request_id,
                "error": {"code": -32600, "message": "Invalid JSON-RPC request."},
            }
        if method == "initialize":
            return {
                "jsonrpc": JSONRPC_VERSION,
                "id": request_id,
                "result": {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "simio-local-mcp", "version": __version__},
                },
            }
        if method == "ping":
            return {"jsonrpc": JSONRPC_VERSION, "id": request_id, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": JSONRPC_VERSION, "id": request_id, "result": {"tools": list_tools()}}
        if method == "tools/call":
            params = request.get("params", {})
            if not isinstance(params, dict):
                return {
                    "jsonrpc": JSONRPC_VERSION,
                    "id": request_id,
                    "result": _tool_error_payload(
                        "SIMIO_MCP_ARGUMENT_ERROR",
                        "tools/call params must be an object.",
                        {"params": params},
                    ),
                }
            name = params.get("name")
            args = params.get("arguments") or {}
            if not isinstance(name, str) or not name:
                result = _tool_error_payload(
                    "SIMIO_MCP_ARGUMENT_ERROR",
                    "tools/call requires params.name.",
                    {"params": params},
                )
                return {"jsonrpc": JSONRPC_VERSION, "id": request_id, "result": result}
            if not isinstance(args, dict):
                result = _tool_error_payload(
                    "SIMIO_MCP_ARGUMENT_ERROR",
                    "tools/call params.arguments must be an object.",
                    {"params": params},
                )
                return {"jsonrpc": JSONRPC_VERSION, "id": request_id, "result": result}
            if name not in TOOLS:
                return {"jsonrpc": JSONRPC_VERSION, "id": request_id, "result": execute_tool_with_policy(name, args, request_id=request_id)}
            return {"jsonrpc": JSONRPC_VERSION, "id": request_id, "result": execute_tool_with_policy(name, args, request_id=request_id)}
        return {"jsonrpc": JSONRPC_VERSION, "id": request_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}
    except Exception as exc:
        return {
            "jsonrpc": JSONRPC_VERSION,
            "id": request_id,
            "error": {
                "code": -32000,
                "message": f"{type(exc).__name__}: {exc}",
                "data": traceback.format_exc(),
            },
        }


def iter_jsonrpc_messages(stream: BinaryIO) -> Iterable[dict[str, Any]]:
    while True:
        first_line = stream.readline()
        if not first_line:
            return
        stripped = first_line.strip()
        if not stripped:
            continue

        if stripped.lower().startswith(b"content-length:"):
            try:
                length = int(stripped.split(b":", 1)[1].strip())
            except ValueError as exc:
                raise json.JSONDecodeError(f"Invalid Content-Length: {exc}", stripped.decode("utf-8", "replace"), 0) from exc
            while True:
                header_line = stream.readline()
                if not header_line or not header_line.strip():
                    break
            body = stream.read(length)
            if not body:
                return
            yield json.loads(body.decode("utf-8"))
            continue

        yield json.loads(stripped.decode("utf-8"))


def write_jsonrpc_message(stream: BinaryIO, payload: dict[str, Any]) -> None:
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    stream.write(f"Content-Length: {len(body)}\r\n\r\n".encode("ascii"))
    stream.write(body)
    stream.flush()


def run_stdio(input_stream: BinaryIO | None = None, output_stream: BinaryIO | None = None) -> None:
    input_stream = input_stream or sys.stdin.buffer
    output_stream = output_stream or sys.stdout.buffer
    write_product_log(load_config(), "server_start", protocol=MCP_PROTOCOL_VERSION, version=__version__)
    while True:
        try:
            iterator = iter_jsonrpc_messages(input_stream)
            for request in iterator:
                response = handle_request(request)
                if response is not None:
                    write_jsonrpc_message(output_stream, response)
            return
        except json.JSONDecodeError as exc:
            response = {"jsonrpc": JSONRPC_VERSION, "id": None, "error": {"code": -32700, "message": str(exc)}}
        if response is not None:
            write_jsonrpc_message(output_stream, response)
        return


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--health", action="store_true")
    parser.add_argument("--call")
    parser.add_argument("payload", nargs="?")
    args = parser.parse_args(argv)
    if args.self_test:
        print(to_json({"tools": list_tools(), "environment": environment_check()}))
        return 0
    if args.health:
        config = load_config()
        print(to_json(build_health_check(config)))
        return 0
    if args.call:
        if args.call not in TOOLS:
            raise SystemExit(f"Unknown tool: {args.call}")
        payload = json.loads(args.payload or "{}")
        result = execute_tool_with_policy(args.call, payload, request_id="cli")
        print(to_json(result["structuredContent"]))
        return 0
    run_stdio()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
