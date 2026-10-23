"""tests/test_cli_verbs.py — Phase 1 pin (F-121): CLI verbs with no CLI-level test.

op-level coverage exists for these (e.g. test_phase6 covers op_templates_detail),
but the argparse wiring in cli/__main__.py was unexercised: a typo in the
parser setup for any of these verbs would ship silently. In-process, mirroring
test_cli.py's run_cli helper (kept local — test modules don't import each other).
"""

import json

import pytest

from cli.__main__ import main as cli_main


@pytest.fixture
def workdir(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    return data


def run_cli(argv, capsys):
    """Run the CLI in-process, returning (exit_code, stdout_json_or_None, stderr_text)."""
    code = cli_main(argv)
    out = capsys.readouterr()
    try:
        payload = json.loads(out.out) if out.out.strip() else None
    except json.JSONDecodeError:
        payload = None
    return code, payload, out.err


def test_verb_tmdb_cache(workdir, capsys):
    code, payload, _ = run_cli(["--data-dir", str(workdir), "tmdb-cache"], capsys)
    assert code == 0
    assert isinstance(payload, dict)


def test_verb_tmdb_cache_with_query(workdir, capsys):
    code, payload, _ = run_cli(
        ["--data-dir", str(workdir), "tmdb-cache", "--query", "zzz-no-such-person"],
        capsys,
    )
    assert code == 0
    assert isinstance(payload, dict)


def test_verb_templates_detail(workdir, capsys):
    code, payload, _ = run_cli(["--data-dir", str(workdir), "templates-detail"], capsys)
    assert code == 0
    assert isinstance(payload, dict)


def test_verb_plans_saved(workdir, capsys):
    code, payload, _ = run_cli(["--data-dir", str(workdir), "plans-saved"], capsys)
    assert code == 0
    assert isinstance(payload, dict)
