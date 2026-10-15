"""Backward-compatibility tests for rename_logic (0.9.0 semantics).

The 0.9.0 test file imported a module that does not exist in this tree;
these tests lock the actual naming behavior instead: match_heroines and
format_filename must behave exactly as 0.9.0 did when no TMDB cache is
involved.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from rename_engine import match_heroines, format_filename

HEROINES = {
    "Deepika Padukone": {"aliases": ["dp", "deepika", "padukone"], "code": "HN1"},
    "Alia Bhatt": {"aliases": ["alia", "bhatt", "ab"], "code": "HN2"},
}


def test_match_exact_name():
    assert match_heroines(["Deepika Padukone"], HEROINES) == ["HN1"]


def test_match_alias():
    assert match_heroines(["dp"], HEROINES) == ["HN1"]
    assert match_heroines(["Alia"], HEROINES) == ["HN2"]


def test_match_fuzzy_typo():
    assert match_heroines(["deepika padukon"], HEROINES) == ["HN1"]


def test_match_no_match_omitted():
    assert match_heroines(["Nobody Xyz"], HEROINES) == []


def test_match_multi_sorted_unique():
    assert match_heroines(["Alia Bhatt", "Deepika Padukone", "dp"], HEROINES) == [
        "HN1", "HN2"]


def test_match_empty_heroine_data_initials():
    # 0.9.0 fallback when the codebook is empty
    assert match_heroines(["ab", "cd"], {}) == ["AB", "CD"]


def test_format_filename_hn0_fallback():
    name = format_filename("Bad Newz", 2024, "2160p", "AMZN", [], "Jaanam",
                           ".mkv", "HDR10")
    assert ".HN0." in name
    assert name == "Bad.Newz.2024.2160p.AMZN.HDR10.HN0.Jaanam.mkv"


def test_format_filename_pattern():
    name = format_filename("Dhamaka", 2022, "2160p", "NF", ["HN37"],
                           "Dandakadiyal", ".mkv", "HDR")
    assert name == "Dhamaka.2022.2160p.NF.HDR.HN37.Dandakadiyal.mkv"


def test_format_filename_sdr_excluded():
    name = format_filename("Crew", 2024, "2160p", "DSNP", ["HN3", "HN8"],
                           "Naina", ".mkv", "SDR")
    assert ".SDR." not in name
    assert "HN3HN8" in name
