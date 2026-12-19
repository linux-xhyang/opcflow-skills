# 基于 Herdr Simple Flow 的 SDD 开发规范

状态：需求讨论已确认，可用于后续拆分 tickets。

## 1. 背景与目标

项目需要一套能够从讨论逐步进入开发和验收的规范，将需求相关的讨论记录、
spec、tickets、调研和报告保存在同一个可浏览的本地目录中。用户通过 Herdr
mod 管理这些目录，并选择当前需求；agent 根据技能的 SDD procedure 确定文档输出位置。

Herdr Simple Flow 是基础能力。SDD 是建立在该能力之上的开发规范，规定阶段
输入输出、需求成果组织、任务与 spec 的绑定及验收依据。它复用 Herdr 的角色、
任务投递、worker 复用、scope、review 和测试机制，不建立第二套编排系统。

目标：

- 支持讨论并记录决策 → 生成 spec → 拆分 tickets → 开发 → 对照 spec 验收。
- 各阶段可独立触发，不因创建 spec 或生成文档而自动开始开发。
- 同一需求的成果集中保存，并能通过 index.html 阅读。
- 有效 active 为输出技能提供统一的本地目标；没有 active 也能处理临时小修改。
- 切换需求不会将正在执行的任务输出转移到另一个需求。

## 2. 层次与职责

| 层次 | 职责 |
| --- | --- |
| Herdr Simple Flow | 角色编排、任务投递、singleton、worker 复用、scope、开发、review、测试及报告验收 |
| SDD 规范 | 需求成果组织、阶段输入输出、任务绑定、需求与 tickets 的一致性、验收依据 |
| 全局默认规则 | 角色与路由：Coordinator/worker 身份、任务入口、显式绕过；不含 SDD 细节 |
| 技能 SDD procedure | 项目定位、active 解析、输出路由、向 worker 传递绑定、输出后更新索引 |
| specs mod | 展示和管理 spec，选择 active，打开目录或索引，触发索引刷新 |
| 本地后端 | 文件与元数据管理、链接操作、回收站、索引生成，为 mod 和 agent 提供一致入口 |

技能的 SDD procedure 保存稳定约定；项目中的 active 保存可变选择。专题技能继续
负责文档内容与拆分方法。SDD 规则在有效绑定下明确替换其默认输出位置。
Coordinator 只负责编排，具体文档、开发、review 和测试工作由角色 worker 执行。

## 3. 第一版范围

- 支持本地项目；远端项目支持留到后续。
- spec 位于项目 .herdr/specs 的直接子目录，不支持任意外部目录。
- 相同 CLI cwd 目录共享一个 active；不同 cwd 目录各自独立。使用 worktree
  时，CLI 在对应 worktree 目录运行即可拥有独立选择。
- 整个 .herdr/specs 只保存在本地，不进入 Git；部署或初始化需确保该目录被
  本地忽略，不要求修改项目中受版本管理的 .gitignore。
- 创建、编辑、删除或切换 spec 不执行 Git add、commit、分支创建或 checkout。
- 开发阶段根据已授权任务处理 Git 操作，并检查目标分支是否匹配。
- 不增加自动阶段状态机、不自动创建 worktree、不替换 Herdr 原有角色生命周期。
- 第一版不支持重命名或移动现有 spec 目录。

## 4. 目录与元数据

```text
<project>/.herdr/specs/
├── active -> <spec-directory>/       # 可不存在，相对软链接
├── <spec-directory>/
│   ├── codebase.json
│   ├── index.html
│   ├── discussion.md
│   ├── spec.md
│   ├── tickets/
│   ├── research/
│   └── reports/
└── .trash/
```

创建时初始化 codebase.json 和 index.html，其他成果按需创建。需求名称与目录名
分别指定，需求名称可使用中文。目录名不得与 active、.trash 等保留项冲突，
不得逃逸 .herdr/specs；重名时拒绝创建，不覆盖已有文件。

codebase.json 示例：

