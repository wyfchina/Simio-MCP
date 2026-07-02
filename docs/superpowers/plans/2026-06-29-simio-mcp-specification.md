# Simio MCP Specification Implementation Plan

> **For agentic workers:** Use the superpowers-style spec-first workflow:
> document the boundary, implement or verify against the boundary, then update
> the completion ledger only when repeatable evidence exists.

**Goal:** Add durable specification records and functional documentation for the
Simio MCP server without writing to the SDBR repository.

**Architecture:** Keep the authoritative product contract in
`docs/simio-mcp-spec.md`, keep superpowers-style design notes under
`docs/superpowers/specs`, and keep implementation plans under
`docs/superpowers/plans`.

**Tech Stack:** Markdown, pytest, local MCP smoke calls

---

### Task 1: Establish the authoritative MCP spec

**Files:**
- Create: `docs/simio-mcp-spec.md`

- [x] **Step 1: Define status vocabulary**

Added `[VERIFIED]`, `[PARTIAL]`, `[DEFERRED]`, and `[DESIGN]` status meanings.

- [x] **Step 2: Record architecture and safety boundary**

Recorded local Simio .NET API boundary, derived-model rule, design-error policy,
and evidence caveats.

- [x] **Step 3: Record current capability ledger**

Added capability IDs from `SIMIO-MCP-001` through `SIMIO-MCP-018`.

- [x] **Step 4: Record simulation evidence contract**

Linked `schemas/simulation-evidence-v1.schema.json` and summarized available
and unavailable KPI behavior.

### Task 2: Add superpowers-style product spec

**Files:**
- Create: `docs/superpowers/specs/2026-06-29-simio-mcp-product-spec.md`

- [x] **Step 1: Separate MCP and host application responsibilities**

Documented what the MCP server owns and what the host application owns.

- [x] **Step 2: Define output contract policy**

Documented simulation evidence, derived models, and run result boundaries.

- [x] **Step 3: Record product gaps**

Listed Portal, Server Connector, binary log decoding, schema validation, model
registry, and multi-shape examples as future gaps.

### Task 3: Link the spec from README

**Files:**
- Modify: `README.md`

- [x] **Step 1: Add a specification section**

Add links to the authoritative spec, JSON Schema, and superpowers design notes.

- [x] **Step 2: Run tests**

Run `python -m pytest -q` after documentation updates.
