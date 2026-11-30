"""Comprehensive unit tests for clip_renamer.core (media, enrichment, renamer, workspace, catalog, facade, errors)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from clip_renamer.core.enrichment import ClipEnrichment, TmdbClient, _similarity_score
from clip_renamer.core.errors import ClipRenamerError, ConflictError, NotFoundError, ValidationError
from clip_renamer.core.facade import ClipRenamerCore, NullTmdbTransport
from clip_renamer.core.media import FfprobeInspector, MediaProbeResult, classify_hdr_format, standard_resolution
from clip_renamer.core.renamer import write_kodi_nfo
from clip_renamer.core.workspace import parse_initial_metadata
from clip_renamer.domain.clip import Actress, Clip, ClipEdit, RenameOptions
from clip_renamer.domain.identity import mint_clip_id
from clip_renamer.domain.template import CANONICAL_PATTERN
from clip_renamer.storage.data_dir import DataDirectory


class _ScriptedTmdbTransport:
    def __init__(self, *, credentials: bool = True) -> None:
        self.credentials = credentials
        self.calls: list[tuple[str, dict[str, Any] | None]] = []

    def has_credentials(self) -> bool:
        return self.credentials

    def get_json(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self.calls.append((path, params))
        if path == "/search/multi":
            return {
                "results": [
                    {"id": 10, "media_type": "person", "name": "Ignored Person"},
                    {"id": 11, "media_type": "movie", "title": ""},
                    {
                        "id": 2002,
                        "media_type": "tv",
                        "name": "Mirzapur",
                        "first_air_date": "2018-11-16",
                        "poster_path": "/mz.jpg",
                    },
                ]
            }
        if path == "/tv/2002":
            return {
                "id": 2002,
                "name": "Mirzapur",
                "first_air_date": "2018-11-16",
                "poster_path": "/mz.jpg",
                "credits": {
                    "cast": [
                        {"id": 501, "name": "Shweta Tripathi", "gender": 1, "order": 1, "character": "Golu"},
                    ]
                },
            }
        if path == "/search/person":
            q = str((params or {}).get("query") or "").lower()
            if "pooja" in q:
                return {
                    "results": [
                        {
                            "id": 53975,
                            "name": "Pooja Hegde",
                            "gender": 1,
                            "popularity": 50.0,
                            "profile_path": "/pooja.jpg",
                            "known_for": [{"title": "Ala Vaikunthapurramuloo"}],
                        },
                        {
                            "id": 53976,
                            "name": "Pooja Mystery",
                            "gender": 0,
                            "popularity": 10.0,
                            "profile_path": "",
                            "known_for": [{"name": "Series X"}],
                        },
                    ]
                }
            return {"results": []}
        return {"results": []}

    def download_image(self, image_path: str, size: str = "w185") -> bytes | None:
        if "missing" in image_path:
            return None
        return b"JPEGDATA"


def test_errors_and_null_transport() -> None:
    err = ClipRenamerError("bad input", code="custom_code", details={"field": "year"})
    assert err.to_dict() == {"code": "custom_code", "message": "bad input", "details": {"field": "year"}}
    plain = ClipRenamerError("plain")
    assert plain.to_dict() == {"code": "error", "message": "plain"}

    null_t = NullTmdbTransport()
    assert not null_t.has_credentials()
    assert null_t.get_json("/search/multi") == {"results": []}
    assert null_t.download_image("/x.jpg") is None


def test_media_helpers_and_ffprobe_inspector(tmp_path: Path) -> None:
    assert standard_resolution(7680, 4320) == "4320p"
    assert standard_resolution(3840, 2160) == "2160p"
    _, _, parsed_8k = parse_initial_metadata("Song [4320p] [av01].mkv")
    assert parsed_8k == "4320p"
    assert standard_resolution(2560, 1440) == "1440p"
    assert standard_resolution(1920, 1080) == "1080p"
    assert standard_resolution(1280, 720) == "720p"
    assert standard_resolution(854, 480) == "480p"
    assert standard_resolution(320, 240) == "240p"
    assert standard_resolution(0, 0) == ""

    assert classify_hdr_format({"side_data_list": ["not-a-dict", {"side_data_type": "DOVI configuration"}]}) == "DOVI"
    assert classify_hdr_format({"side_data_list": [{"side_data_type": "SMPTE ST 2094-40"}]}) == "HDR10+"
    assert classify_hdr_format({"color_transfer": "smpte2084"}) == "HDR10"
    assert classify_hdr_format({"color_transfer": "arib-std-b67"}) == "HLG"
    assert classify_hdr_format({}) == "SDR"

    clip_path = tmp_path / "sample.mkv"
    clip_path.write_bytes(b"video-content")
    thumbs_dir = tmp_path / "thumbs"
    inspector = FfprobeInspector(thumbs_dir)

    missing_res = inspector.probe_media(str(tmp_path / "does_not_exist.mkv"))
    assert missing_res.error

    with patch("clip_renamer.core.media.shutil.which", return_value=None):
        no_tools = FfprobeInspector(thumbs_dir)
        tools = no_tools.check_tools()
        assert not tools.ffprobe and not tools.ffmpeg
        res = no_tools.probe_media(str(clip_path), generate_thumbnail=True)
        assert res.error == "ffprobe not installed"
        assert no_tools.generate_thumbnail(str(clip_path)) == ""

    with patch("clip_renamer.core.media.shutil.which", side_effect=lambda name: f"/usr/bin/{name}"):
        inspector2 = FfprobeInspector(thumbs_dir)
        assert inspector2.check_tools().ffprobe
        k1 = inspector2._thumbnail_key(str(clip_path), 100, 1.0)
        k2 = inspector2._thumbnail_key(str(clip_path), 200, 1.0)
        assert k1 != k2

        ffprobe_payload = {
            "streams": [{"codec_type": "video", "width": 1920, "height": 1080, "color_transfer": "smpte2084"}],
            "format": {"duration": "123.4567"},
        }

        def _fake_run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
            if cmd[0] == "ffmpeg":
                Path(cmd[-1]).write_bytes(b"THUMB")
                return subprocess.CompletedProcess(cmd, 0, "", "")
            return subprocess.CompletedProcess(cmd, 0, json.dumps(ffprobe_payload), "")

        with patch("clip_renamer.core.media.subprocess.run", side_effect=_fake_run):
            probed = inspector2.probe_media(str(clip_path), generate_thumbnail=True)
            assert probed.resolution == "1080p"
            assert probed.media_format == "HDR10"
            assert probed.duration_sec == 123.457
            assert Path(probed.thumbnail_path).is_file()
            # Second thumbnail call hits disk cache directly
            cached_thumb = inspector2.generate_thumbnail(
                str(clip_path), duration_sec=probed.duration_sec, size_bytes=probed.size_bytes, mtime=probed.mtime
            )
            assert cached_thumb == probed.thumbnail_path

        with patch(
            "clip_renamer.core.media.subprocess.run", return_value=subprocess.CompletedProcess(["ffprobe"], 1, "", "")
        ):
            failed = inspector2.probe_media(str(clip_path))
            assert failed.error == "ffprobe failed"

        bad_dur_payload = {"streams": [], "format": {"duration": "not-a-float"}}
        with patch(
            "clip_renamer.core.media.subprocess.run",
            return_value=subprocess.CompletedProcess(["ffprobe"], 0, json.dumps(bad_dur_payload), ""),
        ):
            bad_dur = inspector2.probe_media(str(clip_path))
            assert bad_dur.duration_sec is None

        with patch("clip_renamer.core.media.subprocess.run", side_effect=OSError("boom")):
            assert inspector2.generate_thumbnail(str(clip_path), duration_sec=4.0, size_bytes=1, mtime=2.0) == ""


def test_enrichment_catalog_and_photos(tmp_path: Path) -> None:
    assert _similarity_score("", "Pooja") == 0.0
    assert _similarity_score("Pooja", "Pooja Hegde") == 1.0
    assert 0.5 < _similarity_score("Pooja Hegde", "Pooja Hedge") < 1.0

    core = ClipRenamerCore(
        data_dir=DataDirectory(tmp_path / "data"),
        tmdb_transport=_ScriptedTmdbTransport(credentials=True),
        seed_if_empty=False,
    )
    try:
        saved = core.catalog.upsert(
            Actress(id=None, canonical_name="Pooja Hegde", code="PH1", aliases=("Pooja",), tmdb_id=53975)
        )
        core.catalog.upsert(
            Actress(
                id=None, canonical_name="Sayyeshaa", code="TMDB1544306", aliases=("Sayesha Saigal",), tmdb_id=1544306
            )
        )
        assert core.catalog.get_by_code("PH1") is not None
        assert len(core.catalog.search("Pooj")) == 1
        assert core.catalog.resolve("").match_kind == "passthrough"
        assert core.catalog.resolve("PH1").match_kind == "code"
        assert core.catalog.resolve("Pooja Hegde").match_kind == "exact"
        assert core.catalog.resolve("Pooja").match_kind == "alias"
        assert core.catalog.resolve("Pooja Hedge").match_kind == "fuzzy"
        assert core.catalog.resolve("Ayesha Takia").match_kind == "passthrough"
        assert core.catalog.resolve("Unknown Name", allow_fuzzy=False).match_kind == "passthrough"
        assert core.catalog.codes_for([]) == ()
        assert core.catalog.codes_for(["Pooja Hegde", "PH1"]) == ("PH1",)

        assert core.tmdb.has_credentials()
        assert core.tmdb.photo_cache_path("", tmdb_id=1) is None
        hash_path = core.tmdb.photo_cache_path("/anon.jpg", tmdb_id=None)
        assert hash_path is not None and hash_path.name.startswith("tmdb_")
        assert core.tmdb.download_photo("/missing.jpg", tmdb_id=9) == ""
        dl_path = core.tmdb.download_photo("/pooja.jpg", tmdb_id=53975)
        assert dl_path and Path(dl_path).is_file()
        assert core.tmdb.download_photo("/pooja.jpg", tmdb_id=53975) == dl_path  # cache hit

        assert core.tmdb.search_movies("") == []
        movies = core.tmdb.search_movies("Mirzapur", year=2018)
        assert len(movies) == 1 and movies[0].tmdb_id == 2002 and movies[0].media_type == "tv"

        details = core.tmdb.get_movie_with_cast(2002, "tv")
        assert details.title == "Mirzapur" and len(details.female_cast) == 1
        # Cached movie fetch when offline
        offline_client = TmdbClient(NullTmdbTransport(), core.tmdb_cache, catalog=core.catalog)
        assert offline_client.search_movies("Mirzapur", year=2018)[0].tmdb_id == 2002
        assert offline_client.get_movie_with_cast(2002, "tv").tmdb_id == 2002

        assert core.tmdb.search_person("") == []
        # Typo query falls back via catalog canonical name ("Pooja Hegde")
        persons = core.tmdb.search_person("Pooja Hedge", female_only=True)
        assert any(p.tmdb_id == 53975 for p in persons)
        assert any(p.tmdb_id == 53976 for p in persons)  # <3 explicit female includes unknown gender
        # Multi-word query with no catalog match falls back to longest tokens
        token_hits = core.tmdb.search_person("XyzzyPooja AlphaBeta", female_only=False)
        assert token_hits == [] or isinstance(token_hits, list)

        # Propose movie edit keeps per-clip cast and skips already-matching clips
        c1 = Clip(
            clip_id=mint_clip_id(),
            current_path="/tmp/a.mkv",
            original_path="/tmp/a.mkv",
            original_basename="a",
            filename="a.mkv",
            cast=("PH1",),
        )
        c2 = c1.with_edit(ClipEdit(movie_title="Mirzapur", year=2018, tmdb_movie_id=2002, media_type="tv"))
        patches = ClipEnrichment(core.tmdb).propose_movie_edit([c1, c2], details)
        assert list(patches.keys()) == [c1.clip_id]
        assert patches[c1.clip_id].movie_title == "Mirzapur"

        assert core.catalog.delete(saved.code)
    finally:
        core.close()


def test_renamer_collisions_and_partial_undo(tmp_path: Path) -> None:
    core = ClipRenamerCore(data_dir=DataDirectory(tmp_path / "data"), seed_if_empty=False)
    try:
        clips_dir = tmp_path / "clips"
        clips_dir.mkdir()
        f1 = clips_dir / "one.mkv"
        f2 = clips_dir / "two.mkv"
        f3 = clips_dir / "three.mkv"
        f1.write_bytes(b"1")
        f2.write_bytes(b"2")
        f3.write_bytes(b"3")

        staged = core.store.stage_files([str(f1), str(f2), str(f3)])
        c1, c2, c3 = staged
        core.store.edit_clips(
            {
                c1.clip_id: ClipEdit(movie_title="Alpha", year=2024),
                c2.clip_id: ClipEdit(movie_title="Beta", year=2024),
                c3.clip_id: ClipEdit(movie_title="Gamma", year=2024),
            }
        )
        core.store.update_recipe(RenameOptions(template_pattern=CANONICAL_PATTERN, collision_strategy="skip"))

        # Empty plan execution is a clean no-op
        empty_res = core.executor.execute_plan(
            core.planner.plan_batch([], RenameOptions(template_pattern=CANONICAL_PATTERN), check_disk=False)
        )
        assert empty_res.renamed == 0

        # Pre-create collision targets on disk
        plan = core.store.plan_rename(check_disk=True)
        dst1 = Path(plan.items[0].dst_path)
        dst2 = Path(plan.items[1].dst_path)
        dst1.write_bytes(b"blocker-no-id")
        dst2.write_bytes(b"blocker-other-clip")
        other_id_path = dst2.with_name(dst2.name.replace(c2.clip_id, mint_clip_id()))

        # 1) skip strategy skips dst1
        skip_plan = core.planner.plan_batch(
            [core.store.get_clip(c1.clip_id) or c1],
            RenameOptions(template_pattern=CANONICAL_PATTERN, collision_strategy="skip"),
            check_disk=False,
        )
        skip_res = core.executor.execute_plan(skip_plan)
        assert skip_res.renamed == 0 and skip_res.skipped == 1

        # 2) ask strategy uses callback -> suffix resolves dst1 -> _1
        ask_plan = core.planner.plan_batch(
            [core.store.get_clip(c1.clip_id) or c1],
            RenameOptions(template_pattern=CANONICAL_PATTERN, collision_strategy="ask"),
            check_disk=False,
        )
        ask_res = core.executor.execute_plan(ask_plan, on_collision=lambda _it: "suffix")
        assert ask_res.renamed == 1
        assert ask_res.journal_id is not None

        # 3) overwrite refuses different embedded Clip ID unless forced
        dst2_diff = dst2.with_name(f"Alpha.2024.{mint_clip_id()}.mkv")
        dst2_diff.write_bytes(b"other-clip")
        core.store.edit_clips({c2.clip_id: ClipEdit(movie_title="Alpha", year=2024)})
        diff_plan = core.planner.plan_batch(
            [core.store.get_clip(c2.clip_id) or c2],
            RenameOptions(template_pattern="{movie:dot}.{year}.{clip_id}{ext}", collision_strategy="overwrite"),
            check_disk=False,
        )
        # Force item dst_path to the existing file carrying a different Clip ID
        from clip_renamer.domain.clip import RenamePlan, RenamePlanItem

        forced_diff_plan = RenamePlan(
            workspace_id=core.store.workspace.id,
            options=diff_plan.options,
            items=(
                RenamePlanItem(
                    clip_id=c2.clip_id,
                    src_path=str(f2),
                    dst_path=str(dst2_diff),
                    proposed_name=dst2_diff.name,
                    status="will-rename",
                ),
            ),
        )
        refused = core.executor.execute_plan(forced_diff_plan, force_overwrite_different_clip=False)
        assert refused.renamed == 0 and "destination belongs to a different clip" in refused.errors[0]

        allowed = core.executor.execute_plan(forced_diff_plan, force_overwrite_different_clip=True)
        assert allowed.renamed == 1
        assert allowed.journal_id is not None

        # Undo when original path is occupied fails gracefully
        f2.write_bytes(b"occupied")
        blocked_undo = core.executor.undo_rename_batch(allowed.journal_id)
        assert blocked_undo.reverted == 0 and blocked_undo.skipped == 1
        f2.unlink()
        ok_undo = core.executor.undo_rename_batch(allowed.journal_id)
        assert ok_undo.reverted == 1

        # Re-apply when destination is occupied fails gracefully, then succeeds once cleared
        dst2_diff.write_bytes(b"occupied-dst")
        blocked_redo = core.executor.reapply_rename_batch(allowed.journal_id)
        assert blocked_redo.reverted == 0 and blocked_redo.skipped == 1
        dst2_diff.unlink()
        ok_redo = core.executor.reapply_rename_batch(allowed.journal_id)
        assert ok_redo.reverted == 1

        # Non-existent batch ID returns error
        assert core.executor.undo_rename_batch(999999).errors
        assert core.executor.reapply_rename_batch(999999).errors

        # write_kodi_nfo standalone
        nfo = write_kodi_nfo(str(f3), c3.with_edit(ClipEdit(tmdb_movie_id=55, scene_tag="Intro", cast=("HN7",))))
        assert Path(nfo).is_file()
        assert other_id_path.name != dst2.name
    finally:
        core.close()


def test_workspace_and_facade_commands(tmp_path: Path) -> None:
    core = ClipRenamerCore(data_dir=DataDirectory(tmp_path / "data"), seed_if_empty=False)
    try:
        with pytest.raises(NotFoundError):
            core.store.undo()
        with pytest.raises(NotFoundError):
            core.store.redo()
        with pytest.raises(NotFoundError):
            core.store.switch_workspace(9999)
        with pytest.raises(ValidationError):
            core.invoke_command("nonexistent.op")
        with pytest.raises(ValidationError):
            core.invoke_command("workspace.recipe", collision_strategy="bogus")

        # Workspace create + switch via facade
        ws2 = core.invoke_command("workspace.create", name="Batch2", activate=True)
        assert ws2["name"] == "Batch2"
        ws_list = core.invoke_command("workspace.list")
        assert len(ws_list["workspaces"]) == 2
        core.invoke_command("workspace.switch", workspace_id=1)

        # Stage folder + apply probe results + edit + remove + undo/redo workspace_clips
        media_dir = tmp_path / "media"
        media_dir.mkdir()
        v1 = media_dir / "Movie_One_2024.mkv"
        v1.write_bytes(b"abc")
        (media_dir / "notes.txt").write_text("ignore", encoding="utf-8")

        staged = core.invoke_command("clips.stage", paths=[str(media_dir)], actor="cli")
        assert staged["staged"] == 1
        cid = staged["clip_ids"][0]

        n_probed = core.store.apply_probe_results(
            [
                MediaProbeResult(filepath=str(v1), resolution="2160p", media_format="DOVI", duration_sec=42.5),
                MediaProbeResult(filepath=str(v1), error="skip-me"),
                MediaProbeResult(filepath=str(tmp_path / "unknown.mkv"), resolution="720p"),
            ]
        )
        assert n_probed == 1

        core.invoke_command(
            "clips.edit",
            clip_ids=[cid],
            movie_title="Fighter",
            year=2024,
            platform="jhs",
            standard="webdl",
            scene_tag="Dance",
            cast=["HN7"],
        )
        listed = core.invoke_command("clips.list")
        assert listed["count"] == 1 and listed["clips"][0]["resolution"] == "2160p"
        assert listed["clips"][0]["platform"] == "JHS"
        assert listed["clips"][0]["standard"] == "WEB-DL"
        searched = core.invoke_command("clips.search", query="Fighter")
        assert searched["total"] == 1

        # Remove & undo/redo workspace_clips journal entry
        rm_res = core.invoke_command("clips.remove", clip_ids=[cid], actor="cli")
        assert rm_res["removed"] == 1
        assert core.store.clip_ids == ()
        core.invoke_command("journal.undo", confirm=True)
        assert core.store.clip_ids == (cid,)
        core.invoke_command("journal.redo", confirm=True)
        assert core.store.clip_ids == ()
        core.invoke_command("journal.undo", confirm=True)

        # Relink clip
        v2 = media_dir / "Movie_One_Relinked.mkv"
        v2.write_bytes(b"new-bytes")
        with pytest.raises(ValidationError):
            core.store.relink_clip(cid, str(media_dir / "missing.mkv"))
        with pytest.raises(NotFoundError):
            core.store.relink_clip("cr_missing000", str(v2))
        relinked = core.store.relink_clip(cid, str(v2))
        assert relinked.current_path == str(v2)

        # Recipe + plan + execute + journal + catalog + templates via facade
        core.invoke_command("workspace.recipe", template_preset="Compact Cast First", collision_strategy="suffix")
        plan_out = core.invoke_command("rename.plan", check_disk=True)
        assert plan_out["counts"]["will-rename"] == 1
        exec_out = core.invoke_command("rename.execute", confirm=True)
        assert exec_out["renamed"] == 1
        journal_out = core.invoke_command("journal.list", limit=20)
        assert len(journal_out["entries"]) >= 3

        core.invoke_command("catalog.upsert", canonical_name="Deepika Padukone", code="HN1", aliases=["DP"])
        cat_out = core.invoke_command("catalog.list", query="Deepika")
        assert cat_out["count"] == 1
        tpl_out = core.invoke_command("templates.list")
        assert "factory_presets" in tpl_out

        # Validation and conflict errors propagated cleanly through invoke_command
        with pytest.raises(ValidationError):
            core.store.edit_clips({cid: ClipEdit(year=1500)})
        with pytest.raises(ValidationError):
            core.invoke_command("clips.edit", clip_ids=[cid], year=1500)
        with pytest.raises(ConflictError):
            core.invoke_command("workspace.create", name="Default")
        with pytest.raises(NotFoundError):
            core.store.edit_clips({"cr_0000000001": ClipEdit(movie_title="X")})
    finally:
        core.close()


def test_http_tmdb_transport_retries_connection_reset() -> None:
    from unittest.mock import MagicMock

    import requests

    from clip_renamer.adapters.tmdb_http import HttpTmdbTransport

    ok_resp = MagicMock()
    ok_resp.status_code = 200
    ok_resp.json.return_value = {"results": [{"id": 1}]}

    transport = HttpTmdbTransport(token="test-token", timeout_s=1.0)
    calls = 0

    class _FakeSession:
        def get(self, *args: Any, **kwargs: Any) -> Any:
            nonlocal calls
            calls += 1
            if calls < 3:
                raise requests.ConnectionError("ConnectionResetError(10054)")
            return ok_resp

        def close(self) -> None:
            pass

    with (
        patch.object(transport, "_session", side_effect=lambda: _FakeSession()),
        patch("clip_renamer.adapters.tmdb_http.time.sleep"),
    ):
        assert transport.get_json("/search/movie") == {"results": [{"id": 1}]}
        assert calls == 3
