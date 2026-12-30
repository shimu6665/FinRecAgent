"""FastAPI 应用装配：链路标识、统一错误映射、健康检查与指标暴露。"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from finrecagent.api.audit import router as audit_router
from finrecagent.api.customers import router as customers_router
from finrecagent.api.replay import router as replay_router
from finrecagent.api.risk_mappings import router as risk_mappings_router
from finrecagent.core.config import get_settings
from finrecagent.core.errors import AppError
from finrecagent.infra.audit_repo import audit_is_writable
from finrecagent.infra.db import dispose_engine, transaction
from finrecagent.observability.metrics import render_metrics
from finrecagent.observability.tracing import configure_tracing

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """启动时校验配置并接入追踪；配置缺失则直接失败，不以默认值启动。"""
    get_settings()
    configure_tracing()
    try:
        yield
    finally:
        await dispose_engine()


def create_app() -> FastAPI:
    """构造应用实例。"""
    app = FastAPI(title="bank-recommend 客户画像与审计留痕", version="1.0.0", lifespan=lifespan)

    @app.middleware("http")
    async def attach_correlation_id(request: Request, call_next: object) -> Response:
        request.state.correlation_id = uuid4()
        response: Response = await call_next(request)  # type: ignore[operator]
        response.headers["X-Correlation-Id"] = str(request.state.correlation_id)
        return response

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "code": exc.code,
                "message": exc.message,
                "fields": exc.fields,
                "detail": exc.detail,
                "requestId": str(getattr(request.state, "correlation_id", "")),
            },
        )

    @app.get("/healthz")
    async def healthz() -> JSONResponse:
        """审计不可写即整体不可用（FR-022 的失败关闭）。"""
        try:
            async with transaction() as conn:
                writable = await audit_is_writable(conn)
        except Exception:  # noqa: BLE001 - 探针需要兜住任何连接异常
            logger.exception("健康检查无法连接数据库")
            return JSONResponse(status_code=503, content={"status": "failed", "audit": "failed"})
        if not writable:
            return JSONResponse(status_code=503, content={"status": "failed", "audit": "failed"})
        return JSONResponse(status_code=200, content={"status": "ok", "audit": "ok"})

    @app.get("/metrics")
    async def metrics() -> Response:
        """Prometheus 抓取端点。"""
        payload, content_type = render_metrics()
        return Response(content=payload, media_type=content_type)

    app.include_router(customers_router)
    app.include_router(risk_mappings_router)
    app.include_router(audit_router)
    app.include_router(replay_router)
    return app


app = create_app()
