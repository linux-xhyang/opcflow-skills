# 共享 Agent 模型策略：使用与实现

共享策略和 simple 工作流接入已实现。当前支持 TRAE provider、本机 Core/daemon、手工选择备用模型；正式 herdr-flow 的 provider/certification 集成仍独立管理。

## 部署与默认选择

```bash
./deploy-herdr.sh --models-only --dry-run
./deploy-herdr.sh --models-only
opc-agent-model --help
```

该部署创建公共工具、配置和三个 generic template 的软链接，不运行 release 安装、Core 重启、layout 切换或 agent。可识别的旧版模板副本会备份为 `*.md.pre-model-policy` 后迁移；有其他自定义正文或启动命令的普通文件仍拒绝覆盖。

| 部署入口 | 仓库来源 |
|---|---|
| `~/.local/bin/opc-agent-model` | `scripts/agent-model-policy.py` |
| `~/.config/opcflow/agent-model-policy.toml` | `config/agent-model-policy.toml` |
| Core 的 `dev/review/test.md` | `config/herdr-core/generic-templates/` |

可用 `OPCFLOW_MODEL_BIN_DIR`、`OPCFLOW_MODEL_POLICY_DST` 和 `HERDR_TEMPLATES_DIR` 调整部署目标；工具与其同目录模块通过真实源码路径加载，不依赖激活中的 herdr-flow release。需要 Python 3.11+、hc 与 traex，并确保工具目录在交互式 zsh 的 PATH 中。

默认 research/scope/reviewer 使用 quality（GPT-6.2-Sol），document/developer 使用 development（GPT-5.6-Sol），tester 使用 balanced（GLM-5.4）。备用链在源码中集中定义，目录可用不代表余额充足。

## 共享角色池与统一任务入口

角色池按 Coordinator TRAE thread UUID、canonical Workspace、logical role
复用。run/attempt/候选指纹/报告保持业务隔离。同一 thread 在同一 Workspace
的新 run 会发现之前保留的角色；`final.md` 不结束角色生命周期。

重复判定为同一 scope、同一 logical role 下存在至少两个 `state=live` terminal。
working/idle/done 均计入，finished 不计入；run、attempt、stage、template、name、
model 都不会区分角色槽位。来源不明、角色冲突或 immutable parent 变化属于身份
错误，单独返回 blocked。任一角色重复或身份错误都会阻止该池的新任务准入。

同一 Workspace 下由两个不同 TRAE thread 发起的 flow 使用两个独立池，每个池可
分别拥有 research 等角色，不互相判重或复用。同一 thread 在另一 terminal 恢复
仍使用原池，但必须核对 parent 交接。角色池没有源码写入隔离：并行开发应分配
不重叠的 owned paths 或串行执行；需要独立文件时由用户手工创建不同 worktree。
自动判重要求所有 Coordinator 使用同一 pool root 和 pool-enabled task/check；
没有池上下文的 legacy check 仍为单 run 检查。

先冻结 `coordinator.json`（address/thread_id）、`request.md`（明确 Workspace），
初始化 `workers.json`，再执行：

```bash
opc-agent-model init --run-dir <absolute-run-dir>
opc-agent-model pool-show --run-dir <absolute-run-dir>
opc-agent-model task --run-dir <absolute-run-dir> \
  --role research --stage research \
  --task-file <absolute-complete-task-file>
```