```json
{
  "schema_version": 1,
  "name": "需求名称",
  "branch": "feature/example",
  "created_at": "2026-12-11T09:00:00Z",
  "updated_at": "2026-12-11T09:00:00Z"
}
```

- name：需求显示名称。
- branch：目标开发分支，可为空；表单默认读取当前 Git 分支，无法取得时留空。
- created_at / updated_at：创建时间和元数据更新时间。
- 路径从元数据文件位置推导，active 从链接判断，不重复保存。
- 第一版没有开发阶段状态字段。

## 5. 项目定位与可选 active

项目根为当前 CLI 的 cwd。CLI 通过当前 terminal 查询 hc get，核对地址并优先
读取 foreground.cwd；实时 cwd 缺失时才使用该终端 cwd，存在但无效时不回退。
mod 使用当前 Space 内当前 CLI pane 的实时 cwd，无终端焦点时可取当前 tab 的
CLI pane。Space 限定归属与主机，不以 Space.folder 默认启动目录作为项目根。
worker 继承业务任务保存的入口 cwd 根。只访问该根下的 .herdr/specs，不用 Git
或父目录查找来推断项目。首次创建直接使用该 cwd 根，无需另选项目目录。
mod 使用当前本地 Space 上下文，
请求发出后若项目上下文已变化，不得将迟到响应用于另一个项目的操作。

active 有效时必须指向 .herdr/specs 下的正常 spec 目录，不能指向 .trash、
目录外部或不存在的目标。active 可以缺失；无效 active 不作为输出目标。

CLI cwd 不可用、specs 不存在或没有有效 active 时，后端返回显式 null 绑定及
reason，任务保持普通模式：

- 沿用原有任务和专题技能的普通输出路径；Simple Flow 仍保存 ordinary route
  并核验交付，不向 active spec 重定向。
- 不要求用户创建 spec，不自动选择或创建默认 spec。
- 不阻塞临时小修改。
- 不以其他终端、Space.folder 或进程 cwd 猜测当前 CLI cwd。
- 明确要求 SDD 输出的任务报告上下文缺失；后端不可用是另一种失败，不是 null。

mod 可展示未选择或无效选择的状态，并允许用户修正；普通 agent 任务不因此
被强制进入 SDD。普通模式不取消任务，也不取消其他技能已有的要求。

## 6. 任务绑定与输出路由

同一次 Herdr 业务任务在入口解析 active。有有效 active 时，绑定其实际 spec
目录并显示目标；所有后续阶段与 worker 继承该绑定，而非重新解析可变链接。
独立发起的任务重新解析 active。

入口未绑定 spec 的任务保持普通模式；任务执行中创建或选择 active 不会使其
自动进入 SDD。执行中切换 active 只影响之后独立发起的任务。

有效绑定下，与需求相关的成果统一保存：

| 成果 | 位置 |
| --- | --- |
| 已确认决策、理由和未决问题 | discussion.md |
| 需求与设计 spec | spec.md |
| 独立 tickets 及阻塞关系 | tickets/ |
| 技术事实和调研证据 | research/ |
| review、测试、验收及相关报告 | reports/ |

用户显式指定的输出路径优先于默认路由。to-spec、to-tickets 等技能在有效 SDD
绑定下使用本地 spec 目录作为成果目的地，不自动发布到外部 tracker，也不写入
其原有 .scratch 输出目录。无有效绑定时遵循原有规则，并保存 ordinary route。

Coordinator 必须在选定最终文档 Output 或派发前执行 bind，保存完整结果；
读取规则/技能不代替执行。每个产物调用 route，从该 context 生成路径并保存
路由记录。自选的临时路径是 ordinary fallback，不是用户覆盖；用户覆盖记录
原始 path 与 quote。worker 合同必须传入 context、route 和其生成的 Output。
缺失 SDD 记录不能当成 null 模式，必须先报告阻塞，不能自行绑定当前 active。

交付通过 verify-output 核验保存的路由、原绑定身份和实际路径；文件需存在，
正确时返回摘要。valid=false 的交付不能因 READY/done 被接受，不能事后更改
路径来源以绕过验收。普通 null 模式也使用其固定路由。索引刷新仍用原绑定。

