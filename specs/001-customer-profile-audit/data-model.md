# Phase 1 数据模型：客户画像接入与审计留痕

**来源**：[spec.md](./spec.md) 关键实体与 FR-001～FR-038｜[research.md](./research.md) 决策 D-1～D-11

数据库：PostgreSQL 16，业务库 `bank`，全部表置于 schema `bank`。时间列统一 `timestamptz`（UTC）。
本模型不含任何明文证件号、手机号列（宪法原则八、十）。

## 1. 客户（`bank.customer`）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | `uuid` | PK，默认 `gen_random_uuid()` | 客户标识，对外只读（FR-004） |
| `name` | `text` | NOT NULL，长度 1–64 | 姓名，不参与判重 |
| `id_card_masked` | `text` | NOT NULL | 形如 `**************1234`，仅后四位可读（FR-003） |
| `id_card_fingerprint` | `text` | NOT NULL，UNIQUE | `HMAC-SHA256(盐, 规范化证件号)`（D-6） |
| `phone_masked` | `text` | NOT NULL | 形如 `*******1234`（FR-003） |
| `phone_fingerprint` | `text` | NOT NULL，普通索引 | 手机号取证比对用，不建唯一约束 |
| `current_profile_version_id` | `uuid` | REFERENCES `customer_profile_version(id)` | 当前生效版本，由更正操作维护 |
| `created_at` | `timestamptz` | NOT NULL DEFAULT `now()` | |

索引：`uq_customer_id_card_fingerprint`（唯一）、`ix_customer_phone_fingerprint`。
不变量：`id_card_masked` 必须匹配 `^\*+[0-9]{3}[0-9X]$`（末位可能是 X）；`phone_masked` 必须匹配 `^\*{7}[0-9]{4}$`（约束检查）。

## 2. 客户画像版本（`bank.customer_profile_version`）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | `uuid` | PK | 版本标识 |
| `customer_id` | `uuid` | NOT NULL，FK → `customer.id` | |
| `version_no` | `integer` | NOT NULL，≥1，`UNIQUE(customer_id, version_no)` | 从 1 递增 |
| `questionnaire_score` | `numeric(5,2)` | NOT NULL，≥0 | 问卷得分 |
| `questionnaire_version` | `text` | NOT NULL | 问卷版本标识 |
| `risk_level` | `text` | NOT NULL，CHECK IN ('R1','R2','R3','R4','R5') | 由服务端计算写入（FR-006、FR-007） |
| `risk_mapping_version_id` | `uuid` | NOT NULL，FK → `risk_mapping_version.id` | 计算依据版本（FR-009） |
| `assessed_at` | `timestamptz` | NOT NULL | 测评时间 |
| `term_preference` | `text` | NOT NULL，CHECK 枚举（见下） | 期限偏好 |
| `income_stability` | `text` | NOT NULL，CHECK 枚举 | 收入稳定性 |
| `amount_min` | `numeric(18,2)` | NOT NULL，≥0 | 可投金额下限 |
| `amount_max` | `numeric(18,2)` | NOT NULL，`CHECK (amount_max >= amount_min)` | 上限（FR-012） |
| `amount_currency` | `char(3)` | NOT NULL，默认 `CNY` | 币种 |
| `allowed_risk_levels` | `text[]` | NOT NULL | 服务端按规则生成（FR-013），不接受外部写入 |
| `operator_id` | `text` | NOT NULL | 操作人（来自认证身份，FR-036） |
| `change_reason` | `text` | 首次录入为空，更正时 NOT NULL | 更正原因（FR-014） |
| `changed_fields` | `text[]` | NOT NULL，首次录入为空数组，更正时非空 | 本次更正涉及的字段名清单（FR-014） |
| `created_at` | `timestamptz` | NOT NULL DEFAULT `now()` | |
| `is_current` | `boolean` | NOT NULL DEFAULT `true` | 配合部分唯一索引 |

枚举取值：`term_preference ∈ {short, medium, long, flexible}`；
`income_stability ∈ {stable, moderate, unstable}`。

索引：`uq_profile_customer_version`、`uq_profile_current`（`UNIQUE(customer_id) WHERE is_current`，
用于并发更正冲突检测，spec 边界情形「并发更正」）、`ix_profile_customer_created`。

