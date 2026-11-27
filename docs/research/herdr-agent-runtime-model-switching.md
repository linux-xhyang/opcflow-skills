# Herdr agent runtime 与模型切换能力研究

核验日期：2026-11-27。范围：TRAE CLI、Codex CLI、Claude Code 的启动选模、原生会话控制、身份、状态回读、权限、工具和模型目录。区分本机 help/生成协议已证明、官方最新文档已说明与仍待运行验证。

调研由 research 后台 agent 完成，主线程整理落盘。研究过程仅读取帮助、官方资料和本机生成协议，没有启动或连接 agent app-server，没有发送 Prompt、换模或修改登录/配置。

## 结论与建议

逻辑角色配置应拆为 role → agent runtime → model provider → model，而不是把 Claude/Codex/TRAE 当作模型名称。三个工具分别提供 agent 进程、工具调用、权限和原生会话；TRAE/Codex 协议分别表达 model/modelProvider；Claude Agent SDK 运行 Claude Code binary，模型与认证/环境选择分别管理。[T1][T2][C1][C2][A1][A2]

建议 MVP 支持每个角色指定 runtime/model，保存确切原生 session ID，同 runtime 在请求边界换模，跨 runtime 以业务产物交接；不承诺原生 transcript 跨产品迁移、busy 即时换模或跨 provider 热切换。[T2][C2][A3]

区分 requested_model、effective_configured_model、observed_response_model；成功 ACK 不能一律变成模型已验证。这里是结合下面事实提出的应用层证据规则，并非三个产品已有统一语义。[T2][C2][A1]

## 本机版本与证据边界

| Runtime | Executable | 本机版本 | 来源 |
|---|---|---|---|
| TRAE CLI | /Users/bytedance/.local/bin/traecli | 0.217.0-alpha.8，internal | [T1] |
| Codex CLI | /opt/homebrew/bin/codex | codex-cli 0.146.1 | [C1] |
| Claude Code | /opt/homebrew/bin/claude | 2.1.223 | [A0] |

无会话生成协议：

```bash
traecli app-server generate-ts --experimental --out /tmp/herdr-trae-protocol
codex app-server generate-ts --experimental --out /tmp/herdr-codex-protocol
```

命令成功，证明 binary 暴露的协议结构/字段注释，不证明服务器控制请求成功、认证或模型余额可用。相关命令标注 experimental。[T2][C2]

官方资料可能高于本机版本：Claude 的 updateSettings() 文档要求 SDK/CLI 0.3.257/2.1.257 及以后，不能视为本机 2.1.223 的能力。Codex 官方当前 model/list 文档有 provider 参数，本机生成 ModelListParams 没有该参数。[A1][C2][C3]

## 启动选模与原生会话

| 能力 | TRAE CLI | Codex CLI | Claude Code |
|---|---|---|---|
| 启动模型 | `traecli -m MODEL`、`exec -m MODEL` [T1] | `codex -m MODEL`、`exec -m MODEL` [C1] | `claude --model MODEL`、`-p --model MODEL` [A0] |
| 结构化创建 | thread/start 接受模型配置 [T2] | thread/start 接受 model/modelProvider [C2] | SDK options 接受 model；运行 Claude Code [A1][A2] |
| 精确恢复 | resume SESSION_ID、thread/resume threadId [T1][T2] | exec resume SESSION_ID、thread/resume threadId [C1][C2] | --resume SESSION_ID、SDK resume；--continue 找当前目录最近会话 [A0][A3] |
| 恢复选模 | resume -m MODEL；协议 resume 的 model/provider [T1][T2] | exec resume -m MODEL；协议 resume 的 model/provider [C1][C2] | --model/ANTHROPIC_MODEL 可作用于 resumed session [A4] |
| fork | CLI fork、thread/fork [T1][T2] | thread/fork 创建新 ID [C3] | --fork-session 配合 resume/continue；SDK fork 新 ID [A0][A3] |
| 不持久化 | exec --ephemeral [T1] | exec resume --ephemeral [C1] | --no-session-persistence 仅 print；无法 resume [A0] |

应用层应保存确切 ID，避免以 --last/--continue/模糊名称承担角色身份；各产品 resume 仅适用于其原生会话，不是跨工具历史导入协议。[T1][C1][A0][A3]

