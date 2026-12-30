"""补授权：回放视图与归档表的查询权限。

0001 的授权清单漏了 `v_audit_replay`，导致业务账号回放时报
`permission denied for view v_audit_replay`。本迁移重放一次授权（幂等），
并同步 `schema.apply_grants` 供全新部署使用。
"""

import os

from alembic import op

revision = "0002_grant_replay_view"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """重放列级与视图级授权。"""
    from finrecagent.infra.schema import apply_grants

    apply_grants(op.get_bind(), role=os.getenv("BANK_DB_APP_ROLE", "bank_app"))


def downgrade() -> None:
    """撤销视图查询权限。"""
    role = os.getenv("BANK_DB_APP_ROLE", "bank_app")
    op.execute(f"REVOKE SELECT ON v_audit_replay FROM {role}")
