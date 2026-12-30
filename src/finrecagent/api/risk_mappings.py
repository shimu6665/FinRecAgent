"""风险等级映射版本管理接口（FR-008、FR-009）。"""

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncConnection

from finrecagent.api.deps import get_conn, require_roles
from finrecagent.core.errors import RiskMappingMissing
from finrecagent.core.security import Principal
from finrecagent.core.time import to_iso
from finrecagent.domain import services
from finrecagent.infra import profile_repo

router = APIRouter(prefix="/api/v1/risk-mappings", tags=["risk-mappings"])


class RiskBandModel(BaseModel):
    """得分区间与等级。"""

    model_config = ConfigDict(extra="forbid")

    min: float = Field(ge=0)
    max: float = Field(ge=0)
    level: str


class CreateRiskMappingRequest(BaseModel):
    """创建映射草稿。"""

    model_config = ConfigDict(extra="forbid")

    versionNo: int = Field(ge=1)
    questionnaireVersion: str = Field(min_length=1)
    questionnaireMaxScore: float = Field(gt=0)
    bands: list[RiskBandModel] = Field(min_length=1)
    effectiveFrom: datetime


def _mapping_payload(row: Any) -> dict[str, Any]:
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


@router.post("", status_code=201)
async def create_mapping(
    payload: CreateRiskMappingRequest,
    conn: AsyncConnection = Depends(get_conn),
    principal: Principal = Depends(require_roles("risk_admin")),
) -> dict[str, Any]:
    """创建映射版本草稿，bands 须覆盖 [0, 满分] 且连续。"""
    return await services.create_mapping(
        conn,
        principal=principal,
        version_no=payload.versionNo,
        questionnaire_version=payload.questionnaireVersion,
        questionnaire_max_score=Decimal(str(payload.questionnaireMaxScore)),
        bands=[band.model_dump() for band in payload.bands],
        effective_from=payload.effectiveFrom,
    )


@router.post("/{mapping_id}/activate")
async def activate_mapping(
    mapping_id: UUID,
    conn: AsyncConnection = Depends(get_conn),
    principal: Principal = Depends(require_roles("risk_admin")),
) -> dict[str, Any]:
    """激活映射版本；同问卷版本的旧生效版本转停用。"""
    return await services.activate_mapping(conn, mapping_id=mapping_id)


@router.get("/active")
async def get_active_mapping(
    questionnaireVersion: str = Query(min_length=1),
    conn: AsyncConnection = Depends(get_conn),
    principal: Principal = Depends(require_roles("profile_writer", "risk_admin")),
) -> dict[str, Any]:
    """查询某问卷版本的生效映射；不存在时返回 RISK_MAPPING_MISSING。"""
    row = await profile_repo.get_active_mapping(conn, questionnaireVersion)
    if row is None:
        raise RiskMappingMissing(
            "该问卷版本尚无生效的映射表", detail={"questionnaireVersion": questionnaireVersion}
        )
    return _mapping_payload(row)
