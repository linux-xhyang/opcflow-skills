# Sessions：统一 agent adapter、数据格式与后端索引

2026-11-19；helper 0.1.2，外部 JSON schema 仍为 1。

浏览版：[16 个 agent 采集与查询总览](../../.archify/architecture-sessions-agent-paths-20261119-121019/sessions-agent-paths.html)。
总览对 15 个 NativeAgentAdapter 共享的采集层作分组显示；下方完整图与路径表逐项展开全部来源。
图的源码证据固定在当前工作树快照中，helper/src 的未提交内容没有被标作主仓库 HEAD 的已提交代码。

## 对上一版架构结论的纠正

0.1.1 的实际路径为 `Registry → HopbackAdapter → Claude 格式 adapter`，
而 TRAE 走 `Registry → TraeAdapter`，并在自己的缓存里查询。
此前文档把“实现同一个 trait”解释为“架构路径已经统一”，这个结论不准确。

0.1.2 同时统一调用路径、agent 粒度、规范数据格式、后端索引和 query。
Registry 仅注册一个共同 HopbackAdapter；Claude、TRAE 等 16 个 CLI 都作为它下面的 AgentAdapter。
应用查询与会话整理统一进入 sessions.db，不再从各来源的缓存分别查询后拼接。

## 当前实现的路径

```mermaid
flowchart TD
  UI[Sessions mod / remote exec] --> CLI[helper main.rs]
  CLI --> REG[Registry]
  REG --> HB[HopbackAdapter 共同后端]
  HB --> NA[NativeAgentAdapter ×15 / 每个 CLI 一个实例]
  HB --> TA[TraeAdapter / traex]
  NA --> NE[共享 NativeEngine / index_with]
  subgraph FMTS[hopback 固定版本的 15 个格式适配器]
    C[ClaudeAdapter / JSONL]
    X[CodexAdapter / rollout JSONL]
    A[AntigravityAdapter / SQLite 与 transcript]
    O[OpenCodeAdapter / SQLite 增量]
    K[KimiAdapter / state 与 wire]
    R[KiroAdapter / metadata 与 messages]
    G[GooseAdapter / SQLite 增量]
    P[PiAdapter / JSONL]
    U[CursorAdapter / store.db]
    B[GrokAdapter / summary 与 updates]
    M[GeminiAdapter / JSONL 与 JSON]
    L[CopilotAdapter / events JSONL]
    V[CopilotVscodeAdapter / chatSessions JSON]
    H[CrushAdapter / 多项目 SQLite 增量]
    W[VibeAdapter / meta 与 messages]
  end
  NE --> C & X & A & O & K & R & G & P & U & B & M & L & V & H & W
  C & X & A & O & K & R & G & P & U & B & M & L & V & H & W --> NS[hopback native Session / 采集解析结果]
  NS -->|NativeEngine/index 保存| NC[hopback.db / 源增量解析缓存]
  NC --> NN[NativeEngine.cached agent 过滤 / base_row 归一化]
  TA --> RPC[官方 RPC thread/list]
  RPC -->|refresh_trae 成功后事务保存| TC[trae.db / 完整源快照]
  TC --> TN[read_snapshot / parse_thread 归一化]
  NN --> N[IndexedSession / 统一格式]
  TN --> N
  N --> DB[sessions.db / SharedIndex]
  HB -->|query / pin / rename / hide| DB
  DB --> OUT[共同查询 / 排序 / 分页摘要]
  OUT --> UI
```

共同的应用路径是：

```text
main → Registry → HopbackAdapter → AgentAdapter.scan / parse 归一化
     → IndexedSession → SharedIndex → 统一 query → SessionRecord → UI
```

Claude 和 TRAE 的差异集中在输入及原生操作适配。读取方式可以是日志、数据库或 RPC，
进入共同后端后使用同一种记录、索引结构和查询算法。

## 两个接口的职责

`SessionAdapter` 是共同后端的接口：providers、refresh、query、mutate、fork。
当前 Registry 下只有 HopbackAdapter 一个实现，它管理全部 16 个来源和 SharedIndex。

`AgentAdapter` 是每个 CLI 的采集/格式适配接口：

| 方法 | 职责 |
| --- | --- |
| `provider()` | 规范 CLI ID 与别名，每个实例代表一个 CLI |
| `refresh_group()` | 共享同一采集缓存的来源只刷新一次；各来源仍分别归一化输出 |
| `scan(archived, refresh)` | 采集数据，内部完成原始格式 parse，返回 `Vec<IndexedSession>`；refresh=false 可导入最后完整的源快照 |
| `mutate_native()` | 原生归档、删除等必须由 CLI/文件格式实现的操作 |
| `fork()` | 原生 Fork 或跨格式转换；不支持时明确返回错误 |

