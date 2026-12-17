# DriveOps —— 代驾经营管理系统

DriveOps 是一套**自部署**的代驾业务管理后台（Business Management Admin）：用统一的网页界面完成代驾业务数据的查询、录入、修改、删除、统计与系统配置。面向任意代驾/跑单从业者，**不绑定任何平台、费率或卡规则**——平台、抽成、卡类型、货币、时区等全部作为用户可配置的数据存在。

- 技术栈：Python 3.11+ · FastAPI + Uvicorn（单进程）· Jinja2 服务端渲染 + 原生 JS（无前端框架、无 CDN、无构建链）· SQLite（WAL）
- 当前版本：见 `CHANGELOG.md` 与 `GET /api/v1/system/version`（README 不维护版本号副本；M2 已发布，下一里程碑 M3，见「升级机制」）
- 许可证：MIT

---

## 目录

1. [功能范围（M1 已实现 / M2 已实现）](#功能范围)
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

### M1 已实现

| 模块 | 内容 |
| --- | --- |
| 认证 | 管理员初始化（无默认密码）、登录/登出、修改密码、会话持久化（存 SQLite，重启不丢失） |
| 工作台 | 本月关键数（流水/到账/单量/班次/在线时长/时薪）、待办（未结清订单）、最近班次、常用录入入口；无图表 |
| 平台字典 | 平台 CRUD：名称、别名、抽成比例、启用/停用、排序、备注 |
| 班次 | CRUD：出门日期（每日期仅一个班次）、出门/到家时间（支持跨午夜）、备注；列表含单量/流水/到账聚合 |
| 订单 | CRUD：所属班次、平台、接单/完成时间、流水金额、到账金额（回填 = 结清）、卡归属、备注；重复检测 + 人工确认；一键回填到账 |
| 接口 | `/api/v1`：health、version、auth、platforms、shifts、orders（含 settle） |
| 系统 | 软删除（全部删除进回收站数据层，保留 30 天语义）、审计日志（写操作前后值）、迁移框架、升级架构设计 |

### M2（进行中）已实现

| 模块 | 内容 |
| --- | --- |
| 车辆支出 | 支出分类字典 CRUD（启用/停用/排序/备注）+ 支出记录 CRUD：分类（必填，停用分类不能用于新支出）、发生日期、金额、可选关联班次、备注；列表筛选/排序/分页 |
| 免佣卡 | 卡片 CRUD：所属平台、卡类型、折扣档、购买/到期日期、成本、使用次数上限、备注；有效/到期状态由数据推导；卡类型与折扣档字典 CRUD；订单卡归属下拉直接取自本模块 |
| 整班录入 | 在班次页按班次一次录入整班订单：动态多行（平台/接单/完成时间/流水/到账/卡归属/备注），单事务全部成功或全部不写入；行级报错定位到行号；班内同平台同接单时间拒绝，库内疑似重复沿用人工确认规则 |
| 数据报表 | 月度结算（汇总卡 + 按平台 + 支出按分类 + 班次明细）、年度汇总（12 个月 + 合计）、效率分析（班均单量/单均在线/单均到账/时薪）；全部实时计算，口径见「统计口径」 |
| 工作台扩展 | 新增本月支出、本月卡成本、净入（到账 − 支出 − 卡成本）三个关键数；临期免佣卡提醒（到期窗口默认 30 天，可经 `app_settings` 键 `card_expiry_warn_days` 覆盖） |
| 回收站 | 聚合展示全部软删除数据（订单/班次/平台/支出/支出分类/免佣卡/卡类型/折扣档），支持按类型与关键词筛选；**恢复**（先做冲突校验：字典重名、班次日期冲突、订单恢复要求班次与平台均在用）与**彻底删除**（仅限已软删除的数据，引用约束阻止破坏历史关联；删除班次会连带清除其回收站订单）；两类操作均写入审计日志 |
| 审计日志 | 只读查询页：按操作前缀（如 `order.`）、用户名、日期范围筛选，分页展示；详情抽屉显示操作前后数据快照（敏感字段已脱敏） |
| 备份与导入 | 一键导出当前数据库快照（SQLite 在线备份 API，不停机）；导入前校验完整性（`integrity_check`）、必需数据表与迁移版本一致性，通过后经同一 API 原子替换数据；导入不依赖额外依赖（请求体直传，无 multipart） |
| 账号与令牌 | 账号信息展示、修改密码、下线其他会话、活跃会话列表；API 令牌 CRUD：创建时明文只显示一次（仅存 SHA-256 哈希）、吊销、删除（软删除）；脚本经 `X-API-Token` 请求头调用 API，审计记录归属 `token:<名称>` |
| 系统设置 | 运行时设置页：**时区切换**（`local` 跟随服务器自动识别 / `UTC` / IANA 名称；支持一键自动识别浏览器时区），改动立即生效、持久保存、重启后自动应用；临期卡提醒窗口；修改写审计日志 |
| 更新检查 | 「系统设置」页一键检查更新：向配置的更新源（默认 GitHub Releases，可用 `DRIVEOPS_UPDATE_URL` 覆盖或置空禁用）查询最新版本并提示；仅提示不自动安装；离线部署返回明确失败文案 |

### 范围调整

- 在线升级执行：已评估并推迟到 M3（M1 的架构设计与 501 稳定端点保持不变，见下文）

> 说明：M1/M2 的所有删除均为**软删除**，数据保留在数据库中不会丢失；回收站页面提供恢复与彻底删除。彻底删除只针对已在回收站中的数据，且被其他记录（含回收站中的记录）引用的数据会被拒绝彻底删除，历史关联始终可追溯。

---

## 安装与启动

### 要求

- Python 3.11 或更高
- 无需 Docker、无需外网 CDN；运行期依赖仅 `fastapi`、`uvicorn`、`jinja2`、`tzdata`（IANA 时区数据库，Windows 等无系统时区库的环境必需）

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
- **网页端备份**：「备份与导入」页可一键导出完整快照（SQLite 在线备份 API，不停机、一致性强），也可上传快照导入——导入前自动校验文件完整性、必需数据表与迁移版本，与当前程序不兼容的备份会被明确拒绝。
- 命令行热备份依然可用：

  ```bash
  sqlite3 /var/lib/driveops/driveops.db ".backup '/backup/driveops-$(date +%F).db'"
  ```

- 恢复：停服后用备份文件覆盖 `driveops.db`（同时删除旧的 `-wal`/`-shm` 文件）再启动；或直接使用网页端导入（不停服）。
- 定时备份请由部署方用 cron 等外部手段实现，本项目不做内置定时任务。部署侧定时备份必须满足以下验收标准，缺任何一条都不能视为备份可信：

  - **备份方式**：一律走 SQLite 在线备份（网页端导出或 `sqlite3 .backup`）；**禁止 `cp` 直接拷贝库文件**——WAL 模式下会丢失未 checkpoint 的写入。
  - **内容校验**：备份完成后校验产物本身——文件可打开、`PRAGMA integrity_check` 通过、关键业务表行数与源库一致；"命令退出码为 0"不等于"备份里有数据"。
  - **失败必须可见**：备份或校验失败必须以非零退出码结束并触发告警；绝不允许静默跳过、退出码恒 0。
  - **保留策略**：显式规定保留份数与清理方式（如自动快照保留 N 份，超出归档后删除），写进部署文档。
  - **负向测试**：定期用一份损坏或缺表的备份包验证校验逻辑真的会报错。
  - **错峰**：备份与报表等重 IO 定时任务错开分钟级，避免同一库上的 `database is locked`。

---

## 系统设置与更新

设置页（「系统」→「系统设置」）修改的值保存在数据库 `app_settings` 键值表中，**优先级高于 config.toml**；重启后由启动流程自动重新应用。修改写入审计日志（记录修改前后值）。非法或缺省的持久化值一律安全回落默认，绝不挡住业务。

### 时区

- 取值：`local`（**跟随服务器系统时区，自动识别**，默认）、`UTC`、或任意 IANA 时区名（如 `Asia/Shanghai`）。
- 生效范围：业务「今天」、工作台与报表的默认周期、`now_local()` 等全部本地时间推导；改动立即生效并持久保存。
- 自动识别：不确定时区名时，可点「使用浏览器时区」一键填入浏览器自动识别的 IANA 时区；服务器侧 `local` 模式自动跟随操作系统时区。
- 清除：留空提交即清除覆盖，恢复为配置文件的值。
- 注意：跨平台部署需保证 Python 能加载 IANA 时区数据（`tzdata` 已列入运行依赖）。

### 临期免佣卡提醒窗口

即「统计口径」中的 `card_expiry_warn_days`（0-3650 天，默认 30），可在设置页直接修改，留空提交恢复默认。

### 更新检查

- 「系统设置」页可一键检查更新：向配置的更新源查询最新版本，发现新版本时给出提示与发布页链接；**仅提示，不自动下载、不自动安装**（在线升级仍按「升级机制」一节的架构推迟到 M3）。
- 更新源默认为本项目的 GitHub Releases API，可用配置键 `[app] update_url` 或环境变量 `DRIVEOPS_UPDATE_URL` 覆盖；**置空即禁用**更新检查（此时返回"未启用"而非报错）。
- 离线部署连不上更新源属正常现象：返回明确失败文案，不影响任何业务功能。
- 更新检查不设定时任务、不自动发起；仅登录用户点击时执行。

---

## 升级机制

> M1 状态：`POST /api/v1/system/upgrade`、`GET /api/v1/system/upgrade/{id}` 已作为**稳定端点**存在，当前返回 501 并提示“架构设计见 README”；`GET /api/v1/system/update-check`（仅查询最新版本提示，不安装）**已实现**，见「系统设置与更新」。以下为既定的完整升级架构；执行实现已评估并**推迟到 M3**（M2 聚焦业务与管理界面）。

### 部署前提（三种形态）

| 形态 | 重启方式 | 升级方式 |
| --- | --- | --- |
| 源码部署 | 外部进程守护（systemd/supervisor）拉起 | 替换程序目录 → 守护自动重启 |
| Docker | 容器随镜像更换 | `docker pull` 新镜像 → 重建容器 |
| 内置在线升级（M3） | 程序自管理 | 网页点击，全流程自动 |

### 在线升级设计（M3 实现）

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
- **本月支出**：支出记录 `发生日期` 在本月、且未删除的金额合计（关联班次被删除不影响支出计入）。
- **本月卡成本**：免佣卡 `购买日期`（purchased_date）在本月、且未删除的 `成本`（cost_minor）合计。
- **净入（本月）** = 本月到账合计 − 本月支出合计 − 本月卡成本合计；可为负数。
- **临期免佣卡**：未删除且 `到期日期 ≤ 今天 + 提醒窗口` 的卡片（含已过期但未删除的卡片），按到期日升序展示。提醒窗口默认 **30 天**，可经数据键 `app_settings.card_expiry_warn_days`（0-3650 整数）覆盖（亦可在系统设置页修改）；非法或缺省时回退默认值。
- 报表口径（月度结算/年度汇总/效率分析）全部由基础数据实时推导，月度数字按**班次出门日期**归集订单、按**发生日期**归集支出，与工作台口径一致；年度合计 = 12 个月行之和：
  - **月度汇总**：班次数、单量、在线时长、流水、到账、支出、卡成本、净入、时薪（口径同上）；**未结清** = 该月订单中到账金额为空的数量；**未结清流水** = 该月未结清订单的流水金额合计。
  - **按平台分解**：该月订单按所属平台分组，各组沿用单量/流水/到账/未结清口径聚合，并展示**返利**（`rebate_minor` 合计）与**单笔抽成**（`platform_fee_minor` 合计）。二者仅作展示与对账：**返利不计入净入**（是否已含在到账金额里由录入数据决定），**单笔抽成也不再从净入中扣减**（平台按单抽成已体现在到账金额中）。
  - **支出按分类**：该月支出按分类分组，金额合计与笔数。
  - **班次明细**：该月每个班次的时长/单量/流水/到账/未结清。
  - **年度汇总**：12 个月的班次数/单量/在线时长/流水/到账/支出/卡成本/净入/时薪 + 年度合计行。
  - **效率分析**：每月**班均单量** = 单量 ÷ 班次数、**单均在线分钟** = 在线时长 ÷ 单量、**单均到账** = 到账合计 ÷ 单量、**时薪** = 到账合计 ÷ 在线小时数；分母为 0 时该项显示“—”（不产生无穷大）。
  - 比率一律以 `Decimal` 计算、四舍五入到固定小数位（时薪/班均单量/单均分钟 1 位，单均到账 2 位），仅用于展示，不参与存储。
- **本卡收益**（卡详情接口 `benefit` 字段，仅展示不落库）：只统计存活且**已结清**的挂卡订单（`received_minor` 非空）。**应得佣金** = Σ(流水金额 × 该单所属平台抽成率)；**实付佣金** = Σ(流水金额 − 到账金额)；**省下** = 应得 − 实付；**回本进度** = 省下 ÷ 卡成本（卡成本为 0 或无已结清挂卡订单时不显示）。
- 报表口径随报表模块引入时在此定义；**本项目不自造未文档化的口径**。

---

## API 摘要

- 前缀 `/api/v1`，JSON。统一响应包：
  - 成功：`{"ok": true, "data": ...}`
  - 失败：`{"ok": false, "error": "...", "code": <HTTP 状态码>}`
- 鉴权：会话 Cookie（网页 / 同源脚本）或 `X-API-Token` 请求头（令牌在「账号与令牌」页创建，仅存哈希，可吊销；分**只读**（`read`）与**可写**（`write`）两种范围，新令牌默认只读，存量旧令牌按 `write` 兼容）。基于 Cookie 的写操作必须携带 `X-CSRF-Token`（与 `driveops_csrf` Cookie 同值）；`GET /api/v1/auth/csrf` 可获取。令牌请求不经 Cookie，无需 CSRF。
- 分页：`limit`（默认 20，最大 200）+ `offset`，返回 `{"items": [...], "total": n, "limit": l, "offset": o}`。
- 金额：请求/响应均为两位小数字符串（如 `"45.50"`）；删除必须带 `?confirm=true`；日期 `YYYY-MM-DD`，时间 `HH:MM`。

| 方法与路径 | 说明 | M1 |
| --- | --- | --- |
| `GET /system/health` `GET /system/version` | 健康检查（含迁移状态）、版本信息 | ✅ |
| `GET /system/update-check` | 更新检查（登录后；查询配置的更新源最新版本） | ✅ |
| `GET /settings` `PUT /settings` | 运行时设置查看 / 修改（时区、临期卡提醒窗口；写审计） | ✅ |
| `POST /system/upgrade` `GET /system/upgrade/{id}` | 升级执行 / 进度 | 设计就绪，返回 501 |
| `GET /auth/csrf` `POST /auth/setup` `POST /auth/login` `POST /auth/logout` `GET /auth/me` `POST /auth/password` | 认证族 | ✅ |
| `GET\|POST /platforms` `GET\|PATCH\|DELETE /platforms/{id}` | 平台字典 CRUD（`kw`、`include_disabled`、分页） | ✅ |
| `GET\|POST /shifts` `GET\|PATCH\|DELETE /shifts/{date}` | 班次 CRUD（按出门日期寻址；`date_from`/`date_to`/`direction`） | ✅ |
| `GET\|POST /orders` `GET\|PATCH\|DELETE /orders/{id}` `POST /orders/{id}/settle` | 订单 CRUD（`date_from`/`date_to`/`platform`/`kw`/`status`/`shift_date`/`sort`；可选 `rebate_amount`/`platform_fee_amount`）与回填到账 | ✅ |
| `POST /orders/batch` | 整班录入：`{shift_date, items[]}`（单笔 ≤ 100），单事务全成全败；行内 `confirm_duplicate` 沿用重复人工确认 | ✅ |
| `GET /reports/monthly` `GET /reports/yearly` `GET /reports/efficiency` | 报表：`month=YYYY-MM` / `year=YYYY`（缺省取当前期间），口径见「统计口径」 | ✅ |
| `GET\|POST /expenses` `GET\|PATCH\|DELETE /expenses/{id}` | 支出记录 CRUD（`date_from`/`date_to`/`category`/`shift_date`/`kw`/`sort`） | ✅ |
| `GET\|POST /expense-categories` `GET\|PATCH\|DELETE /expense-categories/{id}` | 支出分类字典 CRUD（`kw`、`include_disabled`、分页） | ✅ |
| `GET\|POST /cards` `GET\|PATCH\|DELETE /cards/{id}` | 免佣卡 CRUD（`platform`/`card_type`/`status`/`kw`） | ✅ |
| `GET\|POST /card-types` `GET\|PATCH\|DELETE /card-types/{id}` | 卡类型字典 CRUD | ✅ |
| `GET\|POST /discount-tiers` `GET\|PATCH\|DELETE /discount-tiers/{id}` | 折扣档字典 CRUD（`rate` 为 0-1 小数） | ✅ |
| `GET /trash` `POST /trash/{entity}/{id}/restore` `DELETE /trash/{entity}/{id}` | 回收站：聚合软删除数据（`entity`/`kw` 筛选）、恢复、彻底删除（`confirm=true`） | ✅ |
| `GET /audit` | 审计日志查询（`action` 前缀 / `username` / `date_from`/`date_to`，分页） | ✅ |
| `GET\|POST /tokens` `POST /tokens/{id}/revoke` `DELETE /tokens/{id}` | API 令牌管理（创建返回明文一次，仅存哈希；`scope=read\|write`，默认 `read`） | ✅ |
| `GET /backup/export` `POST /backup/import` | 备份快照下载 / 导入（导入需 `confirm=true`，带完整性、表结构与迁移版本校验） | ✅ |
| `POST /auth/logout-others` | 下线当前账号的其他会话 | ✅ |
| `GET /settings` `PUT /api/v1/settings` | 系统设置界面（时区切换、临期卡提醒窗口；修改写审计） | ✅ |

---

## 安全设计

- 管理员密码使用 **scrypt** 哈希存储（参数随哈希串保存），无默认密码。
- 会话 Cookie：`HttpOnly` + `SameSite=Lax` + `Secure`（HTTPS 下自动启用）；会话只存 SHA-256 哈希。
- 所有基于 Cookie 的写操作强制 CSRF 校验（双提交 Cookie 模式）。
- API 令牌仅存 SHA-256 哈希（「账号与令牌」页创建，明文只显示一次；吊销/删除均为软删除，全程留痕）。令牌分**只读**与**可写**两种范围：只读令牌调用任何写端点（POST/PATCH/DELETE）一律 403，落实最小权限；存量令牌在迁移中按 `write` 兼容升级。
- 审计日志记录每次写操作的前后值与操作人（含令牌调用，归属 `token:<名称>`），密码/令牌等敏感字段自动脱敏；审计日志页面只读。
- 所有删除均为软删除（`deleted_at`），历史订单与被删平台/班次的关联关系始终保留；回收站的「彻底删除」会先做引用检查，被引用（含回收站内引用）的数据拒绝物理删除。
- 备份导入前强制校验（SQLite `integrity_check`、必需数据表、迁移版本一致），不兼容的备份直接拒绝，不会出现半导入状态。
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
│   ├── migrations/            # 版本化 SQL（已发布文件冻结：0001_core、0002_expenses）
│   ├── security.py            # scrypt 密码哈希、会话/CSRF/令牌
│   ├── audit.py               # 审计日志写入（含脱敏）
│   ├── errors.py / i18n.py    # 统一错误 / 集中文案（中文，可扩展多语言）
│   ├── money.py / timeutil.py # 金额(Decimal/整数最小单位) / 时间(跨午夜)
│   ├── api/                   # /api/v1 路由（system/auth/platforms/shifts/orders/expenses/cards/reports/trash/audit/tokens/backup）
│   ├── services/              # 业务服务（API 与页面共用同一实现；含 trash/auditlog/tokens/backup）
│   └── web/                   # Jinja2 模板、静态资源(app.css/app.js)、页面路由
├── tests/                     # pytest 套件（可离线运行）
├── config.example.toml        # 配置样例
├── requirements.txt           # 运行依赖（3 个）
├── requirements-dev.txt       # 测试依赖（pytest/httpx）
├── run.sh                     # Linux/macOS 一键启动
├── Dockerfile                 # 可选容器化
├── AGENTS.md                  # 项目约定与禁止区（AI 协作/贡献者必读）
├── CHANGELOG.md               # 变更日志
└── LICENSE                    # MIT 许可证
```

---

## 测试

```bash
pip install -r requirements-dev.txt
pytest
```

覆盖：迁移幂等与失败中止、配置、金额/时间计算、认证（初始化/登录/CSRF/改密/审计脱敏）、平台/班次/订单 CRUD（校验、重复确认、软删除、级联与引用保留）、整班录入（原子性、行级报错、行内/库内重复规则）、支出/免佣卡 CRUD（含折扣档 0 全免与本卡收益估算）、报表口径（月度/年度/效率的数学与排除已删数据、卡成本入净入、返利/单笔抽成分解）、系统端点、页面渲染、工作台口径（含支出/卡成本/净入/临期卡）、回收站（聚合列表、恢复冲突校验、彻底删除引用检查与级联）、审计日志查询、API 令牌（发放/吊销/X-API-Token 认证/审计归属/只读与可写范围）、备份导出与导入（快照校验、版本一致性、往返恢复）。全部离线可跑（无需外网）。

---

## 数据精度与时间约定

- **金额**：数据库一律存**整数最小货币单位**（如分）；业务运算只用 `Decimal` 与整数，禁止浮点。API 层以两位小数字符串交换。
- **日期/时间**：业务日期为本地时区 `YYYY-MM-DD`，时间 `HH:MM`；班次归属**出门日期**，每自然日最多一个班次（软删除后可重建，恢复时冲突会被明确拒绝）。
- **时间戳**：行级 `created_at/updated_at/deleted_at` 为 UTC ISO-8601。
- **时区**：由配置决定（默认系统本地），影响“今天/本月”的口径。

---

## 许可证

MIT，见 [LICENSE](LICENSE)。