`task` 自动处理发现、等待、跨 run 租约、模型绑定/应用、attempt 登记与单次投递。
新角色仍使用 Core `terminal.run` 和原 template 首任务，显式传 parent、labels
及白名单 env；launcher 仍为 `traex --model ... --session-id <UUID>`。
当前 TRAE 的 `--session-id` 是 legacy alias/标题，不能作为实际 thread UUID。
受管 launcher 的随机 UUID token 会在启动前登记。旧实例缺少进程 inbox 时，
工具仅通过已登记 token 核验：前台 argv、PID/创建时间、进程 HC_TERMINAL_ID、
当前终端标题必须一致；只读 `thread/list` 必须返回唯一、完整的精确 token 名称，
且 CLI source、TRAE provider、cwd、创建时间和已有 native UUID 都匹配。
普通标题、未登记 token、分页未完成、重复名称、实例变化或缺少事实均拒绝绑定。
跨 run handoff 保留原 launch token；不会重启旧角色或把 alias 当作 native UUID。
启动 token 与实际 thread ID 分开保存且不能互相猜测。除上述已登记 launch challenge
外，唯一直接身份事实是受支持的 TRAE 前台 argv 中明确的 `resume <UUID>`。
普通非 resume、非已登记 launch 进程即使同时继承了相互匹配的
`TRAECLI_THREAD_ID`、`TRAECLI_SESSION_INBOX`、cwd、terminal 和时间事实，也只能返回
`action_required`；这些同源环境值不构成独立的进程所有权证明。工具不再以 cwd、
时间窗、最新 session 文件、inbox metadata 或裸 `--session-id` 搜索作为绑定权威。
现有 launch nonce/alias 若没有上述进程绑定证据就
保持未核验。已登记 nonce 的结构化兼容路径只接受上述完整证明，碰撞或
不完整分页会阻塞；不会猜测 winner。

首次 Core 投递使用独立的 60 秒单调截止时间；收到真实 Core 返回后才开始 5 秒
settling，不把 CLI 冷启动时间从绑定预算中扣除。替换已结束实例时，在投递前清空
当前 terminal、native thread、创建时间和 loaded model 等旧绑定事实，保留历史记录、
策略以及新 launch token/operation；新实例须独立证明身份。首次投递超时仍保留 unknown，
不会从终端状态推断 ACK，也不会重发。settling 共用一个单调截止时间，并把剩余预算传给 `hc get`、前台 `ps`、
native read 和一次针对新终端的 Core wait；首次绑定使用剩余 settling 预算并预留最终
读取时间，不使用追加发送的 0.5 秒 advisory 上限，也不等待任意其他 child 的事件。
之后只做一次最终观察。无关 child news 不会
重启循环。超时保留原 reservation/terminal，不重启实例，也不重发业务任务。

已授权清理后，若旧启动仍为 `verification_required`，替代启动须证明正式释放记录、
完整当前租约、原 launching operation/token 与已结束 Core 实例的 owner/labels 一致，
且 singleton 判定为 launch；这些证据只允许新实例启动，不补造旧任务回执或原生 capture。
追加任务、补充研究、修订 scope、repair、新 run 均走 `task`，避免 Coordinator
遗漏复用或重复登记。reviewer/tester 必须传当前 `--candidate-fingerprint`。
`start` 保留为底层接口；它也拒绝同池已有角色，不作为常规流程入口。

任务文件采用 phase-prompts 的完整合同，所有路径绝对化。Research 必须声明唯一
`Required report: <本 run 中尚不存在的绝对路径>`。追加研究使用新报告，例如
`research-supplement-2.md`，显式给出完整请求和先前报告，不能覆盖已收集报告。
开发/文档/测试新实例 cwd 为 Workspace；只读角色为 run 私有目录。
复用不改变原 cwd 或权限，缺少新报告目录访问权限时处理原会话的授权流程。

| 返回 decision | 行为 |
|---|---|
| started / sent | 首任务或 send 已执行；检查 start 事实并收集报告，尚非业务 gate 通过 |
| wait | busy、未收集或存在 pending reservation；保留 worker，无新 attempt/启动 |
| blocked | 双实例、未知来源或 parent/scope 冲突；不选择 winner、不新建 |
| model_required | 身份/模型未核验；保留租约，无新 attempt；恢复后重走完整 task |
| verification_required | 已尝试投递但结果不明确；不再投递，保留 reservation，核对原证据 |

