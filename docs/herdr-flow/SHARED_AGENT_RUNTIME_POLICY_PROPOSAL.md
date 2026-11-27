# 不同角色使用不同 Agent 工具及对应模型切换：规划方案

- 状态：调研后的待确认方案，尚未实现本次 runtime 扩展。
- 日期：2026-11-27。
- 首个接入方：`herdr-flow-simple-orchestrator`；保留 `opc-agent-model` 公共入口。
- 调研依据：[Agent runtime/model switching 调研](../research/herdr-agent-runtime-model-switching.md)。
- 当前基础：[共享模型策略使用与实现](SHARED_AGENT_MODEL_POLICY.md)。

## 1. 目标与推荐决策

一份共享策略选择完整的运行目标，不同逻辑角色可使用不同 Agent 工具及模型。Coordinator、任务范围、角色权限、candidate fingerprint、Review/Test Gate 与 singleton 不随工具变化。

推荐分两类操作：

1. 同一 runtime、控制模式、provider 与权限绑定内换模型：适配器支持时原会话切换；busy 等待；不增加业务 attempt。
2. runtime、控制模式或不兼容的 provider/profile 变化：显式交接；旧实例确认结束和环境收尾后，才启动新实例。原生上下文不能宣称跨工具无损迁移。

默认保持 TRAE；Codex/Claude 按能力验证启用，不因为 executable 存在或 CLI 支持 `--model` 就认定已适配。跨工具 fallback 默认为手工且需要明确交接授权，不因 credit 错误自动销毁原 agent。

本方案涉及 TRAE CLI、Codex CLI、Claude Code。对于自动化控制，区分 native TUI 与由 Host 管理的 app-server/SDK session：官方协议中有接口，不代表它能附着任意已启动的 TUI。

## 2. 当前实现需要拆开的边界

当前策略 schema 只认识 model/strategy，备用链是模型字符串；Service 的模型核验固定要求 provider=trae；launcher 固定 exec traex；模型目录和控制连接也固定调用 TRAE。来源：

- [策略与 resolve](../../scripts/agent_model_policy.py)，59–110 行。
- [线程读取与 provider 校验](../../scripts/agent_model_policy.py)，298–308 行。
- [启动模型与 template/env](../../scripts/agent_model_policy.py)，398–438 行。
- [launcher](../../scripts/agent_model_policy.py)，562–579 行。
- [TRAE Backend](../../scripts/agent_model_transport.py)，177–241 行。

singleton 对 idle 的判断没有 runtime-specific 证据，而 done 只允许 TRAE app/foreground。需要让 runtime adapter 提供 readiness，保留 live-role 唯一性判定。来源：[singleton helper](../../skills/herdr-flow-simple-orchestrator/scripts/check-worker-singleton.py)，101–112 行。

正式 herdr-flow 的 provider/权限/certification 合同单独管理；其 Tester 和 simple Tester 的执行权限也不同。此次不复用其角色权限来覆盖 simple，不直接改正式 `providers.yaml` 或 bug templates。来源：[ROLE_PROVIDER_POLICY](ROLE_PROVIDER_POLICY.md)。

## 3. 概念与配置

| 概念 | 示例 | 谁负责 |
|---|---|---|
| role | developer、reviewer、tester | Workflow/skill 的职责与权限 |
| runtime | traex、codex、claude-code | 执行的 Agent 工具 |
| control_mode | native、managed-app-server、managed-sdk | 如何控制该工具的同一个 session |
| provider | trae、openai、anthropic 或已适配的 native provider ID | 模型接口和认证范围 |
| model | runtime/provider 中可用的具体模型或可解析 alias | 模型目录/适配器 |
| target | 上述运行组合的命名引用 | 共享策略 |
| strategy | primary target + 有序 fallback targets | 共享策略 |

