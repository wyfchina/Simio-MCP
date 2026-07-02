from __future__ import annotations

import math
from copy import deepcopy
from typing import Any


def _safe_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _first_present(mapping: dict[str, Any], keys: list[str], default: Any = None) -> Any:
    for key in keys:
        if key in mapping and mapping[key] not in (None, ""):
            return mapping[key]
    return default


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _summary_stats(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"replication_count": 0, "mean": None, "min": None, "max": None, "stddev": None, "ci95_half_width": None}
    mean = sum(values) / len(values)
    stddev = None
    ci95 = None
    if len(values) > 1:
        variance = sum((value - mean) ** 2 for value in values) / (len(values) - 1)
        stddev = math.sqrt(variance)
        ci95 = 1.96 * stddev / math.sqrt(len(values))
    return {
        "replication_count": len(values),
        "mean": mean,
        "min": min(values),
        "max": max(values),
        "stddev": stddev,
        "ci95_half_width": ci95,
    }


def _normalize_mapping(result_mapping: dict[str, Any] | None) -> dict[str, Any]:
    mapping = deepcopy(result_mapping or {})
    mapping.setdefault("experiment_id_keys", ["experiment_id", "scenario_id", "name"])
    mapping.setdefault("name_keys", ["name", "experiment_id", "scenario_id"])
    mapping.setdefault("replications_key", "replications")
    mapping.setdefault("response_registry", {})
    mapping.setdefault("objectives", [])
    mapping.setdefault("confidence_interval", {})
    mapping.setdefault("business_thresholds", {})
    return mapping


def _normalize_response_registry(
    *,
    objective_key: str,
    objective_sense: str,
    result_mapping: dict[str, Any],
    response_registry: dict[str, Any] | None,
    business_thresholds: dict[str, Any] | None,
) -> dict[str, dict[str, Any]]:
    registry: dict[str, dict[str, Any]] = {}
    raw = {}
    raw.update(result_mapping.get("response_registry") if isinstance(result_mapping.get("response_registry"), dict) else {})
    raw.update(response_registry or {})
    for key, value in raw.items():
        item = value if isinstance(value, dict) else {}
        response_key = str(item.get("response_key") or key)
        registry[response_key] = {
            "response_key": response_key,
            "source_keys": [str(source) for source in _as_list(item.get("source_keys") or item.get("source_key") or response_key)],
            "unit": item.get("unit"),
            "sense": item.get("sense", objective_sense if response_key == objective_key else "minimize"),
            "weight": _safe_float(item.get("weight")) if item.get("weight") is not None else None,
            "thresholds": deepcopy(item.get("thresholds") or {}),
            "confidence_interval": deepcopy(item.get("confidence_interval") or item.get("ci_rule") or {}),
        }
    if objective_key not in registry:
        registry[objective_key] = {
            "response_key": objective_key,
            "source_keys": [objective_key, "value"],
            "unit": None,
            "sense": objective_sense,
            "weight": 1.0,
            "thresholds": {},
            "confidence_interval": {},
        }
    combined_thresholds = {}
    combined_thresholds.update(result_mapping.get("business_thresholds") if isinstance(result_mapping.get("business_thresholds"), dict) else {})
    combined_thresholds.update(business_thresholds or {})
    for key, thresholds in combined_thresholds.items():
        response = registry.setdefault(
            str(key),
            {
                "response_key": str(key),
                "source_keys": [str(key)],
                "unit": None,
                "sense": "minimize",
                "weight": None,
                "thresholds": {},
                "confidence_interval": {},
            },
        )
        response["thresholds"] = {**response.get("thresholds", {}), **(thresholds if isinstance(thresholds, dict) else {})}
    return registry


