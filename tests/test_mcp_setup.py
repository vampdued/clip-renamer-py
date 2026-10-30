"""tests/test_mcp_setup.py — Unit tests for Stage 2: universal client installer (cli/mcp_setup.py)."""

import json
from pathlib import Path

from cli.mcp_setup import (
    SERVER_NAME,
    find_uv_executable,
    generate_server_definition,
    merge_config,
    run_mcp_setup,
    strip_jsonc,
)


def test_strip_jsonc_comments_and_trailing_commas():
    """strip_jsonc strips line/block comments and trailing commas without corrupting strings."""
    jsonc_input = """{
        // Single line comment
        "server_url": "https://api.example.com/v1//not-a-comment/*not-block*/",
        /* Block comment
           spanning lines */
        "timeout": 30,
        "items": [
            "one",
            "two", // inline comment
        ],
    }"""
    cleaned = strip_jsonc(jsonc_input)
    parsed = json.loads(cleaned)

    assert parsed["server_url"] == "https://api.example.com/v1//not-a-comment/*not-block*/"
    assert parsed["timeout"] == 30
    assert parsed["items"] == ["one", "two"]


def test_find_uv_executable():
    """find_uv_executable returns a normalized path or 'uv' fallback."""
    uv_exe = find_uv_executable()
    assert isinstance(uv_exe, str)
    assert len(uv_exe) > 0
    assert "\\" not in uv_exe  # Normalized to forward slashes for clean JSON


def test_generate_server_definition():
    """generate_server_definition formats command per client spec."""
    uv_mock = "C:/bin/uv.exe"
    repo_mock = Path("C:/repo/clip-renamer-py")

    # Standard clients (Claude, Cursor, Antigravity, VS Code)
    claude_def = generate_server_definition("claude", uv_path=uv_mock, repo_root=repo_mock)
    assert claude_def["command"] == uv_mock
    assert claude_def["args"] == ["run", "--frozen", "python", "-m", "clip_mcp"]
    assert claude_def["cwd"] == "C:/repo/clip-renamer-py"

    # OpenCode (command as array of strings)
    opencode_def = generate_server_definition("opencode", uv_path=uv_mock, repo_root=repo_mock)
    assert opencode_def["type"] == "local"
    assert opencode_def["command"] == [uv_mock, "run", "--frozen", "python", "-m", "clip_mcp"]
    assert opencode_def["cwd"] == "C:/repo/clip-renamer-py"


def test_merge_config_fresh_file(tmp_path):
    """merge_config creates fresh config file when none exists."""
    cfg_file = tmp_path / "subdir" / "mcp.json"
    uv_mock = "C:/bin/uv.exe"
    repo_mock = tmp_path / "repo"

    res = merge_config(
        client_key="cursor",
        repo_root=repo_mock,
        dry_run=False,
        config_path_override=cfg_file,
        uv_path_override=uv_mock,
    )
    assert res["status"] == "updated"
    assert cfg_file.exists()

    data = json.loads(cfg_file.read_text(encoding="utf-8"))
    assert SERVER_NAME in data["mcpServers"]
    assert data["mcpServers"][SERVER_NAME]["command"] == uv_mock


def test_merge_config_preserves_existing_servers_and_creates_bak(tmp_path):
    """merge_config non-destructively preserves other configured servers and creates .bak."""
    cfg_file = tmp_path / "claude_desktop_config.json"
    initial_content = {
        "mcpServers": {
            "sqlite-server": {"command": "uvx", "args": ["mcp-server-sqlite"]},
        },
        "preferences": {"theme": "dark"},
    }
    cfg_file.write_text(json.dumps(initial_content, indent=2), encoding="utf-8")

    uv_mock = "C:/bin/uv.exe"
    repo_mock = tmp_path / "repo"

    res = merge_config(
        client_key="claude",
        repo_root=repo_mock,
        dry_run=False,
        config_path_override=cfg_file,
        uv_path_override=uv_mock,
    )
    assert res["status"] == "updated"

    # Verify backup exists
    bak_file = tmp_path / "claude_desktop_config.json.bak"
    assert bak_file.exists()
    bak_data = json.loads(bak_file.read_text(encoding="utf-8"))
    assert "sqlite-server" in bak_data["mcpServers"]
    assert SERVER_NAME not in bak_data["mcpServers"]

    # Verify merged file
    updated_data = json.loads(cfg_file.read_text(encoding="utf-8"))
    assert "sqlite-server" in updated_data["mcpServers"]
    assert SERVER_NAME in updated_data["mcpServers"]
    assert updated_data["preferences"]["theme"] == "dark"


def test_merge_config_handles_jsonc_with_trailing_commas(tmp_path):
    """merge_config parses and updates JSONC files containing comments and trailing commas."""
    cfg_file = tmp_path / "vscode_mcp.json"
    jsonc_text = """{
        // Existing VS Code configuration
        "servers": {
            "other-server": {
                "command": "python",
                "args": ["-m", "other"],
            }, // trailing comma
        },
    }"""
    cfg_file.write_text(jsonc_text, encoding="utf-8")

    res = merge_config(
        client_key="vscode",
        repo_root=tmp_path / "repo",
        dry_run=False,
        config_path_override=cfg_file,
        uv_path_override="C:/bin/uv.exe",
    )
    assert res["status"] == "updated"

    updated = json.loads(cfg_file.read_text(encoding="utf-8"))
    assert "other-server" in updated["servers"]
    assert SERVER_NAME in updated["servers"]


def test_merge_config_dry_run_and_idempotence(tmp_path):
    """dry_run does not modify disk; second run with identical config reports 'unchanged'."""
    cfg_file = tmp_path / "mcp.json"
    cfg_file.write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")

    uv_mock = "C:/bin/uv.exe"
    repo_mock = tmp_path / "repo"

    # 1. Dry run
    res_dry = merge_config(
        client_key="antigravity",
        repo_root=repo_mock,
        dry_run=True,
        config_path_override=cfg_file,
        uv_path_override=uv_mock,
    )
    assert res_dry["status"] == "dry_run"
    assert SERVER_NAME not in json.loads(cfg_file.read_text(encoding="utf-8"))["mcpServers"]

    # 2. Live write
    res_write = merge_config(
        client_key="antigravity",
        repo_root=repo_mock,
        dry_run=False,
        config_path_override=cfg_file,
        uv_path_override=uv_mock,
    )
    assert res_write["status"] == "updated"

    # 3. Second run: unchanged
    res_again = merge_config(
        client_key="antigravity",
        repo_root=repo_mock,
        dry_run=False,
        config_path_override=cfg_file,
        uv_path_override=uv_mock,
    )
    assert res_again["status"] == "unchanged"


def test_run_mcp_setup_print_only():
    """run_mcp_setup(print_only=True) outputs canonical definitions without file I/O."""
    res = run_mcp_setup(print_only=True)
    assert res["status"] == "ok"
    assert res["server_name"] == SERVER_NAME
    assert "command" in res["standard_definition"]
    assert "command" in res["opencode_definition"]
    assert isinstance(res["opencode_definition"]["command"], list)
