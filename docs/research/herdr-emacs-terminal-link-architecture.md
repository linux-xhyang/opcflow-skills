# emacs-terminal-link 实现与 remote machine 适配

核对日期：2026-11-25。已实现本机 Emacs + TRAMP；`yun-pc` 已配置，并完成真实远端文件打开、行列跳转和保存回写验证。

## 当前实现

`emacs-terminal-link` 是 Herdr terminal 文件链接处理器，入口是终端 Cmd-click（macOS）或 Ctrl-click。
它没有独立界面，也不需要 Python helper。Herdr 检测链接、解析本机路径和诊断行列，mod 负责文件类型策略、文件校验及编辑器调用。

```mermaid
flowchart TD
    T[terminal 文件链接 Cmd/Ctrl-click] --> H[Herdr 检测链接与生成 LinkClick]
    H --> R[layout root.link_handlers 按顺序分发]
    R --> L[emacs-terminal-link/link.js]
    L --> P[runtime.js 文件类型与本机路径策略]
    P -->|本机文本或代码| F[本机 /bin/test -f]
    F -->|普通文件| E[本机 emacsclient → 现有 Emacs server]
    P -->|已配置远端代码| V[解析 raw 与原 terminal cwd]
    V --> Q[远端 /usr/bin/test -f]
    Q -->|普通文件| K[本机 emacsclient → TRAMP 文件]
    P -->|pass| O[后续 handler 或 Herdr fallback]
    F -->|文件不存在| O
    E -->|失败| X[抛错 → Herdr 显示错误]
```

当前 layout 仅注册 `emacs-terminal-link`；远端代码、Markdown 和文本均进入同一 Emacs/TRAMP 路径。
本机未接管的 HTML、图片、PDF 等由 Herdr 系统 opener 处理；远端文件没有本机原生 opener 目标，因此全部 handler 返回 `pass` 不会自动打开远端文件。

| 文件 | 职责 |
| --- | --- |
| `config/herdr-layout/emacs-main.json` | 注册处理器并决定顺序 |
| `config/herdr-mod/emacs-terminal-link/mod.json` | `place: none`；声明 file 链接匹配规则 |
| `config/herdr-mod/emacs-terminal-link/link.js` | Herdr adapter：注入 `exec`、`isFile`，导出 `handleLink` |
| `config/herdr-mod/emacs-terminal-link/runtime.js` | 本机/远端文本与 Markdown 链接分发，绑定原点击上下文 |
| `editor.js`、`editor-host.js` | 共享文件校验、TRAMP 映射、客户端 argv 和错误处理 |
| `path-policy.js`、`remote-targets.js` | 远端代码解析与明确 SSH alias 配置 |
| `sync-editor.sh` | 将共享策略打包到 Files mod 的导入范围内 |
| `runtime.test.mjs` | 行列、类型、远端 pass、文件不存在、特殊路径和失败行为 |
| `registration.test.mjs`、`packaging.test.mjs` | layout 注册和 Files 生成副本一致性 |

### 点击上下文与处理器接口

Herdr 提供的文件点击数据主要是：

```js
{
  link: { kind: "file", raw, path, line, column },
  source: { terminal, machine, cwd, pane, tab, space }
}
```

- `raw` 是原始链接；`path` 是 Herdr 验证过的本机绝对路径，远端通常为 `null`。
- `machine: null` 表示本机，非空表示点击来源的 Herdr machine。
- `line`、`column` 是从普通诊断路径后缀提取的 1-based 坐标；file URI 不提供这类坐标。匹配规则覆盖某种拼写，不等于 Herdr 一定能检测该拼写或提取坐标。
- `handleLink(click)` 返回 `handled` 或 `pass`，也可返回 Promise。`pass` 继续后续处理器；抛错终止分发并显示错误。
- handler 总预算为 30 秒。`exec(..., { on: null })` 在本机执行，`on: machine` 在对应远端 Core 执行。

`createEmacsLinkHandler({openFile, terminalFolder, spaceFolder})` 将 Herdr 链接上下文解析与编辑器策略分开。
`createEmacsOpener({exec, isFile, targets})` 提供共享编辑器 interface；`createLocalEmacsHandler` 保留为本机兼容入口。
`editor-host.js` 用本机 `/bin/test -f` 或远端 `/usr/bin/test -f` 校验；实测 `yun-pc` 没有 `/bin/test`。
安装版 mod 的 `fs/promises` 没有暴露 `stat`，不能用 Node 的完整文件系统接口替换它。