AgentAdapter 没有应用搜索 query，也不实现 pin/rename/hide。查询和会话整理属于共同后端。
TRAE 内部的 RPC `thread/list` 是采集阶段的数据源查询，与应用侧搜索 query 不同。

NativeAgentAdapter 有 15 个实例，各自对应 Claude、Codex 等 CLI；共享 NativeEngine 的增量
解析缓存。TraeAdapter 是第 16 个实例；两者都接入同一个 AgentAdapter 注册表和统一索引。

## 已支持的 16 个 agent adapter 路径

下表从 helper 的注册与封装，以及固定依赖 `avgvi/hopback@a9e57b60388512bd53329a9ecb9e39fc665aa24a`
的实际格式适配器代码提取。路径中的 `~` 属于执行 helper 的目标机器。
表中描述采集/解析支持，不代表每个 CLI 的恢复、删除或 Fork 都已做实机认证。

| 来源 ID | 格式适配器 | 原始数据 | 默认采集位置 | 实际解析入口 |
| --- | --- | --- | --- | --- |
| `claude` | [ClaudeAdapter](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/src/adapters/claude.rs) | JSONL + 标题 sidecar/index | `~/.claude/projects/<project>/<uuid>.jsonl` | scan → parse_jsonl_with_titles；读取 custom-title.json / sessions-index.json |
| `codex` | [CodexAdapter](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/src/adapters/codex.rs) | JSONL + session_index.jsonl | `~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl` | scan → parse_jsonl；读取 session_meta ID/cwd，合并标题索引 |
| `antigravity` | [AntigravityAdapter](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/src/adapters/antigravity.rs) | SQLite/protobuf 或 JSONL transcript | `~/.gemini/antigravity-cli/conversations/*；brain/<id>/.system_generated/logs/transcript*.jsonl` | scan → parse_database_session / parse_transcript_session |
| `opencode` | [OpenCodeAdapter](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/src/adapters/opencode.rs) | 共享 SQLite 数据库 | `~/.local/share/opencode/opencode.db` | find_incremental → read_db_sessions；支持 session/message/part 与 session_v2/session_message |
| `kimi` | [KimiAdapter](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/src/adapters/kimi.rs) | state.json + wire.jsonl | `~/.kimi-code/sessions/**/state.json；同 session 的 agents/main/wire.jsonl` | scan → parse；Transcript::read 重建 wire 记录，支持旧 session-meta/state.json |
| `kiro` | [KiroAdapter](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/src/adapters/kiro.rs) | JSON metadata + JSONL 消息 | `~/.kiro/sessions/cli/<uuid>.json/.jsonl；<workspace>/sess_<uuid>/session.json + messages.jsonl` | scan → parse_cli_session / parse_dir_session |
| `goose` | [GooseAdapter](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/src/adapters/goose.rs) | 共享 SQLite 数据库 | `~/.local/share/goose/sessions/sessions.db` | find_incremental → read_db_sessions；读取 sessions/messages.content_json |
| `pi` | [PiAdapter](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/src/adapters/pi.rs) | JSONL transcript | `~/.pi/agent/sessions/<workspace>/<timestamp>_<id>.jsonl` | 固定深度 scan → parse；支持自定义 sessionDir 与环境覆盖 |
| `cursor` | [CursorAdapter](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/src/adapters/cursor.rs) | 每会话 SQLite store | `~/.cursor/chats/<workspace>/<chat-id>/store.db` | scan → parse_store；读取 meta/blobs，处理 WAL 修改时间 |
| `grok` | [GrokAdapter](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/src/adapters/grok.rs) | summary.json + ACP updates.jsonl | `~/.grok/sessions/<encoded-cwd>/<id>/` | scan → parse_session；合并 message chunks、读取 summary metadata |
| `gemini` | [GeminiAdapter](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/src/adapters/gemini.rs) | JSONL 或旧版 JSON 会话文件 | `~/.gemini/tmp/<project>/chats/session-*.jsonl/.json` | scan → load_conversation → build_session；从 project marker/registry 补 cwd |
| `copilot-cli` | [CopilotAdapter](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/src/adapters/copilot.rs) | JSONL events | `~/.copilot/session-state/**/*.jsonl` | scan → parse_jsonl；目录/文件名作为 session ID fallback |
| `copilot-vscode` | [CopilotVscodeAdapter](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/src/adapters/copilot_vscode.rs) | VS Code chatSessions JSON | `~/Library/Application Support/Code/User/workspaceStorage/<hash>/chatSessions/*；globalStorage/emptyWindowChatSessions/*` | scan → parse_session；workspace.json 补 cwd |
| `crush` | [CrushAdapter](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/src/adapters/crush.rs) | projects.json → 每项目 SQLite | `~/.local/share/crush/projects.json → data_dir/crush.db` | find_incremental → load_db_sessions；合并多个项目数据库 |
| `vibe` | [VibeAdapter](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/src/adapters/vibe.rs) | meta.json + messages.jsonl | `~/.vibe/logs/session/<id>/` | scan → parse_session(meta,messages) |
| `traex` | [TraeAdapter](../../config/herdr-mod/sessions/helper/src/adapters/trae.rs) | 官方 app-server RPC | `traecli app-server --stdio → thread/list(useStateDbOnly=true)` | AgentAdapter.scan → refresh_trae/RPC → read_snapshot → parse_thread |

