"""集成测试：归档后跨层回放（T048、quickstart V10、FR-038）。"""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text

from finrecagent.infra.db import transaction
from finrecagent.infra.schema import archive_month
from tests.support.flows import (
    create_active_mapping,
    create_customer,
    customer_payload,
    random_id_card,
    random_phone,
)

pytestmark = pytest.mark.integration


def _next_month() -> tuple[str, datetime]:
    now = datetime.now(tz=UTC)
    year, month = (now.year + 1, 1) if now.month == 12 else (now.year, now.month + 1)
    return f"{year:04d}_{month:02d}", datetime(year, month, 15, 3, 0, tzinfo=UTC)


async def _insert_audit(*, customer_id: str, occurred_at: datetime) -> None:
    async with transaction() as conn:
        await conn.execute(
            text(
                "INSERT INTO audit_record (record_type, actor_id, actor_role, customer_id,"
                " correlation_id, summary, payload_masked, occurred_at) VALUES ('profile_queried',"
                " 'archive-tester', 'auditor', :cid, :corr, '归档前写入', '{\"k\": 1}'::jsonb, :ts)"
            ),
            {"cid": customer_id, "corr": uuid4(), "ts": occurred_at},
        )


async def test_archive_layer_is_replayable(client: AsyncClient, auth_headers: object) -> None:
    assert callable(auth_headers)
    writer = auth_headers("profile_writer")
    admin = auth_headers("risk_admin")
    auditor = auth_headers("auditor")

    questionnaire = f"Q-{uuid4().hex[:8]}"
    await create_active_mapping(client, admin, questionnaire)
    created = await create_customer(
        client,
        writer,
        customer_payload(
            id_card=random_id_card(), phone=random_phone(), questionnaire=questionnaire
        ),
    )
    customer_id = created["customerId"]

    month, occurred_at = _next_month()
    await _insert_audit(customer_id=customer_id, occurred_at=occurred_at)

    async with transaction() as conn:
        await conn.run_sync(lambda sync_conn: archive_month(sync_conn, month))

    response = await client.get(
        "/api/v1/audit/replay", params={"customerId": customer_id}, headers=auditor
    )
    assert response.status_code == 200, response.text
    body = response.json()

    layers = {item["sourceLayer"] for item in body["items"]}
    assert "archive" in layers
    assert "online" in layers
    assert body["archiveRange"]["from"] is not None
    assert body["archiveRange"]["to"] is not None

    archive_items = [item for item in body["items"] if item["sourceLayer"] == "archive"]
    assert len(archive_items) == 1
    assert archive_items[0]["summary"] == "归档前写入"

    from sqlalchemy.exc import DBAPIError

    with pytest.raises(DBAPIError):
        async with transaction() as conn:
            await conn.execute(
                text("UPDATE audit_record_archive SET summary = 'x' WHERE summary = '归档前写入'")
            )
