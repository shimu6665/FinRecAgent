# bank-recommend 部署手册

适用版本：`finrecagent 0.1.0`（特性 001-customer-profile-audit）
编写时间：2026-12-29
配套文档：[README.md](../README.md)、[spec.md](../specs/001-customer-profile-audit/spec.md)、[quickstart.md](../specs/001-customer-profile-audit/quickstart.md)

---

## 1. 部署前必读：当前形态与已知缺口

本仓库的 `docker-compose.yml` **只包含基础设施，不包含应用服务**。应用（FastAPI，8000 端口）
需以独立进程方式部署，这是当前实测状态，不是配置遗漏的笔误。

| 编号 | 缺口 | 对部署的影响 | 处置建议 |
|---|---|---|---|
| R-1 | compose 无应用服务定义 | 8000 端口只在 `prometheus.yml` 里被引用 | 按第 4.5 节用 systemd 或进程管理器托管 |
| R-2 | compose 存在明文口令（postgres `123456`、neo4j `12345678`、MinIO `minioadmin`、Grafana `admin`、ClickHouse `clickhouse`） | 直接上线等同无口令 | 上线前按第 9 节逐项覆盖为环境变量注入 |
| R-3 | `alerting` 指向不存在的 `alertmanager:9093`；`rules.yml` 未被挂载进容器 | 告警规则不会加载，通知无路由 | 见第 6.5 节，当前以 Grafana 面板替代 |
| R-4 | 统一认证方的 JWKS 地址与角色 claim 未定 | 未配置时应用拒绝启动（无开发放行开关） | 由认证方提供后写入 `BANK_JWT_JWKS_URL` |
| R-5 | `prometheus.yml` 抓取目标为硬编码主机 IP `172.23.194.177:8000` | 换机即失效 | 部署时改为实际主机地址或服务名 |
| R-6 | `bank_app` 角色未随迁移创建；迁移只在角色存在时才会授权 | 若先迁移后建角色，列级授权不会生效 | 严格按第 4.4 节顺序执行 |

---

## 2. 环境要求

| 项 | 要求 | 说明 |
|---|---|---|
| 操作系统 | Linux x86_64 | 需支持 Docker 与 systemd |
| Docker | 24+ 与 Compose v2 | `docker compose` 子命令形式 |
| Python | 3.12 | 与 `pyproject.toml` 的 `requires-python` 一致 |
| 包管理 | uv 0.14+ | 用于安装依赖与执行迁移 |
| CPU / 内存 | 建议 8 核 / 16 GB 起 | Neo4j 与 ES 为内存大户，单机全量启动时按 16 GB 规划 |
| 磁盘 | 建议 ≥ 50 GB | 现有数据卷：Neo4j 约 601 MB、Milvus 卷约 125 MB，审计表按日增 100 万条估算需按月扩容 |
| 网络 | 应用需能访问 PostgreSQL 5432；出网可访问 JWKS 地址 | Milvus/ES/Neo4j 本特性暂不使用 |

---

## 3. 组件与端口清单

| 服务 | 镜像 | 端口 | 本特性是否需要 |
|---|---|---|---|
| postgres | `pgvector/pgvector:pg16` | 5432 | **需要**（业务库 `bank`） |
| milvus-standalone | `milvusdb/milvus:v2.6.24` | 19530 / 9091 | 不需要（本期无向量检索） |
| milvus-etcd | `quay.io/coreos/etcd:v3.5.25` | 内部 | 不需要 |
| milvus-minio | `milvusdb/minio:RELEASE.2024-12-18…` | 9000 / 9001 | 不需要 |
| attu | `zilliz/attu:v2.2.8` | 4000 | 不需要 |
| neo4j | `neo4j:enterprise` | 7474 / 7687 | 不需要（需接受 license） |
| es01 | `elasticsearch:8.6.2` | 9200 / 9300 | 不需要（xpack 安全已关闭） |
| redis01 | `redis/redis-stack:latest` | 6379 | 不需要 |
| jaeger | `jaegertracing/all-in-one:1.53` | 16686 / 4317 / 4318 | 可选（配置 `BANK_OTLP_ENDPOINT` 后生效） |
| prometheus | `prom/prometheus:v2.48.0` | 9090 | 可选（指标可被抓取） |
| grafana | `grafana/grafana:10.2.0` | 3000 | 可选（导入 `ops/grafana/audit-health.json`） |
| langfuse-web / worker / ai-gateway | `langfuse/langfuse:4` 等 | 3001 / 3031 | 不需要（本期无模型调用） |
| clickhouse | `clickhouse-server:25.12` | 内部 8123/9000 | 不需要（Langfuse trace 存储） |
| **应用（本仓库）** | 本地 Python 进程 | **8000** | **需要，需手工部署** |

