# 轻量原生 CLI 编排：实现与范围核对

用户已确认方案；本轮由当前 agent 直接实现，没有启动新 worker。

实现基线 HEAD：`4cbac11b8b01488436515af4dfefc7610a22d9ef`（仓库此前已有未提交修改）。
范围依据：[LIGHTWEIGHT_NATIVE_CLI_PLAN.md](LIGHTWEIGHT_NATIVE_CLI_PLAN.md)，
当前方案 SHA-256：`0199a804ff2e40acc4fb728dbcab7b614b9f3888fc5c5bd8d8514eccc84572f9`。
原实现候选指纹（脚本整理前）：`sha256:ae36b107274bf6fa0536983b0d21add34c33a8672e7bb385955f3adaa05cfe4b`（本报告为生成证据，排除自身以避免循环哈希）。
以下路径对照基于实现前私有快照，不把此前用户变更归为本轮修改。

## 实际框架

```mermaid
flowchart LR
  GLOBAL["全局角色配置<br/>agents_role.toml"]
  PROJECT["源项目覆盖<br/>.herdr/agents_role.toml"]
  CONFIG["纯解析<br/>scripts/agent_launcher.py"]
  LAUNCH["show / resolve / launch<br/>scripts/agent_launcher.py"]
  TEMPLATE["现有 dev/review/test<br/>config/herdr-core/generic-templates"]
  SKILL["Coordinator / 轻量流程<br/>skills/herdr-flow-simple-orchestrator"]
  SINGLE["Core 身份与 singleton<br/>skill/scripts"]
  HC["原生 hc / Herdr Core"]
  CLI["Codex / Claude Code / TRAE / 自定义 CLI"]
  HOOK["Herdr 原生状态 hook / 内置集成"]
  REPORT["Markdown 报告 / diff / Review / Test"]
  SKILLS["已部署技能路径<br/>scripts/agent_role_skills.py"]
  DEPLOY["软链接部署<br/>deploy-herdr.sh"]
  TESTS["配置 / argv / singleton / 部署回归<br/>tests"]
  REMOVED["已删除 SDK / Host / RPC / model control<br/>租约 / task contract / managed completion"]
  GLOBAL -->|"机器命令与默认选择"| CONFIG
  PROJECT -->|"角色 agent / model / skills"| CONFIG
  CONFIG -->|"effective role / argv / launch_digest"| LAUNCH
  TEMPLATE -->|"固定入口"| LAUNCH
  LAUNCH -->|"execvp"| CLI
  SKILL -->|"parent / workspace / role"| SINGLE
  SINGLE -->|"create / wait / collect / reuse / replace"| SKILL
  SKILL -->|"run / send / wait / get / read"| HC
  HC -->|"启动与输入"| CLI
  CLI -->|"生命周期"| HOOK
  HOOK -->|"OSC 7501 状态"| HC
  CLI -->|"报告与 hc send 明确 parent"| REPORT
  REPORT -->|"业务验收与范围图核对"| SKILL
  CONFIG -->|"选定 skills"| SKILLS
  SKILLS -->|"可读 SKILL.md 路径"| SKILL
  DEPLOY -->|"launcher / 配置 / 模板软链接"| LAUNCH
  TESTS -->|"隔离回归"| CONFIG
  TESTS -->|"假 CLI 与 Core fixtures"| LAUNCH
  TESTS -->|"只读状态决定"| SINGLE
  classDef removed fill:#f1f5f9,stroke:#475569,stroke-dasharray:5 5
  class REMOVED removed
```

原图中 CONFIG/LAUNCH/SKILL/SINGLE/HC/CLI/HOOK/REPORT 节点与职责保持一致。
SKILLS/DEPLOY/TESTS 是方案第 7 节已列出的技能、部署和回归边界的展开；
REMOVED 是明确获授权的旧平台清理。依赖由实际 import、execvp、Core helper
与 deploy-herdr.sh 入口核验；正式 src/herdr_flow 和 pyproject 未改动。

## 默认分工与配置

| 角色 | 原生 CLI |
|---|---|
| Coordinator / Researcher / Scope | Codex |
| Developer / Reviewer | Claude Code |
| Document / Tester | TRAE |

默认不指定模型，沿用原生 CLI 自身配置。支持 bypass 的示例 profile 均声明了
相应参数。项目只覆盖角色 agent/model/skills；换 agent 不继承旧角色 model。
每个新任务重读配置，working 等待；完成并处理结果后才复用或替换。

