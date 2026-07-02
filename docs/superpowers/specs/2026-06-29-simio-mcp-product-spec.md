# Simio MCP Product Specification

## Goal

Promote the local Simio MCP server from an exploratory integration into a
documented, testable component that can be called by Codex, a host application,
or another MCP client to inspect models, create derived scenarios, run Simio,
extract results, compare scenarios, and generate application-neutral simulation
evidence.

## Product Boundary

The MCP server owns Simio-facing automation:

- `.spfx` package inspection and table extraction.
- Derived `.spfx` creation for parameter, routing, schedule, and structural
  changes.
- Local Simio .NET API execution through the bridge.
- Result package inspection and conservative KPI extraction.
- Application-neutral simulation evidence JSON.

The host application owns product workflow concerns:

- User authentication and authorization.
- Model and path allowlists.
- Persistent storage of evidence.
- Business-specific field mapping.
- UI flow and approval gates.
- Final user-facing explanation, usually with LLM assistance.

## Output Contracts

### Simulation Evidence

`simio_generate_simulation_evidence` returns
`simio.simulation_evidence.v1`. The schema is stored in
`schemas/simulation-evidence-v1.schema.json`.

Application-specific references must be nested under
`context.external_refs`. The server must not add ASOP-only, SDBR-only, or other
host-only required fields to the core contract.

### Derived Models

Any mutation-style tool must write a new package to `output_model_path` and must
not overwrite the source model. Examples include table updates, schedule
updates, Excel imports, and object/link creation.

### Run Results

Run tools should separate:

- project load status
- model selection status
- run completion status
- result save status
- result parsing status

A successful headless run is not the same as Simio Desktop validation.

## MCP API Surface

The current capability surface is recorded in `docs/simio-mcp-spec.md`.
Tool-level input schemas are declared in `simio_mcp/server.py`.

## Evidence Policy

The server may only return a KPI as available when it is parsed from a known
artifact. Logs or stats that are found but not decoded must be reported through
coverage and unavailable KPI lists.

## Testing

The minimum acceptance set is:

- MCP tool registration tests.
- Package inspection tests.
- Table/result extraction tests.
- Simulation evidence generation tests.
- Runtime smoke calls when a local Simio result package is available.

## Open Product Gaps

The detailed product backlog is recorded in
`docs/product-mcp-gap-roadmap.md`. The highest priority gaps are:

- Governance: path allowlists, tool permission classes, audit logs, overwrite
  protection, input limits.
- Runtime reliability: cancellation, queueing, progress, stable error codes,
  and structured service configuration.
- Evidence maturity: schema validation tests, versioned examples, compatibility
  policy, and multi-template result mapping.
- Simio semantic depth: decoding `.stats` and resource logs, queue/WIP
  semantics, experiment/replication contracts, and structural semantic
  validation.
- Delivery: packaging, CI layering, deployment guide, and retention/cleanup
  policy.
