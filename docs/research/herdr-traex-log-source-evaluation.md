# TRAEX native JSONL 作为 Conversation Source 的核验

2026-12-02；角色 researcher；有界本地只读调查。结论：**SUPPORTED WITH VALIDATION GATES**。建议 `TraeLog SourceAdapter` 作为 TRAEX conversations 同步的默认来源；日志缺失或部分覆盖时显式报告缺口，禁止自动 RPC fallback。native fork/control 保持独立 runtime_control RPC。这里证明的是已安装版本和本地样本的结构能力，不是官方协议完整性或跨版本保证。

## 范围与证据边界

读取 `/Users/bytedance/.trae/cli/sessions/**/*.jsonl` 的首行元数据（383 个文件），按排序每 15 个选一个、最多 25 个文件读取事件结构；25 个样本解析错误为 0。读取 `session_index.jsonl` 的首条字段以及原生 SQLite schema/元数据，不读取数据库消息正文。没有 RPC、模型调用、账户实验、原生写入、安装、源码修改或 git 操作。调查期间文件可能继续增长，计数是观察时点，非事务快照。报告仅列路径、字段、计数和结构，不包含消息、工具输入输出、reasoning 正文或凭据。

安装入口 `/Users/bytedance/.local/bin/traecli` 实际解析到 `/Users/bytedance/.local/share/traex/releases/0.219.0-alpha.2-aarch64-apple-darwin/traex`。发行目录仅见二进制 host/traex、installation JSON 与 lease 文件，没有可读原生实现源码。`traecli --help`、`traecli migrate-rollouts --help` 是本次使用的 CLI 原始证据；没有执行 migration。因为本题核验本地持久化行为，不用公开网页代替本地第一方数据。

## 已支持的结构

| 项目 | 第一方证据 | 支持程度与限制 |
|---|---|---|
| 逻辑 session/thread 身份 | 每文件首条 `session_meta.payload` 有 `id`、`session_id`、`cwd`、`cli_version`、`history_mode` 等；`state_5.sqlite:threads` 有 `id/rollout_path/cwd` | 以日志元数据 ID 建立日志身份，文件名仅作定位；有效索引路径中 362 条 ID/cwd 都匹配，1 条 ID 相同但 cwd 不同。必须保留 provenance、冲突，不把 cwd 当永久不变身份 |
| 分片与引用 | [fragment 首行](/Users/bytedance/.trae/cli/sessions/2026/11/17/rollout-2026-11-17T11-20-02-01a1e761-1046-7371-b055-9297adb80c52_01a1e784-cdad-7d10-86e4-6f718692dc2a.jsonl:1) 的 `id == session_id`，`history_base={thread_id,end_ordinal_exclusive,end_byte_offset}` | 383 文件有 15 个逻辑 ID 出现多次，后缀 UUID 不能直接当 child ID。需要 fragment/reference graph、截断边界与循环/缺失引用校验；不能按日期拼接 |
| fork/subagent | [fork 元数据](/Users/bytedance/.trae/cli/sessions/2026/11/16/rollout-2026-11-16T10-38-32-01a1e238-714c-75a2-9f1e-96795561735b.jsonl:1) 有 `forked_from_id`；其他首行出现 `agent_path/agent_role/agent_nickname/subagent_history_start_ordinal/thread_source` | 有 parent/subagent 结构；没有认证 branch DAG、fork 点与 inherited-history 语义。不能将 git branch 或 filename 后缀冒充 conversation branch |
| 标题索引 | `/Users/bytedance/.trae/cli/session_index.jsonl` 首条字段 `id/thread_name/updated_at` | 可作标题旁证；不是正文或完整会话清单。重复索引更新、缺失、清理策略需验证 |
| user/assistant | [基础样本](/Users/bytedance/.trae/cli/sessions/2026/11/03/rollout-2026-11-03T11-31-37-01a19f76-5ee7-7871-8493-9cdec36999fd.jsonl:4) 的 `response_item/message` 有 `role/content/id/phase` | 样本 user 1375、assistant 2266、developer 678；content block 观察到 input_text/output_text。证明可抽取存储正文，不证明所有系统提示或多模态内容完备 |
| 工具调用/结果 | 同一基础样本第 14/17 行 `custom_tool_call/custom_tool_call_output`，第 73/78 行 `function_call/function_call_output` | call_id/name/input 或 arguments/output；样本 custom 2990/2989，function 1452/1452。计数差不能独自判失败或丢失，可能含未完成/截断；允许 pending/orphan 状态 |
| reasoning | 同一基础样本第 33 行 `response_item/reasoning` 有 `content/summary/encrypted_content` | 样本 743 条 content 非空，summary/encrypted_content 非空为 0；能保留可见 reasoning，不承诺完整内部思维、其他 provider 内容或解密能力 |
| turn 生命周期 | 同一基础样本 `event_msg/task_started` 第 3 行、`item_completed` 第 11 行、`task_complete` 第 148 行；另见 `turn_aborted` | turn_id、thread_id、item、时间字段支持投影。response_item 与 item_completed 可能是同一 item 的不同表达，必须去重，不能双计助手/工具 |
| compaction | [compacted 记录](/Users/bytedance/.trae/cli/sessions/2026/11/06/rollout-2026-11-06T15-37-36-01a1afca-a852-7371-a773-6620e604b5df.jsonl:433) | 样本 206 条；字段包括 replacement_history、retained_context、window_id/window_number、resume_metadata、guardian_history，跨样本还见 transcript_archive_reference。须存为控制/窗口事件，不把 replacement_history 当新的用户发言，不能假定已压缩历史可完全恢复 |

