"""DDL 组装：建表、按月分区、回放视图、只追加触发器与权限收窄。

本模块为同步实现，供 Alembic 迁移直接调用；测试通过 `conn.run_sync(...)` 复用同一实现，
保证「迁移建出来的东西」与「测试验证的东西」一致。
所有语句不带 schema 前缀，依赖连接的 search_path。
"""

from datetime import UTC, date, datetime, timedelta

from sqlalchemy import Connection, text

from finrecagent.infra.tables import audit_record, audit_record_archive, metadata

_AUDIT_PARENTS = (audit_record.name, audit_record_archive.name)

_TRIGGER_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION reject_audit_mutation() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '审计记录只允许追加，禁止 % 操作（表 %）', TG_OP, TG_TABLE_NAME
        USING ERRCODE = '42501';
END;
$$;
"""

_VIEW_SQL = """
CREATE OR REPLACE VIEW v_audit_replay AS
SELECT a.*, 'online'::text AS source_layer FROM audit_record a
UNION ALL
SELECT b.*, 'archive'::text AS source_layer FROM audit_record_archive b;
"""

_GRANT_TEMPLATE = """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN
        EXECUTE 'GRANT USAGE ON SCHEMA ' || current_schema() || ' TO {role}';
        EXECUTE 'GRANT SELECT, INSERT ON customer TO {role}';
        EXECUTE 'GRANT UPDATE (current_profile_version_id) ON customer TO {role}';
        EXECUTE 'GRANT SELECT, INSERT ON customer_profile_version TO {role}';
        EXECUTE 'GRANT UPDATE (is_current) ON customer_profile_version TO {role}';
        EXECUTE 'GRANT SELECT, INSERT ON risk_mapping_version TO {role}';
        EXECUTE 'GRANT UPDATE (status, retired_at) ON risk_mapping_version TO {role}';
        EXECUTE 'GRANT SELECT, INSERT ON audit_record TO {role}';
        EXECUTE 'GRANT SELECT ON audit_record_archive TO {role}';
        EXECUTE 'GRANT SELECT ON v_audit_replay TO {role}';
        EXECUTE 'GRANT USAGE ON ALL SEQUENCES IN SCHEMA ' || current_schema() || ' TO {role}';
        EXECUTE 'REVOKE UPDATE, DELETE, TRUNCATE ON audit_record, audit_record_archive FROM {role}';
    END IF;
END;
$$;
"""


def _month_starts(months_ahead: int) -> list[date]:
    first = datetime.now(tz=UTC).date().replace(day=1)
    return [
        (first + timedelta(days=31 * offset)).replace(day=1) for offset in range(months_ahead + 1)
    ]


def create_table_objects(conn: Connection) -> None:
    """创建全部表与索引（含分区父表）。"""
    metadata.create_all(conn)


def ensure_month_partitions(conn: Connection, months_ahead: int = 12) -> None:
    """为在线审计表预建未来若干月的分区，已存在则跳过。

    归档父表不预建分区：归档分区一律由 `archive_month` 从在线端摘除后挂载，
    预先建同名分区会导致 ATTACH 时区间重叠。
    """
    starts = _month_starts(months_ahead)
    for index, start in enumerate(starts):
        end = (
            starts[index + 1]
            if index + 1 < len(starts)
            else (start + timedelta(days=32)).replace(day=1)
        )
        name = f"{audit_record.name}_p{start.strftime('%Y_%m')}"
        conn.execute(
            text(
                f'CREATE TABLE IF NOT EXISTS "{name}" PARTITION OF "{audit_record.name}" '
                f"FOR VALUES FROM ('{start.isoformat()}') TO ('{end.isoformat()}')"
            )
        )


def create_guards(conn: Connection) -> None:
    """创建只追加触发器与回放视图（逐条执行，兼容 asyncpg 的单语句限制）。"""
    conn.execute(text(_TRIGGER_FUNCTION_SQL))
    for parent in _AUDIT_PARENTS:
        conn.execute(text(f'DROP TRIGGER IF EXISTS trg_{parent}_no_mutation ON "{parent}"'))
        conn.execute(
            text(
                f'CREATE TRIGGER trg_{parent}_no_mutation BEFORE UPDATE OR DELETE ON "{parent}" '
                "FOR EACH ROW EXECUTE FUNCTION reject_audit_mutation()"
            )
        )
        conn.execute(text(f'DROP TRIGGER IF EXISTS trg_{parent}_no_truncate ON "{parent}"'))
        conn.execute(
            text(
                f'CREATE TRIGGER trg_{parent}_no_truncate BEFORE TRUNCATE ON "{parent}" '
                "FOR EACH STATEMENT EXECUTE FUNCTION reject_audit_mutation()"
            )
        )
    conn.execute(text(_VIEW_SQL))


def apply_grants(conn: Connection, role: str = "bank_app") -> None:
    """按 data-model 权限矩阵收窄业务账号权限；角色不存在时静默跳过。"""
    if not role.isidentifier():
        raise ValueError("角色名不合法")
    conn.execute(text(_GRANT_TEMPLATE.format(role=role)))


def create_schema(
    conn: Connection, *, months_ahead: int = 12, grants_role: str | None = "bank_app"
) -> None:
    """完整建库流程：建表 → 分区 → 触发器与视图 → 授权。"""
    create_table_objects(conn)
    ensure_month_partitions(conn, months_ahead=months_ahead)
    create_guards(conn)
    if grants_role:
        apply_grants(conn, role=grants_role)


def archive_month(conn: Connection, month: str, *, parent: str = "audit_record") -> str:
    """把某月分区迁入归档表并删除该分区，返回分区名。

    month 形如 `2026_12`。归档表是普通表，采用「搬数据 + 删除分区」而非 ATTACH，
    避免子分区约束命名与原父表不一致导致挂载失败；归档后记录仍参与回放视图。
    """
    digits = month.replace("_", "")
    if len(month) != 7 or month[4] != "_" or not digits.isdigit():
        raise ValueError(f"月份参数不合法：{month}")
    name = f"{parent}_p{month}"
    columns = ", ".join(column.name for column in audit_record.columns)
    conn.execute(
        text(f'INSERT INTO "audit_record_archive" ({columns}) SELECT {columns} FROM "{name}"')
    )
    conn.execute(text(f'DROP TABLE "{name}"'))
    return name
