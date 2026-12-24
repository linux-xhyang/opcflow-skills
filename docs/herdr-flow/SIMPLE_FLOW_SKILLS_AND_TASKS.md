# 技能与短任务

角色的 skills 来自 [角色配置](SIMPLE_FLOW_CONFIGURATION.md)，项目列表整体覆盖
全局列表。Coordinator 用 `scripts/agent_role_skills.py resolve --role-json FILE`
解析 `opc-agent-model resolve` 的输出；从当前 CLI 的 skills 根目录与共享
`~/.agents/skills` 查找，支持软链接。显式 `--root` 可提供已信任的第三方部署根。
按指定名字读取，不扫描仓库、不安装依赖；缺失或坏链接报告阻塞。

解析结果仅证明 SKILL.md 在磁盘可读。Coordinator 将适用路径加入短任务，worker
读取后执行；不假定 CLI 自动加载或具备未声明能力。

任务格式唯一来源：[phase-prompts.md](../../skills/herdr-flow-simple-orchestrator/references/phase-prompts.md)。
包含角色、parent、源 workspace、范围、输入、报告、允许命令、验收条件和技能
路径。完成/阻塞使用明确 parent 的原生 hc send，长内容写报告。

生命周期、复用和工作流唯一来源：[SKILL.md](../../skills/herdr-flow-simple-orchestrator/SKILL.md)。

worker 由 Coordinator 用 `hc run ROLE TASK` 派发，`ROLE` 是与角色同名的 Herdr Core
模板（researcher、scope、document、developer、reviewer、tester），并带有显式 parent
与角色 labels。coordinator 模板是无 parent 的 Coordinator 入口，不作为 worker 派发。
不再编译 task contract、存储模型快照或调用 managed notify/collect。
