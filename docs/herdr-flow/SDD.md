# 基于 Herdr Simple Flow 的 SDD

SDD 是 Herdr Simple Flow 之上的开发规范：Simple Flow 负责角色与任务执行，
SDD 负责把讨论、spec、tickets 和验收证据组织在同一需求目录中。
完整需求见 [SDD-SPEC.md](SDD-SPEC.md)。

## 安装与入口

在 opcflow 根目录执行 `./deploy-herdr.sh --simple-only`，安装原有轻量能力、
`opc-specs` 后端和 Specs mod。输出规则沿用现有受管全局规则部署入口：
`python3 scripts/deploy_default_flow.py`。它保留用户其他规则。

Specs 可从工具栏打开，也可执行：

```bash
herdr-app do mod.open '{"name":"specs"}'
```

第一版仅支持本地项目。项目根为当前 CLI cwd；mod 展示该目录，
填写需求名称、分支、目录名，
创建时默认设为 active。分支只是目标信息，不会执行 Git checkout。
已有目录拒绝覆盖；名称、分支可编辑，目录暂不重命名。

## 需求目录

```text
<project>/.herdr/specs/
├── active -> <需求目录>/
├── <需求目录>/
│   ├── codebase.json
│   ├── index.html
│   ├── discussion.md
│   ├── spec.md
│   ├── tickets/
│   ├── research/
│   └── reports/
└── .trash/
```

整个 specs 目录在本地保存，不进入 Git。初始化通过当前工作目录的 Git 本地
exclude 配置实现忽略；不会修改受版本管理的 .gitignore，也不创建提交。
CLI 在业务任务入口通过 hc get 读取自己的实时 foreground.cwd；它缺失时才
使用终端 cwd，有效值优先于启动目录。mod 读取当前 Space 内当前 CLI pane cwd，
无终端焦点时可使用当前 tab 的 CLI pane。后端只读取该根下的 specs，不用默认
Space.folder、Git 或父目录定位，因此嵌套 cwd 不会继承父目录的 active。

相同 CLI cwd 共享一个 active，不同 cwd 目录各自独立；worktree 通过在其目录
运行的 CLI 管理自己的 spec。没有有效 active 时，任务沿用原有行为，适合
临时小修改。同一次 Herdr 业务任务在入口固定实际目录与身份，后续阶段和
worker 继承它；切换 active 影响之后独立启动的任务。

## 从讨论到验收

1. 在 mod 中创建并选择需求；使用 `grill-me` / `grilling` 讨论，持续记录决策。
2. 确认讨论收敛后，显式使用 `to-spec` 生成 spec。
3. 使用 `to-tickets` 拆分纵向切片，确认阻塞关系后保存独立 tickets。
4. 明确发起开发，由 Herdr Simple Flow 执行需要的阶段，检查分支和输入一致性。
5. review/test 对照 spec 和 tickets 验收，报告保留输入摘要；输入变化需重新验证。

“开发实现下”“实现某个功能”“修复这个问题”等自然语言请求也触发默认
Simple Flow；简短或紧接讨论不构成绕过。先完成阶段入口和角色合同，再改源码。
Coordinator 只负责编排，讨论记录、文档、开发、review 和测试由角色 worker 执行；
业务文档、开发、review 和测试任务的合同会列出技能 SDD procedure 的路径，worker
先读再执行。

有效 SDD 绑定为这些技能提供本地输出位置，替代其 tracker/.scratch 默认路径。
此规则同样覆盖直接调用的 wayfinder、research 及其他产出文档的第三方技能：
先绑定和路由，再创建本地 tracker 或派发子任务。第三方子任务继承 context、
route 和准确 Output，调研合同明确“源码只读，可写指定报告”。
用户显式指定其他路径时按用户要求执行。阶段不自动推进，也不额外创建 worker
池或 worktree。技能的 SDD procedure 是输出行为的权威定义，本页只提供使用说明。

当前 wayfinder 地图、tracker、决策票和 findings 作为独立 research 文件保存，
使用 `wayfinder-<effort>-map.md`、`wayfinder-<effort>-decision-<slug>.md` 等
带前缀的单层文件名，保留标签、id、依赖、claim 和 resolution 并更新链接。
决策票属于规划资料，开发切片才放入 tickets；地图不覆盖 spec 或 discussion。
具体命名与步骤见下方 SDD procedure。嵌套 tracker 目录与沙箱尚未实现。

输出位置通过技能 SDD procedure 和任务合同约定，外部技能应遵循该约定，经后端保存成果。
后端校验通过 write 入口的目录身份与路径边界；当前实现不包含对所有文件工具
或 shell 写入的全局拦截，也不会自动改写绕过后端的输出路径。

## Coordinator 的绑定与交付门槛

Herdr Simple Flow 对文档任务同样执行绑定。完整操作步骤见
[技能 SDD procedure](../../skills/herdr-flow-simple-orchestrator/references/sdd.md)。

