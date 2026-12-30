"""集成测试：明文残留拦截与告警指标（T039、quickstart V8、FR-024）。"""

import pytest
from httpx import AsyncClient
from sqlalchemy import text

from finrecagent.infra.db import transaction

pytestmark = pytest.mark.integration

VALID_ID = "11010519491231002X"
PLAIN_PHONE = "13800138000"


async def _audit_count_by_tool(tool_name: str) -> int:
    async with transaction() as conn:
        result = await conn.execute(
            text("SELECT count(*) FROM audit_record WHERE tool_name = :name"), {"name": tool_name}
        )
    return int(result.scalar_one())


async def _leak_counter_value(client: AsyncClient) -> str:
    """取 /metrics 中明文泄漏计数器的原始行，供断言使用。"""
    response = await client.get("/metrics")
    for line in response.text.splitlines():
        if line.startswith("audit_sensitive_leak_total"):
            return line
    return ""


@pytest.mark.parametrize(
    "payload_text",
    [f"客户证件 {VALID_ID}", f"联系电话 {PLAIN_PHONE}"],
)
async def test_plaintext_in_tool_result_is_rejected(
    client: AsyncClient, auth_headers: object, payload_text: str
) -> None:
    assert callable(auth_headers)
    headers = auth_headers("service")
    tool_name = f"leaky-{abs(hash(payload_text)) % 10_000}"
    response = await client.post(
        "/api/v1/audit/tool-calls",
        json={
            "toolName": tool_name,
            "paramsSummary": "查询客户资料",
            "paramsMasked": {"scope": "profile"},
            "resultSummary": "返回客户资料",
            "resultMasked": {"note": payload_text},
            "occurredAt": "2026-12-29T11:00:00+08:00",
        },
        headers=headers,
    )
    assert response.status_code == 422
    assert response.json()["code"] == "SENSITIVE_LEAK_DETECTED"
    assert await _audit_count_by_tool(tool_name) == 0


async def test_plaintext_in_summary_is_rejected(client: AsyncClient, auth_headers: object) -> None:
    assert callable(auth_headers)
    headers = auth_headers("service")
    response = await client.post(
        "/api/v1/audit/model-outputs",
        json={
            "modelName": "recommender-v1",
            "modelVendor": "vendor-a",
            "promptSummary": f"客户 {VALID_ID} 的持仓",
            "promptMasked": {"riskLevel": "R3"},
            "outputSummary": "建议调整久期",
            "outputMasked": {"items": 1},
            "occurredAt": "2026-12-29T11:05:00+08:00",
        },
        headers=headers,
    )
    assert response.status_code == 422
    assert response.json()["code"] == "SENSITIVE_LEAK_DETECTED"


async def test_leak_metric_is_exposed(client: AsyncClient, auth_headers: object) -> None:
    assert callable(auth_headers)
    headers = auth_headers("service")
    await client.post(
        "/api/v1/audit/tool-calls",
        json={
            "toolName": "metric-probe",
            "paramsSummary": "探测",
            "paramsMasked": {"k": "v"},
            "resultSummary": "含明文",
            "resultMasked": {"note": f"号码 {PLAIN_PHONE}"},
            "occurredAt": "2026-12-29T11:10:00+08:00",
        },
        headers=headers,
    )
    metrics = await client.get("/metrics")
    assert metrics.status_code == 200
    collector_line = await _leak_counter_value(client)
    assert collector_line.startswith("audit_sensitive_leak_total"), metrics.text[-200:]
    assert float(collector_line.split()[-1]) >= 1.0