### 本机文件打开路径

`isLocalTextLink` 要求 file、本机来源、绝对路径和文本/代码后缀。通过后，handler 在第一次 `await` 前保存路径、cwd、argv，避免异步校验后读取发生变化的点击对象。
路径包含控制字符则抛错；`isFile` 返回 false 则 `pass`；随后调用：

```js
exec("emacsclient", [
  "--no-wait", "--timeout=3", "--alternate-editor=/usr/bin/false",
  "--", "+88:7", "/absolute/VulkanContext.cpp"
], { cwd: capturedCwd, on: null, timeout: 5000 });
```

`+88:7` 只在坐标为有效正整数时生成。路径保持为一个 argv，不拼 shell 或 Elisp。
`--no-wait` 避免等待用户关闭 buffer；不传 `--create-frame`，请求交给现有 server。
`--alternate-editor=/usr/bin/false` 让 server 不可用时直接失败。空字符串备用编辑器会启动 daemon，不能用于“禁止启动新 Emacs”。
客户端非零退出时抛错，避免再次落入系统 opener。客户端成功表示请求提交成功；尤其远端模式下，不等于 buffer 已完成加载。

2026-11-25 用户已完成安装、Herdr check 和 t2k 实际点击验证：原有 Emacs 打开文件并跳到对应行。
当次 server PID 为 55997，这是当次运行证据，不是配置常量。

## 与 Files 侧栏的关系

Files 行点击走 `emacs-files/main.js → openFile`，独立于 terminal `link.js` 分发。

| 入口 | 当前本机代码 | 当前远端代码 | 当前远端 Markdown |
| --- | --- | --- | --- |
| Terminal Cmd/Ctrl-click | 本机 emacsclient，保留行列 | 本机 emacsclient + TRAMP，保留行列 | 同一 Emacs/TRAMP 路径 |
| Files 普通行点击 | 本机 emacsclient | 同一编辑器策略，本机 emacsclient + TRAMP | 同一 Emacs/TRAMP 路径 |

两条入口都使用显式备用编辑器 false、客户端连接 timeout 3 秒和独立 argv。
本机 exec 预算 5 秒；TRAMP exec 预算 25 秒，给首次连接预留时间并限制在 Herdr 的 handler 总预算内。
Files 在 `checking()` 模式跳过目录读取和 watcher，安装版检查仍会加载共享模块并渲染界面。

## 远端实现：本机 Emacs + TRAMP

按用户选择，远端代码与 Markdown 均通过 TRAMP 打开；快照模块及 Files 独立暂存分支已于 2026-11-25 移除。
这需要分别决定文件所在机器和客户端执行机器：文件校验在远端，emacsclient 在本机，远端读写由本机 Emacs 的 TRAMP 完成。

```mermaid
sequenceDiagram
    participant T as Herdr remote terminal
    participant H as link handler
    participant C as remote Core
    participant E as local Emacs server
    participant S as SSH target
    T->>H: raw + machine + cwd + line/column
    H->>H: 捕获上下文、查 machine 映射、解析远端路径
    H->>C: exec /usr/bin/test -f remotePath，on=machine
    C-->>H: 文件校验结果
    H->>E: 本机 emacsclient +88:7 /ssh:yun-pc:/absolute/code.cpp
    E->>S: TRAMP 经 SSH 读取文件
    S-->>E: 远端文件内容
    Note over E,S: 用户保存 buffer 时由 TRAMP 写回远端
```

### 已核对的 machine 映射

只读核对 `hc machine ls --json` 与 `ssh -G yun-pc` 的结果：Herdr 的 `name`、`target` 为 `yun-pc`，当前 connected；SSH alias `yun-pc` 解析为用户 `yun`、端口 22。
Herdr 的 `host` 字段是 `yun`，不能直接拿它作为 TRAMP SSH host。
Core 与 SSH 均实测连通，且能访问同一临时文件；TRAMP 真实打开与回写也已验证。

当前 `remote-targets.js` 的显式配置：

