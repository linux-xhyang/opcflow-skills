# Herdr 自定义 mods

本目录维护 `emacs-main` 工作台使用的 9 个个人 mods，以及可单独打开的会话和 Review 入口。
功能与源码 review 日期：2026-11-25；当前验证环境为 Herdr App 0.1.18 / macOS arm64，remote 为 `yun-pc` Linux x86_64。

mods 的 JavaScript 在本机 Herdr App 中执行；`exec(..., {on: machine})` 才将命令发送到远端 Core。
远端无需复制整套 mods，但需要相应 CLI/helper 和文件访问权限。

## 功能目录

| Mod | 入口 | 实际功能 | Remote 行为 |
| --- | --- | --- | --- |
| [agent-addresses](agent-addresses/README.md) | 左侧 Agents 列表 | 保留状态分组、排序、pin、子 agent 和跳转；增加 terminal address badge | 显示 `tN`，悬停查看完整 `machine/tN`；pin 使用原 terminal 的 Core label |
| [quick-tabs](quick-tabs/README.md) | 顶部 tabs/panel controls | tabs 切换、滚轮切换；固定 `+ / Quick Commands / Flow roles / Files / Changes` 顺序，按 Space 记忆 panel；Flow roles 独立打开 overlay | 使用同一 UI；Changes 是 Herdr 自带 renderer，不是本目录的 mod |
| [quick-commands](quick-commands/README.md) | 顶部 Quick Commands | 按 Space 保存、搜索、增删改 Shell 命令和 Agent 首条提示词；点击后新建 tab | 目标是当前 Space 的 machine；agent CLI 在该 host 动态探测，跨 host 的 peek 焦点不改变执行主机 |
| [flow-roles](flow-roles/README.md) | `mod.open:flow-roles` | 展示及编辑 Simple Flow 全局/项目角色 agent、model 与继承来源，预览后保存 | 使用当前 Space 的目标机器与源 workspace；远端需要已部署 launcher，保存不影响工作中的 worker |
| [specs](specs/README.md) | 工具栏 Specs，或 `mod.open:specs` | 管理本地 SDD 需求目录、元数据、可选 active、回收站及静态索引 | 第一版仅支持本地项目；文件操作使用本地 `opc-specs` 后端 |
| [emacs-files](emacs-files/README.md) | Files 目录树 | 目录展开、Git 状态标记、单击普通文件交给 Emacs | 在源机器列目录/校验文件；本机 Emacs 通过 TRAMP 打开原文件，包括 Markdown |
| [emacs-terminal-link](emacs-terminal-link/README.md) | 终端 Cmd-click；其他平台 Ctrl-click | 接管 Herdr 已检测到的文本、代码、shader、Markdown、配置等路径，保留行列 | 解析原 terminal 的路径和 cwd，经本机 emacsclient 打开 TRAMP 文件 |
| [emacs-terminal-menu](emacs-terminal-menu/README.md) | 选择路径后右键 | 在 Emacs 打开 GUI 真正选中的路径；支持绝对、相对、裸文件名和跨行选择 | 绑定右键 terminal；绝对路径直接打开，相对路径先显示实际解析结果再确认 |
| [emacs-review](emacs-review/README.md) | 单独打开 mod，或 Emacs `C-c h a` 工作流 | 将项目与可选 target hint 交给 Emacs；Review/Finding/Finish 生命周期由 Emacs 持有，保留旧 mailbox 会话兼容 | 当前入口仅支持本机；TRAMP 文件打开不代表 Review 已支持远端项目 |
| [sessions](sessions/README.md) | `⌘⇧H`，或 `mod.open:sessions` | 历史搜索、分页、恢复/跳转、会话别名/pin/hide、按来源能力进行 native 管理、日志回收和 Fork | 源 host 上的 Rust helper 索引和管理数据；恢复仍在原 machine 运行 |
| [sessions-continue](sessions-continue/README.md) | `⌘⇧.`，或 Sessions 的目录会话按钮 | 可输入搜索并选择当前 cwd 的会话；当前目录无候选时逐级查父目录；已有会话则跳转 | 与 Sessions 使用同一个目标 host helper，不需要远端部署此 mod |

