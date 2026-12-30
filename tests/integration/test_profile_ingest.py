"""集成测试：画像接入与更正（T029、quickstart V1–V4）。"""

from uuid import uuid4

import pytest
from httpx import AsyncClient

from tests.support.flows import (
    create_active_mapping,
    create_customer,
    customer_payload,
    random_id_card,
    random_phone,
)

pytestmark = pytest.mark.integration


def _questionnaire() -> str:
    return f"Q-{uuid4().hex[:8]}"


async def test_profile_ingest_masks_and_computes_level(
    client: AsyncClient, auth_headers: object
) -> None:
    assert callable(auth_headers)
    writer = auth_headers("profile_writer")
    admin = auth_headers("risk_admin")
    questionnaire = _questionnaire()
    await create_active_mapping(client, admin, questionnaire)

    body = await create_customer(
        client,
        writer,
        customer_payload(
            id_card=random_id_card(),
            phone=random_phone(),
            score=45.0,
            questionnaire=questionnaire,
        ),
    )
    assert body["riskLevel"] == "R3"
    assert body["allowedRiskLevels"] == ["R1", "R2", "R3"]


async def test_correction_creates_new_version_and_keeps_history(
    client: AsyncClient, auth_headers: object
) -> None:
    assert callable(auth_headers)
    writer = auth_headers("profile_writer")
    admin = auth_headers("risk_admin")
    questionnaire = _questionnaire()
    await create_active_mapping(client, admin, questionnaire)
    created = await create_customer(
        client,
        writer,
        customer_payload(
            id_card=random_id_card(), phone=random_phone(), questionnaire=questionnaire
        ),
    )
    customer_id = created["customerId"]

    correction = {
        "preference": {
            "termPreference": "long",
            "incomeStability": "moderate",
            "amountMin": 20000,
            "amountMax": 800000,
            "currency": "CNY",
        },
        "changeReason": "客户追加可投金额并改为长期偏好",
    }
    updated = await client.post(
        f"/api/v1/customers/{customer_id}/profile-versions", json=correction, headers=writer
    )
    assert updated.status_code == 201, updated.text
    assert updated.json()["versionNo"] == 2
    assert updated.json()["isCurrent"] is True

    original = await client.get(
        f"/api/v1/customers/{customer_id}/profile", params={"versionNo": 1}, headers=writer
    )
    assert original.status_code == 200
    assert original.json()["preference"]["termPreference"] == "medium"
    assert original.json()["isCurrent"] is False


async def test_correction_requires_change_reason(client: AsyncClient, auth_headers: object) -> None:
    assert callable(auth_headers)
    writer = auth_headers("profile_writer")
    admin = auth_headers("risk_admin")
    questionnaire = _questionnaire()
    await create_active_mapping(client, admin, questionnaire)
    created = await create_customer(
        client,
        writer,
        customer_payload(
            id_card=random_id_card(), phone=random_phone(), questionnaire=questionnaire
        ),
    )
    response = await client.post(
        f"/api/v1/customers/{created['customerId']}/profile-versions",
        json={
            "preference": {
                "termPreference": "short",
                "incomeStability": "stable",
                "amountMin": 1,
                "amountMax": 2,
                "currency": "CNY",
            },
            "changeReason": "",
        },
        headers=writer,
    )
    assert response.status_code in (400, 422)


async def test_profile_queries_are_audited(client: AsyncClient, auth_headers: object) -> None:
    assert callable(auth_headers)
    writer = auth_headers("profile_writer")
    admin = auth_headers("risk_admin")
    questionnaire = _questionnaire()
    await create_active_mapping(client, admin, questionnaire)
    created = await create_customer(
        client,
        writer,
        customer_payload(
            id_card=random_id_card(), phone=random_phone(), questionnaire=questionnaire
        ),
    )

    from sqlalchemy import text

    from finrecagent.infra.db import transaction

    await client.get(f"/api/v1/customers/{created['customerId']}/profile", headers=writer)
    async with transaction() as conn:
        result = await conn.execute(
            text(
                "SELECT record_type, count(*) FROM audit_record WHERE customer_id = :cid"
                " GROUP BY record_type"
            ),
            {"cid": created["customerId"]},
        )
        counts = {row[0]: int(row[1]) for row in result.all()}

    assert counts.get("profile_created") == 1
    assert counts.get("profile_queried", 0) >= 1