### 各来源共同经过的位置

15 个 native 来源的完整路径模板为：

```text
Registry → HopbackAdapter → NativeAgentAdapter(agent=<来源 ID>).scan
  → NativeEngine.refresh → index::index_with(native_adapters)
  → 对应 hopback 格式 Adapter.find_incremental
      → 文件型：默认增量逻辑调用 scan / parse
      → 共享数据库型：OpenCode / Goose / Crush 覆盖 find_incremental 直接读库
  → hopback native Session → hopback.db 源缓存
  → NativeEngine.cached(agent) → base_row + content
  → IndexedSession → SharedIndex.replace → sessions.db
```

`refresh_group="hopback-formats"` 的 15 个实例共享一次 NativeEngine 刷新；并非分别重扫全部来源 15 次。
每个实例按自身 AgentId 导出记录。TRAE 的 `refresh_group="traex-rpc"` 单独采集 RPC，但输出与后端路径相同。

### Codex 的逐函数路径

```text
NativeAgentAdapter(Codex).scan
  → NativeEngine.refresh → index::index_with
  → CodexAdapter.scan：收集 rollout JSONL，读取首条 session_meta，排除 subagent
  → CodexAdapter.parse：parse_jsonl + 正式 ID + session_index 标题
  → hopback.db
  → NativeEngine.cached(Codex) → base_row / SessionRecord + 对话 content
  → IndexedSession → sessions.db → 共同 query
```

恢复仍由返回的 resume_command 和 Herdr mod 执行；这张图聚焦历史采集、归一化和查询。

### 配置与源码边界

- helper 显式将 `CODEX_HOME` 传入 CodexAdapter.with_paths，将 `CLAUDE_CONFIG_DIR` 传入 ClaudeAdapter.with_sessions_dir。
- Grok 使用 GROK_HOME，Kimi 使用 KIMI_CODE_HOME；pi 支持 PI_CODING_AGENT_DIR、PI_CODING_AGENT_SESSION_DIR 或 settings.json.sessionDir。
- Goose 的默认数据根遵循 XDG_DATA_HOME；Gemini 的 GEMINI_CLI_HOME 被当作 home 根，再拼接 `.gemini`。
- Copilot VS Code 在当前固定版本中的默认路径硬编码为 macOS Code/User；helper 尚未为 Linux Code 路径做额外覆盖。
- Antigravity 的默认根是 `.gemini/antigravity-cli`，Kimi 是 `.kimi-code`，Kiro 是 `.kiro/sessions`；这些来自当前代码，不能套用其他工具版本的旧目录。

注册及入口证据：
[helper NativeAgentAdapter 工厂](../../config/herdr-mod/sessions/helper/src/adapters/native.rs)、
[共同后端的注册和刷新](../../config/herdr-mod/sessions/helper/src/adapters/hopback.rs)、
[upstream 格式注册表](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/src/adapters/registry.rs)、
[index 分发逻辑](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/src/index.rs)。

## 后端统一格式

内部统一类型为 `IndexedSession { record: SessionRecord, content: String }`。

- `record`：逻辑 ID、agent/cli、标题/原始标题、cwd、时间、归档状态、恢复 argv、Capabilities 等。
- `content`：该来源提供的可检索文本，在数据所属机器上进入统一全文索引；UI 摘要不返回它。
- Source `backend` 字段保留来源标识（如 hopback/trae），不表示应用走不同的索引路径。