```js
const remoteTargets = {
  "yun-pc": { method: "ssh", host: "yun-pc" }
};
```

使用 `/ssh:yun-pc:/absolute/code.cpp` 可以复用 SSH alias 的用户、端口和连接设置。
不要默认把任意 Herdr display name 当成 SSH host。无映射时给出清楚的配置错误。
Core 校验路径与 SSH 访问路径必须属于同一主机、用户及文件系统视图；容器或不同 mount root 场景需要额外路径映射。

### 远端代码路径解析

远端 `link.path` 为 null，无法只把当前 `emacsArgv` 的 `on` 改成远端。
`path-policy.js` 从 `raw` 解析远端 POSIX 路径，再使用点击来源 cwd 解析相对路径。

退役的 Markdown 暂存方案仅允许 Markdown 且禁止所有 `..`。当前通用解析器处理 file URI、诊断后缀、标点、控制字符和相对路径，允许代码及 Markdown 的父目录访问。

代码解析器支持诊断坐标、首行范围、句末标点与 file URI。坐标优先用 Herdr 有效的 `line/column`，只有缺失时才使用 raw 的诊断坐标；file URI 不生成行列。
禁止把任意 raw 当作 TRAMP 方法或 host，TRAMP 前缀只来自受控映射，远端文件名保持独立 argv。

当前 Markdown handler 先尝试 `source.cwd` 和同 machine 的 space folder；都读不到时，调用 `hc get <capturedTerminal> --json`，核对 address 与 machine 后尝试 `foreground.cwd`。
实际 `yun-pc/t1` 的 `source.cwd` 是启动目录 `/home/yun`，前台 Trae 的 cwd 则是 worktree，旧策略会解析错相对文件。
修正后优先使用已核对的原 terminal foreground.cwd，再回退 `source.cwd`、同 machine 和同 space 的 folder。
解析出明确路径但文件不存在时报告错误，不继续遍历其他 cwd 来挑选同名文件。所有 fallback 绑定原点击上下文，不能改查异步结束时的 active space。

### 接口与改动范围

编辑器策略集中到一个小 interface：

```js
openFile({ machine, path, line, column });
```

这里 `path` 必须已经解析为文件所在机器的绝对路径。terminal adapter 负责 `raw/cwd`；Files adapter 使用目录树已知的绝对路径。
编辑器模块内部查 machine 配置，选择本机文件或 TRAMP 文件，统一 argv 与失败处理。
当前提供本机与 TRAMP 两种行为，没有引入 adapter 注册系统。Herdr `exec`、文件验证、映射配置作为注入依赖。

| 位置 | 已实现变更 |
| --- | --- |
| `path-policy.js` | 代码/Markdown URI 和诊断解析，允许 `..` 规范化 |
| 编辑器模块 | 统一 no-wait、timeout、备用编辑器、坐标、machine → TRAMP 配置 |
| `emacs-terminal-link/link.js` | 注入远端验证和原 terminal cwd 查询能力 |
| `emacs-terminal-link/runtime.js` | 增加远端代码解析与调度；本机行为保持现有接口结果 |
| `emacs-files/main.js` | 所有普通文件调用同一编辑器模块 |
| layout | 仅注册 `emacs-terminal-link`，右键路由到 `emacs-terminal-menu` |

安装版检查证实 mod 导入不能越过自身目录。源代码集中于 `emacs-terminal-link`，`sync-editor.sh` 生成 Files 的 `emacs-editor/` 包。
Files 只从自身目录导入。修改源文件或映射后必须同步；`deploy-herdr.sh` 自动同步，`packaging.test.mjs` 检查副本与源逐字一致。
这保留一个维护位置，同时满足两个 mod 的运行和独立检查范围。
TRAMP 不使用 Markdown 的下载缓存，不受其 1 MiB 文本读取上限影响；加载大文件的性能由 Emacs/TRAMP 和网络决定。
`--no-wait` 下首次 SSH 登录、认证或加载问题可能出现在 Emacs 中，不能只用 Herdr 的客户端退出码判断完整加载成功。

### 其他远端模式

