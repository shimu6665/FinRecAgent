"""契约测试：回放接口（T046）。"""

from uuid import uuid4

import pytest
from httpx import AsyncClient

pytestmark = [pytest.mark.integration, pytest.mark.contract]


async def test_replay_requires_single_condition(client: AsyncClient, auth_headers: object) -> None:
    assert callable(auth_headers)
    auditor = auth_headers("auditor")
    response = await client.get("/api/v1/audit/replay", headers=auditor)
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_ERROR"


async def test_replay_rejects_two_conditions(client: AsyncClient, auth_headers: object) -> None:
    assert callable(auth_headers)
    auditor = auth_headers("auditor")
    response = await client.get(
        "/api/v1/audit/replay",
        params={"customerId": str(uuid4()), "recommendationId": "REC-1"},
        headers=auditor,
    )
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_ERROR"


async def test_replay_requires_both_time_bounds(client: AsyncClient, auth_headers: object) -> None:
    assert callable(auth_headers)
    auditor = auth_headers("auditor")
    response = await client.get(
        "/api/v1/audit/replay", params={"from": "2026-12-01T00:00:00Z"}, headers=auditor
    )
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_TIME_RANGE"


async def test_replay_rejects_reversed_time_range(
    client: AsyncClient, auth_headers: object
) -> None:
    assert callable(auth_headers)
    auditor = auth_headers("auditor")
    response = await client.get(
        "/api/v1/audit/replay",
        params={"from": "2026-12-02T00:00:00Z", "to": "2026-12-01T00:00:00Z"},
        headers=auditor,
    )
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_TIME_RANGE"


async def test_replay_unknown_customer_returns_404(
    client: AsyncClient, auth_headers: object
) -> None:
    assert callable(auth_headers)
    auditor = auth_headers("auditor")
    response = await client.get(
        "/api/v1/audit/replay", params={"customerId": str(uuid4())}, headers=auditor
    )
    assert response.status_code == 404
    assert response.json()["code"] == "CUSTOMER_NOT_FOUND"


async def test_replay_requires_auditor_role(client: AsyncClient, auth_headers: object) -> None:
    assert callable(auth_headers)
    writer = auth_headers("profile_writer")
    response = await client.get(
        "/api/v1/audit/replay", params={"customerId": str(uuid4())}, headers=writer
    )
    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"


async def test_replay_response_shape(client: AsyncClient, auth_headers: object) -> None:
    assert callable(auth_headers)
    auditor = auth_headers("auditor")
    writer = auth_headers("profile_writer")
    admin = auth_headers("risk_admin")

    from tests.support.flows import (
        create_active_mapping,
        create_customer,
        customer_payload,
        random_id_card,
        random_phone,
    )

    questionnaire = f"Q-{uuid4().hex[:8]}"
    await create_active_mapping(client, admin, questionnaire)
    created = await create_customer(
        client,
        writer,
        customer_payload(
            id_card=random_id_card(), phone=random_phone(), questionnaire=questionnaire
        ),
    )

    response = await client.get(
        "/api/v1/audit/replay", params={"customerId": created["customerId"]}, headers=auditor
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["totalCount"] >= 1
    assert body["page"] == 1
    assert body["pageSize"] == 100
    assert body["timeRangeInterpretation"]["timezone"] == "Asia/Shanghai"
    assert "archiveRange" in body
    first = body["items"][0]
    assert {
        "auditId",
        "recordType",
        "actorId",
        "actorRole",
        "summary",
        "payloadMasked",
        "occurredAt",
        "sourceLayer",
    } <= set(first)
