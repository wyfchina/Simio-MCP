# Simio MCP Server

This repository contains a local MCP server for Simio automation. It is designed
for Codex/agents that need to inspect existing Simio `.spfx` models, run local
headless validation through the installed Simio .NET API, compare scenarios, and
explain simulation evidence.

The server prefers the local Simio .NET API path:

```text
User / Codex / Agent
        |
Simio MCP Server
        |
Simio .NET API bridge
        |
Existing Simio model / experiment
        |
Simulation results, scenario comparison, explanation
```

The implementation keeps a Portal-shaped backend boundary so a future Simio
Portal API adapter can be added without changing the MCP tool contract.

## Specification

The durable capability specification and completion ledger is in
`docs/simio-mcp-spec.md`. The application-neutral simulation evidence JSON
Schema is in `schemas/simulation-evidence-v1.schema.json`.

Future product-level MCP gaps are tracked in
`docs/product-mcp-gap-roadmap.md`.

Superpowers-style product notes and implementation plans are kept under
`docs/superpowers/`.

## Current Capabilities

- `simio_environment_check`: locate Python, PowerShell, Simio install paths,
  key Simio assemblies, RLM licensing process, and runtime prerequisites.
- `simio_inspect_package`: inspect a `.spfx` package as a zip, list model files,
  table files, result files, and row counts for XML tables.
- `simio_list_model_packages`: list `.spfx` packages in a model directory and
  summarize each package's internal Simio models.
- `simio_dotnet_probe`: load installed Simio assemblies in PowerShell and return
  candidate project factory, run, save, and license API surfaces.
- `simio_run_plan`: use the local Simio .NET API bridge to load a project,
  choose a model, run its plan, optionally save a result model, and return
  structured status. Design-error tolerance is off by default.
- `simio_run_risk_analysis`: run `IPlan.RunRiskAnalysis()` for a selected
  model and optionally save/extract result evidence.
- `simio_run_experiment`: run a selected Simio experiment through
  `IExperiment.Run()`.
- `simio_extract_results`: inspect XML result tables and `TableStates.sqlite`
  files saved inside a result `.spfx`.
- `simio_generate_simulation_evidence`: convert a result `.spfx` into an
  application-neutral simulation evidence JSON contract, including resolved
  order/routing references, delivery lateness KPIs, scheduled resource minutes,
  and explicit unavailable KPI coverage.
- `simio_read_runtime_logs`: list runtime log/stat artifacts and decode
  `TableStates.sqlite` coverage; supported text/SQLite `.log` and `.stats`
  exports are decoded into conservative resource/stat metrics.
- `simio_read_table`: read a Simio table as flattened row dictionaries.
- `simio_update_table_rows`: create a derived `.spfx` by updating table rows
  without modifying the source model.
- `simio_import_table_from_excel`: import CSV/TSV/XLSX rows into a derived
  `.spfx` table.
- `simio_inspect_schedules`: find schedule/calendar-related package artifacts.
- `simio_update_schedule`: update table-driven schedule/calendar rows in a
  derived `.spfx` package.
- `simio_object_modeling_capabilities`: describe supported object/link creation
  APIs and validation boundaries.
- `simio_create_object_or_link`: create a physical object/node or path/link in
  a derived `.spfx` through the local Simio .NET API and report whether the
  created names appear connected to routing/process/table artifacts.
- `simio_run_scenario`: apply table updates to a derived model, run the plan,
  save the result model, and extract result evidence.
- `simio_compare_scenarios`: compare two or more extracted result summaries.
- `simio_explain_result`: turn a structured result into a concise explanation
  with coverage and caveats.
- `simio_health_check`: return product readiness for config, paths, queue,
  Simio install, RLM/license, and local bridge prerequisites.
- `simio_get_metrics`: return in-process counters, gauges, histograms, and
  optional Prometheus text exposition for tool, job, bridge, and parser
  activity.
- `simio_probe_native_decoders`: report official Simio assembly/API candidates
  that may decode or export opaque native `.stats` / `.log` artifacts.