本轮删除 34 个备份文件。相关 Python 实现行数从 13873 降至 575；
不再提供模型切换、fallback、SDK/app-server、后台 Host、租约或 notify/collect API。

## 原实施路径对照（脚本整理前）

| 路径 | 模块 | 本轮变化 | 范围结论 |
|---|---|---|---|
| `README.md` | DOCS | changed | aligned |
| `config/agent-model-policy.toml` | REMOVED | removed | aligned |
| `config/agents-role.example.toml` | CONFIG | changed | aligned |
| `config/agents-role.project.example.toml` | CONFIG | changed | aligned |
| `config/agents/herdr-flow-default.md` | DOCS | changed | aligned |
| `deploy-herdr.sh` | DEPLOY | changed | aligned |
| `docs/herdr-flow/CLAUDE_COORDINATOR_COMPATIBILITY_PROPOSAL.md` | REMOVED | removed | aligned |
| `docs/herdr-flow/CLAUDE_COORDINATOR_IDENTITY.md` | REMOVED | removed | aligned |
| `docs/herdr-flow/DEFAULT_WORKFLOW_ROUTING.md` | DOCS | changed | aligned |
| `docs/herdr-flow/LIGHTWEIGHT_NATIVE_CLI_PLAN.md` | DOCS | changed | aligned |
| `docs/herdr-flow/SHARED_AGENT_MODEL_POLICY.md` | REMOVED | removed | aligned |
| `docs/herdr-flow/SHARED_AGENT_MODEL_POLICY_PROPOSAL.md` | REMOVED | removed | aligned |
| `docs/herdr-flow/SHARED_AGENT_RUNTIME_POLICY_PROPOSAL.md` | REMOVED | removed | aligned |
| `docs/herdr-flow/SIMPLE_FLOW_CONFIGURATION.md` | DOCS | changed | aligned |
| `docs/herdr-flow/SIMPLE_FLOW_SKILLS_AND_TASKS.md` | DOCS | changed | aligned |
| `docs/herdr-flow/WORKER_COMPLETION_PROTOCOL.md` | REMOVED | removed | aligned |
| `docs/herdr-flow/schemas/claude-coordinator-owner-v1.schema.json` | REMOVED | removed | aligned |
| `scripts/agent-model-policy.py` | LAUNCH | changed | aligned |
| `scripts/agent_completion.py` | REMOVED | removed | aligned |
| `scripts/agent_coordinator_identity.py` | REMOVED | removed | aligned |
| `scripts/agent_model_policy.py` | LAUNCH | changed | aligned |
| `scripts/agent_model_transport.py` | REMOVED | removed | aligned |
| `scripts/agent_role_pool.py` | REMOVED | removed | aligned |
| `scripts/agent_role_skills.py` | SKILLS | changed | aligned |
| `scripts/agent_runtime_claude.py` | REMOVED | removed | aligned |
| `scripts/agent_runtime_codex.py` | REMOVED | removed | aligned |
| `scripts/agent_runtime_control.py` | REMOVED | removed | aligned |
| `scripts/agent_runtime_host.py` | REMOVED | removed | aligned |
| `scripts/agent_runtime_policy.py` | CONFIG | changed | aligned |
| `scripts/agent_runtime_registry.py` | REMOVED | removed | aligned |
| `scripts/agent_runtime_trae.py` | REMOVED | removed | aligned |
| `scripts/agent_task_contract.py` | REMOVED | removed | aligned |
| `scripts/deploy_claude_coordinator_hook.py` | REMOVED | removed | aligned |
| `skills/herdr-flow-simple-orchestrator/SKILL.md` | SKILL | changed | aligned |
| `skills/herdr-flow-simple-orchestrator/hooks/claude-session-end.py` | REMOVED | removed | aligned |
| `skills/herdr-flow-simple-orchestrator/hooks/claude-session-start.py` | REMOVED | removed | aligned |
| `skills/herdr-flow-simple-orchestrator/hooks/hooks.example.json` | REMOVED | removed | aligned |
| `skills/herdr-flow-simple-orchestrator/references/phase-prompts.md` | SKILL | changed | aligned |
| `skills/herdr-flow-simple-orchestrator/scripts/check-worker-singleton.py` | SINGLE | changed | aligned |
| `skills/herdr-flow-simple-orchestrator/scripts/resolve-current-parent.py` | SINGLE | changed | aligned |
| `tests/test_agent_completion.py` | TESTS | removed | aligned |
| `tests/test_agent_coordinator_identity.py` | TESTS | removed | aligned |
| `tests/test_agent_model_policy.py` | TESTS | changed | aligned |
| `tests/test_agent_model_transport.py` | TESTS | removed | aligned |
| `tests/test_agent_role_pool.py` | TESTS | removed | aligned |
| `tests/test_agent_role_skills.py` | TESTS | changed | aligned |
| `tests/test_agent_runtime_claude.py` | TESTS | removed | aligned |
| `tests/test_agent_runtime_codex.py` | TESTS | removed | aligned |
| `tests/test_agent_runtime_control.py` | TESTS | removed | aligned |
| `tests/test_agent_runtime_host.py` | TESTS | removed | aligned |
| `tests/test_agent_runtime_policy.py` | TESTS | changed | aligned |
| `tests/test_agent_runtime_registry.py` | TESTS | removed | aligned |
| `tests/test_agent_task_contract.py` | TESTS | removed | aligned |
| `tests/test_claude_coordinator_hook_deployment.py` | TESTS | removed | aligned |
| `tests/test_deploy_script.py` | TESTS | changed | aligned |
| `tests/test_resolve_current_parent.py` | TESTS | changed | aligned |
| `tests/test_simple_orchestrator_workers.py` | TESTS | changed | aligned |
| `docs/herdr-flow/LIGHTWEIGHT_NATIVE_CLI_IMPLEMENTATION.md` | DOCS | new | aligned（本报告） |

