from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import MCPConfig


SIMIO_MCP_PATH_DENIED = "SIMIO_MCP_PATH_DENIED"
SIMIO_MCP_TOOL_CLASS_DISABLED = "SIMIO_MCP_TOOL_CLASS_DISABLED"
SIMIO_MCP_OUTPUT_EXISTS = "SIMIO_MCP_OUTPUT_EXISTS"
SIMIO_MCP_LIMIT_EXCEEDED = "SIMIO_MCP_LIMIT_EXCEEDED"
SIMIO_MCP_QUEUE_FULL = "SIMIO_MCP_QUEUE_FULL"
SIMIO_MCP_RUN_ALREADY_ACTIVE = "SIMIO_MCP_RUN_ALREADY_ACTIVE"
SIMIO_MCP_JOB_NOT_FOUND = "SIMIO_MCP_JOB_NOT_FOUND"
SIMIO_MCP_JOB_CANCELLED = "SIMIO_MCP_JOB_CANCELLED"
SIMIO_MCP_UNSUPPORTED_ARTIFACT_FORMAT = "SIMIO_MCP_UNSUPPORTED_ARTIFACT_FORMAT"
SIMIO_MCP_NATIVE_DECODER_UNAVAILABLE = "SIMIO_MCP_NATIVE_DECODER_UNAVAILABLE"
SIMIO_MCP_JOB_INTERRUPTED = "SIMIO_MCP_JOB_INTERRUPTED"
SIMIO_MCP_AUTH_REQUIRED = "SIMIO_MCP_AUTH_REQUIRED"
SIMIO_MCP_TENANT_DENIED = "SIMIO_MCP_TENANT_DENIED"
SIMIO_MCP_ROLE_DENIED = "SIMIO_MCP_ROLE_DENIED"


class MCPPolicyError(Exception):
    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


@dataclass(frozen=True)
class ToolPolicy:
    tool_class: str
    read_paths: tuple[str, ...] = ()
    write_paths: tuple[str, ...] = ()
    import_paths: tuple[str, ...] = ()
    limit_keys: tuple[str, ...] = ("max_rows", "max_table_rows")


def _resolve_candidate(value: Any, base_dir: Path) -> Path | None:
    if value in (None, ""):
        return None
    path = Path(str(value))
    if not path.is_absolute():
        path = base_dir / path
    return path.resolve(strict=False)


def _is_within(path: Path, roots: tuple[Path, ...]) -> bool:
    return any(path == root or path.is_relative_to(root) for root in roots)


def _validate_path(path: Path, roots: tuple[Path, ...], role: str, key: str) -> None:
    if not _is_within(path, roots):
        raise MCPPolicyError(
            SIMIO_MCP_PATH_DENIED,
            f"{role} path is outside configured allowlist: {key}",
            {"path": str(path), "role": role, "key": key, "allowed_roots": [str(root) for root in roots]},
        )


def _validate_path_keys(args: dict[str, Any], keys: tuple[str, ...], roots: tuple[Path, ...], role: str, config: MCPConfig) -> None:
    for key in keys:
        value = args.get(key)
        values = value if isinstance(value, list) else [value]
        for index, item in enumerate(values):
            path = _resolve_candidate(item, config.base_dir)
            if path is not None:
                path_key = f"{key}[{index}]" if isinstance(value, list) else key
                _validate_path(path, roots, role, path_key)


def _validate_write_paths(args: dict[str, Any], policy: ToolPolicy, config: MCPConfig) -> None:
    for key in policy.write_paths:
        path = _resolve_candidate(args.get(key), config.base_dir)
        if path is None:
            continue
        _validate_path(path, config.write_roots, "write", key)
        if path.exists() and not (bool(args.get("overwrite", False)) and config.allow_overwrite):
            raise MCPPolicyError(
                SIMIO_MCP_OUTPUT_EXISTS,
                f"Output path already exists: {key}",
                {"path": str(path), "key": key, "allow_overwrite": config.allow_overwrite},
            )


def _len_if_list(value: Any) -> int | None:
    return len(value) if isinstance(value, list) else None


