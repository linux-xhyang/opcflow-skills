# opcflow-skills

个人技能库、Herdr 配置与 `herdr-flow` Coordinator。三部分可独立使用：
skills 由专用脚本部署；`deploy-herdr.sh` 分别管理 Herdr app 配置子系统，并以
事务方式构建、安装和激活 `herdr-flow` release 与受管 Herdr 原生模板。

## 个人技能

### 目录

| 路径 | 内容 |
| --- | --- |
| [`skills/`](skills) | 本仓库维护的通用 skills。 |
| [`deploy-skills.sh`](deploy-skills.sh) | 将 skills 部署到通用目录，并桥接 TRAE 与 Claude Code。 |
| [`deploy-third-party.sh`](deploy-third-party.sh) | 安装和桥接指定的第三方 skills。 |

### 部署

```bash
./deploy-skills.sh             # 部署仓库 skills 与 TRAE/Claude Code 桥接
./deploy-skills.sh --dry-run   # 预览 skill deploy
./deploy-skills.sh --no-claude # 不创建 Claude Code 桥接
./deploy-skills.sh --default-flow # 同时部署各 Agent CLI 的全局默认工作流入口
```

部署会把 `skills/*` 软链接到 `~/.agents/skills`（可用 `SKILLS_DIR` 覆盖），
再分别在 `~/.trae/skills` 与 `~/.claude/skills` 创建桥接链接；TRAE 目录可用
`TRAE_SKILLS_DIR` 覆盖。脚本幂等；遇到非本仓库管理的同名文件或目录会跳过并
告警，不会覆盖用户内容。

默认工作流规则源为 `config/agents/herdr-flow-default.md`，通过软链接由 TRAE、
Codex、Claude Code、OpenCode、Aider 的全局入口引用。规则与现有用户指令增量合并，
修改前备份，重复部署幂等。`./deploy-skills.sh --default-flow` 同时部署轻量
launcher、角色配置、模板和技能；可先加 `--dry-run` 预览。也可单独执行
`python3 scripts/deploy_default_flow.py --dry-run` 或选择 `--cli codex` 等入口。
加载路径、绕过方式和当前 Coordinator 能力边界见
[默认工作流配置说明](docs/herdr-flow/DEFAULT_WORKFLOW_ROUTING.md)。

SDD 是 Simple Flow 之上的开发规范：以项目 `.herdr/specs` 保存本地讨论、spec、
tickets 与验收报告，使用可选 active 和 Specs mod 管理当前需求。没有有效
active 时普通任务照常执行。安装、使用及阶段约定见
[SDD 使用说明](docs/herdr-flow/SDD.md)。

### 第三方 skills

```bash
./deploy-third-party.sh            # 安装第三方 skills 并桥接 Claude Code
./deploy-third-party.sh --dry-run  # 预览将要执行的命令
```

