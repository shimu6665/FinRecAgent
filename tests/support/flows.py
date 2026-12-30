"""测试流程助手：创建映射、建档等常用调用，避免各用例重复拼装请求。"""

import random
from typing import Any

from httpx import AsyncClient

BANDS: list[dict[str, Any]] = [
    {"min": 0, "max": 20, "level": "R1"},
    {"min": 20.01, "max": 40, "level": "R2"},
    {"min": 40.01, "max": 60, "level": "R3"},
    {"min": 60.01, "max": 80, "level": "R4"},
    {"min": 80.01, "max": 100, "level": "R5"},
]

_ID_WEIGHTS = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
_ID_CODES = "10X98765432"


def random_id_card() -> str:
    """生成校验位正确的 18 位证件号，避免用例之间互相判重。"""
    body = "".join(str(random.randint(0, 9)) for _ in range(17))
    total = sum(int(body[i]) * _ID_WEIGHTS[i] for i in range(17))
    return body + _ID_CODES[total % 11]


def random_phone() -> str:
    """生成合法的 11 位手机号。"""
    return "1" + str(random.randint(3, 9)) + "".join(str(random.randint(0, 9)) for _ in range(9))


def customer_payload(
    *, id_card: str, phone: str, score: float = 72.0, questionnaire: str, reason: str | None = None
) -> dict[str, Any]:
    """构造建档请求体。"""
    return {
        "basicInfo": {"name": "张三", "idCardNumber": id_card, "phoneNumber": phone},
        "assessment": {
            "score": score,
            "assessedAt": "2026-12-01T10:00:00+08:00",
            "questionnaireVersion": questionnaire,
        },
        "preference": {
            "termPreference": "medium",
            "incomeStability": "stable",
            "amountMin": 10000,
            "amountMax": 500000,
            "currency": "CNY",
        },
    }


async def create_active_mapping(
    client: AsyncClient, headers: dict[str, str], questionnaire: str, version_no: int | None = None
) -> dict[str, Any]:
    """创建并激活一个映射版本，返回其响应体。"""
    created = await client.post(
        "/api/v1/risk-mappings",
        json={
            "versionNo": version_no if version_no is not None else random.randint(1, 10_000_000),
            "questionnaireVersion": questionnaire,
            "questionnaireMaxScore": 100,
            "bands": BANDS,
            "effectiveFrom": "2026-01-01T00:00:00+08:00",
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    mapping_id = created.json()["id"]
    activated = await client.post(f"/api/v1/risk-mappings/{mapping_id}/activate", headers=headers)
    assert activated.status_code == 200, activated.text
    return dict(activated.json())


async def create_customer(
    client: AsyncClient, headers: dict[str, str], payload: dict[str, Any]
) -> dict[str, Any]:
    """建档并返回响应体（失败时抛出断言信息）。"""
    response = await client.post("/api/v1/customers", json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return dict(response.json())