沿用 `config/agent-model-policy.toml` 和部署软链接，升级为 schema v2。下面仅为结构示例，不启用任何 runtime；Codex/Claude 模型值需按该工具/账号目录填写。

```toml
schema_version = 2

[defaults]
strategy = "development"
fallback_mode = "manual"
cross_runtime = "explicit_handoff"

[runtimes.traex]
adapter = "traex"
executable = "traex"

[runtimes.codex]
adapter = "codex"
executable = "codex"

[runtimes.claude-code]
adapter = "claude-code"
executable = "claude"

[targets.trae-dev]
runtime = "traex"
control_mode = "native"
provider = "trae"
model = "GPT-5.6-Sol"

[targets.trae-review]
runtime = "traex"
control_mode = "native"
provider = "trae"
model = "GPT-6.2-Sol"

[targets.trae-test]
runtime = "traex"
control_mode = "native"
provider = "trae"
model = "GLM-5.4"

[targets.codex-dev]
runtime = "codex"
control_mode = "managed-app-server"
provider = "openai"
model = "MODEL_FROM_CODEX_CATALOG"

[targets.claude-review]
runtime = "claude-code"
control_mode = "managed-sdk"
provider = "anthropic"
model = "MODEL_FROM_CLAUDE_CONFIGURATION"

[strategies.development]
primary = "trae-dev"
fallback = ["codex-dev"]

[strategies.review]
primary = "trae-review"
fallback = ["claude-review"]

[roles.developer]
strategy = "development"

[roles.reviewer]
strategy = "review"

[roles.research]
strategy = "review"

[roles.scope]
strategy = "review"

[roles.document]
strategy = "development"

[roles.tester]
target = "trae-test"
```

角色的权限意图来自 frozen stage contract，独立于 target。选择开发 target 给 reviewer，仍不能获得开发权限。适配器将报告目录、只读源仓、owned paths、approved commands、禁止子 agent 等约束投影到对应工具；不能精确满足时返回 capability/permission mismatch。

默认通过 PATH 解析 executable。确有不同安装路径或 native profile 时，可加机器本地 binding，内容仅为非秘密路径和 profile 引用；策略不保存 token，不把 TRAE 登录复制给 Codex/Claude，不接受自由 shell 命令拼接。

希望混用时可明确选择 developer→codex-dev、reviewer→claude-review、tester→trae-test；只有相应 runtime/mode/role 的能力和权限已验证，才启用该选择。控制模式也是 target 的组成部分，Codex managed session 和 Codex native TUI 不能互当 binding。

覆盖优先级仍为：run 具体角色 > run 全部 worker > 快照角色默认 > 快照全局默认。完整 target 原子替换；只换 runtime 时不继承不兼容的旧 model/provider。单独 `--model` 仅修改当前 target 内的模型，必须通过该 runtime/provider 校验。

## 4. 官方能力如何影响适配

以下事实来自本次调研，原始来源与本机 schema/version 证据见 research 文档；它们不是已通过本项目 live 验收的声明。

| 工具/模式 | 模型控制和核验 | 设计决定 |
|---|---|---|
| TRAE native + 本机 daemon | 当前实现使用 thread/settings/update；返回有效设置，并可 thread/read 模型 | 优先保留现有适配器；先解决/验证当前机器 daemon initialize 不稳定问题 |
| Codex managed app-server | 本机协议提供 thread/settings/update；返回空对象；thread/settings/updated 含有效设置；thread/read 无模型字段 | Host 先监听设置事件，再更新并关联同一 thread；不能复制 TRAE 的 readback 代码 |
| Codex native TUI | 有启动选模和原生会话操作；外部 app-server 接口能否控制该 TUI 需另外证明 | 不用新启动的 app-server 冒充原 TUI session；未证明时仅手工会话操作 |
| Claude managed SDK | 官方 SDK 提供 streaming setModel/set_model 和控制回执；启动/响应可有模型证据 | adapter 声明证据等级；不能把 Promise/control ACK 当成完整模型读回 |
| Claude native TUI | 启动/原生 model/session 命令由 CLI 提供 | 未证明可靠自动核验时，明确 manual/action_required，不强行输入对话框 |

