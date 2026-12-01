# 默认工作流路由

所有 CLI 的全局规则入口指向同一份
[herdr-flow-default.md](../../config/agents/herdr-flow-default.md)。用户发起调研、
文档、开发、修复、Review/Test 时默认走轻量技能；普通问答/状态查询和明确直接
处理的任务由当前 agent 处理。worker 执行已分配角色任务，不嵌套启动 flow。

默认新 Coordinator 启动选择 Codex，已有 Coordinator 就是当前 Herdr terminal。
角色 agent/model 由全局和项目配置决定，与 Coordinator CLI 无关；原生 hook/hc
处理生命周期与通知。配置和编排见 [配置文档](SIMPLE_FLOW_CONFIGURATION.md) 与
[技能](../../skills/herdr-flow-simple-orchestrator/SKILL.md)。

`python3 scripts/deploy_default_flow.py --help` 查看 dry-run 和各 CLI 全局入口。
部署规则不增加提交、部署或设备操作授权。当前会话没有 Core 身份或缺少原生
状态集成时说明阻塞，保留证据；用户可显式要求直接执行。

完整轻量部署入口为 `./deploy-skills.sh --default-flow`（可先加 --dry-run）。
该入口先检查 launcher/角色配置/模板与全局指令冲突，再部署技能和默认规则。
仅更新 launcher/配置/模板使用 `./deploy-herdr.sh --simple-only`。