def _objectives(
    *,
    objective_key: str,
    objective_sense: str,
    result_mapping: dict[str, Any],
    response_registry: dict[str, dict[str, Any]],
    multi_objective: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    raw = multi_objective or result_mapping.get("objectives") or []
    objectives = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        key = str(item.get("response_key") or item.get("objective_key") or item.get("key") or "")
        if not key:
            continue
        response = response_registry.get(key, {})
        objectives.append(
            {
                "response_key": key,
                "sense": item.get("sense") or response.get("sense") or objective_sense,
                "weight": _safe_float(item.get("weight")) if item.get("weight") is not None else (_safe_float(response.get("weight")) or 1.0),
            }
        )
    if not objectives:
        response = response_registry.get(objective_key, {})
        objectives.append({"response_key": objective_key, "sense": response.get("sense") or objective_sense, "weight": _safe_float(response.get("weight")) or 1.0})
    return objectives


def _replication_rows(item: dict[str, Any], replications_key: str) -> list[Any]:
    replications = item.get(replications_key)
    if replications is None and replications_key != "replications":
        replications = item.get("replications")
    return replications if isinstance(replications, list) else []


def _value_from_record(record: Any, source_keys: list[str], response_key: str) -> float | None:
    if isinstance(record, dict):
        for key in [*source_keys, response_key, "value"]:
            value = _safe_float(record.get(key))
            if value is not None:
                return value
    return _safe_float(record)


def _response_values(item: dict[str, Any], response: dict[str, Any], replications_key: str) -> list[float]:
    response_key = response["response_key"]
    source_keys = response.get("source_keys", [response_key])
    values = []
    for replication in _replication_rows(item, replications_key):
        value = _value_from_record(replication, source_keys, response_key)
        if value is not None:
            values.append(value)
    if values:
        return values
    for source in [*source_keys, response_key]:
        value = _safe_float(item.get(source))
        if value is not None:
            return [value]
    kpis = item.get("kpis")
    if isinstance(kpis, dict):
        for source in [*source_keys, response_key]:
            value = _safe_float(kpis.get(source))
            if value is not None:
                return [value]
    responses = item.get("responses")
    if isinstance(responses, dict):
        for source in [*source_keys, response_key]:
            value = _safe_float(responses.get(source))
            if value is not None:
                return [value]
    return []


def _threshold_status(summary: dict[str, Any], thresholds: dict[str, Any]) -> dict[str, Any]:
    mean = summary.get("mean")
    if mean is None:
        return {"status": "unavailable", "reasons": ["No response mean is available."]}
    reasons = []
    status = "pass"
    min_value = _safe_float(thresholds.get("min"))
    max_value = _safe_float(thresholds.get("max"))
    target = _safe_float(thresholds.get("target"))
    tolerance = _safe_float(thresholds.get("tolerance"))
    if min_value is not None and mean < min_value:
        status = "fail"
        reasons.append(f"mean {mean} is below minimum {min_value}")
    if max_value is not None and mean > max_value:
        status = "fail"
        reasons.append(f"mean {mean} exceeds maximum {max_value}")
    if target is not None and tolerance is not None and abs(mean - target) > tolerance:
        status = "fail"
        reasons.append(f"mean {mean} is outside target {target} +/- {tolerance}")
    return {"status": status, "reasons": reasons, "thresholds": deepcopy(thresholds)}


def _ci_interval(summary: dict[str, Any]) -> tuple[float, float] | None:
    mean = summary.get("mean")
    half = summary.get("ci95_half_width")
    if mean is None or half is None:
        return None
    return (float(mean) - float(half), float(mean) + float(half))


def _compare_to_baseline(summary: dict[str, Any], baseline: dict[str, Any], sense: str, min_replications: int) -> dict[str, Any]:
    if summary.get("replication_count", 0) < min_replications or baseline.get("replication_count", 0) < min_replications:
        return {"status": "insufficient_replications", "min_replications": min_replications}
    interval = _ci_interval(summary)
    baseline_interval = _ci_interval(baseline)
    if interval is None or baseline_interval is None:
        return {"status": "ci_unavailable", "min_replications": min_replications}
    overlaps = not (interval[1] < baseline_interval[0] or baseline_interval[1] < interval[0])
    if overlaps:
        return {"status": "statistically_overlapping", "interval": interval, "baseline_interval": baseline_interval}
    mean = summary["mean"]
    baseline_mean = baseline["mean"]
    better = mean > baseline_mean if sense == "maximize" else mean < baseline_mean
    return {
        "status": "better_than_baseline" if better else "worse_than_baseline",
        "interval": interval,
        "baseline_interval": baseline_interval,
    }


def _multi_objective_score(experiments: list[dict[str, Any]], objectives: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ranges: dict[str, tuple[float, float]] = {}
    for objective in objectives:
        key = objective["response_key"]
        values = [
            exp.get("response_summaries", {}).get(key, {}).get("mean")
            for exp in experiments
            if exp.get("response_summaries", {}).get(key, {}).get("mean") is not None
        ]
        if values:
            ranges[key] = (min(values), max(values))
    scored = []
    for exp in experiments:
        score = 0.0
        total_weight = 0.0
        components = []
        for objective in objectives:
            key = objective["response_key"]
            mean = exp.get("response_summaries", {}).get(key, {}).get("mean")
            if mean is None or key not in ranges:
                continue
            low, high = ranges[key]
            if high == low:
                normalized = 1.0
            elif objective.get("sense") == "maximize":
                normalized = (mean - low) / (high - low)
            else:
                normalized = (high - mean) / (high - low)
            weight = float(objective.get("weight") or 1.0)
            score += normalized * weight
            total_weight += weight
            components.append({"response_key": key, "mean": mean, "normalized": normalized, "weight": weight})
        scored.append(
            {
                "experiment_id": exp["experiment_id"],
                "score": (score / total_weight) if total_weight else None,
                "components": components,
            }
        )
    ranked = sorted([item for item in scored if item["score"] is not None], key=lambda item: item["score"], reverse=True)
    return [{**item, "rank": index} for index, item in enumerate(ranked, start=1)]


def normalize_experiment_results(
    experiments: list[dict[str, Any]],
    *,
    objective_key: str = "objective_value",
    objective_sense: str = "minimize",
    baseline_id: str | None = None,
    result_mapping: dict[str, Any] | None = None,
    response_registry: dict[str, Any] | None = None,
    confidence_rule: dict[str, Any] | None = None,
    multi_objective: list[dict[str, Any]] | None = None,
    business_thresholds: dict[str, Any] | None = None,
) -> dict[str, Any]:
    mapping = _normalize_mapping(result_mapping)
    registry = _normalize_response_registry(
        objective_key=objective_key,
        objective_sense=objective_sense,
        result_mapping=mapping,
        response_registry=response_registry,
        business_thresholds=business_thresholds,
    )
    objectives = _objectives(
        objective_key=objective_key,
        objective_sense=objective_sense,
        result_mapping=mapping,
        response_registry=registry,
        multi_objective=multi_objective,
    )
    ci_rule = {**(mapping.get("confidence_interval") or {}), **(confidence_rule or {})}
    min_replications = int(ci_rule.get("min_replications", 2))
    replications_key = str(mapping.get("replications_key") or "replications")

    normalized = []
    for index, item in enumerate(experiments, start=1):
        experiment_id = str(_first_present(item, mapping["experiment_id_keys"], f"experiment_{index}"))
        name = str(_first_present(item, mapping["name_keys"], experiment_id))
        response_summaries = {}
        threshold_status = {}
        for response_key, response in registry.items():
            values = _response_values(item, response, replications_key)
            summary = _summary_stats(values)
            response_summaries[response_key] = {**summary, "unit": response.get("unit"), "sense": response.get("sense")}
            threshold_status[response_key] = _threshold_status(summary, response.get("thresholds", {}))
        objective_summary = response_summaries.get(objective_key, _summary_stats([]))
        objective_values = _response_values(item, registry[objective_key], replications_key)
        normalized.append(
            {
                "experiment_id": experiment_id,
                "name": name,
                "objective_key": objective_key,
                "objective_sense": objective_sense,
                "replications": [{"replication": idx + 1, objective_key: value} for idx, value in enumerate(objective_values)],
                "summary": objective_summary,
                "response_summaries": response_summaries,
                "business_thresholds": threshold_status,
                "source": item.get("source", "provided"),
            }
        )

    reverse = objective_sense == "maximize"
    ranked = sorted(
        [item for item in normalized if item["summary"]["mean"] is not None],
        key=lambda item: item["summary"]["mean"],
        reverse=reverse,
    )
    ranking = [
        {
            "rank": index,
            "experiment_id": item["experiment_id"],
            "objective_mean": item["summary"]["mean"],
        }
        for index, item in enumerate(ranked, start=1)
    ]
    baseline = next((item for item in normalized if item["experiment_id"] == baseline_id), normalized[0] if normalized else None)
    baseline_mean = baseline["summary"]["mean"] if baseline else None
    deltas = []
    ci_interpretation = []
    for item in normalized:
        mean = item["summary"]["mean"]
        deltas.append(
            {
                "experiment_id": item["experiment_id"],
                "baseline_id": baseline["experiment_id"] if baseline else None,
                "objective_delta": (mean - baseline_mean) if mean is not None and baseline_mean is not None else None,
            }
        )
        if baseline:
            ci_interpretation.append(
                {
                    "experiment_id": item["experiment_id"],
                    "baseline_id": baseline["experiment_id"],
                    "objective_key": objective_key,
                    **_compare_to_baseline(item["summary"], baseline["summary"], objective_sense, min_replications),
                }
            )

    return {
        "schema": "simio.experiment_comparison.v1",
        "objective_key": objective_key,
        "objective_sense": objective_sense,
        "baseline_id": baseline["experiment_id"] if baseline else None,
        "response_registry": registry,
        "objective_set": objectives,
        "confidence_rule": {"min_replications": min_replications, **ci_rule},
        "experiments": normalized,
        "ranking": ranking,
        "multi_objective_ranking": _multi_objective_score(normalized, objectives),
        "confidence_interpretation": ci_interpretation,
        "deltas": deltas,
        "warnings": [] if normalized else ["No experiment results were provided."],
    }
