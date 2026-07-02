from __future__ import annotations

import sqlite3
import zipfile
from pathlib import Path

from simio_mcp.package import (
    compare_summaries,
    generate_simulation_evidence,
    import_table_from_file,
    inspect_runtime_logs,
    inspect_schedule_artifacts,
    inspect_spfx,
    list_model_packages,
    object_modeling_capabilities,
    normalize_experiment_results,
    read_table,
    update_table_rows,
    validate_desktop_readiness,
    validate_structural_semantics,
)


def test_inspect_spfx_lists_table_details(tmp_path: Path) -> None:
    model = tmp_path / "model.spfx"
    with zipfile.ZipFile(model, "w") as archive:
        archive.writestr("Models/Model/TableData/Orders.xml", "<Rows><Row Id='A'><Qty>2</Qty></Row></Rows>")

    result = inspect_spfx(model)

    assert result["package_readable"] is True
    assert result["models"] == ["Model"]
    assert result["table_details"][0]["row_count"] == 1
    assert "Qty" in result["table_details"][0]["fields"]


def test_compare_summaries_reports_deltas() -> None:
    result = compare_summaries(
        [
            {"name": "base", "result": {"xml_result_tables": [{}], "sqlite_tables": []}},
            {"name": "alt", "result": {"xml_result_tables": [{}, {}], "sqlite_tables": [{"tables": [{}, {}]}]}},
        ]
    )

    assert result["scenario_count"] == 2
    assert result["differences"][0]["xml_result_table_count_delta"] == 1
    assert result["differences"][0]["sqlite_table_count_delta"] == 2


def test_read_and_update_simio_property_table(tmp_path: Path) -> None:
    model = tmp_path / "model.spfx"
    output = tmp_path / "derived.spfx"
    table_xml = (
        "<Fragment><Row><Properties>"
        "<Property Name='OrderId'>A</Property><Property Name='Quantity'>2</Property>"
        "</Properties></Row><Row><Properties>"
        "<Property Name='OrderId'>B</Property><Property Name='Quantity'>3</Property>"
        "</Properties></Row></Fragment>"
    )
    with zipfile.ZipFile(model, "w") as archive:
        archive.writestr("Models/Model/TableData/Orders.xml", table_xml)
        archive.writestr("Project.xml", "<Project />")

    before = read_table(model, "Orders", where={"OrderId": "A"})
    update = update_table_rows(
        model,
        output,
        "Orders",
        [{"where": {"OrderId": "A"}, "set": {"Quantity": "5"}}],
    )
    after = read_table(output, "Orders", where={"OrderId": "A"})
    original = read_table(model, "Orders", where={"OrderId": "A"})

    assert before["rows"][0]["Quantity"] == "2"
    assert update["updated_rows"] == 1
    assert after["rows"][0]["Quantity"] == "5"
    assert original["rows"][0]["Quantity"] == "2"


def test_list_model_packages(tmp_path: Path) -> None:
    model_dir = tmp_path / "model"
    model_dir.mkdir()
    package = model_dir / "demo.spfx"
    with zipfile.ZipFile(package, "w") as archive:
        archive.writestr("Models/Model/TableData/Orders.xml", "<Rows><Row Id='A' /></Rows>")
        archive.writestr("Models/Other/Example.xml", "<Model />")

    result = list_model_packages(model_dir)

    assert result["package_count"] == 1
    assert result["packages"][0]["name"] == "demo.spfx"
    assert "Model" in result["packages"][0]["models"]
    assert result["packages"][0]["table_count"] == 1


def test_import_table_from_csv_replaces_rows(tmp_path: Path) -> None:
    model = tmp_path / "model.spfx"
    output = tmp_path / "imported.spfx"
    csv_path = tmp_path / "orders.csv"
    csv_path.write_text("OrderId,Quantity\nA,10\nB,20\n", encoding="utf-8")
    with zipfile.ZipFile(model, "w") as archive:
        archive.writestr("Models/Model/TableData/Orders.xml", "<Fragment><Row><Properties><Property Name='OrderId'>Old</Property></Properties></Row></Fragment>")

    result = import_table_from_file(model, output, "Orders", csv_path, required_fields=["OrderId", "Quantity"])
    table = read_table(output, "Orders", limit=10)

    assert result["imported_rows"] == 2
    assert [row["OrderId"] for row in table["rows"]] == ["A", "B"]
    assert table["rows"][1]["Quantity"] == "20"


