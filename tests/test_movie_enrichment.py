"""Coordinator-level tests for the MovieEnrichment Cast Bridge flow.

No window fixture: the coordinator is driven directly with stub TMDB client
and stub table controller, and background jobs are run synchronously.
"""

import logging
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QObject, Signal

import ui.controllers.movie_enrichment as me_mod
from ui.controllers.movie_enrichment import MovieEnrichment
from ui.seq_worker import SeqJob


# --------------------------------------------------------------------- fakes


class FakeClient:
    """Stub for the TmdbClient seam the coordinator drives."""

    def __init__(self):
        self.token = True
        self.media_by_query = {}
        self.search_calls = []
        self.credits = []
        self.credits_raises = None
        self.cached_by_title = {}
        self.cached_search_hits = []
        self.saved_movies = []

    def has_token(self):
        return self.token

    def search_media(self, query):
        self.search_calls.append(query)
        return self.media_by_query.get(query, [])

    def get_media_credits(self, tmdb_id, **kwargs):
        if self.credits_raises is not None:
            raise self.credits_raises
        return self.credits

    def find_movie_by_title(self, title, year=None):
        return self.cached_by_title.get(title)

    def search_cached_movies(self, prefix, limit=8):
        return self.cached_search_hits

    def save_movie(self, movie):
        self.saved_movies.append(movie)


class FakeVideo:
    def __init__(self, movie_name="", year=""):
        self.movie_name = movie_name
        self.year = year


class FakeTable(QObject):
    clips_mutated = Signal(list)

    def __init__(self):
        super().__init__()
        self._videos = []
        self.preview_updates = []
        self.sync_calls = 0
        self.mutated = []

    @property
    def clips(self):
        return self._videos

    def selected_videos(self):
        return list(self._videos)

    def update_preview_for_video(self, video):
        self.preview_updates.append(video)
        return "preview.mp4"

    def sync_all_rows(self):
        self.sync_calls += 1


# ------------------------------------------------------------------ fixtures


@pytest.fixture
def client():
    return FakeClient()


@pytest.fixture
def table():
    return FakeTable()


@pytest.fixture
def coord(client, table):
    c = MovieEnrichment(tmdb_client=client, table_controller=table)
    spy = SimpleNamespace(
        status=[],
        candidates=[],
        identity=[],
        cast=[],
        preview_refreshes=0,
        mutated=[],
    )
    c.statusMessage.connect(lambda text, ms: spy.status.append((text, ms)))
    c.candidatesReady.connect(spy.candidates.append)
    c.movieIdentityReady.connect(lambda t, y, u: spy.identity.append((t, y, u)))
    c.movieCastReady.connect(spy.cast.append)
    c.previewRefreshRequested.connect(lambda: setattr(spy, "preview_refreshes", spy.preview_refreshes + 1))
    table.clips_mutated.connect(spy.mutated.append)
    c._spy = spy
    return c


@pytest.fixture
def jobs(monkeypatch):
    """Capture background jobs; run them deterministically and synchronously."""
    captured = []

    def capture(seq, fn, signals, pool=None):
        captured.append((seq, fn, signals))

    monkeypatch.setattr(me_mod, "start_seq_job", capture)

    def run_next():
        seq, fn, signals = captured.pop(0)
        SeqJob(seq, fn, signals).run()

    def run_all():
        while captured:
            run_next()

    return SimpleNamespace(pending=captured, run_next=run_next, run_all=run_all)


def _movie(title="Dune", year=2021, tid=1, cast=None, media_type="movie"):
    m = {"title": title, "year": year, "id": tid, "media_type": media_type}
    if cast is not None:
        m["cast"] = cast
    return m


# --------------------------------------------------------------------- search


def test_cache_hit_emits_candidates_without_auto_apply(coord, client, jobs):
    cast = [{"name": "Zendaya"}]
    client.cached_search_hits = [_movie(cast=cast)]
    coord.search_movie("dune")
    assert len(coord._spy.candidates) >= 1
    assert coord._spy.candidates[0][0]["title"] == "Dune"
    # Never auto-applies silently without user selection
    assert coord._spy.identity == []


def test_single_network_result_shows_candidates_without_auto_apply(coord, client, jobs):
    client.media_by_query["dune"] = [_movie()]
    coord.search_movie("dune")
    assert len(jobs.pending) == 1
    jobs.run_all()
    # Always emits candidatesReady so user can choose in Spotlight Palette
    assert len(coord._spy.candidates) == 1
    assert coord._spy.candidates[0][0]["title"] == "Dune"
    assert coord._spy.identity == []


def test_multiple_results_show_candidates(coord, client, jobs):
    client.media_by_query["dune"] = [_movie(title="Dune", tid=1), _movie(title="Dune 2", tid=2)]
    coord.search_movie("dune")
    jobs.run_all()
    assert len(coord._spy.candidates) == 1
    assert [m["id"] for m in coord._spy.candidates[0]] == [1, 2]
    assert coord._spy.identity == []


def test_no_results_reports_status(coord, client, jobs):
    client.media_by_query["dune"] = []
    coord.search_movie("dune")
    jobs.run_all()
    assert any("No TMDB matches" in text for text, _ in coord._spy.status)


def test_search_failure_reports_status(coord, client, jobs, monkeypatch):
    def boom(query):
        raise RuntimeError("net down")

    monkeypatch.setattr(client, "search_media", boom)
    coord.search_movie("dune")
    jobs.run_all()
    assert any("TMDB search failed" in text for text, _ in coord._spy.status)


def test_no_token_falls_back_to_cached_hits(coord, client, jobs):
    client.token = False
    hits = [_movie(title="Dune")]
    client.cached_search_hits = hits
    coord.search_movie("dune")
    assert jobs.pending == []
    assert coord._spy.candidates == [hits]