写入前检查原绑定目标仍有效。若目标被删除或移入回收站，停止向其写入并提示；
不自动重建原目录，不改写新 active。后端需识别原目标，而不能仅凭同名路径
重新出现就将其当作原 spec。

## 7. 阶段规范

### 7.1 讨论

使用 grilling 逐轮澄清需求、概念、取舍和边界。持续记录已确认决策、理由与
未决问题。事实核验使用 Herdr 调研能力；重要术语和设计决策可结合适用技能。
用户确认共同理解后进入文档生成。

### 7.2 生成 spec

显式触发 to-spec，从已讨论内容和代码现状整理 spec，包含问题、目标、范围、
使用场景、行为与边界、设计决定、测试决定及验收标准。使用绑定的本地输出
位置，保留专题技能的内容规范。

### 7.3 生成 tickets

显式触发 to-tickets，将 spec 拆成可验证的纵向切片，明确阻塞关系和验收标准。
先展示拆分建议，经用户确认后，按依赖顺序分别写入 tickets/，每个 ticket
一个文件。保存 tickets 不自动启动开发。

### 7.4 开发

通过 Herdr Simple Flow 执行必要的 scope、开发、review 和测试阶段。任务合同
引用实际 spec 与 tickets 路径；沿用角色复用、路径所有权、范围约束、授权和
报告验收规则。接入 implement-spec 时必须对齐这些规则，不能另行自动创建
worker 池、分支或 worktree。

开发前核对当前 spec 与 tickets；若 spec 发生实质性变更，先更新受影响的
tickets，再继续开发。影响 ticket 拆分时仍需确认新的拆分方案。

### 7.5 验收

review 和测试依据当前 spec 与 tickets 的验收标准，结果写入 reports/。
报告注明所依据的 spec 和 tickets，并记录文件摘要以识别版本。

文档变化后保留旧报告作为历史证据，不能将其视为当前版本已通过验收的证明。
第一版在阶段入口核对输入一致性，不增加自动推进或自动失效的状态机。

每份角色报告写入时携带结构化 report 元数据（task_id、role、round、artifact、
verdict、candidate_digest/cohort、supersedes/joined_with、final/inferred），后端
在写文档前校验并保存 `<文件名>.report.json`。一致性双向强制：`artifact=final`
当且仅当 `final=true` 且 `role=coordinator`；权威 final 要求 `inferred=false`；
attempt 要求 `final=false`、非 coordinator 角色且 `joined_with` 为空。结构化报告
文件名必须 `.md`；改写已带 sidecar 的报告而未提供元数据会在写文档前拒绝。

当同一候选/cohort 的最终 reviewer 与 tester 报告均校验通过后，Coordinator 派发
document 角色合成 `reports/final-<task-id>.md`（artifact=final、role=coordinator、
final=true）并更新 `overview.md`；二者都经 verify-output 后才接受任务完成。
后端在绑定锁内执行 join 门禁：final 必须有非空 candidate_digest/cohort，其
joined_with 必须引用存在且合法的结构化 attempt 报告，共享 task_id/round/
candidate_digest/cohort，verdict=passed（developer/scope-review 可为 complete），
且至少各一个 reviewer 与 tester；supersedes 引用必须存在。更高轮次失败永不成为
权威最终；权威最终只能显式声明，不能由轮次或时间推断。

## 8. index.html

索引由公共本地后端生成，为可直接打开的静态 HTML，包含：

- 需求名称和关联分支。
- 当前文档列表。
- Markdown 文档的可阅读内容。
- 原文件链接。

创建 spec 时初始化索引。技能 SDD procedure 要求输出技能在文档写入后调用后端刷新。
mod 提供手动刷新，覆盖手工编辑、增加或移除文件的情况。索引生成失败时保留
已写文档并报告失败，不将失败索引更新解释为文档未生成。

