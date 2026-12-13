# DriveOps —— 代驾经营管理系统

DriveOps 是一套**自部署**的代驾业务管理后台（Business Management Admin）：用统一的网页界面完成代驾业务数据的查询、录入、修改、删除、统计与系统配置。面向任意代驾/跑单从业者，**不绑定任何平台、费率或卡规则**——平台、抽成、卡类型、货币、时区等全部作为用户可配置的数据存在。

- 技术栈：Python 3.11+ · FastAPI + Uvicorn（单进程）· Jinja2 服务端渲染 + 原生 JS（无前端框架、无 CDN、无构建链）· SQLite（WAL）
- 当前版本：`0.1.0`（M1 里程碑，范围见下文）
- 许可证：MIT

---

## 目录

1. [功能范围（M1 已实现 / M2 规划）](#功能范围)
2. [安装与启动](#安装与启动)
3. [配置](#配置)
4. [首次初始化与登录](#首次初始化与登录)
5. [数据备份](#数据备份)
6. [升级机制（架构设计）](#升级机制)
7. [统计口径](#统计口径)
8. [API 摘要](#api-摘要)
9. [安全设计](#安全设计)
10. [目录结构](#目录结构)
11. [测试](#测试)
12. [数据精度与时间约定](#数据精度与时间约定)

---

## 功能范围

### M1（当前版本）已实现

| 模块 | 内容 |
| --- | --- |
| 认证 | 管理员初始化（无默认密码）、登录/登出、修改密码、会话持久化（存 SQLite，重启不丢失） |
| 工作台 | 本月关键数（流水/到账/单量/班次/在线时长/时薪）、待办（未结清订单）、最近班次、常用录入入口；无图表 |
| 平台字典 | 平台 CRUD：名称、别名、抽成比例、启用/停用、排序、备注 |
| 班次 | CRUD：出门日期（每日期仅一个班次）、出门/到家时间（支持跨午夜）、备注；列表含单量/流水/到账聚合 |
| 订单 | CRUD：所属班次、平台、接单/完成时间、流水金额、到账金额（回填 = 结清）、卡归属、备注；重复检测 + 人工确认；一键回填到账 |
| 接口 | `/api/v1`：health、version、auth、platforms、shifts、orders（含 settle） |
| 系统 | 软删除（全部删除进回收站数据层，保留 30 天语义）、审计日志（写操作前后值）、迁移框架、升级架构设计 |

### M2 及以后（本版本未实现，界面中标注“规划中”）

- 车辆支出、免佣卡管理（数据表已在 M1 建好，订单卡归属可引用）
- 按班次整班录入、报表模块（月度结算/年度汇总/效率分析）
- 回收站界面与恢复/彻底删除、审计日志界面
- 数据备份导出/导入界面、账号与 API 令牌管理
- 在线升级执行（M1 仅实现架构设计，见下文）

> 说明：M1 的所有删除均为**软删除**，数据保留在数据库中不会丢失；回收站界面在 M2 提供。

---

## 安装与启动

### 要求

- Python 3.11 或更高
- 无需 Docker、无需外网 CDN；运行期依赖仅 `fastapi`、`uvicorn`、`jinja2`

### Linux / macOS 一键启动

```bash
chmod +x run.sh
./run.sh
```

脚本会自动创建 `.venv`、安装依赖并启动服务。默认监听 `127.0.0.1:8600`，数据写入 `./data/`。

### 手动启动（任意平台，含 Windows）

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt   # Windows: .venv\Scripts\pip
.venv/bin/python -m driveops serve
```

### 其他 CLI 子命令

```bash
python -m driveops seed-demo   # 向【空】数据库写入中性演示数据（已有业务数据会拒绝）
python -m driveops version     # 打印版本号
```

### Docker（可选）

```bash
docker build -t driveops .
docker run -d -p 8600:8600 -v driveops-data:/data driveops
```

Docker 形态下数据固定在 `/data` 卷，程序在 `/app`，升级 = 更换镜像。

---

## 配置

配置优先级：**内置默认 < `config.toml` < 环境变量**。没有配置文件也能直接运行。

把 `config.example.toml` 复制为 `config.toml` 后按需修改；也可用环境变量覆盖（部分列举）：

| 环境变量 | 说明 | 默认 |
| --- | --- | --- |
| `DRIVEOPS_CONFIG` | 配置文件路径（默认在 CWD 找 `config.toml`） | — |
| `DRIVEOPS_HOST` / `DRIVEOPS_PORT` | 监听地址 / 端口 | `127.0.0.1` / `8600` |
| `DRIVEOPS_DATA_DIR` | 数据目录（SQLite、密钥文件） | `./data` |
| `DRIVEOPS_SECRET_KEY` | 会话签名密钥（留空则自动生成并持久化到数据目录） | 自动 |
| `DRIVEOPS_SESSION_HOURS` | 会话有效期（小时） | `168` |
| `DRIVEOPS_COOKIE_SECURE` | Cookie Secure：`auto`/`true`/`false` | `auto` |
| `DRIVEOPS_TIMEZONE` | IANA 时区名 / `UTC` / `local` | `local` |
| `DRIVEOPS_CURRENCY_CODE` / `DRIVEOPS_CURRENCY_SYMBOL` / `DRIVEOPS_CURRENCY_DECIMALS` | 货币展示 | `CNY` / `¥` / `2` |
| `DRIVEOPS_LOG_LEVEL` / `DRIVEOPS_DOCS_ENABLED` | 日志级别 / 是否开放 `/docs` | `info` / `true` |

**重要约定**：程序目录与数据目录必须分离。生产部署请把 `DRIVEOPS_DATA_DIR` 指向程序目录之外（如 `/var/lib/driveops`），升级只替换程序文件，绝不触碰数据。

---

## 首次初始化与登录

1. 首次启动访问任意页面会跳转到 `/setup`，创建管理员账号（用户名 + 至少 8 位密码）。**系统不存在默认密码**，初始化入口只在用户表为空时开放。
2. 之后在 `/login` 登录。会话持久化在数据库中，服务重启后仍然有效。
3. 右上角用户菜单可修改密码；修改后其他已登录会话将被强制下线。

---

## 数据备份

- 所有数据都在 `DRIVEOPS_DATA_DIR` 下：`driveops.db`（SQLite，WAL 模式）与可选的 `secret.key`。
- 备份 = 复制数据目录。在线热备份推荐使用 SQLite 自带接口（不停机、一致性强）：

  ```bash
  sqlite3 /var/lib/driveops/driveops.db ".backup '/backup/driveops-$(date +%F).db'"
  ```

- 恢复：停服后用备份文件覆盖 `driveops.db`（同时删除旧的 `-wal`/`-shm` 文件）再启动。
- M2 将提供网页端“备份导出/导入”（导入带校验）。定时备份请由部署方用 cron 等外部手段实现，本项目不做内置定时任务。

---

## 升级机制

> M1 状态：`GET /api/v1/system/update-check`、`POST /api/v1/system/upgrade`、`GET /api/v1/system/upgrade/{id}` 已作为**稳定端点**存在，当前返回 501 并提示“架构设计见 README”。以下为既定架构，M2 起逐步实现。

### 部署前提（三种形态）

| 形态 | 重启方式 | 升级方式 |
| --- | --- | --- |
| 源码部署 | 外部进程守护（systemd/supervisor）拉起 | 替换程序目录 → 守护自动重启 |
| Docker | 容器随镜像更换 | `docker pull` 新镜像 → 重建容器 |
| 内置在线升级（M2+） | 程序自管理 | 网页点击，全流程自动 |

### 在线升级设计（M2+ 实现）

1. **前置条件**：程序目录可写（或使用符号链接切换版本目录）；数据目录与程序目录分离。
2. **流程**：点击升级 → 写入升级锁（拒绝并发业务写）→ 自动备份数据库 → 获取新版本包 → 校验（SHA256 校验和）→ 解压替换程序文件 → 重启进程（由外部守护拉起，或内置热重启）→ 启动时自动执行迁移 → 健康检查。
3. **失败回滚**：任何一步失败自动回退到上一版本程序文件并保留升级前备份；迁移前有数据库备份，迁移失败可整库恢复。
4. **可观测**：升级任务有 ID，`GET /system/upgrade/{id}` 可查询进度；期间页面显示进度条，无需命令行。
5. **数据安全**：升级流程永不触碰 `DRIVEOPS_DATA_DIR`；迁移幂等且只增不改（历史迁移文件冻结）。

---

## 统计口径

所有统计实时从业务数据计算，**不落汇总表**；口径定义如下（M2 报表将沿用并扩展）：

- **在线时长**：班次时长 = 到家时间 − 出门时间；到家时间早于/等于出门时间视为次日到达（跨午夜），按完整区间计算。
- **流水 / 到账**：订单 `流水金额` 求和 / `到账金额` 求和（未回填到账的订单不计入到账）。
- **时薪** = 当月到账合计 ÷ 当月在线小时数。
- **未结清订单**：到账金额为空的订单（全量口径，不限当月）。
- M1 暂无支出模块，净入与环比等指标随 M2 支出/报表模块引入后再定义；**本项目不自造未文档化的口径**。

---

## API 摘要

- 前缀 `/api/v1`，JSON。统一响应包：
  - 成功：`{"ok": true, "data": ...}`
  - 失败：`{"ok": false, "error": "...", "code": <HTTP 状态码>}`
- 鉴权：会话 Cookie（网页 / 同源脚本）或 `X-API-Token` 请求头（令牌管理 M2 提供）。基于 Cookie 的写操作必须携带 `X-CSRF-Token`（与 `driveops_csrf` Cookie 同值）；`GET /api/v1/auth/csrf` 可获取。
- 分页：`limit`（默认 20，最大 200）+ `offset`，返回 `{"items": [...], "total": n, "limit": l, "offset": o}`。
- 金额：请求/响应均为两位小数字符串（如 `"45.50"`）；删除必须带 `?confirm=true`；日期 `YYYY-MM-DD`，时间 `HH:MM`。

| 方法与路径 | 说明 | M1 |
| --- | --- | --- |
| `GET /system/health` `GET /system/version` | 健康检查（含迁移状态）、版本信息 | ✅ |
| `GET /system/update-check` `POST /system/upgrade` `GET /system/upgrade/{id}` | 升级检查 / 执行 / 进度 | 设计就绪，返回 501 |
| `GET /auth/csrf` `POST /auth/setup` `POST /auth/login` `POST /auth/logout` `GET /auth/me` `POST /auth/password` | 认证族 | ✅ |
| `GET\|POST /platforms` `GET\|PATCH\|DELETE /platforms/{id}` | 平台字典 CRUD（`kw`、`include_disabled`、分页） | ✅ |
| `GET\|POST /shifts` `GET\|PATCH\|DELETE /shifts/{date}` | 班次 CRUD（按出门日期寻址；`date_from`/`date_to`/`direction`） | ✅ |
| `GET\|POST /orders` `GET\|PATCH\|DELETE /orders/{id}` `POST /orders/{id}/settle` | 订单 CRUD（`date_from`/`date_to`/`platform`/`kw`/`status`/`shift_date`/`sort`）与回填到账 | ✅ |
| `GET\|POST /expenses` 等 / `/cards` / `/stats/*` / `/trash` / `/tokens` / `/backup` `/import` / `/settings` | 支出、卡、统计、回收站、令牌、备份 | M2 |

---

## 安全设计

- 管理员密码使用 **scrypt** 哈希存储（参数随哈希串保存），无默认密码。
- 会话 Cookie：`HttpOnly` + `SameSite=Lax` + `Secure`（HTTPS 下自动启用）；会话只存 SHA-256 哈希。
- 所有基于 Cookie 的写操作强制 CSRF 校验（双提交 Cookie 模式）。
- API 令牌仅存哈希（M2 提供 issuance/管理）。
- 审计日志记录每次写操作的前后值与操作人，密码/令牌等敏感字段自动脱敏。
- 所有删除均为软删除（`deleted_at`），历史订单与被删平台/班次的关联关系始终保留。
- 迁移失败 → 启动中止并输出明确错误，不会半迁移状态对外服务。

---

## 目录结构

```
DriveOps/
├── driveops/                  # 应用包
│   ├── app.py                 # FastAPI 应用工厂（生命周期内执行迁移）
│   ├── __main__.py            # CLI: serve / seed-demo / version
│   ├── version.py             # 语义化版本（唯一来源）
│   ├── config.py              # 配置：TOML + 环境变量覆盖
│   ├── db.py                  # SQLite 连接（WAL/外键/事务助手）
│   ├── migrations.py          # 幂等迁移框架
│   ├── migrations/            # 版本化 SQL（0001_core.sql 冻结）
│   ├── security.py            # scrypt 密码哈希、会话/CSRF/令牌
│   ├── audit.py               # 审计日志写入（含脱敏）
│   ├── errors.py / i18n.py    # 统一错误 / 集中文案（中文，可扩展多语言）
│   ├── money.py / timeutil.py # 金额(Decimal/整数最小单位) / 时间(跨午夜)
│   ├── api/                   # /api/v1 路由（system/auth/platforms/shifts/orders）
│   ├── services/              # 业务服务（API 与页面共用同一实现）
│   └── web/                   # Jinja2 模板、静态资源(app.css/app.js)、页面路由
├── tests/                     # pytest 套件（可离线运行）
├── config.example.toml        # 配置样例
├── requirements.txt           # 运行依赖（3 个）
├── requirements-dev.txt       # 测试依赖（pytest/httpx）
├── run.sh                     # Linux/macOS 一键启动
├── Dockerfile                 # 可选容器化
├── AGENTS.md                  # 项目约定与禁止区（AI 协作/贡献者必读）
├── CHANGELOG.md               # 变更日志
└── README.en.md               # English README (condensed)
```

---

## 测试

```bash
pip install -r requirements-dev.txt
pytest
```

覆盖：迁移幂等与失败中止、配置、金额/时间计算、认证（初始化/登录/CSRF/改密/审计脱敏）、平台/班次/订单 CRUD（校验、重复确认、软删除、级联）、系统端点、页面渲染、工作台口径。全部离线可跑（无需外网）。

---

## 数据精度与时间约定

- **金额**：数据库一律存**整数最小货币单位**（如分）；业务运算只用 `Decimal` 与整数，禁止浮点。API 层以两位小数字符串交换。
- **日期/时间**：业务日期为本地时区 `YYYY-MM-DD`，时间 `HH:MM`；班次归属**出门日期**，每自然日最多一个班次（软删除后可重建，恢复时冲突会被明确拒绝）。
- **时间戳**：行级 `created_at/updated_at/deleted_at` 为 UTC ISO-8601。
- **时区**：由配置决定（默认系统本地），影响“今天/本月”的口径。

---

## 许可证

MIT，见 [LICENSE](LICENSE)。
