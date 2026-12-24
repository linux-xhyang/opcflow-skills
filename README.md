# opcflow-skills

个人技能库、Herdr 配置与 Herdr Simple Flow。两部分可独立使用：
skills 由专用脚本部署；`deploy-herdr.sh` 管理 Herdr app 配置子系统、原生 Agent
launcher 与七个名称与角色一致的 Herdr Core 角色模板。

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
| [`config/herdr-core/templates/`](config/herdr-core/templates) | 七个 Herdr Core 角色模板源：`coordinator`、`researcher`、`scope`、`document`、`developer`、`reviewer`、`tester`。 |
| [`deploy-herdr.sh`](deploy-herdr.sh) | 独立部署 Herdr 配置。 |

### 部署

```bash
./deploy-herdr.sh             # 部署 Herdr，并切换到 emacs-main layout
./deploy-herdr.sh --dry-run   # 预览 Herdr deploy
./deploy-herdr.sh --no-switch # 部署 Herdr，但不切换当前 layout
./deploy-herdr.sh --simple-only # 仅部署 launcher、角色配置、角色模板与配置面板

./deploy.sh                   # 兼容入口：依次部署 skills 与 Herdr
./deploy.sh --dry-run         # 预览全部部署操作
```

| 脚本 | 内容 | 方式与目标 |
| --- | --- | --- |
| `deploy-herdr.sh` | `config/herdr-mod/*` | 软链接到 `~/.config/herdr-app/mods` |
| `deploy-herdr.sh` | `config/herdr-layout/*.json` | 软链接到 `~/.config/herdr-app/layouts` |
| `deploy-herdr.sh` | `config/herdr-app/keys.json` | 增量合并，保留已有快捷键与冲突项 |
| `deploy-herdr.sh` | `config/herdr-app/programs.json` | 增量合并到 `~/.config/herdr-app/programs.json`，注册自定义 agent/program |
| `deploy-herdr.sh` | `config/herdr-core/templates/*.md` | 软链接到 `~/.config/herdr-core/templates`；仅安全接管内容完全相同的普通文件 |

所有目标先完成 preflight 再写入。内容不同的同名模板、指向其他来源的链接和目录
会保留并报错，不覆盖。旧的 `dev`、`review`、`test` 与 `bug-*` 模板只有在链接目标
或内容摘要与本仓库已知版本完全一致时才退役；无法确认归属的条目和
`*.pre-model-policy` 备份会保留并告警，需人工确认。`--dry-run` 只预览，不写入任何
文件。部署直接使用仓库脚本，不依赖 Python 包、lock 文件或 release。

### 自定义 mods

功能目录、入口、远端适配、部署依赖及当前 review 结论见
[config/herdr-mod/README.md](config/herdr-mod/README.md)。

文件打开统一交给本机 Emacs，远端通过 TRAMP；选中路径右键支持跨行文本。
Sessions 与 Continue 共用目标机器上的 Rust helper。远端 Markdown 快照模块已移除。

打开会话面板：`herdr-app do pane.split '{"direction":"right","mod":"sessions"}'`。

## Herdr Simple Flow

`herdr-flow-simple-orchestrator` 使用原生 hook + hc 编排，薄 launcher 按全局/项目
配置选择 agent 和 model。Herdr Core 角色模板共七个，名称与角色一致，均执行
`opc-agent-model launch --role NAME`：新 Coordinator 通过无 parent 的
`coordinator` 模板启动；worker 由 Coordinator 用 `hc run ROLE TASK` 派发，按
parent terminal、Workspace、逻辑角色跨 run 复用，追加任务用原生 `hc run/send/wait`
投递；busy 等待，完成后保留角色。launcher、角色配置与角色模板可独立部署：
`./deploy-herdr.sh --simple-only`。配置、命令和实际模块框架见
[原生 Agent 角色配置使用说明](docs/herdr-flow/SIMPLE_FLOW_CONFIGURATION.md)。

正式的 Herdr Flow Bug Workflow 与 release 系统（`herdr-flow` Python 包、
`config/herdr-flow`、`bug-*` 模板）已退役，相关设计文档保留为历史记录。

### 目录

| 路径 | 内容 |
| --- | --- |
| [`scripts/agent_launcher.py`](scripts/agent_launcher.py) | 原生 Agent launcher 与角色配置读写。 |
| [`scripts/specs.py`](scripts/specs.py) | 独立的 SDD 本地后端。 |
| [`config/herdr-core/templates/`](config/herdr-core/templates) | 七个角色模板源。 |
| [`tests/`](tests) | Simple Flow、SDD、launcher 与部署的回归测试。 |
| [`docs/herdr-flow/`](docs/herdr-flow) | Simple Flow 配置、默认路由与 SDD 说明；其余为历史设计记录。 |
| [`docs/wayfinder/`](docs/wayfinder) | 历史实现路线图与 ticket 状态。 |

### 验证

```bash
python3 -m unittest \
  tests.test_agent_model_policy \
  tests.test_agent_role_editor \
  tests.test_agent_role_skills \
  tests.test_agent_runtime_policy \
  tests.test_default_flow_deployment \
  tests.test_deploy_script \
  tests.test_resolve_current_parent \
  tests.test_sdd_routing \
  tests.test_simple_orchestrator_workers \
  tests.test_specs \
  tests.test_specs_deployment -v

bash -n deploy.sh deploy-skills.sh deploy-herdr.sh
```

测试直接从仓库根目录运行，需要 Python 3.11+（或 3.10 加 tomli），不需要安装包
或设置 `PYTHONPATH`。部署测试使用临时目录和隔离的 `HOME`，不访问真实的 Herdr
配置、Core 或模型。
