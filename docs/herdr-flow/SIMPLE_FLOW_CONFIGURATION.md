# Herdr Simple Flow 配置

只配置角色使用的原生 agent CLI、模型与技能。`opc-agent-model` 提供
`show`、`resolve`、`launch`；Herdr 原生 hook 和 `hc` 负责运行、状态与消息。

默认分工：Codex Coordinator/Researcher/Scope，Claude Code Developer/Reviewer，
TRAE Document/Tester。已有 Coordinator 继续使用当前 CLI；配置不会替换当前会话。
模型默认省略，沿用各 CLI 自身配置。无需填写占位模型名。

## 配置位置

- 全局：`${XDG_CONFIG_HOME:-~/.config}/opcflow/agents_role.toml`；
  `OPCFLOW_AGENTS_ROLE_CONFIG` 可指定机器配置路径。
- 项目：明确源 workspace 下的 `.herdr/agents_role.toml`。
- 没有全局文件时使用仓库 `config/agents-role.example.toml`；显式指定不存在的
  文件会报错。检测到旧 `agent-model-policy.toml` 而新文件不存在时要求迁移。

两个示例：[全局](../../config/agents-role.example.toml)、
[项目](../../config/agents-role.project.example.toml)。需要 Python 3.11+，或 Python
3.10 加 tomli。全局部署将示例软链接到配置路径；编辑该链接会编辑仓库源文件。
可自行保存独立配置文件，部署会校验并保留已有 schema 3 配置。

## Schema 3

全局允许 `schema_version = 3`、`defaults`、`agents`、`roles`。
`defaults.agent` 指定角色未配置时的 agent；`permission_mode` 默认
`bypass_permissions`，也可设 `default`。

`agents.ALIAS` 定义 `command`、`model`、`model_args`、`bypass_args`。
命令和参数均是 argv 数组；launcher 使用 execvp，不将模型字符串拼接到 shell。
模型名原样传给 CLI。没有声明 bypass_args 的工具使用自身权限默认值，不宣称
支持 bypass。内置示例为 Codex、Claude Code、TRAE 声明本机已核验的 bypass 参数。
用户可在机器配置中增加 Hermes 等 profile；需自行确认可执行命令和 Herdr 集成。

`roles.ROLE` 仅允许 `agent`、`model`、`skills`。项目仅允许 schema_version 和
roles，不能覆盖机器命令、权限参数或凭据；未知字段和旧 schema 均报错。
角色名：coordinator/researcher/scope/document/developer/reviewer/tester。

选择顺序：项目角色 > 全局角色 > agent 默认模型 / defaults.agent。
项目更换 agent 时，不继承旧 agent 的全局角色模型。同 agent 的部分覆盖保留
未覆盖项。`model = ""` 明确使用 CLI 原生默认模型。skills 整体替换，`[]` 清空。

```toml
schema_version = 3
[roles.developer]
agent = "claude"
model = "sonnet"
```

```bash
opc-agent-model show --workspace /abs/source
opc-agent-model resolve --role developer --workspace /abs/source --check-command
opc-agent-model launch --role coordinator --workspace /abs/source --dry-run
```

show/resolve 不启动 agent，不写配置；check-command 校验可执行文件。
launch --dry-run 只显示参数。真实 launch 使用 execvp。worker 启动时读取 Core
labels 的逻辑 role/workspace，核对 launch_digest 与 agent/model 标签后执行。
命令角色、`labels.role` 与已知的受管模板名称必须一致，否则拒绝启动；labels 不会
把命令改派给另一个角色。环境中的 HC_TERMINAL_ID 若已失效，会拒绝启动；可在核实
当前终端后使用 --terminal 指定当前地址，不自动猜测其他会话。

## 角色模板与 Coordinator 入口

Herdr Core 角色模板共七个，源在 `config/herdr-core/templates/`，文件名、
front-matter `name` 与角色名一致：coordinator、researcher、scope、document、
developer、reviewer、tester。每个模板执行 `opc-agent-model launch --role NAME`。

- coordinator 模板是 Coordinator 的独立入口，以无 parent 方式启动，使用 coordinator
  角色配置，不需要 worker labels，也不参与 worker 的 singleton 管理。嵌套的
  coordinator 模板启动会被拒绝，通过它启动的 worker 同样会被拒绝。
- 其余六个模板启动角色 worker，由 Coordinator 用 `hc run ROLE TASK` 派发并带上
  显式 parent 与 labels。通过这六个模板启动的终端必须具有 Coordinator parent 和
  Simple Flow worker labels，否则 launcher 拒绝启动，不会产生无人管理的 worker。
- 旧模板名 dev、review、test 只用于识别迁移前启动的终端，分别对应 developer、
  reviewer、tester。无法识别的自定义模板不做推断，也不会因此被拒绝。
