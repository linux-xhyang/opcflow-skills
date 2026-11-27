# 共享 Agent 模型策略与会话原地切换方案

- 状态：用户已确认，第一版已实现；真实会话控制与 credit 故障仍待隔离 live 验收。
- 日期：2026-11-26。
- 首个接入方：`herdr-flow-simple-orchestrator`。
- 目标：一份共享策略、角色按需覆盖、已有会话原地切换。
- 本文保留确认时的设计；实际命令、框架和验证边界见 [使用与实现](SHARED_AGENT_MODEL_POLICY.md)。

## 1. 要解决的问题与最终体验

当前 generic `dev/review` template 及 simple skill 分别写死 GPT-5.6-Sol、GPT-6.2-Sol；test 使用 TRAE 默认模型。额度耗尽后，用户需要逐个进入终端切换模型，新启动的角色又可能回到原模型。

目标体验是在 Coordinator 中指定一次：

```text
本轮全部 worker 切到 GLM-5.4。
developer 单独改用 DeepSeek-V4-Pro，其余不变。
GPT 的额度用完了，本轮受影响角色使用各自的下一个备用模型。
恢复本轮角色默认策略。
```

Coordinator 调用公共工具解析、应用、核验并报告结果。一个 busy worker 显示 pending，已切换的显示 verified；批量部分成功不能报告全部完成。

“全部 worker”只包含工作流的 research/document/scope/developer/reviewer/tester，不包含发起会话 Coordinator。Coordinator 的切换可手工使用 `/model`；统一工具的 Coordinator 控制留作后续扩展。

第一版用户指定后手工触发切换，不自动检测余额、不自动跨供应商切换、不自动重跑业务任务。共享工具供其他 skill 复用；正式 herdr-flow 的接入另行实施，遵守其 provider qualification 和 certification 合同。

## 2. 已核实的能力与边界

| 能力 | 当前证据 | 对设计的影响 |
|---|---|---|
| TRAE 启动选模 | `traex --help` 支持 `--model`、`--profile` | 新 agent 使用解析后的模型启动 |
| TRAE 会话选模 | 本地 traecli-guide 记录 `/model <模型>` 和 `/status` | 原地切换的候选控制接口，需验收实际版本行为 |
| profile 层叠 | `--profile` 加载对应 `.traecli.toml` | 可继承现有认证/权限；模型策略不负责改写这些设置 |
| Core 原生模板 | `hc schema` 的 `terminal.run` 支持 template + 完整首任务 | 保留现有模板职责与首任务投递行为 |
| Core 环境覆盖 | `terminal.run.env` 为结构化字符串字典；CLI `hc run --help` 没有 env 选项 | 新启动路径通过 RPC 传入模型，不能假定 shell 调用者的环境会传给 Core |
| Core 投递保护 | `terminal.send` 默认拒绝 blocked、等待草稿；`if` 只有 idle/working | 已核验 TRAE done 使用普通 send；不用 `--force` 绕过对话框 |
| 模型 fallback | 本地参考明确提供 queue_timeout 配置示例 | 不推定 credit 耗尽属于原生已支持触发器 |

`hc get` 的 argv 反映启动参数；会话内换模后，旧 `--model` 仍可能保留。argv、terminal title、模型标签和任务中的自述均不能单独证明实际模型已经改变。

实施前要确定可可靠读取的会话模型事实：优先结构化 session 状态/事件；若实际版本只有 `/status` 输出，可使用经 fixture 和 live case 验证的解析器。无法可靠判定时返回 verification_required，保留手工核验路径，不报告 verified。

## 3. 架构与职责

```mermaid
flowchart LR
    P[共享策略 TOML] --> R[公共解析器]
    S[当前 run 快照与覆盖] --> R
    C[Coordinator 用户指令] --> R
    R --> D[角色目标模型]
    D --> L[新 worker 启动适配器]
    D --> A[已有会话切换适配器]
    L --> H[Core terminal.run + env]
    H --> T[原有角色 template]
    T --> W[模型 launcher 启动 TRAE]
    A --> E[原终端的 model 控制命令]
    W --> V[实际模型核验]
    E --> V
    V --> S
```