| 模式 | emacsclient 执行位置 | 文件参数 | 适用情况 |
| --- | --- | --- | --- |
| TRAMP（建议） | 本机 | `/ssh:alias:/absolute/file` | 复用本机 Emacs，并编辑原文件 |
| 远端 server | 远端 | `/absolute/file` | 已有可访问的远端 Emacs，用户希望在那里编辑 |
| 本机快照（已退役） | 本机 | 本机缓存路径 | 旧调研方案，当前不再产生或打开此类缓存 |

远端执行 emacsclient 本身不会把文件发送到本机 Emacs。
转发 Emacs server socket 是另一条可行但部署更复杂的路径，当前目标无需增加 server 转发。

## 实施后的验收

本次结果：编辑器及链接回归 19 项、Files Markdown 6 项、remote Markdown 18 项、Files UI contract 4 项通过；两个安装版 mod check 通过。
使用真实 `yun-pc` 临时代码文件验证共享 opener 和完整 remote handler：相对路径 `../file.cpp:3:2` 解析正确，本机 Emacs buffer 为 `/ssh:yun-pc:/tmp/...cpp`，行号 3、0-based column 为 1。
经 Emacs `save-buffer` 写入验证标记，SSH 读取远端确认一致；临时 buffer、文件与目录已清理。原 Emacs server PID 55997 被复用。
首次冷连接测试发生等待并超出预算；终止该测试创建的 SSH 进程后 Emacs 恢复响应，随后打开、跳转、重连保存均通过。
因此首次认证或初始化仍可能要求查看 Emacs 提示；客户端成功不代表所有远端初始化都已结束。本次验证直接驱动真实 handler/opener，远端终端的实际 Cmd-click 尚未由用户确认。

### yun-pc/t1 的实际点击限制

用户进一步确认 t1 上 Cmd-hover 没有下划线；这发生在原生检测层，尚未调用本 mod。
查看 t1 当前画面可见短文件名 `BBQSurfaceTexture.cpp`，以及 TUI 手动分行输出的完整远端路径。
核对安装版本对应的 `v0.1.18` 源码：

- `links.rs` 的 Ghostty 路径规则要求路径形状（如 `./`、绝对路径或目录斜杠），裸文件名不会触发。
- `vt.rs::link_at` 区分终端自动软换行与程序手动分行；后者走 `LinkScan::Joined`。
- `terminal.rs::link_at` 只在 Joined 候选为原生 `Target::File` 时接受它，而远端 `links::resolve(..., remote=true)` 不生成本机文件目标。这使远端手动折行路径无法通过 Joined 判断。
- mod 正则负责筛选已经检测到的候选，不能改变原生检测，也不能使短文件名自动成为候选。

本机终端中远端路径或示例路径即使显示下划线，也依然以本机来源解析；本机文件不存在时 `path:null` 会使当前本机 handler 返回 pass。
这不能作为远端 Cmd-click 成功的证据。

相对路径 cwd 的独立缺陷已通过回归复现并修正，目前链接/编辑器回归共 20 项。
让 App 原生识别并整体高亮远端手动折行路径需要调整 Joined 检测。但“点击后打开完整文件”可以利用 mod 兼容，不必修改 App。

### 当前采用的 mod 兼容：选择后右键

片段恢复曾在读取到目标屏幕时通过，但实际点击中 Core 只返回当前 43 行，没有包含用户在 GUI 中查看的旧路径。
因此不能用 Core 当前文本保证还原 GUI 旧输出；片段猜测和扩大 Cmd 匹配规则已移除。
按用户选择，使用 `emacs-terminal-menu`：明确选中完整路径，右键“在 Emacs 打开选中路径”。
root 的 `terminal_menu` 指向个人 mod，其他原菜单操作保留；程序接管右键时可用 Shift+右键。
Trae TUI 接管普通拖选时，应按住 Shift 拖选，让 Herdr 取得 selection；TUI 内部高亮没有发布为 Herdr selection。
菜单会给出对应提示，并只在焦点属于同一右键目标 terminal 时使用较新的 focused selection。

```mermaid
flowchart TD
    S[用户明确选择完整路径] --> M[右键个人 terminal menu]
    M --> C[捕获 target.terminal 与 selection]
    C --> T[复制目标 GUI 选择并恢复完整剪贴板]
    T --> P[解析路径与行列]
    P -->|绝对路径| R[目标机器 realpath -e]
    P -->|相对路径| D[菜单打开时原 terminal 的前台 cwd]
    D --> R
    R -->|相对路径| V[显示解析结果，用户点打开]
    R -->|绝对路径| E[共享 openFile → 本机 Emacs/TRAMP]
    V --> E
```

