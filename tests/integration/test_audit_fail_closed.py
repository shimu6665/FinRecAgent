"""集成测试：审计写入失败时读写双路径整体失败（T038、quickstart V7、SC-007）。"""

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

_SIMULATE_FN = """
CREATE OR REPLACE FUNCTION simulate_audit_failure() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '模拟审计通道不可用';
END;
$$;
"""


async def _install_failure() -> None:
    async with transaction() as conn:
        await conn.execute(text(_SIMULATE_FN))
        await conn.execute(
            text(
                "CREATE TRIGGER trg_simulate_audit_failure BEFORE INSERT ON audit_record "
                "FOR EACH ROW EXECUTE FUNCTION simulate_audit_failure()"
            )
        )


async def _remove_failure() -> None:
    async with transaction() as conn:
        await conn.execute(
            text("DROP TRIGGER IF EXISTS trg_simulate_audit_failure ON audit_record")
        )


async def _customer_count() -> int:
    async with transaction() as conn:
        result = await conn.execute(text("SELECT count(*) FROM customer"))
    return int(result.scalar_one())


async def _prepare(
    client: AsyncClient, writer: dict[str, str], admin: dict[str, str]
) -> tuple[dict[str, object], str]:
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


async def test_write_fails_closed_when_audit_unavailable(
    client: AsyncClient, auth_headers: object
) -> None:
    assert callable(auth_headers)
    writer = auth_headers("profile_writer")
    admin = auth_headers("risk_admin")
    _created, questionnaire = await _prepare(client, writer, admin)

    before = await _customer_count()
    await _install_failure()
    try:
        response = await client.post(
            "/api/v1/customers",
            json=customer_payload(
                id_card=random_id_card(),
                phone=random_phone(),
                questionnaire=questionnaire,
            ),
            headers=writer,
        )
    finally:
        await _remove_failure()

    assert response.status_code == 503
    assert response.json()["code"] == "AUDIT_UNAVAILABLE"
    assert await _customer_count() == before


async def test_read_fails_closed_when_audit_unavailable(
    client: AsyncClient, auth_headers: object
) -> None:
    assert callable(auth_headers)
    writer = auth_headers("profile_writer")
    admin = auth_headers("risk_admin")
    created, _questionnaire = await _prepare(client, writer, admin)

    await _install_failure()
    try:
        response = await client.get(
            f"/api/v1/customers/{created['customerId']}/profile", headers=writer
        )
    finally:
        await _remove_failure()

    assert response.status_code == 503
    assert response.json()["code"] == "AUDIT_UNAVAILABLE"


async def test_recovers_after_audit_restored(client: AsyncClient, auth_headers: object) -> None:
    assert callable(auth_headers)
    writer = auth_headers("profile_writer")
    admin = auth_headers("risk_admin")
    created, _questionnaire = await _prepare(client, writer, admin)

    response = await client.get(
        f"/api/v1/customers/{created['customerId']}/profile", headers=writer
    )
    assert response.status_code == 200
