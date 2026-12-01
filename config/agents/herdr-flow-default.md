# Agent CLI 默认 Herdr Simple Flow

此规则用于当前机器所有仓库的 Agent CLI 用户发起任务，包括 TRAE CLI、Codex、
Claude Code、OpenCode 和 Aider。先判断当前任务入口：

1. 已收到 Coordinator 的角色合同、`Logical role` / `Business run` 任务前缀，
   或以 `OPCFLOW_AGENT_ROLE` 标明身份的 worker，只执行已分配角色任务。
   worker 不作为新的 Coordinator，也不再启动一轮 flow。
2. 用户明确说“直接处理”“不走工作流”“本次不用 herdr simple flow”时，
   按其指令直接处理本次任务。后续独立任务恢复默认；用户明确要求改变更长范围时
   按该范围执行，不擅自将一次绕过保存为长期配置。
3. 普通问答、翻译、状态查询、读取日志/文件以汇报现状、单条明确操作直接处理。
   如果检查后用户要求继续实质性分析、修复或开发，该部分进入下面的默认流程。
4. 用户发起需求调研、需求文档、开发、bug 分析/修复、代码 review 或测试任务时，
   默认使用 `herdr-flow-simple-orchestrator`，无需等待用户显式输入技能名。

## 默认执行

从当前可用技能列表读取 `herdr-flow-simple-orchestrator` 的完整 SKILL.md，
再按其指引读取适用的 phase contracts。默认安装路径是
`$TRAE_HOME/skills/herdr-flow-simple-orchestrator/SKILL.md`；未设置 TRAE_HOME
时为 `~/.trae/skills/herdr-flow-simple-orchestrator/SKILL.md`。

当前发起 agent 为 Coordinator。按请求选择必要阶段，开头简要说明选用的流程；
不把每个任务都扩展为完整开发流程。用户指定的专题技能用于适用阶段，项目约束
与任务授权仍须遵守。简单流程无法满足的正式认证或持久化工作流需求，应报告
能力边界并按用户已明确指定的流程处理。

进行中任务从 Core labels、终端状态和报告恢复，追加任务复用原角色。
使用原生 `hc run/send/wait/get/read` 编排；`opc-agent-model` 只解析配置并启动 CLI。
按技能执行 singleton、busy 等待、报告验收和未知投递保护，完成后保留角色。

不自动创建 worktree，不修改未分配的现有变更；同一 Workspace 的并行开发
按互不重叠的 owned paths 或串行处理，需要文件隔离时使用用户已创建的 worktree。
提交、部署、设备执行与外部写入按用户任务授权执行，默认路由不增加这些授权。

当前 Herdr terminal 为 parent，与 Coordinator 使用哪种 CLI 无关。默认启动
Coordinator 的 agent 为 Codex；现有会话保持原 CLI。worker 按全局/项目角色配置
选择 agent/model，并使用该 CLI 的 Herdr 原生 hook 或内置状态集成。

技能、hc、opc-agent-model 不可用，CLI 缺少执行编排命令的工具能力，
或当前会话不在 Herdr 中而无法核验
Coordinator 身份时，报告具体阻塞和恢复方式；保留已有实例和证据。
用户可明确选择直接处理，不以新建实例或静默绕过流程掩盖阻塞。
