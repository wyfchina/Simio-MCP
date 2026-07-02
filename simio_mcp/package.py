from __future__ import annotations

import json
import sqlite3
import zipfile
import csv
import hashlib
import math
import re
from io import StringIO
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from .metrics import record_artifact_decode, record_parse_duration
from .native_decoders import native_decoder_attempts
from .templates import select_template, template_public, validate_template_against_artifacts
from .experiment_rules import normalize_experiment_results as normalize_experiment_results_with_rules


@dataclass(frozen=True)
class PackageEntry:
    name: str
    size: int


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _read_xml_rows(raw: bytes) -> dict[str, Any]:
    try:
        root = ElementTree.fromstring(raw)
    except ElementTree.ParseError as exc:
        return {"parse_error": str(exc), "row_count": None, "fields": []}

    rows = []
    fields: set[str] = set()
    for element in root.iter():
        name = _local_name(element.tag).lower()
        if name in {"row", "record"}:
            rows.append(element)
            fields.update(element.attrib.keys())
            for child in element:
                fields.add(_local_name(child.tag))

    if not rows:
        for element in root:
            if list(element) or element.attrib:
                rows.append(element)
                fields.update(element.attrib.keys())
                for child in element:
                    fields.add(_local_name(child.tag))

    return {
        "root": _local_name(root.tag),
        "row_count": len(rows),
        "fields": sorted(fields),
    }


def _table_entry_name(model_name: str, table_name: str) -> str:
    clean_model = model_name.strip("/")
    clean_table = table_name[:-4] if table_name.lower().endswith(".xml") else table_name
    return f"Models/{clean_model}/TableData/{clean_table}.xml"


def _row_properties(row: ElementTree.Element) -> dict[str, str]:
    values: dict[str, str] = {}
    properties = next((child for child in row if _local_name(child.tag) == "Properties"), None)
    if properties is not None:
        for prop in properties:
            if _local_name(prop.tag) == "Property":
                name = prop.attrib.get("Name")
                if name:
                    values[name] = prop.text or ""
    for key, value in row.attrib.items():
        values.setdefault(key, value)
    for child in row:
        name = _local_name(child.tag)
        if name != "Properties" and len(child) == 0 and child.text is not None:
            values.setdefault(name, child.text)
    return values


def _find_rows(root: ElementTree.Element) -> list[ElementTree.Element]:
    rows = [element for element in root.iter() if _local_name(element.tag).lower() in {"row", "record"}]
    if rows:
        return rows
    return [element for element in root if list(element) or element.attrib]


def _matches(row: dict[str, str], where: dict[str, Any]) -> bool:
    for key, expected in where.items():
        actual = row.get(key)
        if isinstance(expected, list):
            if actual not in {str(item) for item in expected}:
                return False
        elif actual != str(expected):
            return False
    return True


def _set_row_property(row: ElementTree.Element, field: str, value: Any, allow_add: bool) -> bool:
    text = str(value)
    properties = next((child for child in row if _local_name(child.tag) == "Properties"), None)
    if properties is not None:
        for prop in properties:
            if _local_name(prop.tag) == "Property" and prop.attrib.get("Name") == field:
                prop.text = text
                return True
        if allow_add:
            prop = ElementTree.SubElement(properties, "Property")
            prop.set("Name", field)
            prop.text = text
            return True
        return False
    if field in row.attrib:
        row.set(field, text)
        return True
    for child in row:
        if _local_name(child.tag) == field and len(child) == 0:
            child.text = text
            return True
    if allow_add:
        child = ElementTree.SubElement(row, field)
        child.text = text
        return True
    return False


def _make_property_row(values: dict[str, Any]) -> ElementTree.Element:
    row = ElementTree.Element("Row")
    properties = ElementTree.SubElement(row, "Properties")
    for key, value in values.items():
        prop = ElementTree.SubElement(properties, "Property")
        prop.set("Name", str(key))
        prop.text = "" if value is None else str(value)
    return row


