---

description: "Task list for 客户画像接入与审计留痕（FR-01 + FR-06）"
---

# Tasks: 客户画像接入与审计留痕（FR-01 + FR-06）

**Input**: [spec.md](./spec.md)｜[plan.md](./plan.md)｜[research.md](./research.md)｜[data-model.md](./data-model.md)｜[contracts/openapi.yaml](./contracts/openapi.yaml)｜[quickstart.md](./quickstart.md)

**Prerequisites**: plan.md（必需）、spec.md（用户故事来源）、data-model.md（字段约束基准）、contracts/、research.md

**Tests**: 包含测试任务。依据 AGENT.md 第 15 条「没跑过测试不算完成」与 plan.md「开发与验证门禁」，
本功能不按 TDD 顺序先写测试，但实现与测试必须同批交付，且测试须覆盖 quickstart 的 V1–V11。

**Organization**: 按用户故事分组，三个故事均可独立实现与独立验收。

## Format: `[ID] [P?] [Story] Description`

- **[P]**: 可并行（不同文件、无未完成依赖）
- **[Story]**: 所属用户故事（US1 / US2 / US3）
- 每条任务含确切文件路径

## Path Conventions

单项目结构：`src/finrecagent/`、`tests/`（与 plan.md 的 Structure Decision 一致）。
字段约束一律以 [data-model.md](./data-model.md) 为准，任务中只引用 `实体.字段`，不重复抄写约束。

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: 依赖、目录、工具链与本地配置，为所有故事提供可运行骨架。

- [X] T001 在 `pyproject.toml` 声明运行依赖（fastapi、uvicorn、pydantic、pydantic-settings、sqlalchemy、asyncpg、alembic、pyjwt、cryptography、httpx、opentelemetry-sdk、opentelemetry-exporter-otlp、prometheus-client）与开发依赖（pytest、pytest-asyncio、ruff、mypy），不引入宪法未列组件
- [X] T002 [P] 建立目录骨架 `src/finrecagent/{api,core,domain,infra,observability}/` 与 `tests/{unit,integration,contract,support}/`，各含 `__init__.py`
- [X] T003 [P] 配置 `ruff`（lint + format）与 `mypy --strict` 于 `pyproject.toml`，目标目录 `src`
- [X] T004 [P] 配置 `pytest`（`asyncio_mode=auto`、注册 `integration` 标记、集成用例读 `BANK_TEST_DSN`）于 `pyproject.toml`
- [X] T005 实现 `src/finrecagent/core/config.py`：仅从环境变量读取 `BANK_DB_DSN`、`BANK_ID_FINGERPRINT_SALT`、`BANK_JWT_JWKS_URL`、`BANK_JWT_AUDIENCE`、`BANK_JWT_ROLES_CLAIM`、`BANK_OTLP_ENDPOINT`、`BANK_ENV`，缺失即抛出启动错误，无任何明文兜底（宪法第九条、research D-7）
- [X] T006 [P] 实现 `tests/support/jwt_issuer.py`：本地生成 JWT 与 JWKS 的测试签发器，替代未定的统一认证方（plan 风险 R-4）
- [X] T007 [P] 实现 `tests/support/db.py`：基于 `BANK_TEST_DSN` 的引擎与用例级事务回滚夹具，供集成测试复用
- [X] T008 在 `README.md` 补充本地启动前置说明（依赖 postgres 服务、必需环境变量清单），不写实现细节

**Checkpoint**: `uv run python -c "import finrecagent"` 通过，`ruff`/`mypy` 空跑通过。

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: 表结构、迁移、权限与触发器、鉴权、事务边界、脱敏与审计写入通道。全部故事共享。

**⚠️ CRITICAL**: 本阶段完成前，任何用户故事都不得开工。