允许集合推导（`domain/risk.py` 唯一实现，禁止各处重写）：

```text
R1 → [R1]；R2 → [R1,R2]；R3 → [R1,R2,R3]；R4 → [R1,R2,R3,R4]；R5 → [R1..R5]
```

## 3. 风险等级映射版本（`bank.risk_mapping_version`）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | `uuid` | PK | |
| `version_no` | `integer` | NOT NULL，UNIQUE | 业务版本号 |
| `status` | `text` | NOT NULL，CHECK IN ('draft','active','retired') | 状态机见下 |
| `bands` | `jsonb` | NOT NULL | `[{"min":0,"max":20,"level":"R1"}, …]`，区间须连续且无缝无叠 |
| `questionnaire_version` | `text` | NOT NULL | 该映射适用的问卷版本 |
| `effective_from` | `timestamptz` | NOT NULL | 生效时间 |
| `retired_at` | `timestamptz` | NULL | 停用时间 |
| `created_by` | `text` | NOT NULL | 配置方身份 |

约束：同一 `questionnaire_version` 下 `status='active'` 的记录至多一条（部分唯一索引）。
`bands` 的服务端校验：覆盖 `[0, 满分]`、区间不重叠、等级取自 R1–R5。
（FR-008：无 `active` 版本时测评录入必须失败。）

## 4. 审计记录（`bank.audit_record`，按月 RANGE 分区）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | `bigserial` | PK（含 `occurred_at` 组成复合主键） | |
| `record_type` | `text` | NOT NULL，CHECK IN ('profile_created','profile_updated','profile_queried','tool_call','model_output','manual_review','replay_query','authz_denied') | 类别（FR-028） |
| `actor_id` | `text` | NOT NULL | 操作主体（FR-036） |
| `actor_role` | `text` | NOT NULL | `profile_writer` / `reviewer` / `auditor` / `risk_admin` / `service` |
| `customer_id` | `uuid` | NULL | 关联客户 |
| `recommendation_id` | `text` | NULL | 关联推荐 |
| `correlation_id` | `uuid` | NOT NULL | 链路标识（同一请求内多条记录共用） |
| `summary` | `text` | NOT NULL，长度 1–512 | 列表摘要（FR-020） |
| `payload_masked` | `jsonb` | NOT NULL | 脱敏全文（FR-020），写入前扫描明文（FR-024） |
| `occurred_at` | `timestamptz` | NOT NULL | 业务发生时间 |
| `ingested_at` | `timestamptz` | NOT NULL DEFAULT `now()` | 入库时间 |
| `outcome` | `text` | NOT NULL，CHECK IN ('ok','failed','denied') | 用于识别「有审计无业务结果」（spec 边界情形） |
| `tool_name` / `model_name` / `model_vendor` / `prompt_tokens` / `completion_tokens` | `text` / `text` / `text` / `integer` / `integer` | 按 `record_type` 条件必填 | 便于按类型查询而不解析 JSON |

`manual_review` 的 `payload_masked` 固定包含 `reviewer_id`、`conclusion ∈ {approve,reject,need_more}`、
`comment`、`reviewed_at`（FR-019）。
`tool_call` 的 `payload_masked` 固定包含 `params_masked`、`result_masked`（FR-017）。
`model_output` 的 `payload_masked` 固定包含 `prompt_masked`、`output_masked`，并冗余 `model_name`、
`model_vendor`、`prompt_tokens`、`completion_tokens` 到独立列（FR-018）。
`replay_query` 的 `payload_masked` 固定包含查询条件与返回条数（FR-029）。

索引：`(customer_id, occurred_at)`、`(recommendation_id, occurred_at)`、`(correlation_id)`、
`(occurred_at)`、`(record_type, occurred_at)`。

分区：创建时预建当年及次年 12 个月分区，`infra.schema.archive_month` 提供按月迁移的运维函数（FR-038）。

## 5. 归档审计（`bank.audit_record_archive`）

