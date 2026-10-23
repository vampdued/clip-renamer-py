"""tests/test_cli.py — CLI contract tests: JSON I/O, exit codes, safety gates."""

import json
import os

import pytest

import clip_identity
from cli.__main__ import main as cli_main
from control_plane import ACTOR_CLI, build_control_plane


@pytest.fixture
def workdir(tmp_path):
    """An isolated clips dir + data dir for one CLI test."""
    clips = tmp_path / "clips"
    clips.mkdir()
    data = tmp_path / "data"
    data.mkdir()
    return clips, data


def run_cli(argv, capsys):
    """Run the CLI, returning (exit_code, stdout_json_or_None, stderr_text)."""
    code = cli_main(argv)
    out = capsys.readouterr()
    try:
        payload = json.loads(out.out) if out.out.strip() else None
    except json.JSONDecodeError:
        payload = None
    return code, payload, out.err


def make_clip(clips, name="Show.S01E01.1080p.mp4"):
    p = clips / name
    p.write_bytes(b"\x00" * 64)
    return str(p)


def test_plan_builds_json_and_leaves_media_untouched(workdir, capsys):
    clips, data = workdir
    src = make_clip(clips)
    code, payload, _ = run_cli(
        ["--data-dir", str(data), "plan", str(clips), "--movie", "Test Movie", "--year", "2022"],
        capsys,
    )
    assert code == 0
    assert payload["plan_id"]
    assert payload["counts"]["will_rename"] == 1
    item = payload["items"][0]
    assert item["src"] == src
    assert item["movie"] == "Test Movie"
    assert item["year"] == "2022"
    assert item["dst"] != src
    # Dry-run: the file is untouched.
    assert os.path.exists(src)


def test_plan_movie_year_flow_directly(workdir, capsys):
    """The TMDB pick flows into the plan via --movie/--year (no JSON hand-edits)."""
    clips, data = workdir
    make_clip(clips)
    _, payload, _ = run_cli(
        ["--data-dir", str(data), "plan", str(clips), "--movie", "Dune", "--year", "2021"],
        capsys,
    )
    assert payload["items"][0]["movie"] == "Dune"
    assert payload["items"][0]["year"] == "2021"
    assert "Dune" in payload["items"][0]["dst"]


def test_plan_source_is_canonicalised(workdir, capsys):
    """--source goes through the domain seam: 'webdl' lands as WEB-DL in the plan."""
    clips, data = workdir
    make_clip(clips)
    _, payload, _ = run_cli(
        ["--data-dir", str(data), "plan", str(clips), "--movie", "Dune", "--source", "webdl"],
        capsys,
    )
    item = payload["items"][0]
    assert item["source"] == "WEB-DL"
    assert "WEB-DL" in item["dst"]


def test_plan_source_keeps_unknown_values(workdir, capsys):
    clips, data = workdir
    make_clip(clips)
    _, payload, _ = run_cli(["--data-dir", str(data), "plan", str(clips), "--source", "some tag"], capsys)
    assert payload["items"][0]["source"] == "SOME TAG"


def test_execute_requires_yes(workdir, capsys):
    clips, data = workdir
    src = make_clip(clips)
    _, plan, _ = run_cli(["--data-dir", str(data), "plan", str(clips)], capsys)
    code, payload, err = run_cli(["--data-dir", str(data), "execute", "--plan-id", plan["plan_id"]], capsys)
    assert code == 2
    assert json.loads(err)["error"]["code"] == "confirmation_required"
    assert os.path.exists(src)  # nothing touched


def test_execute_yes_renames_and_records_batch(workdir, capsys):
    clips, data = workdir
    src = make_clip(clips)
    _, plan, _ = run_cli(
        ["--data-dir", str(data), "plan", str(clips), "--movie", "Test Movie", "--year", "2022"], capsys
    )
    code, payload, _ = run_cli(["--data-dir", str(data), "execute", "--plan-id", plan["plan_id"], "--yes"], capsys)
    assert code == 0
    assert payload["renamed"] == 1
    assert payload["batch_id"] == 1
    assert not os.path.exists(src)
    assert os.path.exists(payload["operations"][0]["dst"])


