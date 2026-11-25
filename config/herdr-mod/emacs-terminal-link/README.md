# 终端文件链接 → 本机现有 Emacs

框架路径、与 Files 侧栏的差异及 remote machine/TRAMP 适配方案见
[架构文档](../../../docs/research/herdr-emacs-terminal-link-architecture.md)。本机及已配置远端的代码、Markdown、配置与文本均由本机现有 Emacs 打开；远端通过 TRAMP 访问原文件。

接管 `emacs-main` 布局中本机 terminal 的文本/代码文件链接点击（macOS Cmd-click、其他平台 Ctrl-click）。
使用 Herdr 已验证的 `link.path` 与解析后的行/列信息，通过独立 argv 调用：

```bash
emacsclient --no-wait --timeout=3 --alternate-editor=/usr/bin/false -- +88:7 /absolute/code.cpp
```

不传 create-frame，文件请求交给现有 Emacs server；如果 server 不存在，备用程序 false 会直接失败，
而不是创建新的 Emacs。命令失败会使 Herdr 显示错误，阻止继续回退系统 opener。

- 接管常见代码、shader、Markdown、配置、日志和文本类型。
- HTML、图片、PDF 等继续交给系统默认应用。
- 远端代码先在来源 machine 校验，再通过本机 emacsclient 打开 TRAMP 路径，保留行列。
- 远端 Markdown 与代码共用 TRAMP，不下载本机快照。
- 带空格/引号/Unicode 的路径不经过 shell 拼接；行列只接受有效的正整数。
- 文件移除或非普通文件时不会发送客户端请求；目录继续走原有处理。

部署：将本目录链接到 `~/.config/herdr-app/mods/emacs-terminal-link`，并在个人 layout 的 root.link_handlers
中注册 `emacs-terminal-link`。仓库的 `deploy-herdr.sh` 会自动链接此 mod；其余部署逻辑独立。

只部署此处理器（仓库 layout 已加入对应条目）可执行：

```bash
ln -s /Users/bytedance/src/opcflow/config/herdr-mod/emacs-terminal-link ~/.config/herdr-app/mods/emacs-terminal-link
herdr-app check ~/.config/herdr-app/mods/emacs-terminal-link
```

用户已手动安装并运行 Herdr check，结果通过；当前 emacs-main 的 link_handlers 已启用此处理器。
2026-11-25 用户在 t2k 实际 Cmd-click 确认：原有 Emacs 正常打开本机文件并跳到对应行。
Emacs server PID 为 55997，客户端连接正常。本次终端链接路由与实际文件打开验证完成。

验证：

```bash
npm test --prefix config/herdr-mod/emacs-terminal-link
herdr-app check config/herdr-mod/emacs-terminal-link
```

Files 侧栏原本就使用 emacsclient；本 mod 补的是 terminal 链接路径。EDITOR 环境变量不会配置 Herdr
的系统文件 opener。当前 Emacs PID 55997 能响应客户端，说明本例客户端和 server 的连接本身正常。

## 远端配置与执行路径

`remote-targets.js` 明确映射 Herdr machine 到 SSH alias，目前已配置 `yun-pc → ssh:yun-pc`。
新增机器需先核对 SSH alias 和 Core 访问同一个文件系统，再添加 `{method: "ssh", host: "alias"}`。
未配置机器会提示缺少映射，不会把 display name 自动当成 SSH host。

远端请求示例：

```bash
emacsclient --no-wait --timeout=3 --alternate-editor=/usr/bin/false -- +88:7 /ssh:yun-pc:/absolute/code.cpp
```

文件校验用远端 `/usr/bin/test -f`；客户端在本机执行，不把远端 cwd 传给本机进程。
本机 exec 预算 5 秒，TRAMP 请求预算 25 秒；首次认证可能需要在 Emacs 中完成。
`--no-wait` 不保证首次连接和文件加载瞬间完成；请求超时后，应检查 Emacs 的 TRAMP 提示再重试。

`editor.js`/`editor-host.js` 提供共享 `openFile` 策略。Herdr 限制 mod 导入范围，Files 和 `emacs-terminal-menu` 使用其 `emacs-editor/` 生成副本。
修改这两个源文件或 `remote-targets.js` 后执行 `sh config/herdr-mod/emacs-terminal-link/sync-editor.sh`；
部署脚本也会同步，回归测试检查副本一致性。三个文件入口都连接本机 server，Markdown 共用 Emacs/TRAMP。
终端相对代码路径支持 `..`；优先查询原点击 terminal 的已验证前台 cwd，再回退点击 cwd 和同 machine 的 space folder。
例如 `yun-pc/t1` 的启动 cwd 为 `/home/yun`，但前台 Trae 在 worktree 中，必须按 worktree 解析。
文件不存在时报错，不搜索其他目录的同名文件。

Herdr 0.1.18 原生跨行检测不能完整识别 TUI 手动折行的远端路径，裸文件名也不会触发 handler。
曾尝试从 Core 最近屏幕恢复片段，但用户实际点击时 Core 只返回当前 43 行，未包含 GUI 中查看的旧路径；该猜测方案已移除。
这些场景请明确选中完整路径，右键选择“在 Emacs 打开选中路径”，见
[右键菜单说明](../emacs-terminal-menu/README.md)。相对路径会先显示目标 terminal 的前台 cwd 和实际解析结果。
这个入口使用 GUI 的真实选择，支持跨行文本和裸文件名，不依赖 Cmd-hover 或 Core 历史窗口。