| 模块 | 职责 |
|---|---|
| 策略解析器 | schema/角色/策略校验、覆盖优先级、模型可用性查询、输出目标与来源 |
| 运行状态管理 | 策略快照、覆盖、operation ID、pending 切换、实际模型与核验事实 |
| 新启动适配器 | 复用模板，显式 parent/cwd/labels/env，接入 singleton admission |
| 模型 launcher | 接收限定的模型/角色参数，exec TRAE；手工模板启动可解析共享默认 |
| 会话切换适配器 | 身份核验、状态检查、发送控制命令、结果核验、未知结果恢复 |
| skill | 将用户表达转成确定操作，展示计划和每个角色结果；不自己重实现选模算法 |

公共源码拟放在 `scripts/agent-model-policy.py` 及必要的同目录模块，部署为 `opc-agent-model`。simple 的 helper 只做接入，不复制策略或切换算法。

## 4. 配置与优先级

唯一长期配置源码：`config/agent-model-policy.toml`。

部署入口：`~/.config/opcflow/agent-model-policy.toml` 软链接到仓库源码。它是 opcflow 公共工具配置，Herdr Core 和 TRAE 都不会直接解析其中的策略字段。

配置示例：

```toml
schema_version = 1

[defaults]
strategy = "balanced"
fallback_mode = "manual"

[strategies.balanced]
model = "GLM-5.4"
fallback = ["DeepSeek-V4-Pro"]

[strategies.quality]
model = "GPT-6.2-Sol"
fallback = ["GLM-5.4", "DeepSeek-V4-Pro"]

[strategies.development]
model = "GPT-5.6-Sol"
fallback = ["DeepSeek-V4-Pro", "GLM-5.4"]

[roles.research]
strategy = "quality"

[roles.scope]
strategy = "quality"

[roles.reviewer]
strategy = "quality"

[roles.document]
strategy = "development"

[roles.developer]
strategy = "development"

# tester 未覆盖，继承 balanced
```

示例不代表当前账号一定有权限或额度。选中的模型须在当前执行机器的 TRAE 模型目录中核验；目录可用也不等于余额充足。第一版 provider 固定为 TRAE，认证、backend、harness、权限与上下文窗口继承现有配置；不通过换模改变 worktree 或权限。

优先级从高到低：

1. 当前 run 的具体角色覆盖。
2. 当前 run 的统一覆盖。
3. run 快照中共享文件的角色配置。
4. run 快照中的共享默认。

同一层只允许 model 或 strategy 二选一。缺省角色继承默认；未知字段、未知角色、无效策略引用、重复备用项等显式报错。直接指定模型时，不默默保留不相关策略的备用链；切回命名策略后才恢复其备用链。

run 创建时冻结策略快照与 SHA-256。文件后续变化不自动作用于已有 run。恢复默认表示清除本轮覆盖并回到快照；重新加载最新共享文件使用单独 reload 操作。

统一覆盖不会删除已有的具体角色覆盖。要求所有角色确实一致时，工具计划须列出并明确清除这些覆盖；自然语言“全部切换”映射为显式 `--clear-role-overrides`，结果展示哪些覆盖被替换。

## 5. 新 worker 启动

新启动链：resolve → singleton gate → 注册的 template 校验 → `terminal.run` → parent/role/model 核验 → record。

Core RPC 使用原 template 名及完整首任务，通过 `env` 传入白名单业务变量，例如 `OPCFLOW_AGENT_ROLE` 与 `OPCFLOW_AGENT_MODEL`。明确传 `parent`，不覆盖 HC_TERMINAL_ID、会话标识或其他 Core 身份变量。

