# 选中文件路径 → 右键在 Emacs 打开

个人终端右键菜单，保留原菜单操作，增加“在 Emacs 打开选中路径”。
在 `emacs-main` 布局中选中路径后右键。Trae 等接管鼠标的 TUI 必须**按住 Shift 拖选**，
让 Herdr 获取所选文本；如果程序也接管了右键，使用 Shift+右键。
TUI 自己显示的选择不会发布为 Herdr selection，菜单无法读取它。
支持本机文本选择及远端路径，前端选择读取适配器目前支持 macOS。

## 打开规则

- 绝对路径：在右键目标机器上解析、校验，通过本机现有 Emacs 打开。远端采用显式 SSH alias → TRAMP。
- 相对路径、`./`、`../`、裸文件名：绑定右键目标 terminal，使用菜单打开时查询到的前台 cwd。
  先显示解析后的完整路径，点击“打开”后执行。前台 cwd 无法确认时拒绝使用启动目录猜测，要求绝对路径。
- 使用系统 `realpath -e -- path` 解析，保留真实符号链接与 `..` 语义。所用机器必须有 `realpath`；Mac 当前使用 Coreutils，`yun-pc` 使用 `/usr/bin/realpath`。
- 支持 `:line`、`:line:column`、行范围、file URI、空格和 Unicode。file URI 不生成行列。
- 跨行选择只使用选中的文本，尝试直接拼接及空格拼接；只有一个实际文件匹配时才打开，两个文件都匹配则拒绝猜测。
- 文件不存在、选择是目录、协议不支持、选中内容不是完整路径时显示错误，不换目录搜索同名文件。

历史输出中的相对路径可能对应旧目录，无法从路径本身确定旧 cwd；确认页显示的是右键时的当前前台 cwd。
若该目录不符合输出时的环境，应重新选择绝对路径。

## 选择与上下文

菜单以 `props().target.terminal` 为目标，并核对这个 terminal 的 selection；不使用全局 active space 推测来源。
读取的是 GUI 的实际选择，因此支持用户正在查看的旧输出，不依赖 Core 当前屏幕或历史窗口。
macOS 适配器用固定 JXA 程序触发目标终端复制，在进程内保留全部剪贴板 item/type 数据，读取选中文本后恢复。
旧剪贴板内容不会写入文件或输出到日志；文本和富文本恢复已通过实机验证。
远端文件和目录始终以独立 argv 传入，未插入 shell 或 Elisp。客户端复用现有 server，不启动新的 Emacs。

## 共享与部署

`emacs-editor/` 是 `emacs-terminal-link` 编辑器策略的生成包，满足 Herdr 的 mod 导入目录限制。
修改编辑器源文件或 `remote-targets.js` 后执行：

```bash
sh config/herdr-mod/emacs-terminal-link/sync-editor.sh
```

`deploy-herdr.sh` 自动同步。个人布局 root 配置 `"terminal_menu": "emacs-terminal-menu"`。
本 mod 已链接到 `~/.config/herdr-app/mods/emacs-terminal-menu`，安装版 check 通过。

```bash
npm test --prefix config/herdr-mod/emacs-terminal-menu
herdr-app check ~/.config/herdr-app/mods/emacs-terminal-menu
```

12 项选择/解析/注册回归通过，包括真实文件系统的 symlink/`..`、换行歧义、目标机器固定、相对路径取消、同目标焦点选择及无选择提示。
已使用 t1 的真实 `BBQSurfaceTexture.cpp` 验证跨行绝对路径和基于其前台 cwd 的相对路径，两者都通过共享 opener 在本机 TRAMP buffer 打开到第 328 行。
2026-11-25 用户在 `yun-pc/t1` 按住 Shift 拖选跨行绝对路径后，通过右键菜单确认本机现有 Emacs 正常打开 `route-workplace.md`。
GUI 的真实选择 → 菜单 → Emacs 全链路验证通过。

macOS 原生剪贴板测试可显式执行，覆盖复制成功和复制后抛错时的文本/富文本恢复：

```bash
HERDR_MACOS_CLIPBOARD_TESTS=1 node --test config/herdr-mod/emacs-terminal-menu/clipboard.test.mjs
```

默认 Node 回归跳过这两个系统测试；测试保护层独立保留并恢复原剪贴板，不输出原内容。
