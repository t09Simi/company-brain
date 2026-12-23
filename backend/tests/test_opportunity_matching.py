from fractions import Fraction

import pytest

from app.opportunity_matching import Eligibility, MatchWeights, calculate_match, evaluate_eligibility


def test_score_returns_matched_missing_and_weighted_points():
    match = calculate_match(
        profile_skill_ids=[3, 1, 1],
        profile_tag_ids=[7],
        required_skill_ids=[2, 1, 1],
        preferred_skill_ids=[3],
        interest_tag_ids=[7, 8],
    )
    assert match.score == 60
    assert match.required_skills.matched_ids == (1,)
    assert match.required_skills.missing_ids == (2,)
    assert match.required_skills.earned_points == 30
    assert match.required_skills.available_points == 60
    assert match.preferred_skills.earned_points == 20
    assert match.interests.matched_ids == (7,)
    assert match.interests.missing_ids == (8,)
    assert match.interests.earned_points == 10


def test_unused_categories_redistribute_available_points():
    match = calculate_match(
        profile_skill_ids={1}, profile_tag_ids={7},
        required_skill_ids={1, 2}, preferred_skill_ids=(), interest_tag_ids={7},
    )
    assert match.score == 63
    assert match.required_skills.earned_points == Fraction(75, 2)
    assert match.required_skills.available_points == 75
    assert match.preferred_skills.available_points == 0
    assert match.interests.available_points == 25


@pytest.mark.parametrize(
    ("required", "preferred", "interests", "expected_score"),
    [
        ((), (), (), None),
        ((1,), (), (), 0),
        ((), (2,), (), 0),
        ((), (), (7,), 0),
    ],
)
def test_empty_profile_and_empty_opportunity_are_distinct(required, preferred, interests, expected_score):
    match = calculate_match(
        profile_skill_ids=(), profile_tag_ids=(),
        required_skill_ids=required, preferred_skill_ids=preferred, interest_tag_ids=interests,
    )
    assert match.score == expected_score


def test_alternate_weights_change_the_score():
    inputs = {
        "profile_skill_ids": {1, 3},
        "profile_tag_ids": {7},
        "required_skill_ids": {1, 2},
        "preferred_skill_ids": {3},
        "interest_tag_ids": {7},
    }
    assert calculate_match(**inputs).score == 70
    assert calculate_match(**inputs, weights=MatchWeights(30, 50, 20)).score == 85
    assert evaluate_eligibility(status="open", project_visible=True) == Eligibility(True, "open")


@pytest.mark.parametrize(
    ("status", "visible", "expected"),
    [
        ("open", True, Eligibility(True, "open")),
        ("closed", True, Eligibility(False, "closed")),
        ("open", False, Eligibility(False, "unavailable")),
        ("closed", False, Eligibility(False, "unavailable")),
    ],
)
def test_eligibility_uses_project_visibility_and_status(status, visible, expected):
    assert evaluate_eligibility(status=status, project_visible=visible) == expected


def test_weights_require_positive_integers():
    with pytest.raises(ValueError, match="positive integers"):
        MatchWeights(0, 80, 20)
