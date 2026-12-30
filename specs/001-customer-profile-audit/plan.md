# 实施计划：客户画像接入与审计留痕（FR-01 + FR-06）

**Branch**: `001-customer-profile-audit` | **Date**: 2026-12-29 | **Spec**: [spec.md](./spec.md)

**Note**: 本文件由 `/speckit-plan` 生成，Phase 0 产出 [research.md](./research.md)，Phase 1 产出
[data-model.md](./data-model.md)、[contracts/openapi.yaml](./contracts/openapi.yaml)、
[quickstart.md](./quickstart.md)。任务拆解见后续 `/speckit-tasks`。

## Summary

本期交付两条能力：客户画像的接入、脱敏存储与版本化更正（FR-01），以及覆盖工具调用、模型输出、
人工复核的全量只追加留痕与按客户／推荐／时间范围的决策链路回放（FR-06）。

技术路线：单体 Python 3.12 + FastAPI 服务，全部数据落在宪法锁定的 PostgreSQL 16 单一实例的
`bank` 库中；业务写入与审计写入置于同一数据库事务内，审计表以「存储层权限收窄 + 触发器拦截」
双重保证只追加；审计 = 摘要 + 脱敏全文双写，写入前执行明文残留检测；回放按客户／推荐／时间
三类条件查询，跨在线分区与归档表 UNION 合并。本期不产生向量、图、全文检索写入，也不调用任何
模型，因此不涉及 Milvus／Elasticsearch／Neo4j 与 ai-gateway。

## Technical Context

**Language/Version**: Python 3.12（见 `.python-version` 与 `pyproject.toml` 的 `requires-python >=3.12`）

**Primary Dependencies**: FastAPI + Uvicorn（HTTP，监听 8000）、Pydantic v2（请求/响应模型与配置）、
SQLAlchemy 2.x（async）+ asyncpg（数据库访问）、Alembic（迁移）、PyJWT + cryptography（身份校验）、
httpx（JWKS 拉取）、opentelemetry-sdk + opentelemetry-exporter-otlp（OTLP 追踪）、
prometheus-client（指标）。均为库级依赖，不替代 compose 中的任何组件。

**Storage**: PostgreSQL 16（镜像 `pgvector/pgvector:pg16`，业务库 `bank`）。本期只使用关系能力与
分区表，不写向量列；不涉及 Milvus（向量）、Elasticsearch（全文）、Neo4j（图谱）、Redis（缓存/队列），
因此不存在跨存储双写问题。

**Testing**: pytest + pytest-asyncio + httpx.AsyncClient（接口级）；单元测试不依赖数据库，
涉及分区、权限、触发器的用例在真实 PostgreSQL 上跑（复用 compose 的 `postgres` 服务）。

**Target Platform**: Linux 容器，Python 3.12，服务监听 `0.0.0.0:8000`
（`prometheus.yml` 已按 8000 抓取；但应用服务当前未纳入 `docker-compose.yml`，见风险项 R-1）

**Project Type**: 单体 Web 服务（后端 API），单项目结构

**Performance Goals**: 按 SC-008 与 FR-037 的规模：单推荐标识回放（≤200 条）10 秒内返回完整链路；
单客户标识回放（30 天内 ≤5000 条）30 秒内返回首屏；归档数据回放 2 分钟内返回首屏；
审计写入为业务请求带来的额外延迟 p95 不超过 50ms。

**Constraints**: 写操作与审计同事务、审计失败即整体失败（含读操作）；审计表对应用账号只授予
`INSERT` / `SELECT`；任何响应、日志、trace 属性不得出现明文证件号与手机号；脱敏与明文检测
在写入路径强制；冻结的组件清单以宪法《技术栈与基础设施约束》为准。

**Scale/Scope**: 客户 ≤ 50 万，审计记录日增 ≤ 100 万条，单客户 30 天内 ≤ 5000 条；
本期范围含画像录入／更正／查询、审计登记（工具调用、模型输出、复核）、回放、风险映射表管理。

## Constitution Check

*GATE: 设计前校验通过；设计后在本文件末尾复评。*

