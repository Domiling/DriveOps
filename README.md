# DriveOps

DriveOps 是一套可自部署的代驾经营管理系统，用于记录班次、订单、支出与免佣卡，并提供经营报表、备份、账号和系统维护功能。平台名称、费率、卡类型、折扣档、货币和时区均可配置，不绑定特定平台或经营规则。

- **技术栈**：Python 3.11 或更高版本、FastAPI、Uvicorn、SQLite、Jinja2 与原生 JavaScript。
- **部署方式**：Linux/macOS、Windows 或 Docker；默认仅监听本机地址。
- **界面**：服务端渲染；无需前端构建链、CDN 或第三方前端框架。
- **版本信息**：以 `driveops/version.py`、`CHANGELOG.md` 和 `/api/v1/system/version` 为准。
- **许可证**：MIT，见 [LICENSE](LICENSE)。

## 功能一览

| 模块 | 状态 | 功能 |
| --- | --- | --- |
| 经营记录 | 已实现 | 平台字典、班次、订单、整班批量录入、车辆支出和免佣卡管理 |
| 工作台与报表 | 已实现 | 月度结算、年度汇总、效率分析、经营趋势与服务端可交互 SVG 图表（多行富提示、参考线与联动高亮、点击钻取、时薪分桶筛选班次、指标免刷新切换、键盘可达） |
| 数据管理 | 已实现 | 回收站、恢复与引用保护、审计日志、API 令牌 |
| 账号与设置 | 已实现 | 管理员初始化、会话管理、时区/提醒设置、明暗主题 |
| 备份与恢复 | 已实现 | SQLite 在线快照、备份下载/导入、持久备份管理、可选定时备份与清理 |
| 更新与升级 | 已实现 | 检查发布、在线升级进度、升级快照、失败后恢复旧程序和数据库 |

## 快速开始

### 环境要求

- Python 3.11 或更高版本。
- 运行依赖见 `requirements.txt`；无需 Docker 或外部服务。

### Linux / macOS

```bash
chmod +x run.sh
./run.sh
```

脚本会创建 `.venv`、安装运行依赖并启动服务。

### Windows（PowerShell）

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m driveops serve
```

### 首次登录

1. 打开 `http://127.0.0.1:8600/`，首次访问会引导至管理员初始化页面。
2. 创建管理员账号和密码。系统**没有默认账号或默认密码**；初始化入口只在尚无用户时开放。
3. 初始化完成后使用 `/login` 登录。

默认监听地址和端口可通过配置更改。服务启动后可用 `GET /api/v1/system/health` 检查健康状态；`GET /api/v1/system/version` 返回版本信息。FastAPI 文档默认位于 `/docs`，可通过配置关闭。

### 命令行

```bash
python -m driveops serve       # 启动服务（默认命令）
python -m driveops version     # 输出版本
python -m driveops seed-demo  # 向空数据库写入演示数据；数据库非空时拒绝执行
```

### Docker（可选）

```bash
docker build -t driveops .
docker run -d --name driveops -p 8600:8600 -v driveops-data:/data driveops
```

容器把数据保存在 `/data` 卷中；Docker 部署通过替换镜像升级，不使用应用内在线升级。对局域网或公网提供服务时，请配置 HTTPS 反向代理并限制访问范围，不要将未加保护的服务直接暴露到公网。

## 配置

配置优先级为：**内置默认值 < `config.toml` < 环境变量**。没有配置文件时也可直接启动。可复制 `config.example.toml` 为 `config.toml` 修改；`DRIVEOPS_CONFIG` 可指定配置文件路径。