其他 observed kinds：`world_state`、`turn_context`、`token_usage_record`、`inter_agent_communication_metadata`、`response_item/agent_message`、`response_item/trae_extra_info`，以及 thread_settings_applied/token_count。适配器须保留 unknown kinds 与结构来源；额外信息和 world state 不默认进入全文可见消息投影。基础样本包含重复 session_meta（25 文件共 96 条），所以解析不能假定只有文件第一条才允许 metadata。

## 增量、generation 与覆盖

`/Users/bytedance/.trae/cli/thread_history_1.sqlite` schema 给出原生增量投影的第一方结构旁证：

- `thread_history_projection_state` 有 next_rollout_byte_offset、next_rollout_ordinal、canonical_projection_version、has_revision_controls。
- `thread_window_projection_state` 有 checkpoint_generation、append_cursor、source_revision、checkpoint_json、stream_state_json。
- `thread_turns` 有 rollout_thread_id、rollout_raw_ordinal、rollout_byte_offset，以及 rollout_end_thread_id/ordinal/byte_offset。
- `thread_window_items` 主键是 segment_id/record_offset/payload_index；`thread_window_item_ids` 另外维护 thread/item/window/visible 映射。

这支持“原生以 offset、segment、revision/window 投影历史”的判断；**不证明这些字段是受支持的公共消费协议，也不证明 rollout 永远 append-only**。建议自有 cursor 保存 canonical source path、文件实例标识、已提交完整行 byte offset、边界 hash、source revision/adapter schema、fragment graph generation。末行未完整或未解析时不推进 cursor；replacement/truncation/rewrite/迁移触发重新校验与新 generation，不能沿用旧 offset。native SQLite 只作可选只读 discovery/coverage 旁证，不将其 checkpoint 写回或直接当自有 durable cursor。

覆盖反例：`state_5.sqlite:threads` 共 507 条，388 paginated/119 legacy；144 条 rollout_path 在读取时不存在，全部 archived=0。剩余有效路径 363 条。没有证据证明缺失原因是删除、云端、清理、迁移还是历史异常；不能归因为任何一种。当前目录未见 archived_sessions，native threads rollout_path 的根均落在 `/Users/bytedance/.trae/cli`。因此本机未认证 archive-root 约定，也未认证只扫 sessions 可发现全部历史。cwd 冲突具体文件为 [2026-12-01 rollout](/Users/bytedance/.trae/cli/sessions/2026/12/01/rollout-2026-12-01T16-53-33-01a230cf-2d69-7ce2-89f3-601c1cf4d83d.jsonl:1)，ID 与索引一致而 cwd 不同；不能擅自覆盖 provenance。

`traecli --help` 显示 profile 配置位于 `$TRAE_HOME/<name>.traecli.toml`；默认配置为 `~/.trae/traecli.toml`。这仅证明配置 HOME 语义，**尚未认证 custom TRAE_HOME 的 sessions/index/SQLite/archive 路径布局**。配置 adapter 使用显式 profile/source root，默认候选 `~/.trae/cli`；自定义 root 必须验证，不能扩展全 HOME 搜索、跨 profile 合并或静默退回默认账户。

`migrate-rollouts --help` 明确有 legacy → paginated 的 migration，`--apply` 才发布。这是需要检测 source replacement/generation 的真实能力证据；迁移前后格式及原子性本次未实验。首行 cli_version 横跨 21 个 alpha 版本，最多 91 文件为 0.218.0-alpha.1，最新 0.219.0-alpha.2 仅 1 个。全事件仅抽样 25 文件，不能声称所有版本已逐事件兼容。

## 对实施计划的建议与验收门槛

1. 数据 Interface 的 TRAEX 默认来源改为 `TraeLog SourceAdapter`：发现日志 → 校验 metadata/fragment references →增量保存原始结构与 provenance → 构建可见消息/工具/窗口投影。逻辑 ID 必须 namespace 到来源 profile/root；旧 RPC metadata adapter 与新 log adapter 共用 TRAEX 身份，避免产生第二套 conversation。
2. 明确返回 coverage：日志已观察范围、缺失 fragment/base、pending 工具、unknown kind、无可读日志、索引冲突、archive/root 未认证；`complete` 不能仅因 EOF 或 parse success 得出。无日志/部分日志只报告 gap 或 source unavailable；**没有自动 RPC fallback**，不启动 app-server 来补同步。
3. 保持 runtime_control 独立：现有 [TraeAdapter](/Users/bytedance/src/opcflow/config/herdr-mod/sessions/helper/src/adapters/trae.rs:29) 的 scan refresh 是 RPC；[fork](/Users/bytedance/src/opcflow/config/herdr-mod/sessions/helper/src/adapters/trae.rs:91) 是显式 thread/fork。log-first 改变数据同步来源，不改变 native fork/control 的受支持控制通道。query/get 只读 canonical，update 不调用模型、不修改 native logs。
4. 后续需要固定脱敏 fixtures 验证：同 ID 多 fragment/history_base 边界、fork/subagent 继承、同 item 双表示去重、partial-line/append/rewrite/truncate、compaction/replacement/window visibility、缺失 base 与索引路径、custom-home/archive discovery，以及未观察的多模态/未知事件。禁止从采样直接升级到“全量无损同步”声明。

阻塞摘要：没有可读原生实现/协议保证；archive 与 custom-home 未认证；144 索引路径缺失；fragment/window/revision 语义尚无稳定协议与完整 fixtures 验收。以上不阻塞 log-first 设计，但阻塞全覆盖、无损和跨版本认证承诺。
