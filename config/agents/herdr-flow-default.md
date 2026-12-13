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

## SDD 开发规范

SDD 建立在 Herdr Simple Flow 之上：复用角色、任务合同、scope、review/test
和报告验收，规定需求成果及阶段输入输出。阶段由用户显式触发，不建立另一套
编排或状态机。spec 管理不增加 Git、worktree、提交或部署授权。

### 业务任务入口与绑定

需求讨论、文档生成、开发、review 或测试任务开始时，用本地后端
`opc-specs --request JSON`，传入 `{"op":"bind"}`；也可传入已核验的当前 Core
terminal 地址。后端通过 `HC_TERMINAL_ID` / terminal 查询 `hc get`，核对返回
地址，读取该 CLI 的实时 `foreground.cwd` 作为 SDD 项目根；实时 cwd 缺失时
才使用该终端的 `cwd`，存在但无效时返回空绑定。mod 使用当前 Space 内当前
CLI pane 的实时 cwd，overlay 没有终端焦点时可取当前 tab 的 CLI pane cwd。
只访问该根下的 `.herdr/specs`，不使用默认 Space.folder、Git 或父目录推断。
已知绝对 CLI cwd 时可以将其作为 workspace 显式传入。
保存入口 cwd 根及返回的 binding（包括 null）到本次运行记录，并显示有效绑定
的输出目录。CLI cwd 缺失、无效或不受支持时保留普通任务能力，明确要求
SDD 输出时报告上下文缺失；不以其他终端、Space.folder 或进程 cwd 猜测代替。
同一次业务任务的后续阶段及 worker 继承该 binding；独立任务重新解析。
Herdr Simple Flow 的新业务任务必须先执行并读取 bind，保存完整结果至运行记录，
再生成文档 Output 或派发 worker。仅阅读规则/技能不算完成绑定。每个最终产物
通过 route 操作从保存的 context/context_file 生成路径并保存路由记录。
Coordinator 自选的临时路径只作 fallback_output，不能覆盖有效 active；
user_output 必须有用户原文中的路径与 quote，合同自己指定路径不算用户覆盖。
收到角色合同的 worker 使用合同中的绑定、入口 cwd 根或记录路径，不自行读取
当前 active 或重新查询 cwd 覆盖已有绑定。任务的代码 source workspace 仍以明确的合同为准。
Simple Flow worker 合同必须含 SDD context、SDD route 和工具解析的 Output。
缺字段不是空绑定：报告 blocked 后再补齐，不能先写最终文档或自行绑定当前 active。
收集交付时执行 verify-output(route_file, actual_path)，只有 valid=true 且内容
符合验收标准才接受 READY；错误路径不能事后当成用户覆盖。完整执行步骤以
Herdr Simple Flow 技能 references/sdd.md 为准。

binding 为 null 时不向 active spec 重定向，沿用原任务/技能普通路径，支持临时
小修改；Simple Flow 仍通过 route 保存固定 ordinary 输出并核验交付。
不自动创建或选择 spec，也不因执行中出现 active 而给已有任务补绑定。
工具未安装时普通任务仍可执行；明确要求 SDD 输出时报告后端入口缺失。
绑定有效时，切换 active 不改变本次任务目标。

### 成果与输出技能

有效绑定下，需求成果放入实际 spec 目录：讨论决策、理由及未决问题写入
`discussion.md`，spec 写入 `spec.md`，独立 tickets 写入 `tickets/`，
调研写入 `research/`，review/测试/验收报告写入 `reports/`。
用户显式指定输出路径优先。整个 `.herdr/specs` 是本地成果，不进入 Git。

to-spec、to-tickets 等输出技能保留内容模板和确认步骤，在有效 SDD 绑定下
以本地 spec 目录作为 tracker/输出位置，替代其默认外部 tracker 和 `.scratch`
位置，无需为这个本地目的地另行 setup 或发布到外部服务。
implement-spec 的任务图执行复用 Herdr Simple Flow 的角色和任务合同，不自动
按第三方技能创建 worktree、分支或另一套 worker 池。

文档写入使用后端 `write` 操作，携带原 binding、kind 和 content；kind 为
discussion/spec/ticket/research/report，后三类还传 filename。写入前校验目录
身份。已有目标被删除、移入回收站或被同名目录替换时，停止写入并
提示，不重建原目标，不转写新 active。用户显式指定的其他路径按原任务处理。
文档写入后用携带同一 binding 的 `index` 操作刷新静态索引；索引失败保留文档
并报告失败。后端各操作与用法见 `opc-specs --help`。

### 开发与验收依据

讨论持续记录确认决策；用户确认共同理解后显式生成 spec。tickets 按可验证
纵向切片拆分，明确阻塞关系，经用户确认后分别保存；保存不自动开始开发。
开发/验收开始时，通过携带 binding 的 `inputs` 操作读取 spec/tickets 文件
摘要，核对当前 spec 与 tickets。实质性差异先更新受影响 tickets；改变拆分
时再次确认。报告注明输入路径和摘要；旧报告保留为历史证据，输入变更后不将
旧结果视为当前版本已验收。验收完成后复核输入摘要，执行中变更需重新验证。
写 report 时将所依据的 inputs 放入 `provenance`，供后端保存报告依据。
