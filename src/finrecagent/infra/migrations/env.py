"""Alembic 环境：连接串与 schema 均来自环境变量，与运行时配置同源。"""

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from finrecagent.core.config import get_settings
from finrecagent.infra.tables import metadata

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = metadata


def do_run_migrations(connection: Connection) -> None:
    """在同步代理连接上执行迁移。"""
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """以异步引擎执行迁移，search_path 与运行时一致。"""
    settings = get_settings()
    engine = create_async_engine(
        settings.bank_db_dsn,
        connect_args={"server_settings": {"search_path": f"{settings.bank_db_schema},public"}},
    )
    async with engine.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await engine.dispose()


def run_migrations_offline() -> None:
    """离线模式：仅输出 SQL。"""
    settings = get_settings()
    context.configure(
        url=settings.bank_db_dsn,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_async_migrations())