- 直接运行 launcher（例如 `opc-agent-model launch --role coordinator`）的行为不变。

## Codex 会话隔离

Codex 默认可连接共享的后台 app-server daemon，该进程会保留首次启动它的终端
环境（`HC_TERMINAL_ID`、`OPCFLOW_AGENT_ROLE` 等），并带入之后连接它的其他会话的
shell snapshot 和工具进程。Herdr Simple Flow 管理的交互式 Codex 入口因此都带
`--no-daemon`，让每个会话使用自己的 app-server：

- 角色启动：全局示例的 `[agents.codex].command` 为
  `["codex", "--no-daemon", "--no-alt-screen"]`，模型和权限参数照常追加。
- Quick Commands 新会话：以 `codex` 为可执行文件名的交互式启动 argv（不带子命令，
  或带 `resume` / `fork`）在 `--` 前保留且只保留一个 `--no-daemon`。选项的值
  （如 `--model --no-daemon`、`--env saved`）、`--` 之后的参数和字面 prompt 原样
  保留。`codex agents` 也是交互式入口，但它的 `--no-daemon` 是子命令自己的参数，
  因此放在 `agents` 之后，同样只保留一个。`codex exec`、`codex review` 等非交互
  子命令不加入该参数，argv 与之前完全相同；其他 CLI 的 argv 不变。
  判断依据是已安装 Codex 的子命令列表：`models` 不在其中，`codex models` 是以
  `models` 为字面 prompt 的交互式会话，同样会加入该参数。
- Sessions 恢复与 fork：已有的 `--no-daemon` 行为不变。

模型发现只读取 `CODEX_HOME/models_cache.json`，不执行 Codex 命令；带
`--no-daemon` 的上述 command 仍可读取缓存。模型发现与 Quick Commands 的判断彼此
独立：command 中出现 `exec`、`models` 等未支持的上下文参数时，模型发现一律拒绝
读取缓存，只提供 Custom，无论该词在 Codex 中是子命令还是 prompt。

在普通 shell 直接输入 `codex` 不经过以上入口，仓库无法拦截。需要立即避开共享
daemon 时，直接运行 `codex --no-daemon`；恢复已有会话使用
`codex --no-daemon resume <id>`（参数放在 `resume` 前）或 Herdr Sessions。
本仓库不安装全局 alias/wrapper，也不重启、终止或替换已在运行的 daemon；已有
daemon 在其自然退出前仍保留旧环境。

全局配置若为独立保存的文件（不是指向仓库示例的软链接），部署会按设计保留它，
不会自动加入 `--no-daemon`；请手动把该参数加到 `[agents.codex].command`。

## 角色来源

- 没有收到 worker 合同，Core 元数据也不是 worker 形态（带 worker 模板或 Simple
  Flow worker labels 即为 worker 形态）的会话，包括不在 Herdr 中运行或 Core 不可用
  的会话，是普通交互会话，按 Coordinator 处理：普通对话、问答和状态回答照常进行。
  这不代表已核验 parent；向 Herdr 派发 worker 之前，必须先确认当前终端。
- 没有收到 worker 合同，但已确认地址的 Core 元数据是 worker 形态：该终端是合同
  尚未到达的受管 worker，不作为 Coordinator，不派发任务，等待合同并报告。
- 收到 Coordinator 的显式任务合同，且 `hc get` 返回的 Core 元数据与合同一致
  （worker 模板、Coordinator parent、`flow=herdr-simple` 与 `role` labels）时，才是
  已核验的 worker。
- 收到合同，但没有与本终端对应的 Core worker 证据，或合同角色与 `labels.role`、
  模板不一致时，不推断角色，不按 worker 执行合同，报告冲突并等待澄清。

launcher 在启动时写入环境变量 `OPCFLOW_AGENT_ROLE`，但该变量不是角色权威：
它不参与 launcher 的角色校验，也可能经共享进程出现在其他会话的工具环境里。
不要仅凭它判定角色。

工具环境里的 `HC_TERMINAL_ID` 同样只是查找线索：不带 `--terminal` 运行
`scripts/resolve-current-parent.py` 或 `hc get` 时，查到的是这个继承来的 ID，
它可能来自共享 daemon 或另一个终端，即使对应记录在线也不能证明是当前会话。
当前终端地址须独立确认（例如 Herdr 界面中本终端的地址，或已知的当前原生进程
与终端的绑定），再用 `--terminal` 解析并核对地址和 created_ms；不能仅凭工作
目录、其他在线记录或环境变量推测。无法确认时不向未核验的 parent 派发。

只有 Coordinator 派发。`hc run` / `hc send` 之前用 `hc get` 读取 parent 的 Core
记录；parent 若是 worker 形态，拒绝派发并报告。singleton 检查脚本只确认 parent
在线，不做这项判断。

## 生效与复用

