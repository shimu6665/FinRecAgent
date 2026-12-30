"""测试数据库支撑：在现有库中建临时 schema 并复用同一份 DDL。"""

import os

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from finrecagent.infra.schema import create_schema


async def prepare_schema(dsn: str, schema: str) -> None:
    """建临时 schema 并在其中执行与迁移相同的 DDL。"""
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{schema}"'))
        async with engine.begin() as conn:
            await conn.execute(text(f'SET LOCAL search_path TO "{schema}"'))
            await conn.run_sync(lambda sync_conn: create_schema(sync_conn, grants_role=None))
    finally:
        await engine.dispose()


async def drop_schema(dsn: str, schema: str) -> None:
    """回收临时 schema，避免污染业务库。"""
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
    finally:
        await engine.dispose()


def test_dsn() -> str:
    """测试连接串：默认指向 compose 中的 bank 库，可用 BANK_TEST_DSN 覆盖。"""
    return os.environ.get(
        "BANK_TEST_DSN", "postgresql+asyncpg://postgres:123456@127.0.0.1:5432/bank"
    )
