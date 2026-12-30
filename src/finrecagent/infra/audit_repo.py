"""审计仓储：只追加写入与可用性探测，禁止暴露任何删改入口（FR-021）。"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection

from finrecagent.core.errors import AuditUnavailable, SensitiveLeakDetected, ValidationFailed
from finrecagent.core.masking import mask_and_guard
from finrecagent.infra.tables import audit_record
from finrecagent.observability.metrics import AUDIT_WRITE_FAILURE, SENSITIVE_LEAK

SUMMARY_LIMIT = 512


@dataclass(frozen=True)
class AuditEntry:
    """一条待写入的审计记录。"""

    record_type: str
    actor_id: str
    actor_role: str
    correlation_id: UUID
    summary: str
    payload_masked: dict[str, Any]
    occurred_at: datetime
    customer_id: UUID | None = None
    recommendation_id: str | None = None
    outcome: str = "ok"
    tool_name: str | None = None
    model_name: str | None = None
    model_vendor: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def _validate(entry: AuditEntry) -> None:
    summary = entry.summary.strip()
    if not summary or len(summary) > SUMMARY_LIMIT:
        raise ValidationFailed(
            "审计记录必须同时具备非空摘要与非空脱敏全文",
            fields=[{"field": "summary", "reason": f"长度须在 1–{SUMMARY_LIMIT} 之间"}],
        )
    if not entry.payload_masked:
        raise ValidationFailed(
            "审计记录必须同时具备非空摘要与非空脱敏全文",
            fields=[{"field": "payloadMasked", "reason": "脱敏全文不得为空"}],
        )


async def append_audit(conn: AsyncConnection, entry: AuditEntry) -> int:
    """追加一条审计记录；写入失败即抛出，令调用方的业务操作整体失败。"""
    _validate(entry)
    try:
        mask_and_guard({"summary": entry.summary, "payload": entry.payload_masked})
    except SensitiveLeakDetected:
        SENSITIVE_LEAK.inc()
        raise
    try:
        result = await conn.execute(
            audit_record.insert()
            .values(
                record_type=entry.record_type,
                actor_id=entry.actor_id,
                actor_role=entry.actor_role,
                customer_id=entry.customer_id,
                recommendation_id=entry.recommendation_id,
                correlation_id=entry.correlation_id,
                summary=entry.summary.strip(),
                payload_masked=entry.payload_masked,
                occurred_at=entry.occurred_at,
                outcome=entry.outcome,
                tool_name=entry.tool_name,
                model_name=entry.model_name,
                model_vendor=entry.model_vendor,
                prompt_tokens=entry.prompt_tokens,
                completion_tokens=entry.completion_tokens,
            )
            .returning(audit_record.c.id)
        )
        return int(result.scalar_one())
    except SQLAlchemyError as exc:
        AUDIT_WRITE_FAILURE.inc()
        raise AuditUnavailable("审计写入失败，操作已中止") from exc


async def audit_is_writable(conn: AsyncConnection) -> bool:
    """以只读方式探测当前连接是否仍具备审计写入能力。"""
    result = await conn.execute(
        text("SELECT has_table_privilege(current_user, 'audit_record', 'INSERT')")
    )
    return bool(result.scalar())


_REPLAY_COLUMNS = (
    "id, record_type, actor_id, actor_role, customer_id, recommendation_id, correlation_id,"
    " summary, payload_masked, occurred_at, outcome, tool_name, model_name, model_vendor,"
    " prompt_tokens, completion_tokens, source_layer"
)


def _replay_filters(
    customer_id: UUID | None,
    recommendation_id: str | None,
    from_ts: datetime | None,
    to_ts: datetime | None,
) -> tuple[str, dict[str, Any]]:
    clauses: list[str] = []
    params: dict[str, Any] = {}
    if customer_id is not None:
        clauses.append("customer_id = :customer_id")
        params["customer_id"] = customer_id
    if recommendation_id is not None:
        clauses.append("recommendation_id = :recommendation_id")
        params["recommendation_id"] = recommendation_id
    if from_ts is not None and to_ts is not None:
        clauses.append("occurred_at >= :from_ts AND occurred_at <= :to_ts")
        params["from_ts"] = from_ts
        params["to_ts"] = to_ts
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return where, params


async def replay_page(
    conn: AsyncConnection,
    *,
    customer_id: UUID | None,
    recommendation_id: str | None,
    from_ts: datetime | None,
    to_ts: datetime | None,
    page: int,
    page_size: int,
) -> tuple[list[dict[str, Any]], int]:
    """跨在线与归档回放，按时间正序分页，返回 (记录列表, 总条数)。"""
    where, params = _replay_filters(customer_id, recommendation_id, from_ts, to_ts)
    total_result = await conn.execute(text(f"SELECT count(*) FROM v_audit_replay {where}"), params)
    total = int(total_result.scalar_one())
    rows = await conn.execute(
        text(
            f"SELECT {_REPLAY_COLUMNS} FROM v_audit_replay {where}"
            " ORDER BY occurred_at ASC, id ASC LIMIT :limit OFFSET :offset"
        ),
        {**params, "limit": page_size, "offset": (page - 1) * page_size},
    )
    items = [dict(row._mapping) for row in rows.all()]
    return items, total


async def archive_bounds(
    conn: AsyncConnection,
    *,
    customer_id: UUID | None,
    recommendation_id: str | None,
    from_ts: datetime | None,
    to_ts: datetime | None,
) -> tuple[datetime | None, datetime | None]:
    """返回当前条件下归档层记录的时间跨度，用于在回放结果中标注。"""
    where, params = _replay_filters(customer_id, recommendation_id, from_ts, to_ts)
    archive_clause = "AND source_layer = 'archive'" if where else "WHERE source_layer = 'archive'"
    result = await conn.execute(
        text(
            f"SELECT min(occurred_at), max(occurred_at) FROM v_audit_replay "
            f"{where} {archive_clause}"
        ),
        params,
    )
    row = result.first()
    if row is None:
        return None, None
    return row[0], row[1]
