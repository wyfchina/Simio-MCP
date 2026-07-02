from __future__ import annotations

import json
import sqlite3
import zipfile
from pathlib import Path

from jsonschema import validate

from simio_mcp.package import generate_simulation_evidence


def test_generated_simulation_evidence_matches_schema(tmp_path: Path) -> None:
    db_path = tmp_path / "TableStates.sqlite"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            create table Table_ManufacturingOrdersOutput_States_PlanValues (
                ScheduledResource text,
                ScheduledStartTime text,
                ScheduledEndTime text,
                ScheduledQuantity real
            )
            """
        )
        conn.execute(
            "insert into Table_ManufacturingOrdersOutput_States_PlanValues values (?, ?, ?, ?)",
            ("Machine1", "2026-01-01 08:00:00", "2026-01-01 09:00:00", 1.0),
        )

    result_model = tmp_path / "result.spfx"
    with zipfile.ZipFile(result_model, "w") as archive:
        archive.write(db_path, "Results/Model/TableStates.sqlite")

    schema = json.loads(Path("schemas/simulation-evidence-v1.schema.json").read_text(encoding="utf-8"))
    evidence = generate_simulation_evidence(result_model, model_id="schema-test")

    validate(evidence, schema)


def test_versioned_evidence_examples_match_schema() -> None:
    schema = json.loads(Path("schemas/simulation-evidence-v1.schema.json").read_text(encoding="utf-8"))
    for example in sorted(Path("schemas/examples").glob("simulation-evidence-v1-*.json")):
        validate(json.loads(example.read_text(encoding="utf-8")), schema)
