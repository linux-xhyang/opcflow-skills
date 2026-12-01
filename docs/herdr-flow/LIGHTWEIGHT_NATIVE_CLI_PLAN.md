# Herdr Simple Flow：原生 hook + hc + 配置驱动 launcher

状态：用户已确认，当前 agent 实施；本次由当前 agent 直接规划，确认后仍由当前 agent 实现，不启动 herdr simple flow 或新的 worker。上一轮 6 个存活 worker 已关闭、核验 finished 并释放旧占位，报告与终端历史保留。

## 1. 已确定的边界

- Herdr 的原生 hook/内置集成与 hc 负责终端、状态、消息和父子关系。
- 薄配置解析和 launcher 只负责角色选择与原生 CLI argv。
- 用户通过全局或项目配置文件声明 agent 与 model；不提供运行中模型切换命令。
- 删除 set/next/apply 等模型控制、统一 fallback、自动额度切换、SDK/app-server、Host/socket、资格探测和多层事务协议。
- 没有 fallback 队列或模型策略状态机；额度不足时报告阻塞，用户修改配置后继续。
- 保留角色模板、已部署技能、scope 图、Review/Test、基本 singleton 和 busy/no-resend 约束。

## 2. 整体框架

```mermaid
flowchart LR
  GLOBAL["全局配置<br/>~/.config/opcflow/agents_role.toml"]
  PROJECT["项目覆盖<br/>WORKSPACE/.herdr/agents_role.toml"]
  CONFIG["配置解析<br/>scripts/agent_launcher.py"]
  LAUNCH["薄 launcher<br/>scripts/agent_launcher.py"]
  TEMPLATE["现有 dev/review/test 模板<br/>config/herdr-core/generic-templates/"]
  SKILL["Coordinator / 轻量技能<br/>skills/herdr-flow-simple-orchestrator/SKILL.md"]
  SINGLE["Core 层级、labels、唯一 name<br/>精简 singleton / parent helpers"]
  HC["Herdr Core / hc<br/>run · send · wait · read · interrupt · kill"]
  CLI["原生交互式 worker CLI"]
  HOOK["该 CLI 的 Herdr hook / 内置状态上报"]
  REPORT["Markdown 报告、代码 diff、Review/Test"]
  GLOBAL -->|"命令 profile、默认 agent/model"| CONFIG
  PROJECT -->|"角色 agent/model/skills 覆盖"| CONFIG
  CONFIG -->|"effective role 与 argv 数据"| LAUNCH
  TEMPLATE -->|"固定角色方向与 launch 入口"| LAUNCH
  LAUNCH -->|"execvp 原生 CLI"| CLI
  SKILL -->|"查询当前 parent/workspace/role"| SINGLE
  SINGLE -->|"复用 / 等待 / 新建决定"| SKILL
  SKILL -->|"角色任务与正常生命周期操作"| HC
  HC -->|"模板启动、投递、等待、接管"| CLI
  CLI -->|"生命周期事件"| HOOK
  HOOK -->|"OSC 7501：idle/working/done/blocked/error"| HC
  HC -->|"状态变化和子角色消息"| SKILL
  CLI -->|"写报告，并向明确 parent 发 hc send"| REPORT
  REPORT -->|"业务结果与范围核对"| SKILL
```

当前发起 agent 所在的 Herdr terminal 为 parent，不依赖它使用 TRAE、Claude 或其他 CLI。未接入 Herdr、无法确定当前 terminal 时直接报告具体缺失，不借用别的会话作为 parent。

本次只读核验依据为本机 hc --skill / run / send / wait 帮助。对应 CLI 必须有有效状态上报和交互式输入能力；安装正确 hook 即可承接编排，不再增加独立运行时。

## 3. 最小配置

保留全局与项目两层路径。建议新结构使用 schema_version = 3，避免把旧 runtime/fallback 配置静默解释成新配置。只保留 agent、model、skills 和机器级 CLI 参数。

