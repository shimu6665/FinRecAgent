# Phase 0 研究：客户画像接入与审计留痕

**输入**：[spec.md](./spec.md)｜[plan.md](./plan.md)｜[宪法](../../.specify/memory/constitution.md)

本文件把计划中的技术未知项逐条落成决策。所有决策以「不引入宪法未列组件」为前提。

## D-1 审计只追加如何真正不可篡改

- **Decision**：三重保障同时生效。(1) 应用所用库账号仅被授予审计表的 `INSERT`、`SELECT`，
  显式 `REVOKE UPDATE, DELETE, TRUNCATE`；(2) 每张审计表建 `BEFORE UPDATE OR DELETE` 触发器，
  命中即 `RAISE EXCEPTION`；(3) 应用不提供任何删改审计的接口或内部方法，仓库内无 DML 清理脚本。
- **Rationale**：单靠权限无法约束迁移脚本、DBA 与后续新增账号；单靠触发器无法约束 `TRUNCATE`
  与表属主；两者叠加后，绕过需要显式改权限或删触发器，属可审计的异常操作。
- **Alternatives considered**：仅靠应用层「不写删改代码」（评审无法验证，且一次误加即可破坏）；
  独立审计库（需新增实例，超出宪法组件清单）；写入后哈希链（本期无外部锚点，收益有限，
  可作为后续增强，不阻塞 FR-021）。
- **验证**：集成用例以应用账号执行 `UPDATE`、`DELETE`、`TRUNCATE`，三者均须抛错且数据不变。

## D-2 审计与业务写入的一致性

- **Decision**：审计记录与业务记录写入同一个 `bank` 库、同一个事务，事务提交即同时可见；
  审计写入异常直接向上抛出并回滚整个事务，对外返回 `AUDIT_UNAVAILABLE`（HTTP 503）。
- **Rationale**：宪法原则五要求审计失败必须让业务失败（失败关闭），同库同事务是唯一不需要
  引入分布式事务或消息中间件（Kafka 缺失，见宪法附注）就能保证「要么都有、要么都没有」的做法。
- **Alternatives considered**：outbox 表 + 异步投递（宪法附注允许的替身方案，但会引入
  「已成功但审计尚未落库」的窗口，与失败关闭冲突）；独立审计库 + 两阶段提交（组件超范围）。
- **代价与边界**：审计写入会拖慢写请求；以批量插入（单请求内多条审计合并为一次 `INSERT`）
  控制额外开销，目标 p95 增加 ≤ 50ms。

## D-3 摘要与脱敏全文的存储形态

- **Decision**：`summary` 为不超过 512 字符的纯文本；`payload_masked` 为 `jsonb`，保存脱敏后的
  结构化全文；两者同一行写入，任一为空即拒绝写入（对应 FR-020）。
- **Rationale**：摘要用于列表快速浏览与日志对齐，`jsonb` 保留结构便于回放逐字段取证；
  同表同行避免两份数据出现版本错位。
- **Alternatives considered**：全文另存大对象表（回放需二次查询、易错位）；只存摘要
  （无法满足「还原决策上下文」，与 Q5 的取证要求冲突）。

## D-4 摘要生成与脱敏顺序

- **Decision**：先脱敏、再截断生成摘要、再整体做一次明文残留扫描，三步均在写入前同步完成。
- **Rationale**：若先截断再脱敏，截断点可能切断掩码规则导致残留半截明文；先脱敏可保证
  摘要与全文同源同规则。
- **Alternatives considered**：仅在出口脱敏（审计库里仍存明文，违反宪法原则八与十）。

## D-5 明文残留检测

- **Decision**：写入前对序列化后的 `payload_masked` 做两类扫描：18 位身份证正则（含校验位计算）
  与 11 位大陆手机号正则；命中即抛 `SENSITIVE_LEAK_DETECTED`，业务操作失败，并递增
  `audit_sensitive_leak_total` 指标触发告警。
- **Rationale**：模型自由文本与工具返回最容易夹带完整号码，靠字段级脱敏无法覆盖自由文本。
- **Alternatives considered**：只在入口校验（模型输出路径没有入口字段可校验）；人工抽查（不可持续）。
- **已知局限**：正则无法覆盖所有变体（空格分隔、全角），规则表放 `core/masking.py` 集中维护，
  后续可按告警样本扩充；本局限写入 quickstart 的已知限制。

## D-6 判重指纹与掩码存储

- **Decision**：证件号存 `id_card_masked`（仅后四位可见）与 `id_card_fingerprint`
  （`HMAC-SHA256(盐, 规范化证件号)`），指纹建唯一索引；手机号同法存掩码与指纹（指纹不唯一）。
  盐从 `BANK_ID_FINGERPRINT_SALT` 读取，缺失则服务拒绝启动。
- **Rationale**：满足 FR-003 不落明文的同时支撑 FR-004 的重复识别；HMAC 而非裸 SHA256
  可防止低熵空间（证件号可枚举）被彩虹表反推。
