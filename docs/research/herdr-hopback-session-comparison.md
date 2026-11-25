# herdr-hopback 会话实现、功能差异与 remote 补齐方案

调研日期：2026-11-19。对照对象为当前工作树的 `config/herdr-mod/sessions`；不涉及 herdr-flow 的 durable Run/Coordinator 会话。

## 结论

herdr-hopback 没有 Python 运行脚本，但它并非由 mod JavaScript 独立实现会话能力：**GPUI mod → 外部 Rust `hb` → 各 agent 数据源 + 本机 SQLite 索引**。Herdr 提供 UI、进程执行与 terminal/Space 管理；会话解析、搜索、元数据和 fork 由另一个项目 `avgvi/hopback` 实现。[U1][U2][B1]

建议保留现有 Sessions 的 Space/host 路由与 TRAE 官方接口，将 `hb` 接为其他 agent 的后端，逐步补齐交互与索引能力。**不能直接替换成原版 herdr-hopback**：它的列表和执行路径以本机为前提，缺少 TRAE；会丢失现有 remote 扫描/恢复、TRAE 归档与删除能力。[U2][U3][B2][L1][L2]

若目标是彻底取消 Python，最后需要一个 Rust 会话 helper，或扩展 `hb` 的 provider 接口以支持 TRAE RPC。当前 Herdr mod API 只有完成式 `exec`，没有可供 mod 直接驱动 app-server 多轮 stdin/stdout 的进程句柄；不能把 `scan.py` 翻译成普通 mod JS 就认为工作完成。[H1]

## 1. 核查范围与版本

| 对象 | 本次核查基线 |
| --- | --- |
| herdr-hopback mod | commit `37a79481e9c13f4b18ce19cd736ec3d5c73b30c2`，要求 `hb >= 0.2.0` |
| avgvi/hopback 后端 | commit `a9e57b60388512bd53329a9ecb9e39fc665aa24a`，Cargo version `0.2.0` |
| opcflow | HEAD `c44386e46a176cb30efb8c2eda3e001da60c2c13` + 当前工作树；本地引用以工作树为准 |
| 本机 Herdr | `herdr-app --version`：`0.1.16`；读取 installed `herdr.d.ts`、`hc schema` |

本次为源码调研和现有离线测试验证，未安装/运行 `hb`，未修改部署配置，未在真实 remote machine 上执行会话操作。远端方案是设计评估，尚未形成实机兼容认证。

## 2. 它如何做到不用 Python

```mermaid
flowchart LR
  UI[Herdr mod JavaScript] -->|exec hb --json| HB[Rust hb 进程]
  HB --> A[15 类 agent adapter]
  A --> DATA[该主机的日志或数据库]
  HB --> DB[该主机的 hopback SQLite 索引]
  HB -->|resume_command argv| UI
  UI -->|tab.new / space.new| TERM[Herdr terminal]
```

1. `findHb()` 在 PATH 和常见安装目录找二进制，检查版本并缓存。`hb()` 使用 Herdr `exec`，解析退出码和 JSON。[U2]
2. 列表首次搜索更新索引；随后输入搜索使用 `--no-refresh`，140ms debounce，sequence 丢弃旧结果。列表一次请求 60 条；后端支持 offset 分页，但该 mod 没有使用 `next_offset`。[U3][B3]
3. Rust adapters 按 agent 解析格式，保存逻辑 ID、目录、标题、消息与时间。索引按已有记录和修改时间更新；adapter 扫描并行，SQLite 使用 WAL、busy timeout 和事务。[B2][B4]
4. 恢复使用后端返回的 `resume_command` 参数数组。mod 查找已打开的 terminal，存在则跳转，否则选择目录所属 Space 或新建 Space。[U2]
5. pin/rename/hide 修改 hopback 元数据；fork 可生成目标 agent 会话文件，或返回由 agent 执行的原生 fork 命令。[B3]

后端 `pyproject.toml` 用 maturin 打包预编译 Rust 二进制，明确没有 Python 代码。采用 Homebrew/npm/二进制安装可消除运行时 Python 依赖；采用 uv/pip 分发时仍使用 Python 包管理工具，但会话逻辑仍为 Rust。[B1]

## 3. 功能差异