- [X] T009 在 `src/finrecagent/infra/tables.py` 定义 `customer`（含 `customer.id_card_fingerprint` 唯一索引、`customer.phone_fingerprint` 普通索引，以及 `customer.id_card_masked`、`customer.phone_masked` 的格式 CHECK，见 data-model.md）
- [X] T010 在 `src/finrecagent/infra/tables.py` 定义 `customer_profile_version`（含 `customer_profile_version.amount_max >= amount_min` 检查、`risk_level` 枚举 CHECK、`allowed_risk_levels`、`is_current` 部分唯一索引、`customer_profile_version.changed_fields` 与 `customer_profile_version.change_reason` 的更正必填约束，见 data-model.md）
- [X] T011 在 `src/finrecagent/infra/tables.py` 定义 `risk_mapping_version`（含 `status` 状态枚举、`bands` jsonb、同问卷版本仅一个 `active` 的部分唯一索引，见 data-model.md）
- [X] T012 在 `src/finrecagent/infra/tables.py` 定义 `audit_record` 按月 RANGE 分区表与 `audit_record_archive` 父表（含 `audit_record.summary` 长度 CHECK、`record_type`/`outcome` 枚举、`payload_masked` jsonb、`audit_record.correlation_id` 非空，见 data-model.md）
- [X] T013 在 `src/finrecagent/infra/migrations/` 编写 Alembic 初始迁移：建表、预建当年与次年分区、创建 `v_audit_replay` 视图
- [X] T014 在 `src/finrecagent/infra/migrations/` 编写授权迁移：`bank_app` 对 `audit_record`、`audit_record_archive` 仅 `SELECT`/`INSERT`（归档仅 `SELECT`），`REVOKE UPDATE, DELETE, TRUNCATE`，并按 data-model.md 权限矩阵收敛 `customer`、`customer_profile_version`、`risk_mapping_version` 的列级写权限
- [X] T015 在 `src/finrecagent/infra/migrations/` 编写触发器迁移：对审计两表建 `BEFORE UPDATE OR DELETE` 触发器并 `RAISE EXCEPTION`（research D-1）
- [X] T016 实现 `src/finrecagent/infra/db.py`：async 引擎、会话工厂、统一事务边界（一个请求一个事务，异常即回滚）
- [X] T017 [P] 实现 `src/finrecagent/core/time.py`：UTC 写入、ISO 8601 带 `Z` 输出、请求时间缺时区时按 `Asia/Shanghai` 解释并回显（research D-9）
- [X] T018 实现 `src/finrecagent/core/masking.py`：证件号/手机号掩码、HMAC-SHA256 判重指纹、序列化后的明文残留扫描（research D-4、D-5、D-6）
- [X] T019 [P] 实现 `src/finrecagent/core/errors.py`：统一错误码（`VALIDATION_ERROR`、`DUPLICATE_CUSTOMER`、`RISK_LEVEL_NOT_ACCEPTED`、`RISK_MAPPING_MISSING`、`PROFILE_VERSION_CONFLICT`、`CUSTOMER_NOT_FOUND`、`INVALID_TIME_RANGE`、`SENSITIVE_LEAK_DETECTED`、`AUDIT_UNAVAILABLE`、`FORBIDDEN`）与异常到 HTTP 的映射
- [X] T020 [P] 实现 `src/finrecagent/core/security.py`：JWKS 拉取与缓存、JWT 校验、`roles` claim 到四类业务角色与 `service` 主体的映射
- [X] T021 实现 `src/finrecagent/api/deps.py`：会话注入、`require_roles(...)` 依赖、未通过鉴权时写 `authz_denied` 审计记录
- [X] T022 实现 `src/finrecagent/infra/audit_repo.py` 的写入侧：`append_audit(record)` 强制 `summary` 与 `payload_masked` 同名同行非空、写入前调用明文扫描、失败即抛出（research D-2、D-3）
- [X] T023 [P] 实现 `src/finrecagent/observability/metrics.py`：`audit_write_failure_total`、`audit_sensitive_leak_total`、`replay_duration_seconds`、`replay_archive_layer_total`
- [X] T024 [P] 实现 `src/finrecagent/observability/tracing.py`：OTLP 导出至 `BANK_OTLP_ENDPOINT`，span 属性只允许标识类字段（research D-10）
- [X] T025 实现 `src/finrecagent/main.py`：应用装配、`/healthz`（含审计可用性探测，不可用时整体 503）、`/metrics`、启动期配置校验
- [X] T026 [P] 编写集成测试 `tests/integration/test_audit_immutability.py`：以应用账号执行 `UPDATE`/`DELETE`/`TRUNCATE`，三者均失败且数据不变（quickstart V6、SC-006）
- [X] T027 [P] 编写单元测试 `tests/unit/test_masking.py`：掩码形态、指纹稳定性与加盐差异、明文残留正负样本（含边界情形「后四位相同」）