1. 在选择文档路径或派发前执行 bind，读取完整 JSON，保存 `sdd-context.json`。
   记录必须有 binding 字段，包括 null。仅阅读规则不算完成入口动作。
2. 对每个产物执行 route，保存结果；Output 使用结果中的 path。Coordinator
   选择的临时路径只作为 fallback_output，不覆盖有效绑定。真正的用户覆盖需要
   `user_output={path,quote}`，quote 包含用户明确要求的原始路径。
3. worker 合同传入 context 和 route 文件以及准确 Output。缺 SDD 字段时报告
   blocked；不先写文档，不自选当前 active，也不把缺失当成 null。
4. 收集时执行 verify-output，传入保存的 route 和实际文件路径。valid=true
   并满足内容验收标准后才接受交付；错误路径的 READY 不能通过。刷新原绑定索引。

运行目录用于控制记录、日志与回执。有有效 active 时，最终文档使用路由生成的
spec 路径；无 active 的显式 null 模式仍保留普通路径。这个门槛是执行协议和
代码辅助检查，不是所有 hc 调用的系统级拦截。

## 后端与索引

mod 和 agent 使用同一个本地 JSON 后端；可在源码目录直接运行：

```bash
python3 scripts/specs.py --help
python3 scripts/specs.py --request '{"op":"list","workspace":"/path/to/project"}'
opc-specs --request '{"op":"bind"}'
```

bind 默认使用 HC_TERMINAL_ID 查询该终端的实时 cwd，支持显式 terminal；
已知绝对 CLI cwd 时可以将该目录作为 workspace 传入（上面的 list 示例）。
不使用 Space.folder 默认目录，也不经 Git 或父目录推断。cwd 缺失或无效时普通
任务继续执行，明确的 SDD 输出需先恢复 CLI cwd 上下文。
任务保存入口 cwd 根和 bind 返回的 binding；后续 check/write/index/inputs 传入
同一对象，worker 继承入口记录。代码工作目录仍以分配的任务合同为准。
write 以 `kind` 指定成果：`discussion`、`spec`、`overview`、`ticket`、`research`
或 `report`；ticket/research/report 还传入 `filename`。传入 `content` 作为文档
内容。`overview.md` 是固定整需求总览（`kind=overview`）。
报告可携带 `provenance`，保存开发或验收入口取得的 inputs 及其文件摘要；
也可携带 `report` 元数据（task_id/role/round/artifact/verdict 等），后端在写
文档前校验并保存 `<文件名>.report.json`。
文档写入使用 write，随后刷新 index；索引显示 Markdown 阅读内容和原文件链接。
手工修改文档后，可通过 mod 刷新。索引失败不会丢弃已经生成的文档。

报告序列：每个业务任务有一个权威最终汇总 `reports/final-<task-id>.md`
（`artifact=final`、`role=coordinator`、`final=true`），在最终 reviewer 与 tester
报告对同一候选/cohort 校验通过后由 document 角色合成，并同步更新 `overview.md`。
元数据一致性双向强制，后端在绑定锁内执行 join 门禁（最终需非空
candidate_digest/cohort，joined_with 引用共享 task_id/round/候选/cohort 的 passed
attempt，且至少 reviewer+tester 各一）。索引把 `overview.md` 显示为
`overall-outline`，报告按 task_id 分组：唯一权威 final 内联、原始轮次折叠在
`report-history`；多个 final、无效/冲突元数据是可见警告并附原文件链接，不静默
选择；只有尝试无 final 显示「尚无最终汇总」。旧式文件名按 task_id/role/round
分组为历史（inferred，永不 final），同 task_id 的旧式条目并入结构化序列历史；
无法解析的进「未分类历史」。

索引页按文档分组，作为目录/章节导航：每篇文档显示少量预览行，标题在页内使用
唯一锚点，点击章节链接定位到对应标题；完整正文折叠在原生 `details/summary` 的
「展开全文」中，可展开与收起。原始 Markdown 文件链接、元数据保留，页面完全
本地离线。mod 中的「索引」按钮执行 `op=index` 重新生成 index.html；「打开索引」
只打开已有文件。看到旧布局时先点「索引」再点「打开索引」（或在浏览器中刷新），
而不是点顶部「刷新」——那只是重新加载列表。

删除会移入回收站；删除 active 后没有默认替代选择。恢复不会自动设为 active，
同名冲突不覆盖。永久清理由明确操作执行。原任务目标被删除或替换时停止写入，
不会重建原目录或转写其他需求。

## 验证

后端、隔离部署、UI 操作与异步上下文测试随实现提供。运行：

```bash
python3 -B -m unittest discover -s tests -p 'test_specs*.py'
node --test config/herdr-mod/specs/*.test.mjs config/herdr-mod/quick-tabs/specs.test.mjs
herdr-app check config/herdr-mod/specs
herdr-app check config/herdr-mod/quick-tabs
```

静态检查和自动测试不代替实际 UI 操作。远端、自动阶段状态机和目录移动留到
后续；当前规则不会将文件浏览或远端请求模式解释为已经支持远端 SDD。
