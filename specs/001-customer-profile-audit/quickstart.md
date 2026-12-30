# 快速验证指南：客户画像接入与审计留痕

**用途**：证明 FR-01（画像接入与脱敏）与 FR-06（留痕与回放）在真实环境端到端可用。
契约见 [contracts/openapi.yaml](./contracts/openapi.yaml)，表结构见 [data-model.md](./data-model.md)，
关键决策见 [research.md](./research.md)。本文件只做验证，不承载实现细节。

## 1. 前置条件

| 项 | 要求 | 现状 |
|---|---|---|
| PostgreSQL 16 | compose 中 `postgres` 服务，库 `bank`，端口 5432 | 已具备 |
| Python | 3.12（见 `.python-version`） | 已具备 |
| 应用服务 | 监听 8000 | **未纳入 compose（R-1）**，本指南以本地进程验证 |
| 身份 | JWT 签发方与 JWKS 地址 | **未提供（R-4）**，验证阶段用测试签发器生成 |

环境变量（全部必填，缺失则服务拒绝启动；不得使用明文兜底）：

```text
BANK_DB_DSN=postgresql+asyncpg://<用户>:<口令>@localhost:5432/bank
BANK_ID_FINGERPRINT_SALT=<至少 32 字节随机值>
BANK_JWT_JWKS_URL=<JWKS 地址>
BANK_JWT_AUDIENCE=<期望受众>
BANK_JWT_ROLES_CLAIM=roles
BANK_OTLP_ENDPOINT=http://localhost:4317
BANK_ENV=local
```

## 2. 启动与初始化

```bash
# 1) 起基础设施（只用其中的 postgres，其余服务与本功能无关）
docker compose up -d postgres

# 2) 安装依赖并执行迁移（含审计表权限收窄与触发器）
uv sync
uv run alembic upgrade head

# 3) 启动服务
uv run uvicorn finrecagent.main:app --host 0.0.0.0 --port 8000
```

健康检查：`curl -s localhost:8000/healthz` 应返回 `{"status":"ok","audit":"ok"}`；
若审计表不可写，`audit` 字段须为 `failed` 且整体返回 503（FR-022）。

## 3. 验证场景

以下场景与成功标准一一对应，可用 `tests/integration/` 下的用例自动化执行，
也可按契约手工执行。所有示例的身份均由测试签发器生成，携带对应 `roles`。

### V1 画像录入与脱敏（SC-001、SC-002）

1. 以 `profile_writer` 调用 `POST /api/v1/customers`，提交姓名、证件号、手机号、问卷得分与投资偏好。
2. 期望：`201`，响应中 `idCardMasked` 为 `**************1234` 形态、`phoneMasked` 为 `*******1234`；
   数据库 `select id_card_masked, phone_masked from bank.customer` 中不存在明文。
3. 期望：`allowedRiskLevels` 与风险等级严格符合 `R{n} → [R1..Rn]`。

### V2 等级必须由系统计算（SC-003、SC-004）

1. 在请求体中额外传 `riskLevel` → 期望 `422 RISK_LEVEL_NOT_ACCEPTED`。
2. 未激活任何映射版本时提交测评 → 期望 `400`，错误码为映射缺失相关提示，且不产生客户记录。

### V3 重复建档（FR-004）

同一证件号再次提交 → 期望 `409 DUPLICATE_CUSTOMER`，响应含既有 `customerId`。

### V4 更正与历史版本（FR-014、FR-015）

1. 以 `profile_writer` 调用 `POST /api/v1/customers/{id}/profile-versions`，仅改可投金额并填 `changeReason`。
2. 期望：`201`，`versionNo` 递增；随后 `GET .../profile?versionNo=1` 仍可读到旧版本。
3. 并发提交两次更正 → 其一成功，另一个返回 `409 PROFILE_VERSION_CONFLICT`。

### V5 留痕完整性（SC-005、FR-020）