def validate_limits(args: dict[str, Any], config: MCPConfig, policy: ToolPolicy | None = None) -> None:
    policy = policy or ToolPolicy("read")
    for key in policy.limit_keys:
        if key in args and args[key] is not None and int(args[key]) > config.max_rows:
            raise MCPPolicyError(
                SIMIO_MCP_LIMIT_EXCEEDED,
                f"{key} exceeds configured max_rows.",
                {"key": key, "value": int(args[key]), "max_rows": config.max_rows},
            )
    if "timeout_seconds" in args and args["timeout_seconds"] is not None and int(args["timeout_seconds"]) > config.max_timeout_seconds:
        raise MCPPolicyError(
            SIMIO_MCP_LIMIT_EXCEEDED,
            "timeout_seconds exceeds configured maximum.",
            {"value": int(args["timeout_seconds"]), "max_timeout_seconds": config.max_timeout_seconds},
        )
    update_count = _len_if_list(args.get("updates"))
    if update_count is not None and update_count > config.max_table_updates:
        raise MCPPolicyError(
            SIMIO_MCP_LIMIT_EXCEEDED,
            "updates exceeds configured maximum.",
            {"value": update_count, "max_table_updates": config.max_table_updates},
        )
    table_updates = args.get("table_updates")
    if isinstance(table_updates, list):
        if len(table_updates) > config.max_scenario_table_updates:
            raise MCPPolicyError(
                SIMIO_MCP_LIMIT_EXCEEDED,
                "table_updates exceeds configured maximum.",
                {"value": len(table_updates), "max_scenario_table_updates": config.max_scenario_table_updates},
            )
        for index, update in enumerate(table_updates):
            nested = _len_if_list(update.get("updates") if isinstance(update, dict) else None)
            if nested is not None and nested > config.max_table_updates:
                raise MCPPolicyError(
                    SIMIO_MCP_LIMIT_EXCEEDED,
                    "nested table update exceeds configured maximum.",
                    {"index": index, "value": nested, "max_table_updates": config.max_table_updates},
                )


def validate_tool_call(tool_name: str, args: dict[str, Any], policy: ToolPolicy, config: MCPConfig) -> None:
    validate_host_context(tool_name, args, policy, config)
    if policy.tool_class not in config.enabled_tool_classes:
        raise MCPPolicyError(
            SIMIO_MCP_TOOL_CLASS_DISABLED,
            f"Tool class is disabled: {policy.tool_class}",
            {"tool_name": tool_name, "tool_class": policy.tool_class},
        )
    _validate_path_keys(args, policy.read_paths, config.read_roots, "read", config)
    _validate_path_keys(args, policy.import_paths, config.import_roots, "import", config)
    for key in policy.import_paths:
        path = _resolve_candidate(args.get(key), config.base_dir)
        if path is not None and path.exists() and path.stat().st_size > config.max_import_file_bytes:
            raise MCPPolicyError(
                SIMIO_MCP_LIMIT_EXCEEDED,
                "import file exceeds configured maximum.",
                {"path": str(path), "size": path.stat().st_size, "max_import_file_bytes": config.max_import_file_bytes},
            )
    _validate_write_paths(args, policy, config)
    validate_limits(args, config, policy)


def _host_context(args: dict[str, Any]) -> dict[str, Any]:
    raw = args.get("_context") or args.get("host_context") or {}
    return raw if isinstance(raw, dict) else {}


def validate_host_context(tool_name: str, args: dict[str, Any], policy: ToolPolicy, config: MCPConfig) -> None:
    context = _host_context(args)
    if config.require_host_context and not context:
        raise MCPPolicyError(
            SIMIO_MCP_AUTH_REQUIRED,
            "Host context is required by configuration.",
            {"tool_name": tool_name, "required_fields": ["caller_id", "tenant_id", "roles"]},
        )
    if not context:
        return

    tenant_id = str(context.get("tenant_id") or "")
    if config.allowed_tenants and tenant_id not in config.allowed_tenants:
        raise MCPPolicyError(
            SIMIO_MCP_TENANT_DENIED,
            "Host context tenant is not allowed.",
            {"tool_name": tool_name, "tenant_id": tenant_id},
        )

    required_roles = config.tool_class_roles.get(policy.tool_class, ())
    if required_roles:
        roles = context.get("roles") or []
        role_set = {str(role) for role in roles} if isinstance(roles, list) else set()
        if not role_set.intersection(required_roles):
            raise MCPPolicyError(
                SIMIO_MCP_ROLE_DENIED,
                "Host context does not contain a required role for this tool class.",
                {"tool_name": tool_name, "tool_class": policy.tool_class, "required_roles": list(required_roles)},
            )


def caller_summary(args: dict[str, Any]) -> dict[str, Any]:
    context = _host_context(args)
    if not context:
        return {}
    roles = context.get("roles") or []
    return {
        "caller_id": context.get("caller_id") or context.get("user_id"),
        "tenant_id": context.get("tenant_id"),
        "session_id": context.get("session_id"),
        "roles": sorted(str(role) for role in roles) if isinstance(roles, list) else [],
    }


def path_summary(args: dict[str, Any]) -> dict[str, str]:
    summary = {}
    for key, value in args.items():
        if key.endswith("_path") or key in {"model_path", "directory"}:
            summary[key] = str(value)
    return summary
