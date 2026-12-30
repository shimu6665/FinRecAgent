"""画像与映射应用服务：校验、计算、同事务写审计。"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from finrecagent.core.errors import (
    CustomerNotFound,
    DuplicateCustomer,
    InvalidTimeRange,
    ProfileVersionConflict,
    RiskMappingMissing,
    ValidationFailed,
)
from finrecagent.core.masking import (
    fingerprint,
    mask_id_card,
    mask_phone,
    truncate_summary,
    validate_id_card,
    validate_phone,
)
from finrecagent.core.security import Principal
from finrecagent.core.time import interpret_tz_naive, to_iso, utc_now
from finrecagent.domain.risk import allowed_levels, level_for_score, parse_bands, validate_bands
from finrecagent.infra import audit_repo, profile_repo
from finrecagent.infra.audit_repo import AuditEntry, append_audit


@dataclass(frozen=True)
class BasicInfo:
    """客户基本信息（明文仅在内存中短暂存在）。"""

    name: str
    id_card_number: str
    phone_number: str


@dataclass(frozen=True)
class Assessment:
    """风险测评结果。"""

    score: Decimal
    assessed_at: datetime
    questionnaire_version: str


@dataclass(frozen=True)
class Preference:
    """投资偏好。"""

    term_preference: str
    income_stability: str
    amount_min: Decimal
    amount_max: Decimal
    currency: str


def _validate_preference(preference: Preference) -> None:
    if preference.term_preference not in ("short", "medium", "long", "flexible"):
        raise ValidationFailed(
            "期限偏好取值不合法",
            fields=[{"field": "preference.termPreference", "reason": "取值越界"}],
        )
    if preference.income_stability not in ("stable", "moderate", "unstable"):
        raise ValidationFailed(
            "收入稳定性取值不合法",
            fields=[{"field": "preference.incomeStability", "reason": "取值越界"}],
        )
    if preference.amount_min < 0:
        raise ValidationFailed(
            "可投金额下限不得为负", fields=[{"field": "preference.amountMin", "reason": "小于 0"}]
        )
    if preference.amount_max < preference.amount_min:
        raise ValidationFailed(
            "可投金额下限不得大于上限",
            fields=[{"field": "preference.amountMax", "reason": "小于下限"}],
        )


async def _resolve_mapping_and_level(
    conn: AsyncConnection, assessment: Assessment
) -> tuple[sa.Row[Any], str]:
    mapping = await profile_repo.get_active_mapping(conn, assessment.questionnaire_version)
    if mapping is None:
        raise RiskMappingMissing(
            "该问卷版本尚无生效的风险等级映射表，拒绝录入测评结果",
            detail={"questionnaireVersion": assessment.questionnaire_version},
        )
    bands = parse_bands(mapping.bands)
    level = level_for_score(assessment.score, bands)
    return mapping, level


def _snapshot(
    *,
    customer_row: sa.Row[Any],
    profile_row: sa.Row[Any],
    mapping_version_no: int | None,
) -> dict[str, Any]:
    return {
        "customerId": str(customer_row.id),
        "versionNo": int(profile_row.version_no),
        "name": customer_row.name,
        "idCardMasked": customer_row.id_card_masked,
        "phoneMasked": customer_row.phone_masked,
        "riskLevel": profile_row.risk_level,
        "riskMappingVersionNo": mapping_version_no,
        "allowedRiskLevels": list(profile_row.allowed_risk_levels),
        "assessment": {
            "score": float(profile_row.questionnaire_score),
            "assessedAt": to_iso(profile_row.assessed_at),
            "questionnaireVersion": profile_row.questionnaire_version,
        },
        "preference": {
            "termPreference": profile_row.term_preference,
            "incomeStability": profile_row.income_stability,
            "amountMin": float(profile_row.amount_min),
            "amountMax": float(profile_row.amount_max),
            "currency": profile_row.amount_currency,
        },
        "changeReason": profile_row.change_reason,
        "operatorId": profile_row.operator_id,
        "createdAt": to_iso(profile_row.created_at),
        "isCurrent": bool(profile_row.is_current),
    }


async def create_customer(
    conn: AsyncConnection,
    *,
    principal: Principal,
    correlation_id: UUID,
    basic: BasicInfo,
    assessment: Assessment,
    preference: Preference,
    salt: str,
) -> dict[str, Any]:
    """建档并生成首版画像（FR-001～FR-013）。"""
    _validate_preference(preference)
    id_card = validate_id_card(basic.id_card_number)
    phone = validate_phone(basic.phone_number)
    id_fingerprint = fingerprint(id_card, salt)

    if await profile_repo.find_customer_by_fingerprint(conn, id_fingerprint) is not None:
        raise DuplicateCustomer(
            "该证件号已存在客户记录，请改用更正入口", detail={"field": "idCardNumber"}
        )

    mapping, level = await _resolve_mapping_and_level(conn, assessment)
    try:
        customer_id = await profile_repo.insert_customer(
            conn,
            name=basic.name.strip(),
            id_card_masked=mask_id_card(id_card),
            id_card_fingerprint=id_fingerprint,
            phone_masked=mask_phone(phone),
            phone_fingerprint=fingerprint(phone, salt),
        )
    except IntegrityError as exc:
        raise DuplicateCustomer("该证件号已存在客户记录，请改用更正入口") from exc

    version_id = await profile_repo.insert_profile_version(
        conn,
        customer_id=customer_id,
        version_no=1,
        questionnaire_score=assessment.score,
        questionnaire_version=assessment.questionnaire_version,
        risk_level=level,
        risk_mapping_version_id=UUID(str(mapping.id)),
        assessed_at=assessment.assessed_at,
        term_preference=preference.term_preference,
        income_stability=preference.income_stability,
        amount_min=preference.amount_min,
        amount_max=preference.amount_max,
        amount_currency=preference.currency,
        allowed_risk_levels=allowed_levels(level),
        operator_id=principal.subject,
        change_reason=None,
        changed_fields=[],
    )
    await profile_repo.set_current_version(conn, customer_id=customer_id, version_id=version_id)

    customer_row = await profile_repo.get_customer(conn, customer_id)
    profile_row = await profile_repo.get_profile_version(
        conn, customer_id=customer_id, version_no=1
    )
    assert customer_row is not None and profile_row is not None

    await append_audit(
        conn,
        AuditEntry(
            record_type="profile_created",
            actor_id=principal.subject,
            actor_role=",".join(principal.roles),
            correlation_id=correlation_id,
            customer_id=customer_id,
            summary=truncate_summary(
                f"新建客户画像 v1，风险等级 {level}，问卷版本 {assessment.questionnaire_version}"
            ),
            payload_masked={
                "versionNo": 1,
                "riskLevel": level,
                "allowedRiskLevels": allowed_levels(level),
                "questionnaireScore": float(assessment.score),
                "questionnaireVersion": assessment.questionnaire_version,
                "riskMappingVersionId": str(mapping.id),
                "idCardMasked": customer_row.id_card_masked,
                "phoneMasked": customer_row.phone_masked,
            },
            occurred_at=utc_now(),
        ),
    )
    return _snapshot(
        customer_row=customer_row,
        profile_row=profile_row,
        mapping_version_no=int(mapping.version_no),
    )


async def create_profile_version(
    conn: AsyncConnection,
    *,
    principal: Principal,
    correlation_id: UUID,
    customer_id: UUID,
    assessment: Assessment | None,
    preference: Preference,
    change_reason: str,
) -> dict[str, Any]:
    """提交画像更正，生成新版本（FR-014、FR-015）。"""
    if not change_reason.strip():
        raise ValidationFailed(
            "更正必须填写变更原因", fields=[{"field": "changeReason", "reason": "不得为空"}]
        )
    _validate_preference(preference)
    customer_row = await profile_repo.get_customer(conn, customer_id)
    if customer_row is None:
        raise CustomerNotFound("客户不存在")
    previous = await profile_repo.get_profile_version(
        conn, customer_id=customer_id, version_no=None
    )
    if previous is None:
        raise CustomerNotFound("客户当前画像不存在")

    if assessment is not None:
        mapping, level = await _resolve_mapping_and_level(conn, assessment)
        score = assessment.score
        assessed_at = assessment.assessed_at
        questionnaire_version = assessment.questionnaire_version
        mapping_version_id = UUID(str(mapping.id))
        mapping_version_no = int(mapping.version_no)
    else:
        mapping_version_id = UUID(str(previous.risk_mapping_version_id))
        level = str(previous.risk_level)
        score = Decimal(str(previous.questionnaire_score))
        assessed_at = previous.assessed_at
        questionnaire_version = str(previous.questionnaire_version)
        mapping_row = await profile_repo.get_mapping(conn, mapping_version_id)
        mapping_version_no = int(mapping_row.version_no) if mapping_row is not None else 0

    changed: list[str] = []
    if Decimal(str(previous.questionnaire_score)) != score:
        changed.append("questionnaireScore")
    if str(previous.risk_level) != level:
        changed.append("riskLevel")
    if str(previous.term_preference) != preference.term_preference:
        changed.append("termPreference")
    if str(previous.income_stability) != preference.income_stability:
        changed.append("incomeStability")
    if Decimal(str(previous.amount_min)) != preference.amount_min:
        changed.append("amountMin")
    if Decimal(str(previous.amount_max)) != preference.amount_max:
        changed.append("amountMax")
    if str(previous.amount_currency) != preference.currency:
        changed.append("amountCurrency")
    if not changed:
        raise ValidationFailed(
            "本次更正未改变任何字段", fields=[{"field": "preference", "reason": "与当前版本一致"}]
        )

    version_no = await profile_repo.next_version_no(conn, customer_id)
    await profile_repo.clear_current_flag(conn, customer_id)
    try:
        version_id = await profile_repo.insert_profile_version(
            conn,
            customer_id=customer_id,
            version_no=version_no,
            questionnaire_score=score,
            questionnaire_version=questionnaire_version,
            risk_level=level,
            risk_mapping_version_id=mapping_version_id,
            assessed_at=assessed_at,
            term_preference=preference.term_preference,
            income_stability=preference.income_stability,
            amount_min=preference.amount_min,
            amount_max=preference.amount_max,
            amount_currency=preference.currency,
            allowed_risk_levels=allowed_levels(level),
            operator_id=principal.subject,
            change_reason=change_reason.strip(),
            changed_fields=changed,
        )
    except IntegrityError as exc:
        raise ProfileVersionConflict("该客户正在被并发更正，请重试") from exc

    await profile_repo.set_current_version(conn, customer_id=customer_id, version_id=version_id)
    profile_row = await profile_repo.get_profile_version(
        conn, customer_id=customer_id, version_no=version_no
    )
    assert profile_row is not None

    await append_audit(
        conn,
        AuditEntry(
            record_type="profile_updated",
            actor_id=principal.subject,
            actor_role=",".join(principal.roles),
            correlation_id=correlation_id,
            customer_id=customer_id,
            summary=truncate_summary(f"更正画像为 v{version_no}，变更字段：{'、'.join(changed)}"),
            payload_masked={
                "versionNo": version_no,
                "previousVersionNo": int(previous.version_no),
                "changedFields": changed,
                "changeReason": change_reason.strip(),
                "riskLevel": level,
            },
            occurred_at=utc_now(),
        ),
    )
    return _snapshot(
        customer_row=customer_row, profile_row=profile_row, mapping_version_no=mapping_version_no
    )


async def get_profile(
    conn: AsyncConnection,
    *,
    principal: Principal,
    correlation_id: UUID,
    customer_id: UUID,
    version_no: int | None,
) -> dict[str, Any]:
    """查询画像（含允许集合），并把查询本身写入审计（FR-016）。"""
    customer_row = await profile_repo.get_customer(conn, customer_id)
    if customer_row is None:
        raise CustomerNotFound("客户不存在")
    profile_row = await profile_repo.get_profile_version(
        conn, customer_id=customer_id, version_no=version_no
    )
    if profile_row is None:
        raise CustomerNotFound("指定版本不存在")
    mapping_row = await profile_repo.get_mapping(
        conn, UUID(str(profile_row.risk_mapping_version_id))
    )
    await append_audit(
        conn,
        AuditEntry(
            record_type="profile_queried",
            actor_id=principal.subject,
            actor_role=",".join(principal.roles),
            correlation_id=correlation_id,
            customer_id=customer_id,
            summary=truncate_summary(
                f"查询画像 v{profile_row.version_no}，风险等级 {profile_row.risk_level}"
            ),
            payload_masked={
                "versionNo": int(profile_row.version_no),
                "requestedVersionNo": version_no,
                "riskLevel": str(profile_row.risk_level),
            },
            occurred_at=utc_now(),
        ),
    )
    return _snapshot(
        customer_row=customer_row,
        profile_row=profile_row,
        mapping_version_no=int(mapping_row.version_no) if mapping_row is not None else None,
    )


async def list_history(
    conn: AsyncConnection,
    *,
    principal: Principal,
    correlation_id: UUID,
    customer_id: UUID,
) -> list[dict[str, Any]]:
    """列出历史版本，并留痕本次查询。"""
    customer_row = await profile_repo.get_customer(conn, customer_id)
    if customer_row is None:
        raise CustomerNotFound("客户不存在")
    rows = await profile_repo.list_profile_versions(conn, customer_id)
    await append_audit(
        conn,
        AuditEntry(
            record_type="profile_queried",
            actor_id=principal.subject,
            actor_role=",".join(principal.roles),
            correlation_id=correlation_id,
            customer_id=customer_id,
            summary=truncate_summary(f"查询画像历史版本，共 {len(rows)} 条"),
            payload_masked={"versionCount": len(rows), "history": True},
            occurred_at=utc_now(),
        ),
    )
    return [
        {
            "versionNo": int(row.version_no),
            "riskLevel": row.risk_level,
            "changeReason": row.change_reason,
            "operatorId": row.operator_id,
            "createdAt": to_iso(row.created_at),
            "isCurrent": bool(row.is_current),
        }
        for row in rows
    ]


async def record_tool_call(
    conn: AsyncConnection,
    *,
    principal: Principal,
    correlation_id: UUID,
    tool_name: str,
    params_summary: str,
    params_masked: dict[str, Any],
    result_summary: str,
    result_masked: dict[str, Any],
    occurred_at: datetime,
    customer_id: UUID | None,
    recommendation_id: str | None,
    outcome: str,
) -> dict[str, Any]:
    """登记一次工具调用（FR-017）。"""
    audit_id = await append_audit(
        conn,
        AuditEntry(
            record_type="tool_call",
            actor_id=principal.subject,
            actor_role=",".join(principal.roles),
            correlation_id=correlation_id,
            customer_id=customer_id,
            recommendation_id=recommendation_id,
            summary=truncate_summary(f"工具 {tool_name}：{result_summary}"),
            payload_masked={
                "toolName": tool_name,
                "paramsSummary": params_summary,
                "paramsMasked": params_masked,
                "resultSummary": result_summary,
                "resultMasked": result_masked,
            },
            occurred_at=occurred_at,
            outcome=outcome,
            tool_name=tool_name,
        ),
    )
    return {
        "auditId": audit_id,
        "occurredAt": to_iso(occurred_at),
        "correlationId": str(correlation_id),
    }


async def record_model_output(
    conn: AsyncConnection,
    *,
    principal: Principal,
    correlation_id: UUID,
    model_name: str,
    model_vendor: str,
    prompt_summary: str,
    prompt_masked: dict[str, Any],
    output_summary: str,
    output_masked: dict[str, Any],
    prompt_tokens: int | None,
    completion_tokens: int | None,
    occurred_at: datetime,
    customer_id: UUID | None,
    recommendation_id: str | None,
) -> dict[str, Any]:
    """登记一次模型输出（FR-018）。"""
    audit_id = await append_audit(
        conn,
        AuditEntry(
            record_type="model_output",
            actor_id=principal.subject,
            actor_role=",".join(principal.roles),
            correlation_id=correlation_id,
            customer_id=customer_id,
            recommendation_id=recommendation_id,
            summary=truncate_summary(f"模型 {model_name}（{model_vendor}）：{output_summary}"),
            payload_masked={
                "modelName": model_name,
                "modelVendor": model_vendor,
                "promptSummary": prompt_summary,
                "promptMasked": prompt_masked,
                "outputSummary": output_summary,
                "outputMasked": output_masked,
            },
            occurred_at=occurred_at,
            model_name=model_name,
            model_vendor=model_vendor,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        ),
    )
    return {
        "auditId": audit_id,
        "occurredAt": to_iso(occurred_at),
        "correlationId": str(correlation_id),
    }


async def record_review(
    conn: AsyncConnection,
    *,
    principal: Principal,
    correlation_id: UUID,
    recommendation_id: str,
    conclusion: str,
    comment: str | None,
    reviewed_at: datetime,
    customer_id: UUID | None,
) -> dict[str, Any]:
    """登记一次人工复核动作（FR-019）；复核人取自认证身份（FR-036）。"""
    audit_id = await append_audit(
        conn,
        AuditEntry(
            record_type="manual_review",
            actor_id=principal.subject,
            actor_role=",".join(principal.roles),
            correlation_id=correlation_id,
            customer_id=customer_id,
            recommendation_id=recommendation_id,
            summary=truncate_summary(f"人工复核结论 {conclusion}，推荐 {recommendation_id}"),
            payload_masked={
                "reviewerId": principal.subject,
                "conclusion": conclusion,
                "comment": comment,
                "reviewedAt": to_iso(reviewed_at),
                "recommendationId": recommendation_id,
            },
            occurred_at=reviewed_at,
            outcome="ok" if conclusion == "approve" else "failed",
        ),
    )
    return {
        "auditId": audit_id,
        "occurredAt": to_iso(reviewed_at),
        "correlationId": str(correlation_id),
    }


async def replay(
    conn: AsyncConnection,
    *,
    principal: Principal,
    correlation_id: UUID,
    customer_id: UUID | None,
    recommendation_id: str | None,
    time_from: datetime | None,
    time_to: datetime | None,
    page: int,
    page_size: int,
) -> dict[str, Any]:
    """回放决策链路（FR-025～FR-030、FR-038）。

    回放查询本身也要留痕；审计写入失败时整个请求失败，不返回未留痕的结果。
    """
    mode_count = int(customer_id is not None) + int(recommendation_id is not None)
    has_range = time_from is not None or time_to is not None
    if mode_count + int(has_range) != 1:
        raise ValidationFailed(
            "客户标识、推荐标识、时间范围三者必须且只能指定一种",
            fields=[{"field": "query", "reason": "多个条件互斥"}],
        )
    if has_range:
        if time_from is None or time_to is None:
            raise InvalidTimeRange("按时间范围回放时起止时间均为必填")
        normalized_from = interpret_tz_naive(time_from)
        normalized_to = interpret_tz_naive(time_to)
        if normalized_from > normalized_to:
            raise InvalidTimeRange("回放起始时间不得晚于结束时间")
    else:
        normalized_from = None
        normalized_to = None

    if customer_id is not None and await profile_repo.get_customer(conn, customer_id) is None:
        raise CustomerNotFound("无此客户")

    items, total = await audit_repo.replay_page(
        conn,
        customer_id=customer_id,
        recommendation_id=recommendation_id,
        from_ts=normalized_from,
        to_ts=normalized_to,
        page=page,
        page_size=page_size,
    )
    archive_from, archive_to = await audit_repo.archive_bounds(
        conn,
        customer_id=customer_id,
        recommendation_id=recommendation_id,
        from_ts=normalized_from,
        to_ts=normalized_to,
    )

    await append_audit(
        conn,
        AuditEntry(
            record_type="replay_query",
            actor_id=principal.subject,
            actor_role=",".join(principal.roles),
            correlation_id=correlation_id,
            customer_id=customer_id,
            recommendation_id=recommendation_id,
            summary=truncate_summary(
                f"回放查询：客户 {customer_id or '-'}，推荐 {recommendation_id or '-'}，"
                f"返回 {len(items)}/{total} 条"
            ),
            payload_masked={
                "customerId": str(customer_id) if customer_id else None,
                "recommendationId": recommendation_id,
                "from": to_iso(normalized_from) if normalized_from else None,
                "to": to_iso(normalized_to) if normalized_to else None,
                "page": page,
                "pageSize": page_size,
                "returned": len(items),
                "total": total,
            },
            occurred_at=utc_now(),
        ),
    )

    return {
        "items": [_replay_item(item) for item in items],
        "totalCount": total,
        "page": page,
        "pageSize": page_size,
        "timeRangeInterpretation": {
            "timezone": "Asia/Shanghai",
            "from": to_iso(normalized_from) if normalized_from else None,
            "to": to_iso(normalized_to) if normalized_to else None,
        },
        "archiveRange": {
            "from": to_iso(archive_from) if archive_from else None,
            "to": to_iso(archive_to) if archive_to else None,
        },
    }


def _replay_item(item: dict[str, Any]) -> dict[str, Any]:
    """把视图行转换为契约要求的回放条目。"""
    return {
        "auditId": int(item["id"]),
        "recordType": item["record_type"],
        "actorId": item["actor_id"],
        "actorRole": item["actor_role"],
        "customerId": str(item["customer_id"]) if item["customer_id"] else None,
        "recommendationId": item["recommendation_id"],
        "correlationId": str(item["correlation_id"]),
        "summary": item["summary"],
        "payloadMasked": item["payload_masked"],
        "occurredAt": to_iso(item["occurred_at"]),
        "outcome": item["outcome"],
        "sourceLayer": item["source_layer"],
    }


async def create_mapping(
    conn: AsyncConnection,
    *,
    principal: Principal,
    version_no: int,
    questionnaire_version: str,
    questionnaire_max_score: Decimal,
    bands: list[dict[str, Any]],
    effective_from: datetime,
) -> dict[str, Any]:
    """创建映射草稿（FR-008）。"""
    validate_bands(bands, questionnaire_max_score)
    try:
        mapping_id = await profile_repo.insert_mapping(
            conn,
            version_no=version_no,
            questionnaire_version=questionnaire_version,
            questionnaire_max_score=questionnaire_max_score,
            bands=bands,
            effective_from=effective_from,
            created_by=principal.subject,
        )
    except IntegrityError as exc:
        raise ValidationFailed(
            "映射版本号已存在", fields=[{"field": "versionNo", "reason": "重复"}]
        ) from exc
    row = await profile_repo.get_mapping(conn, mapping_id)
    assert row is not None
    return {
        "id": str(row.id),
        "versionNo": int(row.version_no),
        "status": row.status,
        "questionnaireVersion": row.questionnaire_version,
        "questionnaireMaxScore": float(row.questionnaire_max_score),
        "bands": row.bands,
        "effectiveFrom": to_iso(row.effective_from),
        "retiredAt": to_iso(row.retired_at) if row.retired_at else None,
        "createdBy": row.created_by,
    }


async def activate_mapping(conn: AsyncConnection, *, mapping_id: UUID) -> dict[str, Any]:
    """激活映射版本；同问卷版本的旧生效版本转停用（FR-009）。"""
    row = await profile_repo.get_mapping(conn, mapping_id)
    if row is None:
        raise ValidationFailed(
            "映射版本不存在", fields=[{"field": "mappingId", "reason": "未找到"}]
        )
    if row.status == "retired":
        raise ValidationFailed(
            "已停用的映射版本不可再激活",
            fields=[{"field": "mappingId", "reason": "状态为 retired"}],
        )
    await profile_repo.retire_active_mappings(conn, str(row.questionnaire_version))
    await profile_repo.activate_mapping(conn, mapping_id)
    refreshed = await profile_repo.get_mapping(conn, mapping_id)
    assert refreshed is not None
    return {
        "id": str(refreshed.id),
        "versionNo": int(refreshed.version_no),
        "status": refreshed.status,
        "questionnaireVersion": refreshed.questionnaire_version,
        "questionnaireMaxScore": float(refreshed.questionnaire_max_score),
        "bands": refreshed.bands,
        "effectiveFrom": to_iso(refreshed.effective_from),
        "retiredAt": to_iso(refreshed.retired_at) if refreshed.retired_at else None,
        "createdBy": refreshed.created_by,
    }