结构列与 `audit_record` 一致，但**不分区**：归档以「把分区数据搬入归档表 + 删除该分区」实现，
而非 `ATTACH PARTITION`——子分区由在线父表创建，其约束命名（`ck_audit_record_*`）与归档父表
（`ck_audit_record_archive_*`）不一致，直接挂载会报 `child table is missing constraint`。
不接收业务写入；同样挂只追加触发器。权限：`bank_app` 仅 `SELECT`（无 `INSERT`/`UPDATE`/`DELETE`）。

## 6. 回放视图（`bank.v_audit_replay`）

```sql
CREATE VIEW bank.v_audit_replay AS
SELECT a.*, 'online'::text AS source_layer FROM bank.audit_record a
UNION ALL
SELECT b.*, 'archive'::text AS source_layer FROM bank.audit_record_archive b;
```

契约返回 `source_layer` 与 `total_count`（FR-038、SC-013）。

## 7. 审计写入触发链路（无独立表）

FR-014/016 的「画像录入与查询也需留痕」通过 `audit_record` 的 `record_type` 表达，
不额外建表：`profile_created` / `profile_updated` / `profile_queried`。
「回放查询记录」同为 `replay_query`。理由：单一事实表可保证时间序与回放顺序一致，
避免多表合并带来的重复与缺漏（对应 FR-028 的类别标注）。

## 8. 状态与生命周期

客户画像版本：

```text
(无) --录入--> v1(is_current)
v1 --更正--> v1(is_current=false) + v2(is_current=true)
并发更正: 两请求都尝试置 is_current → 部分唯一索引冲突 → 后到者返回 409 PROFILE_VERSION_CONFLICT
```

映射版本：

```text
draft --activate--> active --retire--> retired
约束: 同一问卷版本至多一个 active；retired 不可再激活（需新建版本）
已生成的画像版本固守其 risk_mapping_version_id，映射变更不回算（FR-009）
```

审计记录：只有 `INSERT`，无状态迁移；归档仅改变物理位置（`source_layer`），逻辑内容不变。

## 9. 权限矩阵（`bank_app` 角色）

| 表 | SELECT | INSERT | UPDATE | DELETE | TRUNCATE |
|---|---|---|---|---|---|
| `customer` | ✓ | ✓ | ✓（仅 `current_profile_version_id`） | ✗ | ✗ |
| `customer_profile_version` | ✓ | ✓ | ✓（仅 `is_current`） | ✗ | ✗ |
| `risk_mapping_version` | ✓ | ✓ | ✓（仅 `status`/`retired_at`） | ✗ | ✗ |
| `audit_record` | ✓ | ✓ | ✗ | ✗ | ✗ |
| `audit_record_archive` | ✓ | ✗ | ✗ | ✗ | ✗ |
| `v_audit_replay`（视图） | ✓ | — | — | — | — |
审计表另加 `BEFORE UPDATE OR DELETE` 触发器，对表属主同样生效（D-1）。
`customer_profile_version` 与 `risk_mapping_version` 的列级授权通过列权限实现，
禁止整表 `UPDATE`。

## 10. 需求追溯

| 需求 | 落点 |
|---|---|
| FR-001/002/003 | `customer` 列约束 + `core/masking.py` 校验与掩码 |
| FR-004 | `id_card_fingerprint` 唯一索引 |
| FR-005～FR-010 | `customer_profile_version` 计算列 + `risk_mapping_version` 校验 |
| FR-011/012 | 投资偏好列与 `amount_max >= amount_min` 检查 |
| FR-013 | `allowed_risk_levels` 由 `domain/risk.py` 生成 |
| FR-014/015 | `version_no` + `is_current` + 部分唯一索引 + `changed_fields` |
| FR-016/017/018/019 | `audit_record.record_type` 四类 + 列级必填 |
| FR-020 | `summary` + `payload_masked` 同行非空 |
| FR-021 | 权限矩阵 + 触发器（D-1） |
| FR-022/023 | 同事务写入 + `AUDIT_UNAVAILABLE` + 指标告警 |
| FR-024 | 写入前明文扫描（D-5） |
| FR-025～FR-030 | `v_audit_replay` + 索引 + `replay_query` 记录 |
| FR-035/036 | `actor_role` 列 + JWT claim 映射（D-7） |
| FR-037/038 | 分区 + 归档父表 + 跨层视图 |
