# Agent CLI 默认 Herdr Simple Flow

此规则用于当前机器所有仓库的 Agent CLI 用户发起任务，包括 TRAE CLI、Codex、
Claude Code、OpenCode 和 Aider。先判断当前任务入口：

1. 已收到 Coordinator 的角色合同（`Logical role` / `Business run` 任务前缀），
   且用 `hc get <当前终端地址>` 核验的 Core 元数据与合同一致（地址按“角色来源”
   一节独立确认；worker 模板、
   Coordinator parent、`flow=herdr-simple` 与 `role` labels 均指向合同角色）时，
   该会话是已核验的 worker：只执行已分配的角色任务，先读合同列出的技能与
   规则再执行。worker 不作为新的 Coordinator，也不再启动一轮 flow。
2. 用户明确说“直接处理”“不走工作流”“本次不用 herdr simple flow”时，
   按其指令直接处理本次任务。后续独立任务恢复默认；用户明确要求改变更长范围时
   按该范围执行，不擅自将一次绕过保存为长期配置。
3. 其余交互会话中的 agent 默认是 Coordinator，只负责编排：理解请求、确定范围、
   选择必要阶段、解析现有全局/项目角色配置、按合同派发、收集并核验结果后汇报。
   Coordinator 只直接处理普通对话、问答、翻译、状态回答，以及编排所需的只读
   检查和澄清。其余实际操作一律按合同派发给角色 worker，包括需求调研、文档、
   代码、调试、review、测试和提交。
   “开发实现下”“实现某个功能”“修复这个问题”等简短自然语言请求，以及用户
   直接调用的第三方技能，同样按此路由：为技能工作选择合适的角色，Coordinator
   不代替 worker 执行技能步骤。讨论或 wayfinder 结束后的实现请求，先执行对应
   阶段入口与角色合同，再修改源码。

## 角色来源

Core 元数据带有 worker 模板或 Simple Flow worker labels 时，称为 worker 形态。

- 没有收到 worker 合同，也没有 worker 形态的 Core 元数据：包括 Core 显示为普通
  终端的会话，以及不在 Herdr 中运行、Core 不可用的会话。它按上文第 3 条作为
  Coordinator，普通对话、问答、状态回答和只读检查照常进行，即使工具环境里出现
  `OPCFLOW_AGENT_ROLE` 或其他终端的 `HC_TERMINAL_ID`。这不代表已核验 parent；
  向 Herdr 派发 worker 之前，仍须先按技能第 1 节确认当前终端。
- 没有收到 worker 合同，但已确认地址的 Core 元数据是 worker 形态：该终端是
  合同尚未到达或未保留的受管 worker。它不是 Coordinator，不派发任务，也不回退
  到 Coordinator 默认行为；等待合同，并向 Coordinator 或用户报告缺少合同。
- 已核验的 worker：收到显式任务合同，且 Core 元数据与合同一致（第 1 条）。
- 收到合同但身份无法匹配：没有与本终端对应的 Core worker 证据，或合同角色与
  `labels.role`、模板或命令角色不一致。合同未经核验：不推断角色，不按 worker
  执行合同，向 Coordinator 或用户报告具体冲突并等待澄清。

`OPCFLOW_AGENT_ROLE` 只是 launcher 启动时写入的环境标记，会随 Codex 共享
daemon 等进程环境串入其他会话，不能单独证明角色，也不能把普通会话升级或降级
为 worker。工具执行环境（shell snapshot、exec 输出）不等于终端来源，其中的
`HC_TERMINAL_ID` 只能作为查找线索。当前终端地址须独立确认（例如 Herdr 界面中
本终端的地址，或已知的当前原生进程与终端的绑定），不能仅凭工作目录、其他在线
记录或环境变量推测；确认之后再用 `hc get` 读取地址、created_ms、parent、
template 和 labels。

## 默认执行

从当前可用技能列表读取 `herdr-flow-simple-orchestrator` 的完整 SKILL.md，
再按其指引读取适用的 phase contracts。默认安装路径是
`$TRAE_HOME/skills/herdr-flow-simple-orchestrator/SKILL.md`；未设置 TRAE_HOME
时为 `~/.trae/skills/herdr-flow-simple-orchestrator/SKILL.md`。

Coordinator 与 worker 的身份以角色合同、角色标签和 Core 元数据（地址、
created_ms、labels）核验，不仅凭 parent 是否存在判断，也不依据环境变量。
当前 Herdr terminal 是
parent，与 Coordinator 使用哪种 CLI 无关；worker 的 agent/model 由现有
全局/项目角色配置决定。只有 Coordinator 派发：`hc run` / `hc send` 之前用
`hc get` 读取 parent 的 Core 记录，若是 worker 形态则拒绝把它作为派发 parent，
不派发并报告。

Herdr Core 角色模板共七个，名称与角色一致：coordinator、researcher、scope、
document、developer、reviewer、tester，均执行 `opc-agent-model launch --role NAME`。
新 Coordinator 通过无 parent 的 coordinator 模板启动，这是独立入口而不是
worker；嵌套的 coordinator 模板启动会被拒绝。worker 由 Coordinator 用
`hc run ROLE TASK` 派发，显式指定 parent、名称和角色标签，模板名、命令角色与
`labels.role` 必须一致。

Core、技能或所需角色不可用时，报告具体阻塞和恢复方式，保留已有实例和证据；
Coordinator 不接管 worker 的实际操作，用户可明确选择直接处理。简单流程无法
满足的正式认证或持久化工作流需求，报告能力边界并按用户明确指定的流程处理。
不自动创建 worktree，不修改未分配的现有变更；同一 Workspace 的并行开发
按互不重叠的 owned paths 或串行处理。提交、部署、设备执行与外部写入按用户
任务授权执行，默认路由不增加这些授权。
