# Product MCP Gap Roadmap

## Purpose

This document records the product-level MCP capabilities that are not yet
implemented in the Simio MCP server but are needed before the server should be
treated as a production integration component.

The current implementation is useful for local validation, demonstrations, and
controlled application integration. P0 items and many P1/P2 rollout/depth items
are now implemented locally; remaining gaps are tracked by the table status
below rather than by priority alone.

## Priority Definitions

- `P0`: required before production application use.
- `P1`: required for robust multi-user or multi-model rollout.
- `P2`: valuable product depth or enterprise polish.

## Future Capability Backlog

| ID | Gap | Priority | Current State | Target Capability | Acceptance Evidence |
| --- | --- | --- | --- | --- | --- |
| PMCP-GOV-001 | Path allowlist and workspace policy | P0 | Implemented 2026-06-29. | Server enforces configured read/write roots for model, run, import, and result paths. | Tests reject paths outside configured roots and allow valid workspace paths. |
| PMCP-GOV-002 | Tool permission classes | P0 | Implemented 2026-06-29. | Tools are classified as read, derive-model, run-simulation, and structural-mutation; host or config can disable classes. | Tool calls fail with stable authorization errors when class is disabled. |
| PMCP-GOV-003 | Audit log | P0 | Implemented 2026-06-29. | Every tool call records timestamp, tool, caller/context, input redaction summary, output artifact paths, status, and error code. | Audit file/store test plus smoke call showing an immutable entry. |
| PMCP-GOV-004 | Output overwrite protection | P0 | Implemented 2026-06-29. | Mutation/run tools prevent accidental overwrite unless explicit `overwrite=true` and policy allows it. | Tests cover existing output rejection and explicit overwrite behavior. |
| PMCP-GOV-005 | Input size and shape limits | P0 | Implemented 2026-06-29. | Configurable limits for row counts, file sizes, scenario update counts, and max result rows. | Tests reject oversized table imports and oversized update payloads with stable errors. |
| PMCP-RUN-001 | Timeout and cancellation model | P0 | Implemented 2026-06-29. | Long-running Simio execution exposes run IDs, timeout policy, and cancellation support where the backend can honor it. | Smoke test starts a long run, cancels it, and records final canceled status. |
| PMCP-RUN-002 | Run queue and concurrency control | P0 | Implemented 2026-06-30 with durable status snapshots. | Configurable queue limits concurrent Simio runs to protect license/runtime resources; job status snapshots survive restart, while unfinished jobs are marked interrupted. | Tests simulate queuing/rejection, persisted completed jobs, and interrupted recovery. |
| PMCP-RUN-003 | Progress reporting | P1 | Implemented 2026-06-29. | Long tasks report coarse stages: queued, loading, running, saving result, parsing evidence, completed/failed. | Job tests assert phase/progress/message/events. |
| PMCP-RUN-004 | Stable error code taxonomy | P0 | Implemented 2026-06-29. | Standard error codes for path policy, missing model, Simio license, bridge failure, timeout, parse failure, validation failure, and unsupported model feature. | Tests assert error codes for representative failure cases. |
| PMCP-RUN-005 | Structured service configuration | P0 | Implemented 2026-06-29. | Config file/env settings define Simio install path, model roots, run roots, temp directory, license policy, timeouts, and enabled tool classes. | Server starts with config and rejects invalid config with clear diagnostics. |
| PMCP-OBS-001 | Product logging | P1 | Implemented 2026-06-29. | JSONL or standard logger output for server lifecycle, tool start/end, bridge calls, warnings, and parse coverage. | Tests verify product JSONL start/end entries; run tools emit bridge/coverage events. |
| PMCP-OBS-002 | Health check and readiness | P1 | Implemented 2026-06-29. | Product health/readiness endpoint or MCP resource summarizes server, config, Simio install, RLM/license, bridge, and writable roots. | `simio_health_check` and CLI `--health` tests produce machine-readable readiness states. |
| PMCP-OBS-003 | Metrics | P2 | Implemented 2026-06-29. | Optional counters/timers for tool calls, run duration, queue depth, parse duration, failures, and result sizes. | `simio_get_metrics` tests validate JSON and Prometheus text metric names and values. |
| PMCP-EVD-001 | JSON Schema validation in tests | P0 | Implemented 2026-06-29. | Evidence generation tests validate against `schemas/simulation-evidence-v1.schema.json`. | Unit test fails if evidence violates schema. |
| PMCP-EVD-002 | Versioned evidence examples | P1 | Implemented 2026-06-29. | Curated example JSON files for common result shapes: successful run, warnings, missing business output, missing result, partial semantic coverage. | Example files validate against schema and are referenced from README/spec. |
| PMCP-EVD-003 | Evidence compatibility policy | P1 | Implemented 2026-06-29. | Document additive-change rules, deprecation policy, and consumer expectations for unknown fields. | Spec includes compatibility rules and schema tests preserve required fields. |
| PMCP-SEM-001 | Decode `Interactive_Results.stats` | P1 | Implemented 2026-06-29 for supported SQLite/text exports; opaque native binary remains detected-not-decoded. | Use available exported/decoded stats to populate aggregate metrics such as WIP, throughput, and station content where present. | Tests validate decoded `.stats` metrics flow into evidence. |
| PMCP-SEM-002 | Decode resource state/capacity logs | P1 | Implemented 2026-06-29 for supported delimited text exports; opaque native binary remains detected-not-decoded. | Parse resource state/capacity intervals to compute busy/starved/blocked/scheduled capacity with conservative coverage labels. | Tests validate utilization-related metrics from decoded logs. |
| PMCP-SEM-003 | Queue and WIP semantics | P2 | Implemented 2026-06-29 for decoded TableStates/text/SQLite stats sources. | Provide explicitly labeled queue, station-content, and WIP KPIs when decoded stats/logs support them. | Tests verify queue/WIP/station KPIs and that station content is not reported as queue length. |
| PMCP-SEM-007 | Native result artifact decoder probing | P2 | Implemented 2026-06-29 as official assembly/export probing. | Detect official Simio API candidates for opaque `.stats` / `.log` decoding or export; keep unsupported binaries as coverage, not inferred KPIs. | `simio_probe_native_decoders` and runtime decoder-attempt tests return stable unsupported status when no official decoder is available. |
| PMCP-SEM-004 | Model result mapping registry | P1 | Implemented 2026-06-29. | Configurable registry maps template/model IDs to output tables, field names, ID fields, due-date fields, and resource fields. | Tests cover default parser and a custom mapped output/order/routing fixture. |
| PMCP-SEM-008 | Formal model template registry | P1 | Implemented 2026-06-30. | Register TemplateID, TemplateVersion, SourceModelPath, SupportedTables, ExpectedOutputs, TimeUnitPolicy, KnownLimitations, and ValidationChecklist; evidence freezes the selected template metadata. | Template registry tests cover list/get tools, evidence metadata, and incomplete template warnings. |
| PMCP-SEM-005 | Replication and experiment comparison contract | P1 | Implemented 2026-06-30 with decision-rule governance. | Standard contract for experiment responses, replications, confidence intervals, scenario deltas, ranking, model-specific experiment result mappings, response registries, CI interpretation, multi-objective ordering, and business thresholds. | Tests validate `simio.experiment_comparison.v1` with replication summaries, deltas, ranking, mapped response aliases, threshold pass/fail, baseline CI interpretation, and weighted multi-objective ranking. |
| PMCP-SEM-006 | Structural mutation semantic validation | P1 | Implemented 2026-06-29. | Validate whether newly created nodes/paths are referenced by routing/process logic or explicitly mark them as unconnected. | Structural semantic tests cover connected and unconnected derived packages. |
| PMCP-SEM-009 | Desktop-readiness validation gate | P1 | Implemented 2026-06-30 as a conservative readiness gate. | Validate package readability, table fields, time-unit policy, expression fields, Process/add-on hook references, object runtime references, headless run evidence, and supplied Desktop open/no-design-error proof. | Tests prove missing Desktop proof stays partial, valid proof plus rules can pass, and missing fields/units/expressions fail. |
| PMCP-SEM-010 | Controlled Process capability matrix | P1 | Implemented 2026-07-02 for V1 shallow Process properties and controlled Assignment rows. | Template-governed matrix identifies discovered/readable/writable/run-verified Process candidates and permits controlled scalar property updates plus allowlisted Assignment row appends. Deep Add-on Process, task collection editing, standalone Process, and Step generation remain future work. | Unit tests cover default/template candidates, proven `ProcessingTime` and Assignment verification state, allowlist rejection, read-only rejection, and tool registration; licensed smoke verified save/reload/run for `AssignmentsBeforeProcessing` using `ModelEntity.Priority`. |
| PMCP-SEM-011 | Template Process fragment copy | P1 | Implemented 2026-07-02 for V2 controlled fragment application. | Template registry can define reusable Process fragments as ordered shallow operations, with variable substitution and application to derived models through controlled scalar/Assignment capabilities. Free Process/Step/token-flow generation remains future work. | Unit tests cover fragment list/get, variable rendering, unsafe operation rejection, tool registration, and mocked apply orchestration. |
| PMCP-SEM-012 | Extension-backed Process fragments | P1 | Implemented 2026-07-02 for V3 registry/probe/validation gates. | Deep Process behavior may be represented only as a template-declared requirement on a precompiled Simio User Extension; MCP validates registry metadata, DLL paths, and official extension interface probe evidence before reporting the fragment available. MCP still does not free-generate internal Add-on Process, Step, or token-flow logic. | Unit tests cover extension registry list/get, extension_reference fragment rendering, unavailable DLL errors, mocked matching probe success, and tool registration; real availability depends on an installed extension DLL. |
| PMCP-SEM-013 | Process Design Contract and Extension Authoring Kit | P1 | Implemented 2026-07-02 for V4 contract validation and controlled extension-backed apply. | Replace the earlier full Process DSL/editor target with a safer contract layer: trigger, fragment, parameters, expected outputs, validation rules, authoring-kit skeleton, controlled parameter-table updates, optional run/Desktop-readiness checks. | Unit tests cover valid contracts, unsafe free-form Step rejection, extension-backed parameter-table application, and tool registration; `extension_authoring_kit/` provides the starter contract and C# skeleton. |
| PMCP-ADAPT-001 | Simio Portal adapter | P2 | Portal-shaped boundary exists; no Portal API implementation. | Submit models/runs to Simio Portal and normalize returned results to the same MCP contracts. | Portal smoke test or mocked contract test returns standard evidence. |
| PMCP-ADAPT-002 | Simio Server Connector adapter | P2 | Server Connector is not implemented. | Add Server Connector execution mode behind the same tool contract. | Mocked connector test plus documented config. |
| PMCP-ADAPT-003 | Host integration SDK/examples | P1 | Implemented 2026-06-29. | Minimal examples for a host application calling LLM, validating parameters, invoking MCP, storing evidence, and asking LLM for explanation. | `demos/host_integration_demo.py` exercises the host evidence/explanation pattern without network. |
| PMCP-SEC-001 | Host authorization context contract | P1 | Implemented 2026-06-30 as optional host context enforcement. | Accept redacted caller/tenant/role context, enforce configured tenant and tool-class role policy, and audit caller summaries. | Tests cover required context, tenant denial, role denial, allowed context, and audit summary. |
| PMCP-DEL-001 | Packaging and versioning | P1 | Implemented 2026-06-29. | Package metadata, versioned releases, install instructions, lockfile/dependency policy, and upgrade notes. | `pyproject.toml` exposes package metadata and `simio-mcp` console script. |
| PMCP-DEL-002 | CI test layering | P1 | Implemented 2026-06-29. | Separate mock/package tests from optional licensed Simio smoke tests. | Default `python -m pytest -q` passes without Simio; licensed marker is registered. |
| PMCP-DEL-003 | Deployment guide | P1 | Implemented 2026-06-29. | Production-like deployment notes for Windows service/task, environment config, logs, temp cleanup, license/RLM startup, backup, and recovery. | `docs/deployment-guide.md` records operator startup/health/retention steps. |
| PMCP-DEL-004 | Data retention and cleanup | P1 | Implemented 2026-06-29. | Policy for retaining result models, derived models, temp SQLite extracts, logs, and audit records. | `simio_cleanup_artifacts` tests cover dry-run, confirmed deletion, and path policy. |