- `simio_probe_process_calendar_api`: report official Simio .NET API
  candidates for Process, add-on Process, state assignment, Calendar, Schedule,
  and work-period editing.
- `simio_probe_object_process_api`: inspect selected-model object instances for
  Add-on Process, State Assignment, trigger, and Process editing surfaces.
- `simio_probe_object_property_write_api`: write-probe one object property into
  a derived `.spfx`, then save and reload to verify the API setter path.
- `simio_get_process_capability_matrix`: return a template-governed matrix of
  Process-related candidates and their discovered/readable/writable/run
  verification status.
- `simio_apply_controlled_process_update`: apply one template-allowlisted
  scalar Process property update to a derived `.spfx` and optionally run it
  without design-error tolerance.
- `simio_apply_controlled_assignment_update`: append one template-allowlisted
  Assignment row to a derived `.spfx`, set only allowlisted row fields, save,
  reload, and optionally run it without design-error tolerance.
- `simio_list_process_fragments`, `simio_get_process_fragment`,
  `simio_apply_process_fragment`: list, inspect, and copy/apply
  template-registered Process fragments through controlled shallow operations.
- `simio_probe_user_extensions`: inspect installed Simio User Extension DLLs
  and report official extension interface implementations such as
  `IStepDefinition`, `IElementDefinition`, `ISelectionRuleDefinition`, and
  `IDesignAddIn`.
- `simio_list_extension_registry`, `simio_get_extension_registry_entry`,
  `simio_validate_extension_fragment`: govern extension-backed Process
  fragments by checking the required precompiled User Extension registry entry,
  installed DLL path, and optional reflection probe result before a host treats
  deep Process behavior as available.
- `simio_validate_process_design_contract`: validate a versioned Process Design
  Contract against a template-registered extension-backed fragment. Contracts
  may describe trigger, parameters, expected outputs, and validation rules, but
  cannot contain free-form Step/token-flow logic.
- `simio_apply_extension_fragment`: validate the contract and extension, create
  a derived model by controlled parameter-table updates or source copy, and
  optionally run headless/Desktop-readiness checks. Deep Process behavior stays
  inside the precompiled Simio User Extension.
- `simio_cleanup_artifacts`: dry-run or confirmed cleanup of retained run/temp
  artifacts inside configured cleanup roots.
- `simio_normalize_experiment_results`: normalize experiment/scenario
  replications into a standard comparison contract with experiment result
  mapping, response registry, confidence-interval interpretation,
  multi-objective ranking, business thresholds, deltas, and ranking.
- `simio_validate_structural_semantics`: check whether created objects or nodes
  are referenced by routing, process, or table artifacts.
- `simio_validate_desktop_readiness`: produce a conservative Desktop-readiness
  gate for a model: package readability, configured table/field/unit/expression
  rules, object runtime references, Process/add-on hook references, headless-run
  evidence, and optional Desktop open/no-design-error proof.
- `simio_list_templates`, `simio_get_template`: inspect the configured Simio
  template registry, including template IDs, versions, source models, supported
  tables, expected outputs, time-unit policy, known limitations, and validation
  checklist.

## Requirements

- Windows with PowerShell 7 or Windows PowerShell.
- Python 3.10+.
- Simio installed locally, commonly under `D:\Program Files\Simio LLC\Simio`.
- A valid local Simio license for full headless runs.

No .NET SDK is required. The bridge uses PowerShell reflection against the
installed Simio assemblies for lightweight checks, and a small Roslyn-compiled
.NET helper for full local `RunPlan` execution under the installed .NET runtime.