def test_runtime_log_and_schedule_inspection(tmp_path: Path) -> None:
    model = tmp_path / "result.spfx"
    with zipfile.ZipFile(model, "w") as archive:
        archive.writestr("Results/Model/ResourceUsage.log", b"binary")
        archive.writestr("Results/Model/Interactive_Results.stats", b"stats")
        archive.writestr("Models/Model/TableData/WorkSchedules.xml", "<Fragment />")

    logs = inspect_runtime_logs(model)
    schedules = inspect_schedule_artifacts(model)
    capabilities = object_modeling_capabilities()

    assert logs["logs"][0]["name"] == "Results/Model/ResourceUsage.log"
    assert logs["stats"][0]["name"] == "Results/Model/Interactive_Results.stats"
    assert schedules["artifacts"][0]["name"] == "Models/Model/TableData/WorkSchedules.xml"
    assert capabilities["supported"] is True
    assert "IIntelligentObjects.CreateObject(typeName, FacilityLocation)" in capabilities["available_api_surfaces"]
    assert "safety_boundary" in capabilities


def test_runtime_log_and_stats_decoding_feed_evidence_kpis(tmp_path: Path) -> None:
    model = tmp_path / "decoded-result.spfx"
    log_text = (
        "Resource,State,StartTime,EndTime\n"
        "Machine1,Busy,2026-01-01 08:00:00,2026-01-01 09:00:00\n"
        "Machine1,Blocked,2026-01-01 09:00:00,2026-01-01 09:30:00\n"
        "Machine1,Starved,2026-01-01 09:30:00,2026-01-01 10:00:00\n"
    )
    stats_text = "Metric,Value\nthroughput,12\naverage_wip,3.5\n"
    with zipfile.ZipFile(model, "w") as archive:
        archive.writestr("Results/Model/ResourceUsage.log", log_text)
        archive.writestr("Results/Model/Interactive_Results.stats", stats_text)

    logs = inspect_runtime_logs(model)
    evidence = generate_simulation_evidence(model, model_id="decoded")

    assert logs["logs"][0]["decoded"] is True
    assert logs["logs"][0]["summary"]["busy_time"] == 60.0
    assert logs["stats"][0]["decoded"] is True
    assert logs["stats"][0]["metrics"]["throughput"] == 12.0
    assert evidence["coverage"]["resource_logs"] == "decoded"
    assert evidence["coverage"]["stats"] == "decoded"
    assert evidence["kpis"]["busy_time"] == 60.0
    assert evidence["kpis"]["blocked_time"] == 30.0
    assert evidence["kpis"]["starved_time"] == 30.0
    assert round(evidence["kpis"]["resource_utilization"], 3) == 0.5
    assert evidence["kpis"]["throughput_statistics"]["average_wip"] == 3.5


