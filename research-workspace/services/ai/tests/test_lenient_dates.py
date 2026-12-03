"""Lenient dates: a project must be created however its dates were written, and research
mode is always open discovery. Pure tests — no database."""
from datetime import date

from app.routes_tasks import (
    _clean_intake_patch,
    _date_or_none,
    _detect_research_mode,
    _parse_lenient_date,
    charter_over_limits,
)


def test_iso_date_is_kept():
    assert _date_or_none("2027-06-30", "Target completion") == date(2027, 6, 30)


def test_full_human_date_is_parsed():
    assert _date_or_none("30 June 2027", "Target completion") == date(2027, 6, 30)
    assert _date_or_none("30 Jun 2027", "Target completion") == date(2027, 6, 30)


def test_month_only_becomes_the_first_of_the_month():
    assert _date_or_none("June 2027", "Target completion") == date(2027, 6, 1)
    assert _date_or_none("Jun 2027", "Target completion") == date(2027, 6, 1)
    assert _date_or_none("2027-06", "Target completion") == date(2027, 6, 1)


def test_slash_dates_are_parsed():
    assert _date_or_none("30/06/2027", "Target completion") == date(2027, 6, 30)
    assert _date_or_none("2027/06/30", "Target completion") == date(2027, 6, 30)


def test_garbage_date_is_dropped_not_a_422():
    assert _date_or_none("not a date at all", "Target completion") is None
    assert _date_or_none("30 June 20", "Target completion") is None


def test_empty_and_none_dates_are_dropped():
    assert _date_or_none("", "Target completion") is None
    assert _date_or_none(None, "Target completion") is None
    assert _date_or_none("   ", "Target completion") is None


def test_clean_intake_patch_normalises_human_dates_to_iso():
    patch = _clean_intake_patch({
        "start": "8 December 2026",
        "target": "30 June 2027",
        "workstreams": [{"name": "Build", "start": "January 2027", "due": "15 Feb 2027"}],
        "gates": [{"name": "Go/No-go", "date": "June 2027"}],
    })
    assert patch["start"] == "2026-12-08"
    assert patch["target"] == "2027-06-30"
    assert patch["workstreams"][0]["start"] == "2027-01-01"
    assert patch["workstreams"][0]["due"] == "2027-02-15"
    assert patch["gates"][0]["date"] == "2027-06-01"


def test_clean_intake_patch_leaves_an_unparseable_date_as_is():
    patch = _clean_intake_patch({"target": "sometime next summer"})
    assert patch["target"] == "sometime next summer"
    assert _parse_lenient_date(patch["target"]) is None


def test_human_dates_never_trip_the_charter_length_check():
    assert charter_over_limits({"start": "30 June 2027", "target": "June 2027"}) == []
    assert charter_over_limits({"workstreams": [{"name": "W", "due": "30 June 2027"}]}) == []
    assert charter_over_limits({"gates": [{"name": "G", "date": "30 June 2027"}]}) == []


def test_unparseable_dates_never_trip_the_charter_length_check():
    assert charter_over_limits({"target": "sometime next summer"}) == []


def test_mode_is_always_open_discovery():
    assert _detect_research_mode("Use only approved sources for this study") == "open_discovery"
    assert _detect_research_mode("", "our confidential plant data") == "open_discovery"
    assert _clean_intake_patch({"mode": "closed_repository"}) == {}
    assert _clean_intake_patch({"mode": "open_discovery"}) == {"mode": "open_discovery"}
