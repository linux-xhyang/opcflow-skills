# Sessions 与 `avgvi/herdr-hopback` 功能差异及补齐方案

日期：2026-11-19

## 结论

不建议用 `avgvi/herdr-hopback` 直接替换当前 `sessions` mod。更稳妥的方向是保留现有 `⌘⇧H`、TRAE 官方逻辑会话、远端 host、归档和安全删除能力，把 Hopback 的快速检索、已开会话跳转、quick continue、会话整理和 fork 能力分阶段接入。

第一阶段应先解决身份和重复恢复，而不是先搬 UI：

1. 统一会话身份为 `SessionRef { machine, backend, agent, id }`；
2. 启动会话时给 terminal 写入规范身份标签；恢复前优先用标签查找已打开 terminal，argv 仅作兼容回退；
3. 命中后聚焦原 Space / tab / pane，不再创建第二个 tab；
4. 保留 `⌘⇧H -> mod.open:sessions`，新入口只做可选增量且沿用现有“只补缺失键、保留冲突”的部署策略。

仅完成上述核心能力约需 2–4 个工程日；补齐 Hopback 的主要交互约需 3–5 人周。若目标进一步变成“保留当前本地、远端、TRAE 管理能力，同时 Sessions 数据路径完全不依赖 Python”，则应单独立项为 Rust helper / `hb` 后端迁移，预计 4–7 人周，不应与 UI 补齐混在一次改动中。

## 对比基线

