# Claude / Codex / TRAE 会话切换与稳定 conversation_id 评估

日期：2026-12-01。角色：researcher。结论：PASSED（评估完成；不代表功能或实机认证通过）。

## 结论与边界

建议 MVP 采用**同机器、同工作区、串行上下文接力**：由 Herdr 分配稳定 `conversation_id`，每次接力记录 segment 与原生 binding。这个公开 key 是产品会话身份，不替换 Claude session UUID、Codex threadId 或 TRAE threadId，也不传入厂商后端冒充原生 conversation ID。

目前仅 Claude ↔ Codex 有已实现的第三方格式转换 fork；六个方向均未形成带稳定 key、切回增量与持久启动恢复的完整 switch。TRAE 的原生 resume/fork 帮助不等于跨运行时导入。所有方向的完整原生 transcript / 执行状态无损迁移均未获证实。可以规划六方向 portable context handoff，但当前代码尚未实现；尤其 TRAE 的全文导出需另行验证，不能用 preview 伪装完整历史。

研究只读取源码、既有生成协议与 CLI help/version；仅写本报告。未启动真实会话、发送 prompt、修改配置、部署或执行迁移实验。遵循 worker 合同不启动子 agent（覆盖 research 技能中的委派默认）。基线为工作区实际源码，HEAD `848d6d70bbd787b268a7b27180f5a440c17198c2`；help 观测版本 TRAE `0.219.0-alpha.2`（internal）、Codex `0.172.0`、Claude Code `2.1.333`。生成协议目录没有独立版本证明，不能直接宣称与当前二进制全部能力一致。

## 六方向能力表

这里的 translation 是写入目标原生格式的有损新会话；native migration 指完整原生历史与运行状态的受支持迁移；handoff 指作为上下文交付的文本/证据包，不重放历史工具调用。

| 方向 | 当前 Sessions translation | 完整 native migration | Portable handoff 的有界方案 |
| --- | --- | --- | --- |
| Claude → Codex | 已实现：hopback 抽取 Claude 活动消息链，写 Codex rollout，新 UUID，尝试 state_5.sqlite 注册；非官方 import API | 未证明；丢失非支持内容、thinking 与原生状态 | 可规划：原始消息抽取或人工/确定性摘要 → 新 Codex 段；需实现 |
| Codex → Claude | 已实现：抽取支持的 response_item，写 Claude projects JSONL、新 UUID/parentUuid/custom-title | 未证明；system/developer 被过滤，非标准响应项不保证保留 | 可规划：新 Claude 段接收文本上下文与来源；需实现 |
| Claude → TRAE | 未实现；hopback 只允许 Claude/Codex，traex 不是其目标 | 未证明；禁止使用 resume.history | 可规划：Claude 原始历史 → 文本包 → 新 TRAE 段；普通 prompt 通道有 help 证据，需验证接收与持久化 |
| Codex → TRAE | 未实现，同上 | 未证明；禁止使用 resume.history | 可规划：Codex 原始历史 → 文本包 → 新 TRAE 段；需验证 |
| TRAE → Claude | 未实现；TraeAdapter 未覆写 fork，默认拒绝 | 未证明；TRAE preview 不足以迁移 | 条件可规划：验证完整 turns 导出或接受明确标记的摘要接力，再新 Claude 段 |
| TRAE → Codex | 未实现，同上 | 未证明；不能把兼容 schema 当 rollout 兼容保证 | 条件可规划：同上，目标为新 Codex 段 |