**Checkpoint**: 迁移可空库重建；`/healthz` 返回 `audit: ok`；只追加与脱敏基础能力有测试保护。

---

## Phase 3: User Story 1 - 客户画像录入与脱敏 (Priority: P1) 🎯 MVP

**Goal**: 客户建档、更正、查询可用；证件号与手机号仅以掩码与指纹入库；风险等级由得分与生效映射自动计算并输出允许集合。

**Independent Test**: 按 quickstart V1–V4 执行——建档返回掩码与正确允许集合、外部指定等级被拒、重复建档被拒、更正产生新版本且旧版本可查、并发更正冲突报 409。

### Tests for User Story 1

- [X] T028 [P] [US1] 契约测试 `tests/contract/test_customers_contract.py`：覆盖 `POST /api/v1/customers`、`POST /api/v1/customers/{customerId}/profile-versions`、`GET .../profile`、`GET .../profile-versions/history` 的请求/响应与错误码
- [X] T029 [P] [US1] 集成测试 `tests/integration/test_profile_ingest.py`：V1 掩码与允许集合、V2 外部指定等级被拒、V3 重复建档、V4 更正与并发冲突

### Implementation for User Story 1

- [X] T030 [P] [US1] 实现 `src/finrecagent/domain/risk.py`：`R1→[R1] … R5→[R1..R5]` 允许集合唯一实现，以及 `bands` 覆盖性与连续性校验（FR-013，宪法原则四）
- [X] T031 [US1] 实现 `src/finrecagent/infra/profile_repo.py`：客户与画像版本读写，写路径统一走 `core/masking.py` 生成掩码与指纹（依赖 T018、T030）
- [X] T032 [US1] 实现 `src/finrecagent/domain/services.py` 的画像服务：建档、更正（`customer_profile_version.version_no` 在客户内唯一并递增、`is_current` 切换、冲突检测、写入 `customer_profile_version.changed_fields` 与 `customer_profile_version.change_reason`）、按版本查询；
  每个写操作在同一事务内追加 `profile_created`/`profile_updated`/`profile_queried` 审计记录（依赖 T016、T022、T031）
- [X] T033 [US1] 在 `src/finrecagent/api/customers.py` 实现四个端点（含 `additionalProperties: false` 的请求模型，携带 `riskLevel` 时返回 422 `RISK_LEVEL_NOT_ACCEPTED`）
- [X] T034 [US1] 在 `src/finrecagent/api/risk_mappings.py` 实现映射版本创建、激活、查询生效版本三个端点（FR-008、FR-009）
- [X] T035 [US1] 在 `src/finrecagent/domain/services.py` 补充测评录入路径：无 `active` 映射版本时拒绝并返回 `RISK_MAPPING_MISSING`，记录所用映射版本号；并按生效映射 `bands` 的首末区间校验问卷得分是否落界（含边界），越界按字段级校验失败拒绝（FR-008、FR-009、FR-010）
- [X] T036 [US1] 补充单元测试 `tests/unit/test_risk.py`：等级边界值、得分落界与越界拒绝（FR-010）、允许集合、`bands` 不连续/重叠/不覆盖满分区间被拒

**Checkpoint**: US1 可独立演示；MVP 到此成立。

---

## Phase 4: User Story 2 - 全链路留痕 (Priority: P2)

**Goal**: 工具调用、模型输出、人工复核三类事实可登记；摘要与脱敏全文同行；审计写不进则业务整体失败并告警。

**Independent Test**: 按 quickstart V5、V7、V8、V11 执行——四类审计记录齐全、摘要与全文均非空、撤权后建档返回 503 且无残留业务行、明文残留被拒、越权产生 `authz_denied`。

### Tests for User Story 2

- [X] T037 [P] [US2] 契约测试 `tests/contract/test_audit_contract.py`：三类登记端点与 `auditId`/`correlationId` 响应、422 `SENSITIVE_LEAK_DETECTED`
- [X] T038 [P] [US2] 集成测试 `tests/integration/test_audit_fail_closed.py`：V7 写读双路径失败关闭（撤 `INSERT` 权限后建档 503 且客户表无新增；回放同样 503）
- [X] T039 [P] [US2] 集成测试 `tests/integration/test_audit_leak_guard.py`：V8 明文证件号/手机号进入 `resultMasked` 被拒且指标递增