| 能力 | 当前 Sessions | herdr-hopback + hb | 补齐判断 |
| --- | --- | --- | --- |
| Agent 覆盖 | TRAE、Claude、Codex、Grok、Cursor、pi；后五类通用 JSONL 扫描 | 15 类专用 adapter，包括 Gemini/OpenCode/Kimi 等；没有 TRAE | 复用 hb 扩大覆盖，保留 TRAE provider |
| TRAE 会话身份 | 官方 `thread/list`、逻辑 UUID、name 优先、分页、state-db-only | 不支持 | 替换时必须保留；不可改为 rollout 文件计数 |
| 标题/目录/ID 解析 | 非 TRAE 泛化解析，Codex 存在实质缺口 | agent 专用解析、Codex payload ID/cwd、标题索引等 | hb 是值得复用的部分 |
| 搜索 | 已加载最多 400 条内匹配标题/目录/ID | 标题/消息/目录、模糊与全文排序、agent/dir/date 语法 | 优先补齐；避免先截断再查询 |
| 范围 | 默认当前 Space live pane cwd 子树；可切当前 host 全项目 | 默认本机 Everywhere；This space 排除 remote；`-d` 实际按目录子串匹配 | 保留当前默认和路径边界 |
| 分页与历史 | 最近 90 天、host 汇总后最多 400 条，再 UI 过滤 | backend offset/limit/next_offset，无需 90 天限制；mod 仅显示首 60 条 | 应实现真实加载更多 |
| 排序时间 | TRAE updatedAt；其他日志 mtime，表达最近活动 | JSON timestamp 表达会话开始；pin 优先 | 新模型拆 createdAt/updatedAt，不能直接映射 |
| 已打开会话 | 当前 focused tab label + OSC 高亮；恢复总是新 tab | 扫 terminal argv/foreground，已打开就跳转 | 组合 labels 与 argv fallback，按 host+agent+id 匹配 |
| Continue here | 无独立入口 | 查 cwd/父目录最近会话并恢复或跳转 | 可补，必须固定 machine 与 cwd |
| Pin/rename/hide | 无 | 持久元数据 | 可复用；rename 是显示别名，hide 是面板隐藏 |
| 归档/删除 | 本机 TRAE 官方 archive/unarchive/delete；其他日志移入 `.deleted` | hide/unhide，不提供对应 native archive/delete | 保留两套不同语义 |
| Fork | 无 | 原生 fork；跨 agent 转换仅 Claude↔Codex | 第二阶段，先展示 dry-run 与 warnings |
| 键盘操作 | 搜索框、过滤、行按钮 | 上下/Enter、Tab agent、pin/rename/fork/copy/hide 快捷键 | 可独立补齐，不依赖更换后端 |
| 自动刷新 | 10 秒周期 + 手动；慢请求不叠定时队列 | 首次索引、后续搜索只查缓存；没有持续 filesystem watch | 保留手动/周期增量刷新，不照搬全量 all 查询 |
| Remote machine | 传 Python 源码到目标 host，目标 Space 恢复；修改操作仅本机 | 没有完整远端支持 | 是接入的必要条件 |
| 平台依赖 | python3 + sh 的当前执行路径以 POSIX 为前提 | 预编译 macOS/Linux，arm64/x86_64；未发布 Windows target | 首轮明确支持 local macOS + remote Linux |

依据：[L1][L2][L3][U1][U2][U3][B2][B3][B5][B6]。

### 当前实现需要顺带修正的缺口

- `scan.py` 直接将文件名去掉 `.jsonl` 作为 ID。Codex 得到的是 `rollout-日期-UUID`，而非逻辑 UUID；这会传入 `codex resume`。[L2]
- 通用解析只读顶层 cwd 与 `type=user`。Codex 的 `session_meta.payload.cwd/id`、`response_item.payload`、`event_msg.payload.user_message` 没有适配，可能同时丢标题与目录；默认 Space 过滤会因此隐藏这些行。本次使用合成 Codex JSONL 验证，解析返回 `(None, None)`。[L2][B5]
- 全 host 先取最新 400 条再过滤 Space，会让当前项目的旧会话完全没有机会显示；应把范围/查询放进后端，再分页。[L1][L2]
- 列表行已有 machine 身份，但 `currentKey` 仍为 `cli:id`，且高亮异步读取没有同等 generation 防护。跨 machine 快速切换时应改用完整身份并丢弃旧焦点结果。[L1]

## 4. Remote 不是加一个 on 参数就结束

上游存在四个明确的本机假设：[U2][U3][U4]

1. `shownSpace()` 返回值显式要求 `!sp.machine`；`spaceFor()` 跳过 remote Space。
2. `findHb()` 使用本机 `home()`，缓存一个全局 HB；版本探测没有 `on`。
3. 列表/元数据/恢复前目录检查执行在本机，`space.new` 没有显式 machine。remote Space 点击中的默认 machine 语义还可能让本地会话被错误地向远端启动。
4. Continue 优先用 `focused().cwd`，未配对 host；一个远端 cwd 会被用于本机 `hb` 查询。

