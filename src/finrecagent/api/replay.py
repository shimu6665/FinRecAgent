"""回放接口：按客户、推荐或时间范围回放决策链路（FR-025～FR-030、FR-038）。"""

from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncConnection

from finrecagent.api.deps import get_conn, get_correlation_id, require_roles
from finrecagent.core.security import Principal
from finrecagent.domain import services

router = APIRouter(prefix="/api/v1/audit", tags=["replay"])


@router.get("/replay")
async def replay(
    request: Request,
    customerId: UUID | None = Query(default=None),
    recommendationId: str | None = Query(default=None),
    from_: datetime | None = Query(default=None, alias="from"),
    to: datetime | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    pageSize: int = Query(default=100, ge=1, le=500),
    conn: AsyncConnection = Depends(get_conn),
    principal: Principal = Depends(require_roles("auditor")),
) -> dict[str, Any]:
    """回放决策链路；查询本身也写入只追加审计记录。"""
    return await services.replay(
        conn,
        principal=principal,
        correlation_id=get_correlation_id(request),
        customer_id=customerId,
        recommendation_id=recommendationId,
        time_from=from_,
        time_to=to,
        page=page,
        page_size=pageSize,
    )
