# Specs

按需求管理本地 SDD 成果的 Herdr mod：浏览、创建、编辑 spec，选择 active，
移动/恢复/永久清理回收站，打开目录或静态索引，并手动刷新索引。

## 入口

- 顶部工具栏「Specs」按钮，或 `herdr-app do mod.open '{"name":"specs"}'`。
- 弹出面板展示当前本地项目的正常 spec（名称、分支、目录、active 标记）。

## 功能

- 列表：只显示当前 CLI cwd 下 `.herdr/specs` 的正常 spec，标记 active；
  无 specs 时提供创建入口。
- 创建：需求名称（可中文）、目录名（英文/数字）、目标分支、可选「设为 active」；
  项目根目录即当前 CLI cwd（只读展示，不可单独编辑）。
- 编辑：仅修改名称与分支，不触碰文档内容或 Git。
- 激活/清除：相对软链接 `active`，原子替换；清除用「清除」按钮。
- 删除/回收站：删除移入 `.trash`，可恢复；删除 active 会清除选择；恢复不自动设为 active；
  永久清理需二次确认。
- 查看：打开索引、打开目录、刷新索引；文件操作通过公共本地后端完成。

## 后端

所有文件与元数据操作经目标机器上的 `opc-specs --request '<json>'`（本地后端
`scripts/specs.py`，schema_version 1）。后端仅访问 `<cwd>/.herdr/specs`，
不做祖先目录或 Git 项目查找；CLI 无 workspace 时按 `hc get <terminal>` 解析自身
终端的 `foreground.cwd`（缺失时回退终端 `cwd`）。第一版仅支持本机终端；远端终端
留待后续。

## 部署

```bash
./deploy-herdr.sh --simple-only   # 仅轻量 launcher + specs/flow-roles/quick-tabs mod
# 或整仓部署：
./deploy-herdr.sh
```

脚本会把 `opc-specs` 链接到 `~/.local/bin/opc-specs`，并把本目录软链接到
`~/.config/herdr-app/mods/specs`。碰撞（同名文件/外链）会在任何写入前被拒绝。

## 数据与规范

spec 位于项目 `.herdr/specs/<目录>/`，整目录仅保存在本地并被 Git 忽略；
`active` 为相对软链接。SDD 阶段规范、任务绑定与输出路由见权威文档：

- [`docs/herdr-flow/SDD.md`](../../../docs/herdr-flow/SDD.md)
- [`docs/herdr-flow/SDD-SPEC.md`](../../../docs/herdr-flow/SDD-SPEC.md)
