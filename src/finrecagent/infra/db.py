"""数据库引擎与会话边界：一个请求一个事务，异常整体回滚（research D-2）。"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from finrecagent.core.config import get_settings

_engine: AsyncEngine | None = None


def get_engine() -> AsyncEngine:
    """返回进程级引擎；search_path 由连接参数固定为配置的业务 schema。"""
    global _engine
    if _engine is None:
        settings = get_settings()
        _engine = create_async_engine(
            settings.bank_db_dsn,
            pool_pre_ping=True,
            connect_args={"server_settings": {"search_path": f"{settings.bank_db_schema},public"}},
        )
    return _engine


async def dispose_engine() -> None:
    """释放连接池，供测试与进程退出时调用。"""
    global _engine
    if _engine is not None:
        await _engine.dispose()
        _engine = None


@asynccontextmanager
async def transaction() -> AsyncIterator[AsyncConnection]:
    """打开一个事务；块内异常将整体回滚，包括已写入的审计记录。"""
    async with get_engine().begin() as conn:
        yield conn
