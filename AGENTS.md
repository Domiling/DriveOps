# AGENTS.md — 项目约定与禁止区

本文件供人与 AI 协作时遵守。改动代码前请通读；违反禁止区的改动必须拒绝。

## 语言与文案

- 代码标识符与字符串一律英文；注释与 docstring 一律中文。
- 提交信息（commit message）使用中文。
- 提交署名：git author 保持仓库主人本人（`Domiling`）；由 AI agent 亲自执行的提交，在提交信息末尾追加一行 trailer：`Co-authored-by: opencode <noreply@opencode.ai>`（正文中文不变，trailer 属于 git 元数据，保留英文惯例）。
- 界面与 API 的用户可见文案为中文，**必须**集中在 `driveops/i18n.py` 的目录中，使用 `t("key")`（模板/服务）或 `window.I18N`（浏览器端）。禁止在其他位置内联新增用户可见文案。新增键时用 `tests` 之外的方式核对：模板中出现的每个 `t('...')` 键都必须存在于目录。

## 业务与数据纪律（禁止区）

1. **禁止硬编码**任何平台名、平台别名、费率、卡规则、折扣档、个人数据、绝对路径、端口、货币符号之外的业务常量。这些全部是用户可配置的数据或字典。
2. **金额精度**：数据库存储一律为整数最小货币单位（`*_minor` 列）；业务运算只用 `decimal.Decimal` 与整数；任何 `float` 参与金额换算都是缺陷。API 层金额为两位小数字符串。
3. **删除必须软删除**（写 `deleted_at`），禁止物理 `DELETE` 业务数据；删除端点必须要求 `?confirm=true`。
4. **迁移文件冻结**：已随版本发布的迁移 SQL 一律不改；新增变更必须新建 `NNNN_name.sql`（小写、下划线）。迁移必须幂等（`IF NOT EXISTS` + 版本表），执行失败必须让启动中止。
5. **统计口径**：不允许发明未文档化的指标；新口径必须写进 README「统计口径」并由配置或数据本身推导，统计实时计算，禁止落汇总表。
6. **不引入**：前端框架/构建链/CDN、消息推送、Docker-only 依赖或通用任务框架。定时任务仅允许本项目明确要求的数据库备份与清理轻量应用内调度；运行依赖保持最小（fastapi/uvicorn/jinja2）。
7. **安全**：密码/令牌只存哈希（scrypt / SHA-256）；审计日志写入前必须过 `audit.REDACT_KEYS` 脱敏；基于 Cookie 的写操作必须保留 CSRF 校验；不得添加默认账号密码。
8. **API 契约**：统一前缀 `/api/v1` 与响应包 `{"ok":true,"data":...}` / `{"ok":false,"error","code"}`；错误用 `errors.ApiError(status, i18n.t("err.*"))`；请求体模型 `extra="forbid"`，保持页面、API、数据库三方校验一致。
9. **范围纪律**：严格按当前里程碑实施，不为未来功能提前引入抽象层；新增表结构先做迁移与模型，再做接口与页面。
10. **测试**：关键业务操作必须有自动化测试；测试必须能在无外网环境运行（禁止测试访问真实网络）。

## 页面与样式

- 模板放 `driveops/web/templates`，样式/脚本只有 `static/app.css` 与 `static/app.js`（原生 JS，IIFE）。
- 列表页为服务端渲染（筛选/排序/分页走 GET 参数），新增/编辑通过居中弹窗（modal，复用 `.drawer` 容器的弹窗化样式）+ fetch 调用 API；所有高危动作的确认必须使用设计过的模态弹窗（`ConfirmDialog`），禁止浏览器原生 confirm；行内操作按钮一律为可见实心按钮，禁止 ghost 样式。
- 金额列使用 `.num` 右对齐；表格必须包在 `.table-scroll` 内；390px 与 1440px 宽度不得出现页面级横向溢出（内部滚动可以）。
- 外部资源一律不允许（字体/图标/脚本均随仓库分发或使用 data URI）。

## 提交检查清单