Claude 的日志内容与 TRAE 的 RPC 对象都是原始输入，不是后端规范格式。
TRAE 解析后的记录与 Claude 解析后的记录使用同一个 Rust 类型和 sessions.db 表结构。
CLI ID 使用可扩展的字符串，不要求为 TRAE 伪造开源 hopback 库现有的 AgentId 或文件路径。

TRAE 当前 content 来自官方 preview；Claude content 来自解析后的对话消息。
统一格式、查询算法和存储不等于各来源能提供同样多的历史正文，TRAE 的 coverage 仍为 title-preview。

## 统一索引与操作

SharedIndex 独占应用侧索引、搜索和会话整理：

- `sessions`：按 `(agent, logical_id, archived)` 保存规范记录和 content。
- `session_fts`：全部来源的共同 SQLite FTS5 索引。
- `session_overrides`：统一的 pin、显示别名、hide。
- `snapshots`：完整快照导入标记，支持旧缓存迁移和失败恢复。

刷新先调用 agent scan，成功后事务替换对应来源/归档状态的快照。失败保留先前完整索引。
query 只读取 SharedIndex，执行共同 FTS、标题/目录模糊匹配、逻辑 ID 匹配和日期/目录过滤。
main 再统一完成 Space 路径边界、来源过滤、排序和分页。

pin/rename/hide 直接修改共同索引的 overrides；Source scan 无法覆盖更新后的用户整理状态。
原生删除/归档先调用 AgentAdapter.mutate_native，成功后从共同索引失效该逻辑 ID。
Fork 创建结果和 operation ID 仍由公共 Registry 日志保护，创建成功的会话进入共同索引。

`hopback.db` 和 `trae.db` 保留为采集端的增量解析/RPC快照缓存及旧状态迁移来源；
它们不再是应用搜索的两条后端路径。新版从旧完整缓存导入会话与整理状态，旧数据保持可回退。

## TraeAdapter 的具体实现

1. scan(refresh=true) 启动 `traecli app-server --stdio`，完成 initialize/initialized。
2. 请求 thread/list，使用 archived、updated_at 降序、limit=100、`useStateDbOnly:true`，
   读取 nextCursor、按逻辑 UUID 去重，拒绝游标循环。
3. 所有分页成功后事务更新源快照；20 秒截止内失败则保留旧快照。
4. read_snapshot 读取原始线程，parse_thread 将 name/preview/cwd/id/time、恢复 argv 和能力
   转成 IndexedSession；legacy pin/alias/hidden 只用于初次迁移。
5. 返回规范记录交给 HopbackAdapter，后者写入统一 sessions.db。
6. 搜索、pin/rename/hide 完全由 SharedIndex 执行，TraeAdapter 不承担应用 query。
7. mutate_native 验证 UUID 并调用官方 archive/unarchive/delete；delete 使用 --force 跳过
   交互提示并保留 CLI 的历史依赖保护。Fork 当前返回不支持。

本机和 remote 路径完全一致；Herdr 的 `exec {on: machine}` 决定在哪台机器执行，
那台机器的源缓存、规范索引、CLI 环境和操作日志留在当地。

## 验证标准

- Registry 只注册共同后端，Claude/TRAE route 指向同一后端。
- 后端注册 16 个逐 CLI AgentAdapter，TRAE 在其中，没有旁路。
- Claude/TRAE 的规范记录进入同一 SharedIndex，query 不再调用 source adapter。
- 两者的 pin/rename/hide 不调用 source adapter，共同控制过滤和显示。
- 旧整理状态只导入一次，来源更新无法覆盖用户的新别名/置顶/隐藏。
- 官方 UUID、归档/删除保护、Native日志回收、Fork日志和失败缓存继续通过进程级回归。

代码入口：

- [规范类型和 Registry](../../config/herdr-mod/sessions/helper/src/adapters/mod.rs)
- [共同后端](../../config/herdr-mod/sessions/helper/src/adapters/hopback.rs)
- [统一索引/query/metadata](../../config/herdr-mod/sessions/helper/src/adapters/shared_index.rs)
- [AgentAdapter 采集接口](../../config/herdr-mod/sessions/helper/src/adapters/agent.rs)
- [TRAE scan 与 parse_thread](../../config/herdr-mod/sessions/helper/src/adapters/trae.rs)
- [Native scan/parse 桥接](../../config/herdr-mod/sessions/helper/src/adapters/native.rs)
