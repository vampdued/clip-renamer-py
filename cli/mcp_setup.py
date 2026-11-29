"""cli/mcp_setup.py — Universal MCP client installer and config manager.

Auto-configures AI developer tools (Claude Desktop, Cursor, OpenCode,
Google Antigravity, VS Code) to connect to Clip Renamer's MCP server over stdio.
Supports declarative client schemas, frozen sibling ``clip-renamer.exe``
auto-detection, JSONC stripping, .bak sidecars, atomic replacement, and
bounded-timeout stdio handshake verification.
"""

from __future__ import annotations

import json
import logging
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

SERVER_NAME = "clip-renamer"
DEFAULT_OPENCODE_STARTUP_TIMEOUT_MS = 60000


def strip_jsonc(text: str) -> str:
    """Remove single-line comments, block comments, and trailing commas from JSONC."""
    out: List[str] = []
    i = 0
    n = len(text)
    in_string = False
    string_char = ""
    escape = False

    while i < n:
        c = text[i]
        if in_string:
            out.append(c)
            if escape:
                escape = False
            elif c == "\\":
                escape = True
            elif c == string_char:
                in_string = False
            i += 1
        else:
            if c in ('"', "'"):
                in_string = True
                string_char = c
                out.append(c)
                i += 1
            elif c == "/" and i + 1 < n and text[i + 1] == "/":
                i += 2
                while i < n and text[i] not in ("\r", "\n"):
                    i += 1
            elif c == "/" and i + 1 < n and text[i + 1] == "*":
                i += 2
                while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                    i += 1
                i += 2
            else:
                out.append(c)
                i += 1

    cleaned = "".join(out)
    return re.sub(r",\s*([}\]])", r"\1", cleaned)


def find_uv_executable() -> str:
    """Locate the absolute path to uv on the host machine."""
    uv = shutil.which("uv")
    if uv:
        return os.path.abspath(uv).replace("\\", "/")
    return "uv"


def find_frozen_cli_executable() -> Optional[str]:
    """Return the sibling ``clip-renamer.exe`` path when running from a frozen bundle."""
    if not getattr(sys, "frozen", False):
        return None
    exe_dir = Path(os.path.abspath(sys.executable)).parent
    for name in ("clip-renamer.exe", "clip-renamer"):
        candidate = exe_dir / name
        if candidate.is_file():
            return str(candidate).replace("\\", "/")
    return None


def get_repo_root() -> Path:
    """Resolve workspace/repository root (never ``_internal`` when frozen)."""
    if getattr(sys, "frozen", False):
        return Path(os.getcwd())
    return Path(__file__).resolve().parent.parent


def _resolve_client_path(client_key: str, repo_root: Path) -> Optional[Path]:
    """Resolve configuration file path for a given client key on the current OS."""
    platform = sys.platform

    if client_key == "claude":
        if platform == "win32":
            appdata = os.environ.get("APPDATA")
            return Path(appdata) / "Claude" / "claude_desktop_config.json" if appdata else None
        elif platform == "darwin":
            return Path.home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
        else:
            return Path.home() / ".config" / "Claude" / "claude_desktop_config.json"

    elif client_key == "cursor":
        # Cursor's native global MCP config is always ~/.cursor/mcp.json on
        # Windows, macOS, and Linux (never Roo Code's globalStorage folder).
        return Path.home() / ".cursor" / "mcp.json"

    elif client_key == "opencode":
        return repo_root / "opencode.json"

    elif client_key == "antigravity":
        return repo_root / ".agents" / "mcp_config.json"

    elif client_key == "vscode":
        return repo_root / ".vscode" / "mcp.json"

    return None


CLIENT_SPECS: Dict[str, Dict[str, Any]] = {
    "claude": {
        "display_name": "Claude Desktop",
        "key_path": ("mcpServers",),
        "command_as_list": False,
        "is_global": True,
    },
    "cursor": {
        "display_name": "Cursor",
        "key_path": ("mcpServers",),
        "command_as_list": False,
        "is_global": True,
    },
    "opencode": {
        "display_name": "OpenCode",
        "key_path": ("mcp", "servers"),
        "command_as_list": True,
        "is_global": False,
    },
    "antigravity": {
        "display_name": "Google Antigravity",
        "key_path": ("mcpServers",),
        "command_as_list": False,
        "is_global": False,
    },
    "vscode": {
        "display_name": "VS Code",
        "key_path": ("servers",),
        "command_as_list": False,
        "is_global": False,
    },
}


