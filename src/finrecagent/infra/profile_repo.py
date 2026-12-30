"""画像与映射表的读写（SQLAlchemy Core，全部经事务连接）。"""

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from finrecagent.infra.tables import customer, customer_profile_version, risk_mapping_version


async def find_customer_by_fingerprint(
    conn: AsyncConnection, id_card_fingerprint: str
) -> sa.Row[Any] | None:
    """按证件号指纹查重（FR-004）。"""
    result = await conn.execute(
        sa.select(customer).where(customer.c.id_card_fingerprint == id_card_fingerprint)
    )
    return result.first()


async def insert_customer(
    conn: AsyncConnection,
    *,
    name: str,
    id_card_masked: str,
    id_card_fingerprint: str,
    phone_masked: str,
    phone_fingerprint: str,
) -> UUID:
    """写入客户主记录，返回客户标识。"""
    result = await conn.execute(
        customer.insert()
        .values(
            name=name,
            id_card_masked=id_card_masked,
            id_card_fingerprint=id_card_fingerprint,
            phone_masked=phone_masked,
            phone_fingerprint=phone_fingerprint,
        )
        .returning(customer.c.id)
    )
    return UUID(str(result.scalar_one()))


async def get_customer(conn: AsyncConnection, customer_id: UUID) -> sa.Row[Any] | None:
    """按标识取客户。"""
    result = await conn.execute(sa.select(customer).where(customer.c.id == customer_id))
    return result.first()


async def set_current_version(
    conn: AsyncConnection, *, customer_id: UUID, version_id: UUID
) -> None:
    """把客户指向当前画像版本（该列是唯一允许的列级更新）。"""
    await conn.execute(
        customer.update()
        .where(customer.c.id == customer_id)
        .values(current_profile_version_id=version_id)
    )


async def next_version_no(conn: AsyncConnection, customer_id: UUID) -> int:
    """取该客户下一个画像版本号（客户内唯一递增）。"""
    result = await conn.execute(
        sa.select(sa.func.coalesce(sa.func.max(customer_profile_version.c.version_no), 0)).where(
            customer_profile_version.c.customer_id == customer_id
        )
    )
    return int(result.scalar_one()) + 1


async def clear_current_flag(conn: AsyncConnection, customer_id: UUID) -> None:
    """把该客户现有版本置为非当前，为写入新版本让路。"""
    await conn.execute(
        customer_profile_version.update()
        .where(
            customer_profile_version.c.customer_id == customer_id,
            customer_profile_version.c.is_current.is_(True),
        )
        .values(is_current=False)
    )


async def insert_profile_version(
    conn: AsyncConnection,
    *,
    customer_id: UUID,
    version_no: int,
    questionnaire_score: Decimal,
    questionnaire_version: str,
    risk_level: str,
    risk_mapping_version_id: UUID,
    assessed_at: datetime,
    term_preference: str,
    income_stability: str,
    amount_min: Decimal,
    amount_max: Decimal,
    amount_currency: str,
    allowed_risk_levels: list[str],
    operator_id: str,
    change_reason: str | None,
    changed_fields: list[str],
) -> UUID:
    """写入一版画像，返回版本标识。"""
    result = await conn.execute(
        customer_profile_version.insert()
        .values(
            customer_id=customer_id,
            version_no=version_no,
            questionnaire_score=questionnaire_score,
            questionnaire_version=questionnaire_version,
            risk_level=risk_level,
            risk_mapping_version_id=risk_mapping_version_id,
            assessed_at=assessed_at,
            term_preference=term_preference,
            income_stability=income_stability,
            amount_min=amount_min,
            amount_max=amount_max,
            amount_currency=amount_currency,
            allowed_risk_levels=allowed_risk_levels,
            operator_id=operator_id,
            change_reason=change_reason,
            changed_fields=changed_fields,
            is_current=True,
        )
        .returning(customer_profile_version.c.id)
    )
    return UUID(str(result.scalar_one()))


async def get_profile_version(
    conn: AsyncConnection, *, customer_id: UUID, version_no: int | None
) -> sa.Row[Any] | None:
    """取指定版本（version_no 为空时取当前版本）。"""
    stmt = sa.select(customer_profile_version).where(
        customer_profile_version.c.customer_id == customer_id
    )
    if version_no is None:
        stmt = stmt.where(customer_profile_version.c.is_current.is_(True))
    else:
        stmt = stmt.where(customer_profile_version.c.version_no == version_no)
    result = await conn.execute(stmt)
    return result.first()


async def list_profile_versions(conn: AsyncConnection, customer_id: UUID) -> list[sa.Row[Any]]:
    """按版本号倒序列出历史版本。"""
    result = await conn.execute(
        sa.select(customer_profile_version)
        .where(customer_profile_version.c.customer_id == customer_id)
        .order_by(customer_profile_version.c.version_no.desc())
    )
    return list(result.all())


async def get_active_mapping(
    conn: AsyncConnection, questionnaire_version: str
) -> sa.Row[Any] | None:
    """取某问卷版本当前生效的映射表（FR-008）。"""
    result = await conn.execute(
        sa.select(risk_mapping_version).where(
            risk_mapping_version.c.questionnaire_version == questionnaire_version,
            risk_mapping_version.c.status == "active",
        )
    )
    return result.first()


async def get_mapping(conn: AsyncConnection, mapping_id: UUID) -> sa.Row[Any] | None:
    """按标识取映射版本。"""
    result = await conn.execute(
        sa.select(risk_mapping_version).where(risk_mapping_version.c.id == mapping_id)
    )
    return result.first()


async def insert_mapping(
    conn: AsyncConnection,
    *,
    version_no: int,
    questionnaire_version: str,
    questionnaire_max_score: Decimal,
    bands: list[dict[str, Any]],
    effective_from: datetime,
    created_by: str,
) -> UUID:
    """写入映射草稿。"""
    result = await conn.execute(
        risk_mapping_version.insert()
        .values(
            version_no=version_no,
            status="draft",
            questionnaire_version=questionnaire_version,
            questionnaire_max_score=questionnaire_max_score,
            bands=bands,
            effective_from=effective_from,
            created_by=created_by,
        )
        .returning(risk_mapping_version.c.id)
    )
    return UUID(str(result.scalar_one()))


async def retire_active_mappings(conn: AsyncConnection, questionnaire_version: str) -> None:
    """把同问卷版本的现有生效版本转为停用。"""
    await conn.execute(
        risk_mapping_version.update()
        .where(
            risk_mapping_version.c.questionnaire_version == questionnaire_version,
            risk_mapping_version.c.status == "active",
        )
        .values(status="retired", retired_at=sa.func.now())
    )


async def activate_mapping(conn: AsyncConnection, mapping_id: UUID) -> None:
    """把指定映射置为生效。"""
    await conn.execute(
        risk_mapping_version.update()
        .where(risk_mapping_version.c.id == mapping_id)
        .values(status="active", retired_at=None)
    )
