"""单元测试：摘要截断、记录完整性校验与明文守卫（T045）。"""

from datetime import UTC, datetime
from typing import cast
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncConnection

from finrecagent.core.errors import SensitiveLeakDetected, ValidationFailed
from finrecagent.core.masking import mask_and_guard, truncate_summary
from finrecagent.infra.audit_repo import AuditEntry, append_audit

VALID_ID = "11010519491231002X"


def _entry(**overrides: object) -> AuditEntry:
    base: dict[str, object] = {
        "record_type": "tool_call",
        "actor_id": "tester",
        "actor_role": "service",
        "correlation_id": uuid4(),
        "summary": "工具调用摘要",
        "payload_masked": {"toolName": "quote"},
        "occurred_at": datetime.now(tz=UTC),
    }
    base.update(overrides)
    return AuditEntry(**base)  # type: ignore[arg-type]


def test_summary_is_truncated_to_512() -> None:
    assert len(truncate_summary("a" * 900)) == 512


def test_summary_collapses_whitespace_before_truncation() -> None:
    assert truncate_summary("  多次\t换行\n 与空格 ") == "多次 换行 与空格"


async def test_empty_summary_is_rejected() -> None:
    conn = cast(AsyncConnection, None)
    with pytest.raises(ValidationFailed):
        await append_audit(conn, _entry(summary="   "))


async def test_empty_payload_is_rejected() -> None:
    conn = cast(AsyncConnection, None)
    with pytest.raises(ValidationFailed):
        await append_audit(conn, _entry(payload_masked={}))


def test_guard_rejects_plain_id_card() -> None:
    with pytest.raises(SensitiveLeakDetected):
        mask_and_guard({"resultMasked": {"note": f"客户证件 {VALID_ID}"}})


def test_guard_rejects_plain_phone_in_summary() -> None:
    with pytest.raises(SensitiveLeakDetected):
        mask_and_guard({"summary": "联系电话 13800138000"})


def test_guard_passes_masked_payload() -> None:
    payload = {"resultMasked": {"note": "客户证件 **************002X"}}
    assert mask_and_guard(payload) == payload