`--dry-run` 展示 launch/reuse/attempt，无租约和业务写入。
交接前要求源 registry 最新 attempt 为 reusable、源报告存在且非空。
新 run 写入 `worker-handoff-<role>-<uuid>.json`，包括源 registry/report digest、
前后 run/目录、terminal、previous attempt；原 terminal 标签和旧 registry 均保留。
新 run 的任务前缀明确当前 run/attempt/证据目录。移交后旧 run 的 send/mark/model
控制被拒绝；任何物理 parent 变化都要先显式 reconciliation。

## 池迁移、生命周期与恢复

池默认位置为系统临时目录 `herdr-flow-role-pools-<uid>`；可通过
`OPCFLOW_ROLE_POOL_ROOT` 指定同一用户拥有的 0700 目录。各 Coordinator 应使用
同一根目录。文件名为 thread/Workspace scope hash，池文件/锁为 0600。
`model-policy.json` 保存 descriptor；池保存已登记 runs、角色租约、revision 和 events。
临时根被清理后不会根据模型 state 静默新建池或重建角色，应恢复证据并重新检查。

旧模型 run 通过 `pool-init` 登记 scope；已完成旧 attempt 可通过 `pool-adopt`
建立租约并验证 loaded 模型：

```bash
opc-agent-model pool-init --run-dir <run-dir>
opc-agent-model pool-show --run-dir <run-dir>
opc-agent-model pool-adopt --run-dir <run-dir> --role research
```

旧 run 尚未收集时，先核验报告并用 helper `mark --disposition reusable`；未租出的
legacy worker 允许其原 run 收集，避免 adopt/mark 互相等待。缺失/歧义来源、多个
同角色、不同 parent 均阻止迁移。t4p 的 t4r/t4y 曾属于此双实例情况，初次实现
没有自动选择或清理真实 worker。随后用户明确授权清理，已保留 pj27b 的 t4y、t50、
t51，结束并登记 pj27a 的 t4r、t4s、t4t。两个 run 已登记同一池，清理后 gate 为
healthy、duplicates={}、errors=[]；当前 pj27b registry 和源报告内容保持不变。
清理审计独立保存在该 run 的 duplicate-reconciliation 目录，不构成模型换模或业务投递验收。

池锁覆盖 gate/claim/model control/reservation/record/send；registry 稳定 sidecar
锁保护读改写，锁顺序为 pool 后 registry/model。首次启动先持久化 launching operation
及 `pool_operation` 标签；登记前写 recording、登记后 prepared。记录文件不能跨文件
原子提交，所以中断保留 reservation、明确等待，不以缺失 entry 推断可新建。
首任务 receipt 在锁内按 role/attempt/terminal 更新；`started` 缺失保持 unconfirmed。
同 digest 的已登记但未尝试任务可续投；已有 receipt 的任务禁止重复发送。

收集时 helper `mark reusable` 核验 readiness、报告与 delivery，随后清 task reservation。
未核验的 delivery 无自动重试/自动解锁入口：保留 worker，核对实际副作用和证据；
不能编辑 registry 来伪造 receipt。若无法确认完成，按显式清理规则处理，并在下一
业务 attempt 中记录失败和剩余工作。这是保守恢复边界，不是自动事务回滚。

完成 run 后保留角色。用户要求清理或已证实不可用时，记录原因、核验实际效果，
只终止当前 lease 所属 worker，确认 `state=finished`，mark finished 后执行：

```bash
opc-agent-model pool-release --run-dir <run-dir> --role <role> \
  --terminal <finished-terminal> --reason <audited-reason>
```

release 不 kill。无 terminal 地址的未知 launch 需靠 `pool_operation` 标签匹配已结束
实例才可释放；完全无法找到实例时保持阻塞。退出/中断/权限错误本身不许可新建。
手工原生 `hc run` 不受此工具物理拦截，技能强制统一 task；直接绕过会在下一 scan
被发现为 duplicate 或 unknown evidence。

## 已有 run 的接入与换模

