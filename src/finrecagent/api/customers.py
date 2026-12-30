"""客户画像接口（契约见 contracts/openapi.yaml 的 customers 段）。"""

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncConnection

from finrecagent.api.deps import get_conn, get_correlation_id, require_roles
from finrecagent.core.config import get_settings
from finrecagent.core.errors import RiskLevelNotAccepted
from finrecagent.core.security import Principal
from finrecagent.domain import services

router = APIRouter(prefix="/api/v1/customers", tags=["customers"])

_EXTRA_ALLOWED = ConfigDict(extra="allow")


class BasicInfoModel(BaseModel):
    """客户基本信息。"""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=64)
    idCardNumber: str
    phoneNumber: str


class AssessmentModel(BaseModel):
    """风险测评结果。"""

    model_config = ConfigDict(extra="forbid")

    score: float = Field(ge=0)
    assessedAt: datetime
    questionnaireVersion: str = Field(min_length=1)


class PreferenceModel(BaseModel):
    """投资偏好。"""

    model_config = ConfigDict(extra="forbid")

    termPreference: str
    incomeStability: str
    amountMin: float = Field(ge=0)
    amountMax: float = Field(ge=0)
    currency: str = Field(default="CNY", min_length=3, max_length=3)


class CreateCustomerRequest(BaseModel):
    """建档请求；风险等级不接受外部指定（FR-007）。"""

    model_config = _EXTRA_ALLOWED

    basicInfo: BasicInfoModel
    assessment: AssessmentModel
    preference: PreferenceModel


class CreateProfileVersionRequest(BaseModel):
    """更正请求。"""

    model_config = _EXTRA_ALLOWED

    assessment: AssessmentModel | None = None
    preference: PreferenceModel
    changeReason: str = Field(min_length=1, max_length=200)


def _reject_external_risk_level(payload: BaseModel) -> None:
    extra = getattr(payload, "model_extra", None) or {}
    if "riskLevel" in extra:
        raise RiskLevelNotAccepted(
            "风险等级由问卷得分自动计算，不接受外部指定",
            fields=[{"field": "riskLevel", "reason": "请移除该字段"}],
        )


def _to_basic(model: BasicInfoModel) -> services.BasicInfo:
    return services.BasicInfo(
        name=model.name, id_card_number=model.idCardNumber, phone_number=model.phoneNumber
    )


def _to_assessment(model: AssessmentModel) -> services.Assessment:
    return services.Assessment(
        score=Decimal(str(model.score)),
        assessed_at=model.assessedAt,
        questionnaire_version=model.questionnaireVersion,
    )


def _to_preference(model: PreferenceModel) -> services.Preference:
    return services.Preference(
        term_preference=model.termPreference,
        income_stability=model.incomeStability,
        amount_min=Decimal(str(model.amountMin)),
        amount_max=Decimal(str(model.amountMax)),
        currency=model.currency,
    )


@router.post("", status_code=201)
async def create_customer(
    payload: CreateCustomerRequest,
    request: Request,
    conn: AsyncConnection = Depends(get_conn),
    principal: Principal = Depends(require_roles("profile_writer")),
) -> dict[str, Any]:
    """新建客户并生成首版画像。"""
    _reject_external_risk_level(payload)
    return await services.create_customer(
        conn,
        principal=principal,
        correlation_id=get_correlation_id(request),
        basic=_to_basic(payload.basicInfo),
        assessment=_to_assessment(payload.assessment),
        preference=_to_preference(payload.preference),
        salt=get_settings().bank_id_fingerprint_salt,
    )


@router.post("/{customer_id}/profile-versions", status_code=201)
async def create_profile_version(
    customer_id: UUID,
    payload: CreateProfileVersionRequest,
    request: Request,
    conn: AsyncConnection = Depends(get_conn),
    principal: Principal = Depends(require_roles("profile_writer")),
) -> dict[str, Any]:
    """提交画像更正，生成新版本并保留历史。"""
    _reject_external_risk_level(payload)
    return await services.create_profile_version(
        conn,
        principal=principal,
        correlation_id=get_correlation_id(request),
        customer_id=customer_id,
        assessment=_to_assessment(payload.assessment) if payload.assessment else None,
        preference=_to_preference(payload.preference),
        change_reason=payload.changeReason,
    )


@router.get("/{customer_id}/profile")
async def get_profile(
    customer_id: UUID,
    request: Request,
    versionNo: int | None = Query(default=None, ge=1),
    conn: AsyncConnection = Depends(get_conn),
    principal: Principal = Depends(require_roles("profile_writer", "auditor")),
) -> dict[str, Any]:
    """查询当前画像或指定版本。"""
    return await services.get_profile(
        conn,
        principal=principal,
        correlation_id=get_correlation_id(request),
        customer_id=customer_id,
        version_no=versionNo,
    )


@router.get("/{customer_id}/profile-versions/history")
async def list_profile_versions(
    customer_id: UUID,
    request: Request,
    conn: AsyncConnection = Depends(get_conn),
    principal: Principal = Depends(require_roles("profile_writer", "auditor")),
) -> dict[str, Any]:
    """查询画像历史版本列表。"""
    items = await services.list_history(
        conn,
        principal=principal,
        correlation_id=get_correlation_id(request),
        customer_id=customer_id,
    )
    return {"items": items}
