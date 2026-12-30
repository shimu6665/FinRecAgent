"""集成测试：回放三类条件与分页一致性（T047、quickstart V9）。"""

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text

from finrecagent.infra.db import transaction
from tests.support.flows import (
    create_active_mapping,
    create_customer,
    customer_payload,
    random_id_card,
    random_phone,
)

pytestmark = pytest.mark.integration


async def _replay_query_count(customer_id: str) -> int:
    async with transaction() as conn:
        result = await conn.execute(
            text(
                "SELECT count(*) FROM audit_record WHERE record_type = 'replay_query'"
                " AND customer_id = :cid"
            ),
            {"cid": customer_id},
        )
    return int(result.scalar_one())


async def _prepare(client: AsyncClient, writer: dict, admin: dict) -> tuple[dict, str]:
    questionnaire = f"Q-{uuid4().hex[:8]}"
    await create_active_mapping(client, admin, questionnaire)
    created = await create_customer(
        client,
        writer,
        customer_payload(
            id_card=random_id_card(), phone=random_phone(), questionnaire=questionnaire
        ),
    )
    return created, questionnaire


async def test_recommendation_chain_is_ordered_and_closed(
    client: AsyncClient, auth_headers: object
) -> None:
    assert callable(auth_headers)
    writer = auth_headers("profile_writer")
    admin = auth_headers("risk_admin")
    service = auth_headers("service")
    reviewer = auth_headers("reviewer", subject="reviewer-02")
    auditor = auth_headers("auditor")

    created, _questionnaire = await _prepare(client, writer, admin)
    recommendation_id = f"REC-{uuid4().hex[:8]}"

    await client.post(
        "/api/v1/audit/tool-calls",
        json={
            "toolName": "product_quote",
            "paramsSummary": "查询候选产品",
            "paramsMasked": {"riskLevel": "R4"},
            "resultSummary": "返回 3 条",
            "resultMasked": {"count": 3},
            "occurredAt": "2026-12-29T09:00:00+08:00",
            "customerId": created["customerId"],
            "recommendationId": recommendation_id,
        },
        headers=service,
    )
    await client.post(
        "/api/v1/audit/model-outputs",
        json={
            "modelName": "recommender-v1",
            "modelVendor": "vendor-a",
            "promptSummary": "生成推荐说明",
            "promptMasked": {"riskLevel": "R4"},
            "outputSummary": "给出两只产品",
            "outputMasked": {"items": 2},
            "occurredAt": "2026-12-29T09:01:00+08:00",
            "customerId": created["customerId"],
            "recommendationId": recommendation_id,
        },
        headers=service,
    )
    await client.post(
        "/api/v1/audit/reviews",
        json={
            "recommendationId": recommendation_id,
            "conclusion": "approve",
            "comment": "适当性匹配",
            "reviewedAt": "2026-12-29T09:05:00+08:00",
            "customerId": created["customerId"],
        },
        headers=reviewer,
    )

    response = await client.get(
        "/api/v1/audit/replay", params={"recommendationId": recommendation_id}, headers=auditor
    )
    assert response.status_code == 200, response.text
    body = response.json()
    types = [item["recordType"] for item in body["items"]]
    assert types == ["tool_call", "model_output", "manual_review"]
    assert body["totalCount"] == 3
    assert all(item["sourceLayer"] == "online" for item in body["items"])
    occurred = [item["occurredAt"] for item in body["items"]]
    assert occurred == sorted(occurred)


async def test_customer_replay_pagination_is_consistent(
    client: AsyncClient, auth_headers: object
) -> None:
    assert callable(auth_headers)
    writer = auth_headers("profile_writer")
    admin = auth_headers("risk_admin")
    auditor = auth_headers("auditor")
    created, _questionnaire = await _prepare(client, writer, admin)
    customer_id = created["customerId"]

    for _ in range(3):
        await client.get(f"/api/v1/customers/{customer_id}/profile", headers=writer)

    full = await client.get(
        "/api/v1/audit/replay",
        params={"customerId": customer_id, "pageSize": 500},
        headers=auditor,
    )
    assert full.status_code == 200
    total = full.json()["totalCount"]

    collected: list[int] = []
    page = 1
    while len(collected) < total:
        chunk = await client.get(
            "/api/v1/audit/replay",
            params={"customerId": customer_id, "page": page, "pageSize": 2},
            headers=auditor,
        )
        assert chunk.status_code == 200
        items = chunk.json()["items"]
        if not items:
            break
        collected.extend(int(item["auditId"]) for item in items)
        page += 1

    assert len(collected) == total
    assert collected == sorted(collected)
    assert len(set(collected)) == total


async def test_replay_query_itself_is_audited(client: AsyncClient, auth_headers: object) -> None:
    assert callable(auth_headers)
    writer = auth_headers("profile_writer")
    admin = auth_headers("risk_admin")
    auditor = auth_headers("auditor")
    created, _questionnaire = await _prepare(client, writer, admin)
    customer_id = created["customerId"]

    before = await _replay_query_count(customer_id)
    await client.get("/api/v1/audit/replay", params={"customerId": customer_id}, headers=auditor)
    after = await _replay_query_count(customer_id)
    assert after == before + 1