## Recommended Development Order

1. `P0` governance and reliability:
   `PMCP-GOV-001`, `PMCP-GOV-002`, `PMCP-GOV-003`,
   `PMCP-GOV-004`, `PMCP-GOV-005`, `PMCP-RUN-001`,
   `PMCP-RUN-002`, `PMCP-RUN-004`, `PMCP-RUN-005`, and
   `PMCP-EVD-001`.
2. `P1` rollout readiness:
   progress/status, logging, health/readiness, versioned evidence examples,
   compatibility policy, model result mapping registry, host examples,
   packaging, CI layering, deployment, and cleanup.
3. `P1/P2` Simio depth:
   stats/log decoding, experiment/replication contracts, structural semantic
   validation, Portal adapter, and Server Connector adapter.

## P0 Implementation Record

As of 2026-06-29, the following P0 items are implemented and covered by
repeatable tests:

- `PMCP-GOV-001`: path allowlist and workspace policy through
  `simio_mcp/config.py` and `simio_mcp/governance.py`.
- `PMCP-GOV-002`: tool permission classes using `read`, `derive_model`,
  `run_simulation`, `structural_mutation`, and `admin`.
- `PMCP-GOV-003`: JSONL audit log for `tools/call` and CLI `--call`.
- `PMCP-GOV-004`: output overwrite protection with explicit `overwrite=true`
  plus config-level `allow_overwrite=true`.