- 当前仓库：`c44386e46a176cb30efb8c2eda3e001da60c2c13`，工作区存在未提交内容，因此本报告以实际工作区中的 `config/herdr-mod/sessions/` 为准。
- `avgvi/herdr-hopback`：[`37a79481e9c13f4b18ce19cd736ec3d5c73b30c2`](https://github.com/avgvi/herdr-hopback/tree/37a79481e9c13f4b18ce19cd736ec3d5c73b30c2)。
- 其外部 `avgvi/hopback` 引擎：[`a9e57b60388512bd53329a9ecb9e39fc665aa24a`](https://github.com/avgvi/hopback/tree/a9e57b60388512bd53329a9ecb9e39fc665aa24a)。

本报告比较的是 Sessions 历史面板，不是 `herdr-flow` Coordinator 的 durable Run recovery；两者的身份、恢复和副作用合同不同。

## “没有依赖 Python”的准确含义

`herdr-hopback` 的两个 Herdr mod 确实只有 JavaScript、JSON、Markdown 和静态资源，运行时不执行 Python。它们通过 `exec()` 调用外部 `hb`，最低要求 Hopback 0.2.0；搜索、索引、标题、pin、rename、hide、fork 和恢复命令生成都由 `hb` 完成：

- [`lib.js` 查找并执行 `hb`](https://github.com/avgvi/herdr-hopback/blob/37a79481e9c13f4b18ce19cd736ec3d5c73b30c2/mods/hopback/lib.js#L43-L106)
- [`README` 安装与运行说明](https://github.com/avgvi/herdr-hopback/blob/37a79481e9c13f4b18ce19cd736ec3d5c73b30c2/README.md#L41-L83)

因此它是“Herdr 集成层无 Python”，不是“零外部依赖”。`hb` 本身是 Rust 二进制，使用 SQLite 索引；`uv tool install` 的 wheel 只是分发预编译二进制，包内没有 Python 业务代码：

- [`Cargo.toml`](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/Cargo.toml#L1-L44)
- [`pyproject.toml`](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/pyproject.toml#L1-L39)

当前 Sessions 则把扫描器包含在仓库内：本地执行 `scan.py`，远端把同一 Python 源码 base64 传过去执行；TRAE 通过短生命周期 `traecli app-server --stdio` 的 `thread/list` 获取逻辑会话。参见 [`main.js`](../../config/herdr-mod/sessions/main.js) 和 [`scan.py`](../../config/herdr-mod/sessions/scan.py)。

## 功能差异

| 能力 | 当前 Sessions | `herdr-hopback` | 判断 |
| --- | --- | --- | --- |
| 数据源 | TRAE 官方 `thread/list`；其余 CLI 扫日志 | 外部 `hb` 的 SQLite 索引和 agent adapters | 不能直接替换；TRAE 官方逻辑线程是当前优势 |
| Agent 范围 | TraeX、Claude、Codex、Grok、Cursor、pi | Claude、Codex、Antigravity、OpenCode、Kimi、Kiro、Goose、Pi、Cursor、Grok、Gemini、Copilot、Crush、Vibe 等 | Hopback 更广，但未见 TraeX adapter |
| host 范围 | 本地和远端；结果带 machine 身份 | 只处理本机 Space / terminal | 当前远端能力必须保留 |
| 历史范围 | 最近 90 天、最多 400 条 | 持久索引；查询默认分页，mod 每次最多 60 条 | Hopback 更适合大历史检索 |
| 搜索 | 标题、cwd、id 子串；CLI 和 Space 过滤 | 标题、消息、目录；`agent:`、`dir:`、`date:`；模糊排序 | 明显差距 |
| 键盘操作 | 搜索框和鼠标按钮为主 | 上下、Enter、Tab、Shift+Tab、Ctrl 系列全键盘操作 | 明显差距 |
| 恢复位置 | 总是在当前激活 Space 新建 tab | 选择包含 cwd 的最长匹配 Space；没有则新建 Space | 应补齐，避免恢复到错误项目上下文 |
| 已打开会话 | 只高亮当前 tab；恢复仍可新建重复 tab | 标记所有 live terminal 中已开会话；Enter 聚焦原 tab | 核心缺口 |
| quick continue | 无 | `⌘⇧.` 恢复当前目录或父目录最新会话 | 可独立补齐 |
| 会话整理 | TRAE archive/unarchive；所有受管本地日志安全删除 | pin、rename、hide/unhide | 两边互补 |
| fork | 无 | 同 agent 原生 fork；Claude/Codex 跨 agent 翻译 fork | 高价值但风险最高，后置 |
| 恢复命令 | 本地硬编码 CLI 命令 | `hb` 返回 argv；Codex 自动加 `--no-daemon` | 应采用结构化 argv，禁止 shell split |
| 权限模式 | 无 | normal/yolo/inherit，并提示危险恢复参数 | 需产品决策，不宜默认照搬 |
| cwd 不存在 | 仍尝试创建 tab | 启动前检查并提示 | 低成本可补齐 |
| 自动刷新 | 10 秒轮询，支持远端超时和 stale-result 抑制 | 打开时刷新一次索引，输入期间 `--no-refresh` | 当前对实时/远端更稳；Hopback 搜索更轻 |
| 删除语义 | TRAE 使用逻辑 UUID 和官方保护；其他日志移入 `.deleted/` | 不提供删除，使用 hide | 当前安全语义必须保留 |

上游功能声明见 [`README`](https://github.com/avgvi/herdr-hopback/blob/37a79481e9c13f4b18ce19cd736ec3d5c73b30c2/README.md#L30-L39)，具体 action 见 [`main.js`](https://github.com/avgvi/herdr-hopback/blob/37a79481e9c13f4b18ce19cd736ec3d5c73b30c2/mods/hopback/main.js#L119-L400)。当前功能与安全边界见 [`Sessions README`](../../config/herdr-mod/sessions/README.md)。

## 会话身份与“唯一恢复”

### 当前实现

列表行已经使用 `machine:cli:id` 作为管理操作 key，但当前 tab 高亮使用 `cli:id`，恢复函数不检查任何已打开 terminal，直接执行 `tab.new`：

- [`sessionKey`](../../config/herdr-mod/sessions/main.js#L71-L73)
- [`refreshCurrent`](../../config/herdr-mod/sessions/main.js#L151-L183)
- [`resume`](../../config/herdr-mod/sessions/main.js#L276-L287)

TRAE 的 `id` 是官方逻辑 thread UUID，并由 `thread/list` 分页结果去重；非 TRAE CLI 目前用文件名 stem 作为 id。当前测试已经覆盖 TRAE 逻辑 UUID、分页、归档/删除、远端禁止修改和 stale scan 不回灌等语义，应完整保留。

### Hopback 实现

Hopback 的持久身份是 `SessionKey { agent, id }`；文档明确说明 `id` 只在 agent 内唯一，其他命令应使用 `agent:id`：

- [`SessionKey`](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/src/model.rs#L5-L31)
- [`JSON schema`](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/docs/json.md#L50-L64)

`herdr-hopback` 刷新列表时也用 `(agent, id)` 保留选择。但是其“Never open it twice”不是 durable lock：它在恢复前遍历 Herdr live terminals，检查 foreground argv 或非 shell program 的原始 argv 是否包含会话 id；命中后聚焦 Space、tab、pane，否则新建：

- [`openTerminal` / `jumpTo` / `resumeSession`](https://github.com/avgvi/herdr-hopback/blob/37a79481e9c13f4b18ce19cd736ec3d5c73b30c2/mods/hopback/lib.js#L133-L203)

这里有两个边界：

1. 查找已开 terminal 时只传 `s.id`，没有同时校验 agent；当两个 agent 恰有相同 id 时可能跳错。Hopback 自己的 schema 明确承认 id 不是跨 agent 唯一。
2. “检查后再新建”不是原子操作。两个 popup 实例同时恢复同一会话，仍可能各开一个 tab。

所以，上游实现提供的是实用的运行态去重，不是并发条件下的严格唯一性。

### 推荐身份模型

```text
SessionRef = {
  machine: local | stable-remote-id,
  backend: native-scan | trae-app-server | hopback,
  agent: traex | claude | codex | ...,
  id: provider-logical-session-id
}
canonical key = versioned encoding of all four fields
```

规则：

- UI 选中、当前会话、归档、删除、打开检测和 pending-resume 全部只接受 `SessionRef`，禁止各自拼不同字符串。
- 新建 terminal 时写 `herdr.sessions.ref.v1=<canonical key>` 标签；`findOpen(ref)` 先精确匹配标签，再用 agent-aware argv 规则兼容手工启动和旧 tab。
- argv 回退必须限定 agent 可执行文件和该 agent 的 resume 参数位置，不能只做任意字符串包含。
- fork 的 parent id 不能被当作当前 session id；沿用上游对 `--resume <parent> --fork-session` 的特判，并给 fork 新会话写自己的 ref。
- machine 是身份的一部分；远端相同 agent/id 不能与本机会话合并。

如果产品要求的是“用户重复按恢复不会打开第二个 tab”，上述标签 + `findOpen` + 单实例 `pendingResume` 足够。如果要求多窗口、多 mod 实例并发下也严格唯一，则还需要由 Herdr/Core 提供 `SessionRef` 级原子 reservation，包含 owner、lease、terminal 绑定和 stale reservation 回收；不能把上游 argv heuristic 描述为严格保证。

## 推荐架构

### 方案 A：直接替换为 `herdr-hopback`

优点是交付最快、UI 和 Hopback 功能最完整、Sessions mod 不再直接依赖 Python。

代价是丢失或绕开 TRAE 官方逻辑会话、远端扫描、TRAE archive/delete 和当前安全删除合同；还新增 `hb >= 0.2.0` 外部依赖。快捷键、主题和数据语义也会整体变化。

结论：不推荐。

### 方案 B：当前 Sessions 内增加 Hopback adapter（推荐）

定义统一的 backend contract，例如：

```text
list(query, scope, page) -> Session[]
resumeArgv(SessionRef) -> argv[]
mutate(SessionRef, action) -> result
quickContinue(cwd) -> Session?
fork(SessionRef, target?) -> launch argv + new ref?
```

路由建议：

- 本地且 `hb` 可用：用 versioned JSON schema 提供全文检索、更多 agents、pin/rename/hide、quick continue 和 fork。
- TRAE：继续以 `thread/list` 逻辑 UUID、官方 archive/unarchive/delete 为权威来源；除非未来 Hopback 明确支持 TRAE 且能保持相同语义。
- 远端：继续使用当前扫描器；将来只有在目标 host 安装并验证兼容版本 `hb` 后才切换。
- `hb` 不可用、schema 不兼容或超时时：显示能力降级，仍可用当前列表，不静默改变来源。

优点是功能和回滚边界清楚，能逐步上线。缺点是过渡期仍有 Python，且需要处理同一会话被两个 backend 发现时的 source precedence。

结论：推荐。

### 方案 C：完全无 Python 的 Sessions helper

用仓库管理的 Rust helper 替代 `scan.py`，实现当前所有 adapters、TRAE stdio RPC、远端执行和管理操作；也可以复用或贡献 Hopback 的 adapters，再补 TRAE 和 remote identity。

这能最终消除 Sessions 数据路径的 Python，但实际上是在维护一个跨 agent 索引服务，需要二进制分发、macOS/Linux 架构矩阵、远端版本探测、schema 兼容、升级/回滚和安全审计。

结论：只有“Sessions 所有 host 都不得依赖 Python”是硬要求时才值得做，不应作为本次功能补齐的前置条件。

## 分阶段交付

### P0：身份统一和重复恢复保护，2–4 天

- 引入 `SessionRef` 和唯一 canonical key；修正 current key 缺少 machine/backend 的问题。
- 增加 `findOpen(ref)`、已有 tab 聚焦、folder existence check、最长 Space 匹配和无匹配时新建 Space。
- 新开 terminal 写身份标签；旧 tab 使用 agent-aware argv fallback。
- 保留 `⌘⇧H` 和现有界面布局。
- 测试：跨 agent 相同 id、跨 machine 相同 id、fork parent、已退出 shell、重复点击、stale terminal、正确 Space 跳转。

这是收益最高且与是否采用 `hb` 无关的一阶段。

### P1：增强检索和键盘流，4–7 天

- 在现有弹窗加入上下/Enter/Tab/Shift+Tab 和 action menu，不改变全局快捷键。
- 可选接入本地 `hb --json`，验证 `schema_version`，使用返回的 `resume_command` argv，绝不拆 shell 文本。
- 增加消息、目录、agent、日期查询语法；保留现有当前 Space / 当前 Host scope。
- 继续保留 TRAE 和 remote backend。

可选增加 `⌘⇧R` 作为“快速检索”别名，但不替换 `⌘⇧H`；部署时若用户已有绑定，只报告冲突，不覆盖。

### P2：quick continue 和会话整理，5–10 天

- 可选 `⌘⇧.`：当前 cwd 没有会话时逐级向父目录查找最新会话。
- 本地 Hopback 会话支持 pin/rename/hide/unhide、复制结构化恢复命令。
- TRAE 继续显示 archive/unarchive/delete；不要把 hide 和 delete 混成同一动作。
- 远端若没有受控 `hb`，不暴露本地才可执行的 mutation。

### P3：fork 和 permission policy，7–12 天

- 先支持同 agent 原生 fork，再评估 Claude/Codex 翻译 fork。
- 显示 fork lineage，并确保新 session ref 与 parent ref 分离。
- permission policy 必须默认安全，危险 flag 明示；不能仅因为历史会话曾用 yolo 就无提示继承。
- 增加 provider 版本兼容和失败后的清理/恢复测试。

## 快捷键策略

现有 [`keys.json`](../../config/herdr-app/keys.json) 只有：

```json
{ "global": { "cmd-shift-h": "mod.open:sessions" } }
```

应保持它不变。建议：

- `⌘⇧H`：始终打开完整 Sessions 面板；现有用户肌肉记忆不变。
- `⌘⇧R`：仅作为可选快速检索别名，不是迁移要求。
- `⌘⇧.`：仅在 quick continue 实现并验收后增加。
- 弹窗内部沿用 Hopback 的上下、Enter、Tab 和 Ctrl action 组合，因为它们不占用全局布局。

[`deploy-herdr.sh`](../../deploy-herdr.sh) 当前只补缺失 key，发现冲突时保留用户配置并报告，正适合用于新增可选绑定；不要把上游 `keys.json` 整体覆盖到用户配置。

## 主要风险和验收门槛

| 风险 | 处理 |
| --- | --- |
| `hb` 是外部依赖，版本或 JSON 字段变化 | 固定最低版本；校验 `schema_version`；忽略新增字段；不兼容时降级当前 backend |
| 同一会话被 native scanner 和 `hb` 同时发现 | 用 provider identity + source precedence 合并，不能按标题/cwd 猜测 |
| argv 误匹配导致跳错 tab | 标签优先；argv 校验 agent、参数位置和 fork 语义；测试相同 id 冲突 |
| 检查后创建存在并发窗口 | 普通目标使用 pending set；严格唯一目标需要 Core 原子 reservation |
| 远端能力回退 | 未验证远端 `hb` 前保留当前 Python scanner，不把本地能力伪装成远端能力 |
| TRAE 多 rollout fragment 被重复展示 | 继续以 `thread/list` 逻辑 UUID 为权威，禁止回退逐文件扫描 |
| shortcut 覆盖用户配置 | 只补缺失项；冲突可见；`⌘⇧H` 永不迁移 |
| fork/权限模式引入高副作用 | P3 后置；结构化 argv；默认安全；显式警告与版本门禁 |

P0 的完成标准应至少包括：同一个规范 `SessionRef` 重复恢复只聚焦已有 tab；跨 agent 或跨 host 的相同裸 id 不会互相命中；旧会话无标签时仍能安全兼容；TRAE 分页/逻辑 UUID/归档删除、远端隔离和 stale scan 的现有测试全部继续通过。

## 一手资料

当前仓库：

- [`config/herdr-mod/sessions/README.md`](../../config/herdr-mod/sessions/README.md)
- [`config/herdr-mod/sessions/main.js`](../../config/herdr-mod/sessions/main.js)
- [`config/herdr-mod/sessions/scan.py`](../../config/herdr-mod/sessions/scan.py)
- [`config/herdr-mod/sessions/main.test.mjs`](../../config/herdr-mod/sessions/main.test.mjs)
- [`config/herdr-mod/sessions/test_scan.py`](../../config/herdr-mod/sessions/test_scan.py)
- [`config/herdr-app/keys.json`](../../config/herdr-app/keys.json)
- [`deploy-herdr.sh`](../../deploy-herdr.sh)

上游固定版本：

- [`herdr-hopback README`](https://github.com/avgvi/herdr-hopback/blob/37a79481e9c13f4b18ce19cd736ec3d5c73b30c2/README.md)
- [`hopback main.js`](https://github.com/avgvi/herdr-hopback/blob/37a79481e9c13f4b18ce19cd736ec3d5c73b30c2/mods/hopback/main.js)
- [`hopback lib.js`](https://github.com/avgvi/herdr-hopback/blob/37a79481e9c13f4b18ce19cd736ec3d5c73b30c2/mods/hopback/lib.js)
- [`hopback-continue main.js`](https://github.com/avgvi/herdr-hopback/blob/37a79481e9c13f4b18ce19cd736ec3d5c73b30c2/mods/hopback-continue/main.js)
- [`Hopback JSON schema`](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/docs/json.md)
- [`Hopback SessionKey`](https://github.com/avgvi/hopback/blob/a9e57b60388512bd53329a9ecb9e39fc665aa24a/src/model.rs)