- 文本来自 GUI 实际选择，不依赖当前屏幕、Core 历史或活动 space。
- `target.terminal` 和 selection 在菜单初始化时捕获；操作前检查选择仍一致。cwd 通过原 terminal 的 `hc get` 查询，只信任 `foreground.cwd`，不使用旧启动目录。
- 绝对路径不需要 cwd。相对路径经目标机器的 `realpath -e --` 解析，遵循真实 symlink/`..` 语义；确认页显示实际完整路径，防止旧输出相对路径误用当前目录。
- 跨行选择尝试直接拼接和空格拼接，只接受唯一实际文件；有歧义时拒绝打开。
- macOS JXA 选择适配器在进程内保存剪贴板全部 item/type，触发目标终端复制，只返回所选文本并恢复原数据。文本和富文本恢复已实机验证。
- `emacs-editor/` 由同一源代码同步，继续复用本机 Emacs，不启动新实例。Markdown 与其他文本共用此路径。

选择/路径/注册回归 12 项通过，包含真实文件系统 symlink/`..`、跨行歧义、源机器固定、相对路径取消及 GUI 选择状态校验。
安装版菜单 check 已通过。以 t1 真实 `BBQSurfaceTexture.cpp` 驱动 selected-path opener，跨行绝对路径与基于其前台 cwd 的相对路径都打开到同一 TRAMP buffer 的第 328 行。
2026-11-25 用户在 `yun-pc/t1` 按住 Shift 拖选 `/home/yun/.agents/skills/lark-doc/` 与下一行 `references/genres/route-workplace.md`，
通过右键菜单确认本机现有 Emacs 正常打开 `route-workplace.md`，完整 GUI 选择→右键→Emacs 链路验证通过。
App 源码构建准备已停止并清理；没有构建或安装新的 App。

1. 本机回归：代码、shader、Markdown 保留行列；HTML/图片/PDF 行为；server 不可用时不启动新 Emacs。
2. 路径回归：绝对、相对、`../`、空格、Unicode、file URI、无效坐标；Markdown 原限制不变。
3. 远端路由测试：`test -f` 的 `on` 是捕获的 remote machine，emacsclient 的 `on` 是 null；验证后切 tab/space 不改变目标。
4. 失败测试：无映射、文件不存在、Core 不可用、SSH 不可用；失败不会打开本机同名文件或启动新 server。
5. 安装版 `herdr-app check` 验证模块导入与 layout 注册。
6. 在 `yun-pc` terminal 点击带行列的实际代码链接，检查本机 Emacs `buffer-file-name` 为对应 TRAMP 路径、行列正确；Files 打开同一文件应复用该 buffer。
7. 用临时远端文本验证保存后远端内容更新，再清理临时文件；SSH 连通性与 Core connected 分别验证。
8. 远端 Markdown 由三个文件入口共用 Emacs/TRAMP，layout 不再注册快照模块。

## 证据与关联文档

- 当前实现：`config/herdr-mod/emacs-terminal-link/{mod.json,link.js,runtime.js}`。
- 当前 Files 路径：`config/herdr-mod/emacs-files/main.js` 的 `openFile`。
- 当前 Markdown 打开：`emacs-terminal-link`、`emacs-files`、`emacs-terminal-menu` 的共享编辑器策略。
- 安装版接口：`~/.config/herdr-app/AGENTS.md` 的 Terminal link handlers、`herdr.d.ts` 的 `LinkClick` 与 `exec`。
- [Files/emacsclient 原始调研](herdr-files-emacsclient.md)：GNU Emacs server、TRAMP 与 argv 的 primary-source 依据。
- [已退役的远端 Markdown 调研](herdr-remote-markdown-link-opening.md)：保留历史检测、分发及缓存方案依据。
- GNU 文档：[Remote Files](https://www.gnu.org/software/emacs/manual/html_node/emacs/Remote-Files.html)、[emacsclient Options](https://www.gnu.org/software/emacs/manual/html_node/emacs/emacsclient-Options.html)。
