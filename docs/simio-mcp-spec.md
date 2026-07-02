# Simio MCP Specification

## Purpose

This document is the durable capability specification and completion ledger for
the local Simio MCP server. It records what the server can do, what evidence it
returns, how external applications should call it, and which limitations remain.

The server is application-neutral. ASOP, SDBR, or any other host application may
store its own identifiers under `context.external_refs`, but the MCP contract
must not depend on one host application's schema.

## Status Definitions

- `[VERIFIED]`: implemented and covered by repeatable test or runtime smoke
  evidence.
- `[PARTIAL]`: implemented with known capability gaps or environment-dependent
  coverage.
- `[DEFERRED]`: intentionally outside the current implemented scope.
- `[DESIGN]`: specified but not implemented.

## Architecture Boundary

```text
User / Codex / Agent / Host Application
        |
LLM or direct MCP client
        |
Simio MCP Server
        |
Local Simio .NET API bridge and .spfx package tools
        |
Existing Simio model / derived model / result model
        |
Structured results, scenario comparison, simulation evidence
```

The current implementation prefers local Simio `.spfx` packages and the local
Simio .NET API. The tool contract is shaped so a future Portal or Server
Connector adapter can be added without changing host application integration.

## Safety Rules

- Source `.spfx` models are not modified in place.
- Table, schedule, routing, and structural changes write to an explicit
  `output_model_path`.
- Local headless execution keeps `allow_design_errors` off by default.
- A completed headless run is not reported as proof that the model is clean in
  Simio Desktop.
- Binary `.log` and `.stats` artifacts are reported as detected coverage unless
  they are decoded by a specific tool.
- Host application identifiers belong in `context.external_refs`.
- Evidence should identify the Simio template used for generation whenever a
  template registry entry is available.

## Capability Ledger

