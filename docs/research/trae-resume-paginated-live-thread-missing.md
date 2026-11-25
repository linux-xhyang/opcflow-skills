# TRAE 恢复失败：分页前 live history flush 找不到 thread

日期：2026-11-19。目标逻辑 UUID：`01a1eda6-5989-7453-9386-82f9fbb027d7`。

## 结论与置信度

直接失败点位于 TRAE TUI/app-server 的运行态线程处理：恢复时调用 `thread/turns/list`，
在读取持久化分页前执行 live history flush，这一步找不到目标 runtime thread，返回 -32603。

高置信度属于线程生命周期/恢复状态问题。共享 daemon 的残留线程状态或恢复注册顺序错误是主要怀疑方向。
目前没有对应 TRAE 内部源码/运行栈，也没有取得共享 daemon 的 loaded list，尚不能锁定具体缓存或函数缺陷。
`agent loop died unexpectedly` 是两次事件中共同的先行失败；导致 agent loop 死亡的最初原因尚未确定。

## 时间线（UTC+8）

| 时间 | 事件 | 证据 |
| --- | --- | --- |
| 11-19 09:51:12 | 另一 thread `01a1ee94-2c7c-7c41-a622-674402d31ed0` turn/start 报 agent loop died unexpectedly | traecli-tui.log:392025 |
| 09:54:43 / 09:55:00 | 该 thread 恢复在 live history flush 报 thread not found | 392039 / 392043 |
| 14:45:16 | 目标 `01a1eda6...` turn/start 报 agent loop died unexpectedly | 430229 |
| 14:45:45 / 14:46:18 | 目标两次恢复均在分页前 live history flush 报 thread not found | 430238 / 430253 |

## 已核实

- 文件存在，大小 9,322,300 字节；1124 行 JSON 全部可解析，ordinal 为 0..1123 连续，末尾有换行。
- session_meta.id 和 session_id 都是目标逻辑 UUID；SQLite threads.id 和 rollout_path 与之匹配。
- 文件模式为 paginated/canonical_v1，ordinal 从 0 开始，history_base 为空，has_additional_history=0。
- 文件名后缀 `01a1eda7...` 出现在官方页 cursor 的 physicalThreadId 中；它是物理历史标识，不是要替换的逻辑 thread ID。
- 历史保存版本是 0.216.0-alpha.4；当前 CLI 与运行 daemon 都是 0.216.0-alpha.6。
- 独立短生命周期 app-server 的 loaded list 为空，thread/read 返回目标正确路径与 notLoaded 状态。
- 在该独立服务中，两个失败 UUID 的 thread/turns/list 都能读取最近一页。
- 目标 summary、summaryWithRawReasoning、full 视图均成功（1 turn，分别 2/26/29 items）。
  另一 thread 三种视图也成功（1 turn，分别 2/28/37 items）。这是最近页验证，不代表遍历所有历史页。
- 共享 daemon proxy 的 initialize 在默认 socket 和 daemon 报告的明确 socket 上均未完成；
  因而没有拿到该服务的 loaded 状态，不能单凭 proxy 握手超时就断定整个 daemon 挂死。

Sessions 传的是官方逻辑 UUID，并未把物理 JSONL 路径或后缀 UUID 当成 resume ID。
错误已进入 TRAE TUI 自身的 transcript paging，文件与只读分页都正常，因此本次不能归因为 Sessions 列表适配或删除历史。

## 建议处理

优先尝试绕过共享 daemon：

```bash
traecli resume --no-daemon 01a1eda6-5989-7453-9386-82f9fbb027d7
```

当前版本的 --help 确认 --no-daemon 会使用 embedded server，不探测/启动共享后台 server。
独立 server 的三个页视图已验证成功，但本次未启动交互式 TUI 实际恢复，所以该命令是有证据支持的绕行方案，尚未做完整恢复认证。

若独立 TUI 可恢复而默认模式失败，进一步确认共享服务状态问题。需在活跃任务处理完后再考虑 daemon restart；
它影响共用服务中的运行会话。本次诊断仅读取历史与状态，没有执行 turn/start、thread/resume、重启、归档或删除。

不建议修改 SQLite 的 ID/history_mode、改文件名或删除后缀来绕过：现有索引和历史身份已被官方只读接口验证一致。

## 可复核位置

- [目标错误日志](/Users/bytedance/.trae/cli/log/traecli-tui.log:430238)
- [先行 agent loop 死亡](/Users/bytedance/.trae/cli/log/traecli-tui.log:430229)
- [另一 thread 的相同先行失败](/Users/bytedance/.trae/cli/log/traecli-tui.log:392025)
- [只读完整/摘要页验证脚本](/tmp/opcflow-full-page-probe.py)
- [页验证结果](/tmp/opcflow-full-page-probe-result.json)

## 用户随后启动后的实际状态

用户告知已经启动后，只读检查现有 Herdr terminal `t2b`：目标 session label 与逻辑 UUID 一致，
TUI 已显示此前历史（最后完成内容为 11-18 20:36），输入框中保留用户的新草稿，Herdr errors 为空。
日志未出现新的同类 transcript 分页恢复错误；15:01:53 有 shell snapshot 语法错误记录，但会话页面已正常加载。

当前前台报告 argv 为 `traecli resume <UUID>`，未显示 --no-daemon。
因此，本次实际恢复成功不能归因于“已经验证 --no-daemon 绕行成功”；它仅证明当前重试已能恢复页面。
本次检查没有再创建 tab 或发送测试消息，后续 turn/start 是否成功尚未验证。

## 用户澄清的操作顺序及后续核对

用户明确说明：先在普通终端以 `--no-daemon` 恢复一次，再从 Herdr Sessions 用默认模式恢复，随后正常。
这修正了前一节“无法确认是否使用过隔离模式”的信息：隔离恢复是先行操作，后面的 Herdr 恢复仍为默认模式。

进一步只读核对：

- 目标唯一 CLI 进程为 `traecli resume <UUID>`，没有 --no-daemon；独立 no-daemon 实例当前没有继续运行。
- SQLite rollout_path 与故障时完全一致，没有指向新片段；逻辑 UUID、history_mode、cli_version 元数据不变。
- 原文件前 9,322,300 字节 SHA256 与故障时一致；原历史没有被改写。
- 新内容首先是 15:01:53 和 15:02:24 的 thread_settings_applied（ordinal 1124/1125），
  随后 15:10:40 出现 task_started。默认恢复已不仅能显示页面，也已接受后续新轮次。

可以确认“独立恢复一次 → 再用默认方式恢复”是本例有效绕行步骤，且后续不依赖独立实例保持运行。
更准确地将故障归到恢复生命周期/状态初始化，而不是历史文件损坏或索引指向错误。
独立恢复是否通过配置重应用、持久化状态刷新或 daemon 缓存失效解除阻塞，仍需内部源码/服务状态证据区分。

### 线程设置的实际变化

新旧 thread_settings_applied 比较发现恰好两个字段变化：

| 字段 | 故障前最后快照（ordinal 1123） | no-daemon 首次恢复（1124）与后续普通恢复（1125） |
| --- | --- | --- |
| approvals_reviewer | guardian_subagent | user |
| active_permission_profile | {"id":":workspace"} | null |

因此先行独立恢复确实重新应用并持久化了当前启动的审批/权限设置，后续默认恢复继续使用这组设置。
旧审批/权限快照兼容、运行态重建与共享服务缓存失效仍是需要区分的候选原因；没有进行将旧字段恢复回去的控制变量试验。
不能把这次恢复成功单独归因为 daemon 缓存，或断言 guardian_subagent 本身无效（文档仍说明它是兼容别名）。
