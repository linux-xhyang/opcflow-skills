# Herdr Changes 备注回传 coding agent：现状、数据流与安全实现方案

> 调研日期：2026-11-17（Asia/Shanghai）  
> 本机版本：`herdr-app 0.1.16`、`hc 0.1.21`  
> 一手来源：本机安装包生成/自带的 Herdr 源码与类型定义、实际 CLI help/OpenRPC schema，以及对应官方 GitHub tag。未使用第三方文章。

## 结论先行

1. **当前安装版 Changes 面板没有 diff annotation / remark 功能。** 它只有 git 状态列表、只读 diff 预览和一个“全部暂存后提交”的 commit 输入框；没有 remark 数据结构、行点击编辑器、持久化调用、terminal/agent 查询或发送动作。[`mods/changes/main.js:34-48`](/Users/bytedance/.config/herdr-app/mods/changes/main.js:34)、[`mods/changes/main.js:137-169`](/Users/bytedance/.config/herdr-app/mods/changes/main.js:137)、[`mods/changes/main.js:171-210`](/Users/bytedance/.config/herdr-app/mods/changes/main.js:171)
2. 因为该功能根本不存在，**当前也没有可持久化或可“完成”的 Changes remark**。现有 commit message 只是内存字段：初始化为空、切换 `{cwd,on}` 上下文时清空，成功提交后清空；Changes 自身没有调用 `localStorage`、`shared/setShared` 或 `writeTextFile`。[`mods/changes/main.js:35-45`](/Users/bytedance/.config/herdr-app/mods/changes/main.js:35)、[`mods/changes/main.js:63-69`](/Users/bytedance/.config/herdr-app/mods/changes/main.js:63)、[`mods/changes/main.js:154-166`](/Users/bytedance/.config/herdr-app/mods/changes/main.js:154)
3. **没有内建的 Changes → 对应 coding agent 提交通道。** `herdr-app commands` 中没有 diff/remark/agent-message 命令；可以复用的一方通道是 herdr-core 的通用终端消息 `hc send <terminal-address> <text>`，但 Changes 当前没有接入它。
4. **`herdr-app feedback` / `app.feedback` 必须排除。** 它是给 Herdr 产品团队的反馈表单：由人审阅、可附最多 3 张截图、只有人点击 Send 才调用 `sendFeedback`；它不解析 space/tab/terminal，也不会把消息交给 coding agent。[`AGENTS.md:667-672`](/Users/bytedance/.config/herdr-app/AGENTS.md:667)、[`frame/feedback/main.js:66-76`](/Users/bytedance/.config/herdr-app/frame/feedback/main.js:66)、[`frame/feedback/main.js:79-112`](/Users/bytedance/.config/herdr-app/frame/feedback/main.js:79)、[`herdr.d.ts:366-376`](/Users/bytedance/.config/herdr-app/herdr.d.ts:366)
5. 最安全的新功能设计不是“按 cwd 猜 agent”，而是：**创建 remark 时捕获稳定 repo/diff 上下文和明确 terminal address；同一 tab 有多个 agent 时让用户 picker；发送前再次校验终端仍 live；用 `hc send` 的 blocked/draft 保护；失败时保留 remark 和原 target，不自动改投其他 agent。**

## 1. 调研基线与来源可信度

本机 CLI 实测：

```text
$ herdr-app --version
herdr-app 0.1.16

$ hc --version
hc 0.1.21
```

官方仓库 tag 通过 `git ls-remote` 解析为固定提交：