已有 run 没有模型状态时先 init，随后按池迁移步骤 adopt；已有本 run lease 后可显式重新 bind：

```bash
opc-agent-model bind --run-dir <run-dir> \
  --role developer --terminal <developer-terminal>

# 若需要显式核对某个线程，--thread 必须与工具证明的前台线程一致
opc-agent-model bind --run-dir <run-dir> \
  --role reviewer --terminal <reviewer-terminal> --thread <thread-uuid>
```

绑定校验 registry、immutable parent、run/role、前台 UUID 或唯一启动元数据匹配，并读取 daemon 的 loaded thread。无法证明身份时停止绑定；不按 title、新旧顺序或陈旧 caller 标签选线程。

本轮全部 worker 切到一个模型，清除原本具体角色覆盖：

```bash
opc-agent-model set --run-dir <run-dir> --all-workers \
  --model GLM-5.4 --clear-role-overrides --apply
```

只切 developer，或为 reviewer 选择质量策略：

```bash
opc-agent-model set --run-dir <run-dir> --role developer \
  --model DeepSeek-V4-Pro --apply
opc-agent-model set --run-dir <run-dir> --role reviewer \
  --strategy quality --apply
```

已有会话使用 `thread/settings/update`，只提交 threadId/model，不提交权限、cwd 或业务 input。核验 update 返回的有效设置以及 thread/read。不会把模型命令输入权限/认证对话框，不终止原 agent，不增加业务 attempt，不重发业务任务。

Core 或 daemon 报告请求仍 active 时保存 pending；Core 明确 busy 时只核对前台归属，不等待 daemon 的模型读取。Coordinator 等待当前请求完成后执行：

```bash
opc-agent-model apply --run-dir <run-dir> --pending
opc-agent-model show --run-dir <run-dir>
```

未启动角色显示 unbound，并在未来 start 时使用新目标。已经运行但尚未 bind 的角色也显示 unbound；这不表示现有会话已切换，需要先 bind。全部 worker 不包含 Coordinator。

## 恢复、备用链与长期默认

```bash
# 回到本轮冻结的策略，清除本轮覆盖
opc-agent-model restore --run-dir <run-dir> --all-workers --apply

# 显式重新读取共享文件；之后 apply 才切已有 worker
opc-agent-model reload --run-dir <run-dir>
opc-agent-model apply --run-dir <run-dir>

# 手工选择该角色策略中的下一个可用候选
opc-agent-model next --run-dir <run-dir> --role developer --apply

# 用户明确要求保存默认时才修改共享源码
opc-agent-model policy-set --role developer --model GLM-5.4
```

优先级：具体角色的本轮覆盖 > 本轮统一覆盖 > 快照中的角色配置 > 快照默认。普通统一覆盖保留具体角色覆盖；`--clear-role-overrides` 显式清除它们。restore 回到旧快照；reload 才采用新共享文件。单角色 restore 清除该角色覆盖，若存在本轮统一覆盖，则继续继承它。

next 不自动循环、不查询或伪装余额；依次跳过目录中不可用的候选，链耗尽明确报错。用户直接 set 一个模型会清除旧备用链关联；选择 strategy 可恢复其备用链。policy-set 更新真实源文件，保持部署软链接。

## 状态、错误与投递门禁

`model-policy.json` 保存快照/digest、revision、覆盖、terminal/thread 绑定、目标/实际配置模型、operation ID 和 canonical events。稳定 sidecar 文件锁与原子替换保护完整读改写；不建立第二份必须同时提交的日志权威。

| 状态 | 后续动作 |
|---|---|
| verified | 模型符合目标，仍按业务 gate 决定是否投递 |
| planned | 目标已变，需 apply |
| pending | 等待同一 worker 的安全边界，然后 apply |
| unbound | 尚未启动，或已有 worker 尚未完成绑定 |
| switching | 已登记外部控制操作；异常中断后先恢复核验 |
| verification_required | 结果未知或服务端缺少事实，apply 先读回，不盲目再次修改 |
| action_required（返回结果） | 身份/daemon/兼容性问题，需要用户处理；保留原 worker |
| failed | 已确认登记失败等；检查审计与 worker 状态，不伪造成功 |