快捷键以上述 macOS 配置为准，定义在 [`../herdr-app/keys.json`](../herdr-app/keys.json)。
打开 mod 也可用 `herdr-app do mod.open '{"name":"sessions"}'` 或替换为其他 mod 名。

## 文件打开统一路径

```mermaid
flowchart LR
    F[Files 单击] --> E[共享编辑器策略]
    L[已检测终端链接 Cmd/Ctrl-click] --> E
    M[GUI 选择 + 右键] --> P[原 terminal 上 realpath 校验]
    P --> E
    E --> C[本机 emacsclient]
    C --> B[现有 Emacs server]
    B --> T[TRAMP SSH 读写远端原文件]
```

实现源位于 [`emacs-terminal-link/editor.js`](emacs-terminal-link/editor.js) 和 `editor-host.js`。
客户端固定 `--no-wait --timeout=3 --alternate-editor=/usr/bin/false`，不创建 frame；server 不可用时直接报错。
文件检查在文件所属 host 执行，emacsclient 始终在本机执行，远端 cwd 不传给本机进程。
本机 exec 预算 5 秒，TRAMP 请求 25 秒；首次远端连接可能需要在 Emacs 中完成认证或等待初始化。

远端映射在 [`emacs-terminal-link/remote-targets.js`](emacs-terminal-link/remote-targets.js)，目前为 `yun-pc → ssh:yun-pc`。
Herdr machine 名和 SSH alias 必须明确对应，Core 与 SSH 还应看到同一个文件系统视图；不能直接把 machine 的 `host`/display name 当 SSH 地址。

### Cmd-click 与选择右键的区别

- Cmd-click 依赖 Herdr 原生检测。裸文件名、TUI 手动折行的远端长路径不保证出现下划线；mod 只能处理收到的事件。
- 选择右键不依赖链接检测。在 Trae 等接管鼠标的 TUI 中，**按住 Shift 拖选**完整路径，再右键；必要时 Shift+右键。
- 右键以 `props().target.terminal` 为准，菜单打开时查询该 terminal 的 `foreground.cwd`。相对路径经真实文件系统 `realpath -e` 解析，支持 symlink/`..`，先展示结果再打开。
- 历史输出的相对路径可能来自旧 cwd，无法仅从文本推断。确认页中的目录不符合输出环境时，应选绝对路径。
- 跨行选择尝试直接拼接和空格拼接，只接受唯一存在的文件；有歧义、目录不明或文件不存在时报错，不搜索其他目录的同名文件。
- macOS 选择适配器临时复制 GUI 选择，在进程内保留并恢复剪贴板全部 item/type；原内容不输出到日志或保存到文件。

已实机验证：本机 t2k Cmd-click 复用原 Emacs 并跳行；`yun-pc/t1` Shift 拖选跨行路径后右键打开 `route-workplace.md`；远端文件保存回写。
终端 HTML、图片、PDF 等仍保留系统 opener 策略；Files/右键是用户显式选择 Emacs 的入口。

### Markdown 快照退役

`remote-markdown-link` 及 Files 内的 `remote-markdown.js` 已于 2026-11-25 移除。
终端 Markdown、Files Markdown 和右键选择全部使用 Emacs/TRAMP 原文件，不再生成新的本机快照。
layout 只注册 `emacs-terminal-link`；部署脚本会移除指向本仓库旧模块的受管软链接，不删除个人 override。
旧 `data/remote-markdown-link/`、`data/emacs-files/remote-markdown/` 若存在，是历史缓存，不参与现有运行路径。

## Sessions 的来源与能力

两个会话 UI 使用同一 Rust `herdr-sessions` 协议。helper 内的调用路径为：

```text
Sessions / Continue
  → 源 host 的 herdr-sessions
  → Registry → HopbackAdapter
  → 逐 CLI 的 AgentAdapter.scan
  → 统一 IndexedSession → sessions.db
  → 统一查询、别名/pin/hide 与能力驱动的 native 操作
```