### 推荐的执行与身份边界

```text
App 捕获 context = {machine, spaceId, cwdRoots, generation}
  → 为该 machine 探测 helper/hb 与 agent 能力
  → exec(binary, argv, {on: captured.machine, timeout})
  → 在该机器读取数据、更新索引、返回有限 JSON
  → 结果补 host 身份并校验 context/generation
  → 在同一机器检查 cwd、匹配已打开 terminal
  → tab.new 显式 space；space.new 显式 machine
```

必须覆盖以下细节：

- **安装**：`hb` 必须在每台目标 machine 可运行。本机 mod 文件不会自动复制过去；macOS arm64 二进制不能用于 Linux x86_64。优先预编译并校验版本/平台/哈希，不要求远端 Rust 工具链。无 hb 时只降级该 host/provider，不显示本地结果冒充远端。
- **环境**：目标 host 的 HOME、PATH、XDG、agent home 和认证用于解析与运行。能力探测以 `exec(...,{on})` / `knownAgents({on})` 为准；不要把本机 `home()` 拼出的路径送到远端。hb 当前 Codex 路径硬编码 `.codex`，自定义 CODEX_HOME 需要额外适配。[B5][H1]
- **缓存**：按 machine、远端用户/配置环境隔离 binary、能力、列表和 UI 元数据。可结合 CoreInfo.id 与连接代次处理机器重建/别名变化；ID 重置后清缓存。不能复用上游单个全局 HB 缓存。[H2]
- **会话键**：`hostIdentity + agent + logicalSessionId`。machine 别名用于路由，稳定身份用于持久元数据。cwd 不是会话 ID，也不能单独用于匹配。
- **目录**：同 host 内做标准化与路径边界过滤。hb `-d` 子串匹配只能帮助缩小候选，不能证明属于 Space；跨页补拉到足够符合边界的条目。更好的 helper API 原生支持 roots/filter-before-pagination。
- **恢复**：点击时固定 host/space/cwd/ID/argv；异步目录检查后仍校验目标可用，不按新焦点重算。已打开会话判断也必须包含 host 与 agent，避免同 ID 跨机器跳错。
- **限流与超时**：每 host 串行索引/写操作，输入搜索 debounce 并优先查缓存。UI generation 只阻止旧结果覆盖，不能取消已经运行的进程；后端要有截止时间和进程回收。离线保留带 stale 状态的同 host 缓存，禁止静默执行另一 host。
- **输出**：Herdr exec 最大 8MiB；分页返回摘要，正文按需读取。上游统计 agent 数的 `--all` 和 Continue 的全量 JSON 拉取不适合大规模远端历史。[U3][U4][H1]
- **修改**：remote 首轮开放读取/恢复。之后按 capability 开放 pin/rename/hide；native archive/delete/fork 各自独立。所有操作在固定 host 上，返回失败后不乐观删除行。fork 结果 created=true 而启动失败时保留目标 ID，重试恢复，不能重复 fork。
- **平台**：当前 scanner 与上游目录检查都依赖 POSIX sh/test。若需要 remote Windows，需要原生平台检查、Windows hb 构建与各 provider 路径认证；不能由 Rust 跨平台属性推定已支持。

不建议下载远端所有历史到 Mac 再建本地索引：既增加传输，也使 fork、权限、路径与源文件一致性复杂。索引和写操作留在数据所属 host；客户端只收页摘要和按需内容。

## 5. 补齐路线与取舍

| 路线 | 收益 | 代价 | 评价 |
| --- | --- | --- | --- |
| 原版 hopback mod 直接替换 | 最快得到本机搜索/交互 | TRAE、remote、native 管理丢失 | 不推荐 |
| 保留 Sessions，接 hb，暂留 TRAE Python helper | 尽快修复多 agent 解析，获得搜索/元数据，remote 延续 | 每台 host 安装 hb；仍有 Python | 推荐作为迁移阶段 |
| Sessions + Rust helper，复用 hb，TRAE 官方 RPC | 取消运行时 Python，保持统一 host/API/错误边界 | 需要二进制发行及 provider 集成 | 推荐目标架构 |
| Fork hb 并加入 TRAE/完整 provider 查询 | 统一索引、搜索、元数据后端 | 上游接口变更、维护 fork、功能扩散 | 适合明确要给 TRAE 补全文检索时 |
| 全部重写为 mod JS + shell 工具 | 少一个自有二进制 | 各格式/SQLite/RPC/跨平台/远端碎片化 | 不建议 |
| 改 Herdr Core 暴露 session API | 各 mod 可共用原生后端 | 需要改 Core、跨端发布与升级 | 长期可讨论；当前 schema 没有该 API |

