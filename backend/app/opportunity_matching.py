"""Deterministic matching for opportunities the employee can see."""

from collections.abc import Collection
from dataclasses import dataclass
from fractions import Fraction
from typing import Literal


@dataclass(frozen=True)
class MatchWeights:
    required: int = 60
    preferred: int = 20
    interests: int = 20

    def __post_init__(self) -> None:
        weights = (self.required, self.preferred, self.interests)
        if any(type(weight) is not int or weight <= 0 for weight in weights):
            raise ValueError("Match weights must be positive integers")


@dataclass(frozen=True)
class MatchComponent:
    matched_ids: tuple[int, ...]
    missing_ids: tuple[int, ...]
    earned_points: Fraction
    available_points: Fraction


@dataclass(frozen=True)
class OpportunityMatch:
    score: int | None
    required_skills: MatchComponent
    preferred_skills: MatchComponent
    interests: MatchComponent


@dataclass(frozen=True)
class Eligibility:
    eligible: bool
    reason: Literal["open", "closed", "unavailable"]


def _component(
    criteria: set[int], profile: set[int], weight: int, active_weight: int,
) -> MatchComponent:
    if not criteria:
        return MatchComponent((), (), Fraction(0), Fraction(0))

    matched = tuple(sorted(criteria & profile))
    missing = tuple(sorted(criteria - profile))
    available = Fraction(100 * weight, active_weight)
    earned = available * Fraction(len(matched), len(criteria))
    return MatchComponent(matched, missing, earned, available)


def calculate_match(
    *,
    profile_skill_ids: Collection[int],
    profile_tag_ids: Collection[int],
    required_skill_ids: Collection[int],
    preferred_skill_ids: Collection[int],
    interest_tag_ids: Collection[int],
    weights: MatchWeights = MatchWeights(),
) -> OpportunityMatch:
    skills = set(profile_skill_ids)
    tags = set(profile_tag_ids)
    required = set(required_skill_ids)
    preferred = set(preferred_skill_ids)
    interests = set(interest_tag_ids)
    categories = (
        (required, weights.required),
        (preferred, weights.preferred),
        (interests, weights.interests),
    )
    active_weight = sum(weight for criteria, weight in categories if criteria)
    required_match = _component(required, skills, weights.required, active_weight)
    preferred_match = _component(preferred, skills, weights.preferred, active_weight)
    interest_match = _component(interests, tags, weights.interests, active_weight)
    total = required_match.earned_points + preferred_match.earned_points + interest_match.earned_points

    # Round the total once, with exact half points rounded up.
    score = int(total + Fraction(1, 2)) if active_weight else None
    return OpportunityMatch(score, required_match, preferred_match, interest_match)


def evaluate_eligibility(
    *, status: Literal["open", "closed"], project_visible: bool,
) -> Eligibility:
    if not project_visible:
        return Eligibility(False, "unavailable")
    return Eligibility(status == "open", status)