本表原始证据对应 research 的 [T2]/[C2]/[A0–A5]。官方文档、对应 CLI 版本与生成 schema 的差异已保存在调研文件，不以在线最新版字段替代本机协议。

Codex 当前 update 参数有 model、没有 modelProvider；provider 可在 start/resume 指定。Codex turn/steer 不能改 model；第一版不替忙碌请求热换模，统一 pending 到请求边界。

Claude SDK 能力与本机 CLI/SDK 版本必须匹配。SDK 同名功能不能推导当前 native TUI 具备同样控制接口。协议名含 model/verification 也不能直接作为模型身份核验：本机生成的相应通知与 trusted access 分类有关。

本机已核验版本为 TRAE 0.217.0-alpha.8 internal、Codex 0.146.1、Claude CLI 2.1.223；SDK 管理的 Claude 可能使用 SDK 附带的另一 CLI。doctor 必须报告实际 SDK/CLI 配对，而非只报告 PATH 上的 claude 版本。当前本机不能推定支持官方资料中的 SDK updateSettings 新版本接口。

## 5. Runtime Adapter 与 Host

```mermaid
flowchart TB
    USER[Coordinator 用户指令] --> POLICY[共享 v2 策略解析器]
    POLICY --> PLAN[操作分类与预检]
    PLAN --> MANAGER[Runtime Controller]
    MANAGER --> STATE[模型/实例/交接状态与审计]
    MANAGER --> CORE[Herdr Core：terminal/parent/labels]
    MANAGER --> TRAE[TRAE native adapter]
    MANAGER --> HOST[Managed Runtime Host]
    HOST --> CODEX[Codex app-server adapter]
    HOST --> CLAUDE[Claude SDK adapter]
    TRAE --> EVIDENCE[身份/模型/状态证据]
    CODEX --> EVIDENCE
    CLAUDE --> EVIDENCE
    EVIDENCE --> MANAGER
    ROLE[现有 role contract 与权限意图] --> MANAGER
```

建议接口：

| 方法 | 返回内容 |
|---|---|
| inspect_installation | executable 真实路径、版本、安装/依赖/认证可用性；只读 |
| capabilities | 按 runtime/control_mode/version 的能力与证据等级 |
| resolve_model / validate_target | provider 兼容、alias/canonical ID、可用性和明确限制 |
| build_launch_spec | argv 数组、白名单 env、native profile、身份策略 |
| identify_session / observe | 可证明的 session ID、ready/busy/blocked、在途操作 |
| change_model / verify_selection | 原 session 控制结果与模型证据 |
| deliver_task / collect_result | 带独立任务 ID 的投递和结果；禁止未知结果盲重发 |
| stop / resume_spec | 本 runtime 可证明的终止/恢复方式 |
| prepare_handoff | 只收集可移交业务证据，不导出凭据或隐藏内部推理 |

Core transport 从当前 TRAE Backend 拆出，保留通用 terminal/parent/labels 职责。现有公共命令和 generic templates 的职责正文继续复用，launcher 根据 target dispatch，而非再次建立按工具复制的一套 role templates。

Managed Host 的必要性：app-server 的 stdio/SDK session 由创建者持有；第二个工具进程不能通过另一个 stdio 连接冒充原 session。Host 持有 native 连接、会话和任务 ID，并提供本机私有控制入口。终端显示该角色的进度/结果与权限提示；业务任务和控制请求分开处理。

Host 仅根据可信 native lifecycle 事件报告 OSC7501 readiness，带 runtime/session/事件序号。不得根据普通聊天中的“完成了”、CLI 启动成功或 timeout 自动伪造 idle/done。native TUI 路线只有在同会话控制与 Core readiness 都被验证时才启用自动化。