generic template 的职责正文保留，启动命令改用部署好的模型 launcher。launcher 默认角色按模板映射为 developer/reviewer/tester；RPC 传来的 logical role 可将 dev 用于 document、review 用于 scope/research。launcher 使用参数数组 exec `traex --model <已校验值>`，不拼接可执行 shell 文本。

CLI 没有 env 参数，所以 simple 的启动入口需改为公共工具封装 RPC；不能只在 `hc run` 前临时 export 模型并声称已传给 child。

现有 skill 的精确模型命令校验改为校验 TRAE launcher/provider 合同、注册模板及其职责来源。保留 logical role、singleton、parent、首任务、报告、权限和候选 fingerprint 合同。

初次启动仍有“任务开始后才 record”的现存窗口，本功能不声称消除该窗口；沿用串行 admission 和登记失败隔离规则。完整启动 reservation 事务是独立后续工作。

## 6. 已有会话原地切换

```mermaid
stateDiagram-v2
    [*] --> planned
    planned --> pending: 当前 worker busy
    planned --> switching: 身份及输入就绪已核验
    pending --> switching: 到达安全边界并重新核验
    switching --> verified: 实际模型符合目标
    switching --> verification_required: 结果未知或缺少可靠模型事实
    switching --> failed: 明确拒绝或不可用模型
    verification_required --> verified: 恢复检查确认目标模型
    verification_required --> failed: 恢复检查确认未应用
```

执行顺序：

1. resolve 目标并输出计划；检查 frozen Coordinator、run、workers registry、immutable parent、foreground 和实际模型事实来源。
2. 锁内登记独立 model operation ID、目标及当前状态；该操作不增加业务 attempt，不改候选 fingerprint 或报告 verdict。
3. idle/已核验 done：在原终端执行 `/model <目标>`。busy：登记 pending，Coordinator 在 hc wait/下一阶段边界调用 apply；第一版没有后台轮询守护进程。
4. 核验模型切换事件或 `/status` 中的当前 Session 模型与同一线程身份。目标已生效时标 verified，否则 failed/verification_required。
5. 模型未 verified 时，阻止该角色的新业务投递；既有报告仍按原候选和 gate 规则处理。
6. 模型 verified 后检查业务进度。恢复被拒绝的模型请求或下发新任务属于独立业务操作；换模不会自动再次发送原始完整阶段任务。

`/model` 与 `/status` 是会话控制命令，不能走现有“每 attempt 只能 send 一次”的业务发送入口；必须有单独控制入口、操作记录和幂等恢复。切换不 kill/restart/新建 terminal，也不重写其他 agent 的 profile 文件。

quota 错误可能仍在 working 重试，或者显示 blocked/error。普通 send 会拒绝 blocked，第一版不使用 force。若安全的本地控制接口尚未验证，返回 action_required，让用户在原终端结束失败请求、处理提示并 `/model`；随后工具重新核验。在此分支不把自动原地切换当成已成功。

即使换模命令可通过本地 UI 执行，也要验证它是否自动重试失败模型请求。若会自动重试，应识别该行为并保留业务进度；不要再由 Coordinator 额外发送一次“继续”制造重复。

## 7. 公共操作接口

以下命令是拟议接口，实施后才可执行：

```bash
opc-agent-model show --run-dir <run-dir>
opc-agent-model resolve --run-dir <run-dir> --role developer

# 当前 run 的全部 worker，一致覆盖并立即应用可切换项
opc-agent-model set --run-dir <run-dir> --all-workers \
  --model GLM-5.4 --clear-role-overrides --apply

# 单角色覆盖；busy 的原 worker 进入 pending
opc-agent-model set --run-dir <run-dir> --role developer \
  --model DeepSeek-V4-Pro --apply

opc-agent-model apply --run-dir <run-dir> --pending
opc-agent-model next --run-dir <run-dir> --role reviewer --apply
opc-agent-model restore --run-dir <run-dir> --all-workers --apply
opc-agent-model reload --run-dir <run-dir>
```