每次任务重读配置。launch_digest 只反映 agent/model/最终 argv，技能变化不要求
重启 CLI，下一任务读取最新技能。摘要是请求的启动参数，不是实时模型核验。省略 model 时，CLI 自身配置变化
不在摘要中；要让下一任务明确改用另一模型，请在角色配置中声明 model。

配置相同且前一结果已处理：复用 worker；working：等待；配置变化：先校验新
配置/CLI/技能，待旧任务结束并处理结果，核验身份后关闭、确认 finished，再用
同一稳定名字启动新 CLI。额度不足时报告阻塞，由用户修改配置。没有自动模型
切换、fallback、RPC/SDK、后台 Host 或自动重试机制。

旧 schema 1/2 不自动迁移。先备份旧配置，依据新示例将角色的 agent/model 明确
写入 schema 3，去掉 strategy/fallback/runtime/provider/control_mode。旧 CLI 的
set/next/apply/task/notify/collect/pool/control 命令已移除；任务改用原生 hc。

## 部署

`./deploy-skills.sh --default-flow` 一次部署 launcher、schema 3 配置、七个角色模板、
技能及各 CLI 默认规则，先执行 runtime/routing 预检查；可加 --dry-run 预览。
仅部署 launcher/配置/模板使用 `./deploy-herdr.sh --simple-only`；--models-only 为兼容名称。
部署把七个模板软链接到 `${HERDR_TEMPLATES_DIR:-~/.config/herdr-core/templates}`，
所有目标先 preflight 再写入。旧的 dev/review/test 与 bug-* 模板只有在链接目标或
内容摘要与本仓库已知版本完全一致时才退役；无法确认归属的条目和
`*.pre-model-policy` 备份会保留并告警，需人工确认后处理。
可用 `--dry-run` 预览。`OPCFLOW_MODEL_BIN_DIR` 指定 bin；旧部署变量
`OPCFLOW_MODEL_POLICY_DST` 仅兼容目标路径，运行时自定义路径请统一使用
`OPCFLOW_AGENTS_ROLE_CONFIG`。已有配置不覆盖；旧格式先迁移后部署。
全局默认路由通过 `python3 scripts/deploy_default_flow.py --help` 查看部署入口。
合并 Aider 全局入口的 YAML 配置需要 Python 环境安装 PyYAML；其他入口不需要。
原生 hook 安装由 Herdr/对应 CLI 的现有集成负责；本轮没有安装或修改全局 hook。

## 脚本整理

实际实现集中在 `scripts/agent_launcher.py`，包含纯配置解析和原生 CLI launcher。
`agent_role_skills.py` 保留技能路径解析，`deploy_default_flow.py` 保留全局规则部署。
旧 `agent_model_policy.py`、`agent_runtime_policy.py` 已移除。
旧 `agent-model-policy.py` 兼容链接已移除；部署的 opc-agent-model
直接软链接到 agent_launcher.py，技能和其他部署继续使用软链接。

部署会把现有 opc-agent-model 直接更新到 agent_launcher.py，不依赖旧兼容入口；
只删除已核验属于本仓库的失效旧配置链接，用户自己的旧配置须先迁移。
任务编排前的 parent 身份校验与实际 smoke 验收见技能
[deployment.md](../../skills/herdr-flow-simple-orchestrator/references/deployment.md)。

## 角色配置面板

部署后可用 `herdr-app do mod.open '{"name":"flow-roles"}'` 打开面板。
面板跟随当前 Space 的目标机器和源项目，显示七个角色的生效 agent/model 及来源。
默认编辑项目配置，也可选择全局配置；scope、agent、model 使用原生下拉选择，
支持键盘方向键、Enter 与 Escape。agent 来自目标机器配置的 profiles；切换 agent
会把 model 草稿恢复为继承，避免把旧工具模型带到新工具。

模型列表是只读候选快照：TRAE 使用原生 `models --json` 的 `config_name`，Codex
读取可见的 account cache slug，Claude 优先读取 gateway account cache，缺少缓存时
仅显示已安装 help 明示的 alias。缓存/alias 不代表当前账号一定可用，列表可能不完整；
始终可选 Custom 并保留任意既有显式值。继承上级、CLI 默认、自定义是不同操作，
发现失败不阻塞配置读取、预览或保存，也不会调用模型推理 API。带 `exec`、prompt、
profile/settings/provider 等未支持上下文参数的 command 不读取默认 cache、也不追加猜测的
list/help 子命令，只显示 Custom 与不可用说明。

保存前预览生效值，保存后回读；有文件冲突时刷新并保留草稿。
全局文件若为软链接，保存更新其真实源文件，页面显示两条路径。
远端需部署 launcher 与所需 Python，缺少时报告具体错误。
面板保存只写配置，不更改工作中的 worker 或当前 Coordinator CLI。
