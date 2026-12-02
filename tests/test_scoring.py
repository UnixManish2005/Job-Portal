"""Scoring rubric, validation, totals and readiness boundaries."""

from __future__ import annotations

import pytest

from src.scoring import (
    RUBRIC,
    RUBRIC_BY_KEY,
    ScoreValidationError,
    band_for_score,
    band_ranges,
    calculate_total,
    readiness_category,
    rubric_total,
    summarise_scores,
    validate_score,
    validate_scores,
)

FULL = {c.key: c.max_score for c in RUBRIC}
ZERO = {c.key: 0 for c in RUBRIC}


def test_rubric_matches_specification():
    expected = {
        "resume_quality": 15, "self_introduction": 10, "communication": 15, "behavioural": 20,
        "situational": 15, "professionalism": 10, "career_clarity": 10, "etiquette": 5,
    }
    assert {c.key: c.max_score for c in RUBRIC} == expected
    assert rubric_total() == 100


def test_every_criterion_has_guidance():
    for c in RUBRIC:
        assert c.description and len(c.look_for) >= 3
        assert set(c.band_descriptors) == {"strong", "proficient", "developing", "foundational"}


@pytest.mark.parametrize("total, code", [
    (100, "A"), (85, "A"), (84, "B"), (70, "B"), (69, "C"), (55, "C"), (54, "D"), (0, "D"),
    (84.9, "B"), (54.5, "D"),
])
def test_readiness_boundaries(total, code):
    assert readiness_category(total).code == code


@pytest.mark.parametrize("bad", [-1, 101, None, True])
def test_readiness_rejects_invalid_totals(bad):
    with pytest.raises(ScoreValidationError):
        readiness_category(bad)


def test_total_of_full_and_zero_scores():
    assert calculate_total(FULL) == 100
    assert calculate_total(ZERO) == 0


def test_total_is_sum_of_scores():
    scores = {"resume_quality": 12, "self_introduction": 8, "communication": 12, "behavioural": 16,
              "situational": 12, "professionalism": 8, "career_clarity": 8, "etiquette": 4}
    summary = summarise_scores(scores)
    assert summary.total == 80
    assert summary.category.code == "B"
    assert summary.percentages["behavioural"] == pytest.approx(0.8)


@pytest.mark.parametrize("key", [c.key for c in RUBRIC])
def test_each_criterion_upper_and_lower_bounds(key):
    maximum = RUBRIC_BY_KEY[key].max_score
    assert validate_score(key, 0) == 0
    assert validate_score(key, maximum) == maximum
    with pytest.raises(ScoreValidationError):
        validate_score(key, maximum + 1)
    with pytest.raises(ScoreValidationError):
        validate_score(key, -1)


@pytest.mark.parametrize("value", [3.5, "abc", None, True, [], "2.5"])
def test_non_integer_scores_rejected(value):
    with pytest.raises(ScoreValidationError):
        validate_score("etiquette", value)


def test_integer_like_values_are_accepted():
    assert validate_score("etiquette", 4.0) == 4
    assert validate_score("etiquette", " 3 ") == 3


def test_missing_and_unknown_criteria():
    partial = dict(FULL)
    partial.pop("etiquette")
    with pytest.raises(ScoreValidationError, match="Interview etiquette"):
        validate_scores(partial)
    with pytest.raises(ScoreValidationError, match="Unknown"):
        validate_scores(FULL | {"python_skill": 10})


def test_technical_criteria_are_not_part_of_rubric():
    names = " ".join(c.name.lower() for c in RUBRIC)
    for technical in ("python", "sql", "coding", "aptitude", "machine learning"):
        assert technical not in names


def test_band_ranges_cover_every_point_without_gaps():
    for c in RUBRIC:
        ranges = band_ranges(c.max_score)
        covered = sorted(p for low, high in ranges.values() for p in range(low, high + 1))
        assert covered == list(range(0, c.max_score + 1))


def test_band_ranges_for_fifteen_points():
    assert band_ranges(15) == {"strong": (13, 15), "proficient": (11, 12), "developing": (9, 10), "foundational": (0, 8)}
    assert band_for_score(13, 15) == "strong"
    assert band_for_score(8, 15) == "foundational"