| ID | Capability | MCP tool | Status | Evidence |
| --- | --- | --- | --- | --- |
| SIMIO-MCP-001 | Environment and Simio prerequisite check | `simio_environment_check` | `[VERIFIED]` | Tool schema and smoke command in `README.md`; server tests cover tool registration. |
| SIMIO-MCP-002 | Inspect `.spfx` package contents and tables | `simio_inspect_package` | `[VERIFIED]` | `tests/test_package.py` validates package and table inspection. |
| SIMIO-MCP-003 | List available model packages | `simio_list_model_packages` | `[VERIFIED]` | Tool contract and README smoke command. |
| SIMIO-MCP-004 | Probe installed Simio .NET API surface | `simio_dotnet_probe` | `[PARTIAL]` | Reflection probe is implemented; exact API coverage depends on local Simio install. |
| SIMIO-MCP-005 | Run a Simio plan locally | `simio_run_plan` | `[PARTIAL]` | Implemented through the .NET bridge; requires local Simio license and model validity. |
| SIMIO-MCP-006 | Run risk analysis | `simio_run_risk_analysis` | `[PARTIAL]` | Implemented through local API; result interpretation depends on saved result artifacts. |
| SIMIO-MCP-007 | Run experiment | `simio_run_experiment` | `[PARTIAL]` | Implemented through local API; experiment model coverage remains model-dependent. |
| SIMIO-MCP-008 | Extract result `.spfx` artifacts | `simio_extract_results` | `[VERIFIED]` | Tests cover XML and SQLite result extraction paths. |
| SIMIO-MCP-009 | Generate application-neutral simulation evidence | `simio_generate_simulation_evidence` | `[VERIFIED]` | JSON Schema exists; tests and runtime smoke generated semantic evidence from `runs\SchedulingBicycleAssembly.result.spfx`. |
| SIMIO-MCP-010 | Read runtime logs and result table states | `simio_read_runtime_logs` | `[PARTIAL]` | SQLite table states and supported text/SQLite log/stat exports are decoded; queue/WIP/station semantics are extracted where explicit; opaque native binaries are detected with decoder attempts. |
| SIMIO-MCP-011 | Read model table rows | `simio_read_table` | `[VERIFIED]` | Tool implementation and README examples. |
| SIMIO-MCP-012 | Update model table rows in a derived package | `simio_update_table_rows` | `[VERIFIED]` | Source package remains unchanged; derived output path is required. |
| SIMIO-MCP-013 | Import table rows from CSV/TSV/XLSX | `simio_import_table_from_excel` | `[VERIFIED]` | Implemented with derived package output and README example. |
| SIMIO-MCP-014 | Inspect and update schedule/calendar tables | `simio_inspect_schedules`, `simio_update_schedule` | `[PARTIAL]` | Table-driven schedules are supported; calendar object editing is not enabled. |
| SIMIO-MCP-015 | Create physical nodes, objects, and paths | `simio_create_object_or_link` | `[PARTIAL]` | Implemented through local API with derived output, reload validation, and routing/process/table reference checks; model-specific process logic remains separate. |
| SIMIO-MCP-016 | Run a scenario end to end | `simio_run_scenario` | `[PARTIAL]` | Applies updates, runs, saves result, and extracts evidence when local license/model permit. |
| SIMIO-MCP-017 | Compare scenario result summaries | `simio_compare_scenarios` | `[VERIFIED]` | Pure structured comparison logic is implemented. |
| SIMIO-MCP-018 | Explain result coverage and caveats | `simio_explain_result` | `[VERIFIED]` | Returns concise explanation with warnings and coverage notes. |
| SIMIO-MCP-019 | Product metrics snapshot | `simio_get_metrics` | `[VERIFIED]` | Tests validate JSON counters/gauges/histograms and Prometheus text exposition. |
| SIMIO-MCP-020 | Native decoder capability probe | `simio_probe_native_decoders` | `[PARTIAL]` | Reports official assembly/export candidates for opaque native `.stats` / `.log`; actual decode depends on installed Simio API support. |
| SIMIO-MCP-021 | Model template registry governance | `simio_list_templates`, `simio_get_template` | `[VERIFIED]` | Configured templates expose TemplateID, TemplateVersion, SourceModelPath, SupportedTables, ExpectedOutputs, TimeUnitPolicy, KnownLimitations, ValidationChecklist, and selected mapping metadata. |
| SIMIO-MCP-022 | Experiment decision mapping governance | `simio_normalize_experiment_results` | `[VERIFIED]` | Configured or inline experiment mappings register result fields, response variables, confidence interpretation rules, multi-objective weights, and business thresholds. |
| SIMIO-MCP-023 | Desktop-readiness validation gate | `simio_validate_desktop_readiness` | `[VERIFIED]` | Static/package checks cover table fields, units, expression presence, object references, Process/add-on hook references, headless evidence, and optional Desktop open/no-design-error proof. |
| SIMIO-MCP-024 | Controlled Process capability matrix | `simio_get_process_capability_matrix`, `simio_apply_controlled_process_update`, `simio_apply_controlled_assignment_update` | `[PARTIAL]` | V1 exposes template-governed Process candidates, controlled scalar property updates such as `ProcessingTime`, and controlled Assignment row append/update for allowlisted fields. Free Add-on Process, task collection editing, standalone Process, and Step generation remain out of scope. |
| SIMIO-MCP-025 | Template Process fragment copy | `simio_list_process_fragments`, `simio_get_process_fragment`, `simio_apply_process_fragment` | `[PARTIAL]` | V2 lets templates register reusable Process fragments as ordered shallow operations, then copy/apply them to derived models with save/reload/run verification. Fragments may call controlled scalar property and Assignment-row capabilities only; free Process/Step/token-flow generation remains out of scope. |
| SIMIO-MCP-026 | Extension-backed Process fragment validation | `simio_probe_user_extensions`, `simio_list_extension_registry`, `simio_get_extension_registry_entry`, `simio_validate_extension_fragment` | `[PARTIAL]` | V3 validates precompiled Simio User Extension DLLs and registry contracts for deep Process fragments. MCP selects templates and parameters, but deep Step/token-flow logic must live in an installed User Extension; unavailable or unprobed extensions are not treated as executable Process logic. |
| SIMIO-MCP-027 | Process Design Contract and extension-backed apply | `simio_validate_process_design_contract`, `simio_apply_extension_fragment` | `[PARTIAL]` | V4 replaces the earlier full Process DSL/editor target with a safer contract path. Contracts describe trigger, extension-backed fragment, parameters, expected outputs, and validation rules. Application writes only derived-model parameter tables or a source copy after extension validation, with optional headless/Desktop-readiness checks. |

