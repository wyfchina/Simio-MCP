# Simio MCP Deployment Guide

## Purpose

This guide describes a production-like local Windows deployment for Simio MCP.
It keeps the server as a governed local engine component: host applications own
users, UI, business persistence, and final authorization.

## Operator Checklist

1. Install Python 3.10+ and Simio on the licensed Windows host.
2. Compile the local bridge with `scripts\compile_dotnet_bridge.ps1`.
3. Create `simio_mcp_config.json` with explicit read, write, import, cleanup,
   audit, product log, and job store paths.
4. Start or verify the RLM license service before long Simio runs.
5. Start the server with `python -m simio_mcp.server` or the installed
   `simio-mcp` console script.
6. Run `python -m simio_mcp.server --health` and verify `status` is not
   `not_ready`.
7. Back up configuration, audit logs, product logs, job store snapshots, source
   model packages, and retained run result packages.

## Windows Service Or Scheduled Task

Run the server from `D:\Documents\MCP_Simio` with a fixed working directory so
relative roots in `simio_mcp_config.json` remain stable. Redirect stderr/stdout
to operator logs if the MCP client does not capture them.

Use `simio_health_check` after service startup. A degraded status is acceptable
for demo hosts when Simio is not installed, but production run tools should not
be exposed until Simio and writable roots are ready.

In strictly read-only validation windows, call `simio_health_check` with
`{"write_probe": false}` or configure `health_write_probe=false`. This reports
path existence/readiness without creating temporary probe files.

## Host Authorization Boundary

The host application owns authentication, user management, business
authorization, and tenant policy. Simio MCP can enforce a lightweight
host-facing contract by requiring `_context`, checking configured tenant
allowlists, checking tool-class roles, and writing redacted caller summaries to
audit/product logs. Do not expose the MCP server directly to untrusted users.

## Job Store

Configure `job_store_path` under a backed-up local directory such as `.tmp`.
The store persists job status snapshots for query after restart. It is not a
distributed worker queue: if the server stops while a Simio job is queued or
running, the recovered record is marked interrupted and must be resubmitted by
the host application if desired.

## Retention And Cleanup

Use `simio_cleanup_artifacts` with `dry_run=true` first. Confirmed cleanup must
use configured `cleanup_roots`; audit and product log files are protected by
default.