def test_execute_progress_emits_json_lines_on_stderr(workdir, capsys):
    """--progress streams {"progress": {...}} JSON lines on stderr, never tracebacks."""
    clips, data = workdir
    make_clip(clips)
    _, plan, _ = run_cli(["--data-dir", str(data), "plan", str(clips)], capsys)
    code, payload, err = run_cli(
        ["--data-dir", str(data), "execute", "--plan-id", plan["plan_id"], "--yes", "--progress"],
        capsys,
    )
    assert code == 0
    assert payload["renamed"] == 1
    lines = [json.loads(line) for line in err.splitlines() if line.strip()]
    assert len(lines) == 1, err  # one line per renamed file
    progress = lines[0]["progress"]
    assert progress["current"] == 1
    assert progress["total"] == 1
    assert progress["file"] == "Show.S01E01.1080p.mp4"
    assert "Traceback" not in err


def test_read_only_blocks_even_with_yes(workdir, capsys):
    clips, data = workdir
    src = make_clip(clips)
    _, plan, _ = run_cli(["--data-dir", str(data), "plan", str(clips)], capsys)
    code, _, err = run_cli(
        ["--data-dir", str(data), "--read-only", "execute", "--plan-id", plan["plan_id"], "--yes"],
        capsys,
    )
    assert code == 2
    assert json.loads(err)["error"]["code"] == "read_only"
    assert os.path.exists(src)


def test_read_only_flag_after_subcommand_also_blocks(workdir, capsys):
    """The argparse SUPPRESS regression: flags before AND after the subcommand work."""
    clips, data = workdir
    src = make_clip(clips)
    _, plan, _ = run_cli(["--data-dir", str(data), "plan", str(clips)], capsys)
    code, _, err = run_cli(
        ["execute", "--plan-id", plan["plan_id"], "--yes", "--read-only", "--data-dir", str(data)],
        capsys,
    )
    assert code == 2
    assert json.loads(err)["error"]["code"] == "read_only"
    assert os.path.exists(src)


def test_undo_requires_yes_and_restores(workdir, capsys):
    clips, data = workdir
    src = make_clip(clips)
    _, plan, _ = run_cli(
        ["--data-dir", str(data), "plan", str(clips), "--movie", "Test Movie", "--year", "2022"], capsys
    )
    _, executed, _ = run_cli(["--data-dir", str(data), "execute", "--plan-id", plan["plan_id"], "--yes"], capsys)
    batch_id = executed["batch_id"]

    code, _, err = run_cli(["--data-dir", str(data), "undo", "--batch-id", str(batch_id)], capsys)
    assert code == 2
    assert json.loads(err)["error"]["code"] == "confirmation_required"

    code, payload, _ = run_cli(["--data-dir", str(data), "undo", "--batch-id", str(batch_id), "--yes"], capsys)
    assert code == 0
    assert payload["success_count"] == 1
    assert os.path.exists(src)


def test_plan_id_traversal_rejected(workdir, capsys):
    _, data = workdir
    code, _, err = run_cli(["--data-dir", str(data), "execute", "--plan-id", "../../etc/passwd", "--yes"], capsys)
    assert code == 2
    assert json.loads(err)["error"]["code"] == "invalid_plan"


def test_crafted_plan_escaping_src_dir_rejected(workdir, capsys, tmp_path):
    clips, data = workdir
    src = make_clip(clips)
    evil_dst = str(tmp_path / "evil.mp4")
    plan_file = tmp_path / "evil_plan.json"
    plan_file.write_text(
        json.dumps(
            {
                "plan_id": "a1b2c3d4e5f6",
                "items": [
                    {
                        "src": src,
                        "dst": evil_dst,
                        "status": "will-rename",
                        "original_name": "x.mp4",
                        "proposed_name": "evil.mp4",
                    }
                ],
            }
        )
    )
    code, _, err = run_cli(["--data-dir", str(data), "execute", "--plan-file", str(plan_file), "--yes"], capsys)
    assert code == 2
    assert json.loads(err)["error"]["code"] == "invalid_plan"
    assert os.path.exists(src)
    assert not os.path.exists(evil_dst)


def test_crafted_plan_missing_status_rejected(workdir, capsys, tmp_path):
    """A plan item without a planner-marked status must not execute."""
    clips, data = workdir
    src = make_clip(clips)
    dst = str(clips / "renamed.mp4")
    plan_file = tmp_path / "nostatus_plan.json"
    plan_file.write_text(json.dumps({"plan_id": "a1b2c3d4e5f6", "items": [{"src": src, "dst": dst}]}))
    code, _, err = run_cli(["--data-dir", str(data), "execute", "--plan-file", str(plan_file), "--yes"], capsys)
    assert code == 2
    assert json.loads(err)["error"]["code"] == "invalid_plan"
    assert os.path.exists(src)