- [ ] 服务能启动，`/system/health` 返回 `status: ok`
- [ ] `pytest` 全绿
- [ ] 1440 / 390 宽度无横向溢出，金额列右对齐
- [ ] 未触碰已发布的迁移文件与 `data/` 目录
- [ ] 新文案已进 `i18n.py`；无硬编码业务常量
- [ ] CHANGELOG.md 更新
- [ ] README 与实装进度同步：功能状态表、里程碑说明跟随本次改动更新；README 不写死版本号（版本事实源为 `driveops/version.py` 与 `CHANGELOG.md`）

## 发布流程（维护者）

发版统一走仓库自带的 `scripts/release.py`（纯 Python 3.11+ 标准库，脚本自身不需要第三方依赖），**禁止手工拼 zip 或绕过脚本直接建正式 Release**。

### 固定格式约定

- **版本与标签**：版本号唯一事实源为 `driveops/version.py` 的 `__version__`；tag 固定为 `v{version}`，且必须使用**附注标签（annotated tag）**。发布提交信息格式：`发布 X.Y.Z：简短标题`。
- **冻结纪律**：已推送的 tag 与已公开 Release 的 zip 附件一律冻结，禁止覆盖 tag、强推分支或重传同名 zip；若包有问题递增新版本号重发。`--update-notes` 除外（只允许改标题与正文）。
- **Release 元数据**：`name` 固定为 `vX.Y.Z`，`body` 必须取自 `CHANGELOG.md` 中 `## [X.Y.Z]` 整节 Markdown（外加发布日期与对比链接），**禁止只写版本号或留空正文**。
- **升级包格式（在线升级器硬约束）**：资产名 `driveops-<version>.zip`，zip 内直接以 `driveops/` 开头（不得多套一层文件夹），排除 `__pycache__`/`*.pyc` 等非白名单文件，必须包含 `app.py`、`version.py`（版本号与目标一致）与 `migrations/*.sql`；同时上传配套的 `<zip名>.sha256`（`<sha256>  <zip名>\n`）。

### 标准执行步骤

1. **准备版本号与说明**：把 `CHANGELOG.md` 的 `[Unreleased]` 内容归入 `## [X.Y.Z] - YYYY-MM-DD` 章节（确保有实质更新说明，`[Unreleased]` 清空）；将 `driveops/version.py` 的 `__version__` 改为 `X.Y.Z`；同步 README 实装进度（README 不写死版本号）。
2. **测试并提交干净工作区**：运行 `pytest` 全绿，按提交规则提交（作者 `Domiling` + AI 执行时 `Co-authored-by` trailer）。
3. **本地预演（默认模式，绝不写远端）**：执行 `python scripts/release.py`。脚本会跑全量 `pytest`（自动优先用仓库 `.venv`）、打可重复 zip 与 `.sha256`、按线上升级器规则本地预检，并输出 Release 正文摘要。此模式不推送、不打 tag、不调用远端写接口。
4. **正式发布**：预演通过后执行 `python scripts/release.py --publish`。脚本会自动完成：
   - 拒绝脏工作区、非发布分支（默认 `master`）、非空 `[Unreleased]`、非快进 push、本地或远端已存在的 tag/Release；
   - 快进推送 `master`、创建并推送附注 tag `vX.Y.Z`；
   - 先以**草稿态**创建 Release 并上传 zip 与 `.sha256`，确认两个附件上传完整后再转为公开（避免 `latest` 出现传了一半的 Release）；
   - 最后用匿名请求访问 `releases/latest`、下载公网 zip 复核 SHA-256 与升级解压规则。
5. **仅补正文**：若发现已发布 Release 正文漏写或需修订，执行 `python scripts/release.py --update-notes`（只改 `name`/`body`，不动 tag 和附件，发版者仍需在改动后重新审阅 diff）。

### 凭证与网络

- GitHub 凭证只从环境变量 `GITHUB_TOKEN` / `GH_TOKEN` 或 `git credential`（系统凭证管理器缓存）读取，**禁止把令牌写进脚本、文档或提交历史**。
- 需要代理时给脚本传 `--proxy http://...`，或预先设置标准环境变量 `HTTPS_PROXY`；脚本不会自行修改你的 git 全局配置。
