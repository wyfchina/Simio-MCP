from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .config import MCPConfig
from .governance import MCPPolicyError, SIMIO_MCP_PATH_DENIED


def _is_within(path: Path, roots: tuple[Path, ...]) -> bool:
    return any(path == root or path.is_relative_to(root) for root in roots)


def cleanup_artifacts(
    config: MCPConfig,
    *,
    dry_run: bool = True,
    confirm: bool = False,
    older_than_days: int | None = None,
    roots: list[str] | None = None,
) -> dict[str, Any]:
    cutoff = datetime.now(timezone.utc) - timedelta(days=older_than_days or config.retention_days)
    allowed_roots = tuple(root.resolve(strict=False) for root in config.cleanup_roots)
    selected_roots = []
    for raw in roots or [str(root) for root in allowed_roots]:
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = config.base_dir / candidate
        candidate = candidate.resolve(strict=False)
        if not _is_within(candidate, allowed_roots):
            raise MCPPolicyError(
                SIMIO_MCP_PATH_DENIED,
                "Cleanup root is outside configured cleanup_roots.",
                {"root": str(candidate), "cleanup_roots": [str(root) for root in allowed_roots]},
            )
        selected_roots.append(candidate)

    candidates: list[dict[str, Any]] = []
    deleted: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    protected = {config.audit_path.resolve(strict=False), config.log_path.resolve(strict=False)}
    total_bytes = 0
    for root in selected_roots:
        if not root.exists():
            skipped.append({"path": str(root), "reason": "root_missing"})
            continue
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            resolved = path.resolve(strict=False)
            stat = path.stat()
            modified = datetime.fromtimestamp(stat.st_mtime, timezone.utc)
            if resolved in protected:
                skipped.append({"path": str(path), "reason": "protected_log_or_audit"})
                continue
            if modified >= cutoff:
                skipped.append({"path": str(path), "reason": "newer_than_retention"})
                continue
            item = {"path": str(path), "size": stat.st_size, "modified_at": modified.isoformat()}
            candidates.append(item)
            total_bytes += stat.st_size
            if not dry_run and confirm:
                path.unlink()
                deleted.append(item)

    return {
        "dry_run": dry_run,
        "confirmed": confirm,
        "older_than_days": older_than_days or config.retention_days,
        "candidate_count": len(candidates),
        "deleted_count": len(deleted),
        "skipped_count": len(skipped),
        "total_candidate_bytes": total_bytes,
        "candidates": candidates,
        "deleted": deleted,
        "skipped": skipped,
        "warnings": [] if dry_run or confirm else ["No files were deleted because confirm=true was not provided."],
    }