当前索引来源为 TRAE，以及 hopback 的 15 类 adapters：Claude、Codex、Grok、Cursor、pi、Gemini、OpenCode、Kimi、Kiro、Goose、Antigravity、Copilot CLI、Copilot VSCode、Crush、Vibe。
TRAE adapter 用官方 RPC 收集逻辑会话；其他来源复用日志/数据库解析，最终都进入统一后端格式。
“可索引”不等于每个来源都可恢复、删除或 Fork；UI 以 helper 返回的 capability 为准。

重要边界：

- TRAE 搜索官方名称/preview/ID，不保证全文；旧 terminal 缺少 session ID label 且 argv 只有 `traex` 时，无法保证恢复去重。
- TRAE native archive/unarchive/delete 当前仅本机、未打开会话可用；metadata hide/alias/pin 与 native archive 是不同操作。
- 日志回收仅支持受管来源与普通 JSONL；Fork 先 dry-run，操作结果通过持久化 operation ID 避免重建。
- 目标 machine、agent 和逻辑 ID 一起构成会话身份。索引、源数据和修改留在所属机器。
- helper 需要在每个目标 host 安装；目前验证 macOS arm64 + Linux x86_64，Windows helper 未支持。
- Python scanner 留作历史测试，现有会话 UI 不运行 Python；整仓部署脚本的角色配置校验与模板摘要需要 Python 3.11+（或 3.10 加 tomli）。

详见 [Sessions README](sessions/README.md) 和 [adapter 架构说明](../../docs/research/herdr-sessions-adapter-architecture.md)。

## 布局、共享代码与持久化

[`../herdr-layout/emacs-main.json`](../herdr-layout/emacs-main.json) 挂载 `agent-addresses`、`quick-tabs`、`quick-commands`、`emacs-files`，
root 设置 `terminal_menu: emacs-terminal-menu` 与 `link_handlers: [emacs-terminal-link]`。
Sessions/Continue 是按需 overlay；Emacs Review 不嵌入 Changes。
`workspace-chrome`、`pane`、`spaces`、`changes`、`workspace-status` 等仍是 Herdr 自带 mods，不在本目录维护。

Herdr mod 导入不能越过自身目录，因此保留两组受检查的生成副本：

| 源 | 使用者 | 同步方式 |
| --- | --- | --- |
| `emacs-terminal-link/{editor.js,editor-host.js,remote-targets.js}` | Files、terminal link、terminal menu | `sh config/herdr-mod/emacs-terminal-link/sync-editor.sh`；部署时自动执行 |
| `emacs-terminal-link/path-policy.js` | terminal menu 的选择解析 | 同一同步脚本 |
| `sessions/{session-model.js,session-backends.js}` | Sessions、Continue | 修改后同步到 Continue；Sessions 包装测试检查逐字一致 |

`emacs-editor/` 是生成包，不是第二份维护源。`.d.ts`/`jsconfig.json` 是 Herdr 的类型/检查产物；升级 App 后重新 check。

| 状态 | 所有者/位置 |
| --- | --- |
| 快捷命令 | shared `opcflow.quick-commands@1`，store@2 按完整 Space ID 分桶；旧全局列表需显式 Import here |
| panel 选择、agent 状态时间 | 对应 UI mod 的 localStorage；pin 最终在 Core terminal label |
| 会话索引、metadata、Fork operations | 源 host 的 `~/.cache/herdr-sessions/<profile>/`，可通过环境变量覆盖 |
| 新 Review | Emacs 持有；Herdr 只发送 `hc-review/start@1` intent |
| 旧 Review mailbox | `~/.config/herdr-app/review-sessions/`，仅兼容升级前 session |

## 部署与依赖

在仓库根目录运行。先确认已有 Emacs server、`emacsclient` 和 SSH alias；右键路径解析还需要目标 host 的 `realpath`。
当前 Mac 使用 Coreutils realpath；`yun-pc` 使用 `/usr/bin/realpath` 和 `/usr/bin/test`。

```bash
sh config/herdr-mod/emacs-terminal-link/sync-editor.sh
./deploy-herdr.sh --dry-run --no-switch
```