Claude SDK 的 status 消息是 compacting/null 等状态，不是完整 busy/idle 枚举。Host 要按任务投递、result、permission 和 tool lifecycle 维护自己的状态机，不能将 SDK status 名称直接映射为 Herdr ready。

工具运行方式会影响终端体验：managed Codex/Claude 的可视化是 Host 进度界面，不应承诺原生 TUI 的全部菜单、快捷键和交互。希望保留 native TUI 的角色可使用 native 模式，其不支持的自动控制必须明确显示。

readonly role 还要考虑报告输出：不能用完全 read-only 的 native sandbox 又要求 agent 自己写 Markdown。若该 runtime 无法表达“只读源仓、仅报告目录可写”，优先由 Host 从结构化最终结果写入冻结的报告路径，标注 host-materialized；如果也缺少可靠结果输出，就不启用该 role profile。Host 不接受模型返回的任意文件路径。

ACP 可作为将来的另一 control-mode adapter：只有 agent 实际返回 model configOptions 并通过 set_config_option/currentValue 验证，才声明支持。标准定义不等于三个原生 CLI 均已支持；MVP 不依赖未经核验的第三方 ACP wrapper。

## 6. 模型证据等级与 Gate

统一状态区分四类事实，而不是都写 verified：

1. requested：用户/策略请求的目标。
2. control_acknowledged：native API 接受控制请求。
3. config_verified：同一 session 的配置读回、设置事件或可信初始化信息符合目标。
4. execution_observed：实际响应中的模型身份/用量证据；它不是配置快照。

TRAE 可使用 update + thread/read；Codex managed 使用同一 thread 的 settings-updated 事件。捕获事件必须早于更新，避免丢失通知；并记录事件关联与 operation generation，普通成功 ACK 不足以替代它。

Claude 的换模 ACK-only 不能悄悄达到当前 TRAE 的 config_verified Gate。推荐第一版默认要求 config_verified；若当前 SDK 没有足够的换模读回证据，返回 applied_unverified。可选的受限 qualification 请求或明确允许 ACK-only 的兼容 profile 应单独确认，随后记录响应模型证据；不为“核验”自动消费额外 Prompt。

别名与完整模型 ID 分开记录。无法将 alias 解析为生效 ID 时明确显示 requested alias 与证据不足；不能因为文本不相等就判错误，也不能因此假装一致。执行 reroute/fallback 的模型身份只能按实际响应证据归因。

Claude 官方说明某些模型不支持 auto permission mode，切换时可能回到 default。每次应用要比较角色权限意图与实际 permissionMode/tools/MCP/config sources；发现变化时报告 permission_changed 并重新评估，不自动恢复 bypass/auto。restore 使用 run 快照解析出的具体目标，不能用 SDK 的空模型/default reset 冒充快照恢复。

## 7. 原会话模型切换

plan → doctor/target validation → verify ownership/session → pending 或控制操作 → adapter 级核验 → 开放后续业务任务。

原地切换不改变 terminal、instance generation、业务 attempt 或 candidate fingerprint。busy 默认等待；取消当前请求必须来自明确用户指令。permission/auth 问题单独处理，不能把换模型命令输入其对话框。

不具备 inplace_model_change 的 adapter 返回 unsupported/manual_required；不因这个结果自动重启 agent。provider/profile/control_mode 改变且无验证过的原地重配置能力时，分类为 handoff_required。

一个 model operation 的 timeout/未知回执保留 reservation，先检查实际设置/事件。目标已生效时补核验，不重复控制；仍不确定时保持 blocked。即使 native 换模会自动重试失败模型请求，Coordinator 也不能再额外重发整个业务阶段。

## 8. 跨工具交接状态机

