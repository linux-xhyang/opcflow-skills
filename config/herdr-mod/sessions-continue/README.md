# Sessions Continue

`⌘⇧.` 或 Sessions 的“选择目录会话”按钮打开可搜索的候选列表。
先显示当前目录的会话；当前目录没有候选时逐级查父目录。面板会显示查询目录和 machine，
输入可搜索标题/消息/ID，↑/↓ 选择，Enter 或点击“恢复”后才启动会话；已有会话则跳转。
与 [Sessions](../sessions/README.md) 共用 Rust helper，remote 机器不需要安装此 mod。

`session-model.js` 和 `session-backends.js` 是 Sessions 的相同源码副本，因 Herdr mod
不能跨目录 import；修改时同步，Sessions 包装测试会验证副本一致。