Compile the .NET helper before the first full Simio run:

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File scripts\compile_dotnet_bridge.ps1
```

The compiled helper is written to `dotnet\bin\SimioMcpBridge.dll`.

## Run As An MCP Server

```powershell
python -m simio_mcp.server
```

Example client configuration:

```json
{
  "mcpServers": {
    "simio-local": {
      "command": "python",
      "args": ["-m", "simio_mcp.server"],
      "cwd": "D:\\Documents\\MCP_Simio"
    }
  }
}
```

## Direct Smoke Checks

```powershell
python -m simio_mcp.server --self-test
python -m simio_mcp.server --health
python -m simio_mcp.server --call simio_environment_check "{}"
python -m simio_mcp.server --call simio_dotnet_probe "{}"
python -m simio_mcp.server --call simio_list_model_packages "{""directory"":""model""}"
```

The stdio server supports standard MCP `Content-Length` framed JSON-RPC
messages and also accepts newline-delimited JSON for local smoke tests. Tool
results include `content`, `structuredContent`, and `isError`.

## P0 Product Controls

The server loads product controls from `simio_mcp_config.json` in the working
directory, or from the path in `SIMIO_MCP_CONFIG`. If no config file exists,
safe local defaults are used.

Example config:

```json
{
  "read_roots": [".", "model", "runs"],
  "write_roots": ["runs", ".tmp"],
  "import_roots": ["."],
  "audit_path": ".tmp/simio_mcp_audit.jsonl",
  "log_path": ".tmp/simio_mcp_product.jsonl",
  "job_store_path": ".tmp/simio_mcp_jobs.sqlite",
  "cleanup_roots": ["runs", ".tmp"],
  "retention_days": 30,
  "readiness_deep_probe": false,
  "health_write_probe": true,
  "log_level": "info",
  "metrics_enabled": true,
  "metrics_recent_limit": 100,
  "metrics_histogram_buckets_ms": [10, 50, 100, 250, 500, 1000, 5000, 15000, 60000],
  "require_host_context": false,
  "allowed_tenants": [],
  "tool_class_roles": {},
  "enabled_tool_classes": ["read", "derive_model", "run_simulation", "structural_mutation", "admin"],
  "allow_overwrite": false,
  "result_mappings": {},
  "experiment_mappings": {
    "bicycle-experiment": {
      "result_mapping": {
        "experiment_id_keys": ["ExperimentId", "Scenario"],
        "name_keys": ["Name"],
        "replications_key": "replications"
      },
      "response_registry": {
        "total_cost": {
          "source_keys": ["TotalCost", "cost"],
          "sense": "minimize",
          "unit": "USD",
          "weight": 0.6,
          "thresholds": {"max": 12000}
        },
        "on_time_rate": {
          "source_keys": ["OnTimeRate"],
          "sense": "maximize",
          "unit": "ratio",
          "weight": 0.4,
          "thresholds": {"min": 0.95}
        }
      },
      "confidence_rule": {
        "confidence_level": 0.95,
        "minimum_replications": 2,
        "overlap_policy": "conservative"
      },
      "multi_objective": [
        {"response_id": "total_cost", "sense": "minimize", "weight": 0.6},
        {"response_id": "on_time_rate", "sense": "maximize", "weight": 0.4}
      ],
      "business_thresholds": {
        "total_cost": {"max": 12000},
        "on_time_rate": {"min": 0.95}
      }
    }
  },
  "desktop_validation_rules": {
    "bicycle-template": {
      "required_tables": ["ManufacturingOrders", "Routings"],
      "required_fields": {
        "ManufacturingOrders": ["OrderId", "Quantity", "DueDate"],
        "Routings": ["RoutingKey", "Sequence"]
      },
      "required_units": {
        "Routings": {"ProcessTime": "Minutes"}
      },
      "expression_fields": {
        "Routings": ["ProcessTime"]
      },
      "required_process_hooks": [
        {"process": "BeforeProcessingCapture", "source": "BeforeProcessing"}
      ]
    }
  },
  "template_registry": {
    "bicycle-template": {
      "template_id": "bicycle-template",
      "template_version": "2026.06",
      "source_model_path": "model\\SchedulingBicycleAssembly.spfx",
      "supported_tables": ["ManufacturingOrders", "Routings"],
      "expected_outputs": ["ManufacturingOrdersOutput"],
      "time_unit_policy": {"default_time_unit": "Minutes"},
      "known_limitations": ["Desktop visual validation is separate."],
      "validation_checklist": ["TableStates.sqlite present", "ManufacturingOrdersOutput parsed"],
      "result_mapping_id": "bicycle-template",
      "process_capabilities": [
        {
          "capability_id": "processing_time",
          "kind": "scalar_property",
          "property_name": "ProcessingTime",
          "write_policy": "controlled",
          "safe_probe_value": "1",
          "requires_run_verification": true
        },
        {
          "capability_id": "process_type",
          "kind": "scalar_property",
          "property_name": "ProcessType",
          "write_policy": "read_only_until_verified"
        },
        {
          "capability_id": "assignments_before_processing",
          "kind": "assignment_collection",
          "property_name": "AssignmentsBeforeProcessing",
          "write_policy": "controlled",
          "assignment_field_map": {
            "state": "AssignmentsBeforeProcessingStateVariableName",
            "expression": "AssignmentsBeforeProcessingNewValue"
          },
          "allowed_assignment_fields": [
            "AssignmentsBeforeProcessingStateVariableName",
            "AssignmentsBeforeProcessingNewValue"
          ],
          "safe_probe_assignment": {
            "state": "ModelEntity.Priority",
            "expression": "0"
          }
        }
      ],
      "process_fragments": [
        {
          "fragment_id": "before_processing_priority_assignment",
          "fragment_version": "2026.07",
          "defaults": {
            "state": "ModelEntity.Priority",
            "expression": "0"
          },
          "operations": [
            {
              "operation_id": "append_before_processing_assignment",
              "type": "assignment_append",
              "capability_id": "assignments_before_processing",
              "assignment": {
                "state": "${state}",
                "expression": "${expression}"
              }
            }
          ]
        }
      ]
    }
  },
  "max_rows": 5000,
  "max_import_file_bytes": 26214400,
  "max_table_updates": 1000,
  "max_scenario_table_updates": 20,
  "max_timeout_seconds": 3600,
  "max_concurrent_runs": 1,
  "max_queue_size": 10
}
```

All tool calls are checked against path allowlists, enabled tool classes,
overwrite policy, input limits, and timeout limits. Calls write compact JSONL
audit entries without storing full payloads, plus product JSONL logs for tool
start/end, bridge call boundaries, server start, and parse coverage.

Host applications may pass a compact `_context` object with calls, for example
`{"caller_id":"user-1","tenant_id":"tenant-a","roles":["simio_reader"]}`.
When `require_host_context`, `allowed_tenants`, or `tool_class_roles` are set,
the MCP server enforces that host-facing contract and records a redacted caller
summary in audit/product logs. This is not a replacement for application IAM:
the host still owns authentication, user permissions, business authorization,
and UI workflow policy.

Long-running tools can also be submitted to the local job queue:

```powershell
python -m simio_mcp.server --call simio_submit_job "{""job_id"":""demo-job-1"",""tool_name"":""simio_run_plan"",""arguments"":{""model_path"":""model\\SchedulingBicycleAssembly.spfx"",""result_model_path"":""runs\\queued-result.spfx""}}"
python -m simio_mcp.server --call simio_get_job_status "{""job_id"":""demo-job-1""}"
python -m simio_mcp.server --call simio_cancel_job "{""job_id"":""demo-job-1""}"
```

The active job queue is in-process, while job status snapshots are persisted to
`job_store_path`. A server restart can recover completed/failed/cancelled job
records for query; queued or running jobs from the previous process are marked
`interrupted` with `SIMIO_MCP_JOB_INTERRUPTED` and are not automatically
resumed. Use `simio_get_job_status` and `simio_cancel_job` from the same
long-running MCP server process for live jobs. CLI `--call` is useful for smoke
checks, but each CLI invocation starts a separate process and cannot share live
job execution.

Job status responses include coarse product progress fields: `phase`,
`progress_percent`, `message`, and recent `events`. Current phases are
`queued`, `loading`, `running`, `saving_result`, `parsing_evidence`,
`completed`, `failed`, and `cancelled`.

Health and cleanup:

```powershell
python -m simio_mcp.server --call simio_health_check "{}"
python -m simio_mcp.server --call simio_health_check "{""write_probe"":false}"
python -m simio_mcp.server --call simio_get_metrics "{}"
python -m simio_mcp.server --call simio_get_metrics "{""format"":""prometheus""}"
python -m simio_mcp.server --call simio_probe_native_decoders "{}"
python -m simio_mcp.server --call simio_cleanup_artifacts "{""dry_run"":true}"
python -m simio_mcp.server --call simio_cleanup_artifacts "{""dry_run"":false,""confirm"":true}"
```

Cleanup is conservative by default. It only considers configured
`cleanup_roots`, protects audit/product log files, and deletes nothing unless
`dry_run=false` and `confirm=true`.

Controlled Process capabilities:

```powershell
python -m simio_mcp.server --call simio_get_process_capability_matrix "{""model_path"":""model\\SchedulingBicycleAssembly.spfx"",""template_id"":""bicycle-template""}"
python -m simio_mcp.server --call simio_apply_controlled_process_update "{""model_path"":""model\\SchedulingBicycleAssembly.spfx"",""output_model_path"":""runs\\process_time_update.spfx"",""template_id"":""bicycle-template"",""capability_id"":""processing_time"",""value"":""1"",""run_verification"":true}"
python -m simio_mcp.server --call simio_apply_controlled_assignment_update "{""model_path"":""model\\SchedulingBicycleAssembly.spfx"",""output_model_path"":""runs\\assignment_priority_update.spfx"",""result_model_path"":""runs\\assignment_priority_update.result.spfx"",""template_id"":""bicycle-template"",""capability_id"":""assignments_before_processing"",""assignment"":{""state"":""ModelEntity.Priority"",""expression"":""0""},""run_verification"":true}"
python -m simio_mcp.server --call simio_list_process_fragments "{""template_id"":""bicycle-template""}"
python -m simio_mcp.server --call simio_apply_process_fragment "{""model_path"":""model\\SchedulingBicycleAssembly.spfx"",""output_model_path"":""runs\\fragment_priority_update.spfx"",""result_model_path"":""runs\\fragment_priority_update.result.spfx"",""template_id"":""bicycle-template"",""fragment_id"":""before_processing_priority_assignment"",""variables"":{""state"":""ModelEntity.Priority"",""expression"":""0""},""run_verification"":true}"
python -m simio_mcp.server --call simio_validate_process_design_contract "{""template_id"":""bicycle-template"",""fragment_id"":""extension_backed_wip_logger"",""contract"":{""trigger"":""BeforeProcessing"",""implementation"":{""kind"":""extension_backed_fragment"",""fragment_id"":""extension_backed_wip_logger""},""parameters"":{""target_table"":""WipLog"",""entity_state"":""ModelEntity.Priority""}}}"
python -m simio_mcp.server --call simio_apply_extension_fragment "{""model_path"":""model\\SchedulingBicycleAssembly.spfx"",""output_model_path"":""runs\\extension_wip_logger.spfx"",""template_id"":""bicycle-template"",""fragment_id"":""extension_backed_wip_logger"",""variables"":{""target_table"":""WipLog"",""entity_state"":""ModelEntity.Priority""},""probe"":true}"
```

V1 is deliberately bounded: scalar properties such as `ProcessingTime` and
template-allowlisted Assignment rows can be controlled writes. V2 adds
template Process fragments, but a fragment is only a registered sequence of
those shallow operations. V3/V4 adds extension-backed fragments and Process
Design Contracts: MCP validates intent, extension availability, and controlled
parameter-table updates, while deep Add-on Process, standalone Process, Step,
and token-flow logic remains in a precompiled Simio User Extension.

`simio_dotnet_probe` is lightweight by default and does not load Simio runtime
assemblies. Use `{"deep_probe": true}` when you explicitly want reflection over
the installed API surface.

Inspect a model package:

```powershell
python -m simio_mcp.server --call simio_inspect_package "{""model_path"":""D:\\path\\model.spfx""}"
```

Run a plan:

```powershell
python -m simio_mcp.server --call simio_run_plan "{""model_path"":""D:\\path\\model.spfx"",""result_model_path"":""D:\\path\\result.spfx""}"
```

Run the small demo flow:

```powershell
python demos\simio_mcp_demo.py
python demos\simio_mcp_demo.py --run-plan
python demos\simio_mcp_demo.py --quantity 18
```

Run the local web demo UI:

```powershell
python demos\ui_demo.py --port 8765
```

Open `http://127.0.0.1:8765/`. The UI acts as a small host application: it
loads local model/result packages, calls MCP tools through the same
policy/audit path, and displays evidence, KPI summaries, experiment decisions,
metrics, and Desktop-readiness gates.