---

## 4. 首次部署

### 4.1 获取代码

```bash
git clone <仓库地址> /opt/bank-recommend
cd /opt/bank-recommend
```

### 4.2 生成并填写 `.env`

`.env` 已被 `.gitignore` 忽略，禁止入库。最小必填集合如下：

```text
# 应用必填（缺失即拒绝启动）
BANK_DB_DSN=postgresql+asyncpg://bank_app:<应用口令>@127.0.0.1:5432/bank
BANK_ID_FINGERPRINT_SALT=<openssl rand -hex 32 的结果，勿轮换>
BANK_JWT_JWKS_URL=<认证方 JWKS 地址>
BANK_JWT_AUDIENCE=bank-recommend
BANK_JWT_ROLES_CLAIM=roles

# 应用可选
BANK_DB_SCHEMA=bank
BANK_OTLP_ENDPOINT=http://127.0.0.1:4318

# compose 覆盖项（用于消除第 9 节的明文口令）
POSTGRES_PASSWORD=<强口令>
NEO4J_AUTH_PASSWORD=<强口令>
MINIO_ROOT_PASSWORD=<强口令>
GRAFANA_ADMIN_PASSWORD=<强口令>
CLICKHOUSE_PASSWORD=<强口令>
LANGFUSE_AI_GATEWAY_SERVICE_KEY=<强口令>
```

生成随机值：

```bash
openssl rand -hex 32
```

> `BANK_ID_FINGERPRINT_SALT` 一旦投入生产**不可轮换**，否则历史判重指纹全部失效、同一客户会被重复建档。请与密钥管理系统一并登记。

### 4.3 启动基础设施

本特性只需关系库：

```bash
docker compose up -d postgres
docker compose ps postgres          # 等待 healthy
```

需要全量环境时再执行 `docker compose up -d`；注意 Neo4j 企业版需接受 license，ES 与 Neo4j 首次启动较慢。

### 4.4 建角色与执行迁移（顺序不可颠倒）

迁移脚本会尝试对 `bank_app` 做列级授权，但**角色不存在时静默跳过**。因此必须先建角色：

```bash
# 以超级用户连接业务库
psql "postgresql://postgres:<超级用户口令>@127.0.0.1:5432/bank" <<'SQL'
CREATE ROLE bank_app LOGIN PASSWORD '<应用口令>';
GRANT CONNECT ON DATABASE bank TO bank_app;
GRANT USAGE ON SCHEMA bank TO bank_app;
SQL
```

再以**属主身份**执行迁移（应用账号没有建表权限，这是刻意的）：

```bash
export BANK_DB_DSN="postgresql+asyncpg://postgres:<超级用户口令>@127.0.0.1:5432/bank"
uv sync
uv run alembic upgrade head
```

迁移完成后核对授权是否落地：

```bash
psql "postgresql://postgres:<超级用户口令>@127.0.0.1:5432/bank" -c "
SELECT grantee, table_name, privilege_type
FROM information_schema.role_table_grants
WHERE grantee = 'bank_app' ORDER BY table_name, privilege_type;"
```

预期：`audit_record` 与 `audit_record_archive` **只有 SELECT（archive）与 SELECT/INSERT（record）**，
不出现 UPDATE / DELETE / TRUNCATE。若出现，立即按第 9 节收权。

### 4.5 启动应用

临时验证：

```bash
export BANK_DB_DSN="postgresql+asyncpg://bank_app:<应用口令>@127.0.0.1:5432/bank"
uv run uvicorn finrecagent.main:app --host 0.0.0.0 --port 8000 --workers 4
```

生产建议用 systemd 托管（示例）：

```ini
[Unit]
Description=bank-recommend API
After=network.target docker.service

[Service]
Type=simple
User=bankrec
WorkingDirectory=/opt/bank-recommend
EnvironmentFile=/opt/bank-recommend/.env
ExecStart=/opt/bank-recommend/.venv/bin/uvicorn finrecagent.main:app \
    --host 127.0.0.1 --port 8000 --workers 4
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
```

注意：生产环境让 uvicorn 只监听 `127.0.0.1`，由前置反向代理对外暴露；应用本身不做 TLS 与限流。

