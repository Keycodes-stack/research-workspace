import pytest
from pydantic import ValidationError

from app.routes_tasks import ProjectCompleteIn, ProjectIntakeIn, charter_over_limits


def test_short_charter_has_no_problems():
    assert charter_over_limits({"objective": "Assess solar.", "workstreams": [{"name": "Site"}]}) == []


def test_long_text_is_reported_not_trimmed():
    problems = charter_over_limits({"objective": "x" * 1201})
    assert problems == ["objective (1201 of 1200 characters)"]


def test_whitespace_does_not_count_toward_the_limit():
    assert charter_over_limits({"objective": " " + "x" * 1200 + "  "}) == []


def test_too_many_workstreams_are_reported():
    problems = charter_over_limits({"workstreams": [{"name": str(i)} for i in range(9)]})
    assert problems == ["workstreams (9 of at most 8)"]


def test_long_object_field_is_reported_with_its_path():
    problems = charter_over_limits({"risks": [{"risk": "y" * 301}]})
    assert problems == ["risks.risk (301 of 300 characters)"]


def test_long_list_item_is_reported():
    problems = charter_over_limits({"departments": ["d" * 101]})
    assert problems == ["departments (an item is over 100 characters)"]


def test_complete_accepts_a_50k_charter_the_wizard_can_produce():
    # The wizard's own per-field limits allow a charter of ~52k; the old 40k cap rejected it with 422.
    body = ProjectCompleteIn(name="T", mode="open_discovery", charter={"objective": "x" * 50_000})
    assert len(body.charter["objective"]) == 50_000


def test_complete_rejects_a_charter_over_the_100k_cap():
    with pytest.raises(ValidationError, match="charter is too large"):
        ProjectCompleteIn(name="T", mode="open_discovery", charter={"objective": "x" * 100_001})


def test_other_flows_keep_the_40k_cap():
    # Only ProjectCompleteIn was raised; the intake flow still rejects a 50k draft.
    with pytest.raises(ValidationError, match="draft is too large"):
        ProjectIntakeIn(mode="start", draft={"objective": "x" * 50_000})