set 只写目标；显式 `--apply` 才应用已有会话。未启动角色在未来启动时使用目标。所有写操作提供 dry-run，计划按角色输出 terminal、当前/目标模型、来源、动作和兼容性问题。部分成功用独立结果表示，重复调用不得丢失 pending 或覆盖未完成 operation。

next 由用户手工触发，按角色策略备用链选择下一个可用候选，跳过本轮明确标记不可用的候选；链耗尽保持阻塞。一次 next 不无限循环，不修改共享长期默认。

长期默认修改单独使用 `policy set` 类接口，要求用户表达“保存为默认”。部署路径是软链接时必须锁定并修改源文件，原子替换源文件，不能把软链接替换成普通文件；更新产生新的策略 digest，已有 run 继续使用快照。

## 8. 状态、并发与恢复

run 下的 `model-policy.json` 是唯一可变模型状态权威，包含 frozen run/Coordinator、策略快照、revision、覆盖、角色目标/实际模型/事实来源、操作及审计 events。

采用稳定 sidecar 文件锁保护完整读改写，使用原子替换和 operation ID。不能把模型状态和独立 JSONL 日志当成两个都必须同时成功的权威写入点。需要 `model-events.jsonl` 时从 canonical events 导出，作为可重建视图。

业务 registry 与模型状态各自有锁，第一版 Coordinator 串行运行启动、切换和任务投递；跨文件不宣称原子事务。每次外部动作前核验 operation/terminal 身份，模型状态在操作中或未知时业务 send fail closed。不要持锁跨长期 busy wait。

操作结果未知时重新读取实际模型，目标已生效则补核验记录；确认未应用后才允许显式重试。批量操作保留每个角色的独立结果。进程退出、parent 变化、同角色重复实例等返回 blocked，不隐式选择另一个 terminal。

控制命令回执表明被投递，不一定说明模型生效。只有可信实际模型事实才能推进 verified。没有核验事实的旧 run 允许接入，但开始为 unknown；不能用 argv 回填“实际模型”。

## 9. 计划与实际涉及的模块框架

```mermaid
flowchart TB
    CFG[新共享模型策略] --> TOOL[新公共工具及 launcher]
    DEPLOY[部署脚本] --> CFG
    DEPLOY --> TOOL
    SKILL[simple SKILL 与 phase contracts] --> TOOL
    TPL[generic dev/review/test templates] --> TOOL
    TOOL --> RPC[已有 Core RPC 连接及接口]
    TOOL --> MODEL[TRAE 模型目录与会话控制适配器]
    TOOL --> STATE[run 模型状态与审计]
    SINGLE[singleton helper] --> STATE
    SINGLE --> RPC
    TEST[新增策略与会话控制测试] --> TOOL
    TEST --> SINGLE
```

| 文件/模块 | 拟修改内容 |
|---|---|
| `config/agent-model-policy.toml` | 新增共享策略；具体初始模型按用户确认的配置落盘 |
| `scripts/agent-model-policy.py` 及必要同目录模块 | 新增解析、状态、管理 CLI、launcher 与 Core/会话适配 |
| `skills/herdr-flow-simple-orchestrator/SKILL.md` | 删除固定模型校验，接入 resolve/启动/切换/核验；额度场景与 pending 操作合同 |
| `references/phase-prompts.md` | 补充模型控制与业务任务分离的角色合同 |
| `scripts/check-worker-singleton.py` | 接入模型未 verified 时的投递门禁；保持业务 attempt 语义 |
| `config/herdr-core/generic-templates/{dev,review,test}.md` | 启动命令调用公共 launcher，保留职责正文 |
| `deploy-herdr.sh`、必要的部署测试 | 部署配置和公共入口软链接，dry-run 与已存在路径冲突处理 |
| `tests/` | 模型策略、启动 env、切换/核验、恢复及 singleton 交互回归 |
| 本文及相关使用说明 | 使用实例、限制与验证证据 |

公共工具若复用 `src/herdr_flow/herdr_adapter.py`，优先复用现有接口；不扩大其 provider certification 语义。打包/导入路径要在实现计划中确定并验证，避免 standalone skill 依赖未激活的 release。