1. 依次触发画像查询、工具调用登记、模型输出登记、复核登记。
2. 期望：每条登记返回 `auditId`；`summary` 非空且不超 512 字符；`payloadMasked` 结构化可读。
3. 期望：`select record_type, count(*) from bank.audit_record group by 1` 覆盖四类记录。

### V6 只追加不可篡改（SC-006、FR-021）

以应用库账号直连执行：

```sql
UPDATE bank.audit_record SET summary = 'x';          -- 期望：权限拒绝或触发器异常
DELETE FROM bank.audit_record;                        -- 期望：同上
TRUNCATE bank.audit_record;                           -- 期望：同上
```

期望：三条语句全部失败，且 `select count(*)` 前后一致。

### V7 失败关闭覆盖写与读（SC-007、FR-022）

1. 停掉或锁定审计表（例如撤回收件表的 `INSERT` 权限），再调用建档接口 → 期望 `503 AUDIT_UNAVAILABLE`，
   且 `bank.customer` 无新增行（事务回滚）。
2. 同一状态下调用 `GET /api/v1/audit/replay` → 期望同样 `503`，不得返回未留痕的结果。
3. 恢复权限后重试 → 期望成功，且期间无「补录」记录产生。

### V8 明文残留拦截（FR-024、SC-010）

构造一条工具调用登记，其 `resultMasked` 内含完整 18 位证件号或 11 位手机号 →
期望 `422 SENSITIVE_LEAK_DETECTED`，无记录写入，`audit_sensitive_leak_total` 指标递增。

### V9 回放三类条件（SC-008、SC-009、FR-025～FR-030）

1. 按 `recommendationId` 回放 → 期望链路闭合、`occurredAt` 正序、`sourceLayer=online`。
2. 按 `customerId` 回放 30 天 → 期望首屏 30 秒内返回，`totalCount` 与逐页拼接一致。
3. `from > to` → 期望 `400 INVALID_TIME_RANGE`。
4. 不存在的 `customerId` → 期望 `404 CUSTOMER_NOT_FOUND`（而非空数组）。
5. 每次回放后，`bank.audit_record` 新增一条 `replay_query`。

### V10 归档跨层回放（SC-013、FR-038）

1. 用运维函数将一个历史月份分区 `DETACH` 到 `bank.audit_record_archive`。
2. 以跨该月份的时间范围回放 → 期望结果含 `sourceLayer=archive` 的条目，拼接后无重复、无缺失，
   且 2 分钟内返回首屏。

### V11 越权（SC-012、FR-035）

以 `reviewer` 身份调用回放接口 → 期望 `403 FORBIDDEN`，并新增一条 `authz_denied` 审计记录。

## 4. 最小验证集（提交前必须全绿）

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy --strict src
uv run pytest -q
```

## 5. 已知限制与待补齐（验证时不要当作缺陷）

- **R-1**：应用服务未纳入 `docker-compose.yml`，本指南以本地进程验证；容器化部署待补齐。
- **R-2**：`docker-compose.yml` 存量明文凭据属违规存量，本期不修改，只用环境变量注入新配置。
- **R-3**：`prometheus.yml` 的 `alerting` 指向不存在的 `alertmanager:9093`，且 `rules.yml` 缺失；
  验证告警替身时只校验应用侧指标（`audit_write_failure_total` 等）与 Grafana 面板，通知路由待补齐。
- **R-4**：JWKS 地址未定，验证阶段使用测试签发器；生产接入统一认证后须重跑 V11。
- **D-5 局限**：明文检测基于证件号与手机号正则，全角、分隔符插入等变体可能漏检；
  验证时若发现漏检样本，应补入 `core/masking.py` 的规则表并新增用例。
- **范围外**：推荐生成、披露文案、客户删除、更正审批流、客户归属级数据可见范围均不在本期，
  相关验证项不应出现在本功能的验收清单中。