### 分阶段实施

**P0：先保证正确性和 remote 不退化。** 修正 Codex ID/cwd/title；完整 host+agent+id 高亮；统一 captured context；索引读取/时间/操作 capability 数据模型。保留 TRAE state-db-only 和官方操作。不以更换 UI 为前提。

**P1：接入 hb 并补交互。** 分 host 探测和安装约定，`HbBackend.list/query`、schema_version 验证，字段转换，真正分页；Open/Jump 去重、Continue、键盘、复制命令、pin/rename/hide。remote 先读/恢复，元数据写按能力逐项认证。搜索只查缓存，刷新在 host 调度器内串行执行。

**P2：完成无 Python 目标。** 新建 Rust helper 模块，复用 hb 后端与解析代码，TRAE 通过短生命周期 app-server stdio RPC 读取逻辑会话。helper 对外一次调用一个 JSON 响应，由 Rust 驱动内部多轮协议；保留 initialize/initialized、分页、20秒级截止时间和清理。TRAE archive/unarchive/delete 继续调用官方 CLI。将 path-based scan/parse 扩为 provider 的 records/query 接口，不强迫 TRAE UUID 假装成文件路径；hb 现有 Adapter 的 scan/parse 以 Path 为核心。[B7]

TRAE 的 pin/rename/hide 可以先做 helper 本地 sidecar 元数据；展示别名与官方 name 分开。TRAE 全文搜索需要另行核查官方历史读取 API、成本与兼容性，不能以 `thread/list.preview` 假称全文检索，也不能回退全盘扫 rollout 修复元数据。

**P3：再补 fork。** 先只支持上游已实现的 Claude↔Codex 与有原生 fork 的 provider。展示 dry-run 的 mode、warnings、目标 argv；created 与 launched 分开记录，建立操作 ID 和结果恢复。跨 agent fork 是格式转换，不能承诺原 agent 执行状态、工具环境与所有上下文等价；TRAE fork 单独评估。

建议新增 `session-model.js`、`session-backends.js`、`machine-context.js` 和独立 `session-helper/`，保留 `main.js` 的视图职责。helper 发行独立于 herdr-flow Coordinator；不让会话面板依赖 Workflow release。

### 工作量估算

以下为单工程师、代码评审与常规 fixture 测试的粗估，不含未知 remote 发行/权限问题：

| 阶段 | 估算 | 完成标志 |
| --- | --- | --- |
| P0 | 1–2 工作日 | 已知解析/身份缺口修正，本机和远端路由 fixture 通过 |
| P1 | 3–5 工作日 | 本机 macOS + remote Linux 搜索/分页/恢复与元数据 capability 通过实机验收 |
| P2 | 4–7 工作日 | TRAE 列表与官方管理不依赖 Python，二进制分平台交付、清理/超时验收 |
| P3 | 3–5 工作日 | 已支持 provider 的 fork 幂等恢复和部分成功处理通过 |

若只要搜索、去重恢复和 Continue，P0/P1 即可；若明确要求运行环境没有 Python，则 P2 是必做项。Windows 或 TRAE 全文检索/fork 需单独估算。

## 6. 验收与本次验证

| 场景 | 应达到的结果 |
| --- | --- |
| local 与 remote 出现同 agent/ID/目录 | 列表、高亮、pin、恢复与删除目标均不串 host |
| 搜索过程中切 Space/machine，旧响应晚到 | 不覆盖新列表；旧焦点结果不能改变新高亮 |
| hb 仅本机存在，或远端版本过旧/离线 | 仅对应 host/provider 报错，不回退本地数据 |
| remote 没有 Python，但已安装目标平台 helper/hb | 列表、搜索、Continue、恢复可运行；证明真正无 Python |
| 400/60 条之外存在当前项目匹配 | 查询/路径边界过滤与分页能找出；输出始终有上限 |
| `/work/api` 与 `/work/api-old`、多 roots | Space 范围不由子串误匹配；路径仅在同 host 比较 |
| TRAE 多 rollout 分片、归档、依赖保护拒绝删除 | 一个逻辑会话；官方归档状态正确；失败保留行与原因 |
| Codex session_meta/response_item/event_msg | UUID/cwd/title 正确；真实 CLI resume 成功 |
| agent 已退出、shell 留在原 terminal | 不误当仍在运行；新开恢复或正确选择活跃实例 |
| slow remote / 连续输入 / 两个面板实例 | 每 host 不堆索引进程，响应过期受控，元数据写不相互覆盖 |
| fork 写文件成功但开 tab 失败 | 记录已创建 ID；恢复重试不会再造副本 |
| 自定义 agent home、不同 CPU/OS、登录 shell PATH | 在目标 host 探测和解析，支持范围明确 |

