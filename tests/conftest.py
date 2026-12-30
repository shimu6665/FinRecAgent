"""测试全局配置：环境变量、临时 schema、JWKS 服务与接口客户端。"""

import asyncio
import os
from collections.abc import AsyncIterator, Callable, Iterator
from types import ModuleType
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from tests.support import db as db_support
from tests.support.jwt_issuer import Issuer, serve_jwks

SCHEMA = f"test_{uuid4().hex[:10]}"
DSN = db_support.test_dsn()

os.environ["BANK_DB_DSN"] = DSN
os.environ["BANK_DB_SCHEMA"] = SCHEMA
os.environ["BANK_ID_FINGERPRINT_SALT"] = "unit-test-salt-0123456789abcdef"
os.environ["BANK_JWT_AUDIENCE"] = "bank-recommend"
os.environ.pop("BANK_JWT_ISSUER", None)

ISSUER = Issuer()


@pytest.fixture(scope="session", autouse=True)
def prepared_database() -> Iterator[None]:
    """会话级准备：起 JWKS 服务、建临时 schema、结束回收。"""
    with serve_jwks(ISSUER.jwks) as url:
        os.environ["BANK_JWT_JWKS_URL"] = url
        asyncio.run(db_support.prepare_schema(DSN, SCHEMA))
        try:
            yield
        finally:
            asyncio.run(db_support.drop_schema(DSN, SCHEMA))


@pytest.fixture(autouse=True)
async def dispose_engine_per_test() -> AsyncIterator[None]:
    """每个用例结束后释放连接池，避免连接被跨事件循环复用。"""
    yield
    module: ModuleType = __import__("finrecagent.infra.db", fromlist=["dispose_engine"])
    await module.dispose_engine()


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    """指向应用实例的异步客户端（不触发懒加载之外的副作用）。"""
    from finrecagent.core.security import clear_jwks_cache
    from finrecagent.main import app

    clear_jwks_cache()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as async_client:
        yield async_client


@pytest.fixture
def auth_headers() -> Callable[..., dict[str, str]]:
    """按角色生成 Authorization 头。"""

    def _headers(*roles: str, subject: str = "tester") -> dict[str, str]:
        token = ISSUER.token(subject, list(roles))
        return {"Authorization": f"Bearer {token}"}

    return _headers