def _read_csv_like(path: Path, delimiter: str | None = None) -> list[dict[str, Any]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        sample = handle.read(4096)
        handle.seek(0)
        dialect = csv.Sniffer().sniff(sample) if delimiter is None and sample else csv.excel
        if delimiter is not None:
            dialect.delimiter = delimiter
        return [dict(row) for row in csv.DictReader(handle, dialect=dialect)]


def _read_xlsx(path: Path, sheet_name: str | None = None) -> list[dict[str, Any]]:
    try:
        from openpyxl import load_workbook  # type: ignore
    except ImportError as exc:
        raise RuntimeError("openpyxl is required to import .xlsx files in this environment.") from exc

    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = workbook[sheet_name] if sheet_name else workbook[workbook.sheetnames[0]]
        rows = list(sheet.iter_rows(values_only=True))
        if not rows:
            return []
        headers = [str(value).strip() if value is not None else "" for value in rows[0]]
        records = []
        for raw_row in rows[1:]:
            record = {
                header: value
                for header, value in zip(headers, raw_row)
                if header
            }
            if any(value not in (None, "") for value in record.values()):
                records.append(record)
        return records
    finally:
        workbook.close()


def read_tabular_file(path: str | Path, sheet_name: str | None = None) -> list[dict[str, Any]]:
    source = Path(path)
    suffix = source.suffix.lower()
    if suffix == ".csv":
        return _read_csv_like(source, delimiter=",")
    if suffix == ".tsv":
        return _read_csv_like(source, delimiter="\t")
    if suffix in {".xlsx", ".xlsm"}:
        return _read_xlsx(source, sheet_name=sheet_name)
    raise ValueError(f"Unsupported import file type: {source.suffix}")


def read_table(
    model_path: str | Path,
    table_name: str,
    model_name: str = "Model",
    limit: int = 50,
    where: dict[str, Any] | None = None,
) -> dict[str, Any]:
    path = Path(model_path)
    entry_name = _table_entry_name(model_name, table_name)
    result: dict[str, Any] = {
        "model_path": str(path),
        "model_name": model_name,
        "table_name": table_name,
        "entry_name": entry_name,
        "exists": path.exists(),
        "rows": [],
        "row_count": 0,
        "matched_count": 0,
        "warnings": [],
    }
    if not path.exists():
        result["warnings"].append("Model path does not exist.")
        return result
    try:
        with zipfile.ZipFile(path) as archive:
            if entry_name not in archive.namelist():
                result["warnings"].append(f"Table entry was not found: {entry_name}")
                return result
            root = ElementTree.fromstring(archive.read(entry_name))
            rows = [_row_properties(row) for row in _find_rows(root)]
            result["row_count"] = len(rows)
            matched = [row for row in rows if _matches(row, where or {})]
            result["matched_count"] = len(matched)
            result["rows"] = matched[: max(0, limit)]
            fields = sorted({key for row in rows for key in row})
            result["fields"] = fields
    except Exception as exc:
        result["warnings"].append(f"Table read failed: {type(exc).__name__}: {exc}")
    return result


def update_table_rows(
    source_model_path: str | Path,
    output_model_path: str | Path,
    table_name: str,
    updates: list[dict[str, Any]],
    model_name: str = "Model",
    allow_add_fields: bool = False,
    overwrite: bool = False,
) -> dict[str, Any]:
    source = Path(source_model_path)
    output = Path(output_model_path)
    entry_name = _table_entry_name(model_name, table_name)
    result: dict[str, Any] = {
        "source_model_path": str(source),
        "output_model_path": str(output),
        "model_name": model_name,
        "table_name": table_name,
        "entry_name": entry_name,
        "updated_rows": 0,
        "updates_applied": [],
        "warnings": [],
    }
    if not source.exists():
        result["warnings"].append("Source model path does not exist.")
        return result
    if not updates:
        result["warnings"].append("No updates were supplied.")
        return result
    if output.exists() and not overwrite:
        result["warnings"].append("Output model path already exists. Pass overwrite=true when policy allows replacement.")
        result["error_code"] = "SIMIO_MCP_OUTPUT_EXISTS"
        result["ok"] = False
        return result

    output.parent.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(source, "r") as src:
            if entry_name not in src.namelist():
                result["warnings"].append(f"Table entry was not found: {entry_name}")
                return result
            root = ElementTree.fromstring(src.read(entry_name))
            rows = _find_rows(root)
            for update in updates:
                where = update.get("where") or {}
                set_values = update.get("set") or {}
                if not isinstance(where, dict) or not isinstance(set_values, dict) or not set_values:
                    result["warnings"].append(f"Skipped invalid update: {update}")
                    continue
                matched_indexes = []
                for idx, row in enumerate(rows):
                    before = _row_properties(row)
                    if not _matches(before, where):
                        continue
                    changed_fields = []
                    for field, value in set_values.items():
                        if _set_row_property(row, str(field), value, allow_add_fields):
                            changed_fields.append(str(field))
                    if changed_fields:
                        matched_indexes.append(idx)
                        result["updated_rows"] += 1
                result["updates_applied"].append(
                    {
                        "where": deepcopy(where),
                        "set": deepcopy(set_values),
                        "matched_rows": len(matched_indexes),
                        "row_indexes": matched_indexes[:50],
                    }
                )

            xml_bytes = ElementTree.tostring(root, encoding="utf-8", xml_declaration=False)
            with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as dst:
                for info in src.infolist():
                    data = xml_bytes if info.filename == entry_name else src.read(info.filename)
                    new_info = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                    new_info.compress_type = zipfile.ZIP_DEFLATED
                    new_info.external_attr = info.external_attr
                    dst.writestr(new_info, data)
        result["output_exists"] = output.exists()
    except Exception as exc:
        result["warnings"].append(f"Table update failed: {type(exc).__name__}: {exc}")
    return result


def import_table_from_file(
    source_model_path: str | Path,
    output_model_path: str | Path,
    table_name: str,
    import_file_path: str | Path,
    model_name: str = "Model",
    sheet_name: str | None = None,
    mode: str = "replace",
    required_fields: list[str] | None = None,
    overwrite: bool = False,
    max_import_file_bytes: int | None = None,
    max_rows: int | None = None,
) -> dict[str, Any]:
    source = Path(source_model_path)
    output = Path(output_model_path)
    import_file = Path(import_file_path)
    entry_name = _table_entry_name(model_name, table_name)
    result: dict[str, Any] = {
        "source_model_path": str(source),
        "output_model_path": str(output),
        "import_file_path": str(import_file),
        "model_name": model_name,
        "table_name": table_name,
        "entry_name": entry_name,
        "mode": mode,
        "imported_rows": 0,
        "warnings": [],
    }
    if mode not in {"replace", "append"}:
        result["warnings"].append("mode must be replace or append.")
        return result
    if not source.exists():
        result["warnings"].append("Source model path does not exist.")
        return result
    if not import_file.exists():
        result["warnings"].append("Import file path does not exist.")
        return result
    if output.exists() and not overwrite:
        result["warnings"].append("Output model path already exists. Pass overwrite=true when policy allows replacement.")
        result["error_code"] = "SIMIO_MCP_OUTPUT_EXISTS"
        result["ok"] = False
        return result
    if max_import_file_bytes is not None and import_file.stat().st_size > max_import_file_bytes:
        result["warnings"].append("Import file exceeds configured maximum size.")
        result["error_code"] = "SIMIO_MCP_LIMIT_EXCEEDED"
        result["ok"] = False
        return result

    try:
        records = read_tabular_file(import_file, sheet_name=sheet_name)
        if max_rows is not None and len(records) > max_rows:
            result["warnings"].append("Imported row count exceeds configured maximum.")
            result["error_code"] = "SIMIO_MCP_LIMIT_EXCEEDED"
            result["ok"] = False
            return result
        required = required_fields or []
        missing_required = [
            field
            for field in required
            if any(str(record.get(field, "")).strip() == "" for record in records)
        ]
        if missing_required:
            result["warnings"].append(f"Required fields contain blanks: {missing_required}")
            return result
        output.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(source, "r") as src:
            if entry_name not in src.namelist():
                result["warnings"].append(f"Table entry was not found: {entry_name}")
                return result
            root = ElementTree.fromstring(src.read(entry_name))
            if mode == "replace":
                for child in list(root):
                    root.remove(child)
            for record in records:
                root.append(_make_property_row(record))
            xml_bytes = ElementTree.tostring(root, encoding="utf-8", xml_declaration=False)
            with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as dst:
                for info in src.infolist():
                    data = xml_bytes if info.filename == entry_name else src.read(info.filename)
                    new_info = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                    new_info.compress_type = zipfile.ZIP_DEFLATED
                    new_info.external_attr = info.external_attr
                    dst.writestr(new_info, data)
        result["imported_rows"] = len(records)
        result["output_exists"] = output.exists()
        result["fields"] = sorted({key for record in records for key in record})
    except Exception as exc:
        result["warnings"].append(f"Table import failed: {type(exc).__name__}: {exc}")
    return result


def inspect_runtime_logs(model_path: str | Path, max_table_rows: int = 5) -> dict[str, Any]:
    started = datetime.now(timezone.utc)
    path = Path(model_path)
    result: dict[str, Any] = {
        "model_path": str(path),
        "exists": path.exists(),
        "logs": [],
        "stats": [],
        "table_states": [],
        "queue_semantics": {"coverage": "not_detected"},
        "wip_semantics": {"coverage": "not_detected"},
        "station_content_semantics": {"coverage": "not_detected"},
        "decoder_attempts": [],
        "coverage": [],
        "warnings": [],
    }
    if not path.exists():
        result["warnings"].append("Model path does not exist.")
        return result
    try:
        extracted = extract_results(path, max_rows=max_table_rows)
        with zipfile.ZipFile(path) as archive:
            for info in archive.infolist():
                lower = info.filename.lower()
                if lower.startswith("results/") or lower.startswith("planresults/"):
                    if lower.endswith(".log"):
                        decoded = _decode_resource_log_artifact(archive.read(info.filename), max_table_rows)
                        record_artifact_decode("log", bool(decoded.get("decoded")), decoded.get("format"))
                        attempts = native_decoder_attempts("log", decoded.get("format"))
                        result["decoder_attempts"].extend(attempts)
                        result["logs"].append({"name": info.filename, "size": info.file_size, **decoded})
                    elif lower.endswith(".stats"):
                        decoded = _decode_stats_artifact(archive.read(info.filename), max_table_rows)
                        record_artifact_decode("stats", bool(decoded.get("decoded")), decoded.get("format"))
                        attempts = native_decoder_attempts("stats", decoded.get("format"))
                        result["decoder_attempts"].extend(attempts)
                        result["stats"].append({"name": info.filename, "size": info.file_size, **decoded})
                    elif lower.endswith(".sqlite"):
                        result["table_states"].append({"name": info.filename, "size": info.file_size})
        result["sqlite_tables"] = extracted.get("sqlite_tables", [])
        result["coverage"] = extracted.get("coverage", [])
        result["warnings"].extend(extracted.get("warnings", []))
        if result["logs"]:
            if any(item.get("decoded") for item in result["logs"]):
                result["coverage"].append("Runtime .log files were decoded when exported in a supported text format.")
            else:
                result["coverage"].append("Runtime .log files were found but are not decoded by this tool.")
        if result["stats"]:
            if any(item.get("decoded") for item in result["stats"]):
                result["coverage"].append("Runtime .stats files were decoded when exported in a supported SQLite or text format.")
            else:
                result["coverage"].append("Runtime .stats files were found but are not decoded by this tool.")
        flow_semantics = _runtime_flow_semantics(extracted, result, {})
        result["queue_semantics"] = flow_semantics["queue_semantics"]
        result["wip_semantics"] = flow_semantics["wip_semantics"]
        result["station_content_semantics"] = flow_semantics["station_content_semantics"]
    except Exception as exc:
        result["warnings"].append(f"Runtime log inspection failed: {type(exc).__name__}: {exc}")
    finally:
        duration_ms = (datetime.now(timezone.utc) - started).total_seconds() * 1000
        record_parse_duration("inspect_runtime_logs", duration_ms)
    return result


def _short_hash(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=True, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]


def _parse_datetime(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    text = str(value).strip()
    if text.endswith("Z"):
        text = f"{text[:-1]}+00:00"
    text = re.sub(r"(\.\d{6})\d+", r"\1", text)
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _safe_float_value(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _safe_int_value(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _decode_text(raw: bytes) -> str | None:
    for encoding in ("utf-8-sig", "utf-16", "latin-1"):
        try:
            text = raw.decode(encoding)
        except UnicodeDecodeError:
            continue
        stripped = text.strip("\ufeff\r\n\t ")
        if not stripped:
            return None
        if "\x00" in stripped:
            return None
        printable = sum(1 for char in stripped if char.isprintable() or char in "\r\n\t")
        if printable / max(len(stripped), 1) >= 0.95:
            return stripped
    return None


def _parse_delimited_text(text: str, max_rows: int) -> list[dict[str, str]]:
    lines = [line for line in text.splitlines() if line.strip()]
    if len(lines) < 2:
        return []
    sample = "\n".join(lines[:10])
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t;|")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(StringIO("\n".join(lines)), dialect=dialect)
    if not reader.fieldnames:
        return []
    rows = []
    for row in reader:
        rows.append({str(key): value for key, value in row.items() if key is not None})
        if len(rows) >= max_rows:
            break
    return rows


def _metric_key(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(value or "").strip().lower()).strip("_")


def _stats_metrics(rows: list[dict[str, Any]]) -> dict[str, float]:
    metrics: dict[str, float] = {}
    for row in rows:
        lowered = {_metric_key(key): value for key, value in row.items()}
        metric_name = lowered.get("metric") or lowered.get("name") or lowered.get("statistic") or lowered.get("kpi")
        value = (
            lowered.get("value")
            or lowered.get("average")
            or lowered.get("mean")
            or lowered.get("final_value")
            or lowered.get("result")
        )
        number = _safe_float_value(value)
        if metric_name and number is not None:
            metrics[_metric_key(metric_name)] = number
    return metrics


def _decode_stats_artifact(raw: bytes, max_rows: int) -> dict[str, Any]:
    if raw.startswith(b"SQLite format 3\x00"):
        temp_db = Path.cwd() / ".tmp_simio_stats.sqlite"
        temp_db.write_bytes(raw)
        try:
            with sqlite3.connect(temp_db) as conn:
                tables = [row[0] for row in conn.execute("select name from sqlite_master where type='table' order by name")]
                samples = []
                metrics: dict[str, float] = {}
                for table in tables[:100]:
                    columns = [row[1] for row in conn.execute(f'pragma table_info("{table}")')]
                    rows = conn.execute(f'select * from "{table}" limit ?', (max_rows,)).fetchall()
                    sample = [dict(zip(columns, row)) for row in rows]
                    metrics.update(_stats_metrics(sample))
                    samples.append({"name": table, "row_count": len(sample), "sample": sample})
                return {"decoded": True, "format": "sqlite", "tables": tables[:100], "table_samples": samples, "metrics": metrics}
        finally:
            try:
                temp_db.unlink()
            except OSError:
                pass
    text = _decode_text(raw)
    if text is None:
        return {"decoded": False, "format": "binary_unsupported"}
    rows = _parse_delimited_text(text, max_rows)
    metrics = _stats_metrics(rows)
    if not rows and not metrics:
        return {"decoded": False, "format": "text_unstructured", "preview": text[:200]}
    return {
        "decoded": True,
        "format": "text_delimited",
        "row_count": len(rows),
        "sample": rows[:max_rows],
        "metrics": metrics,
    }


def _row_value(row: dict[str, Any], *names: str) -> Any:
    keyed = {_metric_key(key): value for key, value in row.items()}
    for name in names:
        key = _metric_key(name)
        value = keyed.get(key)
        if value in (None, ""):
            value = keyed.get(key.replace("_", ""))
        if value not in (None, ""):
            return value
    return None


def _resource_log_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    state_minutes: dict[str, float] = {}
    resource_minutes: dict[tuple[str, str], float] = {}
    for row in rows:
        resource = str(_row_value(row, "resource", "resource_name", "object", "object_name") or "unknown")
        state = _metric_key(_row_value(row, "state", "resource_state", "status") or "unknown")
        duration = _safe_float_value(_row_value(row, "duration_minutes", "minutes", "duration"))
        if duration is None:
            start = _parse_datetime(_row_value(row, "start", "start_time", "starttime"))
            end = _parse_datetime(_row_value(row, "end", "end_time", "endtime"))
            duration = _duration_minutes(start, end)
        if duration is None:
            continue
        normalized_state = "busy" if "busy" in state or "processing" in state else state
        normalized_state = "blocked" if "blocked" in normalized_state else normalized_state
        normalized_state = "starved" if "starved" in normalized_state else normalized_state
        state_minutes[normalized_state] = state_minutes.get(normalized_state, 0.0) + duration
        key = (resource, normalized_state)
        resource_minutes[key] = resource_minutes.get(key, 0.0) + duration

    total = sum(state_minutes.values())
    busy = state_minutes.get("busy", 0.0)
    resource_rows = [
        {"resource": resource, "state": state, "minutes": minutes}
        for (resource, state), minutes in sorted(resource_minutes.items(), key=lambda item: (item[0][0], item[0][1]))
    ]
    return {
        "state_minutes": [{"state": state, "minutes": minutes} for state, minutes in sorted(state_minutes.items())],
        "resource_state_minutes": resource_rows,
        "busy_time": busy if total else None,
        "blocked_time": state_minutes.get("blocked") if total else None,
        "starved_time": state_minutes.get("starved") if total else None,
        "resource_utilization": (busy / total) if total else None,
    }


def _decode_resource_log_artifact(raw: bytes, max_rows: int) -> dict[str, Any]:
    text = _decode_text(raw)
    if text is None:
        return {"decoded": False, "format": "binary_unsupported"}
    rows = _parse_delimited_text(text, max_rows)
    if not rows:
        return {"decoded": False, "format": "text_unstructured", "preview": text[:200]}
    return {
        "decoded": True,
        "format": "text_delimited",
        "row_count": len(rows),
        "sample": rows[:max_rows],
        "summary": _resource_log_summary(rows),
    }


def _find_sqlite_table(summary: dict[str, Any], name_fragment: str) -> dict[str, Any] | None:
    candidates: list[dict[str, Any]] = []
    for database in summary.get("sqlite_tables", []):
        for table in database.get("tables", []):
            if name_fragment in table.get("name", "") and table.get("row_count", 0) > 0:
                candidates.append(table)
    if not candidates:
        return None

    def priority(table: dict[str, Any]) -> tuple[int, str]:
        name = table.get("name", "")
        if "PlanValues" in name:
            return (0, name)
        if "InteractiveValues" in name:
            return (1, name)
        return (2, name)

    return sorted(candidates, key=priority)[0]


def _read_mapping_rows(model_path: Path, table_name: str, model_name: str, limit: int = 10000) -> list[dict[str, Any]]:
    table = read_table(model_path, table_name, model_name=model_name, limit=limit)
    return list(table.get("rows", []))


def _resolve_row_reference(raw_value: Any, rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    index = _safe_int_value(raw_value)
    if index is None or index < 0 or index >= len(rows):
        return None
    return rows[index]


def _duration_minutes(start: datetime | None, end: datetime | None) -> float | None:
    if start is None or end is None:
        return None
    return (end - start).total_seconds() / 60


def _operation_kpis(output_table: dict[str, Any] | None) -> dict[str, Any]:
    if not output_table:
        return {
            "scheduled_operation_count": None,
            "first_scheduled_start": None,
            "last_scheduled_end": None,
            "makespan_minutes": None,
            "total_scheduled_quantity": None,
            "resource_operation_counts": [],
            "top_loaded_resources": [],
        }

    rows = list(output_table.get("sample", []))
    starts = [_parse_datetime(row.get("ScheduledStartTime")) for row in rows]
    ends = [_parse_datetime(row.get("ScheduledEndTime")) for row in rows]
    starts = [value for value in starts if value is not None]
    ends = [value for value in ends if value is not None]
    first_start = min(starts) if starts else None
    last_end = max(ends) if ends else None
    quantities = [_safe_float_value(row.get("ScheduledQuantity")) for row in rows]
    quantities = [value for value in quantities if value is not None]
    resources: dict[str, int] = {}
    resource_minutes: dict[str, float] = {}
    total_scheduled_minutes = 0.0
    for row in rows:
        resource = str(row.get("ScheduledResource") or "").strip()
        if resource:
            resources[resource] = resources.get(resource, 0) + 1
            minutes = _duration_minutes(
                _parse_datetime(row.get("ScheduledStartTime")),
                _parse_datetime(row.get("ScheduledEndTime")),
            )
            if minutes is not None:
                total_scheduled_minutes += minutes
                resource_minutes[resource] = resource_minutes.get(resource, 0.0) + minutes
    resource_counts = [
        {"resource": resource, "operation_count": count}
        for resource, count in sorted(resources.items(), key=lambda item: (-item[1], item[0]))
    ]
    resource_scheduled_minutes = [
        {"resource": resource, "scheduled_minutes": minutes}
        for resource, minutes in sorted(resource_minutes.items(), key=lambda item: (-item[1], item[0]))
    ]
    makespan_minutes = None
    if first_start is not None and last_end is not None:
        makespan_minutes = (last_end - first_start).total_seconds() / 60

    return {
        "scheduled_operation_count": output_table.get("row_count"),
        "first_scheduled_start": first_start.isoformat() if first_start else None,
        "last_scheduled_end": last_end.isoformat() if last_end else None,
        "makespan_minutes": makespan_minutes,
        "total_scheduled_quantity": sum(quantities) if quantities else None,
        "total_scheduled_processing_minutes": total_scheduled_minutes if resource_minutes else None,
        "resource_operation_counts": resource_counts,
        "top_loaded_resources": resource_counts[:5],
        "resource_scheduled_minutes": resource_scheduled_minutes,
        "top_loaded_resources_by_scheduled_minutes": resource_scheduled_minutes[:5],
    }


def _selected_mapping(
    result_mappings: dict[str, Any] | None,
    *,
    mapping_id: str | None,
    model_id: str | None,
    template_version: str | None,
) -> tuple[str | None, dict[str, Any]]:
    mappings = result_mappings or {}
    selected_id = mapping_id or model_id or template_version
    if selected_id and isinstance(mappings.get(selected_id), dict):
        return selected_id, dict(mappings[selected_id])
    if isinstance(mappings.get("default"), dict):
        return "default", dict(mappings["default"])
    return selected_id, {}


def _mapping_value(mapping: dict[str, Any], section: str, key: str, default: str) -> str:
    section_map = mapping.get(section, {})
    if isinstance(section_map, dict):
        return str(section_map.get(key, default))
    return default


def _field_aliases(mapping: dict[str, Any]) -> dict[str, str]:
    fields = mapping.get("fields", {})
    return {canonical: str(actual) for canonical, actual in fields.items()} if isinstance(fields, dict) else {}


def _canonicalize_row(row: dict[str, Any], aliases: dict[str, str]) -> dict[str, Any]:
    canonical = dict(row)
    for canonical_name, actual_name in aliases.items():
        if actual_name in row and canonical_name not in canonical:
            canonical[canonical_name] = row[actual_name]
    return canonical


def _canonicalize_table(table: dict[str, Any] | None, aliases: dict[str, str]) -> dict[str, Any] | None:
    if table is None or not aliases:
        return table
    copied = deepcopy(table)
    copied["sample"] = [_canonicalize_row(row, aliases) for row in copied.get("sample", [])]
    return copied


def _canonicalize_rows(rows: list[dict[str, Any]], aliases: dict[str, str]) -> list[dict[str, Any]]:
    if not aliases:
        return rows
    return [_canonicalize_row(row, aliases) for row in rows]


def _runtime_resource_kpis(runtime: dict[str, Any]) -> dict[str, Any]:
    merged: dict[str, Any] = {
        "resource_utilization": None,
        "busy_time": None,
        "blocked_time": None,
        "starved_time": None,
        "resource_state_minutes": [],
    }
    state_rows = []
    for log in runtime.get("logs", []):
        summary = log.get("summary") if isinstance(log, dict) else None
        if not isinstance(summary, dict):
            continue
        state_rows.extend(summary.get("resource_state_minutes", []))
        for key in ("busy_time", "blocked_time", "starved_time"):
            value = summary.get(key)
            if value is not None:
                merged[key] = (merged.get(key) or 0.0) + value
    total_state_minutes = 0.0
    busy = 0.0
    for row in state_rows:
        minutes = _safe_float_value(row.get("minutes"))
        if minutes is None:
            continue
        total_state_minutes += minutes
        if row.get("state") == "busy":
            busy += minutes
    if total_state_minutes:
        merged["resource_utilization"] = busy / total_state_minutes
    merged["resource_state_minutes"] = state_rows
    return merged


def _runtime_stats_metrics(runtime: dict[str, Any]) -> dict[str, Any]:
    metrics: dict[str, Any] = {}
    for stats in runtime.get("stats", []):
        if isinstance(stats, dict) and isinstance(stats.get("metrics"), dict):
            metrics.update(stats["metrics"])
    return metrics


def _mapping_list(mapping: dict[str, Any], section: str, key: str, defaults: list[str]) -> list[str]:
    section_map = mapping.get(section, {})
    raw = section_map.get(key) if isinstance(section_map, dict) else None
    if raw is None:
        raw = mapping.get(key)
    if raw is None:
        return defaults
    if isinstance(raw, str):
        return [raw]
    if isinstance(raw, list):
        return [str(item) for item in raw]
    return defaults


def _semantic_summary(values: list[float]) -> dict[str, Any] | None:
    if not values:
        return None
    return {
        "observation_count": len(values),
        "mean": sum(values) / len(values),
        "min": min(values),
        "max": max(values),
    }


def _semantic_coverage(has_values: bool, has_candidates: bool, has_undecoded: bool = False) -> str:
    if has_values:
        return "decoded"
    if has_candidates or has_undecoded:
        return "detected_not_decoded" if has_undecoded else "partial"
    return "not_detected"


def _row_metric_values(rows: list[dict[str, Any]], field_names: list[str]) -> list[float]:
    values = []
    for row in rows:
        value = _safe_float_value(_row_value(row, *field_names))
        if value is not None:
            values.append(value)
    return values


def _semantic_sources_from_sqlite(extracted: dict[str, Any], table_fragments: list[str]) -> list[dict[str, Any]]:
    fragments = [_metric_key(fragment) for fragment in table_fragments]
    sources = []
    for database in extracted.get("sqlite_tables", []):
        for table in database.get("tables", []):
            table_key = _metric_key(table.get("name"))
            if any(fragment and fragment in table_key for fragment in fragments):
                sources.append(
                    {
                        "source_type": "table_states_sqlite",
                        "database": database.get("name"),
                        "table": table.get("name"),
                        "rows": list(table.get("sample", [])),
                    }
                )
    return sources


def _semantic_sources_from_stats(runtime: dict[str, Any]) -> list[dict[str, Any]]:
    sources = []
    for stats in runtime.get("stats", []):
        if not isinstance(stats, dict) or not stats.get("decoded"):
            continue
        rows = list(stats.get("sample", []))
        for sample in stats.get("table_samples", []):
            if isinstance(sample, dict):
                rows.extend(sample.get("sample", []))
        if rows or isinstance(stats.get("metrics"), dict):
            sources.append(
                {
                    "source_type": "stats",
                    "artifact": stats.get("name"),
                    "rows": rows,
                    "metrics": stats.get("metrics") if isinstance(stats.get("metrics"), dict) else {},
                }
            )
    return sources


def _metric_values(metrics: dict[str, Any], *needles: str) -> list[float]:
    values = []
    needle_keys = [_metric_key(needle) for needle in needles]
    for key, value in metrics.items():
        metric_key = _metric_key(key)
        if all(needle in metric_key for needle in needle_keys):
            number = _safe_float_value(value)
            if number is not None:
                values.append(number)
    return values


def _runtime_flow_semantics(extracted: dict[str, Any], runtime: dict[str, Any], mapping: dict[str, Any]) -> dict[str, Any]:
    queue_tables = _mapping_list(mapping, "queue_semantics", "queue_tables", ["queue"])
    wip_tables = _mapping_list(mapping, "queue_semantics", "wip_tables", ["wip", "work_in_process", "number_in_system"])
    station_tables = _mapping_list(mapping, "queue_semantics", "station_content_tables", ["station_content", "stationcontent"])

    queue_sources = _semantic_sources_from_sqlite(extracted, queue_tables)
    wip_sources = _semantic_sources_from_sqlite(extracted, wip_tables)
    station_sources = _semantic_sources_from_sqlite(extracted, station_tables)
    stats_sources = _semantic_sources_from_stats(runtime)

    queue_length_values: list[float] = []
    queue_time_values: list[float] = []
    wip_values: list[float] = []
    station_values: list[float] = []
    queue_source_names = []
    wip_source_names = []
    station_source_names = []

    for source in queue_sources:
        rows = source["rows"]
        queue_length_values.extend(_row_metric_values(rows, ["queue_length", "average_queue_length", "number_in_queue", "items_in_queue", "length"]))
        queue_time_values.extend(_row_metric_values(rows, ["queue_time", "average_queue_time", "time_in_queue", "wait_time", "waiting_time", "minutes_waiting"]))
        queue_source_names.append(source.get("table"))
    for source in wip_sources:
        rows = source["rows"]
        wip_values.extend(_row_metric_values(rows, ["wip", "average_wip", "work_in_process", "number_in_system", "contents", "content"]))
        wip_source_names.append(source.get("table"))
    for source in station_sources:
        rows = source["rows"]
        station_values.extend(_row_metric_values(rows, ["station_content", "average_station_content", "contents", "content", "number_in_station"]))
        station_source_names.append(source.get("table"))

    for source in stats_sources:
        rows = source.get("rows", [])
        metrics = source.get("metrics", {})
        queue_length_values.extend(_row_metric_values(rows, ["queue_length", "average_queue_length", "number_in_queue"]))
        queue_time_values.extend(_row_metric_values(rows, ["queue_time", "average_queue_time", "time_in_queue", "wait_time"]))
        wip_values.extend(_row_metric_values(rows, ["wip", "average_wip", "work_in_process", "number_in_system"]))
        station_values.extend(_row_metric_values(rows, ["station_content", "average_station_content", "number_in_station"]))
        queue_length_values.extend(_metric_values(metrics, "queue", "length"))
        queue_time_values.extend(_metric_values(metrics, "queue", "time"))
        wip_values.extend(_metric_values(metrics, "wip"))
        station_values.extend(_metric_values(metrics, "station", "content"))
        if rows or metrics:
            queue_source_names.append(source.get("artifact"))
            wip_source_names.append(source.get("artifact"))
            station_source_names.append(source.get("artifact"))

    undecoded_stats = any(isinstance(item, dict) and not item.get("decoded") for item in runtime.get("stats", []))
    queue_has_values = bool(queue_length_values or queue_time_values)
    return {
        "queue_semantics": {
            "coverage": _semantic_coverage(queue_has_values, bool(queue_sources), undecoded_stats),
            "sources": sorted({str(source) for source in queue_source_names if source}),
            "queue_length": _semantic_summary(queue_length_values),
            "queue_time_minutes": _semantic_summary(queue_time_values),
            "note": "Station-content metrics are not reported as queue length unless a queue-specific source is present.",
        },
        "wip_semantics": {
            "coverage": _semantic_coverage(bool(wip_values), bool(wip_sources), undecoded_stats),
            "sources": sorted({str(source) for source in wip_source_names if source}),
            "wip": _semantic_summary(wip_values),
            "curve_sample": [{"index": index, "wip": value} for index, value in enumerate(wip_values[:100])],
        },
        "station_content_semantics": {
            "coverage": _semantic_coverage(bool(station_values), bool(station_sources), undecoded_stats),
            "sources": sorted({str(source) for source in station_source_names if source}),
            "station_content": _semantic_summary(station_values),
        },
    }


def _semantic_schedule_evidence(
    output_table: dict[str, Any] | None,
    order_rows: list[dict[str, Any]],
    routing_rows: list[dict[str, Any]],
    order_state_table: dict[str, Any] | None,
) -> dict[str, Any]:
    output_rows = list(output_table.get("sample", [])) if output_table else []
    resolved_operations = []
    unresolved_orders = 0
    unresolved_routings = 0
    routing_counts: dict[tuple[str, str, str], int] = {}
    order_last_end: dict[str, datetime] = {}

    for row in output_rows:
        order = _resolve_row_reference(row.get("OrderId"), order_rows)
        routing = _resolve_row_reference(row.get("RoutingKey"), routing_rows)
        if order is None and row.get("OrderId") not in (None, ""):
            unresolved_orders += 1
        if routing is None and row.get("RoutingKey") not in (None, ""):
            unresolved_routings += 1

        start = _parse_datetime(row.get("ScheduledStartTime"))
        end = _parse_datetime(row.get("ScheduledEndTime"))
        duration = _duration_minutes(start, end)
        order_id = (order or {}).get("OrderId") or row.get("OrderId")
        routing_key = (routing or {}).get("RoutingKey") or row.get("RoutingKey")
        material_name = (routing or {}).get("MaterialName") or (order or {}).get("MaterialName")
        sequence = (routing or {}).get("Sequence")
        if routing_key or material_name or sequence:
            key = (str(routing_key or ""), str(material_name or ""), str(sequence or ""))
            routing_counts[key] = routing_counts.get(key, 0) + 1
        if order_id and end is not None:
            order_key = str(order_id)
            if order_key not in order_last_end or end > order_last_end[order_key]:
                order_last_end[order_key] = end

        resolved_operations.append(
            {
                "row_index": row.get("__RowIndex"),
                "order_index": row.get("OrderId"),
                "order_id": order_id,
                "customer": (order or {}).get("Customer"),
                "order_material": (order or {}).get("MaterialName"),
                "routing_index": row.get("RoutingKey"),
                "routing_key": routing_key,
                "routing_material": (routing or {}).get("MaterialName"),
                "sequence": sequence,
                "scheduled_resource": row.get("ScheduledResource"),
                "scheduled_start": start.isoformat() if start else row.get("ScheduledStartTime"),
                "scheduled_end": end.isoformat() if end else row.get("ScheduledEndTime"),
                "scheduled_quantity": _safe_float_value(row.get("ScheduledQuantity")),
                "scheduled_duration_minutes": duration,
            }
        )

    order_states = list(order_state_table.get("sample", [])) if order_state_table else []
    order_delivery = _order_delivery_kpis(order_rows, order_states, order_last_end)
    routing_operation_counts = [
        {
            "routing_key": routing_key,
            "material_name": material_name,
            "sequence": sequence,
            "operation_count": count,
        }
        for (routing_key, material_name, sequence), count in sorted(
            routing_counts.items(),
            key=lambda item: (-item[1], item[0][1], item[0][2], item[0][0]),
        )
    ]

    return {
        "resolved_operation_count": len(resolved_operations),
        "resolved_operations_sample": resolved_operations[:25],
        "routing_operation_counts": routing_operation_counts,
        "top_routing_operations": routing_operation_counts[:10],
        "order_delivery": order_delivery,
        "unresolved_reference_counts": {
            "orders": unresolved_orders,
            "routings": unresolved_routings,
        },
    }


def _order_delivery_kpis(
    order_rows: list[dict[str, Any]],
    order_states: list[dict[str, Any]],
    order_last_end: dict[str, datetime],
) -> dict[str, Any]:
    shipped = 0
    on_time = 0
    late = 0
    total_lateness = 0.0
    max_lateness = 0.0
    late_orders = []

    for index, order in enumerate(order_rows):
        order_id = str(order.get("OrderId") or index)
        due = _parse_datetime(order.get("DueDate"))
        state = next(
            (
                row
                for row in order_states
                if _safe_int_value(row.get("__RowIndex")) == index
            ),
            {},
        )
        ship = _parse_datetime(state.get("ShipDate")) or order_last_end.get(order_id)
        if ship is None:
            continue
        shipped += 1
        lateness = 0.0
        if due is not None:
            lateness = max(0.0, (ship - due).total_seconds() / 60)
        if lateness > 0:
            late += 1
            late_orders.append(
                {
                    "order_id": order_id,
                    "customer": order.get("Customer"),
                    "material_name": order.get("MaterialName"),
                    "due_date": due.isoformat() if due else order.get("DueDate"),
                    "ship_date": ship.isoformat(),
                    "lateness_minutes": lateness,
                }
            )
        else:
            on_time += 1
        total_lateness += lateness
        max_lateness = max(max_lateness, lateness)

    return {
        "order_count": len(order_rows) if order_rows else None,
        "orders_with_ship_date": shipped,
        "on_time_order_count": on_time,
        "late_order_count": late,
        "total_lateness_minutes": total_lateness if shipped else None,
        "max_lateness_minutes": max_lateness if shipped else None,
        "average_lateness_minutes": (total_lateness / shipped) if shipped else None,
        "late_orders_sample": late_orders[:10],
    }


def generate_simulation_evidence(
    result_model_path: str | Path,
    source_model_path: str | Path | None = None,
    scenario_model_path: str | Path | None = None,
    model_id: str | None = None,
    model_name: str = "Model",
    template_version: str | None = None,
    run_id: str | None = None,
    scenario_id: str | None = None,
    external_refs: dict[str, Any] | None = None,
    template_id: str | None = None,
    mapping_id: str | None = None,
    result_mappings: dict[str, Any] | None = None,
    template_registry: dict[str, Any] | None = None,
    max_rows: int = 5000,
) -> dict[str, Any]:
    started = datetime.now(timezone.utc)
    result_path = Path(result_model_path)
    extracted = extract_results(result_path, max_rows=max_rows)
    runtime = inspect_runtime_logs(result_path, max_table_rows=min(max(max_rows, 100), 10000))
    warnings = list(extracted.get("warnings", [])) + list(runtime.get("warnings", []))
    selected_template_key, template_record, template_warnings = select_template(
        template_registry,
        template_id=template_id,
        template_version=template_version,
        model_id=model_id,
        mapping_id=mapping_id,
    )
    if template_record is not None:
        model_id = model_id or str(template_record.get("template_id") or "")
        template_version = template_version or str(template_record.get("template_version") or "")
        source_model_path = source_model_path or template_record.get("source_model_path")
        mapping_id = mapping_id or template_record.get("result_mapping_id")

    selected_mapping_id, mapping = _selected_mapping(
        result_mappings,
        mapping_id=mapping_id,
        model_id=model_id,
        template_version=template_version,
    )
    if template_record is not None and isinstance(template_record.get("result_mapping"), dict):
        mapping = {**mapping, **template_record["result_mapping"]}
        selected_mapping_id = selected_mapping_id or selected_template_key
    template_validation = validate_template_against_artifacts(
        template_record,
        result_path=result_path,
        source_model_path=source_model_path,
        extracted=extracted,
    )
    warnings.extend(template_warnings)
    warnings.extend(template_validation.get("warnings", []))
    aliases = _field_aliases(mapping)
    output_table_name = _mapping_value(mapping, "tables", "output_table", "ManufacturingOrdersOutput")
    resource_table_name = _mapping_value(mapping, "tables", "resource_state_table", "Table_Resources_States")
    order_state_table_name = _mapping_value(mapping, "tables", "order_state_table", "Table_ManufacturingOrders_States")
    order_table_name = _mapping_value(mapping, "tables", "orders_table", "ManufacturingOrders")
    routing_table_name = _mapping_value(mapping, "tables", "routings_table", "Routings")

    output_table = _canonicalize_table(_find_sqlite_table(extracted, output_table_name), aliases)
    operation_kpis = _operation_kpis(output_table)

    resource_table = _canonicalize_table(_find_sqlite_table(extracted, resource_table_name), aliases)
    order_state_table = _canonicalize_table(_find_sqlite_table(extracted, order_state_table_name), aliases)
    order_rows = _canonicalize_rows(_read_mapping_rows(result_path, order_table_name, model_name), aliases)
    routing_rows = _canonicalize_rows(_read_mapping_rows(result_path, routing_table_name, model_name), aliases)
    semantic = _semantic_schedule_evidence(output_table, order_rows, routing_rows, order_state_table)
    order_delivery = semantic["order_delivery"]
    decoded_logs = any(item.get("decoded") for item in runtime.get("logs", []))
    decoded_stats = any(item.get("decoded") for item in runtime.get("stats", []))
    resource_runtime_kpis = _runtime_resource_kpis(runtime)
    stats_metrics = _runtime_stats_metrics(runtime)
    flow_semantics = _runtime_flow_semantics(extracted, runtime, mapping)
    queue_semantics = flow_semantics["queue_semantics"]
    wip_semantics = flow_semantics["wip_semantics"]
    station_content_semantics = flow_semantics["station_content_semantics"]
    coverage = {
        "xml_result_tables": bool(extracted.get("xml_result_tables")),
        "table_states_sqlite": bool(extracted.get("sqlite_tables")),
        "manufacturing_orders_output": "parsed" if output_table else "unavailable",
        "resource_state_table": "parsed" if resource_table else "unavailable",
        "order_references": "parsed" if order_rows else "unavailable",
        "routing_references": "parsed" if routing_rows else "unavailable",
        "order_delivery": "parsed" if order_delivery.get("orders_with_ship_date") else "unavailable",
        "resource_load_from_schedule": "parsed" if operation_kpis.get("resource_scheduled_minutes") else "unavailable",
        "resource_logs": "decoded" if decoded_logs else ("detected_not_decoded" if runtime.get("logs") else "not_detected"),
        "stats": "decoded" if decoded_stats else ("detected_not_decoded" if runtime.get("stats") else "not_detected"),
        "queue_semantics": queue_semantics.get("coverage", "not_detected"),
        "wip_semantics": wip_semantics.get("coverage", "not_detected"),
        "station_content": station_content_semantics.get("coverage", "not_detected"),
    }
    unavailable_kpis = []
    if coverage["resource_logs"] == "decoded":
        pass
    elif coverage["resource_logs"] == "detected_not_decoded":
        unavailable_kpis.extend(["resource_utilization", "busy_time", "starved_time", "blocked_time"])
    else:
        unavailable_kpis.append("resource_utilization")
    if coverage["stats"] != "decoded":
        if coverage["stats"] == "detected_not_decoded":
            unavailable_kpis.append("throughput_statistics")
        if coverage["queue_semantics"] != "decoded":
            unavailable_kpis.append("queue_time")
        if coverage["wip_semantics"] != "decoded":
            unavailable_kpis.append("wip_curve")
    if coverage["queue_semantics"] != "decoded":
        unavailable_kpis.append("queue_length")
    if coverage["station_content"] != "decoded":
        unavailable_kpis.append("station_content")

    if not result_path.exists():
        conclusion = "result_unavailable"
    elif warnings:
        conclusion = "available_with_warnings"
    elif output_table:
        conclusion = "feasible_with_available_evidence"
    else:
        conclusion = "result_available_without_business_output"

    evidence_seed = {
        "run_id": run_id,
        "scenario_id": scenario_id,
        "result_model_path": str(result_path),
        "model_id": model_id,
        "external_refs": external_refs or {},
    }
    headline = "Simulation result is available."
    scheduled_count = operation_kpis.get("scheduled_operation_count")
    if scheduled_count:
        headline = f"Simulation produced {scheduled_count} scheduled operation row(s)."
    if conclusion.endswith("warnings"):
        headline += " Review warnings before treating the evidence as release-ready."

    result = {
        "schema": "simio.simulation_evidence.v1",
        "evidence_id": f"sim_evd_{_short_hash(evidence_seed)}",
        "source": "simio",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "context": {
            "run_id": run_id,
            "scenario_id": scenario_id,
            "external_refs": external_refs or {},
            "template_id": template_record.get("template_id") if template_record else template_id,
            "template_version": template_record.get("template_version") if template_record else template_version,
            "template_key": selected_template_key,
            "mapping_id": selected_mapping_id,
        },
        "model_ref": {
            "model_id": model_id,
            "model_name": model_name,
            "template_version": template_version,
            "template_id": template_record.get("template_id") if template_record else template_id,
        },
        "artifacts": {
            "source_model_path": str(source_model_path) if source_model_path else None,
            "scenario_model_path": str(scenario_model_path) if scenario_model_path else None,
            "result_model_path": str(result_path),
        },
        "status": {
            "result_model_exists": result_path.exists(),
            "result_parsed": bool(extracted.get("coverage")),
            "business_output_parsed": output_table is not None,
            "semantic_output_parsed": bool(order_rows or routing_rows or order_delivery.get("orders_with_ship_date")),
            "template_registry_status": template_validation.get("status"),
        },
        "feasibility": {
            "conclusion": conclusion,
            "reasons": warnings[:10],
        },
        "kpis": {
            **operation_kpis,
            "order_count": order_delivery.get("order_count"),
            "orders_with_ship_date": order_delivery.get("orders_with_ship_date"),
            "on_time_order_count": order_delivery.get("on_time_order_count"),
            "late_order_count": order_delivery.get("late_order_count"),
            "total_lateness_minutes": order_delivery.get("total_lateness_minutes"),
            "max_lateness_minutes": order_delivery.get("max_lateness_minutes"),
            "average_lateness_minutes": order_delivery.get("average_lateness_minutes"),
            "top_routing_operations": semantic.get("top_routing_operations", []),
            "resource_state_row_count": resource_table.get("row_count") if resource_table else None,
            "resource_utilization": resource_runtime_kpis.get("resource_utilization"),
            "busy_time": resource_runtime_kpis.get("busy_time"),
            "blocked_time": resource_runtime_kpis.get("blocked_time"),
            "starved_time": resource_runtime_kpis.get("starved_time"),
            "resource_state_minutes": resource_runtime_kpis.get("resource_state_minutes", []),
            "throughput_statistics": stats_metrics or None,
            "queue_length": queue_semantics.get("queue_length"),
            "queue_time_minutes": queue_semantics.get("queue_time_minutes"),
            "wip_curve": wip_semantics.get("curve_sample") or None,
            "wip_statistics": wip_semantics.get("wip"),
            "station_content": station_content_semantics.get("station_content"),
            "unavailable": sorted(set(unavailable_kpis)),
        },
        "coverage": coverage,
        "semantic_evidence": {
            **semantic,
            "queue_semantics": queue_semantics,
            "wip_semantics": wip_semantics,
            "station_content_semantics": station_content_semantics,
            "template_validation": template_validation,
        },
        "warnings": warnings,
        "business_summary": {
            "headline": headline,
            "recommended_action": "Review warnings and unavailable KPI coverage before business release."
            if warnings or unavailable_kpis
            else "Evidence is ready for downstream business review.",
        },
        "raw_evidence_summary": {
            "xml_result_table_count": len(extracted.get("xml_result_tables", [])),
            "sqlite_database_count": len(extracted.get("sqlite_tables", [])),
            "runtime_log_count": len(runtime.get("logs", [])),
            "runtime_stats_count": len(runtime.get("stats", [])),
            "decoded_runtime_log_count": sum(1 for item in runtime.get("logs", []) if item.get("decoded")),
            "decoded_runtime_stats_count": sum(1 for item in runtime.get("stats", []) if item.get("decoded")),
            "native_decoder_attempt_count": len(runtime.get("decoder_attempts", [])),
            "selected_output_table": output_table.get("name") if output_table else None,
            "template": template_public(template_record) if template_record else None,
            "mapping": {
                "mapping_id": selected_mapping_id,
                "output_table": output_table_name,
                "orders_table": order_table_name,
                "routings_table": routing_table_name,
            },
        },
    }
    duration_ms = (datetime.now(timezone.utc) - started).total_seconds() * 1000
    record_parse_duration("generate_simulation_evidence", duration_ms)
    return result


def inspect_schedule_artifacts(model_path: str | Path) -> dict[str, Any]:
    path = Path(model_path)
    result: dict[str, Any] = {
        "model_path": str(path),
        "exists": path.exists(),
        "artifacts": [],
        "warnings": [],
        "supported_updates": [],
    }
    if not path.exists():
        result["warnings"].append("Model path does not exist.")
        return result
    keywords = ("schedule", "calendar", "daypattern", "workperiod", "work")
    try:
        with zipfile.ZipFile(path) as archive:
            for info in archive.infolist():
                lower = info.filename.lower()
                if any(keyword in lower for keyword in keywords):
                    result["artifacts"].append({"name": info.filename, "size": info.file_size})
        result["supported_updates"].append("Use simio_update_table_rows for schedule-related model tables when the schedule is represented as TableData XML.")
        if not result["artifacts"]:
            result["warnings"].append("No obvious schedule/calendar package entries were found. Schedules may be embedded in Project.xml or model object properties.")
    except Exception as exc:
        result["warnings"].append(f"Schedule inspection failed: {type(exc).__name__}: {exc}")
    return result


def object_modeling_capabilities() -> dict[str, Any]:
    return {
        "supported": True,
        "available_api_surfaces": [
            "IIntelligentObjects.CreateObject(typeName, FacilityLocation)",
            "IIntelligentObjects.CreateLink(typeName, fromNode, toNode, locations)",
        ],
        "supported_operations": [
            "create_node/create_object with object_type or node_type such as BasicNode, TransferNode, Server",
            "create_path/create_link with link_type such as Path between existing node names",
        ],
        "safety_boundary": "The source .spfx is never modified. Structural changes are saved to a derived output_model_path and can optionally be reloaded by the Simio API for validation. Model-specific Process logic, routing tables, and Desktop visual QA are still separate evidence.",
    }


def inspect_spfx(model_path: str | Path, include_table_details: bool = True) -> dict[str, Any]:
    path = Path(model_path)
    result: dict[str, Any] = {
        "model_path": str(path),
        "exists": path.exists(),
        "is_spfx": path.suffix.lower() == ".spfx",
        "package_readable": False,
        "entries": [],
        "models": [],
        "tables": [],
        "results": [],
        "warnings": [],
    }
    if not path.exists():
        result["warnings"].append("Model path does not exist.")
        return result

    try:
        with zipfile.ZipFile(path) as archive:
            entries = [PackageEntry(i.filename, i.file_size) for i in archive.infolist()]
            result["package_readable"] = True
            result["entries"] = [{"name": e.name, "size": e.size} for e in entries]
            result["models"] = sorted(
                {e.name.split("/")[1] for e in entries if e.name.startswith("Models/") and len(e.name.split("/")) > 2}
            )
            table_entries = [e for e in entries if "/TableData/" in e.name and e.name.lower().endswith(".xml")]
            result["tables"] = [{"name": e.name, "size": e.size} for e in table_entries]
            result["results"] = [
                {"name": e.name, "size": e.size}
                for e in entries
                if e.name.startswith("Results/") or "/Results/" in e.name or e.name.lower().endswith(".stats")
            ]
            if include_table_details:
                details = []
                for entry in table_entries[:200]:
                    details.append({"name": entry.name, **_read_xml_rows(archive.read(entry.name))})
                result["table_details"] = details
    except zipfile.BadZipFile:
        result["warnings"].append("File is not a readable zip-style .spfx package.")
    except Exception as exc:
        result["warnings"].append(f"Package inspection failed: {type(exc).__name__}: {exc}")
    return result


def list_model_packages(directory: str | Path = "model", recursive: bool = False) -> dict[str, Any]:
    root = Path(directory)
    result: dict[str, Any] = {
        "directory": str(root),
        "exists": root.exists(),
        "recursive": recursive,
        "packages": [],
        "package_count": 0,
        "warnings": [],
    }
    if not root.exists():
        result["warnings"].append("Directory does not exist.")
        return result
    if not root.is_dir():
        result["warnings"].append("Path is not a directory.")
        return result

    pattern = "**/*.spfx" if recursive else "*.spfx"
    for package_path in sorted(root.glob(pattern)):
        inspected = inspect_spfx(package_path, include_table_details=False)
        result["packages"].append(
            {
                "path": str(package_path),
                "name": package_path.name,
                "size": package_path.stat().st_size,
                "package_readable": inspected.get("package_readable", False),
                "models": inspected.get("models", []),
                "tables": inspected.get("tables", []),
                "table_count": len(inspected.get("tables", [])),
                "results": inspected.get("results", []),
                "result_count": len(inspected.get("results", [])),
                "warnings": inspected.get("warnings", []),
            }
        )
    result["package_count"] = len(result["packages"])
    return result


def extract_results(model_path: str | Path, max_rows: int = 25) -> dict[str, Any]:
    path = Path(model_path)
    summary: dict[str, Any] = {
        "model_path": str(path),
        "exists": path.exists(),
        "xml_result_tables": [],
        "sqlite_tables": [],
        "coverage": [],
        "warnings": [],
    }
    if not path.exists():
        summary["warnings"].append("Result model path does not exist.")
        return summary

    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            xml_entries = [
                i for i in infos
                if i.filename.lower().endswith(".xml")
                and (i.filename.startswith("Results/") or "/TableData/" in i.filename)
            ]
            for info in xml_entries[:200]:
                detail = _read_xml_rows(archive.read(info.filename))
                if detail.get("row_count"):
                    summary["xml_result_tables"].append({"name": info.filename, "size": info.file_size, **detail})

            sqlite_entries = [i for i in infos if i.filename.lower().endswith(".sqlite")]
            for info in sqlite_entries[:20]:
                db_bytes = archive.read(info.filename)
                temp_db = Path.cwd() / ".tmp_simio_table_states.sqlite"
                temp_db.write_bytes(db_bytes)
                try:
                    with sqlite3.connect(temp_db) as conn:
                        tables = [
                            row[0]
                            for row in conn.execute(
                                "select name from sqlite_master where type='table' order by name"
                            ).fetchall()
                        ]
                        table_summaries = []
                        for table in tables[:100]:
                            count = conn.execute(f'select count(*) from "{table}"').fetchone()[0]
                            sample = []
                            if count and max_rows > 0:
                                columns = [r[1] for r in conn.execute(f'pragma table_info("{table}")').fetchall()]
                                rows = conn.execute(f'select * from "{table}" limit ?', (max_rows,)).fetchall()
                                sample = [dict(zip(columns, row)) for row in rows]
                            table_summaries.append({"name": table, "row_count": count, "sample": sample})
                        summary["sqlite_tables"].append({"name": info.filename, "tables": table_summaries})
                finally:
                    try:
                        temp_db.unlink()
                    except OSError:
                        pass

        if summary["sqlite_tables"]:
            summary["coverage"].append("Runtime table states were found.")
        if summary["xml_result_tables"]:
            summary["coverage"].append("Populated XML result tables were found.")
        if not summary["coverage"]:
            summary["coverage"].append("No populated XML result tables or SQLite table states were found.")
    except Exception as exc:
        summary["warnings"].append(f"Result extraction failed: {type(exc).__name__}: {exc}")
    return summary


def compare_summaries(scenarios: list[dict[str, Any]]) -> dict[str, Any]:
    comparison: dict[str, Any] = {"scenario_count": len(scenarios), "scenarios": [], "differences": [], "warnings": []}
    for idx, scenario in enumerate(scenarios, start=1):
        name = scenario.get("name") or scenario.get("scenario") or f"scenario_{idx}"
        result = scenario.get("result", scenario)
        xml_count = len(result.get("xml_result_tables", []))
        sqlite_table_count = sum(len(db.get("tables", [])) for db in result.get("sqlite_tables", []))
        comparison["scenarios"].append(
            {
                "name": name,
                "xml_result_table_count": xml_count,
                "sqlite_table_count": sqlite_table_count,
                "coverage": result.get("coverage", []),
                "warnings": result.get("warnings", []),
            }
        )

    if len(comparison["scenarios"]) >= 2:
        baseline = comparison["scenarios"][0]
        for scenario in comparison["scenarios"][1:]:
            comparison["differences"].append(
                {
                    "name": scenario["name"],
                    "xml_result_table_count_delta": scenario["xml_result_table_count"] - baseline["xml_result_table_count"],
                    "sqlite_table_count_delta": scenario["sqlite_table_count"] - baseline["sqlite_table_count"],
                }
            )
    else:
        comparison["warnings"].append("At least two scenarios are needed for comparison.")
    return comparison


def _replication_values(item: dict[str, Any], objective_key: str) -> list[float]:
    values = []
    replications = item.get("replications", [])
    if isinstance(replications, list):
        for replication in replications:
            if isinstance(replication, dict):
                value = _safe_float_value(replication.get(objective_key) or replication.get("value"))
            else:
                value = _safe_float_value(replication)
            if value is not None:
                values.append(value)
    direct = _safe_float_value(item.get(objective_key))
    if direct is not None and not values:
        values.append(direct)
    kpis = item.get("kpis")
    if isinstance(kpis, dict):
        value = _safe_float_value(kpis.get(objective_key))
        if value is not None and not values:
            values.append(value)
    return values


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
    return normalize_experiment_results_with_rules(
        experiments,
        objective_key=objective_key,
        objective_sense=objective_sense,
        baseline_id=baseline_id,
        result_mapping=result_mapping,
        response_registry=response_registry,
        confidence_rule=confidence_rule,
        multi_objective=multi_objective,
        business_thresholds=business_thresholds,
    )


def validate_structural_semantics(
    model_path: str | Path,
    *,
    object_names: list[str] | None = None,
    from_node: str | None = None,
    to_node: str | None = None,
) -> dict[str, Any]:
    path = Path(model_path)
    names = [name for name in (object_names or []) if name]
    names.extend([name for name in [from_node, to_node] if name])
    names = sorted(set(str(name) for name in names if str(name).strip()))
    result = {
        "model_path": str(path),
        "exists": path.exists(),
        "checked_names": names,
        "connected_to_routing": False,
        "references": [],
        "caveats": [],
    }
    if not path.exists():
        result["caveats"].append("Model path does not exist.")
        return result
    if not names:
        result["caveats"].append("No object or node names were provided for semantic validation.")
        return result
    try:
        with zipfile.ZipFile(path) as archive:
            for info in archive.infolist():
                lower = info.filename.lower()
                if not lower.endswith((".xml", ".txt", ".csv")):
                    continue
                if not ("/tabledata/" in lower or "process" in lower or "routing" in lower or lower.startswith("models/")):
                    continue
                text = _decode_text(archive.read(info.filename))
                if text is None:
                    continue
                for name in names:
                    if name in text:
                        result["references"].append({"name": name, "artifact": info.filename})
        result["connected_to_routing"] = any(
            "routing" in item["artifact"].lower() or "/tabledata/" in item["artifact"].lower()
            for item in result["references"]
        )
        if not result["connected_to_routing"]:
            result["caveats"].append(
                "Created objects or nodes were not found in routing/process table artifacts; treat the structure as visually present but semantically unconnected until model logic references it."
            )
    except Exception as exc:
            result["caveats"].append(f"Structural semantic validation failed: {type(exc).__name__}: {exc}")
    return result


def _desktop_check(check_id: str, label: str, status: str, **extra: Any) -> dict[str, Any]:
    return {"id": check_id, "label": label, "status": status, **extra}


def _merge_desktop_rules(*rules: dict[str, Any] | None) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for rule in rules:
        if isinstance(rule, dict):
            for key, value in rule.items():
                if isinstance(value, dict) and isinstance(merged.get(key), dict):
                    merged[key] = {**merged[key], **value}
                elif isinstance(value, list) and isinstance(merged.get(key), list):
                    merged[key] = [*merged[key], *value]
                else:
                    merged[key] = deepcopy(value)
    return merged


def _package_text_entries(path: Path) -> tuple[dict[str, str], list[str]]:
    texts: dict[str, str] = {}
    warnings: list[str] = []
    try:
        with zipfile.ZipFile(path) as archive:
            for info in archive.infolist():
                lower = info.filename.lower()
                if not lower.endswith((".xml", ".txt", ".csv")):
                    continue
                text = _decode_text(archive.read(info.filename))
                if text is not None:
                    texts[info.filename] = text
    except Exception as exc:
        warnings.append(f"Package text scan failed: {type(exc).__name__}: {exc}")
    return texts, warnings


def _table_rows_from_archive(archive: zipfile.ZipFile, model_name: str, table_name: str) -> tuple[list[dict[str, str]], str | None]:
    entry_name = _table_entry_name(model_name, table_name)
    if entry_name not in archive.namelist():
        return [], entry_name
    root = ElementTree.fromstring(archive.read(entry_name))
    return [_row_properties(row) for row in _find_rows(root)], entry_name


def _field_has_unit(raw_text: str, field: str, expected_unit: str) -> bool:
    pattern = re.compile(
        rf"Name\s*=\s*['\"]{re.escape(field)}['\"][^>]*(Units?|Unit)\s*=\s*['\"]{re.escape(expected_unit)}['\"]",
        re.IGNORECASE,
    )
    if pattern.search(raw_text):
        return True
    value_pattern = re.compile(rf"{re.escape(field)}[^<>\n\r]*(\b{re.escape(expected_unit)}\b)", re.IGNORECASE)
    return bool(value_pattern.search(raw_text))


def validate_desktop_readiness(
    model_path: str | Path,
    *,
    model_name: str = "Model",
    template_id: str | None = None,
    validation_rules: dict[str, Any] | None = None,
    template_registry: dict[str, Any] | None = None,
    desktop_probe: dict[str, Any] | None = None,
    headless_result: dict[str, Any] | None = None,
    object_names: list[str] | None = None,
    strict: bool = False,
) -> dict[str, Any]:
    path = Path(model_path)
    template_record = None
    if template_id:
        _template_key, template_record, _template_warnings = select_template(template_registry or {}, template_id=template_id)
    template_rules = template_record.get("desktop_validation") if isinstance(template_record, dict) else None
    rules = _merge_desktop_rules(template_rules, validation_rules)
    checked_objects = sorted(
        set(str(name).strip() for name in (object_names or rules.get("object_names") or []) if str(name).strip())
    )
    result: dict[str, Any] = {
        "schema": "simio.desktop_readiness.v1",
        "model_path": str(path),
        "model_name": model_name,
        "template_id": template_record.get("template_id") if template_record else template_id,
        "exists": path.exists(),
        "desktop_valid": False,
        "status": "failed",
        "checks": [],
        "coverage": {
            "desktop_open": "not_provided",
            "headless_run": "not_provided",
            "process_hooks": "not_configured",
            "object_runtime_semantics": "not_configured",
            "table_design_rules": "not_configured",
        },
        "required_external_evidence": [],
        "warnings": [],
    }
    checks: list[dict[str, Any]] = result["checks"]
    if not path.exists():
        checks.append(_desktop_check("model.exists", "Model path exists.", "fail", evidence={"path": str(path)}))
        result["warnings"].append("Model path does not exist.")
        return result

    inspected = inspect_spfx(path, include_table_details=True)
    checks.append(
        _desktop_check(
            "package.readable",
            "SPFX package is readable.",
            "pass" if inspected.get("package_readable") else "fail",
            evidence={"is_spfx": inspected.get("is_spfx"), "models": inspected.get("models", [])},
        )
    )
    result["warnings"].extend(inspected.get("warnings", []))

    if isinstance(desktop_probe, dict):
        opened = bool(desktop_probe.get("opened") or desktop_probe.get("desktop_opened"))
        design_errors = desktop_probe.get("design_errors")
        no_design_errors = design_errors in (None, [], 0, "0", False)
        status = "pass" if opened and no_design_errors else "fail"
        checks.append(
            _desktop_check(
                "desktop.open_no_design_errors",
                "Simio Desktop opened the model without reported design errors.",
                status,
                evidence={"opened": opened, "design_errors": design_errors},
            )
        )
        result["coverage"]["desktop_open"] = "provided"
    else:
        checks.append(
            _desktop_check(
                "desktop.open_no_design_errors",
                "Simio Desktop open/no-design-error evidence.",
                "needs_external_evidence",
                caveat="Headless/API evidence cannot prove that Simio Desktop opens the model cleanly.",
            )
        )
        result["required_external_evidence"].append("Open the model in Simio Desktop and record that no design errors are reported.")

    if isinstance(headless_result, dict):
        ok = bool(headless_result.get("ok")) and not bool(headless_result.get("allow_design_errors"))
        checks.append(
            _desktop_check(
                "headless.run_without_design_error_tolerance",
                "Headless run completed without design-error tolerance.",
                "pass" if ok else "warn",
                evidence={
                    "ok": headless_result.get("ok"),
                    "allow_design_errors": headless_result.get("allow_design_errors"),
                    "stage": headless_result.get("stage"),
                },
            )
        )
        result["coverage"]["headless_run"] = "provided"
    else:
        checks.append(
            _desktop_check(
                "headless.run_without_design_error_tolerance",
                "Headless run without design-error tolerance.",
                "needs_external_evidence",
                caveat="Provide a run result with allow_design_errors=false before release gating.",
            )
        )

    texts, text_warnings = _package_text_entries(path)
    result["warnings"].extend(text_warnings)
    lower_texts = {name: text.lower() for name, text in texts.items()}

    process_rules = rules.get("required_process_hooks") or rules.get("process_hooks") or []
    if isinstance(process_rules, list) and process_rules:
        result["coverage"]["process_hooks"] = "checked"
        for item in process_rules:
            if isinstance(item, dict):
                process_name = str(item.get("process") or item.get("name") or "").strip()
                source = str(item.get("source") or item.get("trigger") or "").strip()
            else:
                process_name = str(item).strip()
                source = ""
            haystack = "\n".join(lower_texts.values())
            found_process = bool(process_name) and process_name.lower() in haystack
            found_source = not source or source.lower() in haystack
            checks.append(
                _desktop_check(
                    f"process_hook.{process_name or 'unnamed'}",
                    "Process/add-on process hook is referenced in package text.",
                    "pass" if found_process and found_source else "fail",
                    evidence={"process": process_name, "source": source or None, "process_found": found_process, "source_found": found_source},
                )
            )

    all_text = "\n".join(texts.values())
    for name in checked_objects:
        references = [entry for entry, text in texts.items() if name in text]
        routing_refs = [entry for entry in references if "routing" in entry.lower() or "/tabledata/" in entry.lower()]
        process_refs = [entry for entry in references if "process" in entry.lower() or "addon" in entry.lower() or "add-on" in entry.lower()]
        status = "pass" if routing_refs and (process_refs or not strict) else "fail"
        result["coverage"]["object_runtime_semantics"] = "checked"
        checks.append(
            _desktop_check(
                f"object_runtime.{name}",
                "Object/node has package references that can support runtime semantics.",
                status,
                evidence={"name": name, "reference_count": len(references), "routing_references": routing_refs[:20], "process_references": process_refs[:20]},
                caveat=None if process_refs else "No process/add-on reference was found for this object; routing-only semantics may still be incomplete.",
            )
        )

    required_tables = [str(table) for table in rules.get("required_tables", [])] if isinstance(rules.get("required_tables"), list) else []
    required_fields = rules.get("required_fields") if isinstance(rules.get("required_fields"), dict) else {}
    required_units = rules.get("required_units") if isinstance(rules.get("required_units"), dict) else {}
    expression_fields = rules.get("expression_fields") if isinstance(rules.get("expression_fields"), dict) else {}
    table_names = sorted(set([*required_tables, *required_fields.keys(), *required_units.keys(), *expression_fields.keys()]))
    if table_names:
        result["coverage"]["table_design_rules"] = "checked"
        try:
            with zipfile.ZipFile(path) as archive:
                for table in table_names:
                    rows, entry_name = _table_rows_from_archive(archive, model_name, table)
                    table_status = "pass" if entry_name and rows else "fail"
                    checks.append(
                        _desktop_check(
                            f"table.{table}.exists",
                            "Required model table exists and has parseable rows.",
                            table_status,
                            evidence={"table": table, "entry": entry_name, "row_count": len(rows)},
                        )
                    )
                    fields = sorted({key for row in rows for key in row})
                    for field in required_fields.get(table, []):
                        checks.append(
                            _desktop_check(
                                f"table.{table}.field.{field}",
                                "Required table field exists.",
                                "pass" if field in fields else "fail",
                                evidence={"table": table, "field": field, "available_fields": fields[:100]},
                            )
                        )
                    raw_text = archive.read(entry_name).decode("utf-8", "replace") if entry_name in archive.namelist() else ""
                    for field, expected_unit in dict(required_units.get(table, {})).items():
                        has_unit = _field_has_unit(raw_text, str(field), str(expected_unit))
                        checks.append(
                            _desktop_check(
                                f"table.{table}.unit.{field}",
                                "Required field unit policy is visible in table XML.",
                                "pass" if has_unit else "fail",
                                evidence={"table": table, "field": field, "expected_unit": expected_unit},
                            )
                        )
                    for field in expression_fields.get(table, []):
                        blanks = [idx for idx, row in enumerate(rows) if str(row.get(field, "")).strip() == ""]
                        checks.append(
                            _desktop_check(
                                f"table.{table}.expression.{field}",
                                "Expression field is present and nonblank in all rows.",
                                "pass" if field in fields and not blanks else "fail",
                                evidence={"table": table, "field": field, "blank_row_indexes": blanks[:50]},
                            )
                        )
        except Exception as exc:
            checks.append(_desktop_check("table_design_rules.error", "Table design rule validation failed.", "fail", evidence={"error": f"{type(exc).__name__}: {exc}"}))

    failed = [check for check in checks if check["status"] == "fail"]
    needs_external = [check for check in checks if check["status"] == "needs_external_evidence"]
    warnings = [check for check in checks if check["status"] == "warn"]
    result["desktop_valid"] = not failed and not needs_external and result["coverage"]["desktop_open"] == "provided"
    if failed:
        result["status"] = "failed"
    elif needs_external or warnings:
        result["status"] = "partial"
    else:
        result["status"] = "passed"
    if not result["desktop_valid"]:
        result["warnings"].append(
            "This report does not prove Desktop-valid model quality until Simio Desktop open/no-design-error evidence is supplied and all configured design checks pass."
        )
    return result


def to_json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2, default=str)