## Simulation Evidence Contract

`simio_generate_simulation_evidence` returns schema
`simio.simulation_evidence.v1`. The JSON Schema is:

- `schemas/simulation-evidence-v1.schema.json`

Required top-level fields are:

- `schema`
- `evidence_id`
- `source`
- `created_at`
- `context`
- `model_ref`
- `artifacts`
- `status`
- `feasibility`
- `kpis`
- `coverage`
- `warnings`
- `business_summary`

The current KPI extraction is intentionally conservative:

- Parsed from `ManufacturingOrdersOutput` when available:
  `scheduled_operation_count`, `first_scheduled_start`,
  `last_scheduled_end`, `makespan_minutes`, `total_scheduled_quantity`,
  `resource_operation_counts`, `top_loaded_resources`,
  `total_scheduled_processing_minutes`, `resource_scheduled_minutes`, and
  `top_loaded_resources_by_scheduled_minutes`.
- Resolved from Simio table-state row references plus model table XML when
  available: `OrderId`, `Customer`, `RoutingKey`, `MaterialName`, `Sequence`,
  `scheduled_duration_minutes`, `top_routing_operations`, and
  `semantic_evidence.resolved_operations_sample`.
- Parsed from `ManufacturingOrders` due dates and manufacturing-order
  `ShipDate` table states when available: `order_count`,
  `orders_with_ship_date`, `on_time_order_count`, `late_order_count`,
  `total_lateness_minutes`, `max_lateness_minutes`, and
  `average_lateness_minutes`.
- Parsed from resource table states when available:
  `resource_state_row_count`.
- Reported as unavailable until decoded:
  `resource_utilization`, `queue_time`, `wip_curve`, `throughput_statistics`,
  `busy_time`, `blocked_time`, and `starved_time`.
- Parsed from supported text/SQLite runtime exports when available:
  `resource_utilization`, `busy_time`, `blocked_time`, `starved_time`, and
  `throughput_statistics`.
- Parsed from explicit queue/WIP/station sources in `TableStates.sqlite` or
  decoded stats when available: `queue_length`, `queue_time_minutes`,
  `wip_statistics`, `wip_curve`, and `station_content`. Station content is not
  treated as queue length unless the source is queue-specific.
- Opaque binary `.log` / `.stats` files stay explicitly marked as
  `detected_not_decoded` unless an official Simio assembly/export decoder is
  available.

## Host Application Integration Pattern

The recommended host integration is:

```text
User input
  |
Host application calls LLM
  |
LLM selects MCP tool and arguments
  |
Host application validates parameters and permissions
  |
MCP client calls Simio MCP Server
  |
Host application stores structured result/evidence
  |
LLM receives evidence JSON for business explanation
  |
User receives answer and traceable evidence
```

The host application should own user authentication, permission checks, model
selection policy, path allowlists, persistence, and UI workflows. The Simio MCP
server should own Simio package manipulation, local API execution, result
parsing, and application-neutral evidence generation.

For host integration, tool arguments may include `_context` with `caller_id`,
`tenant_id`, `session_id`, and `roles`. When configured with
`require_host_context`, `allowed_tenants`, or `tool_class_roles`, the server
enforces this lightweight boundary and writes only a redacted caller summary to
audit/product logs. This is a host-facing contract, not a multi-tenant IAM
replacement.

## P0 Product Controls

The server enforces local productization controls for all `tools/call` requests
and CLI `--call` smoke calls:

- Configuration is loaded from `simio_mcp_config.json` or the
  `SIMIO_MCP_CONFIG` environment variable.