结果未知时，如果 apply 读到目标模型已生效，可完成核验而不再次 switch；若仍不符合目标，保持不确定，用户核对后才用 `apply --role ... --retry` 显式重试。该参数不会 retry 业务任务。

CLI 退出码：0 表示命令完成或只是选择未来目标；2 表示配置/身份/操作错误；3 表示批量 apply 有未完成项，或 task/pool-adopt 返回 wait、blocked、model_required、verification_required。始终阅读每个角色状态，unbound 不等于已有会话切换成功。

simple 的业务 send 在模型状态存在时检查绑定/status，再读取实际 loaded 模型；未 verified 或人工换模导致漂移时拒绝投递。legacy 没有 model-policy.json 的 run 保持旧行为，必须显式接入后才获得模型门禁。

实际模型字段指当前 configured Session 模型，不是每轮供应商执行或最终 credit 账单。TRAE 自身 Plan/Review 覆盖、服务端 reroute 等执行细节需按原生配置和 telemetry 判断，本功能不伪造执行归因。

本机工具读取 daemon socket/前台进程时，TRAE 工具沙箱可能拒绝访问。此时按报错申请相应的本机读取/控制权限，或在原终端运行工具；工具不会自行放宽沙箱、启动/重启 daemon。旧版不返回 loaded 模型或控制设置时，提供手工 `/model` 后重新 bind/apply 的路径。

TRAE 的 `app-server-control.sock` 使用 WebSocket over Unix socket，不能直接使用
JSON-lines `initialize`。模型读取/控制由标准库 UnixWebSocketRpc 连接已存在的
本用户 socket，验证 HTTP Upgrade、握手 key、frame mask/大小和响应 ID，
处理 ping 与分片，每次 RPC 有界等待；Core `hc connect` 保持原 JSON-lines 协议。
服务连接结束只关闭自己的 socket，不启动、停止或重启共享 daemon。

## 本次角色池计划与范围核对

修复跨 run 不复用的问题需要增加角色租约层，并将技能的任务入口收敛到公共控制工具。
计划只扩展 simple 工作流；保持原 Core template、TRAE structured model transport、
每 run 证据与正式 herdr-flow certification 边界。

```mermaid
flowchart LR
    REQUEST[新 run 或追加需求] --> COORD[当前 Coordinator thread]
    COORD --> TASK[公共 task 入口]
    TASK --> GATE[thread + Workspace + role gate]
    GATE --> WAIT[busy / unknown: 保留等待]
    GATE --> REUSE[唯一 collected worker: 租约交接]
    GATE --> LAUNCH[无 worker 且无 reservation: 原 template 首任务]
    REUSE --> MODEL[原线程核验 / 换模]
    MODEL --> RECORD[当前 run 独立 attempt / report]
    LAUNCH --> RECORD
    RECORD --> COLLECT[单次投递后核验报告]
    COLLECT --> RETAIN[mark reusable / 保留角色]
    RETAIN --> GATE
```

| 计划变化 | 实际文件 | 范围核对 |
|---|---|---|
| thread/Workspace/role 共享租约、reservation、handoff | scripts/agent_role_pool.py | aligned |
| task 入口、模型控制租约校验、迁移/释放 CLI | scripts/agent_model_policy.py | aligned |
| resume 子命令线程识别 | scripts/agent_model_transport.py | aligned；匹配 t4p 实际前台 argv |
| pooled 登记/投递/收集与稳定锁 | skill scripts/check-worker-singleton.py | aligned |
| 生命周期、统一任务与补充研究合同 | SKILL.md、references/phase-prompts.md | aligned |
| 隔离回归 | tests/test_agent_role_pool.py、test_agent_model_transport.py | aligned |