整仓 `deploy-herdr.sh` 同时部署原生 Agent launcher、角色配置与七个角色模板；所有目标先 preflight 再写入，
内容不同的同名目标会保留并报错。
只安装某个 mod 时，将完整目录软链接到 `~/.config/herdr-app/mods/<name>` 并 check，再按该 mod 的 README 注册入口。
这是个人 layout/mod，不应直接改会被 Herdr 升级覆盖的 shipped 目录。已经存在的非软链接 override 不应覆盖。

Sessions 另需目标平台 helper，详见其安装说明；可只部署这两个会话入口：

```bash
config/herdr-mod/sessions/helper/deploy.sh --dry-run
```

它不替代 helper 二进制安装。远端不需要 Node/Python/Rust 来运行已安装 helper。
新增 SSH machine、其他 CPU 或 Windows 支持需要对应配置/平台适配，不能只增加 UI 名称。

## 本次 review 结论

review 覆盖当前目录的注册/布局、文件与主机路由、数据归属、CLI/Emacs 调用、兼容状态和测试；以当前工作区源码为准。

| 发现 | 处理 |
| --- | --- |
| Markdown 有独立快照入口，与 Emacs/TRAMP 路径分叉 | 已删除模块、Files 分支、旧测试和安装链接，统一路由 |
| Quick Commands 跨 host 布局终端焦点可能导致 cwd/agent 探测与 `tab.new` 所在 Space 不一致 | 已绑定到目标 Space 的 machine，跨 host 焦点使用 Space folder，新增回归 |
| 剪贴板在复制动作写入后抛错时未恢复 | 已复现并修正 finally；macOS 正常/异常两种原生测试均通过，测试独立保护原剪贴板 |
| Agents 检查模式可能启动计时器、迁移 pin 或写状态时间 | 已在 `checking()` 下跳过这些运行副作用 |
| Review launcher 未显式限制备用编辑器 | 已补 timeout/false 备用编辑器，与文件入口复用现有 server 的策略一致 |
| Windows 文件路径/右键、远端项目 Review | 保持明确不支持或未验证的边界，不把目录列举/远端文件打开当作完整支持 |

当前最主要限制是 Herdr 原生链接检测和未实现的平台适配；可靠文件操作入口为 GUI 选择右键。
已有三方 adapter/helper 的 Rust 源码本次未改动；本机/远端安装协议可用 probe 验证。

本次验证记录：89 项 JS 回归（87 项普通回归与单独启用的 2 项 macOS 剪贴板测试）、
25 项 mod Python 回归及 2 项部署 dry-run 回归通过；9 个 mod 的 `herdr-app check` 全部通过。
本机/`yun-pc` 的 helper probe 均为 0.1.2、schema 1、无 Python 运行依赖；本次没有重建 helper 或重跑 Rust 合同测试。
总 README 已核对全部 9 个模块及 15 个本地链接；Herdr 当前无加载错误。

## 验证

有测试的模块执行各自 `npm test`；Files 和旧 scanner 回归使用 Python 测试，产品运行路径不依赖它们。

```bash
node --test config/herdr-mod/quick-commands/*.test.mjs \
  config/herdr-mod/emacs-review/*.test.mjs \
  config/herdr-mod/emacs-terminal-link/*.test.mjs \
  config/herdr-mod/emacs-terminal-menu/*.test.mjs \
  config/herdr-mod/sessions/*.test.mjs \
  config/herdr-mod/sessions-continue/*.test.mjs
python3 -B -m unittest discover -s config/herdr-mod/emacs-files -p 'test_*.py'
python3 -B -m unittest discover -s config/herdr-mod/sessions -p 'test_*.py'
```

macOS 剪贴板原生测试需显式启用；它们独立保护并恢复原内容，不输出原剪贴板数据：

```bash
HERDR_MACOS_CLIPBOARD_TESTS=1 node --test config/herdr-mod/emacs-terminal-menu/clipboard.test.mjs
```

Rust helper 修改后另跑 `cargo test --locked --manifest-path config/herdr-mod/sessions/helper/Cargo.toml`。
每个 mod 修改后执行 `herdr-app check config/herdr-mod/<name>`；最后查看 `herdr-app status`。
check 不能代替实际交互：link.js 的静态检查不运行 handler，右键也要真实验证 Shift 选择、跨行文本及相对路径确认。