| 环境变量 | 用途 | 默认值 |
| --- | --- | --- |
| `DRIVEOPS_HOST` / `DRIVEOPS_PORT` | 监听地址 / 端口 | `127.0.0.1` / `8600` |
| `DRIVEOPS_DATA_DIR` | 数据目录 | `./data` |
| `DRIVEOPS_SECRET_KEY` | 会话签名密钥；未配置时自动生成并保存到数据目录 | 自动生成 |
| `DRIVEOPS_SESSION_HOURS` | 会话有效期（小时） | `168` |
| `DRIVEOPS_COOKIE_SECURE` | Cookie 的 Secure 策略：`auto`、`true`、`false` | `auto` |
| `DRIVEOPS_TIMEZONE` | 时区：`local`、`UTC` 或 IANA 时区名 | `local` |
| `DRIVEOPS_CURRENCY_CODE` / `DRIVEOPS_CURRENCY_SYMBOL` / `DRIVEOPS_CURRENCY_DECIMALS` | 货币显示设置 | `CNY` / `¥` / `2` |
| `DRIVEOPS_LOG_LEVEL` | 日志级别 | `info` |
| `DRIVEOPS_DOCS_ENABLED` | 是否启用 `/docs` | `true` |
| `DRIVEOPS_UPDATE_URL` | 在线更新检查源；非空时覆盖配置文件 | GitHub Releases |
| `DRIVEOPS_UPGRADE_BACKUP_RETENTION` | 升级前数据库快照保留数（1–100） | `3` |

更新源可在 `config.toml` 的 `[app] update_url` 中设置；设为空字符串可禁用更新检查。完整配置项和示例见 `config.example.toml`。

**部署建议**：将 `DRIVEOPS_DATA_DIR` 放在程序目录之外，并确保存储卷有持久化备份。在线升级需要程序目录可写；容器部署请通过更新镜像升级。

系统设置页支持修改时区、临期免佣卡提醒窗口和备份计划。此类运行时设置存于数据库 `app_settings`，优先于配置文件；修改即时生效，重启后继续使用。

## 备份、恢复与清理

- **创建与导出**：在「备份与导入」页面下载当前快照，或创建持久手动备份。快照由 SQLite 在线备份 API 生成，并在保存前校验数据库完整性、必需表和迁移版本。
- **位置**：手动与定时备份位于 `<DRIVEOPS_DATA_DIR>/backups/`；在线升级回滚快照位于 `<DRIVEOPS_DATA_DIR>/upgrade_backups/`。
- **定时备份**：默认关闭。开启后可二选一：「固定间隔」（每隔 1–720 小时执行一次，默认 24 小时）或「每天定时」（每天在指定时刻执行一次，按系统设置的时区）。应用运行期间每分钟检查计划；服务停止时不执行，重启后会补做已到期操作。
- **自动清理**：默认关闭，可独立开启；清理检查间隔和备份保留期限均可设为 1–3650 天，默认分别为 1 天和 30 天。系统每隔设定的天数自动检查一次，删除已超过保留期限的手动/定时备份，至少保留最新一份普通备份，不删除升级回滚快照。
- **删除与审计**：管理页可下载或删除手动、定时和升级快照。删除需要二次确认和风险确认，并记录审计日志。
- **导入恢复**：网页导入会先校验快照；与当前程序迁移版本不兼容或完整性校验失败的文件会被拒绝。
- **灾备**：本机备份不能替代异机/异盘备份。SQLite 使用 WAL 模式，不要直接复制正在运行的数据库文件作为备份；应使用网页快照或 SQLite 在线备份工具，并定期校验及演练恢复。

## 更新与在线升级

系统设置页可手动检查更新。默认更新源为项目 GitHub Releases；离线时检查会失败并显示提示，不影响业务功能。更新检查和升级都不会自动运行，升级必须由已登录用户发起并二次确认。

在线升级适用于**程序包部署**，要求应用进程可重启且运行用户有权修改程序目录。执行前会生成并验证数据库快照、预演数据库迁移，再替换程序包并重启。新版本必须通过本机健康检查和版本校验后升级才算完成；若检查失败，系统会尝试恢复旧程序与升级前数据库，再重启旧版本。升级期间会阻止业务写操作，避免回滚覆盖新数据。