角色池实现未修改业务仓库、Core/daemon 实现或已有 generic template 启动命令，
也未实施多 agent runtime 切换。随后授权的真实重复实例清理按迁移章节单独审计。
公共入口软链接解析真实源码目录，新模块随源码可见。

## 实际框架与修改范围评审

```mermaid
flowchart TB
    CFG[config/agent-model-policy.toml] --> TOOL[scripts/agent_model_policy.py]
    ENTRY[agent-model-policy.py 公共入口] --> TOOL
    DEPLOY[deploy-herdr.sh models-only] --> CFG
    DEPLOY --> ENTRY
    SKILL[simple SKILL 与 phase-prompts] --> TOOL
    TPL[generic dev/review/test templates] --> ENTRY
    TOOL --> RPC[agent_model_transport.Rpc]
    RPC --> CORE[Core terminal.run]
    RPC --> MODEL[TRAE model/list 与 thread/read/settings/update]
    TOOL --> STATE[model-policy.json 与 canonical events]
    TOOL --> POOL[agent_role_pool.py 共享租约与 pool lock]
    POOL --> SCOPE[Coordinator thread + canonical Workspace + role]
    POOL --> HANDOFF[worker-handoff JSON 与源报告摘要]
    POOL --> RUNS[各 run 独立 workers.json / attempt / reports]
    TOOL --> SINGLE[现有 singleton record/gate]
    SINGLE --> TOOL
    TEST[policy/transport/singleton/deploy 测试] --> TOOL
    TEST --> SINGLE
```

| 计划模块 | 实际落点 | 范围结论 |
|---|---|---|
| 共享策略 | config/agent-model-policy.toml | aligned |
| 公共工具、launcher、状态 | scripts/agent-model-policy.py、agent_model_policy.py | aligned |
| Core/会话适配 | scripts/agent_model_transport.py | aligned；独立标准库 transport，无 formal release 依赖 |
| simple 接入 | SKILL.md、phase-prompts.md、check-worker-singleton.py | aligned |
| generic templates | dev.md/review.md/test.md，仅启动命令变化 | aligned |
| 部署 | deploy-herdr.sh、新部署测试 | aligned；新增 models-only，不修改正式部署事务源码 |
| 兼容性核验 | 本机生成协议 schema，隔离 fake 协议与 fixture 测试 | aligned；结构化控制优于计划中的 UI 命令 |

结构化会话控制是方案中“优先可靠结构化事实”的具体实现选择。未修改 Core、TRAE 源码、正式 bug templates、业务仓库或现有 run 的 registry。没有引入后台轮询 daemon。

## 验证边界

隔离测试覆盖策略层叠、快照恢复、软链接、并发状态更新、模板首任务与 env、原地换模、busy pending、未知响应恢复、业务 send 门禁及部署 dry-run/冲突保护。

角色池新增隔离回归覆盖跨 run 与同 run 增补、双实例、scope 隔离、旧 run 控制拒绝、报告检查、模型失败、未知首任务/启动 reservation 与 release dry-run。本轮隔离回归 60 项通过（role pool 16、model policy 23、transport 6、singleton 15），另有部署回归 7 项通过。Python 语法、公共 CLI help 和 diff 格式检查通过。未运行 SKILL.md 专用校验器。

本机已只读核验现有 daemon 的 model/list，默认四个模型均在目录中。工具/策略软链接和三个旧模板的备份迁移已完成。真实会话换模、新 worker qualification prompt、credit 故障复现和后续执行模型归因仍需隔离 live 验收；本次未对现有真实 worker 执行 switch 或发业务任务。这些隔离测试不等于 T4/T5 certification。

对 t39 的只读前台身份检查成功；随后的 daemon initialize 超时，未取得模型事实，未自动重试或重启 daemon。该结果保留为当前机器兼容性限制，不能把 t39 宣称为已完成模型绑定/核验。
