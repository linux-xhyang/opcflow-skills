# 统一 Conversation Source Interface 与独立 conversationctl CLI 实施计划

2026-12-02；researcher + MAIN；**PASSED：规划完成，未实现或运行迁移/账号实验**。用户最新决策：三来源同步均采用原生日志，TRAE历史采集不默认使用RPC。

## 决策与明确范围

用户确认的是 conversations **同步**，不是编辑消息。建议提供公共 Rust library `conversation_core` 和 clap binary **`conversationctl`**，数据 module 的 Interface 保持 `update/query/get`；同一 CLI 另提供显式 runtime_control Interface。`list` 是 query 的无关键词调用。独立 CLI 可在无 hc/Herdr 的机器上读取 Claude/Codex/TRAE 三者的原生 JSONL，并读本地 canonical 历史与全文索引。TRAE日志默认位于当前profile根下的`cli/sessions`；三者共享文件增量读取机制，各自解析原生语义。

Herdr `herdr-sessions --request` schema1 facade复用同一library。按用户最新决策，`conversationctl`统一提供resume/switch/fork/status/reconcile；这些显式动作由共享`runtime_control`执行，第一阶段使用HerdrCoreDriver，schema1 facade与CLI调同一实现。无hc环境仍可使用全部数据动作；缺少运行时driver时返回UnsupportedRuntimeDriver，不盲目shell启动。native archive/delete尚不在此次新增CLI范围。update不启动TRAE RPC/app-server、不调用模型、不发prompt、不修改原生历史；query/get默认不扫描来源、不隐式update、不创建身份或迁移数据库。原生Fork/控制动作所需RPC属于runtime driver，独立于日志同步。

**必须实现的内容入口约束**：query/get以稳定conversation ID为入口；Resume/Switch/Fork的上下文只能由该conversation选定branch/checkpoint的canonical历史快照构建。源binding用于身份/writer/原生能力核验，不能限制历史范围。完整历史包含该branch的祖先前缀及跨工具续接内容，不把全部binding的分叉消息按时间混在一起。数据快照完整性、上下文投影损失和目标原生收据分别验证，不能把“完整会话”只写成UI承诺。

**Parent/child展示范围**：Herdr parent与各独立worker分别保存conversation，增加可核验的delegation关联，Sessions必须支持分组/展开/跳转及角色、任务引用展示。不设计整组恢复；对parent执行Resume/Fork只操作该conversation，不恢复worker、不重发历史任务、不把child全部transcript合并到parent上下文。

继续采用 [canonical transcript 提案](herdr-conversation-transcript-proposal.md) 的 typed source ledger/messages/revisions/parts/tool pairs/attachments/projections/gaps 与 external-content FTS5；本计划给出程序 Interface、路由、命令与落地依赖。两个文档的 SQL/类型是提案，不是当前 schema。研究读取 research 与 codebase-design 技能，按 worker 合同不委派、不启动 newflow；MAIN 负责图，本报告只含文字拓扑。所有当前代码结论来自当前工作区（含未提交源码），不以 HEAD/已安装二进制状态代替；未执行 git、安装、migration 或真实账户 RPC。

## 当前状态与 Before

```text
Herdr JS panels → herdr-sessions --request (唯一 clap 入口)
    → main.rs execute: durable/cache 文件锁
    → Registry(native list/query/mutate/fork) + ConversationStore(identity/lifecycle)
      ├ native scan → IndexedSession → sessions.db native FTS
      ├ main list 按 native 行过滤/排序/分页后附 identity
      └ Switch → raw log/TRAE full turns → 新 CLI prompt → hc/Core → reconcile
无公共 lib.rs；无独立 update/query/get 命令；无 canonical 消息表
```

