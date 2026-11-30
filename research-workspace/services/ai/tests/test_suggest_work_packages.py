"""clean_suggestions: pure function, no database."""
from app.routes_suggest import MAX_SUGGESTIONS, clean_suggestions


def test_duplicates_against_existing_titles_are_dropped_case_insensitively():
    raw = [
        {"title": "Costing", "brief": "New."},
        {"title": "pilot study", "brief": "Existing title, different case."},
        {"title": "  Pilot Study  ", "brief": "Existing title, padded."},
    ]
    out = clean_suggestions(raw, {"Pilot Study"})
    assert [s["title"] for s in out] == ["Costing"]


def test_duplicates_within_the_model_reply_are_dropped():
    raw = [{"title": "Costing", "brief": "First."}, {"title": "COSTING", "brief": "Second."}]
    assert len(clean_suggestions(raw, set())) == 1


def test_blank_titles_and_non_dicts_are_dropped_and_the_list_is_capped():
    raw = [{"title": "   ", "brief": "Blank."}, "not a dict",
           *[{"title": f"Package {i}", "brief": ""} for i in range(10)]]
    out = clean_suggestions(raw, set())
    assert len(out) == MAX_SUGGESTIONS
    assert [s["title"] for s in out] == [f"Package {i}" for i in range(MAX_SUGGESTIONS)]


def test_titles_and_briefs_are_truncated_to_the_create_limits():
    raw = [{"title": "x" * 500, "brief": "y" * 20000}]
    out = clean_suggestions(raw, set())
    assert len(out[0]["title"]) == 300
    assert len(out[0]["brief"]) == 10000


def test_a_missing_brief_becomes_empty_and_a_non_list_is_nothing():
    assert clean_suggestions([{"title": "Costing"}], set()) == [{"title": "Costing", "brief": ""}]
    assert clean_suggestions("suggestions", set()) == []
    assert clean_suggestions(None, set()) == []
