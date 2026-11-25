# emacs-files

Herdr 内置 Files mod 的用户自有变体。目录浏览行为保持不变，普通文件单击按以下
策略打开：

- 本机文件：连接本机现有 Emacs，server 不可用时直接报错；
- 远端普通文件（含 Markdown）：本机 emacsclient 打开 TRAMP 路径，保存时写回远端原文件。

`emacsclient` 调用为：

```text
emacsclient --no-wait --timeout=3 --alternate-editor=/usr/bin/false -- <absolute-path-or-TRAMP-path>
```

调用使用 Herdr `exec(command, args, options)` 的独立参数数组。文件校验在文件所属机器执行，
emacsclient 始终在本机运行。2026-11-25 已移除独立 Markdown 暂存逻辑，不再产生新的快照缓存。

本目录由 `deploy-herdr.sh` 链接到 `~/.config/herdr-app/mods/emacs-files`，不要直接修改 Herdr 自带的 `mods/files`。

编辑器策略源文件与远端机器映射在相邻 `emacs-terminal-link` mod 中；`emacs-editor/` 是其生成副本，
用于满足 Herdr mod 导入不能越过自身目录的约束。不要独立修改副本。
修改源文件后执行 `sh config/herdr-mod/emacs-terminal-link/sync-editor.sh`；`deploy-herdr.sh` 也会同步。
当前 `yun-pc` 映射至 SSH alias `yun-pc`，新增机器请修改源 `remote-targets.js` 并同步。

验证：`python3 test_ui_contract.py`；共享编辑器行为见 `../emacs-terminal-link` 的 Node 测试。
