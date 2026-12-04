# Branch 与必备可读标题：本地能力和修正建议

2026-12-03；researcher；**结论：canonical branch 是应用的历史选择抽象，三工具均有原生 fork 能力；Codex/TRAE 安装版协议均声明 finished-turn cutoff 与 name-set，但不等同 canonical 全历史等价保证。当前已观测全局 list 和标题结果未满足用户要求。** 本次为有界研究，不实施，不改 DB/源码/主计划、不执行 native fork/rename/RPC/模型。采用 research/openai-docs 指引，未启动子 agent；本修订已整合 MAIN 抓取的官方完整正文及安装版静态 schema。

## 证据与 native 能力

安装版本：Claude Code **2.1.334**、Codex CLI **0.173.0**、TRAEX **0.219.0-alpha.4**（internal）。仅运行 version/help，保存于 [run evidence](/Users/bytedance/src/opcflow/.tmp/conversation-branch-title-research-20261203/claude-help.txt)、[Codex help](/Users/bytedance/src/opcflow/.tmp/conversation-branch-title-research-20261203/codex-help.txt)、[Codex fork](/Users/bytedance/src/opcflow/.tmp/conversation-branch-title-research-20261203/codex-fork-help.txt)、[TRAE help](/Users/bytedance/src/opcflow/.tmp/conversation-branch-title-research-20261203/trae-help.txt)、[TRAE fork](/Users/bytedance/src/opcflow/.tmp/conversation-branch-title-research-20261203/trae-fork-help.txt)。本地元数据只输出字段/计数，不输出正文、标题文本或秘密。

| 概念 | 已证实 | 不能据此推断 |
|---|---|---|
| canonical conversation branch | 本仓库 branches、inherited revisions、closed checkpoint；用于选定分支+祖先截止前缀，隔离 inactive binding divergence | 不是三工具共享的 native branch ID，也不要求每个工具有同名 branch API |
| Claude native fork | installed `--fork-session` 在 resume/continue 时新建 session ID；官方 `/branch` 复制当前历史并切入新会话，保留原会话；`--name`、`/rename`、picker Ctrl+R 命名；worktree 是代码隔离 | 未认证任意 canonical cutoff、跨工具前缀或完整 native state 等价 |
| Codex native fork | CLI fork；安装版 ThreadForkParams 声明 `threadId/lastTurnId`，截止指定已结束 turn（含该 turn）；官方说明新 thread.id | CLI help 本身没有 checkpoint 参数，但 app-server schema 有 native cutoff；仍不接受 canonical branch/checkpoint ID，不认证跨工具 projection |
| TRAEX native fork | CLI fork；安装版 ThreadForkParams 同样声明 finished-turn `lastTurnId`，另可给 fork `name` | fork 返回成功不证明选定 canonical 历史完整；参数形状与 Codex 不同，不能整套复制 |
| native session/binding | namespace/profile/native thread.id 是原生操作地址；官方 Codex fork 可获得新 thread.id 而保留源 sessionId；两字段须分别保存核验，canonical key 可关联多个 binding | thread.id/sessionId 不可互换或从 filename 猜测；native ID 不是 canonical conversation/branch key；换工具或 stale renewal 不改 canonical key |
| Git/worktree branch | 三者 help 均有 worktree 能力；Git branch 是代码版本关系 | cwd/git_branch 不是会话 branch 或 fork lineage |
| Herdr delegation | parent terminal + workspace + role slot 与独立会话关系；assignment 区分多 business run | 不是历史继承；父只收到实际投递报告，不自动继承 child transcript |