| 宪法条款 | 本计划的落地方式 | 结论 |
|---|---|---|
| 一 合规红线不可推断 | 本期不生成任何个股推荐，不涉及推荐输出路径；画像只提供允许风险等级集合 | 通过（不适用） |
| 二 风险披露与适当性必填 | 本期只产出允许集合（FR-013），披露字段由推荐功能消费 | 通过（本期不输出推荐） |
| 三 高风险必须人工复核 | 复核仅做登记（FR-019），阈值判定属推荐功能 | 通过（不适用） |
| 四 风险等级不得越出允许集合 | 允许集合由服务端规则硬编码生成（R1→[R1]…R5→[R1..R5]），不接受外部传入 | 通过 |
| 五 审计只追加 | 应用库账号仅 `INSERT`/`SELECT`；审计表加 `BEFORE UPDATE OR DELETE` 触发器抛异常；无任何删改接口 | 通过 |
| 六 裁判模型供应商隔离 | 本期无模型评测与模型调用 | 通过（不适用） |
| 七 硬约束失败即停 | 本期无 scorer；等价约束体现为「审计写入失败即整体失败」 | 通过 |
| 八 密钥与 PII 边界 | 明文仅存在于请求内存；日志与 trace 统一走脱敏器；禁止打印凭证值 | 通过 |
| 九 凭据可被环境变量覆盖 | 新增配置全部 `os.environ` 注入（DSN、判重盐、JWKS、OTLP 端点）；**compose 存量明文凭据属违规存量，本期只报告不修改**（见风险 R-2） | 有偏差，已记录 |
| 十 入库前脱敏与检索过滤 | 脱敏在入库前完成，写入前做明文残留检测；本期无向量/全文入库 | 通过 |
| 技术栈锁定 | 只用 PostgreSQL 16；不引入 MySQL/MongoDB；不经 ai-gateway 因无模型调用 | 通过 |
| 工作方式（中文、先读后改、最小验证集） | 见「开发与验证门禁」 | 通过 |

结论：无阻断性违规。第九条的偏差为既有基础设施存量，已列入风险与复杂度跟踪，不在本期范围内修复。

## Project Structure

### Documentation (this feature)

```text
specs/001-customer-profile-audit/
├── plan.md              # 本文件
├── research.md          # Phase 0：关键决策与备选方案
├── data-model.md        # Phase 1：实体、字段、约束、状态迁移
├── quickstart.md        # Phase 1：端到端验证指南
├── contracts/
│   └── openapi.yaml     # Phase 1：对外接口契约
├── checklists/
│   └── requirements.md  # 规格质量清单
└── tasks.md             # Phase 2 由 /speckit-tasks 生成
```

### Source Code (repository root)

```text
src/finrecagent/
├── __init__.py          # 既有入口（保持可用，不破坏）
├── main.py              # FastAPI 应用装配、启动与关闭钩子
├── api/
│   ├── deps.py          # 依赖注入：会话、身份、角色校验
│   ├── customers.py     # 画像录入 / 更正 / 查询
│   ├── audit.py         # 工具调用、模型输出、复核登记
│   ├── replay.py        # 回放查询
│   └── risk_mappings.py # 映射表版本管理
├── core/
│   ├── config.py        # 环境变量配置（无默认口令）
│   ├── security.py      # JWT 校验与角色映射
│   ├── masking.py       # 脱敏、明文残留检测、判重指纹
│   ├── errors.py        # 统一错误码（含 AUDIT_UNAVAILABLE）
│   └── time.py          # UTC 时间戳口径
├── domain/
│   ├── models.py        # 领域对象与不变量
│   ├── risk.py          # 得分→等级、等级→允许集合
│   └── services.py      # 画像、审计、回放的应用服务
├── infra/
│   ├── db.py            # 引擎、会话、事务边界
│   ├── tables.py        # SQLAlchemy 表定义（含分区）
│   ├── audit_repo.py    # 只追加写入与回放查询
│   ├── profile_repo.py  # 画像读写
│   └── migrations/      # Alembic 迁移（含权限与触发器脚本）
└── observability/
    ├── tracing.py       # OTLP → Jaeger 4317/4318
    ├── metrics.py       # Prometheus 指标暴露
    └── audit_health.py  # 审计可用性探针与告警指标

tests/
├── contract/            # OpenAPI 契约测试
├── integration/         # 真实 PostgreSQL：权限、触发器、事务、分区回放
└── unit/                # 脱敏、指纹、等级映射、摘要生成
```

**Structure Decision**: 采用单项目结构（Option 1），沿用既有 `src/finrecagent` 布局，
不新建独立包或服务。理由：本期只有一条进程内链路（HTTP → 应用服务 → PostgreSQL），
拆分为多包会引入宪法未要求的部署单元；同时新代码按 `api/core/domain/infra/observability`
分层，为后续推荐功能留出入口而不预建其实现。

## 关键设计决策（摘要，详见 research.md）

1. **审计与业务同库同事务**：审计记录写入 `bank` 库同一事务，提交失败即整体回滚，
   天然满足 FR-022「审计写不进则业务失败」，也避免引入分布式事务与宪法未列的组件。
2. **只追加的三重保障**：库账号权限（仅 INSERT/SELECT）+ 表级触发器（UPDATE/DELETE 抛异常）
   + 应用层不提供删改接口。
