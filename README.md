# bank-recommend 金融产品推荐 Agent

后端为 Python + FastAPI 服务，监听 8000；基础设施由 `docker-compose.yml` 定义。
项目宪法见 [.specify/memory/constitution.md](.specify/memory/constitution.md)，
当前特性规格见 [specs/001-customer-profile-audit/spec.md](specs/001-customer-profile-audit/spec.md)，
部署与运维步骤见 [docs/deployment.md](docs/deployment.md)。

## 本地启动前置

1. 启动依赖服务（本特性只需要关系库）：

   ```bash
   docker compose up -d postgres
   ```

2. 配置环境变量（全部必填，缺失即拒绝启动；不得使用明文兜底）：

   ```text
   BANK_DB_DSN=postgresql+asyncpg://<用户>:<口令>@127.0.0.1:5432/bank
   BANK_ID_FINGERPRINT_SALT=<至少 32 字节随机值>
   BANK_JWT_JWKS_URL=<统一认证方 JWKS 地址>
   BANK_JWT_AUDIENCE=<期望受众>
   BANK_JWT_ROLES_CLAIM=roles
   BANK_OTLP_ENDPOINT=http://127.0.0.1:4317   # 可选，缺省则不导出追踪
   BANK_DB_SCHEMA=bank                        # 可选，默认 bank
   ```

3. 安装依赖、执行迁移并启动：

   ```bash
   uv sync
   uv run alembic upgrade head
   uv run uvicorn finrecagent.main:app --host 0.0.0.0 --port 8000
   ```

## 验证

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy --strict src
uv run pytest -q                      # 集成用例需要可连的 PostgreSQL
```

集成测试在 `bank` 库中创建随机临时 schema，用例结束即 `DROP SCHEMA` 回收，
不触碰 `public` 下的现有对象；可用 `BANK_TEST_DSN` 覆盖连接串。
端到端验证场景见 [quickstart.md](specs/001-customer-profile-audit/quickstart.md)。