- **结算时机**：升级任务由新版本进程在启动流程（迁移与完整性检查通过后）自行结算，不依赖外部探活访问 `/health`；`/api/v1/system/health` 保持只读、无副作用。升级页面的任务状态会记录各阶段（检查/下载/校验/备份/替换/重启）的开始与结束时间，便于核对每一步耗时。
- **日志**：重启助手拉起的新进程原样继承原服务进程的标准输出/错误，继续写入部署方重定向的固定日志文件，不落入升级临时目录；助手自身的诊断日志逐行带 UTC 时间戳。
- **清理**：升级成功后，临时工作区内的发布包、暂存目录与旧程序包备份会被删除（任务状态 JSON 保留可查）；失败现场最多保留最近 5 个任务的目录。

升级快照默认保留最近 3 份，可通过 `[backup] upgrade_retention` 或 `DRIVEOPS_UPGRADE_BACKUP_RETENTION` 设置为 1–100 份。升级快照用于回滚，不是异机灾备。发布包应包含完整的 `driveops/` 程序目录，并使用 `driveops-<version>.zip` 或 `driveops.zip`；更新源提供的 SHA-256 摘要会在下载后校验。

**源码（git）部署**：程序目录是 git 仓库时，在线升级为覆盖式更新，不改变 git HEAD 与索引，升级后本地仓库会处于已修改状态（界面会在确认弹窗中提示）。源码部署建议使用 `git pull`（或 `git fetch` 后切到目标 tag）升级。

## API 摘要

所有 API 使用 `/api/v1` 前缀。响应格式统一为：

```json
{"ok": true, "data": {}}
{"ok": false, "error": "错误说明", "code": 400}
```

| 路径 | 用途 |
| --- | --- |
| `/system/health`、`/system/version` | 健康检查、版本 |
| `/auth/*`、`/tokens/*` | 登录、账号与 API 令牌 |
| `/platforms`、`/shifts`、`/orders` | 平台、班次和订单；订单支持 `/batch` 整班录入 |
| `/expenses`、`/expense-categories` | 支出与分类 |
| `/cards`、`/card-types`、`/discount-tiers` | 免佣卡及相关字典 |
| `/reports/monthly`、`/reports/yearly`、`/reports/efficiency` | 月度、年度和效率报表 |
| `/trash`、`/audit` | 回收站和审计日志 |
| `/backup/*`、`/settings` | 备份管理和运行时设置 |
| `/system/update-check`、`/system/upgrade/*` | 更新检查、在线升级任务 |

- 会话 Cookie 认证的写请求必须通过 CSRF 校验；API 令牌通过 `X-API-Token` 请求头发送，无需 CSRF。
- API 令牌分只读和可写权限；新令牌默认只读，令牌明文仅在创建时返回一次，数据库只保存哈希。
- 删除业务记录使用软删除；删除接口要求 `?confirm=true`。回收站中符合引用约束的数据可经确认后彻底删除。
- 列表接口通常使用 `limit` / `offset` 分页。金额在 API 中以两位小数字符串表示；日期为 `YYYY-MM-DD`，时间为 `HH:MM`。
- `GET /api/v1/orders` 支持 `date_from`、`date_to`、`platform`、`status` 与可选 `hour`（接单小时，`0`–`23`，越界或非法值返回 400）筛选；`GET /api/v1/expenses` 支持 `category` 与 `uncategorized`（为 `true` 时仅匹配未填写分类的支出）筛选。页面 `/orders`、`/expenses` 通过同名查询参数筛选（`/expenses` 下拉框未分类项使用 `category=none`），页面收到非法 `hour` 时忽略该条件。
- 完整接口定义可在启用 `/docs` 时查看。

## 统计口径

统计数据从业务记录实时计算，不保存汇总表。新增或调整指标时应同步更新本节。

### 日期与基础金额

