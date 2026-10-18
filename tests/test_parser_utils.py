"""Backward-compatibility tests for rename_logic (0.9.0 semantics).

The 0.9.0 test file imported a module that does not exist in this tree;
these tests lock the actual naming behavior instead: match_heroines and
format_filename must behave exactly as 0.9.0 did when no TMDB cache is
involved.
"""

import os
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from database.actress_repo import ActressModel, ActressRepository
from database.connection import AppDatabase
from rename_engine import match_heroines, format_filename

HEROINES = {
    "Deepika Padukone": {"aliases": ["dp", "deepika", "padukone"], "code": "HN1"},
    "Alia Bhatt": {"aliases": ["alia", "bhatt", "ab"], "code": "HN2"},
}


@pytest.fixture
def heroine_repo():
    with tempfile.TemporaryDirectory() as tmpdir:
        db = AppDatabase(os.path.join(tmpdir, "test.db"))
        repo = ActressRepository(db)
        for name, entry in HEROINES.items():
            repo.upsert(
                ActressModel(
                    canonical_name=name,
                    code=entry["code"],
                    aliases=list(entry["aliases"]),
                )
            )
        yield repo
        db.close()


@pytest.fixture
def empty_repo():
    with tempfile.TemporaryDirectory() as tmpdir:
        db = AppDatabase(os.path.join(tmpdir, "test.db"))
        yield ActressRepository(db)
        db.close()


def test_match_exact_name(heroine_repo):
    assert match_heroines(["Deepika Padukone"], actress_repo=heroine_repo) == ["HN1"]


def test_match_alias(heroine_repo):
    assert match_heroines(["dp"], actress_repo=heroine_repo) == ["HN1"]
    assert match_heroines(["Alia"], actress_repo=heroine_repo) == ["HN2"]


def test_match_fuzzy_typo(heroine_repo):
    assert match_heroines(["deepika padukon"], actress_repo=heroine_repo) == ["HN1"]


def test_match_no_match_omitted(heroine_repo):
    assert match_heroines(["Nobody Xyz"], actress_repo=heroine_repo) == []


def test_match_multi_sorted_unique(heroine_repo):
    assert match_heroines(["Alia Bhatt", "Deepika Padukone", "dp"], actress_repo=heroine_repo) == ["HN1", "HN2"]


def test_match_empty_heroine_data_initials(empty_repo):
    # 0.9.0 fallback when the codebook is empty
    assert match_heroines(["ab", "cd"], actress_repo=empty_repo) == ["AB", "CD"]


def test_format_filename_hn0_fallback():
    name = format_filename("Bad Newz", 2024, "2160p", "AMZN", [], "Jaanam", ".mkv", "HDR10")
    assert ".HN0." in name
    assert name == "Bad.Newz.2024.2160p.AMZN.HDR10.HN0.Jaanam.mkv"


def test_format_filename_pattern():
    name = format_filename("Dhamaka", 2022, "2160p", "NF", ["HN37"], "Dandakadiyal", ".mkv", "HDR")
    assert name == "Dhamaka.2022.2160p.NF.HDR.HN37.Dandakadiyal.mkv"


def test_format_filename_sdr_excluded():
    name = format_filename("Crew", 2024, "2160p", "DSNP", ["HN3", "HN8"], "Naina", ".mkv", "SDR")
    assert ".SDR." not in name
    assert "HN3HN8" in name
