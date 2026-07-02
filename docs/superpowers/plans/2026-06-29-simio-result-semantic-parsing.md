# Simio Result Semantic Parsing Implementation Plan

> **For agentic workers:** Use the superpowers-style spec-first workflow:
> only mark parsed KPIs as complete when they are derived from explicit Simio
> artifacts. Keep undecoded binary logs as coverage, not invented metrics.

**Goal:** Improve `simio_generate_simulation_evidence` so result packages expose
business-readable semantics instead of only Simio internal row indexes.

**Architecture:** Resolve `TableStates.sqlite` row-index references back through
model table XML, then compute conservative KPIs from known fields.

**Tech Stack:** Python, SQLite, `.spfx` package XML, pytest, local MCP smoke call

---

### Task 1: Resolve business references

**Files:**
- Modify: `simio_mcp/package.py`
- Modify: `tests/test_package.py`

- [x] **Step 1: Parse order and routing mapping tables**

Read `ManufacturingOrders.xml` and `Routings.xml` from the result package.

- [x] **Step 2: Resolve output row references**

Map `ManufacturingOrdersOutput` `OrderId` and `RoutingKey` row indexes back to
business fields such as `OrderId`, `Customer`, `RoutingKey`, `MaterialName`, and
`Sequence`.

- [x] **Step 3: Add tests**

Added tests that verify resolved order/routing values from SQLite row indexes.

### Task 2: Compute conservative semantic KPIs

**Files:**
- Modify: `simio_mcp/package.py`
- Modify: `schemas/simulation-evidence-v1.schema.json`

- [x] **Step 1: Add scheduled resource load KPIs**

Compute scheduled processing minutes by resource from scheduled start/end times.

- [x] **Step 2: Add delivery KPIs**

Compute order count, orders with ship dates, on-time count, late count, and
lateness minutes from due dates and `ManufacturingOrders` plan states.

- [x] **Step 3: Add routing operation counts**

Summarize operation counts by resolved routing key, material, and sequence.

### Task 3: Verify and document

**Files:**
- Modify: `README.md`
- Modify: `docs/simio-mcp-spec.md`

- [x] **Step 1: Run pytest**

`python -m pytest -q` passed with 12 tests.

- [x] **Step 2: Run smoke evidence generation**

Generated semantic evidence from `runs\SchedulingBicycleAssembly.result.spfx`.
Smoke output included 546 scheduled operations, 30 orders with ship dates,
29 on-time orders, 1 late order, resource scheduled minutes, and resolved
operation samples.

- [x] **Step 3: Update docs**

Documented the new semantic KPI coverage and kept binary log/stat decoding as a
known limitation.