## 运行中换模接口

**TRAE 本机 thread/settings/update**：model、modelProvider、modelBackendVariant、effort 等为 subsequent turns override；response.threadSettings 注释为 core durably applied 后的 effective settings，并兼容旧服务器空响应；thread/settings/updated 也携带 ThreadSettings。[T2]

**Codex 本机 thread/settings/update**：有 model/effort，作用于 subsequent turns，没有 modelProvider；response 是空对象。thread/settings/updated 含有效 model/modelProvider/权限/cwd。provider 在 start/resume 存在，不等于已运行线程可用同字段切换。[C2]

代表性本机类型差异：

```text
TRAE ThreadSettingsUpdateResponse: threadSettings?: ThreadSettings | null
Codex ThreadSettingsUpdateResponse: Record<string, never>
TRAE Thread: model?: string | null
Codex Thread: 没有 model 字段
```

以上来自各自生成绑定，而非统一 API 假设。[T2][C2]

**Claude SDK**：官方 TypeScript Query.setModel(model?): Promise<void>、Python ClaudeSDKClient.set_model() 要求 streaming input mode；Python 官方实现发送 subtype=set_model 的 control request 并等待控制响应，不是键盘输入 `/model`。[A1][A2][A5]

Claude 无参数/default 重置回到 Claude Code 默认模型，不一定回到启动 options.model。模型不支持 auto mode 时，换模可能将 permission mode 改为 default。适配器要显示并验证此类变化，不能承诺换模绝不影响其他设置。[A1][A2]

Claude 官方 `/model` 可能涉及 picker 和持久化用户设置；`--model` 为会话覆盖。自动化建议 SDK 控制，不能将互动 UI 当稳定协议。[A4]

没有证明 OSC7501 能控制模型。某个产品有 app-server API，也不能推导它能附着另一个任意已启动的 TUI session。[T2][C2]

## Busy、打断与生效边界

| Runtime | 已证明事实 | 实施建议 |
|---|---|---|
| TRAE | thread settings 为后续请求；另有 experimental turn/settings/update，字段有限，child/frozen initial consumers 不变 [T2] | MVP 等请求边界；运行 turn 换模单独验证 |
| Codex | turn/start.model 作用于本轮及后续；turn/steer 不可 override model/cwd/sandbox/outputSchema；本机未找到 TurnSettingsUpdateParams [C2][C3] | 不把换模当 steer；busy pending |
| Claude | SDK interrupt；文档给出 interrupt_receipt_v1（2.1.205 起）和 interrupt_cancel_queued_v1（2.1.219 起）；SDK interrupt 本身不发 cancel_queued [A1] | 按实际 capabilities 检查；换模与中断分开 |

TRAE/Codex turn/interrupt 参数是 threadId/turnId；Codex 响应空对象，随后 turn completion 才报告 interrupted。中断 ACK 不是停止完成事实。[T2][C2][C3]

Claude streaming setter 的存在不等于当前 HTTP 请求会被取消、替换成新模型，实际请求边界仍需授权 probe。[A1][A2]

## 状态与模型证据

| Runtime | 配置回读 | 生命周期 | 执行模型观察 |
|---|---|---|---|
| TRAE | update response、settings-updated、loaded Thread.model；unloaded 时可能只是 persisted model [T2] | notLoaded/idle/systemError/active；等待权限/用户输入 flags，turn/item 事件 [T2] | rerouted/fallback 事件，不推定每请求都有实际模型证明 [T2] |
| Codex | settings-updated；resume response 有 model/provider；thread/read 无 model [C2] | status 和 turn/item events，持续读取 transport [C2][C3] | model/rerouted 含 fromModel/toModel/reason；未证明通用执行模型读回 [C2] |
| Claude | init system message 有 model/cwd/tools/MCP/permissionMode；setModel 返回 void；未证明持续 settings-changed/readback 等价接口 [A1] | stream-json/SDK result/task events；SDKStatusMessage.status 是 compacting/null，不是通用 idle/busy [A0][A1] | Python AssistantMessage.model、TS assistant BetaMessage 的 model；result.modelUsage 累计多模型用量，不能当主会话当前模型 [A1][A5] |

两个本机协议 model/verification 的 ModelVerification 枚举都只有 trustedAccessForCyber，它不是模型身份校验。[T2][C2]