### Implementation for User Story 2

- [X] T040 [P] [US2] 实现 `src/finrecagent/api/audit.py` 的三个登记端点（`tool-calls`、`model-outputs`、`reviews`），复核人取自认证身份而非请求体（FR-019、FR-036）
- [X] T041 [US2] 在 `src/finrecagent/domain/services.py` 补充审计登记服务：按 `record_type` 校验条件必填字段、生成 ≤512 字符摘要（先脱敏再截断，research D-4）、写库失败转 `AUDIT_UNAVAILABLE`
- [X] T042 [US2] 在 `src/finrecagent/core/masking.py` 暴露统一的「脱敏 + 扫描」入口，供画像与审计两条写入路径复用，禁止各自实现（AGENT.md 第 10 条）
- [X] T043 [US2] 在 `src/finrecagent/observability/metrics.py` 暴露 `audit_sensitive_leak_total` 与 `audit_write_failure_total` 的业务触发点，并在 `src/finrecagent/domain/services.py` 中接线
- [X] T044 [US2] 补 `rules.yml`（Prometheus 规则：审计写入失败率与明文泄漏告警）并在 `prometheus.yml` 的 `rule_files` 生效；Grafana 面板以面板 JSON 形式登记（plan 风险 R-3，`alertmanager` 仍标注待补齐）
- [X] T045 [US2] 补充单元测试 `tests/unit/test_summary.py`：截断边界 512、先脱敏后截断的顺序、不完整记录被拒（FR-020）

**Checkpoint**: US1 + US2 均可独立验收；审计写入失败不再可能被静默忽略。

---

## Phase 5: User Story 3 - 决策链路回放 (Priority: P3)

**Goal**: 按客户、推荐、时间范围三种条件回放，结果时间正序、带类别与来源层标注、分页可拼、查询自身留痕，且覆盖归档数据。

**Independent Test**: 按 quickstart V9、V10 执行——推荐链路闭合、客户回放分页一致、非法区间 400、不存在客户 404、每次回放新增 `replay_query`、跨归档区间无重无漏且标注 `archive`。

### Tests for User Story 3

- [X] T046 [P] [US3] 契约测试 `tests/contract/test_replay_contract.py`：`GET /api/v1/audit/replay` 的参数互斥规则、`totalCount`、`sourceLayer`、`timeRangeInterpretation`
- [X] T047 [P] [US3] 集成测试 `tests/integration/test_replay.py`：V9 三类条件与分页拼接一致性
- [X] T048 [P] [US3] 集成测试 `tests/integration/test_replay_archive.py`：V10 分区 `DETACH` 后跨层回放无重无漏

### Implementation for User Story 3

- [X] T049 [US3] 在 `src/finrecagent/infra/audit_repo.py` 补齐查询侧：三条件互斥校验、`v_audit_replay` 分页查询、`total_count`、`source_layer` 透出（依赖 T012、T013）
- [X] T050 [US3] 在 `src/finrecagent/infra/migrations/` 增加运维函数：按月创建分区、`DETACH` 归档至 `audit_record_archive`（FR-038）
- [X] T051 [US3] 在 `src/finrecagent/api/replay.py` 实现回放端点：参数校验（起止必填、起始不晚于结束、三选一）、时区回显、先写 `replay_query` 审计再返回结果（FR-029、FR-022）
- [X] T052 [US3] 在 `src/finrecagent/domain/services.py` 补充回放服务：客户不存在返回 `CUSTOMER_NOT_FOUND` 而非空数组（FR-030），归档层结果标注来源
- [X] T053 [US3] 补充单元测试 `tests/unit/test_replay_params.py`：参数互斥、时间区间校验、时区解释回显

**Checkpoint**: 三个故事均独立可用，回放可覆盖在线与归档全量历史。

---

## Phase 6: Polish & Cross-Cutting Concerns

**Purpose**: 跨故事的质量门禁、性能验证与交付前收口。

