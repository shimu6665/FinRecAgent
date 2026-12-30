"""初始迁移：建表、分区、只追加触发器、回放视图与权限收窄。

DDL 由 finrecagent.infra.schema 承担，迁移与测试共用同一实现。
"""

import os

from alembic import op
from sqlalchemy import text

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    """建立全部表结构与约束。"""
    from finrecagent.infra.schema import create_schema

    create_schema(op.get_bind(), grants_role=os.getenv("BANK_DB_APP_ROLE", "bank_app"))


def downgrade() -> None:
    """删除本迁移创建的对象。"""
    from finrecagent.infra.tables import metadata

    bind = op.get_bind()
    bind.execute(text("DROP VIEW IF EXISTS v_audit_replay"))
    bind.execute(text("DROP FUNCTION IF EXISTS reject_audit_mutation() CASCADE"))
    metadata.drop_all(bind)