全局示例见 `config/agents-role.example.toml`：Coordinator/Researcher/Scope 使用 Codex，Developer/Reviewer 使用 Claude Code，Document/Tester 使用 TRAE。默认省略 model，由原生 CLI 自身配置决定；用户可直接声明 model。项目覆盖示例见 `config/agents-role.project.example.toml`。

解析规则：项目角色 > 全局角色 > agent 默认值 / defaults.agent。agent 与 model 先后解析；项目换 agent 时不继承旧 agent 的全局角色 model，改用新 agent 默认 model，除非项目明确指定。skills 整体替换，空列表清空。

项目只定义角色选择，不能定义 command、model_args、bypass_args 或凭据。command/参数采用 argv 数组，执行用 execvp，不使用模型名拼接 shell 命令。支持 bypass 的 CLI 才追加已声明的 bypass_args；没有该能力的 profile 不伪装支持。各 CLI 的参数在实现时核验。

没有 run.all/run.role 可变模型状态、策略、primary/fallback、provider、control_mode 或资格记录。运行文件只保存任务与报告，不成为配置来源。

旧 schema 1/2 不静默转换，也不读取它的 fallback。实现阶段提供新示例和明确迁移说明；遇到旧格式显示路径与修改建议。已有用户配置先备份，不直接覆盖。

## 4. 配置变更何时生效

每次新任务/启动 worker 重新读取配置，不把配置永久冻结在 run 中。

- 配置和原启动参数一致：复用原 worker。
- worker working：等待当前任务，不打断或注入模型指令。
- agent/model/command/bypass 参数变化：处理完当前结果后，确认旧 worker 停止工作，关闭原实例并核验 finished，再按新配置启动同一角色。
- 新配置非法或 CLI 不存在：在关闭原实例之前报错，原实例与资料保留。
- 额度不足：报告错误与当前配置路径，等待用户修改；不自动选模型，不回写配置，不自动重发失败任务。

因此修改配置决定下一次任务使用的选择，不会热更已有 CLI。替换发生在安全任务边界，不存在统一模型切换 API、resume 状态机或 fallback 机制。若 CLI 重启不能保留原生会话，用已有报告和代码现状继续，明确说明会话已更新。

## 5. 原生编排与 singleton

复用 dev/review/test 模板正文。Research/Scope/Reviewer 使用 review 方向，Document/Developer 使用 dev，Tester 使用 test；逻辑角色通过 Core labels.role 区分。launcher 读取实际角色和 workspace label，避免 review 模板把 research 的配置误读成 reviewer。

读取项目配置使用明确的源代码 workspace，不能把 Research/Review 的临时报告目录当成项目根目录。

singleton 条件：parent terminal + canonical workspace + logical role；不按 model 或 business run 划分实例。不同 parent 在同一 workspace 各自拥有角色，写入须互不重叠或串行。

采用 Core labels 和由 parent/workspace/role 得到的稳定唯一 name。Core 本身阻止同名 live terminal 重复创建；名字冲突后重新查询并验证身份，不加后缀启动第二实例。标签至少包含 flow、role、workspace、agent、model 和启动配置摘要；model 表示请求的启动选择，不宣称实时强核验。

working 等待；idle/done 且前一结果已处理才复用；blocked/error 读取原因；finished 按需重建。首条完整任务放进 hc run --bg。检查 first_message.sent；投递超时读取 get/read，绝不盲目重发。

worker 的长结果写 Markdown，再 hc send 明确 parent 地址报告结论、路径或阻塞。Core 原生 blocked/error/exited 通知保留。不再要求 notify/collect CLI、原生 turn ID、admission sidecar 或不可变 completion records。

## 6. Workflow 与约束

按需求选择阶段，不强制每次完整流水线：调研、需求文档、scope-plan、开发、review/test、必要修复、按用户授权提交。