```mermaid
stateDiagram-v2
    [*] --> planned
    planned --> waiting_boundary: 旧实例 busy
    planned --> collecting: 旧实例可收集
    waiting_boundary --> collecting: 当前工作和必要环境收尾完成
    collecting --> handoff_frozen: 报告/候选/在途结果已核对
    handoff_frozen --> retiring: 有明确换工具授权
    retiring --> old_finished: 原 terminal 与受管执行已确认结束
    old_finished --> admitting: 新 runtime 预检通过并启动
    admitting --> ready: 新实例身份/模型/权限/交接确认符合要求
    ready --> [*]
    retiring --> recovery_required: 终止结果未知
    admitting --> recovery_required: 启动/登记/模型结果未知
```

流程要求：

1. 在停止旧 agent 前完成新 runtime 的安装、版本、模型、认证和权限预检，发现不可用就保留旧实例。
2. 冻结 handoff.md/json，包含 request、role、owned paths、scope plan/digest、candidate fingerprint、业务 attempt、已完成命令/结果、报告、未完成目标、外部状态收尾及交接原因。
3. 凭据、完整进程环境、隐藏推理、未经用户授权的其他会话历史不进入 handoff。跨工具只传递明确业务证据，不能声称原生会话无损转移。
4. 同一 `flow + run + role` 建立 durable reservation；整个 handoff 未完成时禁止其他 launch/reuse。
5. 按已有授权完成必要测试/设备状态恢复，停止旧 owned worker。terminal finished 不能单独证明所有后台命令/设备状态已收尾；未知命令结果继续阻断交接。
6. 旧实例确认 finished 后才启动新实例，绝不有两个 live role worker。新实例第一阶段是受限 admission/交接确认，不直接重发开发/测试任务。
7. 新工具的身份、模型证据、权限投影和 handoff digest 符合要求后，才下发完整的下一业务任务。从确认过的进度继续，不重复已成功的 source/device 操作。

新实例 admission 需要启动屏障：Host 持有业务任务，在确认前禁止业务副作用。当前 Core 模板“启动即发送完整业务首任务”的路径不能直接用于这种两阶段 handoff；此次必须明确改造，不能仅在原 hc run 后补 record 就声称满足。

预检排除已知安装/权限/配置问题，但不能保证余额或第一次模型请求一定成功。坚持单 live role worker 时，交接必然允许一个无 live worker 的间隔；不能先启动新 role agent 来查询 SDK 模型目录/试请求、再关闭旧实例。SDK 目录若需要启动进程，doctor 必须将其标为 live 操作，而不是只读静态预检。

新启动失败后保持 parked/recovery_required，不自动拉起旧工具。回滚选择只是恢复目标策略；恢复旧 native session 是另一个经核验的操作，可能使用新的 Core terminal，不能伪造旧 process 仍存在。

## 9. 业务 attempt、实例与并发恢复

增加 instance generation（per role 递增），与业务 attempt 分开：模型控制不增加任何业务 attempt；新进程增加 instance generation；只有真正投递新业务任务才创建业务 attempt。交接确认属于 control/admission operation，不伪装成一次业务修复。

记录 runtime、control_mode、provider、requested/effective/executed model、native session ID、Core identity/address/created_ms、permission digest、capability/version proof、operation ID 与实例 lineage。

沿用 model-policy.json 作为控制 intent/reservation 的权威；workers.json 保存实例及业务执行引用。新增稳定的 run.control.lock 统一串行化 policy apply、launch、record、handoff；外部调用前先提交 intent，回执后推进阶段，不持锁跨长时间 busy wait。

两份 JSON 不宣称具有跨文件原子性。共同 operation ID、handoff phase 和 gate reservation 必须覆盖中断窗口。恢复按事实核对旧/新 terminal 及 native session，不靠哪个文件“最后写入”猜测。不自动清理 reservation、反复创建实例或将先前丢失记录回填为成功。

未知的新启动回执要按 operation label 查找由本操作创建的 terminal，核对 Core incarnation 与 session 证明；reservation 保持，不能简单再次 hc run。

