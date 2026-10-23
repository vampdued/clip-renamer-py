"""tests/test_source_tags.py — The Source tag vocabulary: canonicalisation and pick-list groups."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from source_tags import (
    ALIASES,
    PLATFORM_TAGS,
    PROJECT_GROUP_LIMIT,
    STANDARD_TAGS,
    menu_groups,
    normalize_source,
)
from rename_engine import VideoFile


# ---------------------------------------------------------------- Canonicalisation ---


def test_normalize_known_aliases():
    assert normalize_source("webdl") == "WEB-DL"
    assert normalize_source("web-dl") == "WEB-DL"
    assert normalize_source("WEB.DL") == "WEB-DL"
    assert normalize_source("bd.remux") == "BDREMUX"
    assert normalize_source("remux") == "BDREMUX"
    assert normalize_source("jiohotstar") == "JHS"
    assert normalize_source("prime video") == "AMZN"


def test_normalize_ignores_case_spaces_dots_and_hyphens():
    for spelling in ("  WEB-DL ", "web dl", "Web.Dl", "WEB-DL"):
        assert normalize_source(spelling) == "WEB-DL"


def test_normalize_is_idempotent_over_every_canonical_token():
    for tag in PLATFORM_TAGS + STANDARD_TAGS:
        assert normalize_source(tag) == tag
        assert normalize_source(normalize_source(tag)) == tag


def test_normalize_unknown_passes_through_uppercased():
    assert normalize_source(" My Custom Tag ") == "MY CUSTOM TAG"
    assert normalize_source("JHS WEB-DL") == "JHS WEB-DL"


def test_normalize_empty_and_none():
    assert normalize_source("") == ""
    assert normalize_source("   ") == ""
    assert normalize_source(None) == ""


def test_alias_keys_are_folded_before_lookup():
    for key in ALIASES:
        assert key == key.lower()
        assert not any(separator in key for separator in " .-_")


# ---------------------------------------------------------------- Vocabulary shape ---


def test_canonical_tokens_are_dot_free_and_stable():
    for tag in PLATFORM_TAGS + STANDARD_TAGS:
        assert "." not in tag
        assert normalize_source(tag) == tag


def test_factory_groups_have_no_duplicates():
    combined = PLATFORM_TAGS + STANDARD_TAGS
    assert len(combined) == len(set(combined))


def test_every_alias_target_exists_in_a_factory_group():
    factory = set(PLATFORM_TAGS + STANDARD_TAGS)
    assert set(ALIASES.values()) <= factory


# ---------------------------------------------------------------- Pick-list groups ---


def test_menu_groups_without_project_tags():
    groups = menu_groups()
    assert [label for label, _ in groups] == ["Platforms", "Standards"]
    assert groups[0][1] == list(PLATFORM_TAGS)
    assert groups[1][1] == list(STANDARD_TAGS)


def test_menu_groups_adds_project_tags_that_are_not_in_the_vocabulary():
    groups = menu_groups(["ZEE5", "My Custom", "my custom", ""])
    assert [label for label, _ in groups] == ["Platforms", "Standards", "In this project"]
    assert groups[2][1] == ["MY CUSTOM"]


def test_menu_groups_dedupes_case_insensitively_and_normalises_aliases():
    groups = menu_groups(["webdl", "WEB-DL", "netflix", "custom", "Custom"])
    assert groups[2][1] == ["CUSTOM"]


def test_menu_groups_caps_the_project_group():
    tags = [f"tag {index}" for index in range(PROJECT_GROUP_LIMIT + 5)]
    groups = menu_groups(tags)
    assert len(groups[2][1]) == PROJECT_GROUP_LIMIT
    assert groups[2][1] == sorted(tag.upper() for tag in tags)[:PROJECT_GROUP_LIMIT]


# ---------------------------------------------------------------- Domain seam ---


def test_videofile_source_canonicalises_on_assignment():
    video = VideoFile("C:/fake/Clip.mkv")
    video.source = "webdl"
    assert video.source == "WEB-DL"


def test_videofile_source_coerces_none_to_empty():
    video = VideoFile("C:/fake/Clip.mkv")
    video.source = None
    assert video.source == ""


def test_videofile_source_keeps_unknown_values():
    video = VideoFile("C:/fake/Clip.mkv")
    video.source = "some tag"
    assert video.source == "SOME TAG"