建议分别保存控制请求被接受、配置被确认、执行响应被观察三层证据；缺少读回保留 unknown，不自动生成额外核验 Prompt。这是应用策略，不是产品已经提供的统一证明级别。

## 权限、工具、Workspace 与认证

TRAE/Codex 提供 --cd/--add-dir、sandbox 与审批参数，但 presets/enum 不同；TRAE permission-mode 为 default/bypass_permissions/auto，不能直接传给 Codex。[T1][C1]

Claude 本机 permission-mode 为 acceptEdits/auto/bypassPermissions/manual/dontAsk/plan；--add-dir 允许 tool access。Claude plan/dontAsk 不等于 Codex read-only OS sandbox，额外允许目录也不等于相同 OS 隔离语义。[A0][C1]

role adapter 应投影读写根、报告目录、工具集合、审批策略及 native profile，保持既有授权；不能满足则声明不兼容，不能自动追加 bypass。此建议由上述不等价配置事实导出。[T1][C1][A0]

TRAE/Codex exec --json 提供 JSONL，output-schema 限制最终响应，output-last-message 可落最后文本。Claude print 支持 text/json/stream-json、json-schema 和 partial messages。结构化最终响应不等于完整运行状态，需保留 events/result/error。[T1][C1][A0]

工具与认证必须按 runtime 核验，不假设父 TRAE 的 MCP/plugin/login 自动继承：

- TRAE 有 MCP/plugin/connector，exec --ignore-user-config 仍使用 saved login。[T1]
- Codex --ignore-user-config 仍使用 CODEX_HOME 中 auth；创建/resume 返回相关配置/权限事实。[C1][C2]
- Claude 有 mcp-config/strict-mcp-config/tools/allowed-disallowed/settings sources/plugin-dir；--bare 跳过 keychain/OAuth 和自动发现，需要独立 API key/helper 或第三方 provider credentials。[A0]
- Claude SDK 有独立配置加载选择，不能推定与 interactive CLI 默认上下文、MCP/skills/插件完全一致。[A1][A2][A5]

本次没有查询真实账号、API key 或 MCP 连接。安装存在只证明 executable 可发现。

## 模型目录与 fallback

TRAE models --json 和 model/list 存在；本机 ModelListParams 有 cursor/limit/includeHidden/forceRefresh，Model 有 id/model/configName/harness/reasoning/business metadata。模型标识不应从 UI 展示名猜测。[T1][T2]

Codex 本机 model/list 有 cursor/limit/includeHidden；返回模型及 reasoning/input modalities/tiers。官方最新版的 provider-scoped catalog 参数高于本机字段，必须版本 gating。[C2][C3]

Claude SDK 有 supportedModels(): Promise<ModelInfo[]>，允许 alias/完整名称。官方文档说明错误名称可能首次请求才报错、限制可能替换启动模型；因此 CLI 接受字符串或 catalog 显示模型都不能证明账号可推理或有余额。[A0][A1][A4]

Claude 本机 fallback-model 仅 print，按逗号候选顺序尝试，primary overload/unavailable 时回退；每个 user turn 开始再试 primary。TRAE 本机有 fallback attempt/skipped/failed/committed/exhausted 等事件；Codex 有 rerouted，未证明与 TRAE 等价的任意备用链配置。[A0][T2][C2]

模型目录和备用链按 runtime/provider 管理，实际 route/fallback 保留 requested/effective/observed，不静默继续显示原模型名称。此为基于上述机制的策略建议。[T2][C2][A0][A4]

## ACP 可作为未来适配层，但不能假定三个工具已实现

TRAE 本机有 acp serve/--acp 的 stdio 入口；仅此不证明它返回哪些 ACP model controls。[T1]

ACP 官方定义 configOptions（可有 category=model）、session/set_config_option(sessionId/configId/value)，返回完整配置和 effective currentValue。[P1]

未来 ACP adapter 先发现实际 agent 返回的配置，再决定能否换模。协议有方法不等于 TRAE 实现或 Codex/Claude native CLI 都支持。本次未启动 ACP 握手。[P1][T1]

## 待后续授权的 probes

以下是待执行实验，不是已证明能力：