def test_codebook_add_requires_yes_and_validates_code(workdir, capsys):
    _, data = workdir
    code, _, err = run_cli(
        ["--data-dir", str(data), "codebook", "add", "--name", "Test Person", "--code", "HN999"],
        capsys,
    )
    assert code == 2
    assert json.loads(err)["error"]["code"] == "confirmation_required"

    code, _, err = run_cli(
        ["--data-dir", str(data), "codebook", "add", "--name", "Test Person", "--code", "bogus!!", "--yes"],
        capsys,
    )
    assert code == 2
    assert json.loads(err)["error"]["code"] == "usage"

    code, payload, _ = run_cli(
        ["--data-dir", str(data), "codebook", "add", "--name", "Test Person", "--code", "hn999", "--yes"],
        capsys,
    )
    assert code == 0
    assert payload["added"]["code"] == "HN999"  # normalized to upper

    code, payload, _ = run_cli(["--data-dir", str(data), "codebook", "lookup", "--query", "Test Person"], capsys)
    assert code == 0
    assert any(e["code"] == "HN999" for e in payload["entries"])


def test_read_commands_smoke(workdir, capsys):
    clips, data = workdir
    make_clip(clips)
    for argv in (
        ["--data-dir", str(data), "probe", str(clips)],
        ["--data-dir", str(data), "resolve-actress", "Pooja Hegde"],
        ["--data-dir", str(data), "history"],
        ["--data-dir", str(data), "templates"],
        ["--data-dir", str(data), "codebook", "lookup", "--query", "Pooja"],
    ):
        code, payload, _ = run_cli(argv, capsys)
        assert code == 0, argv
        assert payload is not None, argv


def test_enrich_movie_without_token_and_cache_is_json_error(workdir, capsys, monkeypatch):
    import tmdb as tmdb_module

    # The "no token" premise must be enforced, not assumed: a developer machine
    # with a real token in the OS keyring would otherwise reach the live network.
    monkeypatch.setattr(tmdb_module, "_get_token", lambda: None)
    _, data = workdir
    code, _, err = run_cli(["--data-dir", str(data), "enrich-movie", "--query", "Some Nonexistent Film XYZ"], capsys)
    # No token and nothing cached: a JSON error, never a traceback.
    assert code in (1, 2)
    assert "error" in json.loads(err)


def test_cli_execute_projects_clip_identity_and_rekeys_the_record(workdir, capsys):
    """The CLI rename path leaves one Clip Record at the final path."""
    clips, data = workdir
    src = make_clip(clips)
    _, plan, _ = run_cli(
        ["--data-dir", str(data), "plan", str(clips), "--movie", "Test Movie", "--year", "2022"],
        capsys,
    )
    clip_id = plan["items"][0]["clip_id"]
    assert clip_identity.is_valid_clip_id(clip_id)

    code, result, _ = run_cli(["--data-dir", str(data), "execute", "--plan-id", plan["plan_id"], "--yes"], capsys)
    assert code == 0
    operation = result["operations"][0]
    assert operation["clip_id"] == clip_id
    dst = operation["dst"]

    plane = build_control_plane(data_dir=str(data), actor=ACTOR_CLI)
    try:
        assert plane.clip_repo.get_by_path(src) is None
        record = plane.clip_repo.get_by_path(dst)
        assert record is not None and record.clip_id == clip_id
        assert plane.clip_repo.count() == 1
    finally:
        plane.db.close()


def test_cli_backfill_dry_run_then_apply(workdir, capsys):
    """'clip backfill' dry-runs by default and mints with --apply --yes."""
    import clip_identity
    from database.clip_repo import path_key

    clips, data = workdir
    src = make_clip(clips, name="plain.mp4")
    plane = build_control_plane(data_dir=str(data), actor=ACTOR_CLI)
    try:
        with plane.clip_repo.db.transaction() as conn:
            conn.execute(
                "INSERT INTO clip_records (path_key, path, filename, last_seen_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (path_key(src), src, "plain.mp4", "2026-01-01T00:00:00", "2026-01-01T00:00:00"),
            )
    finally:
        plane.db.close()

    code, payload, _ = run_cli(["--data-dir", str(data), "clip", "backfill"], capsys)
    assert code == 0
    assert payload["dry_run"] is True
    assert [r["path"] for r in payload["to_mint"]] == [src]

    code, payload, _ = run_cli(["--data-dir", str(data), "clip", "backfill", "--apply", "--yes"], capsys)
    assert code == 0
    assert payload["dry_run"] is False
    assert len(payload["minted"]) == 1
    assert clip_identity.is_valid_clip_id(payload["minted"][0]["clip_id"])