---

## 5. 部署后验证

```bash
# 1) 健康检查：审计通道可用才返回 ok
curl -sS -i http://127.0.0.1:8000/healthz
# 期望 200 {"status":"ok","audit":"ok"}；返回 503 说明审计不可写，业务已被拒绝

# 2) 指标
curl -sS http://127.0.0.1:8000/metrics | grep -E 'audit_write_failure_total|audit_sensitive_leak_total'

# 3) 未带令牌必须被拒（同时写入 authz_denied 审计）
curl -sS -o /dev/null -w '%{http_code}\n' -X POST http://127.0.0.1:8000/api/v1/customers \
  -H 'Content-Type: application/json' -d '{}'
# 期望 403
```

带令牌的功能验证按 [quickstart.md](../specs/001-customer-profile-audit/quickstart.md) 的 V1–V11 逐条执行。
令牌须由认证方按 `BANK_JWT_AUDIENCE` 签发，角色集合为
`profile_writer` / `reviewer` / `auditor` / `risk_admin` / `service`。

首次上线必须先创建一个生效的风险等级映射，否则建档会被拒（`RISK_MAPPING_MISSING`）：

```bash
curl -sS -X POST http://127.0.0.1:8000/api/v1/risk-mappings \
  -H "Authorization: Bearer $RISK_ADMIN_TOKEN" -H 'Content-Type: application/json' \
  -d '{"versionNo":1,"questionnaireVersion":"Q-2026","questionnaireMaxScore":100,
       "bands":[{"min":0,"max":20,"level":"R1"},{"min":20.01,"max":40,"level":"R2"},
                {"min":40.01,"max":60,"level":"R3"},{"min":60.01,"max":80,"level":"R4"},
                {"min":80.01,"max":100,"level":"R5"}],
       "effectiveFrom":"2026-01-01T00:00:00+08:00"}'
# 再用返回的 id 调 /api/v1/risk-mappings/{id}/activate 激活
```

---

## 6. 日常运维

### 6.1 审计分区维护（每月必做）

审计表按月 RANGE 分区，迁移时预建了当年及次年 12 个月。**当前没有调度器自动续建**，
须按月执行，否则次月写入会报 `no partition of relation "audit_record" found`：

```python
# 运维脚本片段（在同一库连接上执行）
from finrecagent.infra.schema import ensure_month_partitions

ensure_month_partitions(connection, months_ahead=12)
```

### 6.2 归档

满保留期的月份迁入归档表（归档表为普通表，采用「搬数据 + 删分区」）：

```python
from finrecagent.infra.schema import archive_month

archive_month(connection, "2026_01")  # 参数为 年_月
```

归档后该月数据仍可通过 `v_audit_replay` 回放，来源层标记为 `archive`。
归档前建议先确认该月无在途写入（历史月份通常已无写入）。

### 6.3 备份与恢复

- 审计与业务同库，**必须整库备份**，不可只备业务表，否则取证链断裂。
- 建议 `pg_dump -Fc bank` 每日一次，异地留存。
- 恢复时注意：审计表挂了禁止 UPDATE/DELETE 的触发器，`pg_restore` 需以属主身份执行，
  且不要尝试先 `DROP` 审计表再重建——这会破坏「只追加」的审计连续性证据。恢复操作本身应留痕归档。

### 6.4 日志

应用日志只记录标识与结果，不含证件号、手机号（有单测 `tests/unit/test_log_redaction.py` 守护）。
排查时用 `correlationId` 串联：接口响应头 `X-Correlation-Id` 与审计记录中的 `correlation_id` 一致。

### 6.5 监控与告警（当前为降级形态）

- `rules.yml` 已有两条规则：`AuditWriteFailure`、`AuditSensitiveLeak`。
- 但 compose 只挂载了 `prometheus.yml`，`rules.yml` 未被容器加载，需在 prometheus 服务增加
  `./rules.yml:/etc/prometheus/rules.yml:ro` 才会生效（属基础设施改动，需变更审批）。
- `alertmanager` 服务不存在，告警无通知路由。当前替代方案：导入
  `ops/grafana/audit-health.json` 到 Grafana（3000 端口），以面板阈值告警。
- 抓取目标 `172.23.194.177:8000` 是硬编码主机 IP，换机必须同步修改 `prometheus.yml`。

---

## 7. 升级与回滚