- 班次时长为到家时间减出门时间；到家时间早于或等于出门时间时，按次日到家计算。订单按班次出门日期归属，每个自然日最多一个班次。
- 流水为订单流水金额之和；到账为已填写到账金额的订单的到账金额之和。到账为空的订单视为未结清。
- 月报和年报中的订单按班次出门日期归属；支出按发生日期归属；免佣卡成本按购买日期归属。已删除记录不计入统计。
- 时薪 = 到账合计 ÷ 在线小时数。分母为零时效率项显示“—”。比率使用 `Decimal` 计算并按固定精度展示：时薪、班均单量和单均在线分钟保留 1 位，单均到账保留 2 位。

### 净入与经营报表

- 月度支出为该月未删除支出记录金额之和；卡成本为该月购买的未删除免佣卡成本之和。
- 净入 = 到账 − 支出 − 卡成本，可为负数。工作台近 6 个月趋势使用同一口径，无数据月份按 0 计。
- 月报包含班次数、单量、在线时长、流水、到账、支出、卡成本、净入、时薪，以及该月未结清订单笔数和未结清流水；年度合计为 12 个月数据之和。
- 月报提供与上月的对比：到账、净入、在线时长三项差值对上一个月按同一口径取数；上月既无班次也无订单时不显示对比。
- 按时段分布固定 24 档（00–23），按订单接单时刻的小时归档（跨午夜订单按实际钟点归档），订单按班次出门日期归月；空档显示 0，单均到账 = 该档到账 ÷ 该档单量。订单列表 `hour`（0–23）筛选与时段图同口径（`substr(accepted_time, 1, 2)` 按接单钟点归档、按 `date_from`/`date_to` 限定班次出门日期），时段柱点击跳转后结果单量与对应档单量一致。
- 平台分解按平台统计单量、流水、到账、扣费、未结清流水、返利、单笔抽成和单均到账。扣费 = 已结清流水 − 到账，其中已结清流水 = 流水 − 未结清流水，未结清订单不计入扣费；单均到账 = 到账 ÷ 单量。返利只展示，不额外计入净入；单笔抽成只展示，不从净入再次扣减，因为平台抽成已体现在到账金额中。月报环形图提示层与图例的占比、单量、扣费、单均到账均取同一平台分解结果，不另设口径。
- 支出分类报表按分类统计金额和笔数。效率指标为：班均单量 = 单量 ÷ 班次数；单均在线分钟 = 在线分钟 ÷ 单量；单均到账 = 到账 ÷ 单量；时薪 = 到账 ÷ 在线小时数。分母为零时显示“—”。未分类筛选（API `uncategorized=true`、页面 `category=none`）匹配 `category_id IS NULL` 的支出记录；当前数据模型要求每笔支出必须选择有效分类，未分类仅作兜底口径保留。
- 班次明细为每班提供班次时薪 = 该班到账 ÷ 该班在线小时（与月度时薪同口径，分母为零显示“—”）。班次时薪分布把可计算时薪的班次按 ＜10 / 10–20 / 20–30 / 30–50 / ≥50 分桶计数，并给出时薪最高与最低的班次；零时长班次不计入分布。点击分桶筛选「班次明细」表时按服务端分桶结果附带的班次出门日期列表匹配，前端不重复判断时薪区间阈值。

### 免佣卡与提醒

- 卡片收益只统计未删除且已结清的挂卡订单：应得佣金 = Σ（订单流水 × 所属平台抽成率）；实付佣金 = Σ（订单流水 − 到账）；节省金额 = 应得佣金 − 实付佣金。回本进度 = 节省金额 ÷ 卡成本；卡成本为零或没有已结清挂卡订单时不显示。
- 临期卡仅统计未删除的卡，范围为 `今天 ≤ 到期日期 ≤ 今天 + 提醒窗口`，包含今天到期的卡，不包含已过期卡。提醒窗口默认 30 天，可在系统设置中设为 0–3650 天。

## 数据与安全约定