## 10. 公共使用接口（拟议）

```bash
# 只读查看每个工具是否可用，以及哪些能力尚未验证
opc-agent-model doctor --runtime codex
opc-agent-model show --run-dir <run-dir>

# 完整目标选择：未启动角色未来使用它，已运行角色显示操作分类
opc-agent-model set --run-dir <run-dir> --role developer \
  --target codex-dev --dry-run
opc-agent-model set --run-dir <run-dir> --role developer --target codex-dev

# 同一 runtime 的模型切换，或返回 handoff_required/manual_required
opc-agent-model apply --run-dir <run-dir> --role developer

# 跨 runtime 先准备可审查的交接，再提交精确 plan
opc-agent-model handoff plan --run-dir <run-dir> --role developer
opc-agent-model handoff apply --run-dir <run-dir> \
  --operation <operation-id> --plan-digest <digest>

# 同 runtime 内保留原有快捷方式
opc-agent-model set --run-dir <run-dir> --role reviewer --model <compatible-model> --apply
opc-agent-model next --run-dir <run-dir> --role reviewer
```

自然语言“developer 改用 Codex 并继续”若指向已配置的明确 target，提供换工具授权；Coordinator 仍需准备/核对具体交接 plan，但不反复要求相同授权。“换一个备用模型”不自动授权跨 runtime；next 遇到跨工具候选返回 handoff_required。

不存在已配置的明确目标时，不猜 provider/model。完整元组也可提供 `--runtime/--provider/--model` 组合输入，但必须一起 resolve/validate；不能继承另一工具的模型名字和权限设置。

`--agent` 可作为 `--runtime` 的用户侧别名，内部统一记录 runtime。show 输出每个 role 的 runtime、mode、provider、requested/configured/observed model、证据等级、permission profile、native session 与 pending/handoff 状态，而不是只显示启动 argv。

## 11. v1 迁移与计划修改框架

保留公共命令、文件路径和软链接。v1 模型字符串规范化为 TRAE/native/provider=trae 的 target，原策略顺序不变；run 快照不因共享文件升级而改变，迁移是显式 dry-run/backup/reconcile 操作。

旧 workers 的历史 attempt 原样保存；缺少 native identity 或 generation 的旧记录标 legacy_unknown。只对当前可核验的 live 实例建立 binding，不制造历史 generation 或原地切换证明。

```mermaid
flowchart TB
    CFG[扩展共享策略 v2] --> POL[Policy/Target Resolver]
    CLI[现有 opc-agent-model 入口] --> CTRL[Runtime Controller]
    POL --> CTRL
    CTRL --> ADP[Runtime Adapter Registry]
    ADP --> TRAE[整理现有 TRAE Adapter]
    ADP --> CODEX[新增 Codex Adapter]
    ADP --> CLAUDE[新增 Claude SDK Adapter]
    CODEX --> HOST[Managed Host/Control/事件桥]
    CLAUDE --> HOST
    HOST --> REPORT[可选：冻结路径的报告 materializer]
    CTRL --> HAND[Handoff Manager/Reservation]
    HAND --> STORE[控制状态/实例/业务 attempt]
    SINGLE[修改 singleton 与 send Gate] --> STORE
    SINGLE --> ADP
    SKILL[修改 skill 与 phase contracts] --> CTRL
    TPL[保留角色模板，升级 dispatcher] --> ADP
    DEP[部署脚本/依赖检查] --> CLI
    TEST[离线回归/授权 live 兼容验收] --> ADP
```