1. 隔离创建每个 runtime 的受限会话，核验 start 模型、session ID、有效权限和工具配置。
2. 空闲换模，捕获响应/通知/readback，确认不增加 Prompt 时的证据等级。
3. 受控业务请求观察响应模型；测试 alias、fallback、无效模型与缺认证。
4. busy 提交后续换模，确认不隐式 steer/中断/丢 queued inputs。
5. 单独验证 interrupt 完成回执；Claude 检查 actual capabilities。
6. restart/resume/cwd 与配置恢复，证明同一 native identity 和权限。
7. provider 更换独立测试；不与模型更换混为同一能力。
8. 如选 ACP，验证 initialize/session 配置发现与 set_config_option currentValue。

## 来源

**[T1] TRAE 本机 first-party CLI。** 2026-11-27 核对 command -v、--version、--help、exec/resume/app-server/generate-ts/models/acp/acp serve help。版本 0.217.0-alpha.8 internal。

**[T2] TRAE 本机生成绑定。** `/tmp/herdr-trae-protocol/ClientRequest.ts`、`ServerNotification.ts` 及 v2 下 ThreadSettingsUpdateParams/Response、ThreadSettingsUpdatedNotification、ThreadSettings、Thread、ThreadResumeParams/Response、TurnStartParams、TurnSettingsUpdateParams、TurnInterruptParams、ThreadStatus、ThreadActiveFlag、ModelListParams、Model、ModelVerification、ModelFallbackEvent、FallbackCommittedEvent。

**[C1] Codex 本机 first-party CLI。** command -v、--version、--help、exec resume、app-server、generate-ts help。版本 0.146.1。

**[C2] Codex 本机生成绑定。** `/tmp/herdr-codex-protocol/ClientRequest.ts`、`ServerNotification.ts` 及 v2 下 ThreadSettingsUpdateParams/Response、ThreadSettingsUpdatedNotification、ThreadSettings、Thread、ThreadStartParams、ThreadResumeParams/Response、TurnStartParams、TurnSteerParams、TurnInterruptParams、ThreadStatus、ThreadActiveFlag、ModelListParams、Model、ModelVerification、ModelReroutedNotification。

**[C3] OpenAI 官方资料。** [Codex App Server](https://developers.openai.com/codex/app-server/)、[openai/codex app-server README](https://github.com/openai/codex/blob/main/codex-rs/app-server/README.md)，2026-11-27 读取；在线与本机版本不同时以本机 schema gating。

**[A0] Claude 本机 first-party CLI。** command -v、--version、--help、agents help，版本 2.1.223。

**[A1] Anthropic 官方 TypeScript SDK reference。** [TypeScript reference](https://platform.claude.com/docs/en/agent-sdk/typescript)，核对 Query、system/status/assistant/result、interrupt receipt、supportedModels 和版本要求，2026-11-27。

**[A2] Anthropic 官方 SDK configuration。** [Configure your agent](https://code.claude.com/docs/en/agent-sdk/configuration)，核对 options、streaming setters、配置来源、permission changes，2026-11-27。

**[A3] Anthropic 官方 SDK sessions。** [Sessions](https://code.claude.com/docs/en/agent-sdk/sessions)，核对 session_id、continue/resume/fork、持久化与跨 host，2026-11-27。

**[A4] Anthropic 官方模型配置。** [Model configuration](https://code.claude.com/docs/en/model-config)，核对 model/alias/resume/限制，2026-11-27；不推定页面提及的后续版本已在本机生效。

**[A5] Anthropic 官方 Python SDK source。** [client.py](https://github.com/anthropics/claude-agent-sdk-python/blob/main/src/claude_agent_sdk/client.py)、[query.py](https://github.com/anthropics/claude-agent-sdk-python/blob/main/src/claude_agent_sdk/_internal/query.py)、[types.py](https://github.com/anthropics/claude-agent-sdk-python/blob/main/src/claude_agent_sdk/types.py)，核对 set_model/interrupt control request 与模型类型，2026-11-27。

**[P1] ACP 官方协议。** [Session Config Options](https://agentclientprotocol.com/protocol/session-config-options)，核对 model/currentValue/session/set_config_option。标准定义不替代具体 runtime 验证。

生成绑定和下载资料在 /tmp，属于临时证据。后续授权验证阶段应保存版本化 schema/help 快照；本文保留本机版本与关键类型差异，便于按原命令复核。