3. **摘要 + 脱敏全文双写**：摘要字段截断 512 字符供列表；全文列存脱敏后的完整 JSON 供取证。
4. **写入前明文检测**：对证件号（含校验位校验）与 11 位手机号做正则扫描，命中即拒写并告警，
   防止模型自由文本把完整号码带进审计。
5. **判重用不可逆指纹**：`HMAC-SHA256(盐, 规范化证件号)`，盐经环境变量注入，唯一索引保证不重复建档。
6. **回放跨层合并**：`audit_record` 按月 RANGE 分区；归档分区摘除后挂到归档父表；
   回放走 `UNION ALL` 视图，结果带 `source_layer` 标注在线/归档。
7. **失败关闭覆盖只读**：审计登记与回放查询都要先写审计；写失败即返回 `AUDIT_UNAVAILABLE` 并中止。
8. **身份与角色**：JWT Bearer + JWKS 校验，角色取自带签名 claim，不采信请求体或自定义头。

## 开发与验证门禁

- 变更顺序：先读文件 → 最小改动 → 复用既有抽象（`core/masking.py`、`infra/audit_repo.py` 为唯一入口）。
- 最小验证集：`ruff check`、`ruff format --check`、`mypy --strict src`、`pytest -q`（单元 + 集成）。
- 集成用例必须覆盖：审计表 UPDATE/DELETE 被拒、审计写入失败导致业务回滚、
  并发更正冲突、跨在线与归档回放一致性、明文残留检测拦截。
- 提交前展示完整 diff 并取得批准（AGENT.md 第 14 条）。

## Complexity Tracking

| Violation | Why Needed | Simpler Alternative Rejected Because |
|---|---|---|
| 宪法第九条：`docker-compose.yml` 存量明文凭据（postgres、Neo4j、MinIO、Grafana、ClickHouse） | 这些服务由既有基础设施提供，整改涉及其他模块的部署与连接串 | 本期新增配置一律走环境变量；若顺手改 compose 会跨越本功能范围并影响他人在用环境，按 AGENT.md 第 13 条只报告不动手 |
| 审计表按月分区 + 归档父表 | 日增 100 万条、保留多年，单表会拖垮回放查询 | 单表 + 索引在初期可行，但归档摘除无法实现，FR-038 的跨层回放将退化为全表扫描 |
| 表级触发器 + 权限收窄双保险 | 权限只覆盖应用账号，DBA 误操作仍可破坏审计 | 仅靠权限：迁移脚本或运维账号可绕过，无法证明「不可篡改」 |

## 风险与待补齐

- **R-1 应用服务未纳入 compose**：`docker-compose.yml` 中无 FastAPI 服务定义，
  8000 端口仅在 `prometheus.yml` 被引用。本期不擅自修改 compose（超出功能范围），
  部署形态与依赖顺序列入待补齐，quickstart 以本地进程方式验证。
- **R-2 存量明文凭据**：见上表，待专项整改。
- **R-3 告警链路缺口**：`prometheus.yml` 的 `alerting` 指向 `alertmanager:9093` 但 compose 无该服务；
  本实现已补 `rules.yml`（两条审计规则）与 Grafana 面板 `ops/grafana/audit-health.json`，
  但 compose 仍只挂载 `prometheus.yml` 单文件，`rules.yml` 不会被容器看到；且 `alertmanager`
  本身缺失，告警仍只落到 Grafana 面板，路由能力按宪法附注标注为「待补齐」。
- **R-4 身份提供方未定**：JWKS 地址与角色 claim 名称需由统一认证方提供；未配置时服务拒绝启动
  （不提供「开发模式放行」开关，避免形成绕过审计与鉴权的先例）。

## Constitution Check 复评（Phase 1 设计后）

| 复核项 | 结果 |
|---|---|
| 只追加能力是否被设计削弱（如批量导入接口、数据修正脚本） | 否：无删改接口；迁移脚本仅建表与授权，不含 DML 清理 |
| 数据模型中是否出现明文 PII 列 | 否：仅掩码值、后四位与不可逆指纹 |
| 回放是否引入「查询不留痕」路径 | 否：回放查询自身先写审计，失败即中止 |
| 是否引入宪法未列组件 | 否：仅 PostgreSQL 与库级依赖 |
| 契约是否暴露越权入口 | 否：按 `profile_writer` / `reviewer` / `auditor` / `risk_admin` / `service` 五类主体鉴权 |
| 性能目标是否有可验证路径 | 是：分区 + 三组复合索引 + 分页契约，quickstart 给出验证脚本口径 |

结论：设计后门禁仍通过，无新增违规。