Read and update model tables:

```powershell
python -m simio_mcp.server --call simio_read_table "{""model_path"":""model\\SchedulingBicycleAssembly.spfx"",""table_name"":""ManufacturingOrders"",""where"":{""OrderId"":""Order_SG_1""}}"

python -m simio_mcp.server --call simio_update_table_rows "{""source_model_path"":""model\\SchedulingBicycleAssembly.spfx"",""output_model_path"":""runs\\scenario.spfx"",""table_name"":""ManufacturingOrders"",""updates"":[{""where"":{""OrderId"":""Order_SG_1""},""set"":{""Quantity"":""18""}}]}"

python -m simio_mcp.server --call simio_import_table_from_excel "{""source_model_path"":""model\\SchedulingBicycleAssembly.spfx"",""output_model_path"":""runs\\routing_import.spfx"",""table_name"":""Routings"",""import_file_path"":""data\\routing.xlsx"",""sheet_name"":""Routings"",""mode"":""replace""}"

python -m simio_mcp.server --call simio_update_schedule "{""source_model_path"":""model\\SchedulingBicycleAssembly.spfx"",""output_model_path"":""runs\\schedule_update.spfx"",""schedule_table_name"":""ResourcesSecondaryWorkers"",""updates"":[{""where"":{""ResourceName"":""Worker1""},""set"":{""Capacity"":""2""}}]}"

python -m simio_mcp.server --call simio_create_object_or_link "{""source_model_path"":""model\\SchedulingBicycleAssembly.spfx"",""output_model_path"":""runs\\structure_node.spfx"",""operation"":""create_node"",""node_type"":""BasicNode"",""name"":""MCP_Node_1"",""location"":{""x"":10,""y"":0,""z"":0}}"

python -m simio_mcp.server --call simio_create_object_or_link "{""source_model_path"":""runs\\structure_node.spfx"",""output_model_path"":""runs\\structure_path.spfx"",""operation"":""create_path"",""link_type"":""Path"",""from_node"":""BasicNode2"",""to_node"":""TransferNode1"",""vertices"":[{""x"":20,""y"":0,""z"":0}]}"
```