- SQLite 数据库位于 `<DRIVEOPS_DATA_DIR>/driveops.db`，启用 WAL；服务启动时执行迁移和完整性检查，检查失败会中止启动。
- `created_at`、`updated_at`、`deleted_at` 时间戳在数据库和 API 中使用 UTC ISO-8601；网页按当前时区显示本地时间。
- 金额以整数最小货币单位存储，计算使用 `Decimal` 和整数；API 金额为两位小数字符串。
- 密码使用 scrypt 哈希；会话与 API 令牌只存哈希。没有默认管理员凭据。
- Cookie 写请求实施 CSRF 防护；审计日志中的密码、令牌等敏感字段会脱敏。
- 业务记录日常删除为软删除，并可在回收站恢复；物理删除需要额外确认与引用校验。数据库迁移按版本执行，已发布迁移文件保持不变；迁移失败时服务不会继续启动。
- `secret.key` 与数据库都位于数据目录。请限制该目录访问权限，并做好独立备份。

## 开发与测试

安装开发依赖并运行离线测试：

```bash
python -m venv .venv
python -m pip install -r requirements-dev.txt
python -m pytest
```

测试覆盖配置、迁移、金额与时间、API 和页面、报表、备份/清理、审计、安全与在线升级；测试不访问真实网络。

## 发布流程（维护者）

发版统一使用仓库自带的 `scripts/release.py`（纯 Python 标准库脚本），避免手工打包和漏写 Release 说明。

1. **准备**：在 `CHANGELOG.md` 新增 `## [X.Y.Z] - YYYY-MM-DD` 章节并写入更新说明（`[Unreleased]` 清空），把 `driveops/version.py` 的 `__version__` 改为 `X.Y.Z`，提交所有改动保持工作区干净（提交信息建议 `发布 X.Y.Z：简短标题`）。
2. **本地预演（默认 dry-run，不推送、不打 tag、不动远端）**：

   ```bash
   python scripts/release.py
   ```

   预演会自动运行全量 `pytest`（优先使用仓库 `.venv` 的解释器），把 `driveops/` 按固定排序与固定时间戳打包成可重复的 `dist/driveops-<X.Y.Z>.zip` 和 `.sha256`，并按在线升级器的解压规则做本地预检。如网络环境需要代理，可加 `--proxy http://127.0.0.1:端口` 或设置 `HTTPS_PROXY` 环境变量。
3. **正式发布**：

   ```bash
   python scripts/release.py --publish
   ```

   脚本通过预检后依次：快进推送发布分支（默认 `master`）→ 创建并推送附注标签 `vX.Y.Z` → **草稿态**创建 GitHub Release（标题 `vX.Y.Z`，正文自动取 `CHANGELOG.md` 该版本章节）并上传 `driveops-<X.Y.Z>.zip` 与 `.sha256` 两个附件 → 确认附件上传完整后转为公开 → 匿名访问 `releases/latest` 并下载公网 zip 核对 SHA-256 与解压规则。已存在的 tag 或 Release 会被拒绝覆盖。
4. **只补发布正文**：`python scripts/release.py --update-notes` 仅用 `CHANGELOG.md` 当前版本章节更新已存在 Release 的标题与正文，不改动 tag 和附件。

凭证通过 `GITHUB_TOKEN` 环境变量或系统 git 凭证管理器（`git credential`）自动获取，切勿把令牌写入代码或文档。

## 项目结构

```text
.
├── driveops/
│   ├── api/                 # /api/v1 路由
│   ├── services/            # 业务服务
│   ├── migrations/          # 数据库迁移
│   └── web/
│       ├── templates/       # Jinja2 页面
│       └── static/          # app.css、app.js 与项目 Logo
├── tests/                   # pytest 测试
├── scripts/                 # 仓库维护脚本（release.py 发布脚本）
├── config.example.toml      # 配置示例
├── requirements.txt         # 运行依赖
├── requirements-dev.txt     # 开发/测试依赖
├── run.sh                   # Linux/macOS 启动脚本
├── Dockerfile               # 可选容器镜像
├── CHANGELOG.md             # 变更记录
└── LICENSE                  # MIT 许可证
```
