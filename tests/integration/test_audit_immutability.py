"""集成测试：审计表只追加不可篡改（T026、quickstart V6、SC-006）。"""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from finrecagent.infra.db import transaction

pytestmark = pytest.mark.integration


async def _insert_audit() -> int:
    async with transaction() as conn:
        result = await conn.execute(
            text(
                "INSERT INTO audit_record (record_type, actor_id, actor_role, correlation_id,"
                " summary, payload_masked, occurred_at) VALUES ('profile_queried', 'tester',"
                " 'auditor', :cid, '只追加测试', '{\"k\": \"v\"}'::jsonb, :ts) RETURNING id"
            ),
            {"cid": uuid4(), "ts": datetime.now(tz=UTC)},
        )
        return int(result.scalar_one())


async def test_update_on_audit_record_is_rejected() -> None:
    await _insert_audit()
    with pytest.raises(DBAPIError):
        async with transaction() as conn:
            await conn.execute(text("UPDATE audit_record SET summary = '被篡改'"))


async def test_delete_on_audit_record_is_rejected() -> None:
    await _insert_audit()
    with pytest.raises(DBAPIError):
        async with transaction() as conn:
            await conn.execute(text("DELETE FROM audit_record"))


async def test_truncate_on_audit_record_is_rejected() -> None:
    await _insert_audit()
    with pytest.raises(DBAPIError):
        async with transaction() as conn:
            await conn.execute(text("TRUNCATE audit_record"))


async def test_rows_remain_after_rejected_mutations() -> None:
    audit_id = await _insert_audit()
    for statement in (
        "UPDATE audit_record SET summary = 'x'",
        "DELETE FROM audit_record",
    ):
        with pytest.raises(DBAPIError):
            async with transaction() as conn:
                await conn.execute(text(statement))
    async with transaction() as conn:
        count = await conn.execute(
            text("SELECT count(*) FROM audit_record WHERE id = :id"), {"id": audit_id}
        )
    assert int(count.scalar_one()) == 1