Simio may assign its own object name even when `name` is requested. Use the
returned `created.name` as `from_node` or `to_node` for subsequent link/path
creation.

Validate Desktop-readiness evidence:

```powershell
python -m simio_mcp.server --call simio_validate_desktop_readiness "{""model_path"":""runs\\structure_path.spfx"",""desktop_validation_rule_id"":""bicycle-template"",""object_names"":[""MCP_Node_1""],""strict"":true}"
```

This tool is intentionally conservative. It can automatically check package
readability, configured table/field/unit/expression rules, Process/add-on hook
text references, and whether created objects are referenced by routing/process
artifacts. It only returns `desktop_valid=true` when Desktop open/no-design-error
evidence is supplied through `desktop_probe` and all configured checks pass.
Headless run completion alone remains insufficient proof of Simio Desktop model
quality.

Generate application-neutral simulation evidence:

```powershell
python -m simio_mcp.server --call simio_generate_simulation_evidence "{""result_model_path"":""runs\\SchedulingBicycleAssembly.result.spfx"",""source_model_path"":""model\\SchedulingBicycleAssembly.spfx"",""model_id"":""bicycle-assembly"",""run_id"":""demo-run-1"",""external_refs"":{""app"":""demo"",""plan_id"":""optional-upstream-plan-id""}}"
```

