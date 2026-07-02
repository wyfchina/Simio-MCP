from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any


REQUIRED_TEMPLATE_FIELDS = (
    "template_id",
    "template_version",
    "source_model_path",
    "supported_tables",
    "expected_outputs",
    "time_unit_policy",
    "known_limitations",
    "validation_checklist",
)


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _as_str_list(value: Any) -> list[str]:
    return [str(item) for item in _as_list(value) if item not in (None, "")]


def _template_key(record: dict[str, Any]) -> str:
    template_id = str(record.get("template_id") or "")
    version = str(record.get("template_version") or "")
    return f"{template_id}@{version}" if version else template_id


def _merge_template(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = {key: deepcopy(value) for key, value in base.items() if key != "versions"}
    for key, value in override.items():
        merged[key] = deepcopy(value)
    return merged


def _iter_templates(template_registry: dict[str, Any] | None) -> list[dict[str, Any]]:
    registry = template_registry or {}
    raw_templates = registry.get("templates", registry)
    if isinstance(raw_templates, list):
        candidates = [item for item in raw_templates if isinstance(item, dict)]
    elif isinstance(raw_templates, dict):
        candidates = []
        for key, value in raw_templates.items():
            if not isinstance(value, dict):
                continue
            record = deepcopy(value)
            record.setdefault("template_id", key)
            candidates.append(record)
    else:
        candidates = []

    records: list[dict[str, Any]] = []
    for candidate in candidates:
        versions = candidate.get("versions")
        if isinstance(versions, dict):
            for version, override in versions.items():
                if isinstance(override, dict):
                    merged = _merge_template(candidate, override)
                    merged.setdefault("template_version", str(version))
                    records.append(normalize_template_record(merged))
        else:
            records.append(normalize_template_record(candidate))
    return records


def normalize_template_record(record: dict[str, Any]) -> dict[str, Any]:
    normalized = deepcopy(record)
    normalized["template_id"] = str(normalized.get("template_id") or normalized.get("id") or "")
    normalized["template_version"] = str(normalized.get("template_version") or normalized.get("version") or "")
    normalized["source_model_path"] = str(normalized.get("source_model_path") or normalized.get("sourceModelPath") or "")
    normalized["supported_tables"] = _as_str_list(normalized.get("supported_tables") or normalized.get("supportedTables"))
    normalized["expected_outputs"] = _as_str_list(normalized.get("expected_outputs") or normalized.get("expectedOutputs"))
    normalized["known_limitations"] = _as_str_list(normalized.get("known_limitations") or normalized.get("knownLimitations"))
    normalized["validation_checklist"] = _as_str_list(normalized.get("validation_checklist") or normalized.get("validationChecklist"))
    time_unit_policy = normalized.get("time_unit_policy") or normalized.get("timeUnitPolicy") or {}
    normalized["time_unit_policy"] = time_unit_policy if isinstance(time_unit_policy, dict) else {"policy": str(time_unit_policy)}
    if "result_mapping_id" not in normalized and "mapping_id" in normalized:
        normalized["result_mapping_id"] = normalized["mapping_id"]
    if "result_mapping" in normalized and not isinstance(normalized["result_mapping"], dict):
        normalized["result_mapping"] = {}
    return normalized


def select_template(
    template_registry: dict[str, Any] | None,
    *,
    template_id: str | None = None,
    template_version: str | None = None,
    model_id: str | None = None,
    mapping_id: str | None = None,
) -> tuple[str | None, dict[str, Any] | None, list[str]]:
    records = _iter_templates(template_registry)
    warnings: list[str] = []
    requested_id = template_id or model_id or mapping_id
    if not records:
        return None, None, warnings

    matches = records
    if requested_id:
        matches = [
            record
            for record in records
            if requested_id in {record.get("template_id"), record.get("model_id"), record.get("result_mapping_id"), _template_key(record)}
        ]
    if template_version:
        matches = [record for record in matches if record.get("template_version") == template_version]
    if not matches:
        warnings.append(f"Template registry did not contain a matching template for id={requested_id!r} version={template_version!r}.")
        return requested_id, None, warnings
    if len(matches) > 1 and not template_version:
        warnings.append(f"Multiple template versions matched {requested_id!r}; selected {matches[0].get('template_version')!r}.")
    selected = matches[0]
    return _template_key(selected), selected, warnings


def template_public(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "template_id": record.get("template_id"),
        "template_version": record.get("template_version"),
        "source_model_path": record.get("source_model_path"),
        "supported_tables": list(record.get("supported_tables", [])),
        "expected_outputs": list(record.get("expected_outputs", [])),
        "time_unit_policy": deepcopy(record.get("time_unit_policy", {})),
        "known_limitations": list(record.get("known_limitations", [])),
        "validation_checklist": list(record.get("validation_checklist", [])),
        "result_mapping_id": record.get("result_mapping_id"),
        "process_capabilities": deepcopy(record.get("process_capabilities", []))
        if isinstance(record.get("process_capabilities"), list)
        else [],
        "process_fragments": deepcopy(record.get("process_fragments", []))
        if isinstance(record.get("process_fragments"), list)
        else [],
    }


def list_templates(template_registry: dict[str, Any] | None) -> dict[str, Any]:
    records = _iter_templates(template_registry)
    return {
        "schema": "simio.template_registry.v1",
        "template_count": len(records),
        "templates": [template_public(record) for record in records],
    }


def get_template(template_registry: dict[str, Any] | None, template_id: str, template_version: str | None = None) -> dict[str, Any]:
    selected_key, record, warnings = select_template(template_registry, template_id=template_id, template_version=template_version)
    if record is None:
        return {"found": False, "template_key": selected_key, "warnings": warnings}
    return {"found": True, "template_key": selected_key, "template": template_public(record), "warnings": warnings}


def validate_template_record(record: dict[str, Any] | None) -> dict[str, Any]:
    if record is None:
        return {"status": "not_configured", "missing_required_fields": list(REQUIRED_TEMPLATE_FIELDS), "warnings": []}
    missing = [field for field in REQUIRED_TEMPLATE_FIELDS if record.get(field) in (None, "", [], {})]
    return {
        "status": "valid" if not missing else "incomplete",
        "missing_required_fields": missing,
        "warnings": [f"Template registry record is missing required field: {field}" for field in missing],
    }


def validate_template_against_artifacts(
    record: dict[str, Any] | None,
    *,
    result_path: Path,
    source_model_path: str | Path | None,
    extracted: dict[str, Any],
) -> dict[str, Any]:
    base = validate_template_record(record)
    checks: list[dict[str, Any]] = []
    if record is None:
        return {**base, "checks": checks}

    expected_source = str(record.get("source_model_path") or "")
    actual_source = str(source_model_path or "")
    if expected_source:
        checks.append(
            {
                "name": "source_model_path",
                "status": "matched" if not actual_source or _same_path(expected_source, actual_source) else "mismatch",
                "expected": expected_source,
                "actual": actual_source or None,
            }
        )

    available_tables = _available_table_names(result_path, extracted)
    for table in record.get("supported_tables", []):
        checks.append({"name": "supported_table", "table": table, "status": "found" if table in available_tables else "not_found"})
    for output in record.get("expected_outputs", []):
        checks.append({"name": "expected_output", "output": output, "status": "found" if output in available_tables else "not_found"})

    if base["status"] == "incomplete":
        status = "incomplete"
    elif any(check.get("status") in {"mismatch", "not_found"} for check in checks):
        status = "partial"
    else:
        status = "validated"
    return {**base, "status": status, "checks": checks}


def _same_path(expected: str, actual: str) -> bool:
    try:
        return Path(expected).resolve(strict=False) == Path(actual).resolve(strict=False)
    except OSError:
        return expected == actual


def _available_table_names(result_path: Path, extracted: dict[str, Any]) -> set[str]:
    names: set[str] = set()
    for table in extracted.get("xml_result_tables", []):
        name = table.get("table") or table.get("name")
        if name:
            names.add(str(name).removesuffix(".xml"))
    for database in extracted.get("sqlite_tables", []):
        for table in database.get("tables", []):
            table_name = str(table.get("name") or "")
            names.add(table_name)
            if table_name.startswith("Table_") and "_States_" in table_name:
                names.add(table_name[len("Table_"):].split("_States_", 1)[0])
    try:
        import zipfile

        with zipfile.ZipFile(result_path) as archive:
            for name in archive.namelist():
                if "/TableData/" in name and name.lower().endswith(".xml"):
                    names.add(Path(name).stem)
    except Exception:
        pass
    return names