| 模块 | 计划变化 |
|---|---|
| config/agent-model-policy.toml | v2 完整 target、runtime registry、策略链；兼容 v1 |
| scripts/agent_model_policy.py | 公共 CLI 保留，resolve/state/controller 分拆，去除强制 traex/trae 路由 |
| scripts/agent_model_transport.py | 分离 Core 通用 transport，迁移 TRAE-specific 方法 |
| 新 runtime adapters / managed host | Codex/Claude 官方接口、身份/事件/模型证据、权限投影 |
| Host 的 report materializer | 仅在只读 role 无法自行写报告时启用；写冻结报告路径，不改变业务源仓 |
| 新 handoff 模块 | packet、control intent、run lock、实例 lineage、失败恢复 |
| singleton helper | readiness 按 adapter，reservation 与模型/权限/实例 Gate |
| simple SKILL/phase-prompts | runtime 选择、原地换模/交接、受限 admission 和完成范围图 |
| generic dev/review/test templates | 保留职责正文，dispatcher 接收完整 target，不按工具复制模板 |
| deploy-herdr.sh/新工具依赖说明 | 仍用软链接，检查新依赖和冲突；不自动登录/重启服务 |
| tests/docs | source fixtures、事件丢失/并发/恢复测试、实际范围图与 planned/actual 比对 |

不改业务仓、不自动 worktree、不改 Core/Agent 源码、不改正式 bug templates/certification store。现有 ROLE_PROVIDER_POLICY 仅作为权限/角色分离的参考；正式 herdr-flow 后续接入需要其自己的资格与 release 流程。

## 12. 推荐实施顺序与验收

| 里程碑 | 完成条件 |
|---|---|
| M1：协议/配置与边界 | v2 resolver、v1 migration、doctor、能力/证据等级、controller 接口；离线测试通过 |
| M2：TRAE 回归与 Codex managed | 现有 TRAE 行为保留；Codex host 绑定其 own session、可信 settings 事件、role readiness、权限投影；原地换模及忙碌等待可验证 |
| M3：Claude SDK 与 mixed roles | SDK/CLI 版本配套；明确模型 ACK/readback 能力；role-specific runtime 混用；未达到要求时显式受限，不伪称 parity |
| M4：受控跨工具交接 | 旧 finished 后新 admission、instance/attempt 分离、恢复与 no-double-live；完成实际框架图 Review |
| M5：隔离 live qualification | 用户授权后对每个 runtime/mode/role profile 做真实启动、投递、换模、blocked/busy、结束与候选一致性验证；之后才启用自动化 |

最小测试矩阵：

| 场景 | 核心断言 |
|---|---|
| 不同角色不同 runtime/model | 相同 role contract 与独立完整 target；无跨 provider 继承 |
| 同 runtime 模型更新 | 同 terminal/session，业务 attempt 不变；证据等级准确 |
| Codex 空 ACK / settings 事件 | 不把空 ACK 或 thread/read 当模型证明；事件先监听并正确关联 |
| Claude ACK-only | 保持 applied_unverified 或按显式 profile 接受，不伪造 config_verified |
| 原 TUI 与另一个 app-server | 不串错 native session；无法证明控制关联就阻断 |
| busy/blocked/auth/quota | pending 或 action_required，不 force 输入，不自动换工具或重发业务 |
| 权限映射/报告写入 | readonly source 和报告输出都满足合同；不能满足则拒绝启用 |
| 跨工具 candidate/command 交接 | packet 与源状态一致，未知命令结果阻断，已成功操作不重复 |
| old stop unknown / new launch unknown | reservation 保持，无两个 live worker，无盲重启 |
| 新 admission 失败 | 业务任务未投递，失败可审计；外部副作用不能靠 kill 宣称回滚 |
| 配置/record/handoff 并发与崩溃 | 无双 success 丢状态，恢复按 operation 事实而非 last-writer |
| v1 migration/恢复旧 runtime | 快照/历史保留，legacy 不回填假证明，rollback 不假装恢复进程 |
| 原生上下文与工具体验 | 明确 managed/native 差异，handoff 仅转授权业务产物 |

本轮仅调研与规划。新的 SDK/依赖安装、live session、qualification Prompt、真实模型切换和现有 run 的交接均在确认实施及相应授权后执行。