The evidence contract is intentionally not tied to one application. It returns
stable fields such as `schema`, `evidence_id`, `model_ref`, `artifacts`,
`status`, `feasibility`, `kpis`, `coverage`, `warnings`, and
`business_summary`. App-specific identifiers belong under
`context.external_refs`. The JSON schema is in
`schemas/simulation-evidence-v1.schema.json`.

When a result package contains `TableStates.sqlite` plus model table XML, the
evidence generator resolves Simio row-index references back to business fields
such as `OrderId`, `Customer`, `RoutingKey`, `MaterialName`, and `Sequence`.
It also reports order delivery counts, lateness minutes, scheduled resource
minutes, routing operation counts, queue length/time, WIP, station-content, and
resource/log metrics when runtime logs or stats are available in supported
text/SQLite exports. Queue metrics and station-content metrics are kept
separate: station content is not reported as queue length unless a queue-specific
source exists. Opaque native binary logs and stats remain marked as detected but
not decoded unless an official Simio assembly/export decoder is available; the
server does not invent utilization, queue, or WIP metrics from unreadable binary
payloads.

Normalize experiment results:

```powershell
python -m simio_mcp.server --call simio_normalize_experiment_results "{""experiments"":[{""experiment_id"":""base"",""replications"":[{""cost"":10},{""cost"":12}]},{""experiment_id"":""alt"",""replications"":[{""cost"":8},{""cost"":9}]}],""objective_key"":""cost"",""objective_sense"":""minimize""}"
```