def _mcp_extra_flags(*, read_only: bool = False, data_dir: Optional[str] = None) -> List[str]:
    flags: List[str] = []
    if data_dir:
        flags.extend(["--data-dir", str(data_dir).replace("\\", "/")])
    if read_only:
        flags.append("--read-only")
    return flags


def generate_server_definition(
    client_key: str,
    uv_path: Optional[str] = None,
    repo_root: Optional[Path] = None,
    *,
    frozen_cli_path: Optional[str] = None,
    read_only: bool = False,
    data_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """Generate canonical server dictionary for specified client."""
    spec = CLIENT_SPECS.get(client_key, {})
    extra_flags = _mcp_extra_flags(read_only=read_only, data_dir=data_dir)

    frozen_exe = frozen_cli_path if frozen_cli_path is not None else find_frozen_cli_executable()
    if frozen_exe:
        exe_norm = frozen_exe.replace("\\", "/")
        if spec.get("command_as_list", False):
            return {
                "type": "local",
                "command": [exe_norm, "mcp", *extra_flags],
                "timeout": {"startup": DEFAULT_OPENCODE_STARTUP_TIMEOUT_MS},
            }
        return {
            "command": exe_norm,
            "args": ["mcp", *extra_flags],
        }

    uv = (uv_path or find_uv_executable()).replace("\\", "/")
    root = str(repo_root or get_repo_root()).replace("\\", "/")

    if spec.get("command_as_list", False):
        return {
            "type": "local",
            "command": [uv, "run", "--frozen", "python", "-m", "clip_mcp", *extra_flags],
            "cwd": root,
            "timeout": {"startup": DEFAULT_OPENCODE_STARTUP_TIMEOUT_MS},
        }

    # Claude Desktop on Windows does not reliably honor `cwd`; use `uv --directory`
    # per official Model Context Protocol documentation.
    if client_key == "claude":
        return {
            "command": uv,
            "args": ["run", "--directory", root, "--frozen", "python", "-m", "clip_mcp", *extra_flags],
        }

    return {
        "command": uv,
        "args": ["run", "--frozen", "python", "-m", "clip_mcp", *extra_flags],
        "cwd": root,
    }


def merge_config(
    client_key: str,
    repo_root: Optional[Path] = None,
    dry_run: bool = False,
    config_path_override: Optional[Path] = None,
    uv_path_override: Optional[str] = None,
    *,
    frozen_cli_path: Optional[str] = None,
    read_only: bool = False,
    data_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """Read, merge server block, and write config file atomically with .bak backup."""
    if client_key not in CLIENT_SPECS:
        raise ValueError(f"Unknown client key: {client_key}")

    root = repo_root or get_repo_root()
    spec = CLIENT_SPECS[client_key]
    config_path = config_path_override or _resolve_client_path(client_key, root)

    if not config_path:
        return {
            "client": client_key,
            "display_name": spec["display_name"],
            "status": "skipped",
            "reason": "Could not resolve config path on this OS",
        }

    server_def = generate_server_definition(
        client_key,
        uv_path=uv_path_override,
        repo_root=root,
        frozen_cli_path=frozen_cli_path,
        read_only=read_only,
        data_dir=data_dir,
    )

    data: Dict[str, Any] = {}
    existed = config_path.exists()

    if existed:
        try:
            raw_text = config_path.read_text(encoding="utf-8")
            cleaned = strip_jsonc(raw_text).strip()
            if cleaned:
                data = json.loads(cleaned)
        except Exception as exc:
            logger.warning("Could not parse existing %s config (%s): %s", client_key, config_path, exc)
            return {
                "client": client_key,
                "display_name": spec["display_name"],
                "path": str(config_path),
                "status": "error",
                "message": f"Malformed existing config: {exc}",
            }

    # Navigate key_path
    curr = data
    for key in spec["key_path"]:
        if key not in curr or not isinstance(curr[key], dict):
            curr[key] = {}
        curr = curr[key]

    old_def = curr.get(SERVER_NAME)
    # Preserve custom OpenCode timeout if the user already tuned it
    if client_key == "opencode" and isinstance(old_def, dict) and isinstance(old_def.get("timeout"), dict):
        server_def = {**server_def, "timeout": old_def["timeout"]}

    if old_def == server_def:
        return {
            "client": client_key,
            "display_name": spec["display_name"],
            "path": str(config_path),
            "status": "unchanged",
            "server_def": server_def,
        }

    curr[SERVER_NAME] = server_def

    if dry_run:
        return {
            "client": client_key,
            "display_name": spec["display_name"],
            "path": str(config_path),
            "status": "dry_run",
            "old_def": old_def,
            "new_def": server_def,
        }

    # Ensure parent dir exists
    config_path.parent.mkdir(parents=True, exist_ok=True)

    # Write .bak sidecar if existed
    if existed:
        bak_path = config_path.with_name(config_path.name + ".bak")
        try:
            shutil.copy2(config_path, bak_path)
        except Exception as exc:
            logger.warning("Could not create .bak backup for %s: %s", config_path, exc)

    # Atomic write via .tmp -> os.replace
    tmp_path = config_path.with_name(config_path.name + ".tmp")
    serialized = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    tmp_path.write_text(serialized, encoding="utf-8")
    os.replace(tmp_path, config_path)

    return {
        "client": client_key,
        "display_name": spec["display_name"],
        "path": str(config_path),
        "status": "updated",
        "server_def": server_def,
    }


def _read_line_with_timeout(
    line_queue: "queue.Queue[Optional[str]]",
    deadline: float,
    stage: str,
) -> str:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError(f"Timed out waiting for MCP {stage} response")
    try:
        line = line_queue.get(timeout=remaining)
    except queue.Empty:
        raise TimeoutError(f"Timed out waiting for MCP {stage} response") from None
    if line is None:
        return ""
    return line


def verify_stdio_connection(
    uv_path: Optional[str] = None,
    repo_root: Optional[Path] = None,
    timeout_s: float = 30.0,
    *,
    frozen_cli_path: Optional[str] = None,
    cmd_override: Optional[List[str]] = None,
    read_only: bool = False,
    data_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """Test stdio connection by spawning clip_mcp and performing JSON-RPC handshake."""
    root = repo_root or get_repo_root()
    extra_flags = _mcp_extra_flags(read_only=read_only, data_dir=data_dir)

    if cmd_override is not None:
        cmd = list(cmd_override)
    else:
        frozen_exe = frozen_cli_path if frozen_cli_path is not None else find_frozen_cli_executable()
        if frozen_exe:
            cmd = [frozen_exe, "mcp", *extra_flags]
        else:
            uv = uv_path or find_uv_executable()
            cmd = [uv, "run", "--frozen", "python", "-m", "clip_mcp", *extra_flags]

    start_time = time.monotonic()
    deadline = start_time + max(0.05, float(timeout_s))

    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(root) if root.exists() else None,
            text=True,
            bufsize=1,
        )
    except Exception as exc:
        return {
            "status": "failed",
            "error": f"Failed to spawn clip_mcp: {exc}",
        }

    line_queue: "queue.Queue[Optional[str]]" = queue.Queue()

    def _stdout_reader() -> None:
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                line_queue.put(line)
        except Exception:
            pass
        finally:
            line_queue.put(None)

    reader = threading.Thread(target=_stdout_reader, name="mcp-verify-reader", daemon=True)
    reader.start()

    try:
        # Step 1: Send initialize request
        init_req = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "clip-mcp-setup-verify", "version": "1.0"},
            },
        }
        if proc.stdin is None or proc.stdout is None:
            raise RuntimeError("Process stdio pipes unavailable")

        proc.stdin.write(json.dumps(init_req) + "\n")
        proc.stdin.flush()

        # Read line response with bounded timeout
        raw_resp = _read_line_with_timeout(line_queue, deadline, "initialize")
        if not raw_resp:
            stderr_out = proc.stderr.read() if proc.stderr else ""
            return {"status": "failed", "error": f"Process exited without response: {stderr_out}"}

        init_resp = json.loads(raw_resp)
        if "error" in init_resp or "result" not in init_resp:
            return {"status": "failed", "error": f"Initialize rejected: {init_resp}"}

        # Step 2: Send notifications/initialized
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        proc.stdin.flush()

        # Step 3: Request tools/list
        tools_req = {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}
        proc.stdin.write(json.dumps(tools_req) + "\n")
        proc.stdin.flush()

        raw_tools = _read_line_with_timeout(line_queue, deadline, "tools/list")
        if not raw_tools:
            stderr_out = proc.stderr.read() if proc.stderr else ""
            return {"status": "failed", "error": f"Process exited before tools/list: {stderr_out}"}
        tools_resp = json.loads(raw_tools)
        tools = tools_resp.get("result", {}).get("tools", [])

        elapsed_ms = int((time.monotonic() - start_time) * 1000)

        # Terminate cleanly
        proc.stdin.close()
        proc.terminate()
        try:
            proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            proc.kill()

        return {
            "status": "ok",
            "handshake_ms": elapsed_ms,
            "tools_count": len(tools),
            "server_info": init_resp.get("result", {}).get("serverInfo", {}),
        }
    except Exception as exc:
        try:
            proc.kill()
            proc.wait(timeout=1.0)
        except Exception:
            pass
        return {"status": "failed", "error": str(exc)}