| 仓库 | 内容 |
| --- | --- |
| [mattpocock/skills](https://github.com/mattpocock/skills) | 22 个开发流程技能（grilling、domain-modeling、tdd、code-review、wizard 等），用法参考 [aihero.dev/skills](https://www.aihero.dev/skills) |
| [tt-a1i/archify](https://github.com/tt-a1i/archify) | archify：把需求/Mermaid 生成可交互 HTML 架构图、流程图、时序图等 |

第三方安装通过 `npx skills@latest add <repo> -g -y` 写入 `~/.agents/skills`，
清单自动去重；安装后可用 `--no-claude` 跳过 Claude Code 桥接。

## Herdr 配置

### 目录

| 路径 | 内容 |
| --- | --- |
| [`config/herdr-mod/`](config/herdr-mod) | Herdr 自定义 mods。 |
| [`config/herdr-layout/`](config/herdr-layout) | `emacs-main` 等布局配置。 |
| [`config/herdr-app/`](config/herdr-app) | 应用快捷键配置。 |
| [`config/herdr-core/`](config/herdr-core) | 随 `herdr-flow` release 发布的受管 Herdr 原生角色模板源。 |
| [`config/herdr-core/generic-templates/`](config/herdr-core/generic-templates) | 轻量编排器使用的 `dev`、`review`、`test` 通用模板源。 |
| [`config/herdr-flow/`](config/herdr-flow) | portable Bug Workflow、schema、Project Profile 与 TRAE 默认配置。 |
| [`deploy-herdr.sh`](deploy-herdr.sh) | 独立部署 Herdr 配置。 |

### 部署

```bash
./deploy-herdr.sh             # 部署 Herdr，并切换到 emacs-main layout
./deploy-herdr.sh --dry-run   # 预览 Herdr deploy
./deploy-herdr.sh --allow-dirty # 显式部署独立身份的 development release
./deploy-herdr.sh --no-switch # 部署 Herdr，但不切换当前 layout

./deploy.sh                   # 兼容入口：依次部署 skills 与 Herdr
./deploy.sh --dry-run         # 预览全部部署操作
```

| 脚本 | 内容 | 方式与目标 |
| --- | --- | --- |
| `deploy-herdr.sh` | `config/herdr-mod/*` | 软链接到 `~/.config/herdr-app/mods` |
| `deploy-herdr.sh` | `config/herdr-layout/*.json` | 软链接到 `~/.config/herdr-app/layouts` |
| `deploy-herdr.sh` | `config/herdr-app/keys.json` | 增量合并，保留已有快捷键与冲突项 |
| `deploy-herdr.sh` | `config/herdr-app/programs.json` | 增量合并到 `~/.config/herdr-app/programs.json`，注册自定义 agent/program |
| `deploy-herdr.sh` | `config/herdr-core/generic-templates/*.md` | 软链接到 `~/.config/herdr-core/templates`；仅安全接管内容完全相同的普通文件 |
| `deploy-herdr.sh` | `herdr-flow` release 与 `config/herdr-core` | 离线构建不可变 release；逐文件管理模板，并在最后原子切换 `current` |

通用模板与正式 `bug-*` 模板分开管理：前者供轻量 skill 使用，后者仍保持恰好
五个 provider-neutral 角色并进入事务 release。脚本不会再把 `config/herdr-core`
整目录覆盖到用户配置。内容不同的同名通用模板会保留并告警；事务 preflight 会拒绝
不受管的同名文件、用户已经编辑的受管模板、路径逃逸、权限异常、不支持的平台或
解释器，以及未显式允许的 dirty 输入。`--dry-run` 执行完整只读 preflight，
不会留下 lock、journal、backup、release 或模板写入。

### `herdr-flow` 部署运维

```bash
./deploy-herdr.sh rollback TARGET
./deploy-herdr.sh recover --complete OPERATION_ID
./deploy-herdr.sh recover --rollback OPERATION_ID
./deploy-herdr.sh doctor
./deploy-herdr.sh diagnose OPERATION_ID
./deploy-herdr.sh gc                     # 只生成 content-addressed GC 计划
./deploy-herdr.sh gc PLAN_DIGEST         # 执行完全相同的计划
./deploy-herdr.sh support-bundle OUTPUT
```

release 默认位于 `${XDG_DATA_HOME:-$HOME/.local/share}/herdr-flow/releases`，
稳定入口通过 `current` 软链接解析；部署 journal、receipt 与 backup 位于
`${XDG_STATE_HOME:-$HOME/.local/state}/herdr-flow/deployments`。激活只影响之后启动
的进程，不会重启 Herdr Core、终止 terminal、修改 Run/项目仓库、本机 override、
凭据或设备状态。激活后脚本会提示操作者按需手工 reload/restart Core。

部署命令的稳定退出类为：`0` 成功、`2` 用法错误、`4` busy/ownership/plan
冲突、`10` readiness/platform/config/build 失败、`23` durable state 损坏、
歧义或需要显式恢复、`70` 未预期内部错误。完整合同见
[Deployment, Compatibility, and Operability Contract](docs/herdr-flow/DEPLOYMENT_OPERABILITY.md)。

### 自定义 mods

功能目录、入口、远端适配、部署依赖及当前 review 结论见
[config/herdr-mod/README.md](config/herdr-mod/README.md)。

文件打开统一交给本机 Emacs，远端通过 TRAMP；选中路径右键支持跨行文本。
Sessions 与 Continue 共用目标机器上的 Rust helper。远端 Markdown 快照模块已移除。

打开会话面板：`herdr-app do pane.split '{"direction":"right","mod":"sessions"}'`。

## Herdr Workflow

`herdr-flow-simple-orchestrator` 使用原生 hook + hc 编排，薄 launcher 按全局/项目
配置选择 agent 和 model。角色按 parent terminal、Workspace、逻辑角色跨 run 复用，
追加任务用原生 `hc run/send/wait` 投递；busy 等待，完成后保留角色。
公共工具与 generic templates 可独立部署：`./deploy-herdr.sh --models-only`。
配置、命令和实际模块框架见
[原生 Agent 角色配置使用说明](docs/herdr-flow/SIMPLE_FLOW_CONFIGURATION.md)。

### 目录

| 路径 | 内容 |
| --- | --- |
| [`src/herdr_flow/`](src/herdr_flow) | `herdr-flow` Coordinator Python 包。 |
| [`tests/`](tests) | 确定性回归与 fixture。 |
| [`docs/herdr-flow/`](docs/herdr-flow) | Workflow、运行时、验证与 operability contracts。 |
| [`docs/wayfinder/herdr-flow-implementation/`](docs/wayfinder/herdr-flow-implementation) | 实现路线图与 ticket 状态。 |

### 实现状态

`herdr-flow` 是薄型、确定性的 Coordinator，业务真相保存在本地 durable Run
store，而非 Herdr 文档。当前已覆盖：版本化配置与 project binding、Run/Artifact/
journal/operation recovery、structured JSON-RPC Herdr Core adapter、Workspace
安全与精确 Git effect、Provider capability qualification、前台 CLI 启动/恢复/控制，
以及 `bug-fix@1.0.0` 的静态 workflow/Gate/Stage 生命周期和 durable Bug
validation/repair/escalation loop。

实现范围、尚未启用的能力和交付顺序以
[Wayfinder implementation map](docs/wayfinder/herdr-flow-implementation/map.md)
为准。当前已提供 `bug-fix@1.0.0` portable 生产配置和五个 Herdr 原生角色模板；
`deploy-herdr.sh` 会离线构建并事务化激活 Coordinator release，但不会自动启动
Coordinator、Core、Provider 或 Run。

### 只读诊断

```bash
herdr-flow doctor config \
  --project spatial-runtime \
  --portable-root /path/to/config/herdr-flow \
  --local-root "${XDG_CONFIG_HOME:-$HOME/.config}/herdr-flow" \
  --json

herdr-flow doctor providers \
  --provider traex \
  --profile reviewer-read-only \
  --json
```

两条 doctor 命令都不会启动 Core/Provider、获取设备或运行构建/测试。尚未接入
portable Provider 配置时，Provider doctor 会以 exit 10 返回脱敏的
`provider_context_required`。

### 验证

```bash
PYTHONPATH=src python3 -m unittest \
  tests.test_acceptance \
  tests.test_artifacts \
  tests.test_bug_loop \
  tests.test_cli_runtime \
  tests.test_cli_version \
  tests.test_configuration \
  tests.test_configuration_doctor \
  tests.test_control \
  tests.test_deploy_script \
  tests.test_deployment \
  tests.test_deterministic_primitives \
  tests.test_future_workflow_seams \
  tests.test_gates \
  tests.test_herdr_adapter \
  tests.test_herdr_connection \
  tests.test_herdr_fake_core \
  tests.test_portable_configuration \
  tests.test_provider_launcher \
  tests.test_providers \
  tests.test_run_store \
  tests.test_run_store_faults \
  tests.test_run_store_inspection \
  tests.test_run_store_records \
  tests.test_runtime \
  tests.test_shared_contracts \
  tests.test_stage_executor \
  tests.test_workflow \
  tests.test_workspace \
  tests.test_workspace_set -v

UV_CACHE_DIR="${UV_CACHE_DIR:-$HOME/.cache/uv}" \
  UV_OFFLINE=1 UV_PYTHON_DOWNLOADS=never PYTHONPATH=src \
  python3 -m unittest tests.test_wheel_installation -v
```

Wheel 测试使用 `UV_OFFLINE=1` 与本机现有 uv cache，在临时目录中分别创建
Python 3.11/3.12 venv；它不进行网络解析。需显式运行隔离的 T3 Core 验收时：

```bash
HERDR_FLOW_T3_LIVE=1 PYTHONPATH=src \
  python3 -m unittest tests.test_herdr_live_core -v
```

T3 会创建独立的短 `HC_SESSION`、临时 HOME/XDG/socket/Artifact root 和
deterministic status emitter，并要求 macOS 允许该隔离 Core 启动自己的 PTY
holder。holder 不可用、任一 skip、teardown 未验证或访问默认 Core 都是验收失败，
不会被降级为通过。
