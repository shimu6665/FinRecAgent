"""表结构定义（基准见 specs/001-customer-profile-audit/data-model.md）。

全部表不带 schema 前缀，依赖连接上的 search_path；测试会在临时 schema 中建同名对象。
"""

import sqlalchemy as sa
from sqlalchemy.schema import SchemaItem

metadata = sa.MetaData()

customer = sa.Table(
    "customer",
    metadata,
    sa.Column("id", sa.Uuid, primary_key=True, server_default=sa.text("gen_random_uuid()")),
    sa.Column("name", sa.Text, nullable=False),
    sa.Column("id_card_masked", sa.Text, nullable=False),
    sa.Column("id_card_fingerprint", sa.Text, nullable=False),
    sa.Column("phone_masked", sa.Text, nullable=False),
    sa.Column("phone_fingerprint", sa.Text, nullable=False),
    sa.Column("current_profile_version_id", sa.Uuid, nullable=True),
    sa.Column(
        "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
    ),
    sa.CheckConstraint(
        r"id_card_masked ~ '^\*+[0-9]{3}[0-9X]$'", name="ck_customer_id_card_masked"
    ),
    sa.CheckConstraint(r"phone_masked ~ '^\*+[0-9]{4}$'", name="ck_customer_phone_masked"),
    sa.UniqueConstraint("id_card_fingerprint", name="uq_customer_id_card_fingerprint"),
)

sa.Index("ix_customer_phone_fingerprint", customer.c.phone_fingerprint)

risk_mapping_version = sa.Table(
    "risk_mapping_version",
    metadata,
    sa.Column("id", sa.Uuid, primary_key=True, server_default=sa.text("gen_random_uuid()")),
    sa.Column("version_no", sa.Integer, nullable=False),
    sa.Column("status", sa.Text, nullable=False, server_default=sa.text("'draft'")),
    sa.Column("bands", sa.JSON, nullable=False),
    sa.Column("questionnaire_version", sa.Text, nullable=False),
    sa.Column("questionnaire_max_score", sa.Numeric(5, 2), nullable=False),
    sa.Column("effective_from", sa.DateTime(timezone=True), nullable=False),
    sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("created_by", sa.Text, nullable=False),
    sa.CheckConstraint("status IN ('draft','active','retired')", name="ck_mapping_status"),
    sa.UniqueConstraint("version_no", name="uq_mapping_version_no"),
)

sa.Index(
    "uq_mapping_active_per_questionnaire",
    risk_mapping_version.c.questionnaire_version,
    unique=True,
    postgresql_where=risk_mapping_version.c.status == "active",
)

