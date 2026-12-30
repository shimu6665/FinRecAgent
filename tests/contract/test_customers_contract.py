"""契约测试：客户画像接口的请求/响应与错误码（T028）。"""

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

pytestmark = [pytest.mark.integration, pytest.mark.contract]

INVALID_CHECKSUM_ID = "110105194912310021"


def _questionnaire() -> str:
    return f"Q-{uuid4().hex[:8]}"


async def test_create_customer_returns_masked_profile(
    client: AsyncClient, auth_headers: object
) -> None:
    assert callable(auth_headers)
    writer = auth_headers("profile_writer")
    admin = auth_headers("risk_admin")
    questionnaire = _questionnaire()
    await create_active_mapping(client, admin, questionnaire)

    id_card = random_id_card()
    phone = random_phone()
    body = await create_customer(
        client,
        writer,
        customer_payload(id_card=id_card, phone=phone, questionnaire=questionnaire),
    )

    assert body["idCardMasked"].startswith("*" * 14)
    assert body["idCardMasked"].endswith(id_card[-4:])
    assert body["phoneMasked"] == "*" * 7 + phone[-4:]
    assert body["riskLevel"] == "R4"
    assert body["allowedRiskLevels"] == ["R1", "R2", "R3", "R4"]
    assert body["versionNo"] == 1
    assert body["isCurrent"] is True
    assert body["assessment"]["questionnaireVersion"] == questionnaire


async def test_create_customer_rejects_explicit_risk_level(
    client: AsyncClient, auth_headers: object
) -> None:
    assert callable(auth_headers)
    writer = auth_headers("profile_writer")
    admin = auth_headers("risk_admin")
    questionnaire = _questionnaire()
    await create_active_mapping(client, admin, questionnaire)

    payload = customer_payload(
        id_card=random_id_card(), phone=random_phone(), questionnaire=questionnaire
    )
    payload["riskLevel"] = "R1"
    response = await client.post("/api/v1/customers", json=payload, headers=writer)
    assert response.status_code == 422
    assert response.json()["code"] == "RISK_LEVEL_NOT_ACCEPTED"


async def test_create_customer_rejects_bad_id_card(
    client: AsyncClient, auth_headers: object
) -> None:
    assert callable(auth_headers)
    writer = auth_headers("profile_writer")
    response = await client.post(
        "/api/v1/customers",
        json=customer_payload(
            id_card=INVALID_CHECKSUM_ID, phone=random_phone(), questionnaire=_questionnaire()
        ),
        headers=writer,
    )
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert response.json()["fields"]


async def test_create_customer_requires_mapping(client: AsyncClient, auth_headers: object) -> None:
    assert callable(auth_headers)
    writer = auth_headers("profile_writer")
    response = await client.post(
        "/api/v1/customers",
        json=customer_payload(
            id_card=random_id_card(), phone=random_phone(), questionnaire=_questionnaire()
        ),
        headers=writer,
    )
    assert response.status_code == 400
    assert response.json()["code"] == "RISK_MAPPING_MISSING"


async def test_duplicate_customer_is_rejected(client: AsyncClient, auth_headers: object) -> None:
    assert callable(auth_headers)
    writer = auth_headers("profile_writer")
    admin = auth_headers("risk_admin")
    questionnaire = _questionnaire()
    await create_active_mapping(client, admin, questionnaire)
    payload = customer_payload(
        id_card=random_id_card(), phone=random_phone(), questionnaire=questionnaire
    )

    await create_customer(client, writer, payload)
    duplicated = await client.post("/api/v1/customers", json=payload, headers=writer)
    assert duplicated.status_code == 409
    assert duplicated.json()["code"] == "DUPLICATE_CUSTOMER"


async def test_missing_token_is_forbidden(client: AsyncClient) -> None:
    response = await client.post("/api/v1/customers", json={})
    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"


async def test_missing_scope_is_forbidden(client: AsyncClient, auth_headers: object) -> None:
    assert callable(auth_headers)
    reviewer = auth_headers("reviewer")
    response = await client.post(
        "/api/v1/customers",
        json=customer_payload(
            id_card=random_id_card(), phone=random_phone(), questionnaire=_questionnaire()
        ),
        headers=reviewer,
    )
    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"


async def test_get_profile_and_history(client: AsyncClient, auth_headers: object) -> None:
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

    fetched = await client.get(f"/api/v1/customers/{customer_id}/profile", headers=writer)
    assert fetched.status_code == 200
    assert fetched.json()["allowedRiskLevels"] == ["R1", "R2", "R3", "R4"]

    history = await client.get(
        f"/api/v1/customers/{customer_id}/profile-versions/history", headers=writer
    )
    assert history.status_code == 200
    assert len(history.json()["items"]) == 1


async def test_get_profile_unknown_customer(client: AsyncClient, auth_headers: object) -> None:
    assert callable(auth_headers)
    writer = auth_headers("profile_writer")
    response = await client.get(f"/api/v1/customers/{uuid4()}/profile", headers=writer)
    assert response.status_code == 404
    assert response.json()["code"] == "CUSTOMER_NOT_FOUND"