- herdr-app `v0.1.16` → [`034f8b85f7e6bb71f8ff55cb4a80c548b2578c0f`](https://github.com/herdrdev/herdr-app/tree/034f8b85f7e6bb71f8ff55cb4a80c548b2578c0f)
- herdr-core `v0.1.21` → [`1b0393f80c35b1dae34f37934d33d0144a8fc8d7`](https://github.com/herdrdev/herdr-core/tree/1b0393f80c35b1dae34f37934d33d0144a8fc8d7)

Herdr 自己声明本机生成的 `gpui-kit.d.ts` 与 `herdr.d.ts` 是当前安装版本的事实来源，并且每次启动重写；本文因此优先引用本机这些定义和 shipped mod 源码。[`AGENTS.md:39-47`](/Users/bytedance/.config/herdr-app/AGENTS.md:39) 安装清单也记录了 Changes 的 shipped 文件哈希（`main.js: 10c3b0792f63b814`），可用于确认本文读取的是安装版文件，而非个人 clone。[`installed.json:6-9`](/Users/bytedance/.config/herdr-app/installed.json:6)

## 2. 当前 Changes 的精确数据与状态流

### 2.1 repo/machine 上下文如何选择

`location()` 每次构造 `{cwd,on}`：[源码 `main.js:5-11`](/Users/bytedance/.config/herdr-app/mods/changes/main.js:5)

1. 取当前 active space。
2. 如果 `focused().pane` 指向模型 pane，则从 `panes()` 找到它，并优先使用该 pane 的 live `cwd`。
3. 否则依次退回 `focused().cwd`、active space 的 `folder`。
4. 普通 pane 的 `on` 是 active space 的 `machine`。
5. 如果焦点是 layout terminal block（`focused().pane === null`），则从 `focused().terminal` 的 `machine/tN` 地址前缀推导远端 machine；本地为 `null`。

`key()` 只是上述对象的 JSON 字符串，并不含 space id、tab id、terminal address 或 agent address。因此 Changes 知道“从哪个 cwd/机器读 git”，**不知道“哪个 agent 写了这些改动”**。[`mods/changes/main.js:5-11`](/Users/bytedance/.config/herdr-app/mods/changes/main.js:5)

### 2.2 refresh 与 diff 生成

初始化立即 refresh，之后每 10 秒 refresh。[`mods/changes/main.js:35-48`](/Users/bytedance/.config/herdr-app/mods/changes/main.js:35) 本地 repo 还使用 `watchFolder(root)`；远端因为 `this.on` 为真而跳过 watcher，所以只依赖定时 refresh。[`mods/changes/main.js:50-61`](/Users/bytedance/.config/herdr-app/mods/changes/main.js:50)

refresh 的一方流程是：[源码 `main.js:63-113`](/Users/bytedance/.config/herdr-app/mods/changes/main.js:63)

```text
location()/key()
  ├─ context changed → 清空 root/files/open/rows/message/note/watch 等实例状态
  ├─ git rev-parse --show-toplevel
  ├─ git status --porcelain=v1 -z --no-renames --untracked-files=all
  ├─ git rev-parse --verify HEAD
  ├─ git diff [HEAD] --numstat（无 HEAD 时组合 cached + working tree）
  ├─ 生成前 1,000 个 changed-file 记录
  └─ load(open file)
```

读取 git 时显式加 `--no-optional-locks -c core.fsmonitor=false -c diff.autoRefreshIndex=false`，源码注释说明这样不会刷新/锁 index，也不会写 fsmonitor cookie，避免 watcher 自激循环。[`mods/changes/main.js:12-15`](/Users/bytedance/.config/herdr-app/mods/changes/main.js:12)

文件预览：[源码 `main.js:116-135`](/Users/bytedance/.config/herdr-app/mods/changes/main.js:116)

- 未跟踪/新文件：`readTextFile(root/path, {on})`，再在内存构造 `+` 行；最多读入预览的前 400,000 字符。
- 其他文件：执行 `git diff [HEAD] --no-ext-diff --no-textconv --no-color -- <path>`。
- 最终只保留前 1,500 行，每行最多 4,000 字符。
- `diffRows()` 只把文本行转为 `{kind, number, text}` 供虚拟列表渲染，没有稳定 hunk id，也没有 base blob/commit 身份。[`mods/changes/main.js:20-31`](/Users/bytedance/.config/herdr-app/mods/changes/main.js:20)

点击文件只切换 `this.open` 并异步重载预览，没有行级 click handler 或 comment state。[`mods/changes/main.js:142-152`](/Users/bytedance/.config/herdr-app/mods/changes/main.js:142)、[`mods/changes/main.js:191-206`](/Users/bytedance/.config/herdr-app/mods/changes/main.js:191)

### 2.3 唯一 mutation 是 commit，不是 remark submit

底部输入框的 placeholder 是 `Commit message`。提交条件是 message 非空、root 有效、当前不 busy/loading 且 context 未变；随后依次执行：

```text
git add -A
git commit -m <trimmed message>
```

即它会暂存**全部**改动后 commit，不是逐文件/逐 hunk 操作。[`mods/changes/main.js:154-169`](/Users/bytedance/.config/herdr-app/mods/changes/main.js:154) `busy` 时 refresh 直接返回，按钮显示 `Committing…`；finally 清 busy、refresh、重绘。[`mods/changes/main.js:63-65`](/Users/bytedance/.config/herdr-app/mods/changes/main.js:63)、[`mods/changes/main.js:178-210`](/Users/bytedance/.config/herdr-app/mods/changes/main.js:178)

### 2.4 当前到底持久化了什么

Changes panel 位于 main layout 的隐藏右栏 stack 中，仅作为 `{mod:"changes"}` block；manifest 只有 `{ "place": "none" }`。[`layouts/main.json:136-167`](/Users/bytedance/.config/herdr-app/layouts/main.json:136)、[`mods/changes/mod.json:1`](/Users/bytedance/.config/herdr-app/mods/changes/mod.json:1)

和 Changes remark 无关但容易混淆的持久化是：tabs mod 用自己的 `localStorage["panels"]` 记住每个 space 的右栏是关闭、Files 还是 Changes；`shared("workspace.panels")` 只决定欢迎页启用了哪些 panel。[`mods/tabs/main.js:30-37`](/Users/bytedance/.config/herdr-app/mods/tabs/main.js:30)、[`mods/tabs/main.js:62-88`](/Users/bytedance/.config/herdr-app/mods/tabs/main.js:62)、[`mods/tabs/main.js:131-152`](/Users/bytedance/.config/herdr-app/mods/tabs/main.js:131)

当前 Changes 自己：

- 没有 `localStorage`；
- 没有 `shared()` / `setShared()`；
- 没有 `writeTextFile()`；
- 没有 remark/comment/annotation collection；
- message/open/rows 等均是 View 实例字段，context 变化会清，app restart 会重新 init。

所以准确表述是：**当前没有 remark 可持久化；commit draft 也没有落盘持久化。**

## 3. 为什么 `herdr-app feedback` 不是 agent 回传路径

`herdr-app --help` 的确提供：

```text
herdr-app feedback <text>        draft feedback for the person to review and send
```

`herdr-app commands` 中相应 app 命令是 `app.feedback {message?, from?}`，描述为“Draft feedback for the person to review and send (from: person or agent).” 这里的 `from:"agent"` 只标记草稿来源，**不是收件人**。

安装源码证明了它的真正流向：

- `from === "agent"` 时仅显示 “Drafted by an agent: read it before sending”。[`frame/feedback/main.js:97-99`](/Users/bytedance/.config/herdr-app/frame/feedback/main.js:97)
- 表单标题是 “Send feedback”，成功文案是 “Thanks for helping us improve Herdr.”。[`frame/feedback/main.js:95-100`](/Users/bytedance/.config/herdr-app/frame/feedback/main.js:95)
- 用户可审阅将要发送的 exact JSON，可加最多三张截图；文案明确 “No logs or install ID”。[`frame/feedback/main.js:5-25`](/Users/bytedance/.config/herdr-app/frame/feedback/main.js:5)、[`frame/feedback/main.js:101-108`](/Users/bytedance/.config/herdr-app/frame/feedback/main.js:101)
- 只有点击 Send 才执行 `sendFeedback(body, shots)`；sending/blank/unavailable 会禁用按钮。[`frame/feedback/main.js:66-83`](/Users/bytedance/.config/herdr-app/frame/feedback/main.js:66)、[`frame/feedback/main.js:110-112`](/Users/bytedance/.config/herdr-app/frame/feedback/main.js:110)
- 生成 API 注释明确：feedback draft 的 sending “restricted to the app-owned feedback frame”。[`herdr.d.ts:366-376`](/Users/bytedance/.config/herdr-app/herdr.d.ts:366)
- 安装手册明确说 review window、最多三张截图、person 点击 Send 前绝不发送。[`AGENTS.md:667-672`](/Users/bytedance/.config/herdr-app/AGENTS.md:667)

`herdr-app --skill` 也把职责分开：app 只改变人看到的窗口；启动、读取、等待和 messaging agents/programs 使用 `hc`。因此 `herdr-app feedback` 适合“向 Herdr 报 bug/建议”，不适合 Changes review → coding agent，不能因为名字也叫 feedback 就复用。

## 4. coding-agent 消息的一方通道：`hc send`

本机 `hc send --help`：

```text
Paste text into a terminal and press Enter (waits for a person's unfinished draft)

Usage: hc send [OPTIONS] <TERMINAL> <TEXT>

Arguments:
  <TERMINAL>  The terminal: `t7`, a name, or `machine/t7`
  <TEXT>      Pasted, then submitted with Enter

Options:
      --force              Type even if the program is blocked
      --json               JSON output even in a terminal
      --if <STATUS>        Only type if the status is exactly this [idle, working]
      --wait               Then wait for the turn this send started
      --timeout <TIMEOUT>  With wait: seconds before it checks in
```

OpenRPC `hc schema` 对 `terminal.send` 的描述更精确：消息会等人发送/清除未完成 draft（距离最后按键最多 60 秒），否则等约 3 秒安静期；delivery 期间人的按键会被暂存，之后再交付；blocked 默认拒绝。schema 同时列出 `not_found`、`machine_unknown`、`finished`、`unavailable`、`blocked`、`status_mismatch`、`config`、`cancelled` 等失败类型。

### 4.1 必须正确理解 draft、busy 和 wait

- **draft 保护由 core 实现。** `hc --skill` 说明默认最多等待人最后一次按键后的 60 秒；`~/.config/herdr-core/config.toml` 的 `draft_wait` 可改，`0` 仍保留 quiet pause。新 UI 不应通过直接注入 terminal keys 绕过它。
- **plain `hc send` 不会因为 agent 正在 working 而自动等它空闲。** 它主要等 human draft/quiet，然后把文本 paste + submit。对正在工作的 agent，这通常是“steer/追加消息”，不是 durable queue。
- `--if idle` / `--if working` 是发送瞬间的 CAS 式状态门，状态不符返回 `status_mismatch`，适合避免 UI 检查后的竞态。它只接受 idle/working；done、blocked、未上报状态不能作为 `--if` 值。
- `--wait` 的含义是**先发送，再等待这次 send 启动的 turn 结束**；不是“先等当前 turn 结束再发送”。不要用它实现“排队到空闲”。
- `blocked` 表示 permission/question/auth 等需要人处理；plain send 拒绝。`hc --skill` 明确警告不要用 `--force` 绕过 permission decision。review UI 应显示屏幕/错误并让人处理，不应自动 force。

### 4.2 建议的 UI 发送语义

| target 状态 | 默认行为 | 可选显式行为 |
|---|---|---|
| `idle` | `hc send --json --if idle <addr> <text>` | 发送后把 remark 标为 sent；需要跟踪本轮才加 `--wait` |
| `working` | 不悄悄发送；显示 “Agent is working” | 用户明确选 “Steer now” 时用 `--if working`；选 “Send after turn” 时先异步 `hc wait`，再重新校验 target/context/status 后发送 |
| `done` | 视为可处理但没有 `--if done`；先重新读取 terminal，保留确认 | 用户确认后 plain send；若 Herdr 已查看使其变 idle，则走 idle 条件发送 |
| `blocked` | 保留 remark，显示原因，禁止自动发送 | 让人看 terminal 并决定；不要默认 `--force` |
| `error` / `finished` / `unavailable` / 找不到 | 保留 remark 和原 target，标记失败 | picker 让用户显式改投；绝不按 cwd 自动换 agent |
| 未报告 agent status | 不做 idle 推断 | 仅在用户确认该 terminal 可接收时 plain send |

“Send after turn” 若实现，必须是可取消的异步任务，并处理 `hc wait` 的 timeout（只是 check-in，不是失败）、blocked/error/exit、machine disconnect；每次 wake 都应重新读取，而不是无限 blind retry。

## 5. 如何解析“对应 coding agent”

### 5.1 一方数据模型能告诉什么

`AgentInfo` 已提供 address、pane、space、space_name、tab、tab_name、status、app、title 等字段；`agents()` 是所有已报告 status 的 agent，并按 space/tab/pane 顺序实时更新。[`herdr.d.ts:169-193`](/Users/bytedance/.config/herdr-app/herdr.d.ts:169)

`terminals()` 则暴露 core terminal 的 address、parent、labels、state、status/report 等原始事实；`focused()` 暴露当前 window context 的 space/tab/pane/terminal/cwd。[`herdr.d.ts:240-269`](/Users/bytedance/.config/herdr-app/herdr.d.ts:240) remote address 在 app 中是 `machine/tN`。

Herdr 的 pane 归属靠 core labels：

```text
herdr.space=<space-id>
herdr.tab=<tab-id>
```

Herdr 自己启动的 terminal 会带这些 labels；手工 `hc run --keep --label ...` 也可被收进相应 space/tab。[`AGENTS.md:139-152`](/Users/bytedance/.config/herdr-app/AGENTS.md:139) 但这些 labels 只表达**放在哪个 space/tab**，不表达“谁写了某个文件/行”。同一个 tab 可以有多个 agent，多个 space 也可以打开同一个 repo，所以 cwd/labels 都不能证明作者身份。

### 5.2 安全的 target capture / picker 规则

创建第一条 remark 时就捕获 target，不要到最后点击 Send 时才看“当前焦点”：

1. 保存 Changes 当前 context：`machine`、repo `root`、active `space.id`、active `tab.id`。
2. 读取 `focused().terminal`。仅当它也是当前 space/tab 中的一个 live `agents()` entry 时，才可作为高优先候选；不要把任意 shell 当 coding agent。
3. 取 `agents().filter(a => a.space === space.id && a.tab === tab.id)`：
   - 0 个：显示 picker 的全 space agent 或要求用户选择，不按 cwd 猜。
   - 1 个：可以预选，但 UI 仍显示 address/app/title/status。
   - 多个：必须 picker；不要取数组第一个，也不要取最近变更者当“作者”。
4. sub-agent 可能只存在于 `terminals()`，有 `parent` 且没有 pane；如果产品要允许投给 sub-agent，必须把它们作为显式 picker 项，并展示 parent chain。默认更安全的是选 tab 的主 coding agent。
5. 一旦选定，remark 记录完整 `terminal.address`。发送前用这个地址重查；焦点/active tab 后来变化不应改变收件人。

如果业务确实需要自动知道“谁负责这批 review”，应在启动/分配工作时加自定义 label（例如 `review.owner=<review-id>`）或在 remark session 中显式绑定 address。core schema 说明 labels 是 free-form、从不解释；它们适合稳定关联，但需要产品自己定义生命周期。不要把 `herdr.space/tab` 误当 ownership。

### 5.3 local/remote 地址与 labels 的归一化

- 本地 agent address：`t7`。
- 远端 agent address：`vps/t7`；`hc get/read/send/wait` 都使用完整地址。`hc run --on vps` 的 help 也明确返回 `machine/t7`。
- app 侧 remote space/tab/pane id 会带 `machine/` 前缀；**在那台远端机器写 `herdr.space` / `herdr.tab` label 时要去掉该 machine 前缀**，因为 label 中使用该 core 的本地 id。[`AGENTS.md:139-145`](/Users/bytedance/.config/herdr-app/AGENTS.md:139)、[`herdr.d.ts:93-97`](/Users/bytedance/.config/herdr-app/herdr.d.ts:93)
- 新 mod 应优先使用 `agents().address` 直接送给本地 `hc()`：例如 `hc(["send","--json",address,text])`。不要把 `vps/t7` 错拆成 `t7` 后交给本地 core，也不要把带 `vps/` 的 app id 原样写进远端 membership label。
- remote send 使用本机 core 已添加的 machine connection；`hc --skill` 说明 added-machine send 会在线路存活时继续等待 draft。连接断开/unknown/unavailable 时保留 remark，交给用户 retry。

## 6. 推荐 remark 数据模型与持久化

最小但足以抗 diff 漂移、target 漂移和失败重试的模型：

```ts
type ReviewSession = {
  id: string;
  context: {
    machine: string | null;      // null local
    repoRoot: string;
    spaceId: string;
    tabId: string;
    baseHead: string | null;     // remark 创建时 git rev-parse HEAD
    worktreeFingerprint: string; // 可由 diff/文件状态摘要生成
  };
  target: {
    address: string;             // t7 或 machine/t7，捕获后不随焦点改变
    app: string | null;
    title: string;
    selectedBy: "focused" | "only-candidate" | "person";
  } | null;
  remarks: Array<{
    id: string;
    file: string;                // repo-relative
    side: "old" | "new" | "file";
    oldLine: number | null;
    newLine: number | null;
    hunkHeader: string | null;
    anchorBefore: string[];      // 少量上下文，避免单靠行号
    anchorLine: string | null;
    anchorAfter: string[];
    text: string;
    state: "draft" | "ready" | "sending" | "sent" | "failed";
    createdAt: number;
    sentAt: number | null;
    error: { kind: string; message: string } | null;
  }>;
};
```

关键点：

- 行号会随 agent 后续编辑漂移，至少保存 file + side + old/new line + hunk header + 周边文本；`baseHead` 与 worktree fingerprint 用于提示 “diff changed since review”，而不是静默把旧 remark 套到新行。
- target address 属于 review session/批次；若用户改投，记录显式操作，不自动覆盖历史 target。
- `sending` 不能只存在内存。启动恢复时把遗留 `sending` 降级为 `failed/unknown-delivery`，先让用户 `hc read/get` 核对，再重发；因为崩溃发生在 core 已 paste 而 UI 未写 sent 之间时，盲重发会重复。
- 发送失败不删除 remark。修正 target、恢复连接或 agent idle 后可 retry。

### 6.1 存在哪里

Herdr 提供三个相关一方机制：

1. `localStorage`：每个 mod copy 的持久 key-value，写后后台落盘；值是字符串，需 `JSON.stringify/parse`，必要时 `await localStorage.flush()` 确认到盘。[`gpui-kit.d.ts:20596-20637`](/Users/bytedance/.config/herdr-app/gpui-kit.d.ts:20596)、[`AGENTS.md:973-980`](/Users/bytedance/.config/herdr-app/AGENTS.md:973)
2. `shared()/setShared()`：所有 mod 可见且持久化；更适合小型共享 UI 选择，不适合大量 remark。shared state 后台原子保存但 latest change wins、无 merge，多 copy 并发编辑容易覆盖。[`herdr.d.ts:445-449`](/Users/bytedance/.config/herdr-app/herdr.d.ts:445)、[`AGENTS.md:85-91`](/Users/bytedance/.config/herdr-app/AGENTS.md:85)
3. `writeTextFile(path,text,expected)`：仅本机、compare-and-swap 式 replace；可用于 app home 下独立 review JSON，但需自行处理 schema/version/并发，不能直接写远端。[`herdr.d.ts:27-32`](/Users/bytedance/.config/herdr-app/herdr.d.ts:27)

推荐顺序：单一 Changes copy 的 MVP 用 `localStorage`，按 `machine + repoRoot` 分 session；如果跨多个 Changes copy/window 共享或 remarks 很大，使用 app home 下独立版本化 JSON + `expected` CAS。除非用户明确要求，不要在被 review 的 repo 内生成 remark 文件或污染 git status。

## 7. 推荐发送格式与状态机

### 7.1 文本格式

`hc send` 是终端文本通道，不是结构化 diff-comment API。因此建议生成一次自包含消息，而不是每条 remark 单独 send：

```text
Changes review for <repo> at HEAD <sha>
Target context: <space> / <tab>

1. path/to/file.ts:new:42
   Hunk: @@ -38,6 +38,9 @@
   Anchor: const result = ...
   Remark: Handle the null case here and add a regression test.

2. path/to/other.ts:file
   Remark: Please keep this generated file out of the commit.

Please address these remarks, then report what changed and any disagreement.
```

长 review 可先落到 app-home/repo 中用户可访问的 Markdown 文件，再 `hc send` 文件路径和摘要；远端 agent 则需用 `hc put <machine/tN> <file>` 或在远端写入，不能只发本机路径。

### 7.2 状态机

```text
draft ──Complete review──> ready
ready ──validate target/context──> sending
sending ──SendResult accepted──> sent
sending ──status/network/target error──> failed
failed ──user retry/re-target──> ready
```

实现要求：

1. `Complete review` 只冻结/确认 remark 集合，不等于已送达。
2. 进入 sending 前持久化完整 payload、target 和 attempt id。
3. 调用 `hc(["send", "--json", ...])`，解析结构化结果/错误；不要从 stdout 文案猜成功。
4. 只有 send 已被 core 接受才标 sent。`--wait` 若超时，send 可能已成功但 agent turn 仍在运行；把 timeout 当进度 check-in，不要重发。
5. context 已改变时可以发送旧 review，但 UI 必须显示 stale 警告；不得偷偷重锚到当前 diff。
6. target 已结束/被替换时必须 picker。kept terminal 丢失后会以**同地址 shell**恢复，原 agent 不会重启；因此“地址仍存在”也不等于 coding agent 仍在，发送前还要检查 `program.agent`/reported status/foreground。[`AGENTS.md:128-137`](/Users/bytedance/.config/herdr-app/AGENTS.md:128)

## 8. 实施选项与建议

### 选项 A：现在就用的人工安全流程（零代码）

1. `herdr-app ls` 找到 review 所在 space/tab 中的 terminal；同 tab 多个 agent 时人工确认。
2. `hc get --json <address>` 核对 `state`、status、foreground、cwd、labels；remote 使用完整 `machine/tN`。
3. idle 时：`hc send --json --if idle <address> '<review>'`。
4. working 时决定是明确 steer，还是 `hc wait <address>` 后重新 get/send；不要把 `--wait` 误当发送前排队。
5. blocked 时 `hc read <address>` 查看问题并让人决定，不默认 `--force`。

优点是无需改 shipped UI；缺点是 remark 没有 UI 草稿/锚点/失败持久化。

### 选项 B：clone Changes，加入完整人审后发送（推荐产品化方向）

Herdr 的 shipped mods 每次启动会被替换，官方要求先 `mod.clone`，再让个人 layout 指向 clone；不能直接改 `mods/changes`。[`AGENTS.md:188-211`](/Users/bytedance/.config/herdr-app/AGENTS.md:188)

在 clone 中加入：

- diff row/hunk 的 Add remark UI；
- durable session model；
- target capture + multi-agent picker；
- Complete review 预览窗口（展示 exact outgoing text 和 target）；
- idle/working/blocked 状态与明确操作；
- `hc()` 结构化发送、错误保留、retry/re-target；
- remote address/long-review file transfer 处理。

这是最符合 Herdr 数据模型、也最少误投的方案。

### 选项 C：独立 review mod/pane

不改 diff renderer，建立一个独立 review mod，读取 Changes 同一 repo 的 diff 并管理 remarks/target。隔离性更好、升级冲突更小，但需要重复 diff/anchor 逻辑，且必须显式把 repo/machine/space/tab 作为 props 传入，不能依赖发送时焦点。

## 9. 风险清单与验收条件

实现前应把以下条件做成测试/验收项：

- 同 repo 多 space、多 tab、多 agent 时不会自动误投。
- 切换 space/tab/focus 后，已建 review 的 target 不变。
- remote target 始终以 `machine/tN` 发送；label 归一化不会混用 app 前缀。
- app 重启后 remarks、target、failed attempt 仍在。
- diff/HEAD 改变后显示 stale，不静默移动行锚点。
- working target 不被当作“已排队”；blocked 不自动 force。
- 人正在 terminal 输入 draft 时由 core 等待，不直接 keys 注入。
- network/machine unknown、terminal finished、status mismatch、send timeout 都保留 payload，可审阅后 retry。
- crash 位于“core 已接收、UI 未记 sent”的窗口时不会自动重复投递。
- kept terminal 恢复为 shell 时不会因为地址相同而误当原 coding agent。
- `herdr-app feedback` 永远不作为 coding-agent route。

## 10. 最终建议

短期使用选项 A；产品化采用选项 B。核心约束可以浓缩为：

> **remark 属于一个固定 diff context，消息属于一个显式 terminal address；space/tab/cwd 只产生候选，不证明 ownership。人确认 target 与 outgoing text，core 负责 draft/blocked 安全，UI 负责持久化、竞态校验和失败不丢。**

这既复用了 Herdr 已有的一方能力，也没有虚构当前 Changes 已具备的 annotation、persistence 或 submit-to-agent API。