def test_generate_simulation_evidence_from_table_states(tmp_path: Path) -> None:
    db_path = tmp_path / "TableStates.sqlite"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            create table Table_ManufacturingOrdersOutput_States_PlanValues (
                ScheduledResource text,
                OrderId integer,
                RoutingKey integer,
                ScheduledStartTime text,
                ScheduledEndTime text,
                ScheduledQuantity real
            )
            """
        )
        conn.executemany(
            "insert into Table_ManufacturingOrdersOutput_States_PlanValues values (?, ?, ?, ?, ?, ?)",
            [
                ("Machine1", 0, 0, "2026-01-01 08:00:00", "2026-01-01 09:00:00", 10.0),
                ("Machine1", 0, 1, "2026-01-01 09:30:00", "2026-01-01 10:00:00", 5.0),
                ("Paint1", 1, 2, "2026-01-01 08:30:00", "2026-01-01 11:00:00", 7.0),
            ],
        )
        conn.execute(
            """
            create table Table_ManufacturingOrders_States_PlanValues (
                __RowIndex integer,
                ShipDate text,
                RowNumber integer
            )
            """
        )
        conn.executemany(
            "insert into Table_ManufacturingOrders_States_PlanValues values (?, ?, ?)",
            [
                (0, "2026-01-01 10:00:00", 1),
                (1, "2026-01-01 11:00:00", 2),
            ],
        )
        conn.execute("create table Table_Resources_States_PlanValues (ChangeoverEfficiency real)")
        conn.execute("insert into Table_Resources_States_PlanValues values (1.0)")

    result_model = tmp_path / "result.spfx"
    orders_xml = (
        "<Fragment>"
        "<Row><Properties><Property Name='OrderId'>Order-A</Property>"
        "<Property Name='Customer'>Customer 1</Property>"
        "<Property Name='MaterialName'>Widget</Property>"
        "<Property Name='DueDate'>2026-01-01T10:30:00.0000000</Property>"
        "</Properties></Row>"
        "<Row><Properties><Property Name='OrderId'>Order-B</Property>"
        "<Property Name='Customer'>Customer 2</Property>"
        "<Property Name='MaterialName'>PaintedWidget</Property>"
        "<Property Name='DueDate'>2026-01-01T10:30:00.0000000</Property>"
        "</Properties></Row>"
        "</Fragment>"
    )
    routings_xml = (
        "<Fragment>"
        "<Row><Properties><Property Name='RoutingKey'>Route-10</Property>"
        "<Property Name='MaterialName'>Widget</Property><Property Name='Sequence'>Machine</Property>"
        "</Properties></Row>"
        "<Row><Properties><Property Name='RoutingKey'>Route-20</Property>"
        "<Property Name='MaterialName'>Widget</Property><Property Name='Sequence'>Inspect</Property>"
        "</Properties></Row>"
        "<Row><Properties><Property Name='RoutingKey'>Route-30</Property>"
        "<Property Name='MaterialName'>PaintedWidget</Property><Property Name='Sequence'>Paint</Property>"
        "</Properties></Row>"
        "</Fragment>"
    )
    with zipfile.ZipFile(result_model, "w") as archive:
        archive.write(db_path, "Results/Model/TableStates.sqlite")
        archive.writestr("Models/Model/TableData/ManufacturingOrders.xml", orders_xml)
        archive.writestr("Models/Model/TableData/Routings.xml", routings_xml)
        archive.writestr("Results/Model/ResourceUsage.log", b"binary")

    evidence = generate_simulation_evidence(
        result_model,
        source_model_path="model/source.spfx",
        scenario_model_path="runs/scenario.spfx",
        model_id="demo",
        run_id="run-1",
        scenario_id="scenario-1",
        external_refs={"app": "test", "plan_id": "plan-1"},
    )

    assert evidence["schema"] == "simio.simulation_evidence.v1"
    assert evidence["context"]["external_refs"]["plan_id"] == "plan-1"
    assert evidence["coverage"]["manufacturing_orders_output"] == "parsed"
    assert evidence["coverage"]["resource_logs"] == "detected_not_decoded"
    assert evidence["kpis"]["scheduled_operation_count"] == 3
    assert evidence["kpis"]["makespan_minutes"] == 180.0
    assert evidence["kpis"]["total_scheduled_quantity"] == 22.0
    assert evidence["kpis"]["total_scheduled_processing_minutes"] == 240.0
    assert evidence["kpis"]["order_count"] == 2
    assert evidence["kpis"]["orders_with_ship_date"] == 2
    assert evidence["kpis"]["late_order_count"] == 1
    assert evidence["kpis"]["max_lateness_minutes"] == 30.0
    assert evidence["coverage"]["order_references"] == "parsed"
    assert evidence["coverage"]["routing_references"] == "parsed"
    assert evidence["coverage"]["order_delivery"] == "parsed"
    assert evidence["semantic_evidence"]["resolved_operations_sample"][0]["order_id"] == "Order-A"
    assert evidence["semantic_evidence"]["resolved_operations_sample"][0]["routing_key"] == "Route-10"
    assert evidence["semantic_evidence"]["resolved_operations_sample"][2]["sequence"] == "Paint"
    assert evidence["kpis"]["top_loaded_resources"][0] == {
        "resource": "Machine1",
        "operation_count": 2,
    }
    assert evidence["kpis"]["top_loaded_resources_by_scheduled_minutes"][0] == {
        "resource": "Paint1",
        "scheduled_minutes": 150.0,
    }
    assert "resource_utilization" in evidence["kpis"]["unavailable"]


def test_generate_simulation_evidence_uses_result_mapping(tmp_path: Path) -> None:
    db_path = tmp_path / "TableStates.sqlite"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            create table Table_CustomOutput_States_PlanValues (
                ResourceName text,
                OrderId integer,
                RoutingKey integer,
                Start text,
                End text,
                Qty real
            )
            """
        )
        conn.execute(
            "insert into Table_CustomOutput_States_PlanValues values (?, ?, ?, ?, ?, ?)",
            ("Cell-A", 0, 0, "2026-01-01 08:00:00", "2026-01-01 09:00:00", 4.0),
        )

    result_model = tmp_path / "custom-result.spfx"
    orders_xml = (
        "<Fragment><Row><Properties>"
        "<Property Name='OrderId'>Order-C</Property>"
        "<Property Name='DueDate'>2026-01-01T09:30:00</Property>"
        "</Properties></Row></Fragment>"
    )
    routings_xml = (
        "<Fragment><Row><Properties>"
        "<Property Name='RoutingKey'>Route-C</Property>"
        "<Property Name='Sequence'>Cut</Property>"
        "</Properties></Row></Fragment>"
    )
    with zipfile.ZipFile(result_model, "w") as archive:
        archive.write(db_path, "Results/Model/TableStates.sqlite")
        archive.writestr("Models/Model/TableData/OrdersCustom.xml", orders_xml)
        archive.writestr("Models/Model/TableData/RoutingCustom.xml", routings_xml)

    evidence = generate_simulation_evidence(
        result_model,
        model_id="custom-model",
        mapping_id="custom",
        result_mappings={
            "custom": {
                "tables": {
                    "output_table": "CustomOutput",
                    "orders_table": "OrdersCustom",
                    "routings_table": "RoutingCustom",
                },
                "fields": {
                    "ScheduledResource": "ResourceName",
                    "ScheduledStartTime": "Start",
                    "ScheduledEndTime": "End",
                    "ScheduledQuantity": "Qty",
                },
            }
        },
    )

    assert evidence["context"]["mapping_id"] == "custom"
    assert evidence["coverage"]["manufacturing_orders_output"] == "parsed"
    assert evidence["kpis"]["scheduled_operation_count"] == 1
    assert evidence["kpis"]["total_scheduled_quantity"] == 4.0
    assert evidence["semantic_evidence"]["resolved_operations_sample"][0]["routing_key"] == "Route-C"


