"""Local MCP client installer (Claude Desktop, Cursor, OpenCode, VS Code) with string-safe JSONC stripping."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from clip_renamer.storage.settings import atomic_write_json


def strip_jsonc(text: str) -> str:
    """Strip // comments, /* */ comments, and trailing commas without corrupting quoted strings."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_str = False
    escaped = False

    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            i += 1
            continue

        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
        elif ch == "/" and i + 1 < n and text[i + 1] == "/":
            i += 2
            while i < n and text[i] not in ("\n", "\r"):
                i += 1
        elif ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i += 2
        else:
            out.append(ch)
            i += 1

    # Remove trailing commas outside string literals
    no_comments = "".join(out)
    cleaned: list[str] = []
    in_str = False
    escaped = False
    m = len(no_comments)
    j = 0
    while j < m:
        ch = no_comments[j]
        if in_str:
            cleaned.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            j += 1
            continue
        if ch == '"':
            in_str = True
            cleaned.append(ch)
            j += 1
        elif ch == ",":
            k = j + 1
            while k < m and no_comments[k] in " \t\r\n":
                k += 1
            if k < m and no_comments[k] in "}]":
                j += 1
                continue
            cleaned.append(ch)
            j += 1
        else:
            cleaned.append(ch)
            j += 1
    return "".join(cleaned)


def client_config_paths() -> dict[str, Path]:
    home = Path.home()
    appdata = Path(os.environ.get("APPDATA", str(home / "AppData" / "Roaming")))
    return {
        "claude": appdata / "Claude" / "claude_desktop_config.json",
        "cursor": home / ".cursor" / "mcp.json",
        "opencode": Path.cwd() / "opencode.json",
        "vscode": Path.cwd() / ".vscode" / "mcp.json",
    }


def generate_server_definition(data_dir: Path | None = None) -> dict[str, Any]:
    args = ["-m", "clip_renamer.adapters.mcp_server"]
    if data_dir is not None:
        args.extend(["--data-dir", str(data_dir)])
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).resolve().parent / "clip-renamer-mcp.exe"
        if exe.is_file():
            return {"command": str(exe), "args": ["--data-dir", str(data_dir)] if data_dir else []}
    return {"command": sys.executable, "args": args}


def merge_client_config(config_path: Path, server_def: dict[str, Any], *, key: str = "mcpServers") -> dict[str, Any]:
    existing: dict[str, Any] = {}
    if config_path.is_file():
        raw = config_path.read_text(encoding="utf-8")
        if raw.strip():
            parsed = json.loads(strip_jsonc(raw))
            if isinstance(parsed, dict):
                existing = parsed
        bak = config_path.with_suffix(config_path.suffix + ".bak")
        bak.write_text(raw, encoding="utf-8")
    servers = existing.setdefault(key, {})
    if isinstance(servers, dict):
        servers["clip-renamer"] = server_def
    atomic_write_json(config_path, existing, fsync=True, indent=2)
    return existing


def verify_stdio_connection(data_dir: Path | None = None, *, timeout_s: float = 15.0) -> dict[str, Any]:
    server_def = generate_server_definition(data_dir)
    cmd = [server_def["command"], *server_def["args"]]
    init_req = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "verify", "version": "2.0"},
            },
        }
    )
    try:
        proc = subprocess.run(
            cmd,
            input=init_req + "\n",
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        ok = '"result"' in proc.stdout
        return {"ok": ok, "returncode": proc.returncode, "stdout": proc.stdout[:400], "stderr": proc.stderr[:400]}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def run_mcp_setup(
    *,
    client: str = "all",
    data_dir: Path | None = None,
    print_only: bool = False,
    verify: bool = False,
) -> dict[str, Any]:
    server_def = generate_server_definition(data_dir)
    snippet = {"mcpServers": {"clip-renamer": server_def}}
    if print_only:
        return {"ok": True, "snippet": snippet, "data_dir": str(data_dir) if data_dir else None}
    if verify:
        return verify_stdio_connection(data_dir)

    paths = client_config_paths()
    targets = list(paths.keys()) if client == "all" else [client]
    written: dict[str, str] = {}
    for name in targets:
        path = paths[name]
        key = "mcp" if name == "opencode" else ("servers" if name == "vscode" else "mcpServers")
        merge_client_config(path, server_def, key=key)
        written[name] = str(path)
    return {"ok": True, "configured": written, "snippet": snippet}
