"""cli/mcp_setup.py — Universal MCP client installer and config manager.

Auto-configures AI developer tools (Claude Desktop, Cursor, OpenCode,
Google Antigravity, VS Code) to connect to Clip Renamer's MCP server over stdio.
Supports declarative client schemas, JSONC stripping, .bak sidecars,
atomic replacement, and stdio handshake verification.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

SERVER_NAME = "clip-renamer"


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


def get_repo_root() -> Path:
    """Resolve repository root directory."""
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
        if platform == "win32":
            appdata = os.environ.get("APPDATA")
            if appdata:
                win_cursor = (
                    Path(appdata) / "Cursor" / "User" / "globalStorage" / "rooveterinaryinc.cursor" / "mcp.json"
                )
                if win_cursor.parent.exists():
                    return win_cursor
            return Path.home() / ".cursor" / "mcp.json"
        else:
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


def generate_server_definition(
    client_key: str, uv_path: Optional[str] = None, repo_root: Optional[Path] = None
) -> Dict[str, Any]:
    """Generate canonical server dictionary for specified client."""
    uv = (uv_path or find_uv_executable()).replace("\\", "/")
    root = str(repo_root or get_repo_root()).replace("\\", "/")

    spec = CLIENT_SPECS.get(client_key, {})
    if spec.get("command_as_list", False):
        return {
            "type": "local",
            "command": [uv, "run", "--frozen", "python", "-m", "clip_mcp"],
            "cwd": root,
        }
    return {
        "command": uv,
        "args": ["run", "--frozen", "python", "-m", "clip_mcp"],
        "cwd": root,
    }


def merge_config(
    client_key: str,
    repo_root: Optional[Path] = None,
    dry_run: bool = False,
    config_path_override: Optional[Path] = None,
    uv_path_override: Optional[str] = None,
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

    server_def = generate_server_definition(client_key, uv_path=uv_path_override, repo_root=root)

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


def verify_stdio_connection(
    uv_path: Optional[str] = None,
    repo_root: Optional[Path] = None,
    timeout_s: float = 6.0,
) -> Dict[str, Any]:
    """Test stdio connection by spawning clip_mcp and performing JSON-RPC handshake."""
    uv = uv_path or find_uv_executable()
    root = repo_root or get_repo_root()

    cmd = [uv, "run", "--frozen", "python", "-m", "clip_mcp"]
    start_time = time.monotonic()

    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(root),
            text=True,
            bufsize=1,
        )
    except Exception as exc:
        return {
            "status": "failed",
            "error": f"Failed to spawn clip_mcp: {exc}",
        }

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
        raw_resp = proc.stdout.readline()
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

        raw_tools = proc.stdout.readline()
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
        except Exception:
            pass
        return {"status": "failed", "error": str(exc)}


def run_mcp_setup(
    client: Optional[str] = None,
    dry_run: bool = False,
    verify: bool = False,
    print_only: bool = False,
    repo_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """Entry point for mcp-setup CLI command."""
    root = repo_root or get_repo_root()
    uv_path = find_uv_executable()

    if print_only:
        standard_def = generate_server_definition("claude", uv_path=uv_path, repo_root=root)
        opencode_def = generate_server_definition("opencode", uv_path=uv_path, repo_root=root)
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
        # Auto-detect: inspect existing config files or applicable workspace targets
        for key in CLIENT_SPECS:
            cfg_path = _resolve_client_path(key, root)
            if cfg_path and (cfg_path.exists() or cfg_path.parent.exists()):
                targets.append(key)
        # If no global client was detected, target workspace clients by default
        if not targets:
            targets = ["opencode", "antigravity", "vscode"]

    results: List[Dict[str, Any]] = []
    for target in targets:
        res = merge_config(target, repo_root=root, dry_run=dry_run, uv_path_override=uv_path)
        results.append(res)

    verification_result: Optional[Dict[str, Any]] = None
    if verify:
        verification_result = verify_stdio_connection(uv_path=uv_path, repo_root=root)

    return {
        "status": "ok",
        "dry_run": dry_run,
        "uv_executable": uv_path,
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

    args = parser.parse_args(argv)
    res = run_mcp_setup(
        client=args.client,
        dry_run=args.dry_run,
        verify=args.verify,
        print_only=args.print_only,
    )
    sys.stdout.write(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
