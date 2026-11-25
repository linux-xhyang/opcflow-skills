# Sessions — Herdr 会话历史与恢复

保留 `⌘⇧H` 会话面板，新增 `⌘⇧.` 打开目录会话选择面板。
本机和 remote Space 使用同一套功能；会话数据、索引和修改留在所属机器。

运行路径为 **Herdr JavaScript mod → Rust `herdr-sessions` helper**。helper 编入固定版本的
[hopback](https://github.com/avgvi/hopback/tree/a9e57b60388512bd53329a9ecb9e39fc665aa24a) 库，
不需要另装 `hb`、Python 或远端 Herdr mod。TRAE 仍需要目标机器上的 `traecli`。
旧 `scan.py` 只保留用于历史回归，当前 mod 不执行它。

## 功能

| 功能 | 行为 |
| --- | --- |
| Agent | TRAE 官方逻辑会话 + hopback 15 类专用 adapters：Claude、Codex、Grok、Cursor、pi、Gemini、OpenCode、Kimi、Kiro、Goose、Antigravity、Copilot CLI/VSCode、Crush、Vibe |
| 搜索 | 标题、消息、ID、目录；支持 `agent:codex dir:api date:<2d`。TRAE 搜索官方名称/preview/ID，不声称支持全文 |
| Space / Host | 默认当前 Space live pane cwd；可切当前 host 全项目。目录边界过滤先于分页，`api` 不包含 `api-old` |
| 分页 | 每页 60 条，加载更多；不再用最近 90 天/全 host 400 条截断历史 |
| 恢复 / 跳转 | 同 host、同 agent、同逻辑 ID 已运行则跳转；否则在最具体的匹配 Space 开 tab，无匹配时显式在源 machine 新建 Space |
| Continue | 显示当前 cwd 的候选会话；没有会话时逐级查父目录。提供搜索框和列表，按最近活动/可用时间排序，选择后恢复 |
| 会话整理 | 本机及远端均可 pin/unpin、设置显示别名、hide/unhide。名称别名不改 agent 官方名称；隐藏不等于归档 |
| TRAE 管理 | 本机官方 `archive/unarchive/delete`；删除传逻辑 UUID，保留官方历史依赖保护。远端和已打开会话禁止 native 管理 |
| 日志回收 | 本机 Claude/Codex/Grok/pi 的受管普通 JSONL 日志可移入 `.deleted`，不重新索引；其他来源按 capability 隐藏删除入口 |
| Fork | 有原生 fork 的 agent；Claude↔Codex 转换。先 dry-run 展示方案和 warnings，再创建/打开。操作 ID 持久化，打开失败可复用已创建结果；结果不确定时要求核查，不自动重建 |
| 打开目录 | 本机系统文件管理器；远端在原 machine 打开 shell，并先验证目录存在 |
| 刷新 | 10 秒增量刷新及手动刷新；输入查询只查缓存；每 host 请求串行，迟到结果不能覆盖新 Space/筛选 |

列表时间区分开始时间与最近活动时间。由共享数据库读取的 agent 若没有可靠 per-session
更新时间，显示“开始”，不把整个数据库的修改时间伪装成会话最近活动。
默认恢复命令使用正常权限模式，不沿用 hopback 的全局 yolo 策略。

已打开检测依赖会话 label 或前台/启动 argv 中的恢复 ID。新恢复 terminal 会补 identity label；
历史 terminal 若没有 label 且 argv 只有 `traex` 等启动命令，无法可靠对应具体逻辑会话。
这种终端的恢复去重需要 CLI/Core 上报 session ID 才能保证。

## 安装

在仓库根目录执行，本机首次构建需要 Rust 和 C 编译环境；SQLite 已 bundled：

```bash
config/herdr-mod/sessions/helper/build.sh
config/herdr-mod/sessions/helper/install.sh \
  config/herdr-mod/sessions/bin/darwin-arm64/herdr-sessions
config/herdr-mod/sessions/helper/deploy.sh
herdr-app check config/herdr-mod/sessions
herdr-app check config/herdr-mod/sessions-continue
```

`build.sh` 生成平台目录和 SHA256SUMS；Linux 本机生成 `bin/linux-x86_64` 等目录。
它也接受 Rust target triple，但需要已安装目标工具链及 linker。发行二进制应由对应平台构建和验证。
Cargo.lock 和 hopback commit 固定依赖，升级需显式修改并重跑合同测试。

`install.sh` 校验传输 SHA256、执行协议 probe 后原子替换
`~/.local/bin/herdr-sessions`；旧版保存在 `.previous`。安装目录不存在时创建它。
可以用下面的命令给已添加到 Herdr 的 Linux machine 安装**已构建的对应平台二进制**：

```bash
config/herdr-mod/sessions/helper/install.sh \
  config/herdr-mod/sessions/bin/linux-x86_64/herdr-sessions --on yun-pc
```

此路径经 `hc exec --on ... -i` 传输，不要求远端 Python、Node、Rust 或已部署 mod。
若从源码在远端构建，只需把 `helper/{Cargo.toml,Cargo.lock,src,tests}` 放到远端临时目录，
运行 `cargo test --locked` 和 `cargo build --release --locked` 后安装输出。

`deploy.sh --dry-run` 只预览；实际部署只管理 Sessions 两个 mod 的链接和缺失快捷键，
保留快捷键冲突，拒绝覆盖已有 mod override，不构建/部署 herdr-flow、不切换 layout。
完整仓库的 `deploy-herdr.sh` 也会部署这两个 mod，但 helper 二进制应先安装。

回退 helper 时将 `.previous` 恢复到 `herdr-sessions`；首次安装没有 previous。
快捷键旧文件保存在 `keys.json.sessions-backup`。UI 源码可通过 git 恢复版本；旧 UI 使用
Python scanner，新 helper 的安装不会删除或修改旧 scanner 和 agent 历史。

## 使用

- `⌘⇧H`：打开/收起完整 Sessions 面板；侧栏仍可用 `pane.split {"direction":"right","mod":"sessions"}`。
- `⌘⇧.` 或“选择目录会话”：打开可搜索的目录会话列表；↑/↓ 选择、Enter 或“恢复”确认，已有 terminal 则聚焦。
- 点击行选择，再操作工具栏；“恢复”按钮直接恢复或跳转。
- ↑/↓ 选择、Enter 恢复、Tab/Shift+Tab 切 agent；上一组/下一组切换可见十条，加载更多取下一页。
- Ctrl+T 置顶、Ctrl+R 重命名、Ctrl+X 隐藏、Ctrl+Y 复制命令、Ctrl+S 切范围、Ctrl+F 打开默认 Fork 方案。
- 删除需要 5 秒内两次点击；TRAE 提示“确认永久删除”，日志来源提示“确认回收”。

## 环境和 remote 边界

- helper 在**目标机器**探测 PATH；支持 `HERDR_SESSIONS_BIN` 指定二进制，否则 PATH 优先、回退 `$HOME/.local/bin/herdr-sessions`。
- 数据来源继承目标 HOME、TRAE_HOME/TRAECLI_HOME、CODEX_HOME、CLAUDE_CONFIG_DIR、GROK_HOME；Codex/Claude 自定义 home 已显式接入 adapter。
- 默认索引位于 `$XDG_CACHE_HOME/herdr-sessions/<profile>/`（默认 `~/.cache`），profile 包含 agent home 环境。
  可设 `HERDR_SESSIONS_STATE` 改索引目录；`HERDR_SESSIONS_TRAE` 改 TRAE 可执行文件。
- helper 以 OS 文件锁串行索引/写操作，崩溃后自动释放；TRAE 完整分页成功后才替换缓存，失败保留上次结果并显示原因。
- TRAE RPC 20 秒截止；helper 28 秒结束自身进程组；Herdr exec 30 秒；UI transport 33 秒超时并释放队列。
- 主键包含 machine、agent、逻辑 ID；焦点切换后，不把已点击的恢复/元数据操作改投新机器。
- 当前已验证 macOS arm64 + remote Linux x86_64。Windows 的 helper 构建/路径/launcher 未支持；其他 CPU 目标需独立认证。
- app 两个独立 mod 不能跨目录 import，所以 Continue 带两个共享模块副本；修改共享模块后同步副本，包装测试检查它们逐字一致。

## 开发与验证

Registry 统一进入 `HopbackAdapter`，其下有 16 个逐 CLI 的 `AgentAdapter`，包括 TRAE。
agent 的 scan/parse 输出统一 `IndexedSession`，全部进入 `sessions.db`，后端统一搜索和会话整理。
Claude 等来源复用 hopback 日志解析，TraeAdapter 适配官方 RPC；源缓存不再承担应用搜索。
公共 Fork 日志为 `operations.db`，升级时保留并迁移旧记录。
详细调用路径见 [adapter 架构说明](../../../docs/research/herdr-sessions-adapter-architecture.md)。

```bash
node --test config/herdr-mod/sessions/*.test.mjs config/herdr-mod/sessions-continue/main.test.mjs
cargo test --locked --manifest-path config/herdr-mod/sessions/helper/Cargo.toml
python3 -B -m unittest discover -s config/herdr-mod/sessions -p 'test_*.py'
```

Python 仅用于保留的 scanner 回归及打包检查；产品运行无 Python 依赖。
Rust 进程级合同测试用临时 HOME/索引、假的官方 app-server 和真实 agent 日志，
覆盖逻辑分页、Codex 格式/全文、目录边界、受管回收、元数据与官方管理的差异、
断线缓存、Continue 排序和 Fork 幂等。JS 测试覆盖 host 隔离、已开跳转、
捕获上下文、分页、超时、查询串行和 Fork 打开失败重试。

上游 MIT 许可保存在 `HOPBACK-LICENSE`，随发行二进制一起复制。
设计依据：[调研报告](../../../docs/research/herdr-hopback-session-comparison.md)。
