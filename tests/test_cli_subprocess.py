"""tests/test_cli_subprocess.py — Phase 1 pin (F-117): CLI entry-point wire test.

test_cli.py drives cli_main() in-process and reads capsys; the real console
entry — OS exit codes, stdout/stderr separation, argparse SystemExit paths —
was never exercised. This mirrors test_mcp.py's stdio test for the CLI:
a real ``python -m cli`` subprocess per case.

Deterministic: throwaway data dir per test, no network, no Qt.
"""

import json
import os
import subprocess
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _run_cli_wire(argv, data_dir, timeout=180):
    """Run the real console entry; return (exit_code, stdout, stderr)."""
    proc = subprocess.run(
        [sys.executable, "-m", "cli", "--data-dir", str(data_dir), *argv],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        timeout=timeout,
    )
    return proc.returncode, proc.stdout, proc.stderr


def test_cli_wire_plans_saved(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    code, out, err = _run_cli_wire(["plans-saved"], data)
    assert code == 0, f"exit={code}\nstderr:\n{err[-2000:]}"
    payload = json.loads(out)
    assert isinstance(payload, dict)


def test_cli_wire_tmdb_cache(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    code, out, err = _run_cli_wire(["tmdb-cache", "--query", "zzz-no-such-person"], data)
    assert code == 0, f"exit={code}\nstderr:\n{err[-2000:]}"
    assert isinstance(json.loads(out), dict)


def test_cli_wire_plan_then_execute_json_roundtrip(tmp_path):
    clips = tmp_path / "clips"
    clips.mkdir()
    (clips / "Wire.S01E01.1080p.mp4").write_bytes(b"\x00" * 64)
    data = tmp_path / "data"
    data.mkdir()

    code, out, err = _run_cli_wire(["plan", str(clips)], data)
    assert code == 0, f"plan exit={code}\nstderr:\n{err[-2000:]}"
    plan_id = json.loads(out)["plan_id"]

    code, out, err = _run_cli_wire(["execute", "--plan-id", plan_id, "--yes"], data)
    assert code == 0, f"execute exit={code}\nstderr:\n{err[-2000:]}"
    assert json.loads(out)["renamed"] == 1


def test_cli_wire_execute_without_yes_is_exit_2(tmp_path):
    """The confirmation gate survives the argparse boundary (exit 2, stderr JSON)."""
    clips = tmp_path / "clips"
    clips.mkdir()
    src = clips / "Wire.S01E01.1080p.mp4"
    src.write_bytes(b"\x00" * 64)
    data = tmp_path / "data"
    data.mkdir()

    code, out, _ = _run_cli_wire(["plan", str(clips)], data)
    assert code == 0
    plan_id = json.loads(out)["plan_id"]

    code, out, err = _run_cli_wire(["execute", "--plan-id", plan_id], data)
    assert code == 2, f"expected refusal exit 2, got {code}\nstderr:\n{err[-2000:]}"
    assert json.loads(err)["error"]["code"] == "confirmation_required"
    assert os.path.exists(str(src)), "refused execute must not touch media"