For production-style experiment comparison, configure `experiment_mappings`
and pass `experiment_mapping_id`. A mapping can register experiment ID/name
fields, response variables and aliases, units, response sense, objective
weights, confidence-interval interpretation policy, and business thresholds.
The output remains `simio.experiment_comparison.v1` and adds traceable
`response_registry`, `confidence_interpretation`, `business_thresholds`, and
`multi_objective_ranking` fields. This avoids treating every Simio model as if
its experiment, response, objective, and decision-threshold names were the same.

```powershell
python -m simio_mcp.server --call simio_normalize_experiment_results "{""experiment_mapping_id"":""bicycle-experiment"",""experiments"":[{""Scenario"":""base"",""replications"":[{""TotalCost"":11800,""OnTimeRate"":0.93},{""TotalCost"":12100,""OnTimeRate"":0.94}]},{""Scenario"":""alt"",""replications"":[{""TotalCost"":11200,""OnTimeRate"":0.97},{""TotalCost"":11300,""OnTimeRate"":0.98}]}],""baseline_id"":""base""}"
```

For multiple model templates, configure `result_mappings` and pass
`mapping_id` to `simio_generate_simulation_evidence`. Mappings can override the
output table, order table, routing table, queue/WIP/station-content source
tables, and field aliases while preserving the same
`simio.simulation_evidence.v1` schema.

For stronger governance, configure `template_registry` and pass `template_id`
to `simio_generate_simulation_evidence`. The generated evidence freezes
`template_id`, `template_version`, source model path, supported tables, expected
outputs, time-unit policy, known limitations, validation checklist, selected
mapping, and template validation status. This keeps evidence traceable when
multiple Simio model templates are used in parallel.

Versioned example evidence files are under `schemas/examples/` and are
validated by the default test suite.

## Design Discipline

`simio_run_plan` reports separate evidence flags for project loading, model
selection, plan execution, result saving, and result parsing. A completed
headless run is not reported as proof that a model is clean in Simio Desktop.

`allow_design_errors` defaults to `false`. If enabled for diagnostics, the
result is marked as diagnostic evidence only.