- **Alternatives considered**：明文加密列（可逆，一旦密钥泄露即可批量还原，风险更高）；
  仅用姓名+后四位判重（误判率高，见 spec 边界情形「后四位相同的不同客户」）。

## D-7 身份认证与角色

- **Decision**：`Authorization: Bearer <JWT>`，用 JWKS 校验签名与有效期，角色取自签名内 claim
  （`roles` 数组），映射为 `profile_writer`、`reviewer`、`auditor`、`risk_admin` 四类业务角色，
  另有 `service` 主体用于内部审计登记。JWKS 地址与 claim 名经环境变量配置，缺失即拒绝启动。
- **Rationale**：FR-036 要求身份不可自述；JWKS 方案不需要在本服务内保管凭据，符合宪法原则八。
- **Alternatives considered**：自签服务间静态令牌（易扩散、难吊销）；信任网关注入的用户头
  （网关组件 `api-gateway` 在 compose 中不存在，属宪法附注缺口）。
- **风险**：统一认证方尚未提供 JWKS 地址（见 plan 风险 R-4），实现阶段先以可配置桩件驱动契约测试。

## D-8 回放跨在线与归档

- **Decision**：`audit_record` 按月 `RANGE` 分区；归档时 `DETACH PARTITION` 并挂到
  `audit_record_archive` 父表；回放查询走视图 `v_audit_replay`（`UNION ALL` 两父表，
  带 `source_layer` 字面列），按 `occurred_at` 排序分页，返回 `total_count`。
- **Rationale**：原生分区是 PostgreSQL 自带能力，不引入新组件即可实现冷热分层；
  `UNION ALL` 视图让 FR-038 的「跨层无重复无缺失」由数据库保证顺序与去重语义。
- **Alternatives considered**：外部分区管理工具（超范围）；归档导出为文件后离线查（违反 FR-038
  的「系统内可回放」）。

## D-9 时间口径

- **Decision**：所有时间列用 `timestamptz`，以 UTC 写入；对外响应统一 ISO 8601 带 `Z`，
  前端展示时区由调用方处理。请求中的时间范围须带时区偏移，缺失时按 `Asia/Shanghai` 解释并在响应中回显解释结果。
- **Rationale**：回放按时间正序且跨年归档，混用本地时间会在夏令时/时区变更处产生歧义。
- **Alternatives considered**：本地时间存 `timestamp`（跨时区对账出错）。

## D-10 可观测与告警替身

- **Decision**：追踪经 OTLP 上报 `jaeger:4317`（trace 属性只放 `customer_id`、`recommendation_id`、
  `audit_record_id`，禁放业务明文）；指标经 `/metrics` 暴露给 Prometheus（`prometheus.yml`
  已抓取 8000），关键指标：`audit_write_failure_total`、`audit_sensitive_leak_total`、
  `replay_duration_seconds`、`replay_archive_layer_total`。审计写入失败告警以两条互补路径实现：
  应用侧指标 + Prometheus 规则（需补 `rules.yml`）+ Grafana 面板；
  因 `alertmanager` 在 compose 中不存在，通知路由标注「待补齐」。
- **Rationale**：符合宪法「可观测走 OTLP + Prometheus + Grafana」的约束，且不虚构告警能力。
- **Alternatives considered**：在应用内自建邮件/短信告警（引入未列组件与凭据管理风险）。

## D-11 数据访问与迁移

- **Decision**：SQLAlchemy 2.x async + asyncpg，迁移用 Alembic；权限与触发器写在 Alembic
  迁移里，随版本演进可复现。
- **Rationale**：纯库级依赖，不改变已锁定的存储组件；迁移纳入版本控制才能保证「权限收窄」
  在每个环境一致存在。
- **Alternatives considered**：手写 SQL 脚本人工执行（环境间漂移，无法验证 D-1 的第 1 重保障）。

## D-12 本期与缺失组件的边界

- **Decision**：本期实现不依赖 Temporal、Kafka、Celery、OPA、api-gateway、langgraph-orchestrator、
  ontology-service、retrieval-service、mineru-worker、vllm、alertmanager。若后续需要异步补偿，
  按宪法附注取「Postgres 状态表 + 后台任务」替身；策略判定若需外置，取「Python 纯函数 + 配置表」替身。
- **Rationale**：11 个组件在 compose 中均不存在，任何硬依赖都会让本期无法交付。
- **Alternatives considered**：先引入 Kafka 以解耦审计写入（与 D-2 的失败关闭要求冲突，且组件缺失）。

## 未决项（不影响本期开工）

1. 审计保留年限与在线/归档切分窗口由运维与合规给出（spec Assumptions 已兜底「不得删除」）。
2. 统一认证方的 JWKS 地址与角色 claim 命名（D-7 已留环境变量位）。
3. `rules.yml` 与告警路由（R-3），实现阶段补规则文件，通知路由仍属待补齐。