- `PMCP-GOV-005`: configured limits for result rows, table updates, scenario
  table updates, import file size, and timeout seconds.
- `PMCP-RUN-001`: timeout errors are normalized to `SIMIO_MCP_TIMEOUT`; job
  cancellation is supported for queued jobs and best-effort for running jobs.
- `PMCP-RUN-002`: in-process job queue with configurable concurrency and queue
  size plus SQLite job status snapshots; unfinished jobs from prior processes
  are marked `SIMIO_MCP_JOB_INTERRUPTED`.
- `PMCP-RUN-004`: stable error codes for policy, queue, timeout, job, argument,
  unknown-tool, and generic tool failures.
- `PMCP-RUN-005`: structured service configuration via
  `simio_mcp_config.json` or `SIMIO_MCP_CONFIG`.
- `PMCP-EVD-001`: generated simulation evidence is validated against
  `schemas/simulation-evidence-v1.schema.json` in tests.

The P0 implementation intentionally remains local-process scoped. Live
queued/running jobs are not resumed after server restart; terminal/interrupted
status snapshots and audit logs are the durable trail.

## P1 Product Readiness Implementation Record

As of 2026-06-29, the product-rollout P1 items are implemented:

- `PMCP-RUN-003`: job progress fields and event history.
- `PMCP-OBS-001`: product JSONL logging for lifecycle/tool/bridge/coverage.
- `PMCP-OBS-002`: `simio_health_check` and CLI `--health`.
- `PMCP-OBS-002`: health checks support read-only mode with
  `write_probe=false` / `health_write_probe=false`.