证据：[main.rs:1–30](../../config/herdr-mod/sessions/helper/src/main.rs#L1)、[execute:236](../../config/herdr-mod/sessions/helper/src/main.rs#L236)、[native list:159](../../config/herdr-mod/sessions/helper/src/main.rs#L159)、[28秒进程组终止](../../config/herdr-mod/sessions/helper/src/main.rs#L307)。当前 package 0.2.1，[Cargo.toml](../../config/herdr-mod/sessions/helper/Cargo.toml#L1) 只有自动 main binary，无 lib 配置；`ConversationStore::open` 会创建目录/schema/machine_id，不能直接拿它实现纯只读 get。[conversation.rs:76](../../config/herdr-mod/sessions/helper/src/conversation.rs#L76)。

当前 AgentAdapter 是 scan/mutate_native/fork，输出 `IndexedSession.content` 是搜索文本，不是统一原始事件 Interface。[agent.rs:6](../../config/herdr-mod/sessions/helper/src/adapters/agent.rs#L6)、[native.rs:49](../../config/herdr-mod/sessions/helper/src/adapters/native.rs#L49)、[TRAE parse_thread](../../config/herdr-mod/sessions/helper/src/adapters/trae.rs)。当前TRAE search preview与Switch `turns/list(full)`分属不同RPC读取实现；拟统一迁移到TraeLog SourceAdapter，runtime原生创建/Fork仍保留driver RPC。[switch.rs:169](../../config/herdr-mod/sessions/helper/src/switch.rs#L169)。

现有 install.sh 本地安装无 hc 依赖，`--on` 路径依赖 hc；hardcode `herdr-sessions` 和 schema1 probe。build.sh 只产该 binary/SHA256SUMS/HOPBACK-LICENSE；deploy.mjs 部署两套 UI/key bindings，不应由 conversationctl 安装触发。[install.sh](../../config/herdr-mod/sessions/helper/install.sh)、[build.sh](../../config/herdr-mod/sessions/helper/build.sh)、[deploy.mjs](../../config/herdr-mod/sessions/helper/deploy.mjs)。

## After 与模块职责

最终方案可交互架构图：[Conversation 内容主库与会话控制（待实施）](../../.archify/architecture-conversation-final-20261202-154019/conversation-final.html)。图按本方案描述职责与调用关系，不是当前部署状态；conversations.db是已采集会话内容主库，parent/child关系只用于组织展示。

```text
conversationctl (clap/格式/exit codes) ─┐
                                    ├→ conversation_core update/query/get
herdr-sessions schema1 facade ───────┘    ├ source profile routing/discovery
                                        ├ SourceAdapter ClaudeLog/CodexLog/TraeLog
                                        ├ canonical ingest/dedup/branches/cursors
                                        └ durable store + FTS/query snapshots
                                          + delegation relations → parent/child grouped query
conversationctl resume/switch/fork/status/reconcile ─┐
herdr-sessions runtime schema1 facade ────────┴→ runtime_control
    ├→ conversation_core：HistorySelector → 全历史HistorySnapshot/seal → 唯一ProjectionBuilder
    │                    + core内部OperationStore/Commit接口 → 唯一core/store → conversations.db
    └→ 执行策略/确认/收据决策
         ├→ HerdrCoreDriver (首期) → managed native creation/input/launch/receipts
         └→ NativeDriver (未来 capability-audited；未配置则 UnsupportedRuntimeDriver)
UI只render/select/confirm/attach/focus，不负责gating/labels/native association/retry
legacy Registry adapter → 暂留其他15来源兼容/原生操作，不复制canonical查询实现
```

canonical 是内容主数据，FTS 是派生索引，模型上下文是独立 projection。公共 Interface 隐藏 cursor 格式、解析、事务、FTS 与分支 collapse；SourceAdapter 是 internal seam，仅三个真实变化的来源实现和内部测试使用，不对 CLI 用户暴露 native offsets/turn pagination 组合规则。这样 module 有 Depth：修改一处 dedup/filter/parser 两个调用者同时受益。

### 分层依赖与唯一持久化入口

`runtime_control → conversation_core → core/store → conversations.db`是明确的单向依赖。这里两层是同一Rust package内的模块，不是两个独立服务；Cargo library暂名conversation_core，而图中的conversation_core专指其中的数据/内容模块。数据/内容模块不引用runtime_control或hc。

conversation_core唯一拥有日志解析、canonical/branch、查询/FTS/组织关系、WholeHistoryReader与纯ProjectionBuilder，以及schema/数据库连接/SQL事务。runtime_control唯一拥有Resume/Switch/Fork策略、确认、driver调用、收据核验和操作状态机。runtime的ContextPlanner是组合编排器：请求core取得完整seal和投影，再决定执行策略；它不另写解析、快照选择、投影转换或SQL实现。

operation journal及active/applied变更的业务时机由runtime决定，实际读写经core内部OperationStore/Commit接口完成。该接口使用core定义的持久记录/提交意图，不反向引用runtime的状态机类型；status同样通过该接口读已有journal，不启动driver。core/store负责CAS、FK、快照有效性等持久化不变量，runtime负责执行证据。只有core/store打开SQLite连接，runtime/driver不得直接使用rusqlite/数据库路径。图中不应出现runtime_control直接连conversations.db的箭头。

parent/child观察转换后提交core/relations，仍经同一core/store持久化；relations不是独立数据库writer。纯投影算法只保留在core/projection.rs，runtime_control/projection.rs不列入实施路径。公开数据Interface仍是update/query/get，内部history/projection/operation接口供runtime编排使用，不增加隐式执行副作用。

### 路径 ownership manifest（计划新增/迁移，不是本次修改）

选择现有 package 扩展 library + 两 binary，避免本仓只有一 Cargo package 却新增无必要 workspace：

| Owned paths | 实施职责 |
| --- | --- |
| `config/herdr-mod/sessions/helper/Cargo.toml`、Cargo.lock | 增加 `[lib] name=conversation_core`，显式双 bin/feature；锁定依赖 |
| `helper/src/lib.rs`、`core/{interface,error,profile}.rs` | 三方法公共 Interface、版本化类型/错误、确定性路径/路由 |
| `helper/src/core/source/{mod,jsonl,claude,codex,trae_log}.rs` | 私有SourceAdapter；共享完整行/文件generation/cursor读取，三个独立语义解析器；只读provenance/coverage，无历史RPC |
| `helper/src/core/{sync,scheduler}.rs` | update/watch共享调度、dirty提示合并、预算轮转、poll兜底、watch单实例与有界退出补采 |
| `helper/src/core/{ingest,lineage,history,projection,relations,organization}.rs` | normalization、dedup、branch、closed checkpoint；HistorySelector/不可变全历史快照；delegation证据归一/树形查询；projection纯计划，不执行模型 |
| `helper/src/core/store/{mod,schema,migrate,fts,snapshot,operation}.rs` | 唯一SQLite连接/schema/SQL/事务；含内部OperationStore与CAS提交接口，数据读取不执行runtime |
| `helper/src/bin/conversationctl.rs` | clap 参数→core、JSON/human 输出/exitcodes，无业务SQL/解析 |
| `helper/src/runtime_control/{mod,interface,context_plan,resume,fork,operation,reconcile}.rs` | Resume/Switch/Fork编排与prepare/confirm/status/reconcile；调用core唯一history/projection/store接口，不自建checkpoint/projection算法或数据库连接 |
| `helper/src/runtime_control/drivers/{mod,herdr_core}.rs` | 首期 HerdrCoreDriver managed launch/native创建/labels/收据；未来 native driver 单独审计 |
| `helper/src/main.rs`、`herdr/{facade,legacy,delegation}.rs` | schema1兼容；显式Core/hook关联观察输入与native身份对账；委托core/runtime_control，不在data read/sync中调用hc |
| `helper/src/conversation.rs`、`switch.rs`、`rpc.rs`、`adapters/*` | 分阶段转移或薄委托，不长期保留第二 schema/parser；既有副作用保持原合同 |
| `helper/tests/{core_contract,source_contract,cli_contract,facade_parity,organization_contract}.rs`、fixtures | 主Interface、parent/child证据/分页/离线读取、双入口一致性测试 |
| `helper/build.sh`、`install.sh`、独立 `install-conversationctl.sh` | 双发行产物、可单独安装，无 UI/hc 要求 |
| `sessions/README.md`、新 `helper/CONVERSATIONCTL.md` | CLI/source覆盖、readonly/partial/退出码和state路径合同 |
| `sessions/*.js`、`sessions-continue/*` | MAIN/后续 UI owner 更新 logical列表/source状态及render/select/confirm/attach/focus；全部runtime校验与labels关联下移，两副本仅transport/render合同 |

表中 `helper/` 均相对 `config/herdr-mod/sessions/`。不创建项目根 Cargo workspace。建议 `herdr-sessions` bin `required-features=["herdr-runtime"]`；默认 build 包含 runtime_control 命令/类型与 HerdrCoreDriver adapter，但 driver 不在进程加载、read 或 sync 时自动探测/运行；legacy hopback native fork支持可 optional。build.sh 显式 `--features herdr-runtime --bin herdr-sessions`，独立 build `--bin conversationctl`，编译有driver不等于运行暗含Core，数据路径不执行driver。公共 library 不能引用 `crate::now/SCHEMA` 等 main 私有常量，要注入时钟/版本或移动到库。数据module不得依赖runtime_control；runtime_control单向依赖数据checkpoint/projection/store。Unix lock、process group、Windows unsupported 都不能隐式进入 portable core；第一批平台沿已认证 macOS/Linux，其他平台独立验收。

## 公共 Rust Interface（精确建议）

以下类型集中于 `core/interface.rs`，使用 serde 输出版本化数据；ID newtypes 构造时验证非空，conversation/binding UUID 与 native opaque ID 不互换。实现接受 dependencies，不在 query/get 创建 RPC。

```rust
pub struct ConversationEngine { /* private store and source routing */ }
pub struct EngineConfig {
    pub state_dir: std::path::PathBuf,
    pub cache_dir: std::path::PathBuf,
    pub config_file: Option<std::path::PathBuf>,
    pub lock_timeout: std::time::Duration,
}
pub enum OpenMode { ReadOnly, Update, DryRun }
pub struct Dependencies {
    pub clock: Box<dyn Clock>,
    // AdapterFactory internal; real constructor and fixture constructor
    // are implemented inside the crate, not exposed as CLI options.
}
pub trait Clock: Send + Sync { fn unix_millis(&self) -> i64; }
pub struct ConversationId(pub String);
pub struct BindingId(pub String);
pub struct ProfileId(pub String);
pub struct BranchId(pub String);
pub struct SnapshotToken(pub String);
pub struct PageCursor(pub String);
pub enum SourceKind { Claude, Codex, Trae }
pub struct SourceSelection { pub kind: SourceKind, pub profile: Option<ProfileId> }
pub enum UpdateScope {
    AllConfigured,
    Sources(Vec<SourceSelection>),
    Conversation(ConversationId),
}
pub struct UpdateOptions {
    pub scope: UpdateScope,
    pub dry_run: bool,
    pub max_bytes_per_source: u64,
    pub deadline: std::time::Duration,
}
pub struct UpdateReport {
    pub schema_version: u32,
    pub committed: bool,
    pub complete: bool,
    pub sources: Vec<SourceUpdate>,
}
pub struct SourceUpdate {
    pub source: SourceKind, pub profile: ProfileId,
    pub binding: Option<BindingId>, pub conversation: Option<ConversationId>,
    pub added: u64, pub revised: u64, pub unchanged: u64,
    pub missing: bool, pub content_revision: Option<u64>,
    pub coverage: Coverage, pub error: Option<ErrorInfo>,
}
pub enum TextQuery { None, Literal(String), Advanced(String) }
pub enum BindingFilter { ActiveTool(SourceKind), ContainsSource(SourceKind) }
pub enum OrganizationMode { Flat, ParentChild }
pub struct QueryOptions {
    pub text: TextQuery,
    pub conversation: Option<ConversationId>,
    pub branch: Option<BranchId>,
    pub binding_filter: Option<BindingFilter>,
    pub organization: OrganizationMode,
    pub parent: Option<ConversationId>, // 指定父会话的直接child关联页，不读取child正文
    pub roots: Vec<std::path::PathBuf>,
    pub occurred_after_ms: Option<i64>, pub occurred_before_ms: Option<i64>,
    pub include_hidden: bool, pub page: PageRequest,
}
pub struct PageRequest {
    pub limit: u32, pub cursor: Option<PageCursor>,
    pub snapshot: Option<SnapshotToken>,
}
pub struct QueryPage {
    pub schema_version: u32, pub initialized: bool, pub snapshot: SnapshotToken,
    pub page_unit: String, // conversations|roots|children，明确分页计数单位
    pub total_visible_conversations: u64, pub total_page_units: u64,
    pub items: Vec<ConversationSummary>, pub next_cursor: Option<PageCursor>,
}
pub struct ConversationSummary {
    pub id: ConversationId, pub branch: BranchId, pub title: String,
    pub active_binding: Option<BindingId>,
    pub content_revision: u64, pub lifecycle_revision: u64,
    pub freshness: Freshness, pub coverage: Coverage,
    pub best_hit: Option<SearchHit>,
    pub organization: OrganizationInfo,
}
pub struct OrganizationInfo {
    pub parents: Vec<ParentLink>, // 仅已确认且当前用户/过滤范围允许显示的关系
    pub visible_child_count: u64,
    pub relation_revision: u64,
    pub match_kind: String, // self|descendant|context，不能冒充正文命中
}
pub struct ParentLink {
    pub relation_id: String, pub parent: ConversationId,
    pub kind: String, pub role: Option<String>,
    pub workspace: Option<std::path::PathBuf>,
    pub evidence_state: String,
}
pub struct SearchHit {
    pub message_id: String, pub revision: u64, pub source: SourceKind,
    pub snippet: String, pub score: f64,
}
pub enum Freshness { Applied, Stale, Pending, Unknown }
pub struct GetOptions {
    pub conversation: ConversationId, pub branch: Option<BranchId>,
    pub page: PageRequest, pub include_tool_outputs: bool,
}
pub struct TranscriptPage {
    pub schema_version: u32, pub snapshot: SnapshotToken,
    pub conversation: ConversationSummary,
    pub messages: Vec<CanonicalMessage>, pub next_cursor: Option<PageCursor>,
}
pub struct CanonicalMessage {
    pub id: String, pub revision: u64, pub branch_sequence: u64,
    pub role: Role, pub status: MessageStatus,
    pub parts: Vec<Part>, pub provenance: Vec<Provenance>,
}
pub enum Role { User, Assistant, Tool, System, Developer, Unknown }
pub enum MessageStatus { Partial, Complete, Aborted, Unknown }
pub enum Part {
    Text(String),
    ToolCall { id: String, name: String, input: serde_json::Value },
    ToolResult { call_id: Option<String>, output: serde_json::Value, is_error: bool },
    Attachment { id: String, mime: Option<String>, available: bool },
    Unavailable { kind: String, reason: String },
}
pub struct Provenance {
    pub source_id: String, pub event_key: String, pub native_id: String,
    pub native_turn_id: Option<String>, pub source_revision: String,
    pub projection_id: Option<String>,
}
pub struct Coverage {
    pub visible_complete: bool, pub gaps: Vec<Gap>,
    pub unavailable_kinds: Vec<String>, pub last_closed_checkpoint: Option<String>,
}
pub struct Gap { pub range: serde_json::Value, pub reason: String }
pub struct ErrorInfo { pub code: String, pub message: String, pub retryable: bool }
pub enum ConversationError {
    InvalidInput(ErrorInfo), NotFound(ErrorInfo), AmbiguousProfile(ErrorInfo),
    SourceUnavailable(ErrorInfo), UnsupportedProtocol(ErrorInfo),
    CursorResetRequired(ErrorInfo), SnapshotExpired(ErrorInfo),
    SourceChanged(ErrorInfo), Busy(ErrorInfo), SchemaTooNew(ErrorInfo),
    PermissionDenied(ErrorInfo), UpgradeRequired(ErrorInfo), StoreCorrupt(ErrorInfo), Io(ErrorInfo),
}
pub type Result<T> = std::result::Result<T, ConversationError>;
impl ConversationEngine {
    pub fn open(config: EngineConfig, mode: OpenMode, deps: Dependencies)
        -> Result<Self>;
    pub fn update(&mut self, options: UpdateOptions) -> Result<UpdateReport>;
    pub fn query(&self, options: QueryOptions) -> Result<QueryPage>;
    pub fn get(&self, options: GetOptions) -> Result<TranscriptPage>;
}
```

配置/open 是生命周期，不是第四个业务动作。错误不返回原始秘密/完整 payload。query 不返回所有全文/get 不执行 SourceAdapter；get 可分页工具输出，不默认加载附件 bytes。不存在 state：list/query 返回空集合与 `initialized=false`（QueryPage 中明确返回该字段），get 返回 NotFound；ReadOnly 不 create directory/machine_id/schema，旧 schema 不写迁移，应返回 UpgradeRequired（映射退出 8）。DryRun 不写 canonical/FTS/cursor/profile/新 ID：允许显式读取来源以计算计划，planned IDs 不当作稳定公开 ID。

## Runtime CLI 的统一 Interface（用户确认支持 resume/switch/fork）

runtime_control 是独立 deep module，数据 module 不依赖它。CLI 与 schema1 facade 都调用该 Interface，不经过 UI 再决定何时允许 launch。driver 提供原生创建/投递和 managed terminal 事实；module 唯一拥有 profile/gating/checkpoint/budget/operation/receipt/active状态决策。

```rust
pub struct OperationId(pub String); // UUID，调用者可指定，prepare输出后持久复用
pub struct PlanToken(pub String);   // 签名绑定计划，不等于操作ID
pub enum RuntimeDriverKind { HerdrCore, Native }
pub struct ClosedCheckpointId(String); // store核验归属conversation/branch，不能仅接受任意hash
pub enum CheckpointSelection { LatestClosed, Exact(ClosedCheckpointId) }
pub struct HistorySelector {
    pub conversation: ConversationId,
    pub branch: Option<BranchId>, // 未指定则在prepare时解析当前选定branch并冻结
    pub checkpoint: CheckpointSelection,
}
pub struct NativeOrigin {
    pub binding: BindingId, // 可选原生策略/writer核验提示，不能作为内容来源选择器
}
pub enum RuntimeAction {
    Resume { history: HistorySelector, target: Option<SourceSelection>,
             preferred_native: Option<NativeOrigin> },
    Switch { history: HistorySelector, target: SourceSelection,
             expected_active_binding: BindingId },
    Fork { history: HistorySelector, target: SourceSelection,
           preferred_native: Option<NativeOrigin> },
}
pub struct RuntimePlanRequest {
    pub operation_id: OperationId, pub action: RuntimeAction,
    pub expected_history_snapshot: Option<HistorySnapshotId>, // 不能使用query结果token
    pub driver: RuntimeDriverKind,
    pub budget_bytes: u64,
    pub expected_lifecycle_revision: u64,
    pub expected_content_revision: u64,
}
pub struct Confirmation {
    pub operation_id: OperationId, pub plan_token: PlanToken,
    pub accept_loss_manifest_hash: Option<String>,
}
pub struct OperationView {
    pub schema_version: u32, pub operation_id: OperationId,
    pub stage: OperationStage, pub plan_token: Option<PlanToken>,
    pub conversation: ConversationId,
    pub target_conversation: Option<ConversationId>,
    pub target_binding: Option<BindingId>,
    pub selected_branch: BranchId, pub history_snapshot_id: HistorySnapshotId,
    pub history_manifest_hash: String, pub history_message_count: u64,
    pub history_coverage: Coverage, pub content_revision: u64,
    pub strategy: ContextStrategy,
    pub checkpoint: String, pub profile_id: ProfileId,
    pub projection_hash: String, pub loss_manifest: serde_json::Value,
    pub receipts: Vec<RuntimeReceipt>, pub replay_allowed: bool,
    pub next_action: String,
}
pub enum OperationStage {
    Preview, Prepared, Confirmed, Creating, Created, InputPending,
    Launching, TargetIdentified, Ready, Committed, Unknown, Failed, Abandoned,
}
pub enum ContextStrategy {
    NativeResume, // 原生上下文等价于选定canonical快照，或精确attach已有terminal
    NativeCatchUp, // 仅具备已认证增量投递/收据能力时启用
    NativeFork, // 仅具备已认证的精确branch/checkpoint历史继承能力时启用
    FreshProjection, // 全历史快照构建新原生binding；Resume/Switch同key，Fork新key
}
pub struct RuntimeReceipt {
    pub kind: String, pub native_id: Option<String>,
    pub terminal_id: Option<String>, pub profile_id: ProfileId,
    pub evidence: serde_json::Value,
}
pub enum RuntimeError {
    Data(ConversationError), UnsupportedRuntimeDriver,
    UnsupportedCapability(String), ConfirmationRequired,
    PlanExpired, WriterBusy, ProfileMismatch,
    CoverageNotAccepted, OperationConflict, UnknownOutcome(OperationId),
    HistoryIncomplete, HistorySnapshotInvalid, ContextBudgetExceeded,
    NativeHistoryProofUnavailable, BranchAmbiguous,
}
pub struct RuntimeControl { /* core接口/history/operation port + private driver；无SQLite连接 */ }
impl RuntimeControl {
    pub fn open(config: EngineConfig, driver: RuntimeDriverKind)
        -> std::result::Result<Self, RuntimeError>;
    pub fn preview(&self, request: RuntimePlanRequest)
        -> std::result::Result<OperationView, RuntimeError>;
    pub fn prepare(&mut self, request: RuntimePlanRequest)
        -> std::result::Result<OperationView, RuntimeError>;
    pub fn confirm(&mut self, confirmation: Confirmation)
        -> std::result::Result<OperationView, RuntimeError>;
    pub fn status(&self, operation: &OperationId)
        -> std::result::Result<OperationView, RuntimeError>;
    pub fn reconcile(&mut self, operation: &OperationId)
        -> std::result::Result<OperationView, RuntimeError>;
}
```

`status`只读持久journal，不要求hc在线、不启动源RPC/模型；open为lazy driver resolver，status路径不得因缺driver提前失败。preview/prepare/confirm/reconcile显式需要driver证据时再检查driver是否可用，缺失返回UnsupportedRuntimeDriver。preview使用内存manifest/seal，不写journal/快照pin或创建目标；prepare持久快照pin/计划/target reservation，不创建native/发input。confirm独立核验plan_token/operation signature及内容策略后才执行副作用；Resume/Fork要求完整，通用loss acceptance仅可保留给明确有损Switch策略，不能绕过完整要求。确认也必须再读源checkpoint/profile/native输入能力/writer状态，不能信旧UI字段；确认失败不改变active/applied_revision。

CLI三个动词映射同一RuntimeControl协议、不同RuntimeAction：Resume保持conversation_id，等价原生上下文可复用binding，缺内容则补投递或新binding；Switch保持conversation_id但明确换工具/目标profile；Fork生成新conversation_id/branch并保存父branch/checkpoint，不改变父active binding。三个动作都从HistorySelector取得全历史快照，native策略只改变执行方式。首期默认在selected branch无冲突writer且closed checkpoint可证实时确认；精确历史点的并发Fork必须另有不可变前缀证明与认证能力，不能暗自放松writer规则。

### Driver seam 与第一阶段行为

私有 `RuntimeDriver` Interface：`capabilities(profile)`、`inspect_writers(identities)`、`create_or_launch(plan)`、`find_receipts(operation_id)`、`verify_receipts(plan, receipts)`。它不定义第二套业务state machine。实现必须返回结构化native_id/输入message receipt/terminal/profile/operation关联事实；没有能力的动作用UnsupportedCapability拒绝，不能假造ready。

首期 **HerdrCoreDriver** 使用`hc run/get/ls/label`管理和追踪terminal，并结合三者原生日志SourceAdapter核验native身份/输入历史。`managed`是描述性用语，不是hc子命令；hc本身不提供统一nativehistory接口。固定operationId/launchId签发与恢复terminal，labels写入与profile/nativeID关联由driver完成；模块在canonical投影或原生上下文等价证据、真实nativeID、唯一terminal及Core状态联合核验后推进active与applied_revision。数据module不执行hc，driver不直接写canonical messages/active指针。

未来 **NativeDriver** 只在native创建/输入/状态/查收据/幂等或不确定恢复策略逐项 capability-audited 后增加。未配置或未认证时返回UnsupportedRuntimeDriver，不能fallback `sh -c`、随意运行CLI或用schema history字段导入。首期CLI支持runtime命令，但运行它们需要hc/Herdr managed环境；这不影响无hc下update/query/get/status读取已有journal。

### 生命周期、确认与恢复

prepare持久签名必须覆盖action/源conversation与binding/native namespace/branch/closed checkpoint/content与lifecycle revision/目标profile/driver及capability版本/投影hash/预算与loss清单；source snapshot需可追溯，不直接把FTS query-snapshot当原生导出checkpoint。runtime可显式读原生source重验证，但不隐式sync所有账户；未同步的新变化返回PlanExpired并提示先update/重新prepare。

同operationId同签名返回同plan/receipt，不同签名OperationConflict。prepare→confirm后创建/输入/启动分别有durable状态和证据；call前存intent，call后存receipt。native fork已创建但launch失败只恢复child nativeID，不再次fork；input ack丢失且无法证实是否接收则UnknownOutcome，不重发；launch已签发只attach/find现有terminal。重试同确认不得产生第二child/第二prompt/第二managed launch。reconcile只查询证据与补持久状态，不再次执行create/input；没有可核查证据保持unknown，下一步明确报告。

active/lifecycle CAS与binding.applied_revision仅在完整input receipt或有效native等价proof覆盖HistorySnapshot，且nativeID/profile/terminal readiness联合核验后同一store事务提交；source changed或另writer出现拒绝stale提交。UI不接受“点击成功”为ready；Resume/Fork出现必要内容或预算损失即拒绝，loss manifest提供诊断，不能作为降级成功入口；无native state迁移承诺。HistorySnapshot、profile、预算与收据是整个prepare/confirm/reconcile过程中共同不变量。

### UI 下移清单

现有面板中的resume/switch gating、pending/inactive判断、operation恢复决策、labels/nativeID/profile association、launch唯一性、crash/retry、active/applied revision与ready校验全部归runtime_control/driver。schema1 request compatibility只负责解码/编码，不保留另一算法。UI只渲染OperationView与next_action、选择工具/会话、预览并明确确认、attach已返回terminal/focus Space/tab；不得自行写identity labels、猜native ID、重新执行argv或决定未知结果可重试。UI缓存可用于显示，但执行权限始终由module重新判断。

共享测试必须覆盖CLI和facade以同operationId先后confirm/reconcile复用同一结果，及UI只能attach没有create/input通道。Resume正式纳入本阶段CLI与schema1统一框架，原生resume必须通过runtime_control验证HistorySnapshot与目标原生上下文等价性；旧UI guard不能是唯一保护。source_binding/native_id只作核验输入，无法绕过全历史ContextPlanner。

## Conversation层全历史约束与 Resume/Fork 实现框架

### 不可绕过的设计约束

1. `query/get`查询单位是conversation，默认branch在请求快照中固定；query跨conversation搜索仍先按逻辑会话聚合，`--conversation X`将范围限定到X。get呈现该branch的祖先前缀与当前分支记录；binding/source过滤是列表或展示条件，不能决定Resume/Fork内容。branch歧义返回BranchAmbiguous，不能悄悄选最后一条native row。
2. Resume/Switch/Fork只接受`HistorySelector`作为内容选择器，不能接受native_id/path/IndexedSession.content作为正文来源。`preferred_native`和`expected_active_binding`仅用于选择原生执行候选或核验writer；CLI不传这些字段也能选择conversation历史。当前`switch.rs`按单binding raw导出的算法不能继续作为新框架内容入口。
3. 选定历史等于“conversation + branch + 精确closed checkpoint”对应的祖先受限前缀、本branch所有已保存消息修订/parts/tool关系与附件可得性。包括Codex A→Claude B→TRAE C在同一路径上追加的内容；不混入兄弟分支、父checkpoint之后新增消息或旧binding外部写出的divergence。
4. 内部全历史读取接口独立于query/get分页、FTS、snippet及显示选项。内部可分批读取以限制内存，但必须遍历完整manifest并校验结束边界/计数/digest，才能生成全历史seal；`get --limit 100`第一页、搜索结果或“只包括工具摘要”的页面均无法构造可执行ContextPlan。
5. Resume/Fork本次要求完整适用上下文：有缺失祖先、未闭合turn/工具、不可得必要内容或投影预算/目标表示能力不足时拒绝执行，返回缺口或ContextBudgetExceeded。不能通过通用`--accept-loss`、自动摘要、截断或只取最近N条把请求降级成“成功”。今后有损恢复必须另定义明确产品语义和独立授权，不能复用本动作成功状态。完整原生运行状态/隐藏模型记忆仍不由canonical保证。

### 全历史快照与 ContextPlanner Interface

以下是库内强类型契约，业务调用者拿到不透明handle，构造器、manifest写入与seal发行只属于history reader；不是让UI或CLI自行拼接JSON传入。

```rust
pub struct HistorySnapshotId(String); // 与展示SnapshotToken不同类型
pub struct HistorySnapshot { /* private immutable manifest handle */ }
pub(crate) struct WholeHistorySeal { /* private snapshot ID + count + digest */ }
pub(crate) struct NativeHistoryProof { /* private verified snapshot/native mapping */ }
pub(crate) struct ContextPlan { /* private sealed snapshot + strategy + projection */ }
pub(crate) struct ProjectionArtifact { /* core生成的投影、snapshot/seal绑定及预算结果 */ }
pub(crate) trait WholeHistoryReader {
    fn pin(&self, selector: &HistorySelector) -> Result<HistorySnapshot>;
    fn stream_all(&self, snapshot: &HistorySnapshot,
        sink: &mut dyn HistorySink) -> Result<WholeHistorySeal>;
}
pub(crate) trait ProjectionBuilder { // 唯一纯转换实现位于core/projection.rs
    fn build(&self, snapshot: &HistorySnapshot, seal: &WholeHistorySeal,
        target: &TargetCapabilities) -> Result<ProjectionArtifact>;
}
pub(crate) trait ContextPlanner {
    fn plan(&self, snapshot: &HistorySnapshot, seal: WholeHistorySeal,
        target: &TargetCapabilities,
        native: Option<NativeHistoryProof>) -> Result<ContextPlan>;
}
```

WholeHistoryReader、ProjectionBuilder和OperationStore属于core；ContextPlanner属于runtime，是组合编排器，复用前两者的产物并选择执行策略，没有第二套projection实现。NativeResume直接核验完整snapshot等价proof而不发送新投影；需要FreshProjection/NativeCatchUp时调用唯一ProjectionBuilder。runtime的journal读写与最终commit都通过core持久化接口完成。

`HistorySink`、`TargetCapabilities`等是内部类型，不能携带FTS/展示页过滤。RuntimeAction中的`HistorySelector`在prepare解析为显式branch与closed checkpoint；`expected_history_snapshot`只用于检查期待版本，不能成为任意内容注入入口。公开get可以分页和隐藏工具输出作展示，但恢复框架总是读取全量typed parts，不继承该选项。Snapshot ID/PlanToken持久值也须经store校验，不能仅因字符串合法就接受。

manifest至少保存conversation/branch/checkpoint、content revision、lineage revision、祖先区间清单和各parent cutoff、按branch sequence排序的message/revision/part IDs、tool配对、attachment availability/digests、projection传输映射、coverage、总项数和内容digest。在一致读事务中固定清单，然后引用不可变revisions分批读取，不长期持有SQLite事务。需持久pin/retention引用以支持CLI跨进程prepare/confirm；purge/权限撤销或引用内容损坏使快照失效并拒绝，不偷偷缺页。只固定一个revision数字但后续读取当前head不满足该合同。

读取结束和每个manifest项校验成功后生成seal；seal绑定snapshot ID、范围、计数和digest。ContextPlanner唯一消费已sealed的全历史，不能通过另一个driver分支绕过。模型预算在全历史已读取之后计算，不能让预算提前截断reader。进度可显示已读取/总项、字节数和阶段；只有seal完成才报告history完整。

### Resume：逻辑会话恢复

`resume X`默认解析X当前branch的最新closed checkpoint、当前目标工具/profile。若显式选择其他工具，按Switch相同目标变更规则执行，仍保留X key；OperationView明确展示最终工具/profile，不隐式切工具。可以显式resume另一个已保存branch，但必须在计划中冻结该branch，commit后把选定branch/active segment一起切换，不能混合两个branch。

| 策略 | 必须满足的条件 | 成功后的身份 |
| --- | --- | --- |
| NativeResume/精确attach | 原生有效上下文经认证与整个HistorySnapshot等价，profile/native身份和writer证据一致；已存在同目标managed terminal只attach，不启动第二writer | 原conversation key、原native binding |
| NativeCatchUp | 已认证的完整增量输入/收据能力，缺失集合可精确识别；追加后全snapshot等价且无多余分支历史 | 原conversation key；仅能力证明充分时保留原binding |
| FreshProjection | 上述证明不足；从完整snapshot构建目标可完整接收的投影，并创建新的native会话 | 原conversation key、同选定branch、新binding/segment |

applied_revision相等、native UUID相同或Core done均不能单独证明可复用。NativeHistoryProof至少绑定namespace/profile/native ID、原生版本/窗口状态、全snapshot message/revision顺序映射、closed边界、lineage、投影hash及capability版本；可影响后续行为的多余分支历史、旧投影损失或不可验证隐藏context不能被忽略。缺少证明则使用FreshProjection，无法完整投递则拒绝；不能直接`resume A_UUID`并把Claude新增内容Y当作已恢复。

NativeResume无需发送新上下文prompt，但必须有原生等价proof及terminal/ready收据；FreshProjection/NativeCatchUp必须有覆盖完整projection的input receipt。只有同一目标terminal的精确attach可以复用已有working writer；其他冲突writer首期拒绝。NativeCatchUp首期默认关闭，待官方能力和对账/不确定结果恢复认证后开放。

### Fork：逻辑会话分叉

`fork X --branch B --checkpoint K`固定X/B截至K的完整历史快照。新conversation Y保存`parent_conversation=X`、`parent_branch=B`、`parent_checkpoint=K`、`parent_history_snapshot/digest`；新branch继承该精确前缀，后续新增内容属于Y。父会话active binding/branch及内容不被Fork改写。父已保存历史可通过不可变范围引用复用，不能引用会随parent head变化的查询。

NativeFork只是执行优化：只有候选native会话的有效历史等价于该snapshot，且原生支持所需精确cutoff/完整继承时才调用。只支持fork当前HEAD但用户选K旧历史点、候选native漏掉另一工具内容、或者Fork成功但无法证明child继承范围时，不能宣称完整；规划时选择FreshProjection或拒绝。官方`thread/fork`成功和返回child UUID本身不证明历史覆盖，TRAE控制RPC仍保留，但历史核验只用日志SourceAdapter，无自动历史RPC补采。

Fork先在operation journal中保留Y/child reservation，确认与收据校验后一次事务提交Y的parent引用、branch/active binding及applied revision；未提交reservation不出现在普通可用会话列表。创建child后失败重试沿用同child，不再次fork；结果未知保持UnknownOutcome，不把失败Fork变成Resume/Switch父会话。

### 共享执行流水线与收据

```mermaid
flowchart TD
    A[resume / switch / fork: conversation ID] --> B[显式指定范围补采或使用已保存精确checkpoint]
    B --> C[HistorySelector: conversation / branch / checkpoint]
    C --> D[pin不可变全历史manifest]
    D --> E[stream_all并校验WholeHistorySeal]
    E --> F[ContextPlanner: 全历史与目标能力核验]
    F --> G[prepare持久计划与策略]
    G --> H[confirm重验范围 / writer / 能力]
    H --> I[Driver: resume / native fork / create + input]
    I --> J[原生等价或完整输入收据 + terminal / ready]
    J --> K[最终重验 + CAS事务提交]
    K --> L[Resume/Switch沿用X key；Fork提交新Y key]
```

读取最新版需由runtime明确调用指定conversation的update，不能靠get隐式同步；若update只有partial/超过预算，继续补采或拒绝prepare。显式选旧checkpoint只覆盖截至K的范围，后续新增不属于该请求，必须有可证的不可变前缀，首期仍保留冲突writer拒绝规则。plan token绑定selector/snapshot/seal、lineage/content/lifecycle revision、目标profile/capability、strategy、投影hash和预算。确认/最终commit再次核验：LatestClosed请求的branch head变化使计划失效；Exact(K)允许范围外新增仅在K前缀/lineage不变及认证规则满足时，否则拒绝。

副作用前写intent；分别记录native-created、input-applied或native-history-proof、managed-launch及ready收据。receipt必须绑定operation/snapshot/projection/profile/native；Core working/done不代表全历史投递成功。Resume/Switch提交selected branch/active binding/applied/lifecycle，Fork提交新key与父引用；driver不直接改这些指针。status只读journal，reconcile只查证和补状态，不重新创建/投递。input结果未知禁止重发，launch已存在只attach；全历史快照/投影已销毁或授权撤回时返回失效，不重新拼当前内容复用旧plan token。

### 必须通过的验收用例

| 用例 | 必须观察到的结果 |
| --- | --- |
| Codex A→Claude B追加Y→TRAE C继续；Resume回Codex | snapshot包含A/B/C同branch全历史；A不等价时renewal，同X key，不能只导出C或A |
| 历史超过get/搜索页长，最后一页放关键任务 | ContextPlan总项数/digest覆盖末页；分页/snippet/工具显示选项不能截内容；预算不足拒绝，无accept-loss绕过 |
| 祖先、多层Fork、兄弟branch、旧binding divergence | 只含选定branch及各祖先cutoff；不混入sibling或父K之后的新增 |
| 原生已覆盖全snapshot / 原生stale / native有额外分支 | 分别验证NativeResume可复用、stale新binding同key、额外分支拒绝复用；applied_revision相等不能绕过 |
| Fork旧checkpoint / native只支持当前HEAD | 验证精确Y parent边界，使用FreshProjection或拒绝，不擅自fork HEAD |
| partial、missing base、未知窗口、必要附件不可得 | 返回HistoryIncomplete/能力错误，未create/input；TRAE日志缺失零历史RPC |
| prepare后source修订/切branch/权限撤回/manifest缺页 | 固定读取revisions，计划变化或内容不可得明确失效，不漏项后继续 |
| create/input/launch/commit各边界crash，CLI/facade同op重试 | 同child/terminal/结果；Unknown不重发；父Fork active不变，子reservation未ready不显示可用 |

## Herdr parent/child 委派关联与 Sessions 展示（不含整组恢复）

### 身份和内容边界

parent与每个独立worker分别保存conversation key和transcript；角色worker继续原生会话时沿用其conversation，新任务不另造conversation。Switch/单会话Resume换native binding也不改变既有conversation关联。Herdr Core的terminal parent表示运行委派，native subagent metadata表示原生子agent关系，Fork的parent checkpoint表示历史继承；三者必须区分，不能因都叫parent就混用。

新增delegation关系指向稳定的parent/child conversation ID；terminal地址、created_ms、machine/native/profile信息是来源证据，不是关系主键。`segments.parent_id`继续表示内容lineage，不存Herdr terminal parent。每个child有自己的active binding，不能把并行worker当作parent的几个active bindings。parent接收到的worker汇报按parent原生消息采集；报告路径不自动展开成正文，也不证明child全部内部对话已进入parent。

组织关系仅影响查询/导航，**不扩展HistorySelector范围**。`get P`仍只读P选定branch历史，附parent/child摘要链接；`resume P`、`fork P`、`update --conversation P`不递归操作child。不新增workflow表/整组恢复命令，不自动重建Core父子terminal、不启动缺失worker、不重发历史任务。现有worker singleton按Core parent + workspace + role工作的规则保持原样；数据库的历史关联不能授权接管其他parent的worker。

### 最小持久化模型与写入来源

建议在同`conversations.db`新增以下数据组，属于提案，不是当前schema：

| 数据组 | 关键字段与合同 |
| --- | --- |
| `conversation_relations` | id、parent_conversation、child_conversation、kind（delegation/native_subagent）、role、canonical workspace、evidence_state、created_at、updated_at；FK指向conversations；唯一(parent,child,kind,role,workspace)，未知role/workspace使用规范化空值规则 |
| `relation_observations` | observation_id/producer_dedup_key、kind、parent/child machine/runtime/profile/native或binding locator、Core terminal地址+created_ms/parent receipt、role/workspace、observed_at、source/digest、resolution状态及relation_id；未解析native ID先pending，不能猜conversation |
| `delegation_assignments` | 稳定assignment_id、relation_id（未解析时可空）、business_run/task_ref、任务消息receipt、report_ref及report availability、observed outcome/来源时间；同worker多轮任务多assignment，关系/child key不重复创建；缺少证据允许unknown |

关系插入/观察关联/relation_revision在本库同事务提交；parent与child都经过machine/profile/native identity映射后才发布confirmed关系。禁止self-edge与已确认有向环，跨profile/remote证据不足明确pending或conflict；多parent历史关联允许保留，但不等于允许多个parent同时向worker投递。关系历史不因terminal退出/缺失或未扫描到日志而删除，child状态显示last_observed/unknown，不能从Core done推断任务PASSED。历史已确认关系与当前terminal观察的新鲜度分开，一次stale label不能覆盖此前权威端点；证据冲突留revision与原因。删除/撤回错误关系只更正组织元数据，不能删除或合并transcript。

Herdr关联信息由显式集成入口提供：runtime driver、已认证hook或Coordinator运行记录写出结构化observation/assignment；Core提供父子terminal与labels证据，native日志提供native identity，再由relations模块对账。数据`update/query/get`不自动调用hc、不全局枚举其他用户/机器terminal。计划在`herdr/delegation.rs`提供Core观察转换和manifest接入，SourceAdapter对已认证原生subagent metadata可输出关系候选；`forked_from_id`只作Fork lineage证据，不自动注册delegation。

现有Simple Flow只写labels/hc运行记录，未统一持久关联到conversations；实施时Coordinator的启动/复用/任务结果路径需产出assignment_id及receipt，或由明确的Herdr集成导入已保存记录。给同一任务重读/重导入保持producer dedup key，不能生成新的assignment。没有完整证据的旧记录显示为独立会话或pending关联，不能按相同cwd、文件名、会话标题、模板或role字符串猜父子。任何后续修改默认flow的hook/脚本都必须单独列入实施owned paths，不能以展示方案隐式改变worker生命周期。

### CLI 查询与分页合同

`query/list --group parent-child`返回顶层parent/root摘要，child按`query --parent <id>`独立分页，仍使用同一core查询实现；默认CLI flat以保持一conversation一行的查询合同，Sessions默认parent-child并提供flat切换。group结果明确`page_unit=roots`、可见root总数与唯一conversation总数；child页为去重child摘要，不能把展开行数误当conversation总数。共享child可在不同parent下作为同key引用展示并标“另关联父会话”，同parent下的多role/assignment折为同child行，不复制正文。当前可见图的root只表示未找到可显示父节点，不承诺全系统没有parent。

group必须在backend按已确认关系、权限/hidden/source/root/date过滤后选择root、聚合命中、排序和分页，禁止先分页native行再由UI拼树。parent与child同页不强求；展开请求独立child cursor，query/get快照额外固定relation_revision/关系ID和显示范围，以免采集新增child导致跨页漏项/重复。返回root仅用于解释child命中时，标match_kind=context；snippet和best_hit仍归实际命中conversation。父无正文命中但child有命中可以显示父作为上下文路径，不能虚构父命中。

group快照清单需包含当前结果范围内parent→child关系/summary revision及筛选签名，child页从同一组织快照派生parent-bound cursor，不重读当前关系head。预算不足、清单过期或权限变化返回明确snapshot错误，不宣称一次root结果数字即可支持任意历史树分页。关系/业务run筛选只过滤组织视图，不改变get自身transcript与HistorySelector；上下文ancestor不贡献虚假的正文命中，计数仅含可见且符合范围的端点。

hidden/不可访问parent不返回其标题/ID/路径或隐藏child计数；允许显示的child以当前过滤范围内顶层项展示，parent链接省略。parent尚未采集或关系未确认时child作为独立项/未解析关联展示，不能隐藏丢失；父被过滤掉时也不能把可见child悄悄删掉。嵌套关系按有界深度逐层展开，环/conflict不给树遍历，返回诊断；FTS仍索引各conversation正文，不把child全文复制到parent search_documents。

```bash
conversationctl list --group parent-child --limit 30 --json
conversationctl query '任务 Y' --group parent-child --json
conversationctl query --parent <parent-conversation-id> --limit 30 --json
conversationctl get <child-conversation-id> --json
```

### 必须实现的 UI 行为

```text
P  Coordinator会话                         [展开/收起 · 3个可见worker]
├─ R  researcher · Codex                   [最近任务/观察状态]
├─ D  developer  · Claude                  [最近任务/报告引用]
└─ T  tester     · TRAEX                   [最近任务/观察状态]
```

父行支持折叠/展开；子行显示角色、工具、任务/报告引用及状态观察时间，点击读取该child自己的正文，可跳回可见parent。复用worker多轮任务显示在child下的assignment摘要，不重复创建会话行；历史父关联仍可导航。父/child各自的Resume/Fork按钮只针对所选conversation，UI明确展示目标key，绝不有“恢复整组”的隐式行为。旧helper缺少关系字段时降级flat并提示尚无组织数据，不能推测父子；加载child分页失败保留父行并允许重试，不伪造0个worker。

### 验收要求

| 场景 | 必须观察到的行为 |
| --- | --- |
| 一个parent启动三种工具worker | 四个独立key/transcript，confirmed关联后父行可展开三child；角色来自证据 |
| 同worker重复复用/记录导入 | 一个child key/同parent同child行，多assignment；同receipt幂等，无重复关系 |
| parent或child单会话Switch/Resume | key关联稳定，terminal变化不重建关系；不操作其他成员，不因历史关系接管worker |
| 对parent执行get/Resume/Fork | 不自动合并child内部历史、不恢复worker/重发任务；Fork仅建立所选会话的历史继承关系 |
| shared child、嵌套关系、cycle、未知native关联 | 共享同key引用，逐层分页；cycle/conflict拒绝；pending不会错误归组或丢会话 |
| child-only FTS命中、父隐藏/过滤、展开分页失败 | 命中归真实child；上下文路径有明确标记；无hidden泄露/漏项；错误不变成空子列表 |
| 关掉parent/worker并离线读库 | 历史组织仍可展示，状态为带时间的观察/unknown；query/get不触发hc/RPC |

## SourceAdapter：内部 seam 与原生语义

```rust
pub(crate) struct SourceProfile {
    pub id: ProfileId, pub kind: SourceKind,
    pub machine_id: String, pub namespace: String,
    pub locator: ProfileLocator,
}
pub(crate) enum ProfileLocator {
    JsonlRoot(std::path::PathBuf), // kind决定子目录与原生格式；TRAE为profile根/cli/sessions
}
pub(crate) struct Discovery {
    pub sessions: Vec<NativeSession>, pub complete: bool,
    pub next_cursor: Option<String>, pub coverage: Coverage,
}
pub(crate) struct NativeSession {
    pub native_id: String, pub title: String, pub cwd: std::path::PathBuf,
    pub archived: bool, pub locator: serde_json::Value,
}
pub(crate) struct SourceCursor {
    pub version: u32, pub payload: serde_json::Value,
}
pub(crate) struct ReadBudget {
    pub max_bytes: u64, pub max_events: u32,
    pub deadline: std::time::Duration,
}
pub(crate) struct NativeEvent {
    pub key: String, pub revision: String, pub turn_id: Option<String>,
    pub item_id: Option<String>, pub position: serde_json::Value,
    pub payload: serde_json::Value, pub provenance_hash: String,
}
pub(crate) struct EventBatch {
    pub events: Vec<NativeEvent>, pub next_cursor: SourceCursor,
    pub end_of_scan: bool, pub closed_checkpoint: Option<String>,
    pub coverage: Coverage,
}
pub(crate) trait SourceAdapter: Send {
    fn kind(&self) -> SourceKind;
    fn discover(&mut self, profile: &SourceProfile,
                cursor: Option<&SourceCursor>, budget: &ReadBudget) -> Result<Discovery>;
    fn read_since(&mut self, profile: &SourceProfile, session: &NativeSession,
                  cursor: Option<&SourceCursor>, budget: &ReadBudget) -> Result<EventBatch>;
}
```

`kind` 与 discover/read_since 已足够，profile identity 由唯一 ProfileResolver 构造/验证。Adapter 不拥有 canonical IDs/SQL/FTS，也不改 native files。批次 cursor 只有 ingest commit 后推进。内部分页发现完整性与每会话读完整性分开；budget 到限返回非完整批次+next cursor，错误不能返回“来源已消失”的空列表。

### Profile 路由与默认配置

默认注册当前环境明确选择的三个来源：Claude `CLAUDE_CONFIG_DIR`→`HOME/.claude`；Codex `CODEX_HOME`→`HOME/.codex`；TRAE `TRAECLI_HOME`→`TRAE_HOME`→`HOME/.trae`，对应现有 namespace 规则。[conversation.rs:25–54](../../config/herdr-mod/sessions/helper/src/conversation.rs#L25)。新增配置`profiles.toml`支持命名多profile、home/日志根/read-enabled；TRAE默认在profile根下定位`cli/sessions`。runtime配置可另含endpoint/cli_profile，但不能让本地update隐式访问远端账户。配置不存auth token，原生控制认证仍交给原生CLI。`--profile`选择该配置ID，不把模型名字当profile。

尽量保留现有 machine_id 和 runtime+namespace hash，显式 alias 映射避免搬迁 home 改 ID。当前 profile hash 未含 TRAE endpoint/命名 CLI profile，多 profile 扩展需要独立 namespace_version，不能静默合并。关键 binding UK 为 machine/runtime/profile/namespace/native_id；相同 native UUID 在别的 root/profile 不是同 binding。`update --conversation ID` 遍历该逻辑会话**全部 linked bindings**，按各自 profile/namespace 读；不只读 active，也不按当前环境强行重定位旧 binding。配置缺失/账户不同返回 profile-unavailable，保留历史与 gap。

更新选择器互斥：`--all`、重复`--source`、`--conversation`三选一；不提供默认全账户枚举。无选择参数报usage，避免无意大范围扫描。`--all`指全部配置且read-enabled的profiles，不指探测全部系统账户；缺失可选未配置默认根报告skipped，明确指定的来源缺失报partial/notfound。独立工具不借hc远端路由；需要远端同步在该机器运行CLI，跨机器汇聚另行设计。

### Claude/Codex JSONL

discover 可分页扫描受配置根限制的实际原生会话；native UUID 取 Claude authoritative sessionId/合法文件关联、Codex session_meta.id，不用路径 stem 冒充跨工具公共 ID。read_since cursor 保存 format_version、file generation（设备/inode或可移植文件 identity + header fingerprint）、完整行 byte offset、prefix verification、最后 native event/closed turn。按 byte 区间增量读，不重扫整个目录全文。

无 newline/不完整尾行不推进 closed offset；部分消息可作为 Partial revision，只在稳定行解析后持久化。坏行记 gap，不吞掉；原生 append 中同一个消息 ID 的内容更新保存新 revision。rotation/truncate/prefix 改变生成新 source generation，保留旧事件，通过 native IDs 合法映射；不能将新 file 同 byte offset 当旧事件。delete/归档只是来源 availability 变更，canonical 同步保留已捕获消息；没有用户 purge 意图就不删正文。只有完整 discovery 后才标 absent，失败页/timeout 不标所有会话删除。

Codex UI event_msg 与 response_item 常描述同一可见消息：以 native item/turn identity 与事件类型映射，不只文本 hash。Claude parentUuid 分支选择/消息 revisions 专用解析；重复同文本不同 UUID/位置保留。每个来源 unknown kinds 原始 payload 保留并标 coverage，不能强制统一成 text 丢 tool/attachment 信息。source ledger 用 provenance 保留重复来源关系，canonical owner 解析后再映射。

### TRAE 原生JSONL（用户新决策，取代前版历史RPC同步）

新增`TraeLog`实现。本机已发现`~/.trae/cli/sessions/YYYY/MM/DD/rollout-*.jsonl`与`cli/session_index.jsonl`；抽样rollout含`session_meta`、`response_item`、`event_msg`、`turn_context`及`compacted`，可见user/assistant消息、function_call/function_call_output和task_complete。以真实rollout为正文来源，index只用于发现加速/元数据提示，不能把`history.jsonl`输入历史、诊断日志或helper `trae.db` preview当完整transcript。样本可行不等于所有版本/模式覆盖认证；详见[日志评估](herdr-traex-log-source-evaluation.md)。

共用JSONL文件generation/完整行offset/prefix校验/预算/rotation/坏行gap基础设施，但TRAE语义单独解析：校验session_meta原生thread身份与session_id关系、cwd/profile，不能仅按filename UUID猜身份；保留task/turn/item/call关系，排除重复可见事件表示；`trae_extra_info`、world_state、unknown kinds留原始来源并标coverage，不冒充普通正文。Fork/agent-child的父子关系须从权威metadata核验，不能把多个UUID文件名自行拆分后合并。

已发现`history_format=canonical_v1`、`history_mode=paginated`和部分`history_base={thread_id,end_ordinal_exclusive,end_byte_offset}`、`forked_from_id`、`subagent_history_start_ordinal`；单个fragment/child文件不一定自带全部前缀。TraeLog需在同profile内解析受限base链，校验被引用thread与generation、byte/ordinal边界、循环与最大深度；同ID fragment与真正Fork/child分别建模，只读取明确继承范围，canonical通过lineage引用共享前缀，不重复当作新原创。base文件缺失/变更无法验证时明确gap，不能把单文件EOF称为完整历史。`session_meta.id`与`session_id`确有不相同样本，必须分别保留并验证语义，禁止直接选某个字段或文件名后缀替换现有binding native ID。文件中可重复出现session_meta；compacted/revision/window控制可能改变可见投影，不能只处理首行metadata或简单追加所有response_item。

尾部不完整留待下次；压缩/重写/截断按generation对账，保留已采集历史，replacement上下文不是新原创消息。Complete只由匹配turn的原生终结证据得出，不以文件EOF或Core done判断。缺失/无权/格式未知/内容不全返回SourceUnavailable或partial/gap，保留最后成功数据，**不自动fallback到RPC**。云端未落盘会话不在默认采集覆盖范围。

当前产品TRAE列表与Switch导出仍走RPC；后续实施需同时迁移discover、正文读取和checkpoint验证到同一日志SourceAdapter，保持既有conversation/binding ID不变。原生`thread/fork`及其他控制RPC留在runtime driver，日志同步不启动app-server。任何未来RPC历史补采必须作为另行明确的可选能力设计。**不使用cloud-only/unstable resume.history，不伪造或修改rollout**。

来源index与rollout的id/cwd/profile发生矛盾时返回SourceChanged/identity-conflict，不静默覆盖已有binding或把记录合并；待parser/版本证据明确优先级后才能消解。旧缓存仍可显示曾见会话及其缺口，但不能拿缓存preview证明正文可恢复。日志读取能力与原生控制能力独立列在capabilities中。

核验范围：本机383个文件首行、25个事件结构样本；native索引507条中144条rollout_path观察时不存在，原因未知。archive目录及自定义HOME日志布局尚未认证；默认日志根是候选布局，显式profile根必须验证，禁止回退到另一账户。原生SQLite可作为可选只读发现/覆盖旁证，正文仍读JSONL，不写原生数据库、不直接复用它的cursor。上述门槛不阻止log-first设计，但阻止全量无损/跨版本保证。

## 运行时会话内容刷新与存储方案（MAIN 补充）

本节是实施建议，尚未实现。当前 Sessions 面板初始化和每10秒调用来源刷新；索引仍以 native session 为单位，尚无持续 canonical collector。建议把采集生命周期移到 `conversation_core` 的 SyncScheduler，UI打开与否不决定内容是否采集。CLI `update --watch` 显式运行同一调度器，Herdr托管环境可显式启动唯一的共享采集进程；不要求每个模型进程运行一个watcher，也不在query/get时偷偷启动collector。

### 采集、存储、展示三层

```mermaid
flowchart LR
    N[Claude/Codex/TRAE原生JSONL日志] --> A[统一SourceAdapter]
    H[已认证运行时事件或Hook变更提示] --> S[SyncScheduler]
    W[CLI watch / 手动update / Herdr采集进程] --> S
    S --> A
    A --> B[有预算的事件批次与来源游标]
    B --> I[去重 / revisions / branch归属]
    I --> T[SQLite原子事务]
    T --> D[(conversations.db<br/>ledger / canonical / FTS / cursors)]
    D --> Q[query/get只读接口]
    Q --> U[Sessions展示与内容阅读]
    D --> R[runtime_control<br/>checkpoint / projection / switch / fork]
    R --> M[经原生收据验证的模型上下文]
```

事件是加速手段，轮询是兜底。Hook只带profile/binding/turn与变更提示，不把终端屏幕文本当transcript；三者原生日志是默认内容来源。只有经过协议认证、带稳定event identity且可与历史对账的事件流，才能作为SourceAdapter的直接事件输入。Core的working/done可用于调整轮询优先级，不能证明某条消息已写入原生历史或某个turn完整。未托管的外部原生会话仍可通过轮询被发现。

### 刷新时机与建议参数

以下数值是可配置起始值，不是已测得的延迟保证；三来源日志写入时机、扫描成本与版本能力需要认证后调节。

| 会话阶段/触发 | 采集动作 | 落库与展示规则 |
| --- | --- | --- |
| collector启动、原生会话创建/恢复 | 从持久cursor补采；仅对受配置限制的来源discover | 已有conversation/binding沿用，未知native身份经ProfileResolver登记 |
| 用户消息提交、工具调用/返回、assistant更新提示 | 标记binding dirty，同binding合并提示，建议1秒内调度一次预算读取 | 原生可读后持久化；提交input receipt并不等于正文已采集 |
| 正在working且无事件能力 | active binding建议10秒检查日志变更；三者只读新增完整行并按预算调度 | 未变化不新增revision，不重复写FTS；采集失败保留上一批 |
| 空闲/旧binding及来源发现 | 建议60秒低频检查；手动update可提前触发；大库按预算公平轮转 | 外部追加归所属branch，旧binding不自动变active；失败发现不标absent |
| 原生turn完成/中止通知 | 高优先级补采，读取原生终结事件；必要时在预算内延迟重试 | 有源证据才标Complete/Aborted并推进closed checkpoint，否则保留Partial/Unknown |
| 会话/collector正常退出 | 在独立有界退出预算内最后补采并flush已验证完整批次 | 退出本身不证明turn完成；未采尾部下次启动续读 |
| 进程崩溃/机器重启 | SQLite恢复后从已提交cursor重读；重新对账未闭合turn | 去重重放，不把cursor移到未落库内容后面；不能恢复来源从未保存的token |
| 手动刷新 / Switch、Fork准备前 | 手动update同一入口；runtime显式调用指定conversation补采并取得closed checkpoint | 不全账户暗扫；确认与commit再核对源未变/无writer，有变化使旧计划失效 |

面板刷新应改为“请求update或接收更新通知→query已提交数据”；输入搜索词、分页和打开正文只query/get。多面板共享collector，避免各自每10秒重复全源扫描。collector通知只带conversation/content_revision/source状态，不带正文；丢通知可以通过后续query恢复，不是可靠消息存储通道。

### 三来源的统一合同与具体实现

统一的是`discover/read_since → EventBatch`、cursor提交语义、coverage与错误。Claude/Codex/TRAE共享JSONL尾读完整行机制，保存generation/offset/原生消息或turn身份；半行留待下次，轮转/截断重建generation并对账。三个语义解析器分别处理原生消息、工具、分支和压缩格式；不能因TRAE与Codex都含response_item就直接当同一协议。日志缺失或部分可见明确报告coverage，不启动RPC补齐，不以EOF判断任务完成。

如果原生日志直到assistant回复结束才写一条完整事件，collector只能在结束后读到它；本方案不承诺三工具都逐token可见。若来源提供稳定partial更新，可在同canonical message上写Partial revision；采集器只暂存未flush的中间内容，建议最多1秒或达到batch字节/事件预算就flush，并在终结事件立即flush，避免每token一个数据库事务。source原始事件保留已采集事件及其修订关系；未被来源暴露或被采样跳过的流式中间状态不宣称完整保留。

### 同库事务与持久化语义

canonical、source cursor、FTS、content revision及runtime journal最终共用`conversations.db`；`sessions.db`和`trae.db`迁移期仅作兼容/来源缓存，不做正文权威，也不作为canonical事务成功条件。

| 计划中的数据组 | 用途与更新方式 |
| --- | --- |
| `source_events` / event revisions | 可追溯的已采集原生事件；按source/profile/native/generation/event key/revision幂等写入 |
| `messages`、`message_revisions`、`parts`、tool/attachment关系 | canonical正文；Partial/Complete/Aborted/Unknown，修订留历史，head指向当前版本 |
| `source_cursors`、coverage/gaps、同步状态 | 已提交读取进度、最后成功/尝试时间、待补采范围；扫描完成与turn完成分开 |
| `search_documents`及FTS5 | 从当前允许索引的正文head派生；与本批内容事务一起更新 |
| conversation/branch content revision | 只因正文或其语义修订变化推进；空轮询不推进 |
| lifecycle revision、binding applied revision、projection/operation journal | runtime_control管理；collector不切工具、不发prompt、不推进applied revision |

日志读取在写事务外执行，入库前短时锁核对cursor CAS和generation。每个可接受的source批次在一个SQLite事务中写ledger→canonical/parts→search documents/FTS triggers→cursor/content revision，再commit。任何一步失败整体回滚；不允许“cursor成功但消息丢失”或“正文新而FTS旧”。终结消息和closed checkpoint属于同批事务。Partial消息的FTS也只在flush事务更新，实时搜索延迟受flush与原生可见性影响；不用另一个失去事务关联的异步索引writer。

建议canonical库使用WAL、foreign_keys=ON、synchronous=FULL；进程崩溃重放靠cursor与幂等事件，断电持久性仍受文件系统/硬件fsync保证约束。checkpoint按WAL大小/空闲窗口执行，避免每次flush都做checkpoint；read query用短SQLite读事务，不能持有无限长读事务阻塞WAL回收。新CLI、兼容helper和collector共享写入协调/CAS规则，长RPC不能独占数据库写锁；同state目录允许一个连续watch调度器，多次手动update则合并或返回可重试Busy。watch租约/退出恢复与一般数据库批次锁分开设计，避免watch占着锁导致Switch永远Busy。

### 运行状态与验收补充

输出建议增加`last_attempt_at`、`last_success_at`、`last_observed_at`、`content_revision`、`last_closed_checkpoint`、`coverage`、`sync_state`（idle/syncing/partial/error/stopped）。成功扫描且无新内容仍更新last_success；失败只更新attempt/error，不伪造新鲜度。若协议无权威源版本，不输出虚假的“落后0条/0秒”，报告最后观测时间与完整性范围。采集新鲜度和binding上下文freshness是两个维度。

S2加入事件缺失/重复/乱序提示与poll兜底、三者半行/轮转、TRAE原生thread/session身份及压缩/子会话/日志缺失且零RPC的fixture；S3加入每个事务步骤crash注入、cursor/FTS一致、partial到complete、同文本不同身份、projection排重及旧binding divergence；S4加入持续update下分页/FTS结果一致性；S5加入turn终结晚于Core done、退出未闭合不允许Switch、重复UI/CLI触发只产生一次operation；S6加入大库预算/公平轮转、watch单实例/退出补采、WAL增长与索引可重建检查。运行时协议认证与延迟/CPU/IO测量通过后，才宣称具体刷新SLA。

## Canonical 更新与查询不变量

1. 同一 source generation/event_key/provider revision 重发是幂等；相同正文但不同事件身份是两条合法消息。source_events append-only；message/parts 的更新写 revision，cursor/head/search doc 是可更新派生状态。
2. 目标 handoff wrapper 作为 projection transport 来源关系，不再当成原创消息把 A raw 包递归 ingest 到 B/C。使用 operation/projection manifest 中的 canonical message/revision IDs，保留 native wrapper事件但默认不索引复制正文。无法证明的旧 marker 保留并标 unmapped，不按出现 marker 就删除用户内容。
3. sync 全部 linked bindings，但 branch-aware：旧 inactive binding 外部新增成为 divergence branch/待确认 conflict，不按时间排序强行合并；sync 不激活 binding、不启动 switch。新事件进入所属 lineage 后推 content_revision，不推 lifecycle_revision。
4. `content_revision` 是 canonical 内容变化；`lifecycle_revision`（现有 conversations.revision）是 switch CAS；`binding_context.applied_revision` 是目标已确认获得的上下文。三者不混用。源 cursor.applied_revision 只表示 ingest进度，不代表模型投递。
5. 每source批次一个本库事务：events+canonical revisions/parts+search_documents+FTS triggers+cursor/content_revision一起commit。各来源独立提交，某来源失败report.partial（明确已提交者），不假装跨来源文件全局事务。执行前短时写锁核验cursor CAS；日志读取在数据库事务外，得到批次后重新核验generation/cursor。多进程冲突重读/返回Busy，不能覆盖后写。
6. external-content FTS 与 canonical/store 同 conversations.db 文件；insert/update/delete triggers、rebuild/integrity-check 复用 [既有方案SQL](herdr-conversation-transcript-proposal.md#external-content-fts5内容和索引同步)，不在 CLI/facade 再写另一套 FTS。只索引政策允许的可见文字，tool输出按policy；默认 unicode61，CJK 连续字符串/短词限制明确，trigram/自定义分词只经测试后选择。[SQLite FTS5](https://www.sqlite.org/fts5.html#external_content_tables)。
7. query scope/privacy/branch filters → doc hits/BM25 → logical conversation collapse →排序→分页；**不先 native paginate 再UI去重**。BM25 越小越好；取最优命中防重复片段加权，snippets标记后转义。[BM25](https://www.sqlite.org/fts5.html#the_bm25_function)。get按 branch sequence/current revision 和固定快照读，返回 provenance/gaps，不隐式全量读取附件。

### 读快照与分页

query/get 首页返回 opaque snapshot/cursor，包含 schema/index/parser版本、scope/query hash及内容水位。MVP跨进程使用 `cache_dir/query-snapshots/<token>` 的受限结果ID/revision/rank列表（不存敏感全文）；这是 query唯一可选**派生cache**写，canonical仍严格只读。若用户要求完全无文件写，`--no-cache` 返回仅当前页并无跨进程一致分页或要求客户端重复明确查询；不得声称单纯 revision 数字能对“只保留当前 doc head”的FTS实现历史 snapshot。

快照TTL/最大结果范围/权限在配置中明示，expired返回SnapshotExpired，不能自动重查询混入新内容。get可用保存message revision IDs读取未被purge的不可变内容；purge使token失效，不泄露删前snapshot。另一实现是历史版本FTS，但更大写/存储成本，MVP不默认。机器本地多用户 isolation靠state权限，不把token当远端授权凭据。

## CLI 合同与例子

```bash
conversationctl update --all --json
conversationctl update --source claude --profile work --json
conversationctl update --source codex --source trae --dry-run --json
conversationctl update --conversation <conversation-uuid> --json
conversationctl list --limit 50 --json
conversationctl query '任务 Y' --source codex --source-mode contains --json
conversationctl query --literal 'path:foo' --conversation <uuid> --json
conversationctl get <uuid> --branch <branch-id> --limit 100 --json
conversationctl query '任务 Y' --snapshot <token> --cursor <cursor> --json
conversationctl update --all --watch --interval 10s --json
# 运行时按conversation/branch/checkpoint选择全历史；不使用query分页snapshot
conversationctl resume <uuid> --branch <branch> --checkpoint latest-closed \
  --to codex --operation-id <resume-op> --driver herdr-core --prepare --json
conversationctl resume --operation-id <resume-op> --confirm <plan-token> --json
conversationctl switch <uuid> --branch <branch> --checkpoint latest-closed --to codex \
  --operation-id <op-uuid> --driver herdr-core --dry-run --json
conversationctl switch <uuid> --branch <branch> --checkpoint latest-closed --to codex \
  --operation-id <op-uuid> --driver herdr-core --prepare --json
conversationctl switch --operation-id <op-uuid> --confirm <plan-token> \
  --accept-loss <manifest-hash> --json
conversationctl fork <uuid> --branch <branch> --checkpoint <closed-checkpoint-id> \
  --to trae --operation-id <fork-op-uuid> \
  --driver herdr-core --prepare --json
conversationctl fork --operation-id <fork-op-uuid> --confirm <plan-token> --json
conversationctl status --operation-id <op-uuid> --json
conversationctl reconcile --operation-id <op-uuid> --json
```

`resume`正式属于CLI范围，默认branch在prepare时一次解析并冻结；默认checkpoint为latest-closed，runtime在prepare时显式补采指定conversation，query/get仍不隐式sync。`--checkpoint <id>`选择已保存精确closed范围；只读preview不做持久update，而是检查当前来源是否使已保存快照过期，无法验证则报告需update，不伪造最新。get/query的SnapshotToken只用于展示分页，runtime不接受它。`--preferred-binding`若提供仅选原生候选，不改变HistorySelector；Resume/Fork不接受`--accept-loss`，默认预算不足或必要内容缺失返回错误，无native副作用。Switch的accept-loss仅在其明确策略与签名允许时使用，ContextPlanner仍先读取完整历史。CLI输出selector、history count/digest/coverage和strategy，便于检查恢复范围。

`query TEXT` 默认literal，`--advanced`独立启用FTS表达式，参数绑定不等于MATCH转义；`list`不接受关键词，仅metadata sort/filter；`get`原文阅读不搜索、不更新。query `--source-mode active|contains`默认active以避免歧义，其他root/date/hidden语义共享typed QueryOptions。runtime动词无阶段flag时返回usage/ConfirmationRequired，不自动confirm；--dry-run与--prepare/--confirm互斥，confirm从持久plan读action，不允许CLI覆盖to/source/budget。status读journal，reconcile显式探测driver证据并补状态，不创建或重新投递。`update --watch`是显式前台循环，可Ctrl-C；不默认daemon、不后台启动、不启动models，JSON模式NDJSON每轮一个UpdateReport，`watch`不能与dry-run混用。CLI预算/timeout与batch大小独立配置，不沿用Herdr helper 28秒SIGKILL整个CLI；SourceAdapter使用文件读取预算，runtime driver另保留控制RPC deadline。

`--json` 成功 stdout只有一个版本化JSON（watch为NDJSON），不混入probe/log/progress；stderr错误/进度，机器错误以ErrorInfo JSON输出stderr。终结失败stdout为空，partial update stdout有报告、stderr有错误摘要。退出码建议：0完成（空列表也0）；2参数/不合法query；3不存在/不可解析明确identity；4partial来源失败或覆盖缺口（已有提交不能当作整体失败回滚）；5source/RPC unavailable/unsupported protocol/UnsupportedRuntimeDriver；6busy或SourceChanged；7snapshot expired；8schema too new/upgrade required；1I/O/store corrupt/其它失败；130用户中断。schema1 facade继续保持旧退出码/错误格式，不把新CLI错误码破坏旧mod transport。runtime结果未知使用退出9与status=unknown、replay_allowed=false；确认缺失/计划过期使用退出10。可重试字段需区分重新update、原operation reconcile及不能重发prompt；schema1 facade仍保持旧错误编码。

数据update dry-run只读本地日志估算，不创建stableID、canonical库、FTS、cursor、state配置或快照，不启动RPC；first-run无库用内存identity计划，输出committed=false与planned新增数。runtime preview可按明确driver合同只读核验控制能力，但不创建native或投递prompt。update没有参数不默默同步all；list/query/get只查询已采集范围，coverage/last_synced在输出中可见。

## 确定性目录、并发与迁移

为与旧helper共用身份，默认state保持 `$XDG_STATE_HOME/herdr-sessions`（fallback `~/.local/state/herdr-sessions`），canonical/lifecycle存在同 `conversations.db`；默认cache保持 `$XDG_CACHE_HOME/herdr-sessions`，legacy cache-profile子目录继续兼容，新query-snapshots/versioned source scratch独立子目录。CLI不叫conversationctl就另造一套默认身份库。

优先级 `--state-dir/--cache-dir` → `CONVERSATIONS_STATE_DIR/CONVERSATIONS_CACHE_DIR` → schema1兼容的显式 `HERDR_SESSIONS_STATE` → XDG/fallback。所有路径resolve绝对、显式验证可写目录/符号链接策略；两种override发生冲突明示resolved path而不拼多库。配置文件CLI显式path或 `$XDG_CONFIG_HOME/conversationctl/profiles.toml`，只读读取；默认不存在不创建。machine identity继承既有state settings，source namespace持久映射；状态目录搬迁的machine_id不自动重建。

writer使用同state文件锁，bounded timeout、crash自动释放；read-only query/get用SQLite WAL读事务不拿全局写锁。legacy helper durable→cache锁顺序保留直到迁移完成，所有调用者共享锁顺序避免死锁。schema migration只在显式update write mode（有版本升级提示/报告）或后续显式维护命令，不在open ReadOnly。迁移前一致SQLite backup；FK打开但旧表仍须重建约束，不能只加pragma。source与FTS迁移backfill分批可恢复，不删除原生历史/cache。

CLI首次安装不迁移、不开源账户、不部署UI；`--version`/未来 `--capabilities --json` 仅返回编译能力与CLI schema，不开库。单独安装脚本校验checksum/版本probe、atomic rename/previous，无hc；helper安装仍schema1probe，remote安装只在明确选Herdr --on路径。发行两个binary与对应license/checksum；src新module加入现有远端源码打包合同，不能README仍只传旧src而漏library。rollback切回legacy查询flag，保留新schema备份和bindings；不因回滚软件撤销原生prompt。

## 实施阶段、依赖与 pass/fail

不估造日期或工期。每阶段交付具体artifact，依赖先过再启用下一阶段。

| 阶段/依赖 | Owned artifact | Pass | Fail/停止条件 |
| --- | --- | --- | --- |
| S0 无 | 数据与runtime两Interface/CLI schema/profile/operation合同、fixture覆盖矩阵 | query/get与Resume/Fork均绑定conversation/branch；HistorySelector/全历史seal/严格完整策略及operationId合同明确 | binding/path/搜索页能成为恢复内容入口、两入口不同state、隐式runtime |
| S1←S0 | lib.rs/config/source与runtime_control Interface + 两bin命令骨架 | 无hc可update/query/get；runtime命令返回UnsupportedRuntimeDriver；schema1probe兼容 | 数据module依赖driver或读/同步触发Core |
| S2←S1 | 三日志SourceAdapters及来源事件fixture | byte尾行/rotation/坏行gap、重复UUID profiles、TRAE身份/child/compaction/partial scan均返回可追溯batch；data update与日志缺失路径RPC调用零次 | source失败被当删除、preview伪装全文、重复同文本丢失、隐式RPC fallback |
| S3←S2 | migration/ledger/canonical/FK/FTS、全历史manifest/pin/retention及共享operation/checkpoint schema | revisions与祖先cutoff不可变、完整遍历seal可校验；重复update无重复原创；branch/投影排重及cursor/FTS事务一致 | snapshot只存revision数字但读当前head、内容或祖先缺失静默跳过、跨库假原子 |
| S4←S3 | conversation query/get分页 + 独立WholeHistoryReader + clapJSON | logical列表先collapse；get选定branch祖先可追溯；展示分页与全历史snapshot不同类型，末页任务进入seal，权限撤销使pin失效 | 用query/get第一页给ContextPlanner、snapshot混合当前head、兄弟branch混入 |
| S4a←S4 | relations/observations/assignments、Herdr显式证据接入、group query/child分页和双UI组织视图 | 三worker独立key按parent展开；同worker多任务不重复行；未知证据pending；离线展示、hidden/多父/环/关系快照验收通过 | 按role/cwd猜父子、先native分页再拼树、child正文并入parent、展示触发worker启动/任务重放 |
| S5←S4 | Resume/Switch/Fork共享ContextPlanner/状态机、HerdrCoreDriver、CLI与schema1委托、UI逻辑下移 | 全历史跨工具续接；NativeResume/Fork等价与cutoff证明；stale resume新binding同key；Fork新key精确parent；完整性/预算不足拒绝；同op同receipt | 单binding导出、静默摘要/截断或accept-loss绕过Resume/Fork、双journal、未知结果blind replay |
| S6←S5 | 双binary发行/docs、driver crash/fork/投递收据测试及授权版本认证 | 独立数据安装无hc；runtime显式HerdrCoreDriver并列出capabilities；unknown恢复不重复native/input；审计后才开放NativeDriver | install/read/sync隐式runtime、未审计native import/driver上线、未经授权认证宣称通过 |

既有测试可复用输入与隔离方式，而非全部搬成测试内部 implementation。`helper/tests/contracts.rs` 的Codex custom home/native ID/fulltext、完整分页失败缓存、目录边界是 fixture来源；native delete/continue仍是legacy Herdr测试，fork/Switch迁为runtime_control driver合同测试。[contracts.rs](../../config/herdr-mod/sessions/helper/tests/contracts.rs#L88)。`test_switch_process.py` 的fake Core/真实磁盘结构/fake TRAE是首期HerdrCoreDriver验收fixture；独立CLI数据测试仍不需要Core，runtime CLI测试明确注入该fake driver。新增以公共Interface和CLI spawn为测试面，fake RPC/fixtureClock为内部seam，测试不调用真实账户。新增parity测试same config/update数据→CLIquery与schema1logicaladapter返回同一id/coverage/排序；runtimeCLI与facade同operationId共享plan/确认/receipt/active结果，UI测试验证只attach/focus，覆盖重复业务逻辑。

离线pass/fail必须覆盖：readonly不触发adapter（spy计数零）、dryrun磁盘hash不变、update锁竞争与SIGTERM批次恢复、尾部partial不推进closedcheckpoint、malformed记录不吞、同文本双消息不丢、Codex双表示不重复、TRAEcapability不够返回unsupported、all-linked旧binding新增成branch conflict、FTS触发insert/update/delete/rebuild一致及integrity-check、unicode短中文已定义fallback、snapshotpurge失效、stderr/stdout纯净与退出码；无driver显式UnsupportedRuntimeDriver、dryrun/prepare零native副作用、跨入口同op确认一次、fork创建后崩溃只恢复child、native input未知不重发、profile/budget/checkpoint变化不确认、reconcile不launch。writer integration测试选真实sqlite事务+fixtures，避免mock SQL写出“测过但实际跨库不原子”的结论。

## Continuity 的边界必须继续显示

`conversationctl update --conversation X`把Codex A与Claude B追加的Y同步到X的canonical历史，query/get按X的选定branch能读到Y；**用户绕过新框架直接运行原生`codex resume A_UUID`仍可能stale**。新框架的`conversationctl resume X --to codex`必须通过HistorySelector/完整seal取得包含Y的全历史，A不等价则创建Codex C binding仍沿用X key；不能返回缺Y的A并称恢复成功。`fork X`同样从选定branch/checkpoint全历史建立新Y key，而非仅fork A或B自己的原生记录。原生等价/精确继承证明或完整projection收据不足时拒绝；完整数据库内容不会自动进入模型。inactive保护下移runtime_control，UI只渲染拒绝原因；现有单binding [Switch raw prompt](../../config/herdr-mod/sessions/helper/src/switch.rs#L202)须迁移，不能作为全历史合同实现。history cloud-only字段不是支持的同步入口。

本次完成的是可实施计划；未修改任何产品源码、运行产品测试、迁移/安装或调用真实账户RPC。已只读抽样本地TRAE rollout的结构；需要后续确认TRAE日志版本/history模式、完整性/压缩/子会话语义和三来源parser覆盖，它们阻止生产覆盖声明，不阻止本计划PASSED。
