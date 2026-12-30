"""接口依赖：事务连接、身份校验与角色门禁（越权必留痕，FR-035）。"""

from collections.abc import AsyncIterator, Awaitable, Callable
from uuid import UUID, uuid4

from fastapi import Header, Request
from sqlalchemy.ext.asyncio import AsyncConnection

from finrecagent.core.errors import Forbidden
from finrecagent.core.security import Principal, authenticate
from finrecagent.core.time import utc_now
from finrecagent.infra.audit_repo import AuditEntry, append_audit
from finrecagent.infra.db import get_engine, transaction


async def get_conn() -> AsyncIterator[AsyncConnection]:
    """请求级事务连接：处理成功提交，异常整体回滚。"""
    async with transaction() as conn:
        yield conn


def get_correlation_id(request: Request) -> UUID:
    """取当前请求的链路标识，缺失时即时生成。"""
    existing = getattr(request.state, "correlation_id", None)
    if isinstance(existing, UUID):
        return existing
    created = uuid4()
    request.state.correlation_id = created
    return created


async def get_principal(authorization: str | None = Header(default=None)) -> Principal:
    """解析认证主体；令牌问题一律 403，不进入业务逻辑。"""
    return authenticate(authorization)


async def record_denial(
    principal: Principal | None, request: Request, required: tuple[str, ...]
) -> None:
    """越权留痕：使用独立事务提交，避免随失败请求一起回滚。"""
    correlation_id = get_correlation_id(request)
    actor_id = principal.subject if principal else "anonymous"
    actor_role = ",".join(principal.roles) if principal and principal.roles else "none"
    entry = AuditEntry(
        record_type="authz_denied",
        actor_id=actor_id,
        actor_role=actor_role,
        correlation_id=correlation_id,
        summary=f"越权尝试：路径 {request.url.path}，所需角色 {'/'.join(required)}",
        payload_masked={
            "path": request.url.path,
            "method": request.method,
            "requiredRoles": list(required),
            "grantedRoles": list(principal.roles) if principal else [],
        },
        occurred_at=utc_now(),
        outcome="denied",
    )
    async with get_engine().begin() as conn:
        await append_audit(conn, entry)


def require_roles(*required: str) -> Callable[..., Awaitable[Principal]]:
    """生成角色门禁依赖：缺失角色时先留痕再拒绝。"""

    async def dependency(
        request: Request, authorization: str | None = Header(default=None)
    ) -> Principal:
        principal: Principal | None
        try:
            principal = authenticate(authorization)
        except Forbidden:
            await record_denial(None, request, required)
            raise
        if not principal.has_any(required):
            await record_denial(principal, request, required)
            raise Forbidden("当前身份不具备该操作所需角色")
        return principal

    return dependency