- [X] T054 [P] 补全所有公共函数的类型标注，使 `mypy --strict src` 零错误（宪法工作方式、FR-034）
- [X] T055 [P] 全量注释与文案复核：`src/finrecagent/`、`tests/`、`specs/001-customer-profile-audit/` 与 `README.md` 中的注释、文档、错误信息一律中文（AGENT.md 第 5–7 条）
- [X] T056 [P] 增加指标与日志的脱敏回归用例 `tests/unit/test_log_redaction.py`，确保 trace 属性与日志不含 PII（SC-010）
- [X] T057 跑通最小验证集 `ruff check . && ruff format --check . && mypy --strict src && pytest -q` 并记录结果
- [X] T058 按 `specs/001-customer-profile-audit/quickstart.md` 的 V1–V11 做一次端到端手工验证，记录实际耗时以对照 SC-008（在线 30 秒首屏、归档 2 分钟首屏）
- [X] T059 整理风险与待补齐清单（R-1 compose 无应用服务、R-2 存量明文凭据、R-3 告警路由、R-4 JWKS 未定），核对 `specs/001-customer-profile-audit/plan.md` 的风险章节与实际状态一致，确认未被标记为已实现
- [ ] T060 汇总 `src/`、`tests/`、`pyproject.toml`、`rules.yml` 的完整 diff 向用户展示并取得提交前批准（AGENT.md 第 14 条），随后提交

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)**：无依赖，可立即开始
- **Foundational (Phase 2)**：依赖 Setup 完成，阻断所有用户故事
- **User Stories (Phase 3–5)**：均依赖 Phase 2 完成
- **Polish (Phase 6)**：依赖三个故事完成

### User Story Dependencies

- **US1 (P1)**：Phase 2 后即可开始，不依赖其他故事 — MVP 范围
- **US2 (P2)**：Phase 2 后即可开始；与 US1 共享 `domain/services.py`、`core/masking.py`、`audit_repo.py`，需按 T032 → T041 顺序避免同文件冲突
- **US3 (P3)**：Phase 2 后即可开始；依赖 `audit_record` 表与视图（T012、T013），不依赖 US1/US2 的端点

### Within Each User Story

- 模型与仓储 → 领域服务 → 端点 → 集成测试收口
- 测试与实现同批提交，不单独留到最后
- 同一文件的任务（`domain/services.py`、`infra/audit_repo.py`、`observability/metrics.py`）不并行

### Parallel Opportunities

- T002–T004、T006–T008 可并行
- T017、T019、T020、T023、T024、T026、T027 可并行（不同文件）
- 三个故事的测试任务（T028–T029、T037–T039、T046–T048）在 Phase 2 完成后可并行编写
- 不同故事可由不同人并行推进，但共享文件的落地顺序须遵守上面的标注

---

## Parallel Example: User Story 1

```bash
# Phase 2 完成后可同时启动：
Task: "契约测试 tests/contract/test_customers_contract.py"
Task: "集成测试 tests/integration/test_profile_ingest.py"
Task: "实现 src/finrecagent/domain/risk.py 的允许集合与 bands 校验"

# 三者完成后串行推进：
Task: "profile_repo.py → services.py 画像服务 → api/customers.py 端点"
```

---

## Implementation Strategy

### MVP First (User Story 1 Only)

1. 完成 Phase 1 + Phase 2（Phase 2 不可跳过，审计通道是 US1 写路径的一部分）
2. 完成 Phase 3（US1）
3. 按 quickstart V1–V4 独立验证
4. 此时即可演示：建档脱敏 + 等级自动计算 + 更正留痕

### Incremental Delivery

1. Setup + Foundational → 骨架与审计通道就绪
2. US1 → 验证 → 可演示（MVP）
3. US2 → 验证 → 留痕与失败关闭完整
4. US3 → 验证 → 回放可用，合规取证闭环
5. 每个故事增量交付且不破坏前序故事

---

## Notes

- [P] 表示不同文件且无未完成依赖；共享文件（`domain/services.py`、`infra/audit_repo.py`）相关任务不得标 [P]
- 字段约束以 data-model.md 为唯一来源，实现时不得自行放宽或新增默认值
- 每个故事完成后即停在 Checkpoint 做独立验收，不等到全部完成再测
- 发现与本功能无关的废弃代码或可疑行为，只报告不动手（AGENT.md 第 13 条）
- R-1～R-4 属已知缺口，相关任务只做「标注与替身」，不得写成已补齐
