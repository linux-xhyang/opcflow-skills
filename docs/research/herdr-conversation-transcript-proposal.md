# Conversation canonical transcript、FTS5 与工具切换连续性方案

2026-12-02；researcher；结论 **PASSED（有界方案评估完成，不是实现/实机认证）**。

MAIN更新：按用户最新决策，未来三来源同步统一采用Claude/Codex/TRAE原生JSONL；TRAE使用TraeLog SourceAdapter，缺失/partial日志不自动RPC补采。原生Fork/控制RPC仍归runtime driver。下文Before描述现有产品RPC路径，After及实施以[最新Source/CLI计划](herdr-conversation-source-cli-plan.md#trae-原生jsonl用户新决策取代前版历史rpc同步)为准；本次仅修订方案。

## 结论

建议分期增加 conversation 级 durable normalized source ledger，再把经过审计的 canonical transcript 提升为逻辑列表、全文搜索与上下文 projection 的主数据。保留原始来源与现有缓存，直到三个解析器的覆盖、重复识别和分支行为通过验收。

核心关系是：**原生历史 → 有来源的 canonical 内容 → 可重建 FTS → 可预算、可验证的目标工具上下文 projection**。数据库中的消息不会自动进入模型。完整可见历史与原生可恢复执行状态不是同一个保证：加密/未导出的 reasoning、未暴露工具内部状态、审批、shell/MCP 连接、活动任务和文件回滚状态不能靠 typed messages 重建。

当前工作区 helper **0.2.1** 已有 conversations.db 的稳定 ID、bindings、segments、switch journal；尚无 canonical messages/parts/attachments 或 conversation FTS。当前 Switch 是从最新 active binding 的 raw 导出生成普通新会话 prompt，不是原生 transcript import。Codex A → Claude B 新增任务 → Codex C 时，C 可以接收 B 的投递文本，但直接 `codex resume A_UUID` 仍缺 B 新增内容。原始 A_UUID 不会因 canonical DB 更新而变新；必须通过经版本认证的原生 materialization/普通上下文投递，或默认新建 C binding，再验证 applied_revision 后激活。

本报告只写此文件，不生成图、不修改源码、不执行迁移、安装、真实账户 prompt/fork 或 git。已读取 research 技能；遵循 worker 合同不启动子 agent/new flow。源码依据是**此次读取的当前工作区文件**，包含未提交内容，未引用 HEAD 作为这些文件的状态证明。版本来自 [Cargo.toml](../../config/herdr-mod/sessions/helper/Cargo.toml#L3)，不是已安装二进制探测结果。

## Before：已实现的真实拓扑

```text
[已实现] Claude projects JSONL / Codex sessions rollout JSONL
    → hopback parsers / NativeEngine → hopback.db native parsing cache
    → IndexedSession(record, flattened search content)
[已实现] TRAE thread/list(state DB metadata + preview)
    → trae.db snapshot → IndexedSession(record, preview)
全部 → sessions.db SharedIndex(native rows + session_fts + overrides/fingerprints)
    → native query/filter/sort → native offset pagination
    → associate_record + ConversationStore.identity 注释 → UI 原生行

[已实现] conversations.db (默认 durable state 路径)
    settings(machine_id) + conversations(revision/active_binding)
    + bindings(profile/namespace/native_id) + segments + switches
    → UI conversation_key / active-inactive guard / pending switch 状态

[已实现] Switch 从 active binding 单独读取原始来源
    Claude/Codex 原始 JSONL 或 TRAE thread/read + turns/list(full)
    → raw JSON 普通 handoff prompt + loss_manifest
    → hc run 新原生会话 → marker/native ID/Core terminal 核对
    → conversations.db 原子提交 active_binding/segment 与 lifecycle revision
[尚不存在] conversation canonical transcript / typed events / conversation FTS
```

证据：[native.rs:39](../../config/herdr-mod/sessions/helper/src/adapters/native.rs#L39) 从 `Session.content` 构建搜索内容；[trae.rs](../../config/herdr-mod/sessions/helper/src/adapters/trae.rs) parse_thread 仍仅 preview；[SharedIndex:24](../../config/herdr-mod/sessions/helper/src/adapters/shared_index.rs#L24) 表结构；[main.rs:159–218](../../config/herdr-mod/sessions/helper/src/main.rs#L159) 原生查询先于 identity 注释；[conversation.rs:76](../../config/herdr-mod/sessions/helper/src/conversation.rs#L76) durable schema；[switch.rs:24](../../config/herdr-mod/sessions/helper/src/switch.rs#L24) 计划与导出；[switch.rs:168](../../config/herdr-mod/sessions/helper/src/switch.rs#L168) source export；[switch.rs:202](../../config/herdr-mod/sessions/helper/src/switch.rs#L202) handoff/launch argv。

默认 `conversations.db` 在 `$XDG_STATE_HOME/herdr-sessions` 或 `~/.local/state/herdr-sessions`；cache 在 `$XDG_CACHE_HOME/herdr-sessions/<cache_profile_id>` 或 `~/.cache/...`。显式 `HERDR_SESSIONS_STATE` 会让 cache 与 durable 指向同一指定目录，不能声称所有部署都已物理分离。[durable_dir](../../config/herdr-mod/sessions/helper/src/conversation.rs#L65)、[cache_dir](../../config/herdr-mod/sessions/helper/src/main.rs#L77)。

当前 schema 没有 messages 表，也没有声明 FK 或 `foreign_keys=ON`；conversations.revision 在 commit_switch 时递增，**不是每次源消息写入递增**。已有 switches.result 会保存 launch_command，其 prompt 包含 raw source，因此已有 durable journal 可能保留历史副本；“仅身份库”指无结构化 transcript 主数据，不代表数据库没有任何消息文本。[schema](../../config/herdr-mod/sessions/helper/src/conversation.rs#L82)、[result](../../config/herdr-mod/sessions/helper/src/switch.rs#L53)、[commit_switch](../../config/herdr-mod/sessions/helper/src/conversation.rs)。

sessions.db 的 FTS 是普通内容存储 FTS5，不是 external-content；`replace` 在本库事务中写 sessions/FTS/fingerprint 并删除消失的 native rows。当前搜索仍读取源 record/content、组合 fuzzy/exact/FTS rank，按 native 行分页后再关联 conversation，因此同一逻辑会话可以多行出现；total 也是 native 行数，不能在 UI 收到一页后去重就称逻辑分页。[SharedIndex replace](../../config/herdr-mod/sessions/helper/src/adapters/shared_index.rs#L42)、[query](../../config/herdr-mod/sessions/helper/src/adapters/shared_index.rs#L214)、[main pagination](../../config/herdr-mod/sessions/helper/src/main.rs#L200)。此次代码未见独立 SharedIndex.lookup 注释表；当前注释来自 `identity/associate_record`，不按任务中的“lookup annotations”泛称虚构实现。

## After：建议拓扑（全部属于提案）

```text
Claude/Codex/TRAE 原生 JSONL（继续保留、保留原生 ID）
  → audited source collectors(parser_version + cursor + source generation)
  → [新增 durable] source ledger + provenance + gaps/coverage
  → [新增 durable] branch-aware canonical messages/revisions/typed parts/tool pairs
       ├→ [新增可重建] search_documents → external-content FTS5
       │     → conversation aggregate/filter/collapse/pagination → 逻辑会话 UI
       └→ [新增投递] closed-turn checkpoint → branch/context selector
             → target projection + budget/loss manifest
             → 现有 Switch journal/Core launch/native receipt
             → binding applied_content_revision + active segment

conversations.db 继续拥有 identity/lifecycle
  + 新 transcript/search schema（同一 SQLite 文件以获得本库事务一致性）
sessions.db/hopback.db/trae.db 保持兼容搜索与来源缓存，审计完成后才降为辅助
```

MAIN 可按上述状态画 before/after；不要画 canonical DB → 原始 A_UUID 自动同步的箭头。新库不负责替代厂商会话运行时。

| 差异 | 当前 | 建议 |
| --- | --- | --- |
| 历史所有者 | 原生 logs/turns，switch journal 有投递副本 | canonical 记录所有**已捕获可见历史**，原生来源保留 |
| 搜索单位 | native session flattened 文本，TRAE preview | 消息/part 文档，按 branch/conversation 汇总 |
| 内容 revision | 原生字节 hash、生命周期 revision | 独立 content_revision + closed checkpoint + applied_revision |
| 去重 | 原生索引 ID/fingerprint | native event provenance，保留重复内容，识别 handoff 投影副本 |
| 连续性 | 每次最新 raw prompt 投递新 native session | 从 canonical branch 构建上下文，验证目标已应用后激活 |
| 完整性 | JSONL 可解析率或 turns 分页结束 | 显式 source/visible/semantic/projection 四层 coverage 与 gap 清单 |

## 当前完整性的准确解释与风险

1. `switch.rs:178` 的 complete 是“16MiB 范围内原始 JSONL 无 malformed record”，不是活动分支选择正确、所有历史记录在场、附件可读取或语义完整；`switch.rs:183` 的 complete 是 turns/list 分页结束后赋 true，不是 reasoning/compaction 之前内容可得。没有缺失内容证据时不能断言其存在，也不能把这个 bool 升格为 native-state 完整性。
2. `switch.rs:202` 会在 96KiB 预算内截断 raw 文本；它可以截在序列化 JSON 中间（UTF-8 安全不等于 JSON/turn 完整）。已有 loss_manifest 与明确 accept_loss 闸门，应保留；canonical 全量存储以后仍须在完整消息边界构建投递预算。
3. 目前 B 的第一条 user prompt 内含 A raw history。再次导出 B 会包含该 handoff，再包裹一层；反复切换导致重复内容、指数式嵌套倾向与预算浪费。canonical ingest 必须把 projection 副本与新写内容分开，不能简单按全文 hash 去重，否则用户真正重复输入的任务会丢失。
4. marker/native ID/Core status 证明输入投递与身份关联，不证明模型内部所有历史均在上下文窗口，也不证明没有压缩/附件丢失。active 是 lifecycle 属性；fresh 是某 branch closed checkpoint 已被该 binding 投递的独立属性。[reconcile](../../config/herdr-mod/sessions/helper/src/switch.rs#L85)。
5. [UI resume guard](../../config/herdr-mod/sessions/main.js#L317)、[model guard](../../config/herdr-mod/sessions/session-model.js#L31) 已阻止 inactive/pending 行从面板直接 resume；用户绕过 UI 手动恢复旧 native UUID 仍会得到旧原生内容，无法由 DB 强制补齐。外部新增写入必须再次 ingest 并标 divergent。

TRAE 目前 Switch 已调用 official `thread/read`、`thread/turns/list(itemsView=full)`，与 native list preview 不同；这属于代码已经使用的导出路径，不代表本研究做了账户级覆盖认证。此次 `/tmp/herdr-trae-protocol` 与 `/tmp/herdr-codex-protocol` 不存在，未重新生成协议；前次研究的协议证据不可伪装本次本地读取。依任务的明确能力约束，**禁止 cloud-only/unstable `ThreadResumeParams.history`**；不把 schema 字段、任意 path 或普通 prompt 当受支持的原生 import。此次未取得新增官方跨运行时 materialization 支持证据，因此“原生 materialization”仅为未来经官方/版本认证才可启用的可选路径。当前可核查投递方式以 [launch_argv](../../config/herdr-mod/sessions/helper/src/switch.rs#L203) 的普通新会话 prompt 为限。[前次协议评估](herdr-sessions-switch-evaluation.md) 作为历史研究记录，非现行生成协议版本证明。

## 两种范围与推荐

**最小 durable normalized source ledger**：记录每 binding 的事件来源、cursor、原始可见 payload 与解析版本，以身份连接；继续 native 列表/搜索；Switch 先利用 ledger 避免重复复制、构建摘要。风险低、可渐进，但 conversation 阅读/搜索仍需临时拼接，不能把 ledger 宣传为完整主 transcript。

**Conversation primary transcript owner**：typed 内容、分支、修订与投影关系成为逻辑产品历史的权威；FTS/search、阅读器和 projection 全部派生。获得跨工具搜索与续接一致性，代价是长期 parser 兼容、缺口恢复、隐私删除和历史迁移责任。推荐分期达成后者，而不是一次把旧 flattened 搜索文本升级为全文主库。

## 建议数据契约与 SQL（新 schema，不是当前数据库）

保留现有表身份；迁移时重建必要 FK，连接必须设置 `PRAGMA foreign_keys=ON`。`lifecycle_revision` 继续用于 Switch CAS；新增 `content_revision` 用于 ingest，不能复用当前 revision。以下 DDL 说明最小可实施新增表，引用现有 `conversations(id)`、`bindings(id)`；不作为可直接运行的生产迁移脚本。

```sql
PRAGMA foreign_keys=ON;
CREATE TABLE branches(
 id TEXT PRIMARY KEY,
 conversation_id TEXT NOT NULL REFERENCES conversations(id),
 parent_branch_id TEXT REFERENCES branches(id), fork_message_id TEXT,
 title TEXT, UNIQUE(id,conversation_id)
);
CREATE TABLE transcript_state(
 conversation_id TEXT PRIMARY KEY REFERENCES conversations(id),
 content_revision INTEGER NOT NULL DEFAULT 0,
 visible_revision INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE sources(
 id TEXT PRIMARY KEY,
 binding_id TEXT NOT NULL REFERENCES bindings(id),
 generation TEXT NOT NULL, locator TEXT NOT NULL,
 parser_version TEXT NOT NULL, cursor_json TEXT,
 last_closed_turn TEXT, checkpoint_hash TEXT,
 coverage_json TEXT NOT NULL, applied_revision INTEGER NOT NULL DEFAULT 0,
 UNIQUE(binding_id,generation)
);
CREATE TABLE source_events(
 id INTEGER PRIMARY KEY,
 source_id TEXT NOT NULL REFERENCES sources(id),
 event_key TEXT NOT NULL, event_revision INTEGER NOT NULL,
 native_turn_id TEXT, native_item_id TEXT,
 position_json TEXT NOT NULL, payload_json TEXT NOT NULL, payload_hash TEXT NOT NULL,
 observed_at INTEGER NOT NULL,
 UNIQUE(source_id,event_key,event_revision)
);
CREATE TABLE messages(
 id TEXT PRIMARY KEY,
 conversation_id TEXT NOT NULL REFERENCES conversations(id),
 branch_id TEXT NOT NULL, binding_id TEXT NOT NULL REFERENCES bindings(id),
 role TEXT NOT NULL, native_turn_id TEXT,
 branch_sequence INTEGER NOT NULL, created_at INTEGER,
 UNIQUE(branch_id,branch_sequence), UNIQUE(id,conversation_id),
 FOREIGN KEY(branch_id,conversation_id) REFERENCES branches(id,conversation_id)
);
CREATE TABLE message_revisions(
 message_id TEXT NOT NULL REFERENCES messages(id), revision INTEGER NOT NULL,
 content_revision INTEGER NOT NULL, status TEXT NOT NULL,
 replaces_revision INTEGER, normalized_hash TEXT NOT NULL,
 PRIMARY KEY(message_id,revision)
);
CREATE TABLE parts(
 id INTEGER PRIMARY KEY,
 message_id TEXT NOT NULL, message_revision INTEGER NOT NULL,
 ordinal INTEGER NOT NULL, type TEXT NOT NULL,
 text_value TEXT, structured_json TEXT,
 visibility TEXT NOT NULL, -- visible/restricted/unavailable
 UNIQUE(message_id,message_revision,ordinal),
 FOREIGN KEY(message_id,message_revision) REFERENCES message_revisions(message_id,revision)
);
CREATE TABLE event_messages(
 event_id INTEGER NOT NULL REFERENCES source_events(id),
 message_id TEXT NOT NULL REFERENCES messages(id), relation TEXT NOT NULL,
 PRIMARY KEY(event_id,message_id,relation)
);
CREATE TABLE tool_calls(
 id TEXT PRIMARY KEY, part_id INTEGER NOT NULL UNIQUE REFERENCES parts(id),
 binding_id TEXT NOT NULL REFERENCES bindings(id),
 native_call_id TEXT, name TEXT NOT NULL, input_json TEXT,
 scope_key TEXT NOT NULL, UNIQUE(binding_id,scope_key,native_call_id)
);
CREATE TABLE tool_results(
 part_id INTEGER PRIMARY KEY REFERENCES parts(id),
 call_id TEXT REFERENCES tool_calls(id), native_call_id TEXT,
 status TEXT NOT NULL, output_json TEXT, -- orphan results allowed with provenance
 is_error INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE attachments(
 id TEXT PRIMARY KEY, content_hash TEXT, mime_type TEXT, byte_size INTEGER,
 locator TEXT, availability TEXT NOT NULL, policy_json TEXT NOT NULL
);
CREATE TABLE part_attachments(
 part_id INTEGER NOT NULL REFERENCES parts(id),
 attachment_id TEXT NOT NULL REFERENCES attachments(id), ordinal INTEGER NOT NULL,
 PRIMARY KEY(part_id,ordinal)
);
CREATE TABLE projections(
 id TEXT PRIMARY KEY,
 operation_id TEXT NOT NULL UNIQUE REFERENCES switches(id),
 conversation_id TEXT NOT NULL REFERENCES conversations(id),
 branch_id TEXT NOT NULL REFERENCES branches(id),
 target_binding_id TEXT NOT NULL REFERENCES bindings(id),
 through_revision INTEGER NOT NULL, checkpoint_json TEXT NOT NULL,
 manifest_json TEXT NOT NULL, projection_hash TEXT NOT NULL,
 native_receipt_json TEXT, state TEXT NOT NULL
);
CREATE TABLE projection_messages(
 projection_id TEXT NOT NULL REFERENCES projections(id),
 message_id TEXT NOT NULL REFERENCES messages(id), revision INTEGER NOT NULL,
 PRIMARY KEY(projection_id,message_id,revision),
 FOREIGN KEY(message_id,revision) REFERENCES message_revisions(message_id,revision)
);
CREATE TABLE binding_context(
 binding_id TEXT PRIMARY KEY REFERENCES bindings(id),
 branch_id TEXT NOT NULL REFERENCES branches(id),
 applied_revision INTEGER NOT NULL DEFAULT 0,
 closed_checkpoint_json TEXT, projection_id TEXT REFERENCES projections(id),
 status TEXT NOT NULL
);
CREATE TABLE ingest_gaps(
 id INTEGER PRIMARY KEY, source_id TEXT NOT NULL REFERENCES sources(id),
 range_json TEXT NOT NULL, reason TEXT NOT NULL, resolution_json TEXT,
 detected_revision INTEGER NOT NULL
);
CREATE INDEX message_conversation_branch ON messages(conversation_id,branch_id,branch_sequence);
CREATE INDEX source_event_position ON source_events(source_id,native_turn_id,native_item_id);
CREATE INDEX revision_feed ON message_revisions(content_revision,message_id);
CREATE INDEX tool_pair_lookup ON tool_results(native_call_id);
```

这里“append-only”指 source_events、messages、message_revisions、parts 的逻辑内容写新版本而非覆盖。cursor/state/head/search_documents 是可更新派生状态；依法/按用户授权的 purge/redaction 是受控删除例外，不以 append-only 阻止删除。实际上线需增加 schema_version、CHECK 状态枚举、复合 FK 对 binding/conversation/branch 同属关系的约束，及 branches.fork_message_id 外键；现有 lifecycle 表应通过迁移增加 FK，不能只设置 pragma 就获得它们。附件实体不能仅用 content_hash 当主键，两个相同 bytes 的不同访问政策应保留独立身份。

来源 identity：有 native message/item ID 时使用 `source generation + native item ID + provider revision`；无 ID 的 JSONL 使用文件 generation + record 起始 byte offset + record kind，hash 用于验证同位置更新，不作内容身份。文件截断/替换生成新 generation；稳定 provider ID 跨 generation 的映射显式保存。role/event-kind 用于把 Codex 的 UI event 与 response_item 关联到同一消息，不能见到相同文本就删一条。

用户连续两次输入相同文本是两条消息；不同工具重复执行同命令也是两次 call。streaming delta 先记可追溯事件，规范消息只追加 revision；重发同 delta 使用 native seq/item ID 幂等。没有稳定 seq 时保留 gap/不确定映射，不猜全文 hash 去重。晚到结果允许 orphan 再连接，不能删掉无 call 的 result。闭合 turn 只有在完成/明确中止事件或 audited snapshot 边界后建立 checkpoint；部分 JSONL 尾部不推进 closed cursor。

投影副本用 operation/launch/projection manifest 与明确源 message IDs 识别：目标 user handoff 是 transport wrapper，只记录一次来源关系，不重新成为 canonical 用户新任务。保留该原生事件 payload/provenance，默认不索引 raw wrapper 中的源副本。现有嵌套无可靠映射时不可按 marker 字符串就剥离用户内容，应标 legacy_projection_unmapped，保留原文并交人工/确定性审计。正是 manifest 映射而不是文本相似度防止递归。

branch_sequence 是某分支顺序，不按跨工具 wall clock 推断总序；fork 创建新 branch 或新 conversation（按用户产品语义），继承父 branch 到 fork checkpoint，不复制父消息行。分支阅读/搜索通过祖先范围解析，不能混入兄弟分支决策；FTS 默认当前 branch，提供 all-branches 显式筛选与 provenance。当前 segments lineage 可提供候选，但 segment 是运行阶段，不等同所有 native 编辑/回滚分支。

## External-content FTS5：内容和索引同步

建议按可见消息/文本 part 建 search document；tool 输出可按政策选择摘要/全文，禁索引 unavailable/restricted reasoning。`search_documents` 是当前 message revision 派生，历史 revision 留在 canonical 层；不要把整个 conversation 拼成一个巨大文档，否则一字更新重建全历史、BM25 长文惩罚、highlights 定位都变差。

```sql
CREATE TABLE search_documents(
 id INTEGER PRIMARY KEY,
 conversation_id TEXT NOT NULL REFERENCES conversations(id),
 branch_id TEXT NOT NULL REFERENCES branches(id),
 message_id TEXT NOT NULL REFERENCES messages(id), revision INTEGER NOT NULL,
 doc_key TEXT NOT NULL UNIQUE, title TEXT NOT NULL,
 body TEXT NOT NULL, tool_name TEXT NOT NULL DEFAULT '',
 visibility TEXT NOT NULL, content_revision INTEGER NOT NULL
);
CREATE INDEX search_scope ON search_documents(conversation_id,branch_id,content_revision);
CREATE VIRTUAL TABLE transcript_fts USING fts5(
 title,body,tool_name,
 content='search_documents',content_rowid='id',tokenize='unicode61'
);
CREATE TRIGGER sd_ai AFTER INSERT ON search_documents BEGIN
 INSERT INTO transcript_fts(rowid,title,body,tool_name)
 VALUES(new.id,new.title,new.body,new.tool_name);
END;
CREATE TRIGGER sd_ad AFTER DELETE ON search_documents BEGIN
 INSERT INTO transcript_fts(transcript_fts,rowid,title,body,tool_name)
 VALUES('delete',old.id,old.title,old.body,old.tool_name);
END;
CREATE TRIGGER sd_au AFTER UPDATE ON search_documents BEGIN
 INSERT INTO transcript_fts(transcript_fts,rowid,title,body,tool_name)
 VALUES('delete',old.id,old.title,old.body,old.tool_name);
 INSERT INTO transcript_fts(rowid,title,body,tool_name)
 VALUES(new.id,new.title,new.body,new.tool_name);
END;
-- Explicit recovery/backfill, after source documents are correct:
INSERT INTO transcript_fts(transcript_fts) VALUES('rebuild');
-- Consistency against external content as well as index structure:
INSERT INTO transcript_fts(transcript_fts,rank) VALUES('integrity-check',1);
```

FTS5 不自动跟踪 external-content 表；triggers 只处理创建后变动，已有数据需 rebuild。delete 命令需 old 值，不能先遗失旧文本再猜。避免 `INSERT OR REPLACE` 的隐式删除/trigger 语义，使用显式 UPSERT UPDATE，保留稳定 doc rowid；不得直接改 FTS 而不改 search_documents。三类 trigger 在同一 SQLite 事务随 ingest 回滚。官方依据：[external content 与 pitfalls](https://www.sqlite.org/fts5.html#external_content_tables)、[rebuild](https://www.sqlite.org/fts5.html#the_rebuild_command)、[integrity-check](https://www.sqlite.org/fts5.html#the_integrity_check_command)。

每批 ingest 在 conversations.db 内一个事务：验证 source generation/cursor → 追加来源事件和规范 revisions/parts → 更新 doc head（触发 FTS）→ 更新 source cursor、content_revision、coverage、source.applied_revision → commit。这里 applied_revision 指 ledger 已采集 revision；`binding_context.applied_revision` 指模型投递已确认，必须分开。target projection 收到 receipt 才在独立 lifecycle 事务提交 applied_context/active binding，不能在 FTS 成功时提前标模型已应用。禁止依赖跨 conversations.db/cache DB 的原子性；cache 更新失败可重试，canonical commit 不撤销已经确认的原生副作用。[SQLite 外键](https://www.sqlite.org/foreignkeys.html)、[transactions](https://www.sqlite.org/lang_transaction.html)。

## 查询、中文、分页与隐私

- FTS 的 bm25 **越小越好**，升序排序。先对合法 scope 内命中 doc 计算分数，再以 conversation_id/branch collapse（建议取最佳命中而非累加，让反复复制/长会话不因条数获优势），返回最佳 message/part 锚点和少量辅助命中。title boost 独立设权，不把 title 重复塞进所有 body；无关键词按 logical last_activity/pin/id 排序。[BM25](https://www.sqlite.org/fts5.html#the_bm25_function)。
- mixed filter 的语义必须显式：工具筛选是“活动工具”还是“历史包含工具”；目录是当前 cwd 还是历史 message provenance cwd；日期是首次创建还是消息发生。将 filters/permission/hidden/branch 应用于候选 SQL，**在 collapse 和分页前**；隐藏文档不能贡献排名、total 或 snippets。逻辑 metadata(title/pin/archive) 独立管理，native archive/delete 不自动等价逻辑 purge。
- 逻辑列表按 conversation 聚合，再 LIMIT；稳定 tie-break 使用 `(score, last_activity, conversation_id)`。offset 可先兼容，但写入同时分页会漂移；推荐 cursor 绑定 query/filter hash 与 snapshot content_revision。同一查询快照中 revision head 必须按快照选取，否则新更新会从当前 doc head 消失；MVP 可保持服务端 read transaction/有限结果快照，跨请求不能仅传一个 revision 数字就假装实现历史 FTS。精确 total 的聚合成本应测量，可返回 has_more/估计数。
- unicode61 是默认 Unicode tokenization，不提供中文词典分词；无空格连续汉字词串的子词检索不能承诺。trigram 支持子串，但 MATCH 的不足三字符 token 不命中，短中文查询需显式 fallback/自定义 CJK tokenizer 或双索引；trigram 更占空间，结果不等于语言分词。MVP 写明两汉字检索限制；验收至少中文两/三字、混合路径、下划线 identifier、代码符号与 accent。[tokenizers](https://www.sqlite.org/fts5.html#tokenizers)、[trigram](https://www.sqlite.org/fts5.html#the_trigram_tokenizer)。
- MATCH 参数绑定防 SQL injection，但不是 FTS 查询语法转义；默认 literal mode 正确 quote，advanced mode 单独启用，设置 query 长度/词项上限，错误可解释。sqlite scope filtering + LIMIT 不保证最坏全库性能，需测量短词/泛词/大 tool 输出。
- snippet/highlight 只对命中 doc 调用；输出使用不可混淆 markers → 转义 → UI spans，不能把用户/工具 HTML 直接渲染。确保锚点是 native source + canonical message ID，不是原生序列化 JSON substring。[highlight/snippet](https://www.sqlite.org/fts5.html#the_highlight_function)。
- FTS、source payload、switch prompt 和附件都含敏感内容，日志不打印正文。文件权限、加密/密钥方案与存储策略按真实需求选择，普通 SQLite 本身不加密。删除应同步 canonical/source/search/FTS/附件引用/投递副本（可保留无正文审计 tombstone）；WAL/backups/native 外部源有独立保留策略。FTS 删除默认可能留可恢复索引条目；secure-delete 有版本兼容/成本要求，不盲目启用，配合 SQLite secure_delete、WAL/checkpoint 和备份清理规划。[FTS secure-delete](https://www.sqlite.org/fts5.html#the_secure_delete_configuration_option)。

## Codex A → Claude B → Codex 的具体行为

1. ingest A 原始可见历史到 branch X；closed checkpoint RA。为 B 创建投影 PB，关联 A 消息 ID，而非把 A JSON 字符串当作新的原创历史。确认 B native user receipt 后记录 B.applied_revision=RA。
2. B 新增“还要做任务 Y”与回复/工具结果成为新消息、revision RB；source ledger 记录其原生 ID。A 的 binding_context 仍停在 RA。
3. 点击“切回 Codex”：选择 X 的 RB closed checkpoint，生成包含 Y 的 PC。默认新 Codex C_UUID、同 conversation_id/branch，新 segment；receipt 确认后 C.applied_revision=RB 并激活。若预算删掉 Y 必须 loss_manifest 阻止或显式接受，不能以“FTS 找得到 Y”作为已投递。
4. 直接恢复 A_UUID 仍旧；canonical DB 只能显示其 stale 状态。若未来受支持 API 能向 A 投递缺失 context，可保留 A binding 创建新 segment，验证应用范围；没有支持/幂等证据时不得覆写 rollout、用 history cloud 字段或默认重发未知 prompt。
5. B/A 外部继续追加使 source divergence，ingest 新分支或要求明确合并；不能将所有文本按时间戳顺序拼接为单一正确上下文。

closed-turn checkpoint 必须包含 branch head、source generation/cursor、content_revision、coverage 和 projection manifest。UI 展示 conversation active/current binding 与 `fresh/stale/pending/unknown`；搜索命中旧消息不代表目标 binding 已理解它；“当前工具”和“命中来源工具”分开显示。

## 迁移、回滚与成本

先新增 schema/version，不把 sessions.content 导入为“完整消息”；其最多作为 legacy search 摘要保留。保留当前 conversation IDs/binding namespace/segment 链；identity 在分页返回时才生成，首次迁移要在明确 namespace 范围做独立 discovery，不依赖看过哪些页。旧 handoff 通过 manifest/marker 审计映射，无法证明的保留来源、标 gap。

backfill 每 source generation 分批事务提交，高水位持久化；部分失败不删除原生/cache。新增 FTS 触发器后 rebuild 并 integrity-check；切换 parser/tokenizer 版本时生成新的派生索引或在维护事务 rebuild，不把不可比较分数混排。恢复旧 binary 前确认新字段/状态兼容；feature flag 保留旧原生列表，canonical 文件备份使用一致 SQLite backup（不复制活跃 db 而忽略 WAL）。回滚 UI 不删除新 binding/原生会话；外部 prompt 副作用不能通过回滚数据库撤销。

成本主要来自 source payload + typed revision + FTS + 旧缓存多份存储，tool 输出/附件会主导体积；external-content 减少 FTS 正文复制但 postings/位置/列大小仍占空间。流式每 token 更新 FTS 会增大 WAL 与写入放大，按 debounce/closed part 建索引，UI 可显示未入索引的 live tail。单库原子性优先，文件 attachments 用 staging/digest/reconciliation，不能与 SQLite commit 假装原子。避免当前 TRAE export 循环每页重序列化所有 turns 的 O(total pages × accumulated bytes) 成本，新增 ledger 可逐页增量预算并保存 cursor。[当前 export_trae](../../config/herdr-mod/sessions/helper/src/switch.rs#L182)。

本次不承诺固定工期：parser 覆盖/branch/删除验收比单纯新增 FTS 难，需先完成少量 fixture 与真实协议版本确认再估算。最小 ledger 的成本显著低于把完整可见历史作为长期产品主数据。

## 分期验收

**P0（范围与数据契约）**：三个来源 fixture 的 visible payload 覆盖清单；区分 encrypted/unavailable 与未采集；保留所有现有 IDs、验证 metadata/内容 revision 分开；确认 SQLite 实际编译版本/FTS5/tokenizer。无真实账户实验授权时仅离线 fixtures/协议证据，生产覆盖待验证。

**P1（durable ledger）**：重复 ingest 无重复原创消息；相同文本两次输入仍两条；stream delta 重发、尾部不完整、晚到 tool result、file rotation、TRAE日志身份/child/compaction gap都有可解释行为；日志缺失不隐式RPC。source_events/cursor/FTS的事务故障注入验证rollback；保留caches，旧流程可回退。

**P2（canonical owner + logical search）**：消息/parts/工具 pairing/附件来源读回与源比对；A-B-C 原创次数不膨胀；branches 不串历史；logical collapse 在过滤/分页之前，重复 native binding 不增 total；BM25 顺序、literal/advanced query、CJK 短词、snippet 转义与 hidden/privacy 验证；rebuild 与 incremental 索引命中一致，integrity-check 通过。

**P3（canonical projection 连续性）**：Codex A → Claude B 增加 Y → Codex C 确认收到 Y；A_UUID 标 stale，面板不直接 resume；应用 revision 由原生 receipt 推进。长上下文在完整消息边界截断、附件无法投递和工具 state unavailable 均有 loss manifest；未知 launch/input 不重发。source 在 preview/launch/commit 间追加时拒绝 stale commit，Crash recovery 不重复创建/输入。

**P4（规模与主数据切换）**：以代表性的 N 消息/bytes/branches corpus 基准记录 p50/p95 查询、ingest bytes/sec、WAL/DB/FTS 放大与 UI 内存；有授权后逐 CLI/profile 的真实兼容认证。仅通过全部 parser 审计后 canonical 主导读取/搜索；cache/source 保留策略另行批准，不在本任务删除。

可交付结论：现有 identity 与 switch 生命周期可复用；增加 ledger/canonical/FTS/projection 是新模块边界。主要阻碍不是 SQLite 能否索引，而是有来源的完整可见历史、分支/投影去重和实际目标上下文确认。完整 native state 无损迁移没有本次支持证据，应继续列为不承诺能力。