MAIN 已抓取完整第一方正文，重定向与文件结果见 [fetch-summary.json](/Users/bytedance/src/opcflow/.tmp/conversation-branch-title-research-20261203/official/fetch-summary.json)，来源说明见 [official-supplement.md](/Users/bytedance/src/opcflow/.tmp/conversation-branch-title-research-20261203/official-supplement.md)。[Claude sessions](https://code.claude.com/docs/en/sessions) 与 [CLI reference](https://code.claude.com/docs/en/cli-reference) 确认 `/branch`、`--fork-session`、`--name`、`/rename` 和按名字 resume；未给 branch 名时默认取首个 prompt，Git branch picker 过滤与对话 branch 是不同操作。[Codex CLI reference](https://learn.chatgpt.com/docs/developer-commands?surface=cli) 确认 fork 保存原 transcript；[app-server 正文](https://learn.chatgpt.com/docs/app-server) 确认新 thread.id、finished-turn lastTurnId、thread/name/set 及 thread/name/updated，name 可直到设置后才出现，并明确当前文档移除了 thread/rollback。

安装版本的静态 schema 由 MAIN 运行 generate-json-schema 生成，未启动 app-server 或发 RPC，路径/摘要见 [generated-protocol-summary.json](/Users/bytedance/src/opcflow/.tmp/conversation-branch-title-research-20261203/generated-protocol-summary.json)。已直接复核 [Codex ThreadForkParams](/Users/bytedance/src/opcflow/.tmp/conversation-branch-title-research-20261203/codex-schema/v2/ThreadForkParams.json)、[TRAE ThreadForkParams](/Users/bytedance/src/opcflow/.tmp/conversation-branch-title-research-20261203/trae-schema/v2/ThreadForkParams.json)：lastTurnId 均含指定 turn，不能引用 in-progress turn。Codex 有 excludeTurns；TRAE 此形状没有 excludeTurns、但有 name。两者 ThreadSetNameParams 都要求 name/threadId，ThreadNameUpdatedNotification 的 threadName 可为空。Codex ClientRequest 不声明 rollback；TRAE 声明 rollback/name-generate/name-setIfUnnamed。TRAE [ThreadRollbackParams](/Users/bytedance/src/opcflow/.tmp/conversation-branch-title-research-20261203/trae-schema/v2/ThreadRollbackParams.json) 要求 numTurns/threadId，仅改变会话历史不回滚文件；description 要求 numTurns>=1，数字 schema 的 minimum 却为 0，不能仅靠 schema 数值校验推断零值可用。

这些证据证明**文档/安装版声明能力存在**，不证明执行成功、原生恢复的全部状态、lastTurnId 与 canonical checkpoint 的等价映射、或完整跨工具历史继承。thread.id/sessionId 的具体日志映射及 native equivalence 仍须按来源认证；数据路径不因为有 naming/rollback RPC 就自动调用。

## 已观测故障与 branch 最小修正

[live report](/Users/bytedance/src/opcflow/.tmp/sessions-live-check-20261203/report.md) 和 [execution summary](/Users/bytedance/src/opcflow/.tmp/sessions-live-check-20261203/execution-summary.json) 记录 update exit 4、全局 list exit 3；55 conversation 中 23 条旧记录无 branch，按 ID 可列出其余 32 条。今日只读 DB 核验仍为 55/23。失败位置为 [query_store.rs:23](/Users/bytedance/src/opcflow/config/herdr-mod/sessions/helper/src/core/store/query_store.rs:23)：遍历每行立即 `resolve_branch`，甚至在 source/root/text 筛选之前；[store.rs:22](/Users/bytedance/src/opcflow/config/herdr-mod/sessions/helper/src/core/store.rs:22) 对零 branch 报 NotFound，多 branch 且无 active 报 BranchAmbiguous。因此一条旧 metadata-only 行可使全局列表及不相关筛选失败。

推荐：metadata query/list 不以成功解析历史 branch 为前置条件。summary 将 `branch` 改为 optional，并给 `history_status=Pending|Available|Ambiguous|Incomplete` 与原因；无正文会话仍按 stable ID 可见。默认 main/active branch 有效时无须普通用户选择 branch；显式 branch 筛选严格校验所有权。全文/时间过滤需要已保存历史时按明确规则排除或返回 pending，不在后台读取来源。get X 可返回 metadata + 空正文 + pending 状态，不能伪称完整历史；runtime 仍在 HistorySelector/closed checkpoint 阶段严格拒绝不完整/歧义上下文。

可以在**显式迁移/写路径**为 legacy key 初始化空 main 与 active_branch；它仅是组织容器，不能生成 message、inherited prefix、closed checkpoint 或 fresh proof。现有 [schema.rs](/Users/bytedance/src/opcflow/config/herdr-mod/sessions/helper/src/core/store/schema.rs) 只从已有 branch 填 active_branch，没有为所有 legacy 行补 branch。最小兼容修正优先让 query 支持 pending；初始化 main 可在有测试后补充，query/get read-only 不做迁移。任何方案都不改公开 conversation IDs，不因补 main 宣称历史已可 Resume。

## 三来源标题：已证实形状与遗漏

| 来源 | 只读观察 | 当前遗漏与建议 |
|---|---|---|
| Claude | `~/.claude/sessions/*.json` 至少一个 sidecar 含 sessionId/name/nameSource/nameSince/updatedAt/cwd/status 等；全本地 projects JSONL 检查未见 type=custom-title 或 summary | [claude.rs:23](/Users/bytedance/src/opcflow/config/herdr-mod/sessions/helper/src/core/source/claude.rs:23) 始终 title=None。加入有 identity 校验的 sidecar name candidate；支持 custom-title/summary shape 须用官方/脱敏 fixture 认证，本次不能假定有样本或 name 始终非空/等于主题 |
| Codex | `~/.codex/session_index.jsonl` 31 条均有 id/thread_name/updated_at，thread_name 均非空；最近 20 个 rollout 首行无 title/name/thread_name；官方 name-set 与 installed ThreadSetNameParams 已证实 | [codex.rs:66](/Users/bytedance/src/opcflow/config/herdr-mod/sessions/helper/src/core/source/codex.rs:66) 只尝试 payload.thread_name；补 index reader、重复更新语义与 profile/namespace 校验。name-set 声明已认证，实际调用未测试；无自动 RPC |
| TRAEX | `~/.trae/cli/session_index.jsonl` 269 条同上形状、thread_name 非空；最近 20 个 rollout 首行无标题字段。state_5.sqlite threads 有 title/name/preview，508 条中 name 非空 148、title 非空 372 | [trae_log.rs:86](/Users/bytedance/src/opcflow/config/herdr-mod/sessions/helper/src/core/source/trae_log.rs:86) 调通用 parser；discover 读取 index 用于核验，但 title 没有进入 batch。独立抽取 index thread_name；只读 SQLite name/title 可作明确配置的补充候选，语义/provenance 分开，preview 不当成 authoritative name |

这些是样本/字段存在性，不是原生 title 与 name 字段语义的完整保证。native title/name 可能来自模型或用户，但离线**读取已经存在的标题**不要求新模型调用。不能从缺少日志标题推断没有原生标题。旧 adapter 的 alias/original_title 与 native index 支持不能推断新的 core 路径自动继承，需显式迁移已确认的 manual alias。

只读 canonical DB 统计：55 条 **29 blank + 26 UUID-only**，没有达标的正常主题标题。根因还在 [source_store.rs:18](/Users/bytedance/src/opcflow/config/herdr-mod/sessions/helper/src/core/store/source_store.rs:18) 缺标题时 native ID 兜底，以及 [source_store.rs:31](/Users/bytedance/src/opcflow/config/herdr-mod/sessions/helper/src/core/store/source_store.rs:31) 只有新增/修订正文才更新 title，任意 binding 新正文也可覆盖 conversation title。标题-only update 必须独立于 messages/content revision；inactive binding 不能夺走主题。

## 必备 conversation-level title 契约

建议保存 `display_title: Option<String>`、`title_status=Manual|Native|DerivedUserTask|Pending`、`title_revision`、`title_provenance`（candidate/source/profile/binding/path/event key/observed revision/method version），并保留 native/raw candidate 单独元数据。manual title 优先且跨 switch/rename 稳定；其次已选定的可信 native title；最后 deterministic offline 首个有意义 USER task。**正常会话存在可识别 USER task 时必须持久化人类可读主题；blank/UUID-only 是硬失败，不能以 Pending 规避已有可用内容。** 原始 name 非空仅是候选，先检验 UUID/boilerplate/worker bootstrap 名与 nameSource；保留显式用户命名，不以自动规则擅改用户选择。确实没有可访问主题时才显示“标题待获取”，ID 仅作副信息，Pending/placeholder 不计作可用标题。

native candidate 的首次选择/刷新需绑定 conversation 当前/明确选择的来源；后到的更可靠 native title 可替代 Derived，native rename 仅在原选定候选更新时刷新（或显式重新选择），不任由 stale inactive binding、其他 profile 同 UUID、worker 名称覆盖。native 切换无新可信主题则保持已有标题。真正无主题或不可访问内容保留 Pending，不能编造主题。manual alias 的来源未证实时保留 legacy candidate，不臆称用户已设置。

离线 fallback 读取 canonical **用户消息和允许的 parts**，按选定 lineage 顺序找首个有意义任务，不用 assistant/tool/summary 伪装用户任务。过滤结构化 system/AGENTS/environment、hook、role/bootstrap、projection wrapper；混合 user 消息只剥已认证封装，保留其中真实 task。不凭普通文本含“AGENTS/role”粗删合法用户问题；全剩 bootstrap 时 Pending，后到真实 task 可填 Derived。规范空白、控制字符、ANSI，保留 Unicode/CJK；显示按 grapheme 有界截取并转义，存原候选/方法 provenance。不是自动 LLM 摘要，也不读取隐藏 child/provenance 构造父标题。

title-only changes 走显式 update 的 metadata 批次，同事务刷新 display/candidates/title_revision，**不改变 content revision、transcript digest、checkpoint 或 binding applied revision**，不生成消息、不调用模型/RPC；query/get 不读原生 sidecar、不写 DB。query watermark/snapshot/排序必须纳入 title_revision（现 watermark 不含标题），标题搜索独立走 metadata（可选 title FTS），与 title 更新同事务，不伪造 transcript message；别名和主题检索政策明确。hidden/permission 过滤先于匹配、计数与 ancestor grouping，标题不能成为泄露旁路。

```mermaid
flowchart LR
  L[三来源日志] --> H[Canonical history]
  I[本地 index / sidecar 标题] --> C[有 provenance 的候选]
  H --> F[首个有效 USER task 离线兜底]
  F --> T[ConversationTitleResolver]
  C --> T
  M[已确认 manual alias] --> T
  T --> S[持久 display / status / revision]
  S --> Q[只读 query / get / Sessions]
```

## 最小模块计划与验收

1. `core/interface.rs` + `store/query_store.rs/store.rs`：summary 的 optional branch/history status/title status；metadata-only 全局列表可用，显式 branch 仍严格，runtime history 校验保持独立。
2. `source/{claude,codex,trae_log}.rs`、`source/mod.rs`：增加独立 native title candidates/metadata cursor，不复用 visible event 计数；本地 index/sidecar 读取有界、identity/profile 校验、坏行/缺文件明确 pending，不启动 RPC。
3. `store/schema.rs/source_store.rs` + 独立 `title` module：provenance/priority/title_revision、manual alias迁移、有效 USER 兜底、zero-message title 更新；显式 legacy main 初始化与 title 回填不改 key、不造 history。
4. CLI/facade/Sessions：主题优先、Pending 可见、UUID 仅副信息；正常 list/default resume 不要求选择 main，运行时不完整仍拒绝。标题修改操作若未来增加需明确授权边界，不借研究触发 native rename。

验收 fixtures：复现 55 行/23 无 branch 的 legacy schema，全局 topic-first list 成功并保留 stable keys；默认 main/active 在内部解析，普通列表/default Resume 不强迫用户先选 branch，runtime 缺历史仍拒绝。过滤不被不相关坏 branch 阻断。真实三来源 title shapes 经过主题质量校验，UUID/blank/自动 boilerplate 不能正常成功；有可识别 USER task 必须 Derived 或更优标题，无可访问主题才 Pending。Claude custom-title/summary 仅在认证 fixture 后宣称支持。index append rename 且零新增消息仍刷新 title_revision，但 content/applied revision/transcript digest 不变；manual 跨切换保持，inactive/native 同 UUID 不覆盖；bootstrap→真实 CJK task 兜底正确、重复文本不误删、emoji不截坏。read-only query 磁盘不变，缺标题零模型/RPC，title snapshot变化正确过期，hidden ancestor/child标题无泄漏；main 初始化无 checkpoint。协议 fixtures 区分 thread.id/sessionId，验证 Codex/TRAE lastTurnId 与参数差异，不能让声明 cutoff 冒充 canonical-equivalence receipt。

阻塞与未知：官方完整正文和安装版 naming/finished-turn cutoff 声明已核验，不再是 lookup 阻塞；实际 native fork/rollback/name-set 执行及 canonical 全历史等价仍未测试，Claude custom-title/summary 持久化样本仍待认证。本地已足够证明 legacy list 与 mandatory title 的观测失败及最小修正方向，报告不是产品修复验收。