实现后必须输出实际模块框架图，逐项对照本表与 planned 节点/边；新增模块或依赖边需要说明并评审。当前文档阶段不修改以上实现文件、不操作业务仓库、不控制真实 worker、不重启 Core。

## 10. 分阶段实施与验收

| 阶段 | 交付与完成条件 |
|---|---|
| A：策略基础 | 解析、优先级、快照、show/set/restore/reload/next；错误配置明确失败 |
| B：新启动接入 | launcher 与 RPC env、template 合同、部署软链接；新角色启动模型可核验 |
| C：原地切换 | 控制入口与真实模型核验、busy pending、部分成功和未知结果恢复 |
| D：集成验收 | simple 接入、额度失败手工恢复案例、修改后框架图评审与使用说明 |

最小回归矩阵：

| 场景 | 必须满足 |
|---|---|
| 默认/角色/run/具体角色覆盖 | 按既定优先级解析，show 可解释来源 |
| all-workers 与既有角色覆盖 | 显式清除后真正一致；普通统一覆盖不静默删除角色覆盖 |
| 共享文件更新/restore/reload | 已有 run 保持快照；restore 回旧快照，reload 才采用新文件 |
| 新 worker 启动 | RPC env 有解析模型，原 template 首任务/parent/role 保留，不覆盖身份变量 |
| idle/done 换模 | 原 terminal/thread 保留，模型事实符合目标，无新业务 attempt、无重建 |
| busy 换模 | pending，安全边界后 apply；当前任务不重复投递 |
| blocked/auth/permission/quota | 分类准确，未核实控制路径不 force；手工切换可恢复核验 |
| 切换时自动重试模型请求 | 识别实际行为，Coordinator 不额外重复发送业务任务 |
| 启动 argv 与实际模型不同 | 使用会话事实核验，不使用旧 argv 宣称成功 |
| 模型不可用/备用链耗尽 | 明确失败或 blocked，不无限选择或重试 |
| 部分成功/未知回执/工具崩溃 | 保留 per-role 结果和 operation，恢复不重复外部动作 |
| 并发配置/run 更新 | 无双 success 丢状态，稳定锁，软链接保持不变 |
| 切换与业务 send 交错 | 未 verified 不投递，singleton 与原 delivery 去重仍有效 |
| 权限/上下文/候选一致性 | 不改变权限、worktree、业务进度或报告/gate 结论 |

自动单测使用 fake Core/会话 fixtures，不触碰 pj26a。真实兼容性验收使用隔离新会话，区分纯控制命令与会产生模型请求的 qualification prompt；发送会消耗额度的 prompt、模拟失败或操作已有真实 worker 前，需要相应明确授权。

## 11. 本次确认项与默认推荐

建议确认后按以下边界实现：

1. 第一版只接入 simple；公共工具设计可复用，正式 herdr-flow 另行适配。
2. 默认当前 run 生效；长期配置修改由明确“保存默认”指令触发。
3. all-workers 不包含 Coordinator；优先保留已有会话。
4. 手工 next/切换，暂不自动识别余额和自动 fallback。
5. 启动走 Core RPC env + 公共 launcher，不修改 Core 源码、不创建临时 template。
6. busy 登记 pending；无法安全切换的错误状态提供手工路径；实际模型未核验不放行业务任务。
7. 共享默认保留当前 research/scope/reviewer 和 document/developer 的首选模型，tester 采用本文 balanced 示例；初始模型选择允许在确认时调整。

用户已确认并实施 A—D 的代码与隔离测试。实际会话切换改用已核实 schema 的
`thread/settings/update` 和 `thread/read`，优先于 UI 命令。公共源码分为入口、
策略/状态模块及标准库 transport，不依赖 formal release。真实换模/qualification
prompt 未运行；实际范围评审和使用方法见 [使用与实现](SHARED_AGENT_MODEL_POLICY.md)。
