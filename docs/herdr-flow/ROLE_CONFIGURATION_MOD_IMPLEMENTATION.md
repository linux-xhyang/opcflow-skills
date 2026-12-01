# Flow Roles 配置面板：实现与验收

已完成角色配置展示与编辑，独立 Review 为 clean。修改范围已按确认方案核对为 aligned。

## 使用

本机部署后打开：

```bash
herdr-app do mod.open '{"name":"flow-roles"}'
```

页面跟随当前 Space 的机器与源 workspace；默认项目配置，可切换全局配置。
选择已配置 agent、输入 model，或选择继承/CLI 默认；先预览，再保存。
保存期间角色编辑控件禁用，保存失败可保留草稿、刷新、重新预览。
全局配置若为软链接，更新真实目标并保留链接；只改角色 agent/model，保留其他配置。
新配置在下一任务读取；工作中的 worker 和当前 Coordinator 不热切换。
远端需要更新后的 launcher/Python。模型名由后续 CLI 启动验证，页面不调用 provider API。

## 验收

- 后端/配置/部署等 Python 回归 98 项通过；最终小修复未改变这些文件，哈希保持一致。
- 最终前端回归 13 项通过，覆盖真实事件锁定、延迟文本回滚、继承/默认、目标路由、刷新和异步状态。
- 原生检查通过：默认面板、760px 七角色、320px/23 个 alias，以及保存锁定状态。
- Review 4：passed、clean；候选全部 18 个文件 SHA-256 前后匹配。
- 配置文件写入只通过隔离测试夹具验证，没有修改用户角色值或请求实际模型。

控件锁定功能候选指纹：`sha256:e2b6de5a5ce70d78b8105b8f3e30ce787efcfa41e594d2dad95e2a414b3e1b25`。
此文档是验收后生成的说明，排除自身以避免循环哈希。原始报告位于本轮私有 herdr-flow-roles 证据目录。

# Scope Review 4

Verdict: **aligned**

Candidate 4 changes only the two MOD paths declared by the repair report: `config/herdr-mod/flow-roles/main.js` and `config/herdr-mod/flow-roles/main.test.mjs`. All other candidate files retain their candidate-3 hashes. The change adds save-time native control locking, stale-event guards, model rollback handling, and focused controller regressions without altering CLI/backend/config/deployment scope.

## Actual module diagram

```mermaid
flowchart LR
  SPACE["SPACE — active machine/workspace and transitions\nconfig/herdr-mod/flow-roles/model.js + main.js"]
  MOD["MOD — panel/controller controls\nmain.js: disabled state, draft identity, text rollback\nmain.test.mjs: real rendered callback regressions"]
  CLI["CLI — accepted revision/readback editor\nscripts/agent_launcher.py (unchanged since candidate 3)"]
  CFG["CFG — schema 3 global/project agents_role.toml\nunchanged persistence contract"]
  FLOW["FLOW — next-task role configuration\nherdr-flow-simple-orchestrator"]
  DEPLOY["DEPLOY — launcher/config/mod installation\ndeploy-herdr.sh"]

  SPACE -->|"scope/Space transitions remain enabled"| MOD
  MOD -->|"captured literal preview/save requests"| CLI
  CLI -->|"validated role-only atomic edit"| CFG
  CLI -->|"readback response resets current drafts"| MOD
  CFG -->|"next task reload"| FLOW
  DEPLOY -->|"installs flow-roles mod and launcher"| MOD
```

## Plan node/path comparison

| Plan node | Candidate-4 paths | Comparison |
|---|---|---|
| SPACE | `config/herdr-mod/flow-roles/main.js`; unchanged `model.js` | Aligned: save lock does not disable scope/Space transitions; stale callbacks require current draft identity. |
| MOD | `config/herdr-mod/flow-roles/main.js`, `main.test.mjs` | Aligned: exactly the authorized small repair—native disabled state, handler guards, model rollback, and real callback tests. |
| CLI | `scripts/agent_launcher.py` | Aligned and unchanged from passed candidate 3. |
| CFG | Runtime `agents_role.toml` targets | No candidate/config change; persistence contract unchanged. |
| FLOW | `skills/herdr-flow-simple-orchestrator/*` | Unchanged from passed candidate 3. |
| DEPLOY | `deploy-herdr.sh`, `tests/test_deploy_script.py` | Unchanged from passed candidate 3. |
| TESTS/DOCS | `main.test.mjs`; other planned test/docs paths unchanged | Aligned: focused tests use rendered callbacks rather than unsupported arbitrary state mutation. |

Candidate SHA-256 comparison: **18/18 matched before and after review**.

实际默认浮层集成时为角色区域补充 420px 最小高度，避免异步加载初始空状态压缩整个列表。该展示调整不改变读写或事件规则；新增加载状态布局回归通过。