```bash
# 升级
git pull
uv sync
export BANK_DB_DSN="postgresql+asyncpg://postgres:<超级用户口令>@127.0.0.1:5432/bank"
uv run alembic upgrade head
sudo systemctl restart bank-recommend

# 回滚
uv run alembic downgrade -1        # 仅结构回滚
sudo systemctl restart bank-recommend
```

回滚注意：`0001_initial` 的 downgrade 会删除全部表，**包含审计表**。生产环境禁止直接 downgrade
跨越审计数据，应先冷备并走变更审批；数据回滚不可依赖迁移脚本。

镜像 tag 一律固定（compose 已固定 Milvus、etcd、ES、Prometheus、Grafana、Jaeger 版本），
`redis/redis-stack:latest` 与 `neo4j:enterprise` 是浮动标签，升级前需记录实际 digest。

---

## 8. 故障排查

| 现象 | 可能原因 | 处置 |
|---|---|---|
| `/healthz` 返回 503 `audit: failed` | 审计表不可写 / 连接池耗尽 / 迁移未跑 | 查库连接与 `has_table_privilege(bank_app,'audit_record','INSERT')`；确认迁移已执行 |
| 业务接口 503 `AUDIT_UNAVAILABLE` | 审计写入失败，按失败关闭整体中止 | 这是设计行为，修好审计后重试；不要临时放开写库 |
| 所有接口 403 `FORBIDDEN` | JWKS 不可达 / audience 不匹配 / 角色 claim 名不符 | 校验 `BANK_JWT_JWKS_URL`、`BANK_JWT_AUDIENCE`、`BANK_JWT_ROLES_CLAIM` |
| 建档 400 `RISK_MAPPING_MISSING` | 该问卷版本无生效映射 | 按 5 节创建并 activate 映射 |
| 建档 409 `DUPLICATE_CUSTOMER` | 证件号指纹已存在 | 走更正入口，不要重复建档 |
| 写入报 `no partition of relation "audit_record" found` | 当月分区未创建 | 执行 6.1 的分区续建 |
| 迁移报 `must be owner of table` | 用 `bank_app` 跑了迁移 | 改用属主身份执行 |
| 启动即退出且无日志 | 必填环境变量缺失（`BANK_DB_DSN`/`BANK_ID_FINGERPRINT_SALT`/`BANK_JWT_JWKS_URL`/`BANK_JWT_AUDIENCE`） | 补齐 `.env`；服务不提供默认值兜底，这是刻意设计 |
| 422 `SENSITIVE_LEAK_DETECTED` | 上游把明文证件号/手机号写进了审计负载或摘要 | 修上游脱敏，不要放宽守卫 |

---

## 9. 安全与合规注意事项（上线前必须逐项确认）

1. **明文口令整改**：`docker-compose.yml` 中 postgres、Neo4j、MinIO、Grafana、ClickHouse 的口令
   均为字面量，违反宪法第九条。上线前改为环境变量注入（compose 支持 `${VAR}` 语法），属 R-2。
2. **应用账号最小权限**：应用必须以 `bank_app` 连接，禁止使用 `postgres`；审计表的
   UPDATE/DELETE/TRUNCATE 必须无授权。
3. **Elasticsearch 安全已关闭**（`xpack.security.enabled=false`）：9200 端口不得暴露到不可信网络。
4. **Grafana 默认口令与匿名访问**（`GF_SECURITY_ADMIN_PASSWORD=admin`、`GF_AUTH_ANONYMOUS_ENABLED=true`）：
   生产必须改口令并关闭匿名。
5. **MinIO 默认口令 `minioadmin`**：同上。
6. **Neo4j 企业版 license**：`NEO4J_ACCEPT_LICENSE_AGREEMENT=yes` 已写入 compose，需确认授权合规。
7. **PII 边界**：证件号与手机号只存掩码与加盐指纹；审计负载写入前做明文扫描，命中即拒绝。
8. **不可轮换项**：`BANK_ID_FINGERPRINT_SALT` 与审计数据本身需长期保管，纳入密钥与档案管理。

---

## 10. 待补齐项（需与平台/合规确认后更新本手册）

- 应用服务纳入 compose（R-1），含健康检查、依赖顺序、资源限制。
- alertmanager 部署与通知渠道（R-3）。
- 统一认证方对接细节（JWKS 地址、角色 claim 名、token 有效期）（R-4）。
- 审计保留年限与归档节奏（规格中仍为待定项）。
- 分区续建与归档的定时任务（当前依赖人工执行）。