def test_normalize_experiment_results_contract() -> None:
    contract = normalize_experiment_results(
        [
            {"experiment_id": "base", "replications": [{"cost": 10}, {"cost": 12}, {"cost": 11}]},
            {"experiment_id": "alt", "replications": [{"cost": 8}, {"cost": 9}, {"cost": 7}]},
        ],
        objective_key="cost",
        objective_sense="minimize",
        baseline_id="base",
    )

    assert contract["schema"] == "simio.experiment_comparison.v1"
    assert contract["experiments"][0]["summary"]["replication_count"] == 3
    assert contract["experiments"][0]["summary"]["ci95_half_width"] is not None
    assert contract["ranking"][0]["experiment_id"] == "alt"
    assert contract["deltas"][1]["objective_delta"] == -3.0


def test_validate_structural_semantics_marks_connected_and_unconnected(tmp_path: Path) -> None:
    connected = tmp_path / "connected.spfx"
    unconnected = tmp_path / "unconnected.spfx"
    with zipfile.ZipFile(connected, "w") as archive:
        archive.writestr(
            "Models/Model/TableData/Routings.xml",
            "<Fragment><Row><Properties><Property Name='Node'>MCP_Node_1</Property></Properties></Row></Fragment>",
        )
    with zipfile.ZipFile(unconnected, "w") as archive:
        archive.writestr("Models/Model/TableData/Routings.xml", "<Fragment />")

    connected_result = validate_structural_semantics(connected, object_names=["MCP_Node_1"])
    unconnected_result = validate_structural_semantics(unconnected, object_names=["MCP_Node_1"])

    assert connected_result["connected_to_routing"] is True
    assert connected_result["references"][0]["artifact"].endswith("Routings.xml")
    assert unconnected_result["connected_to_routing"] is False
    assert unconnected_result["caveats"]


