from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any


DEFAULT_INSTALL_PATHS = [
    r"D:\Program Files\Simio LLC\Simio",
    r"C:\Program Files\Simio LLC\Simio",
    r"C:\Program Files (x86)\Simio LLC\Simio",
]


def find_simio_install(explicit_path: str | None = None) -> str | None:
    candidates = [explicit_path] if explicit_path else []
    candidates.extend(DEFAULT_INSTALL_PATHS)
    for candidate in candidates:
        if candidate and (Path(candidate) / "SimioAPI.dll").exists():
            return str(Path(candidate))
    return None


def find_powershell() -> str | None:
    return shutil.which("pwsh") or shutil.which("powershell")


def environment_check(simio_install_path: str | None = None) -> dict[str, Any]:
    install = find_simio_install(simio_install_path)
    powershell = find_powershell()
    assemblies = {}
    if install:
        for name in [
            "SimioAPI.dll",
            "Simio.dll",
            "SimioDLL.dll",
            "SimioReplicationRunner.dll",
            "SimioServerAPI.dll",
            "Simio.runtimeconfig.json",
        ]:
            path = Path(install) / name
            assemblies[name] = {"path": str(path), "exists": path.exists(), "size": path.stat().st_size if path.exists() else None}
    rlm_running = _probe_process("rlm")
    return {
        "python": shutil.which("python"),
        "powershell": powershell,
        "simio_install_path": install,
        "simio_install_found": bool(install),
        "assemblies": assemblies,
        "rlm_running": rlm_running,
        "backend": "local_dotnet",
        "warnings": _environment_warnings(install, powershell, rlm_running),
    }


def _environment_warnings(install: str | None, powershell: str | None, rlm_running: bool | None) -> list[str]:
    warnings = []
    if not powershell:
        warnings.append("PowerShell was not found; local Simio .NET API calls cannot run.")
    if not install:
        warnings.append("Simio install path was not found; pass simio_install_path explicitly.")
    if rlm_running is False:
        warnings.append("RLM licensing process was not detected. Headless runs may fail until licensing is available.")
    return warnings


def _probe_process(name: str) -> bool | None:
    powershell = find_powershell()
    if not powershell:
        return None
    try:
        completed = subprocess.run(
            [powershell, "-NoProfile", "-Command", f"(Get-Process -Name '{name}' -ErrorAction SilentlyContinue).Count"],
            text=True,
            capture_output=True,
            timeout=10,
        )
        return int((completed.stdout or "0").strip() or "0") > 0
    except Exception:
        return None


def call_bridge(action: str, payload: dict[str, Any] | None = None, timeout_seconds: int = 300) -> dict[str, Any]:
    dotnet_result = call_dotnet_bridge(action, payload, timeout_seconds)
    if dotnet_result.get("bridge_available") or dotnet_result.get("ok"):
        return dotnet_result

    powershell = find_powershell()
    if not powershell:
        return {"ok": False, "action": action, "error": "PowerShell was not found."}

    script_path = Path(__file__).resolve().parent.parent / "scripts" / "simio_api_bridge.ps1"
    if not script_path.exists():
        return {"ok": False, "action": action, "error": f"Bridge script not found: {script_path}"}

    payload_text = json.dumps(payload or {}, ensure_ascii=False)
    env = os.environ.copy()
    temp_dir = Path.cwd() / ".tmp"
    temp_dir.mkdir(exist_ok=True)
    env.setdefault("TEMP", str(temp_dir))
    env.setdefault("TMP", str(temp_dir))
    try:
        completed = subprocess.run(
            [
                powershell,
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(script_path),
                "-Action",
                action,
                "-PayloadJson",
                payload_text,
            ],
            text=True,
            capture_output=True,
            timeout=timeout_seconds,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        return {
            "ok": False,
            "action": action,
            "error_code": "SIMIO_MCP_TIMEOUT",
            "error": f"PowerShell bridge timed out after {timeout_seconds} seconds.",
            "stdout": (exc.stdout or "").strip() if isinstance(exc.stdout, str) else "",
            "stderr": (exc.stderr or "").strip() if isinstance(exc.stderr, str) else "",
        }
    stdout = (completed.stdout or "").strip()
    stderr = (completed.stderr or "").strip()
    if stdout:
        try:
            result = json.loads(stdout)
            if stderr:
                result.setdefault("stderr", stderr)
            return result
        except json.JSONDecodeError:
            pass
    return {
        "ok": False,
        "action": action,
        "returncode": completed.returncode,
        "stdout": stdout,
        "stderr": stderr,
    }


def call_dotnet_bridge(action: str, payload: dict[str, Any] | None = None, timeout_seconds: int = 300) -> dict[str, Any]:
    dotnet = shutil.which("dotnet")
    helper_path = Path.cwd() / "dotnet" / "bin" / "SimioMcpBridge.dll"
    if not dotnet or not helper_path.exists():
        return {"ok": False, "action": action, "bridge_available": False, "error": "Compiled .NET helper is not available."}

    payload_text = json.dumps(payload or {}, ensure_ascii=False)
    temp_dir = Path.cwd() / ".tmp"
    temp_dir.mkdir(exist_ok=True)
    env = os.environ.copy()
    env["TEMP"] = str(temp_dir)
    env["TMP"] = str(temp_dir)
    try:
        completed = subprocess.run(
            [dotnet, str(helper_path), action, payload_text],
            text=True,
            capture_output=True,
            timeout=timeout_seconds,
            cwd=Path.cwd(),
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        return {
            "ok": False,
            "action": action,
            "bridge_available": True,
            "error_code": "SIMIO_MCP_TIMEOUT",
            "error": f".NET helper timed out after {timeout_seconds} seconds.",
            "stdout": (exc.stdout or "").strip() if isinstance(exc.stdout, str) else "",
            "stderr": (exc.stderr or "").strip() if isinstance(exc.stderr, str) else "",
        }

    stdout = (completed.stdout or "").strip()
    stderr = (completed.stderr or "").strip()
    if stdout:
        try:
            result = json.loads(stdout)
            result["bridge_available"] = True
            if stderr:
                result.setdefault("stderr", stderr)
            return result
        except json.JSONDecodeError:
            pass
    return {
        "ok": False,
        "action": action,
        "bridge_available": True,
        "returncode": completed.returncode,
        "stdout": stdout,
        "stderr": stderr,
    }
