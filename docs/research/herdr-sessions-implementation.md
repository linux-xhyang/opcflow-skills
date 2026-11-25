# Sessions 功能补齐交付记录

日期：2026-11-19。实现依据：[hopback 调研](herdr-hopback-session-comparison.md)。

## 已实现

- Sessions 数据路径改为 Rust `herdr-sessions`；静态复用 hopback `a9e57b60388512bd53329a9ecb9e39fc665aa24a` 库，不要求运行时 Python 或单独安装 hb。
- TRAE 使用短生命周期官方 app-server `thread/list`，按逻辑 UUID 分页；官方名称、preview、归档及删除保护保持独立。
- 其他 15 类 agent 使用专用解析和 SQLite 搜索；Codex ID/cwd/message/session_index 标题与 CODEX_HOME 已覆盖。
- 当前 Space/当前 Host 范围先过滤、后分页；每页 60 条，支持加载更多。
- 主机和 agent 共同参与会话身份；恢复先匹配已开 terminal，异步恢复固定原 host，选择最具体的 Space 或新建源 host Space。
- 本机/远端会话 pin、显示别名、hide；本机 TRAE 官方归档/删除、受管 JSONL 回收。
- 键盘选择、复制命令、Continue 当前/父目录、原生及 Claude↔Codex Fork 预览与结果重试。
- helper OS 文件锁与进程组截止时间；查询/写操作串行，页面 generation 防止迟到结果覆盖。
- 独立 helper 构建/安装及 Sessions UI 部署脚本；源依赖/许可证、平台 SHA256、旧二进制回退与快捷键冲突保留。

## 安装状态

| 目标 | 产物 / 验证 |
| --- | --- |
| 本机 macOS arm64 | `/Users/bytedance/.local/bin/herdr-sessions`，version 0.1.2，schema_version 1，probe `python:false` |
| remote `yun-pc`，Linux x86_64 | `/home/yun/.local/bin/herdr-sessions`，同版本/协议，remote helper probe 成功 |
| Sessions UI | 已部署已有 Sessions 链接和新增 `sessions-continue`；`⌘⇧H` 原入口、`⌘⇧.` 新入口 |

构建后与安装后的哈希一致：

```text
macOS arm64  a67d237ae680c133c7f1f513d27c7249580de3dccf6e7f7d0233e06716cc9cf2
Linux x86_64 035c005cc09f6f37e8943348458657eedfffda51e998316d3f3fd32af9551de2
```

本机使用临时 Rust 1.100.0 工具链构建；远端使用已有 Rust 1.97.0。平台产物位于
`config/herdr-mod/sessions/bin/`，按 `.gitignore` 排除；Cargo.lock 纳入源码。

## 验证结果

- JavaScript 行为/部署测试：30/30。覆盖 host/agent 同 ID、旧结果、已有 terminal 跳转、目录检查、分页、超时队列、Fork 打开失败重试、快捷键冲突、dry-run，以及目录选择面板的输入/候选列表/父目录回退/显式恢复。
- Rust 单元及进程级合同测试：27/27，本机和 remote Linux 都通过。覆盖 TRAE 500 条之后的项目会话、重复逻辑 ID、官方 UUID 删除、Codex 自定义 home/全文、回收后不再索引、元数据与官方归档区别、断线缓存、Continue 精确目录排序、Fork 幂等、统一采集格式和索引、query 不调用 source adapter、整理状态迁移和未变化记录不重建 FTS。
- 保留的 Python scanner/包装回归：21/21；Python 属于测试工具，产品 mod 不执行 scanner。
- `herdr-app check`：Sessions 和 Continue 均通过。
- 真实读取快照：本机全 host 24 条、remote 全 host 205 条，warnings 均为空。读取验证首先使用临时索引，部署后实际 UI 使用各 host 默认索引。
- 实际 UI：本机当前 Space 8 条，remote 当前 Space 4 条；远端路径/按钮及 host 文案正确，Herdr `errors:[]`。
- 管理和 Fork 副作用在隔离 HOME/索引/官方假服务与日志 fixture 中验证；实机会话验证为列表读取和 UI 显示。
- UI 检查后恢复了原 `opcflow` Space、原 tab，收起测试 overlay。

截图： [本机面板](/tmp/opcflow-sessions-ui.png)、[remote 面板](/tmp/opcflow-sessions-remote-ui.png)。

## 保留的边界

1. TRAE 搜索官方名称/preview/ID；没有实现 TRAE 全文或跨 agent Fork。
2. 已打开检测依赖 label 或恢复 argv。只有 `traex` 等启动参数、没有 session label 的历史 terminal 无法可靠对应具体逻辑会话；这需要 CLI/Core 提供 ID。
3. native 管理仅本机，且保护已识别的运行会话；remote 元数据操作和 Fork 独立受 capability 控制。
4. 支持范围已验证 macOS arm64 + Linux x86_64。Windows 和其他 CPU 目标需另行认证。
5. Continue 的两个共享 JS 模块是源副本，包装测试验证与 Sessions 完全一致。

使用和回退说明见 [Sessions README](../../config/herdr-mod/sessions/README.md)。

## Continue 交互修正

此前 Continue 入口直接请求最近会话并自动恢复，render 只有等待/错误文字，没有输入框或候选行。
根据用户反馈已改为可搜索的目录会话选择面板：当前目录无候选时回退父目录，显示所选目录与 machine，
输入搜索会话，按 Enter 或点击“恢复”才启动。Sessions 的按钮也打开同一个面板。
回归测试先复现 `Continue must render an editable search input: 0 !== 1`，修正后全部通过。
本机面板确认显示输入框和 8 条候选，截图：[目录选择面板](/tmp/opcflow-continue-picker-local.png)。
remote `yun-pc` 面板确认显示输入框和 3 条当前目录候选，截图：[远端目录选择面板](/tmp/opcflow-continue-picker-remote.png)；Herdr 错误列表为空。

## Adapter 统一

0.1.1 仅统一接口，Claude 和 TRAE 的实际调用、缓存和查询路径仍分开，之前的架构结论有误。
0.1.2 已将 16 个 AgentAdapter 纳入共同 HopbackAdapter；scan/parse 返回统一 IndexedSession，
全部进入 sessions.db，后端统一 query/FTS 与 pin/rename/hide，不再在各源缓存上搜索后拼接。
原生归档/删除和 Fork 的文件/RPC差异由 agent 适配，公共 Fork 日志独立为 operations.db。
旧缓存与整理状态导入保留。更新后真实读取本机 24 条、remote 212 条，warnings 为空。
接口与 TraeAdapter 的具体调用路径见 [架构说明](herdr-sessions-adapter-architecture.md)。
