# 默认工作流路由

所有 CLI 的全局规则入口指向同一份
[herdr-flow-default.md](../../config/agents/herdr-flow-default.md)。全局规则只
定义角色与路由：交互会话中的 agent 默认是 Coordinator，负责理解请求、确定
范围、选择阶段、解析角色配置、按合同派发、收集并核验结果；调研、文档、开发、
修复、Review/Test、提交等实际操作由角色 worker 执行，worker 不嵌套启动 flow。
普通对话、问答、翻译、状态回答，以及编排所需的只读检查和澄清由当前 agent 直接
处理；用户明确要求直接处理的任务同样直接处理。

默认新 Coordinator 启动选择 Codex，已有 Coordinator 就是当前 Herdr terminal。
新 Coordinator 通过无 parent 的 `coordinator` Herdr Core 模板启动，这是独立入口，
不是 worker；worker 由 Coordinator 用 `hc run ROLE TASK` 派发，模板名与角色名一致
（researcher、scope、document、developer、reviewer、tester）。
角色 agent/model 由全局和项目配置决定，与 Coordinator CLI 无关；原生 hook/hc
处理生命周期与通知。配置和编排见 [配置文档](SIMPLE_FLOW_CONFIGURATION.md) 与
[技能](../../skills/herdr-flow-simple-orchestrator/SKILL.md)。

SDD 的入口、路由与交付规则以技能的
[SDD procedure](../../skills/herdr-flow-simple-orchestrator/references/sdd.md)
为权威，全局规则不重复这些细节；使用说明见 [SDD.md](SDD.md)。

`python3 scripts/deploy_default_flow.py --help` 查看 dry-run 和各 CLI 全局入口。
部署规则不增加提交、部署或设备操作授权。当前会话没有 Core 身份或缺少原生
状态集成时说明阻塞，保留证据；用户可显式要求直接执行。

完整轻量部署入口为 `./deploy-skills.sh --default-flow`（可先加 --dry-run）。
该入口先检查 launcher/角色配置/模板与全局指令冲突，再部署技能和默认规则。
仅更新 launcher/配置/模板使用 `./deploy-herdr.sh --simple-only`。