- Path allowlists separate read roots, write roots, and import roots.
- Tool classes are `read`, `derive_model`, `run_simulation`,
  `structural_mutation`, and `admin`; disabled classes return
  `SIMIO_MCP_TOOL_CLASS_DISABLED`.
- Mutation and run tools refuse existing output paths unless the request passes
  `overwrite=true` and config sets `allow_overwrite=true`.
- JSONL audit events are written to the configured audit path with tool name,
  tool class, status, error code, duration, path summary, optional job ID, and
  redacted caller summary when host context is supplied.
- Long-running tools can be submitted through `simio_submit_job`, observed with
  `simio_get_job_status` / `simio_list_jobs`, and cancelled with
  `simio_cancel_job`.
  Active execution is in-process; status snapshots are persisted to
  `job_store_path`, and queued/running jobs from a prior server process are
  recovered as `interrupted` with `SIMIO_MCP_JOB_INTERRUPTED`.

P0 execution remains single-process scoped. Live queued/running jobs are held in
memory, while terminal/interrupted job status snapshots and audit logs are
durable locally.

## P1 Product Readiness

As of 2026-06-29, the local product-readiness layer adds:

- Coarse job progress fields: `phase`, `progress_percent`, `message`, and
  recent progress `events`.
- Product JSONL logs for server start, tool start/end, bridge call boundaries,
  and parse coverage.
- `simio_get_metrics` for in-process counters, gauges, histograms, queue depth,
  parser coverage, bridge calls, and optional Prometheus text exposition.
- `simio_health_check` plus CLI `--health` for machine-readable readiness.
  Strict read-only probes can pass `write_probe=false` or configure
  `health_write_probe=false`.
- `simio_cleanup_artifacts` for conservative dry-run/confirmed cleanup under
  configured cleanup roots.
- Optional host context enforcement for tenant allowlists and tool-class role
  checks.
- Versioned evidence examples in `schemas/examples/`.
- Lightweight `result_mappings` support for model/template-specific table and
  field aliases.
- Lightweight `experiment_mappings` support for model/template-specific
  experiment result fields, response registries, confidence rules,
  multi-objective ranking, and business thresholds.
- Configurable `desktop_validation_rules` for model/template-specific design
  gates: required tables, fields, units, expression fields, Process/add-on hook
  references, and object runtime references.
- Formal `template_registry` support for template ID/version/source path,
  supported tables, expected outputs, time-unit policy, known limitations,
  validation checklist, and selected mapping traceability.
- Packaging metadata with the `simio-mcp` console script.
- CI-safe default tests and opt-in marker for licensed Simio smoke tests.
- Deployment notes in `docs/deployment-guide.md`.

## Evidence Compatibility Policy

The `simio.simulation_evidence.v1` contract is additive-compatible:

- Required v1 fields are not removed or renamed within v1.
- New fields may be added to existing objects.
- Consumers should ignore unknown fields.
- Deprecated fields must remain populated until a future major schema version.
- Breaking wire-shape changes require a new schema identifier.

## P1 Simio Semantic Depth

The second P1 implementation adds:

- Best-effort `.stats` decoding for supported SQLite or delimited text exports.
- Best-effort resource/capacity `.log` decoding for supported delimited text
  exports, including busy/blocked/starved minutes and utilization.
- Queue, WIP, and station-content semantics from decoded TableStates/text/SQLite
  stats sources, with separate coverage labels and no station-content-as-queue
  inference.
- Template registry validation that records selected template metadata and
  visible checklist/output coverage in generated evidence.
- Native decoder probing for official Simio assembly/export paths and
  decoder-attempt reporting for unsupported opaque artifacts.
- `simio_normalize_experiment_results`, returning
  `simio.experiment_comparison.v1` with replications, mean/min/max/stddev,
  confidence half-widths, deltas, and ranking.
- Experiment comparison can now be governed by explicit result mappings and
  response registries. Each response can define source aliases, units,
  minimize/maximize sense, objective weight, confidence-interval policy, and
  business thresholds; the output records threshold pass/fail, baseline CI
  interpretation, and multi-objective ranking without changing the v1 schema
  identifier.
