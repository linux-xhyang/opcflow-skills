# Herdr Simple Flow 角色配置面板方案

状态：用户已确认，按此范围实现。依据现有 schema 3 配置解析和 Herdr mod API。

## 页面行为

新增 `flow-roles` mod，显示当前 Space 的机器与源 workspace。支持“项目配置”和“全局配置”两个编辑范围，默认项目配置，避免项目调整影响其他仓库。

每行一个逻辑角色：Coordinator、Researcher、Scope、Document、Developer、Reviewer、Tester。展示生效 agent、model、各字段来源（项目/全局角色/agent 默认/CLI 默认），并提供 agent 选择与 model 文本输入。

agent 选项来自目标机器全局配置的 agents profiles，不将模型列表写死在 mod。model 可以填写该 CLI 支持的名称；提供“CLI 默认”和“继承上级”两个明确操作，区分空字符串覆盖与删除覆盖字段。

页面展示修改后的生效预览，显式保存。支持恢复继承，不重置角色的 skills。保存后重新读取文件并刷新生效值，显示写入路径；全局文件为软链接时同时显示链接路径与真实源文件路径。

保存只改变配置文件。working worker 继续当前任务；下次任务由原有轻量流程按 launch_digest 复用或在安全边界替换。已有 Coordinator 继续当前 CLI，Coordinator 配置控制下次启动选择。

## 计划框架图

```mermaid
flowchart LR
  SPACE["当前 Space / machine / workspace<br/>Herdr spaces 与 panes API"]
  MOD["flow-roles 页面<br/>config/herdr-mod/flow-roles"]
  CLI["配置读写入口<br/>scripts/agent_launcher.py"]
  CFG["schema 3 全局与项目配置<br/>agents_role.toml"]
  FLOW["现有轻量编排<br/>herdr-flow-simple-orchestrator"]
  DEPLOY["现有部署入口<br/>deploy-herdr.sh"]
  SPACE -->|"明确目标机器与源路径"| MOD
  MOD -->|"exec argv + JSON 请求；目标机器路由"| CLI
  CLI -->|"读取 / 校验 / 角色字段局部保存"| CFG
  CLI -->|"生效值 / 来源 / 文件版本 / 保存结果"| MOD
  CFG -->|"下一任务重新读取"| FLOW
  DEPLOY -->|"mod 与 launcher 部署"| MOD
```

## 模块与修改范围

| 模块 | 计划路径 | 改动 |
|---|---|---|
| MOD | `config/herdr-mod/flow-roles/` | 页面、纯状态模型、传输层、说明和必要测试 |
| CLI | `scripts/agent_launcher.py` | 复用 load_config/resolve_role；增加面板请求入口、来源信息与角色配置写入 |
| DEPLOY | `deploy-herdr.sh` | 验证现有目录部署能覆盖新 mod；仅在需要入口时调整相关部分 |
| FLOW | `skills/herdr-flow-simple-orchestrator/` | 配置面板使用说明；保留当前运行规则 |
| TESTS | `tests/test_agent_model_policy.py`、新配置编辑回归、mod 测试 | 读写、继承、冲突、目标机器与 UI 行为 |
| DOCS | `docs/herdr-flow/`、`config/herdr-mod/README.md` | 使用说明与实现后的范围图核对 |

保留正式 src/herdr_flow、Core/agent 实现和其他仓库内容。本次功能不启动角色任务来测试模型选择，不调用模型 API。

## 配置写入规则

1. 项目只修改 `roles.ROLE.agent/model`；全局角色编辑同样只改角色的这两个字段，保留 agents profile、权限参数、skills 和其他角色。
2. 更换 agent 后按现有解析器重新预览 model：项目更换 agent 不继承旧 agent 的全局角色 model。用户明确指定的 model 原样保存。
3. “继承上级”删除该范围中的覆盖字段；“CLI 默认”写 `model = ""`。两者在 UI 中明确区分。
4. 读取时返回文件内容摘要；保存时锁定目标文件、复核摘要和目标路径身份。遇到外部修改返回冲突，保留用户草稿，刷新后再保存。
5. 全局配置链接保持为链接：更新已确认的真实目标，不替换链接本身。备份旧内容，写临时文件并原子替换真实文件，保留权限。
6. 保留其他字段和注释。首次实现支持常规 `[roles.ROLE]` 段的局部更新；遇到无法可靠局部编辑的 TOML 布局明确拒绝写入，保留原文件。新项目配置可以按标准段结构创建。
7. 保存前用原有 schema 校验和生效解析校验结果；配置中的任意字符串只作为 argv/JSON 数据传输，不拼接 shell 命令。

## 机器与运行环境

默认跟随当前 Space，展示明确的 machine 与 workspace。远端使用 Herdr exec 的目标机器路由，读取和修改远端配置；远端未部署 launcher/所需 Python 时显示具体缺失，不改本机配置。执行过程中切换 Space 不改变已经发出的保存目标；过期响应不会覆盖新 Space 页面。

配置中的模型名只证明请求的选择。CLI 默认模型显示“CLI 默认”，不声称知道正在运行的会话实际模型。agent 可执行文件可校验；model 是否可用由该 CLI 后续启动决定。

## 最小验收

- 展示与现有 resolve_role 一致，字段来源准确。
- 项目覆盖优先；换 agent 不继承旧模型；继承与 CLI 默认分别正确。
- 单角色修改不改变 skills、机器命令、权限和其他角色；保存失败不改变原文件。
- 全局软链接保留，真实目标更新且备份可回读。
- 文件冲突不覆盖；保存后回读得到预览值。
- 远端请求和切换 Space 的响应处理不会写错机器或项目。
- 页面保存不发送模型请求、不干预 working worker。
- 修改后输出实际框架图和路径对照，按已确认方案核对范围。

页面不提供 agents command/bypass 等机器 profile 编辑，仅提供角色 agent/model 编辑。
