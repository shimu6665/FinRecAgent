"""审计登记接口：工具调用、模型输出、人工复核（契约见 contracts/openapi.yaml 的 audit 段）。

三类登记都必须同时提供摘要与脱敏全文；复核人取自认证身份，不接受请求体自述。
"""

from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncConnection

from finrecagent.api.deps import get_conn, get_correlation_id, require_roles
from finrecagent.core.security import Principal
from finrecagent.domain import services

router = APIRouter(prefix="/api/v1/audit", tags=["audit"])

_STRICT = ConfigDict(extra="forbid")


class ToolCallRequest(BaseModel):
    """工具调用登记。"""

    model_config = _STRICT

    toolName: str = Field(min_length=1, max_length=120)
    paramsSummary: str = Field(min_length=1, max_length=512)
    paramsMasked: dict[str, Any]
    resultSummary: str = Field(min_length=1, max_length=512)
    resultMasked: dict[str, Any]
    occurredAt: datetime
    customerId: UUID | None = None
    recommendationId: str | None = None
    outcome: str = Field(default="ok", pattern="^(ok|failed)$")


class ModelOutputRequest(BaseModel):
    """模型输出登记。"""

    model_config = _STRICT

    modelName: str = Field(min_length=1)
    modelVendor: str = Field(min_length=1)
    promptSummary: str = Field(min_length=1, max_length=512)
    promptMasked: dict[str, Any]
    outputSummary: str = Field(min_length=1, max_length=512)
    outputMasked: dict[str, Any]
    promptTokens: int | None = Field(default=None, ge=0)
    completionTokens: int | None = Field(default=None, ge=0)
    occurredAt: datetime
    customerId: UUID | None = None
    recommendationId: str | None = None


class ReviewRequest(BaseModel):
    """人工复核登记；复核人由令牌决定。"""

    model_config = _STRICT

    recommendationId: str = Field(min_length=1)
    conclusion: str = Field(pattern="^(approve|reject|need_more)$")
    comment: str | None = Field(default=None, max_length=2000)
    reviewedAt: datetime
    customerId: UUID | None = None


@router.post("/tool-calls", status_code=201)
async def record_tool_call(
    payload: ToolCallRequest,
    request: Request,
    conn: AsyncConnection = Depends(get_conn),
    principal: Principal = Depends(require_roles("service")),
) -> dict[str, Any]:
    """登记一次工具调用。"""
    return await services.record_tool_call(
        conn,
        principal=principal,
        correlation_id=get_correlation_id(request),
        tool_name=payload.toolName,
        params_summary=payload.paramsSummary,
        params_masked=payload.paramsMasked,
        result_summary=payload.resultSummary,
        result_masked=payload.resultMasked,
        occurred_at=payload.occurredAt,
        customer_id=payload.customerId,
        recommendation_id=payload.recommendationId,
        outcome=payload.outcome,
    )


@router.post("/model-outputs", status_code=201)
async def record_model_output(
    payload: ModelOutputRequest,
    request: Request,
    conn: AsyncConnection = Depends(get_conn),
    principal: Principal = Depends(require_roles("service")),
) -> dict[str, Any]:
    """登记一次模型输出。"""
    return await services.record_model_output(
        conn,
        principal=principal,
        correlation_id=get_correlation_id(request),
        model_name=payload.modelName,
        model_vendor=payload.modelVendor,
        prompt_summary=payload.promptSummary,
        prompt_masked=payload.promptMasked,
        output_summary=payload.outputSummary,
        output_masked=payload.outputMasked,
        prompt_tokens=payload.promptTokens,
        completion_tokens=payload.completionTokens,
        occurred_at=payload.occurredAt,
        customer_id=payload.customerId,
        recommendation_id=payload.recommendationId,
    )


@router.post("/reviews", status_code=201)
async def record_review(
    payload: ReviewRequest,
    request: Request,
    conn: AsyncConnection = Depends(get_conn),
    principal: Principal = Depends(require_roles("reviewer")),
) -> dict[str, Any]:
    """登记一次人工复核动作。"""
    return await services.record_review(
        conn,
        principal=principal,
        correlation_id=get_correlation_id(request),
        recommendation_id=payload.recommendationId,
        conclusion=payload.conclusion,
        comment=payload.comment,
        reviewed_at=payload.reviewedAt,
        customer_id=payload.customerId,
    )