结论：aligned。没有新增方案范围之外的执行层或依赖。
README 的本轮修改仅涉及工作流段落；deploy-skills.sh、.archify、.claude、
config/agents 中无关变更保留。保留现有模板正文和 scope-diagrams 契约。

## 验证

- 配置、launcher、技能路径、singleton、parent：52 项通过。
- 隔离部署与全局默认规则部署：17 项通过；临时目录内验证，未全局部署。
- execvp 集成使用本地假 CLI，验证 argv 及 worker 角色环境变量，未请求模型。
- 真实 Core 只读：已核验当前 t3d；researcher singleton 返回 create，未实际创建。
- Codex/Claude/TRAE 启动 dry-run 通过，可执行文件和 bypass argv 已核验。
- git diff --check 与部署 shell 语法检查通过。

工具环境中旧 HC_TERMINAL_ID=t5 已失效，launcher 拒绝启动；显式核验 t3d 后
预览通过。此行为保留为防误路由边界，不通过扫描其他会话猜测 parent。

## 使用与尚未执行事项

[配置与部署说明](SIMPLE_FLOW_CONFIGURATION.md) 和
[技能入口](../../skills/herdr-flow-simple-orchestrator/SKILL.md) 为使用依据。
原生 hook 必须由对应 CLI/Herdr 集成提供；新 CLI profile 需具备原生交互输入
与状态上报。此轮未执行真实多 agent 任务、全局安装、hook 修改或 git 提交。
默认 model 省略时，CLI 自身配置变化不在 launch_digest 中；需要明确下一任务
切换模型时，在角色配置声明 model。

旧源码、删除清单与实现前哈希保留在本轮私有 lightweight-native 证据目录。
旧 worker 清理与历史保留沿用已完成的 cleanup.json/registry-release.json 证据。

## 后续脚本整理

按用户要求将配置解析与原生启动逻辑合并到 `scripts/agent_launcher.py`。
删除 `scripts/agent_model_policy.py`、`scripts/agent_runtime_policy.py` 和旧字节码缓存。
`agent-model-policy.py` 改为兼容软链接，保护现有 opc-agent-model 链接；
新部署直接链接 agent_launcher.py。必要导入、部署与测试引用同步更新。
技能路径解析和默认规则部署两个独立职责保留；没有新增编排层。

## 后续部署与技能入口对齐

`deploy-skills.sh --default-flow` 现在连同轻量 launcher/配置/模板一起部署，
在技能和默认规则写入前完成 runtime/routing 预检查。
`deploy-herdr.sh --simple-only` 为轻量组件入口，--models-only 兼容保留。
新部署直接使用 agent_launcher.py，并清理已验证属于本仓库的失效旧配置链接；
其他旧配置须迁移，不覆盖。技能新增 deployment.md，区分部署校验与真实任务验收，
并说明 stale HC_TERMINAL_ID 的显式当前 parent 核验。

## 兼容入口退役

用户明确确认只去掉旧 launcher 兼容链接，技能与正式部署继续使用软链接。
本机已核验的 opc-agent-model 链接已直接迁移至 agent_launcher.py，随后删除
仓库 scripts/agent-model-policy.py。三个部署迁移检查通过，未执行完整部署或模型请求。
