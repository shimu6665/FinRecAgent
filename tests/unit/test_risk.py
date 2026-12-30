"""单元测试：风险等级规则与映射校验（T036）。"""

from decimal import Decimal

import pytest

from finrecagent.core.errors import ValidationFailed
from finrecagent.domain.risk import allowed_levels, level_for_score, validate_bands

BANDS = [
    {"min": 0, "max": 20, "level": "R1"},
    {"min": 20.01, "max": 40, "level": "R2"},
    {"min": 40.01, "max": 60, "level": "R3"},
    {"min": 60.01, "max": 80, "level": "R4"},
    {"min": 80.01, "max": 100, "level": "R5"},
]


@pytest.mark.parametrize(
    ("level", "expected"),
    [
        ("R1", ["R1"]),
        ("R3", ["R1", "R2", "R3"]),
        ("R5", ["R1", "R2", "R3", "R4", "R5"]),
    ],
)
def test_allowed_levels_are_prefix_sets(level: str, expected: list[str]) -> None:
    assert allowed_levels(level) == expected


def test_allowed_levels_rejects_unknown_level() -> None:
    with pytest.raises(ValidationFailed):
        allowed_levels("R9")


def test_score_at_boundaries_maps_to_expected_level() -> None:
    bands = validate_bands(BANDS, Decimal("100"))
    assert level_for_score(Decimal("0"), bands) == "R1"
    assert level_for_score(Decimal("20"), bands) == "R1"
    assert level_for_score(Decimal("20.01"), bands) == "R2"
    assert level_for_score(Decimal("100"), bands) == "R5"


def test_score_out_of_range_is_rejected() -> None:
    bands = validate_bands(BANDS, Decimal("100"))
    with pytest.raises(ValidationFailed):
        level_for_score(Decimal("100.5"), bands)


def test_bands_with_gap_are_rejected() -> None:
    broken = [{"min": 0, "max": 20, "level": "R1"}, {"min": 30, "max": 100, "level": "R5"}]
    with pytest.raises(ValidationFailed):
        validate_bands(broken, Decimal("100"))


def test_bands_not_covering_max_score_are_rejected() -> None:
    short = [{"min": 0, "max": 80, "level": "R1"}]
    with pytest.raises(ValidationFailed):
        validate_bands(short, Decimal("100"))


def test_bands_with_overlap_are_rejected() -> None:
    overlapping = [
        {"min": 0, "max": 50, "level": "R1"},
        {"min": 40, "max": 100, "level": "R2"},
    ]
    with pytest.raises(ValidationFailed):
        validate_bands(overlapping, Decimal("100"))