索引按以下顺序组织：`overview.md` 作为 `overall-outline` 总览；常规文档、tickets
与 research；每个业务任务的唯一权威最终汇总（内联）；折叠的 `report-history`
原始尝试；未分类历史。报告按结构化 task_id 分组，多个 final、无效或缺失引用、
冲突元数据均作为可见警告展示而不静默选择；只有尝试而无 final 的任务显示
“尚无最终汇总”。旧式扁平文件名仅按前缀尽力分组为历史，标记 inferred，永不
作为 final。

## 9. mod 与后端行为

### 列表

展示当前本地项目的正常 spec，显示名称、分支、目录并标记 active。回收站
项目不混入正常列表。没有 specs 时提供创建入口。

### 创建

表单包含需求名称、分支、目录名和默认勾选的“设为 active”，项目目录从 CLI cwd
读取并展示。取消勾选时保留
当前选择。创建失败不得覆盖现有 spec；新目录准备完成后再切换 active。

### 编辑与切换

支持编辑名称和分支，不修改文档内容或 Git。支持切换及清除 active，使用
相对软链接。切换应完整替换链接，避免中间状态或并发覆盖未被察觉。

### 删除与恢复

“删除”将 spec 移入 .trash，可恢复；回收站中同名项目不得相互覆盖。删除
active spec 时清除 active，不自动选择其他 spec。恢复不自动设为 active，
目标重名时提示。永久清理由明确操作执行，不自动清理。

### 查看与刷新

提供打开索引、打开目录和刷新索引。错误应说明操作对象和失败原因，已有成果
保持可访问。文件操作通过公共本地后端完成，mod 和 agent 使用同一套约定。

## 10. 验收标准

1. 新建 spec 能初始化元数据与索引；默认设为 active，也可取消。
2. 名称与目录分离，分支默认值可修改或为空；冲突目录不被覆盖。
3. mod 和 CLI 以当前 CLI cwd 为根，默认 Space.folder 与 Git 不影响定位；
   cwd 改变只影响新任务，嵌套目录不继承父目录 active，worker 继承入口固定根。
4. active 可清除；缺失或无效时普通任务仍能按原有规则执行。
5. 有效绑定下，讨论、spec、tickets、调研和报告写入对应实际目录；显式路径优先。
6. 同一次业务任务跨阶段保持同一绑定，切换 active 不改变在途任务目标。
7. 普通模式任务不会因执行中出现 active 而自动改变输出方式。
8. 删除绑定目标后不重建、不转写；同名新目录不能接收旧任务的输出。
9. 删除可恢复，删除 active 会清除选择；回收站及正常目录冲突均不覆盖。
10. index.html 可阅读 Markdown 内容和元数据；文档写入后及手动刷新均可更新。
11. 索引失败保留文档；项目切换后的迟到响应不会应用到其他项目。
12. 开发和验收核对当前 spec/tickets，实质性变化先更新 tickets；报告记录输入摘要。
13. 整个 specs 目录不进入 Git；管理操作不自动执行任何 Git 变更。
14. SDD 执行沿用 Herdr Simple Flow，不创建第二套编排机制。
15. 回放 t8p：有效绑定下传入 Coordinator 自选的 .tmp fallback，route 必须
    生成 active 内路径；.tmp 文件的实际交付被拒，正确位置的同内容交付通过。
16. 缺失 context/binding/route 不当作普通模式；显式 null 保留普通模式，active
    后续出现不改绑；只有用户原始 path/quote 可覆盖 active。

## 11. 后续实现方向与证据

在 opcflow 中新增 specs mod、本地后端，并扩展既有全局规则部署入口。优先复用
现有 flow-roles/sessions 的项目上下文和请求方式、mod 部署方式及文件原子保存
模式。具体接口、模块划分和开发 tickets 在后续阶段确定。

实现与使用说明见 [SDD.md](SDD.md)。已核验的复用入口包括现有
`config/herdr-mod/flow-roles`、`config/herdr-mod/sessions`、`deploy-herdr.sh`
及 `scripts/deploy_default_flow.py`。

未决需求：无。远端支持、自动阶段状态机、目录重命名与移动均不属于第一版。
