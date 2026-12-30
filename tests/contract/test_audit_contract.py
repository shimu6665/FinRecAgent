"""契约测试：审计登记接口（T037）。"""

from uuid import uuid4

import pytest
from httpx import AsyncClient

pytestmark = [pytest.mark.integration, pytest.mark.contract]

VALID_ID = "11010519491231002X"


def _tool_call(tool: str = "product_quote") -> dict[str, object]:
    return {
        "toolName": tool,
        "paramsSummary": "查询产品报价，客户 R3",
        "paramsMasked": {"customerId": str(uuid4()), "riskLevel": "R3"},
        "resultSummary": "返回 3 条候选",
        "resultMasked": {"count": 3},
        "occurredAt": "2026-12-29T10:00:00+08:00",
        "recommendationId": f"REC-{uuid4().hex[:8]}",
    }


def _model_output() -> dict[str, object]:
    return {
        "modelName": "recommender-v1",
        "modelVendor": "vendor-a",
        "promptSummary": "为 R3 客户生成推荐说明",
        "promptMasked": {"riskLevel": "R3"},
        "outputSummary": "推荐两只货币基金",
        "outputMasked": {"items": 2},
        "promptTokens": 120,
        "completionTokens": 80,
        "occurredAt": "2026-12-29T10:01:00+08:00",
    }


@pytest.mark.parametrize(
    "path,payload_builder",
    [("/api/v1/audit/tool-calls", _tool_call), ("/api/v1/audit/model-outputs", _model_output)],
)
async def test_service_role_can_register_audit(
    client: AsyncClient, auth_headers: object, path: str, payload_builder: object
) -> None:
    assert callable(auth_headers) and callable(payload_builder)
    headers = auth_headers("service")
    response = await client.post(path, json=payload_builder(), headers=headers)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["auditId"] > 0
    assert body["correlationId"]


async def test_reviewer_can_register_review(client: AsyncClient, auth_headers: object) -> None:
    assert callable(auth_headers)
    headers = auth_headers("reviewer", subject="reviewer-01")
    response = await client.post(
        "/api/v1/audit/reviews",
        json={
            "recommendationId": f"REC-{uuid4().hex[:8]}",
            "conclusion": "reject",
            "comment": "客户风险等级与产品不匹配",
            "reviewedAt": "2026-12-29T10:05:00+08:00",
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    assert response.json()["auditId"] > 0


async def test_review_requires_reviewer_role(client: AsyncClient, auth_headers: object) -> None:
    assert callable(auth_headers)
    headers = auth_headers("auditor")
    response = await client.post(
        "/api/v1/audit/reviews",
        json={
            "recommendationId": f"REC-{uuid4().hex[:8]}",
            "conclusion": "approve",
            "reviewedAt": "2026-12-29T10:06:00+08:00",
        },
        headers=headers,
    )
    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"


async def test_review_rejects_unknown_conclusion(client: AsyncClient, auth_headers: object) -> None:
    assert callable(auth_headers)
    headers = auth_headers("reviewer")
    response = await client.post(
        "/api/v1/audit/reviews",
        json={
            "recommendationId": "REC-1",
            "conclusion": "maybe",
            "reviewedAt": "2026-12-29T10:07:00+08:00",
        },
        headers=headers,
    )
    assert response.status_code == 422


async def test_tool_call_rejects_plain_sensitive_text(
    client: AsyncClient, auth_headers: object
) -> None:
    assert callable(auth_headers)
    headers = auth_headers("service")
    payload = _tool_call(tool="leaky_tool")
    payload["resultMasked"] = {"note": f"客户证件 {VALID_ID}"}
    response = await client.post("/api/v1/audit/tool-calls", json=payload, headers=headers)
    assert response.status_code == 422
    assert response.json()["code"] == "SENSITIVE_LEAK_DETECTED"