- `simio_validate_desktop_readiness`, returning
  `simio.desktop_readiness.v1`, provides a release gate for Desktop-valid
  evidence. It can automatically inspect package structure, configured table
  fields/units/expression presence, Process/add-on hook references, object
  runtime references, and supplied headless-run evidence. It still requires
  explicit `desktop_probe` evidence before setting `desktop_valid=true`.
- `simio_validate_structural_semantics`, plus automatic structural caveats from
  `simio_create_object_or_link`, to distinguish a created physical object from
  one that is referenced by routing/process/table logic.

This is deliberately conservative. The server does not infer metrics from
  opaque native binary payloads and does not claim Desktop-valid model semantics
  from headless reload or package text references alone.

## Verification Record

As of 2026-06-29:

- `python -m pytest -q` passes with 47 tests.
- Runtime smoke call for `simio_generate_simulation_evidence` succeeded against
  `runs\SchedulingBicycleAssembly.result.spfx`.
- Smoke output included 546 scheduled operations, 8052 total scheduled
  quantity, 30 orders with ship dates, 29 on-time orders, 1 late order,
  resolved order/routing references, scheduled resource minutes, and
  `feasible_with_available_evidence`.

## Known Limitations

- Simio Portal API and Server Connector execution are not implemented.
- Opaque native binary runtime `.log` and `.stats` files are detected but not
  decoded unless exported in a supported SQLite/text shape or decoded by an
  official Simio assembly/API path discovered by `simio_probe_native_decoders`.
- Job execution is not a distributed durable worker system. Status records are
  durable locally, but interrupted jobs are not automatically resumed after a
  server restart.
- Host context enforcement is intentionally lightweight; full authentication,
  RBAC, and business authorization belong in the host application.
- Desktop visual validation remains separate from headless run completion.
- `simio_validate_desktop_readiness` is a conservative gate, not a Desktop UI
  robot. It will not claim `desktop_valid=true` unless Desktop open/no-design
  error evidence is supplied, and it cannot prove visual layout or every Simio
  expression semantics without official Desktop/API support.
- Structural node/path creation does not automatically create model-specific
  process logic, routing rules, or animation semantics.
- Experiment and risk-analysis behavior remains dependent on the specific Simio
  model and installed API surface.
- Product-level governance, reliability, observability, packaging, and deeper
  Simio semantic decoding gaps are tracked in `docs/product-mcp-gap-roadmap.md`.

## Change Log

| Date | Change |
| --- | --- |
| 2026-06-29 | Implemented P0 path policy, tool classes, audit log, overwrite protection, limits, job queue, stable error codes, structured config, and evidence schema validation. |
| 2026-06-29 | Implemented P1 product readiness: progress, product logs, health, cleanup, evidence examples, compatibility policy, host demo, packaging metadata, CI layering, deployment notes, and result mappings. |
| 2026-06-29 | Implemented P1 Simio semantic depth: supported runtime log/stat decoding, experiment comparison contract, and structural semantic validation caveats. |
| 2026-06-29 | Added metrics snapshots, queue/WIP/station-content semantics, and native decoder probing with conservative opaque-binary coverage. |
| 2026-06-30 | Added SQLite job status snapshots, host context policy enforcement, read-only health probes, and documentation cleanup. |
| 2026-06-30 | Added formal Simio template registry governance and evidence traceability. |
| 2026-06-30 | Added experiment result mapping, response registry, confidence interpretation, multi-objective ranking, and business threshold governance for `simio.experiment_comparison.v1`. |
| 2026-06-30 | Added `simio_validate_desktop_readiness` and configurable Desktop-readiness design gates for table fields, units, expressions, Process/add-on hooks, object references, headless evidence, and Desktop proof. |
| 2026-06-29 | Added product-level future development gap roadmap reference. |
| 2026-06-29 | Added semantic result parsing for order/routing references, delivery lateness KPIs, scheduled resource minutes, and routing operation counts. |
| 2026-06-29 | Added formal capability ledger, simulation evidence contract summary, integration pattern, verification record, and limitations. |