- `PMCP-EVD-002`: schema-validated versioned evidence examples.
- `PMCP-EVD-003`: v1 compatibility policy.
- `PMCP-SEM-004`: lightweight result mapping registry.
- `PMCP-SEM-008`: formal model template registry and evidence traceability
  metadata.
- `PMCP-SEM-009`: Desktop-readiness gate for configured design rules and
  external Desktop proof.
- `PMCP-ADAPT-003`: host integration demo.
- `PMCP-SEC-001`: optional `_context` caller/tenant/role contract and audit
  summaries for host-managed authorization.
- `PMCP-DEL-001` through `PMCP-DEL-004`: packaging metadata, CI marker,
  deployment guide, and cleanup tool.

## P1 Simio Semantic Depth Implementation Record

As of 2026-06-29, the second P1 group is implemented:

- `PMCP-SEM-001`: supported `.stats` SQLite/text export decoding.
- `PMCP-SEM-002`: supported resource/capacity `.log` text export decoding.
- `PMCP-SEM-003`: queue, WIP, and station-content semantic KPI extraction
  from decoded TableStates/text/SQLite stats sources.
- `PMCP-SEM-005`: `simio.experiment_comparison.v1` contract with confidence
  intervals, deltas, ranking, experiment result mappings, response variable
  registry, confidence-interval interpretation, multi-objective ranking, and
  business threshold evaluation.
- `PMCP-SEM-006`: structural routing/process/table reference validation and
  caveats.
- `PMCP-SEM-007`: official native decoder/export capability probing plus
  decoder-attempt reporting for unsupported opaque artifacts.
- `PMCP-SEM-009`: `simio.desktop_readiness.v1` gate for Desktop-open proof,
  table field/unit/expression rules, Process/add-on hook references, object
  runtime references, and headless evidence.
- `PMCP-SEM-010` through `PMCP-SEM-013`: Process capability matrix, controlled
  shallow Process fragment application, extension-backed fragment validation,
  and Process Design Contracts for precompiled Simio User Extensions.

Opaque native binary log/stat payloads remain undecoded unless an official
Simio assembly/export path is available; the server records decoder attempts and
does not infer metrics from binary payloads.

## Non-Goals For The Current Demo Phase

- Multi-tenant production authorization.
- Portal or Server Connector execution.
- Opaque native binary log/stat reverse engineering without a supported
  export/assembly contract.
- Fully automated Desktop UI validation automation. The implemented
  Desktop-readiness gate requires supplied Desktop proof before claiming
  `desktop_valid=true`.
- Any ASOP-only or SDBR-only evidence fields in the core schema.
- A full free-form Simio Process DSL/editor that generates arbitrary Add-on
  Process, Step, or token-flow logic. The supported product path is controlled
  shallow updates plus extension-backed contracts.

## Change Log

| Date | Change |
| --- | --- |
| 2026-06-30 | Added conservative Desktop-readiness validation gate for package rules, Process/add-on hooks, object runtime references, headless evidence, and supplied Desktop proof. |
| 2026-06-30 | Extended experiment comparison from generic statistics to governed decision contracts: result mappings, response registry, confidence interpretation, multi-objective ranking, and business thresholds. |
| 2026-06-29 | Implemented and recorded P0 productization controls. |
| 2026-06-29 | Added product-level MCP gap roadmap for future development. |