customer_profile_version = sa.Table(
    "customer_profile_version",
    metadata,
    sa.Column("id", sa.Uuid, primary_key=True, server_default=sa.text("gen_random_uuid()")),
    sa.Column("customer_id", sa.Uuid, sa.ForeignKey("customer.id"), nullable=False),
    sa.Column("version_no", sa.Integer, nullable=False),
    sa.Column("questionnaire_score", sa.Numeric(5, 2), nullable=False),
    sa.Column("questionnaire_version", sa.Text, nullable=False),
    sa.Column("risk_level", sa.Text, nullable=False),
    sa.Column(
        "risk_mapping_version_id", sa.Uuid, sa.ForeignKey("risk_mapping_version.id"), nullable=False
    ),
    sa.Column("assessed_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("term_preference", sa.Text, nullable=False),
    sa.Column("income_stability", sa.Text, nullable=False),
    sa.Column("amount_min", sa.Numeric(18, 2), nullable=False),
    sa.Column("amount_max", sa.Numeric(18, 2), nullable=False),
    sa.Column("amount_currency", sa.String(3), nullable=False, server_default=sa.text("'CNY'")),
    sa.Column("allowed_risk_levels", sa.ARRAY(sa.Text), nullable=False),
    sa.Column("operator_id", sa.Text, nullable=False),
    sa.Column("change_reason", sa.Text, nullable=True),
    sa.Column(
        "changed_fields", sa.ARRAY(sa.Text), nullable=False, server_default=sa.text("'{}'::text[]")
    ),
    sa.Column(
        "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
    ),
    sa.Column("is_current", sa.Boolean, nullable=False, server_default=sa.text("true")),
    sa.CheckConstraint("version_no >= 1", name="ck_profile_version_no_positive"),
    sa.CheckConstraint("questionnaire_score >= 0", name="ck_profile_score_non_negative"),
    sa.CheckConstraint("risk_level IN ('R1','R2','R3','R4','R5')", name="ck_profile_risk_level"),
    sa.CheckConstraint(
        "term_preference IN ('short','medium','long','flexible')", name="ck_profile_term_preference"
    ),
    sa.CheckConstraint(
        "income_stability IN ('stable','moderate','unstable')", name="ck_profile_income_stability"
    ),
    sa.CheckConstraint("amount_min >= 0", name="ck_profile_amount_min_non_negative"),
    sa.CheckConstraint("amount_max >= amount_min", name="ck_profile_amount_range"),
    sa.UniqueConstraint("customer_id", "version_no", name="uq_profile_customer_version"),
)

sa.Index(
    "uq_profile_current",
    customer_profile_version.c.customer_id,
    unique=True,
    postgresql_where=customer_profile_version.c.is_current.is_(True),
)
sa.Index(
    "ix_profile_customer_created",
    customer_profile_version.c.customer_id,
    customer_profile_version.c.created_at,
)

# 说明：`change_reason` 与 `changed_fields` 的「首次录入为空、更正时必填」由应用层保证
# （见 domain/services.py 的更正路径），数据库侧只约束其类型与非空，避免首次插入被误拒。


def _audit_table(name: str, *, partitioned: bool) -> sa.Table:
    items: list[SchemaItem] = [
        sa.Column("id", sa.BigInteger, sa.Identity(always=False), nullable=False),
        sa.Column("record_type", sa.Text, nullable=False),
        sa.Column("actor_id", sa.Text, nullable=False),
        sa.Column("actor_role", sa.Text, nullable=False),
        sa.Column("customer_id", sa.Uuid, nullable=True),
        sa.Column("recommendation_id", sa.Text, nullable=True),
        sa.Column("correlation_id", sa.Uuid, nullable=False),
        sa.Column("summary", sa.Text, nullable=False),
        sa.Column("payload_masked", sa.JSON, nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "ingested_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("outcome", sa.Text, nullable=False, server_default=sa.text("'ok'")),
        sa.Column("tool_name", sa.Text, nullable=True),
        sa.Column("model_name", sa.Text, nullable=True),
        sa.Column("model_vendor", sa.Text, nullable=True),
        sa.Column("prompt_tokens", sa.Integer, nullable=True),
        sa.Column("completion_tokens", sa.Integer, nullable=True),
        sa.PrimaryKeyConstraint("id", "occurred_at", name=f"pk_{name}"),
        sa.CheckConstraint(
            "record_type IN ('profile_created','profile_updated','profile_queried','tool_call',"
            "'model_output','manual_review','replay_query','authz_denied')",
            name=f"ck_{name}_record_type",
        ),
        sa.CheckConstraint("outcome IN ('ok','failed','denied')", name=f"ck_{name}_outcome"),
        sa.CheckConstraint("char_length(summary) BETWEEN 1 AND 512", name=f"ck_{name}_summary_len"),
    ]
    if partitioned:
        return sa.Table(name, metadata, *items, postgresql_partition_by="RANGE (occurred_at)")
    return sa.Table(name, metadata, *items)


audit_record = _audit_table("audit_record", partitioned=True)
# 归档表为普通表：归档分区以「搬数据 + 删除分区」方式迁入，
# 避免 ATTACH 时因子分区约束命名与原父表不一致而失败。
audit_record_archive = _audit_table("audit_record_archive", partitioned=False)

for _table in (audit_record, audit_record_archive):
    sa.Index(f"ix_{_table.name}_customer", _table.c.customer_id, _table.c.occurred_at)
    sa.Index(f"ix_{_table.name}_recommendation", _table.c.recommendation_id, _table.c.occurred_at)
    sa.Index(f"ix_{_table.name}_correlation", _table.c.correlation_id)
    sa.Index(f"ix_{_table.name}_occurred", _table.c.occurred_at)
    sa.Index(f"ix_{_table.name}_type", _table.c.record_type, _table.c.occurred_at)
