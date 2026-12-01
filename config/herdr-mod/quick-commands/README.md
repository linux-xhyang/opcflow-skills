# quick-commands

Herdr 的项目快捷命令面板。它和 Files、Changes 是同级的右侧 panel；从顶部的
`Quick Commands` 入口打开，入口位于 `+` 和 `Files` 之间。面板用于检索、添加、
编辑、删除并启动两类持久化命令：

- **Shell**：在当前 Herdr space、同 host 的当前终端目录（或 space folder）新建 tab，
  以 `sh -lc <command>` 执行保存的命令。
- **Agent**：使用 Herdr `knownAgents()` 返回的已安装 agent CLI 创建 tab，并通过
  `tab.new { argv, task }` 注入保存的首条提示词。

命令定义存在 Herdr 的持久化 shared state，键为 `opcflow.quick-commands@1`，但
按 Herdr `space.id` 分桶：切换到另一个 space 不会显示、编辑或运行当前 space
的命令。它不保存 agent CLI 的 argv；运行时重新查询当前 machine，因而能遵循当前
`programs.json` 的 agent 配置，也会在 CLI 未安装时拒绝启动。
跨 host 的 peek/layout terminal 焦点不会改变目标 Space 的 machine；此时使用 Space folder，保证目录、agent 探测和新 tab 所在 host 一致。

仓库默认注册 `traex`（显示为 `TRAE CLI`，启动 argv 为 `traex`）；它匹配
`traex` 和 `traecli` 进程名，并会和其他已安装 agent 一起出现在 Agent prompt
表单中。

Agent prompt 启动时仅按直接可执行文件 basename 规范化本次进程的 bypass 权限，
不修改 `programs.json`、角色配置或保存的快捷命令：

| CLI | 本次启动策略 |
| --- | --- |
| Claude | `--permission-mode bypassPermissions` |
| Codex | `--dangerously-bypass-approvals-and-sandbox` |
| TRAE (`traex` / `traecli`) | `--permission-mode bypass_permissions` |
| Aider | `--yes-always` |
| OpenCode | Unix `env` 将 `OPENCODE_PERMISSION` 设为 JSON 字符串 `"allow"` |

Bypass 选项紧跟直接 executable 插入，因此不会被前一个残缺选项吞为值。已存在的
冲突/重复权限选项会在参数分隔符 `--` 之前归一；model、config、session、file、
directory、system prompt 等参数及其字面值保持不变，作为必需选项值的 `--` 仍是
字面值。多值选项保留第一个必需值，后续值遇到以 `-` 开头的参数时结束。
逐 CLI 的 required/multiple/optional/boolean arity 来自当前安装版 `--help`；
真正的分隔符及其后参数完全保留，Claude 的布尔开关与可选 resume 值按对应语义处理。
CLI 升级新增 value option 时需同步这份小型元数据。未知 CLI 或
`env`/shell/自定义 wrapper 不猜测底层工具，argv 原样使用。OpenCode 方式依赖
Unix `env` 和当前 OpenCode 对 `OPENCODE_PERMISSION` JSON 值的支持，不宣称支持
Windows 或任意 wrapper。

早期版本曾使用全局列表。升级后会显示 legacy 提示；选择 `Import here` 才会把
旧命令导入当前 space，其他 space 不会自动获得它们。

删除要求两次点击确认。搜索覆盖名称、类型、shell 文本、agent key 和提示词。

测试：

```bash
npm test --prefix config/herdr-mod/quick-commands
```
