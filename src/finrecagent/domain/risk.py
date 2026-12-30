"""风险等级规则：得分→等级、等级→允许集合（FR-006、FR-013）。

允许集合的推导只在本模块实现一处，禁止在其他地方重复实现（AGENT.md 第 10 条）。
"""

from decimal import Decimal
from typing import Any

from finrecagent.core.errors import ValidationFailed

RISK_LEVELS = ("R1", "R2", "R3", "R4", "R5")


def allowed_levels(level: str) -> list[str]:
    """返回该风险等级允许的产品风险等级集合，如 R3 → [R1, R2, R3]。"""
    if level not in RISK_LEVELS:
        raise ValidationFailed(
            "风险等级不合法", fields=[{"field": "riskLevel", "reason": "须为 R1–R5"}]
        )
    index = RISK_LEVELS.index(level)
    return list(RISK_LEVELS[: index + 1])


def parse_bands(raw: Any) -> list[tuple[Decimal, Decimal, str]]:
    """把映射表 bands 解析并校验为 (下限, 上限, 等级) 列表。"""
    if not isinstance(raw, list) or not raw:
        raise ValidationFailed(
            "映射表 bands 不合法", fields=[{"field": "bands", "reason": "不得为空"}]
        )
    parsed: list[tuple[Decimal, Decimal, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValidationFailed("映射表 bands 条目必须为对象")
        try:
            low = Decimal(str(item["min"]))
            high = Decimal(str(item["max"]))
            level = str(item["level"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValidationFailed("映射表 bands 条目缺少 min/max/level") from exc
        if level not in RISK_LEVELS:
            raise ValidationFailed(
                "映射表等级取值不合法", fields=[{"field": "level", "reason": level}]
            )
        if low > high:
            raise ValidationFailed(
                "映射表区间下限大于上限", fields=[{"field": "min", "reason": str(low)}]
            )
        parsed.append((low, high, level))
    parsed.sort(key=lambda row: row[0])
    return parsed


def validate_bands(raw: Any, max_score: Decimal) -> list[tuple[Decimal, Decimal, str]]:
    """校验 bands 覆盖 [0, max_score] 且区间连续、互不重叠。"""
    bands = parse_bands(raw)
    cursor = Decimal("0")
    for low, high, _ in bands:
        if low != cursor:
            raise ValidationFailed(
                "映射表区间必须从 0 开始且连续无缺口",
                fields=[{"field": "bands", "reason": f"期望下限 {cursor}，实际 {low}"}],
            )
        cursor = high + Decimal("0.01")
    if bands[-1][1] != max_score:
        raise ValidationFailed(
            "映射表未覆盖问卷满分",
            fields=[{"field": "bands", "reason": f"最后一档上限须等于满分 {max_score}"}],
        )
    return bands


def level_for_score(score: Decimal, bands: list[tuple[Decimal, Decimal, str]]) -> str:
    """按生效映射计算等级；得分越界即拒绝（FR-010）。"""
    for low, high, level in bands:
        if low <= score <= high:
            return level
    raise ValidationFailed(
        "问卷得分超出该问卷版本的有效区间",
        fields=[{"field": "assessment.score", "reason": f"得分 {score} 不在生效映射区间内"}],
    )