保留修改前计划框架图、修改后实际框架图、文件/模块/接口范围对比。Review/Test 由 Coordinator 阅读实际报告与 diff 判定；状态 done 只是生命周期事件，不等于代码通过。

角色默认保留；仅配置变更、用户清理或验证不可用时替换。默认不建 worktree，使用用户手工创建的 worktree。提交/部署/设备动作按独立授权。继续复用已部署 OPC/thirdparty skills；缺失技能报告，不自动安装。

## 7. 计划改动与旧方案清理清单

| 部分 | 处理 |
|---|---|
| scripts/agent_launcher.py | 纯 schema 3 配置解析与 show/resolve/launch 合并；移除旧 model/runtime policy 文件，删除旧兼容入口，正式部署直接软链接到 agent_launcher.py |
| scripts/agent_role_skills.py | 保留技能路径解析，去掉对旧 target/runtime 结构的依赖 |
| skill 的 SKILL.md、phase-prompts.md | 改为 hc 原生阶段编排和短任务说明 |
| skill 的 singleton / parent helpers | 改为 Core terminal、labels、唯一 name；去掉 native thread 与租约协议 |
| config/agents-role*.example.toml | 更新为 schema 3 和直接 agent/model 选择 |
| deploy-herdr.sh 的模型工具/generic-template 部分 | 对齐薄 launcher/新配置；保留 formal release、布局和其他部署能力 |
| docs 中配置、技能与默认规则 | 更新说明，删除旧强绑定和模型控制要求 |
| 对应测试 | 删除重型协议测试，保留配置、argv、角色解析、singleton/busy/no-resend、部署 symlink 相关必要回归 |

确认后移除：agent_runtime_claude/codex/control/host/registry/trae.py；agent_coordinator_identity.py、deploy_claude_coordinator_hook.py；agent_model_transport.py、agent_completion.py、agent_role_pool.py、agent_task_contract.py 中旧 simple 专用平台/协议及不再被使用的文件；skill 的自建 Coordinator enrollment hooks；对应测试、旧 schema 和过时 P1/P2/model-policy/completion 提案文档。

删除前确认引用归属，旧资料和本轮未提交代码备份到当前任务的私有证据目录，工作仓库不继续保留死代码作为实验分支。Herdr 官方状态 hook 与用户其他 hook 保留；若自建 enrollment hook 曾安装，仅撤销其已验证 owned 条目，不动其他设置。

不清理 formal src/herdr_flow、pyproject/package/provider/certification、其他仓库、Herdr Core/agent 实现。README.md、deploy-skills.sh、.archify、.claude、config/agents 和其他既有用户变更不批量覆盖；确需更新默认规则/部署引用时只改相关行，保留已有内容。原生 hook 安装方式按实际配置核验，不假定旧自建 enrollment hook 等于 Herdr 状态 hook。

## 8. 实施与验收

用户确认整体方案后，由当前 agent 直接执行：备份与依赖核对 → 精简配置/launcher → 收敛技能/helpers → 删除旧代码/测试/文档 → 更新部署引用 → 必要回归与最终框架图对比。

不启动新的角色 worker，不走 herdr simple flow，不运行专用 SKILL validator。重点验证配置优先级、换 agent 不继承旧 model、argv/权限参数、配置变化的安全边界、singleton、busy 等待和不重复投递。实际全局安装、模型请求、提交和部署按后续授权执行。

## 9. 本轮实施结果

用户已确认，当前 agent 已完成上述轻量实现与旧平台清理；没有启动新 worker。
69 项针对性回归通过，实际框架和路径对照见
[LIGHTWEIGHT_NATIVE_CLI_IMPLEMENTATION.md](LIGHTWEIGHT_NATIVE_CLI_IMPLEMENTATION.md)。
全局安装、真实模型请求和 Git 提交未执行。

此前 t5p、t5j、t5h、t59、t5m、t5g 已全部核验 finished，角色占位正式释放。
t3d 和不属于本轮的终端保留。终端历史、旧报告及删除前源码备份位于私有证据目录。