def test_no_token_no_hits_reports_status(coord, client, jobs):
    client.token = False
    coord.search_movie("dune")
    assert any("token not configured" in text for text, _ in coord._spy.status)


def test_empty_query_is_ignored(coord, jobs):
    coord.search_movie("   ")
    assert jobs.pending == []
    assert coord._spy.status == []


def test_stale_search_result_is_rejected(coord, client, jobs):
    """Regression: a slow earlier search must not overwrite a newer one."""
    client.media_by_query = {"a": [_movie(title="A", tid=1)], "b": [_movie(title="B", tid=2)]}
    coord.search_movie("a")  # seq 1
    coord.search_movie("b")  # seq 2
    assert len(jobs.pending) == 2
    jobs.run_next()  # stale result for "a" arrives late
    assert coord._spy.identity == []
    assert coord._spy.candidates == []
    jobs.run_next()  # current result for "b"
    assert len(coord._spy.candidates) == 1
    assert [m["id"] for m in coord._spy.candidates[0]] == [2]
    assert coord._spy.identity == []


# --------------------------------------------------------------------- apply


def test_apply_bulk_updates_selected_clips(coord, table, jobs):
    v1, v2 = FakeVideo(), FakeVideo()
    table._videos = [v1, v2]
    coord.apply_movie(_movie(title="Dune", year=2021, tid=9, cast=[{"name": "Zendaya"}]))
    assert (v1.movie_name, v1.year) == ("Dune", "2021")
    assert (v2.movie_name, v2.year) == ("Dune", "2021")
    assert table.preview_updates == [v1, v2]
    assert table.sync_calls == 1
    assert len(coord._spy.mutated) == 1
    assert coord._spy.preview_refreshes == 1
    assert coord._spy.cast == [[{"name": "Zendaya"}]]
    assert jobs.pending == []  # cast present: no credits fetch


def test_apply_without_selection_still_updates_inspector(coord, table):
    coord.apply_movie(_movie(title="Dune", year=2021, tid=9, cast=[]))
    assert coord._spy.identity == [("Dune", "2021", "https://www.themoviedb.org/movie/9")]
    assert coord._spy.preview_refreshes == 1


def test_missing_cast_triggers_credits_fetch(coord, client, jobs):
    client.credits = [{"name": "Timothee Chalamet"}]
    coord.apply_movie(_movie(tid=7))
    assert len(jobs.pending) == 1
    jobs.run_all()
    assert coord._spy.cast == [[{"name": "Timothee Chalamet"}]]
    assert client.saved_movies[0]["cast"] == [{"name": "Timothee Chalamet"}]


def test_credits_failure_emits_empty_cast_and_logs(coord, client, jobs, caplog):
    client.credits_raises = RuntimeError("boom")
    coord.apply_movie(_movie(tid=7))
    with caplog.at_level(logging.WARNING, logger="ui.controllers.movie_enrichment"):
        jobs.run_all()
    assert coord._spy.cast == [[]]
    assert "credits fetch failed" in caplog.text


def test_stale_credits_are_dropped(coord, client, jobs):
    """Credits for a superseded movie must not overwrite the current chips."""
    client.credits = [{"name": "Old Cast"}]
    coord.apply_movie(_movie(title="A", tid=1))
    coord.apply_movie(_movie(title="B", tid=2))
    assert len(jobs.pending) == 2
    jobs.run_next()  # A's credits arrive after B was applied
    assert coord._spy.cast == []
    jobs.run_next()  # B's credits
    assert coord._spy.cast == [[{"name": "Old Cast"}]]


def test_announce_movie_is_fetch_only(coord, table):
    """F-060: the popup-pick route announces identity/cast but never writes clips."""
    v1 = FakeVideo()
    table._videos = [v1]
    coord.announce_movie(_movie(title="Dune", year=2021, tid=9, cast=[{"name": "Zendaya"}]))
    assert (v1.movie_name, v1.year) == ("", ""), "announce_movie must not mutate clips"
    assert table.preview_updates == []
    assert table.sync_calls == 0
    assert len(coord._spy.mutated) == 0
    # ...but the fetch side still fires.
    assert coord._spy.identity == [("Dune", "2021", "https://www.themoviedb.org/movie/9")]
    assert coord._spy.cast == [[{"name": "Zendaya"}]]
    assert coord._spy.preview_refreshes == 1


# ------------------------------------------------------- window-level wiring


@pytest.fixture
def renamer_app(tmp_path):
    from data_directory import DataDirectory
    from rename_app import ClipRenamerApp

    window = ClipRenamerApp(data_dir=DataDirectory(tmp_path / "data"))
    yield window
    window.close()


def test_window_wires_enrichment_coordinator(renamer_app):
    assert isinstance(renamer_app.movie_enrichment, MovieEnrichment)


def test_enrich_person_cache_failure_is_logged_not_printed(renamer_app, monkeypatch, caplog):
    import rename_app as ra_mod
    from ui.seq_worker import SeqJob as _SeqJob

    def sync_start(seq, fn, signals, pool=None):
        _SeqJob(seq, fn, signals).run()

    monkeypatch.setattr(ra_mod, "start_seq_job", sync_start)
    monkeypatch.setattr(renamer_app.tmdb_client, "has_token", lambda: True)
    monkeypatch.setattr(renamer_app.tmdb_client, "enrich_person", Mock(side_effect=RuntimeError("boom")))
    with caplog.at_level(logging.WARNING, logger="rename_app"):
        renamer_app._enrich_tmdb_cache("Someone", 42, "")
    assert "TMDB cache enrich failed for Someone" in caplog.text