def run_mcp_setup(
    client: Optional[str] = None,
    dry_run: bool = False,
    verify: bool = False,
    print_only: bool = False,
    repo_root: Optional[Path] = None,
    *,
    frozen_cli_path: Optional[str] = None,
    read_only: bool = False,
    data_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """Entry point for mcp-setup CLI command."""
    root = repo_root or get_repo_root()
    frozen_exe = frozen_cli_path if frozen_cli_path is not None else find_frozen_cli_executable()
    uv_path = find_uv_executable()

    if print_only:
        standard_def = generate_server_definition(
            "claude",
            uv_path=uv_path,
            repo_root=root,
            frozen_cli_path=frozen_exe,
            read_only=read_only,
            data_dir=data_dir,
        )
        opencode_def = generate_server_definition(
            "opencode",
            uv_path=uv_path,
            repo_root=root,
            frozen_cli_path=frozen_exe,
            read_only=read_only,
            data_dir=data_dir,
        )
        return {
            "status": "ok",
            "server_name": SERVER_NAME,
            "standard_definition": standard_def,
            "opencode_definition": opencode_def,
        }

    targets: List[str] = []
    if client:
        if client not in CLIENT_SPECS:
            raise ValueError(f"Unknown client: {client}. Choices: {list(CLIENT_SPECS.keys())}")
        targets.append(client)
    else:
        # Auto-detect: inspect existing config files or global client directories.
        # When frozen, avoid creating workspace files inside a random cwd unless they already exist.
        is_frozen = bool(getattr(sys, "frozen", False))
        for key, spec in CLIENT_SPECS.items():
            cfg_path = _resolve_client_path(key, root)
            if not cfg_path:
                continue
            if spec.get("is_global", False):
                if cfg_path.exists() or cfg_path.parent.exists():
                    targets.append(key)
            else:
                if cfg_path.exists() or (not is_frozen and cfg_path.parent.exists()):
                    targets.append(key)
        # If no client was detected, default to global clients when frozen, else workspace clients
        if not targets:
            targets = ["claude", "cursor"] if is_frozen else ["opencode", "antigravity", "vscode"]

    results: List[Dict[str, Any]] = []
    for target in targets:
        res = merge_config(
            target,
            repo_root=root,
            dry_run=dry_run,
            uv_path_override=uv_path,
            frozen_cli_path=frozen_exe,
            read_only=read_only,
            data_dir=data_dir,
        )
        results.append(res)

    verification_result: Optional[Dict[str, Any]] = None
    if verify:
        verification_result = verify_stdio_connection(
            uv_path=uv_path,
            repo_root=root,
            frozen_cli_path=frozen_exe,
            read_only=read_only,
            data_dir=data_dir,
        )

    return {
        "status": "ok",
        "dry_run": dry_run,
        "uv_executable": uv_path,
        "frozen_cli_executable": frozen_exe,
        "repo_root": str(root).replace("\\", "/"),
        "targets": results,
        "verification": verification_result,
    }


def main(argv: Optional[List[str]] = None) -> int:
    """Standalone CLI entry point."""
    import argparse

    parser = argparse.ArgumentParser(description="Universal MCP Setup for Clip Renamer")
    parser.add_argument(
        "--client",
        choices=list(CLIENT_SPECS.keys()),
        default=None,
        help="Target specific AI client (default: all installed).",
    )
    parser.add_argument("--dry-run", action="store_true", help="Print computed changes without writing.")
    parser.add_argument("--verify", action="store_true", help="Run live stdio connection verification probe.")
    parser.add_argument("--print-only", action="store_true", help="Print server JSON configuration snippet.")
    parser.add_argument("--read-only", action="store_true", help="Register the MCP server in read-only mode.")
    parser.add_argument("--data-dir", default=None, help="Explicit Data Directory to pass to the MCP server.")

    args = parser.parse_args(argv)
    res = run_mcp_setup(
        client=args.client,
        dry_run=args.dry_run,
        verify=args.verify,
        print_only=args.print_only,
        read_only=args.read_only,
        data_dir=args.data_dir,
    )
    sys.stdout.write(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