本次运行现有 `node --test config/herdr-mod/sessions/main.test.mjs`：8/8 通过；`python3 -B -m unittest discover -s config/herdr-mod/sessions -p 'test_*.py'`：22/22 通过。它们覆盖已有管理/超时等行为，但不证明真实 remote 或所有非 TRAE 格式兼容；合成 Codex fixture 复现的缺口说明需要增加格式级测试。

源码/文档还有一处需留意：hb JSON 文档称 messages 不含 thinking，但 Codex adapter 有将旧 `agent_reasoning` 追加为 assistant 的路径。接入时不要在产品中作绝对保证，应按当前 adapter fixture 明确定义内容范围。[B3][B5]

## 7. 一方证据索引

上游链接均固定到本次 commit，避免后续 HEAD 变化影响结论。

- [U1] [herdr-hopback README](https://github.com/avgvi/herdr-hopback/blob/37a79481e9c13f4b18ce19cd736ec3d5c73b30c2/README.md)：功能、安装、外部 hb 依赖。
- [U2] [mod lib.js](https://github.com/avgvi/herdr-hopback/blob/37a79481e9c13f4b18ce19cd736ec3d5c73b30c2/mods/hopback/lib.js#L43)：45–105 binary 探测/exec；112–123 local Space；127–203 去重与恢复。
- [U3] [mod main.js](https://github.com/avgvi/herdr-hopback/blob/37a79481e9c13f4b18ce19cd736ec3d5c73b30c2/mods/hopback/main.js#L25)：25–26 limit/debounce；103–106 排除 remote；123–170 查询/旧响应防护。
- [U4] [Continue main.js](https://github.com/avgvi/herdr-hopback/blob/37a79481e9c13f4b18ce19cd736ec3d5c73b30c2/mods/hopback-continue/main.js#L25)：cwd、父目录与本机执行。
- [B1] [Cargo.toml](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/Cargo.toml)、[pyproject.toml](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/pyproject.toml)：Rust、SQLite 和二进制包。
- [B2] [adapter registry](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/src/adapters/registry.rs#L18)：15 类 provider，无 TRAE。
- [B3] [JSON interface](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/docs/json.md)：schema、时间、分页、元数据与 fork；[search.rs](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/src/search.rs#L61)：directory 子串过滤。
- [B4] [index.rs](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/src/index.rs#L71)、[store/mod.rs](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/src/store/mod.rs#L260)、[store/dirs.rs](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/src/store/dirs.rs#L32)：增量扫描、并行 adapter、WAL/事务。
- [B5] [Codex adapter](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/src/adapters/codex.rs#L99)：99–164 路径/ID/title；197–324 格式与 reasoning；410–452 scan/parse。
- [B6] [release targets](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/dist-workspace.toml#L18)：macOS/Linux arm64/x86_64。
- [B7] [Adapter trait](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/src/adapters/mod.rs#L16)：scan/parse 路径接口，TRAE RPC 需 records/query 扩展或独立 provider。
- [L1] [现有 main.js](/Users/bytedance/src/opcflow/config/herdr-mod/sessions/main.js:75)：context、扫描、host 路由、恢复/管理、过滤和高亮。
- [L2] [现有 scan.py](/Users/bytedance/src/opcflow/config/herdr-mod/sessions/scan.py:40)：TRAE RPC、逻辑 ID、管理；240–319 通用消息解析与扫描截断。
- [L3] [现有 README](/Users/bytedance/src/opcflow/config/herdr-mod/sessions/README.md:24)：当前产品功能与限制。
- [H1] [installed herdr.d.ts](/Users/bytedance/.config/herdr-app/herdr.d.ts:10)：exec、on、8MiB、readTextFile、knownAgents；公开 API 无交互式子进程 stdio 句柄。
- [H2] 本次 `hc schema`：有 machine.exec/file.read/terminal.*、CoreInfo.id；没有 agent 历史会话 list/search API。CoreInfo.id 描述为持久随机 ID，清空状态时重置。