代码证据：[native_fork](../../config/herdr-mod/sessions/helper/src/adapters/native.rs#L193)、[TRAE adapter](../../config/herdr-mod/sessions/helper/src/adapters/trae.rs#L23)、[默认 fork 拒绝](../../config/herdr-mod/sessions/helper/src/adapters/agent.rs#L13)、固定版本 [hopback can_translate / translated_fork](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/src/bridge.rs#L133)。后者是第三方实现的第一手源码证据，不是厂商支持承诺。

## 已确认的实现与协议限制

`IndexedSession.content` 是搜索文本。Native 来源取 hopback 的 `Session.content`；TRAE `parse_thread` 只保存 `thread.preview`。SharedIndex 用它构建 FTS，摘要响应还会去掉 preview。**不得将搜索索引当作可迁移 transcript**；需要独立 export 接口，返回原始消息、cursor/版本、覆盖范围和丢失项清单。SharedIndex 的 digest 组合显示 record 与搜索文本，不能用作原生历史完整性证明。证据：[类型](../../config/herdr-mod/sessions/helper/src/adapters/mod.rs#L59)、[Native cached](../../config/herdr-mod/sessions/helper/src/adapters/native.rs#L42)、[TRAE preview](../../config/herdr-mod/sessions/helper/src/adapters/trae.rs#L139)、[SharedIndex](../../config/herdr-mod/sessions/helper/src/adapters/shared_index.rs#L24)。

hopback 转换是有损抽取：Claude 只选最新叶子的活动消息链；Codex 只解析特定消息/function_call/function_call_output 等响应项，环境上下文过滤；图像等未知 block 被忽略；thinking 不写入目标；Codex → Claude 不写 system/developer；Claude → Codex 无结果的工具调用会补空输出。Codex 注册错误只生成 warning；直接写 rollout 与 state_5.sqlite 对版本/schema 敏感，文件与数据库并非一个原子事务。不能把“有工具调用字段”解释为工具可以继续执行，也不能宣称 round-trip 无损。[抽取与转换](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/src/bridge.rs#L187)、[空工具输出及 thinking](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/src/bridge.rs#L666)、[注册](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/src/bridge.rs#L468)。

本地 `traecli resume --help` 声明恢复 UUID/name，并可附普通 prompt/stdin；`fork --help` 声明由原生 session UUID fork。它们支持原生续接，不说明导入 Claude/Codex 历史。`app-server --help` 将服务及 generate-ts 标为 experimental。

TRAE 与 Codex 的生成 [ThreadResumeParams](/tmp/herdr-trae-protocol/v2/ThreadResumeParams.ts:30) / [Codex 对应类型](/tmp/herdr-codex-protocol/v2/ThreadResumeParams.ts:30) 都将 `history` 明确标为 `[UNSTABLE] FOR CODEX CLOUD - DO NOT USE`。本方案禁用它；`path` 也标 unstable，不能作为外国 transcript 通用导入路径。TRAE [ThreadForkParams](/tmp/herdr-trae-protocol/v2/ThreadForkParams.ts:22) 的 threadId 是原生源线程，`traeChatConversationId` 是 TRAE chat endpoint 的 backend override，不能作为 Herdr 公共 key。`historyMode=legacy|paginated` 是新线程存储合同，不是 import。

TRAE [ThreadReadParams](/tmp/herdr-trae-protocol/v2/ThreadReadParams.ts:6) 有 includeTurns，[ThreadTurnsListParams](/tmp/herdr-trae-protocol/v2/ThreadTurnsListParams.ts:9) 有 cursor/itemsView，提供未来全文读取的协议候选；真实权限、分页完整性、compaction 之后覆盖范围、legacy/paginated 一致性仍待验证。当前 adapter 只调用 thread/list(useStateDbOnly=true)，没有实现该 export。普通输入可作为 handoff 候选：[TurnStartParams](/tmp/herdr-trae-protocol/v2/TurnStartParams.ts:30)。schema 存在不构成生产支持或 exactly-once 承诺。

## 稳定 key 与数据模型（建议，尚未实现）

单独增加 ConversationStore，保持 SharedIndex 为可重建搜索缓存，不把稳定身份或切换 journal 放进会被 replace 删除的 sessions 行。

| 实体 | 建议字段与不变量 |
| --- | --- |
| conversation | conversation_id（随机 UUID、公开稳定）、schema_version、title、created_at、active_segment_id、revision、status；一次逻辑任务一个 ID |
| binding | binding_id、machine_id、runtime、profile_id、native_id、backend/endpoint namespace、native_locator、availability；唯一约束包含机器/运行时/原生存储 namespace/native_id |
| segment | segment_id、conversation_id、binding_id、parent_segment_id、ordinal、mode(native/translated/handoff)、state、source_checkpoint、applied_checkpoint、loss_manifest、started/closed_at |
| switch operation | operation_id、conversation_id、expected_revision、source_segment_id、target_runtime/profile、export_digest/checkpoint、handoff_version、planned_binding、stage、receipt、launch_id、error |
| launch | launch_id、operation_id、owner/lease、terminal_id、native_id、ack_state、last_seen；启动证据与创建目标证据分开 |

conversation_id 不随切换改变；每个新的上下文执行阶段创建 segment。native binding 标识真正可 resume 的实例，一个 binding 可在无新增差异时被多段复用。显式用户 fork 应产生新 conversation_id，保留 parent_conversation_id；工具切换不是用户 fork。厂商 UUID 不可改写成公共 UUID，也不要求不同运行时使用相同 native ID。

machine_id 使用持久安装身份及显式远端映射，`null`/连接别名只是 UI 地址；机器克隆时重新分配机器身份。profile_id 用不含秘密的持久逻辑标识，绑定 runtime home、账户/租户 namespace、endpoint 和配置选择；home 路径不是全局身份，model 更不是 profile ID。切换前验证目标实际 home/profile 与 binding 一致，权限按目标显式策略解析，不能照搬源工具 bypass 模式。当前 [sessionKey/findOpen](../../config/herdr-mod/sessions/session-model.js#L34) 只有 machine/cli/id，未覆盖 profile；[native home overrides](../../config/herdr-mod/sessions/helper/src/adapters/native.rs#L109) 与 [状态根](../../config/herdr-mod/sessions/helper/src/main.rs#L67) 显示这些 namespace 确实独立存在。

## 串行切换、切回与新鲜度

1. 以 conversation revision 做 CAS，并取得跨进程 durable lease；检查源段正在运行/有工具未完成则返回 busy，不强制中断。
2. 在静止边界捕获源 checkpoint（原生最后完成 turn/message ID、完整导出摘要 hash、范围）。源再次追加时使本次计划过期；不能仅比较 updatedAt 或 FTS digest。
3. 生成版本化 handoff：任务、决定、约束、已验证结果、未完成事项、工作区状态/提交与文件摘要、来源 checkpoint、附件引用、缺失项。文本标为历史上下文，工具结果只作证据，不执行历史调用；源 system/developer 不提升为目标指令权限。不调用模型自动总结也能先做确定性导出/人工摘要 MVP。
4. 持久记录准备状态，再创建目标原生会话/绑定。收到原生 ID 与持久化证据后记录 created；收到 terminal 与原生 ID 对应的 ready ack 后激活目标 segment、关闭源 active 状态。tab.new 返回不是 native ready。
5. A → B → A 时，对 A.applied_checkpoint 与会话当前 checkpoint 比较。无新增可原生 resume；有新增则通过已认证普通输入同步缺失 handoff（标记序号、来源和摘要），或创建新的 A 段/绑定承载新包。MVP 默认新段，避免依赖未知增量注入。不能仅聚焦旧 A terminal 就标为最新。
6. 旧 A 若在接力期间继续写入，标 divergent，暂停自动合并，由用户明确选择分叉或合并上下文。串行 lease 必须与实际写入者/终端状态联动，不能假设所有 CLI 都遵守 Herdr 锁。

[现有 JS launch](../../config/herdr-mod/sessions/main.js#L270) 优先 findOpen、8 秒进程内去重、检查 cwd，然后 tab/space.new；[performFork](../../config/herdr-mod/sessions/main.js#L474) 内存保留 operationId/result 供重试，执行后刷新。它没有 conversation checkpoint、切回同步或 durable native-ready 握手。

## 幂等、崩溃与启动恢复

现有 [Registry journal](../../config/herdr-mod/sessions/helper/src/adapters/mod.rs#L264) 将 UUID operation_id 与 agent/id/to 签名绑定，先 dry-run 验证，插入 NULL receipt，再执行 fork、保存结果；重复已完成请求返回 receipt，NULL 则报不确定并禁止自动重做。迁移旧 trae.db operations 也保留 NULL。这个 fail-closed 行为应保留，但不能宣称端到端 exactly-once。

建议阶段为 prepared → exported → creating → created → launching → ready → committed；另有 failed/unknown/abandoned。每阶段持久化请求签名与证据，包含源 checkpoint、目标 profile、handoff digest、版本和策略。并发相同 ID 应返回同一状态/receipt，不以不同 ID 重试未知副作用。确定性 target ID 只用于目标支持客户端指定 ID 的能力；否则在 creation 前存操作关联信息并以原生返回 ID 建 binding。

| 故障位置 | 恢复规则 |
| --- | --- |
| 导出失败或 source revision 改变 | 不创建目标；保留旧 active，重新生成计划 |
| creating 时退出/超时 | 查 native ID/操作关联证据；不能证明未创建则 unknown，不自动重建 |
| 目标文件已写但注册/索引失败 | 核查已存在目标、校验 checksum/namespace；仅补幂等登记，不重复生成新 UUID |
| created 后 UI/launch 失败 | 沿用 durable receipt 启动已存在目标，不再次 fork |
| launch 请求超时 | 按 launch_id/terminal 标签核查；未知则保留 launching，不能盲目开第二 tab |
| native ready 后、committed 前退出 | 校验真实 terminal/binding，CAS 提交 active segment；重复 ack 无副作用 |
| 租约 owner 消失 | 查终端和 native writer 后回收；租约过期本身不是已停止证据 |
| handoff 已发送但 ack 丢失 | 依据消息 ID/持久历史确认；无原生去重/查询证据则 unknown，不重发 prompt |

当前 journal 的数据库、hopback fork-link、目标原生文件/DB、SharedIndex、Herdr tab 分属不同事务域；新方案是可核查恢复的状态机，不是假设一个跨库原子事务。

## 具体风险定位（设计约束，不要求本任务修复）

- `config/herdr-mod/sessions/helper/src/adapters/trae.rs:141` + 高 + TRAE 索引内容只有 preview，无法保证 transcript 完整 + 若直接以 IndexedSession.content 做接力，preview 之外的约束/决定全部遗漏。
- `config/herdr-mod/sessions/session-model.js:34` + 中 + 会话 key 不含 profile/native namespace + 同机器多 profile 中相同 native ID 会共用选中/启动去重身份，可能聚焦错误实例。
- `config/herdr-mod/sessions/main.js:504` + 中 + fork receipt 后的启动状态只存在内存 + UI 退出后无法辨认目标是否已启动，重新操作可重复创建目标/终端。
- `config/herdr-mod/sessions/helper/src/adapters/mod.rs:295` + 中 + 创建副作用和 receipt 提交之间存在不确定窗口 + native fork 成功后保存 receipt 前退出，重试被阻止但需要人工核查；当前没有自动 reconciliation。

这些结论是现有能力用于新 switch 需求时的缺口；第一条尤其不是现有搜索功能本身的 bug。按本角色任务仅写此报告，未另写 findings 文件。

## 迁移与分期验收

**P0：身份与只读诊断。** 版本化 ConversationStore；逐 native namespace 生成 binding；现有记录默认各自独立 conversation，不能按标题/cwd 或相似 ID 自动合并。既有 fork-link 仅作为关系候选：经明确确认才迁移为 switch 段，用户 fork 保持独立会话。旧 agent/id API 经兼容层解析 binding，歧义必须返回错误。metadata 若改为 conversation 级需要明示继承策略。迁移事务可重入，稳定 UUID 映射持久化；保留旧缓存可回滚，回滚不删除新建原生会话。验收：重启 key 不变、多 profile/机器无串号、缓存重建不丢 lifecycle、失败迁移可恢复。

**P1：同机器串行 handoff MVP。** 默认每次目标工具新段；六方向采用同一文本包合同，TRAE 全文未认证时仅允许明确标记的有限摘要，阻止“完整迁移”宣传。实现 durable operation/lease/native binding 与启动确认，禁止 history/path import。验收：每方向分别验证源覆盖范围、目标收到完整包、原生 ID 正确、conversation_id 不变；A-B-A 切回收到 B 新增决定；busy/divergent/缺失 cwd/profile 拒绝；工具历史不执行；prepared/creating/created/launching/ready 各故障注入可恢复且未知状态不重复副作用。需后续在获授权的隔离测试环境运行，本次没有运行。

**P2：认证增量与既有 translation。** 逐版本验证 TRAE turns export、legacy/paginated/compaction 和 Codex/Claude 内容类型；针对缺失附件、长上下文截断、tool errors 提供 loss_manifest。Claude ↔ Codex translation 可作明确标有损的可选模式，验证目标实际 resume 和注册失败 recovery；新增原生 schema 不兼容则降级 handoff/拒绝。增量同步必须有 applied checkpoint 和消息级幂等证据，否则继续新段。验收以实际原生历史和目标读回为准，不能只测 helper 返回 JSON。

**P3：跨机器/多写者。** 在同机器验收后再设计加密 artifact 传输、机器/profile mapping、路径/附件搬运、权限确认及冲突合并；不计入 MVP。没有官方支持与覆盖证明之前，不承诺完整 native migration。

待验证项：TRAE 官方受支持全文导出与持久分页覆盖；各 CLI 原生新会话 ID/ready/消息 ack 集成；多 profile namespace 发现；普通 handoff 输入的上下文预算与截断提示；转换目标在所列 CLI 版本下的真实兼容性。它们阻止生产功能认证，不阻止本次有界方案评估完成。
