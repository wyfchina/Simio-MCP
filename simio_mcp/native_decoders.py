from __future__ import annotations

from pathlib import Path
from typing import Any

from .simio_api import call_bridge, environment_check, find_simio_install


STATS_DECODER_HINTS = (
    "StatisticsReturnValue",
    "CreateFromByteStream",
    "Interactive_Results.stats",
)
LOG_EXPORT_HINTS = (
    "ResourceStateLog",
    "ResourceCapacityLog",
    "TaskStateLog",
    "Export",
)


def probe_native_decoders(simio_install_path: str | None = None, *, deep_probe: bool = False, timeout_seconds: int = 120) -> dict[str, Any]:
    env = environment_check(simio_install_path)
    install = env.get("simio_install_path") or find_simio_install(simio_install_path)
    assemblies = env.get("assemblies", {})
    decoder_candidates = []
    warnings = []

    if install:
        simio_dll = Path(str(install)) / "Simio.dll"
        simio_api = Path(str(install)) / "SimioAPI.dll"
        if simio_dll.exists() or simio_api.exists():
            decoder_candidates.append(
                {
                    "artifact_type": "stats",
                    "method": "Simio.Containers.StatisticsReturnValue.CreateFromByteStream",
                    "status": "candidate_unverified",
                    "policy": "official_assembly_only",
                }
            )
            decoder_candidates.append(
                {
                    "artifact_type": "log",
                    "method": "Simio plan/result log enumeration or official export API",
                    "status": "candidate_unverified",
                    "policy": "official_assembly_only",
                }
            )
    else:
        warnings.append("Simio install path was not found; native decoder probing is unavailable.")

    bridge_probe: dict[str, Any] | None = None
    if install and deep_probe:
        bridge_probe = call_bridge(
            "probe",
            {"simio_install_path": str(install), "deep_probe": True},
            timeout_seconds=timeout_seconds,
        )
        probe_text = str(bridge_probe)
        for hint in STATS_DECODER_HINTS:
            if hint in probe_text:
                decoder_candidates.append(
                    {
                        "artifact_type": "stats",
                        "method": hint,
                        "status": "detected_by_reflection",
                        "policy": "official_assembly_only",
                    }
                )
        for hint in LOG_EXPORT_HINTS:
            if hint in probe_text:
                decoder_candidates.append(
                    {
                        "artifact_type": "log",
                        "method": hint,
                        "status": "detected_by_reflection",
                        "policy": "official_assembly_only",
                    }
                )

    readiness = "ready" if any(item.get("status") == "detected_by_reflection" for item in decoder_candidates) else "candidate"
    if not decoder_candidates:
        readiness = "unavailable"

    return {
        "ok": readiness != "unavailable",
        "status": readiness,
        "simio_install_path": install,
        "assemblies": assemblies,
        "decoder_candidates": decoder_candidates,
        "bridge_probe": bridge_probe,
        "warnings": warnings,
        "policy": "Opaque native artifacts are decoded only through official Simio assemblies or supported exports; unsupported binaries remain detected_not_decoded.",
    }


def native_decoder_attempts(artifact_type: str, artifact_format: str | None) -> list[dict[str, Any]]:
    if artifact_format != "binary_unsupported":
        return []
    method = (
        "Simio.Containers.StatisticsReturnValue.CreateFromByteStream"
        if artifact_type == "stats"
        else "Simio plan/result log enumeration or official export API"
    )
    return [
        {
            "artifact_type": artifact_type,
            "method": method,
            "status": "not_attempted_in_package_parser",
            "error_code": "SIMIO_MCP_NATIVE_DECODER_UNAVAILABLE",
            "policy": "No binary inference was performed.",
        }
    ]