def test_validate_desktop_readiness_requires_desktop_probe_for_full_validity(tmp_path: Path) -> None:
    model = tmp_path / "desktop-ready.spfx"
    orders_xml = (
        "<Fragment><Row><Properties>"
        "<Property Name='OrderId'>A</Property>"
        "<Property Name='ProcessTime' Unit='Minutes'>5</Property>"
        "<Property Name='Expression'>Server1.ProcessingTime</Property>"
        "</Properties></Row></Fragment>"
    )
    with zipfile.ZipFile(model, "w") as archive:
        archive.writestr("Models/Model/TableData/Orders.xml", orders_xml)
        archive.writestr(
            "Models/Model/TableData/Routings.xml",
            "<Fragment><Row><Properties><Property Name='Node'>MCP_Node_1</Property></Properties></Row></Fragment>",
        )
        archive.writestr(
            "Models/Model/Processes.xml",
            "<Processes><Process Name='BeforeProcessingHook'>MCP_Node_1 Server1.BeforeProcessing</Process></Processes>",
        )

    rules = {
        "required_tables": ["Orders"],
        "required_fields": {"Orders": ["OrderId", "ProcessTime", "Expression"]},
        "required_units": {"Orders": {"ProcessTime": "Minutes"}},
        "expression_fields": {"Orders": ["Expression"]},
        "required_process_hooks": [{"process": "BeforeProcessingHook", "source": "BeforeProcessing"}],
    }

    partial = validate_desktop_readiness(model, validation_rules=rules, object_names=["MCP_Node_1"], strict=True)
    passed = validate_desktop_readiness(
        model,
        validation_rules=rules,
        object_names=["MCP_Node_1"],
        strict=True,
        desktop_probe={"opened": True, "design_errors": []},
        headless_result={"ok": True, "allow_design_errors": False},
    )

    assert partial["schema"] == "simio.desktop_readiness.v1"
    assert partial["status"] == "partial"
    assert partial["desktop_valid"] is False
    assert partial["required_external_evidence"]
    assert passed["status"] == "passed"
    assert passed["desktop_valid"] is True
    assert all(check["status"] == "pass" for check in passed["checks"])


def test_validate_desktop_readiness_fails_missing_design_rules(tmp_path: Path) -> None:
    model = tmp_path / "bad-design.spfx"
    with zipfile.ZipFile(model, "w") as archive:
        archive.writestr(
            "Models/Model/TableData/Orders.xml",
            "<Fragment><Row><Properties><Property Name='OrderId'>A</Property><Property Name='ProcessTime'>5</Property></Properties></Row></Fragment>",
        )

    result = validate_desktop_readiness(
        model,
        validation_rules={
            "required_fields": {"Orders": ["OrderId", "Expression"]},
            "required_units": {"Orders": {"ProcessTime": "Minutes"}},
            "expression_fields": {"Orders": ["Expression"]},
        },
        desktop_probe={"opened": True, "design_errors": []},
    )

    failed_ids = {check["id"] for check in result["checks"] if check["status"] == "fail"}
    assert result["status"] == "failed"
    assert result["desktop_valid"] is False
    assert "table.Orders.field.Expression" in failed_ids
    assert "table.Orders.unit.ProcessTime" in failed_ids
