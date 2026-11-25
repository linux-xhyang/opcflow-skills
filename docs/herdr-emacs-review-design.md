# Herdr -> Emacs project review

## Outcome

Review 是 Emacs 拥有的、按 Git project 持久化的工作流。Herdr 只是可选的一键
入口，不是 Review server，也不参与完成阶段。

```text
Herdr Open Review
  -> one-shot start@1 intent (project root + optional target hint)
  -> Emacs start-or-resume(project)
  -> ordinary file buffers + diff-hl + Finding overlays
  -> Emacs Review Finish
  -> hc send to the selected agent
```

任何一步都不要求两个 GUI 进程同时存活：Herdr 发出 intent 后即可退出；Emacs
重启后从自己的 durable draft 恢复；发送失败时 draft、Findings 和 overlays 保留。

## Ownership boundary

| Concern | Owner |
| --- | --- |
| Resolve the focused local Git root | Herdr entry or Emacs |
| Offer a current agent as a target hint | Herdr |
| Create/resume the project Review | Emacs |
| Discover changed files and `diff-hl` hunks | Emacs |
| Render/edit overlays in ordinary file buffers | Emacs |
| Persist drafts, Findings and target selection | Emacs |
| Preview and format outgoing feedback | Emacs |
| Select/revalidate the destination terminal | Emacs through `hc-agents`/`hc` |
| Send and record the outcome | Emacs through `hc` |

Herdr does not allocate a Review id, freeze a worktree snapshot, poll for a result, or proxy
`hc send` for a new Review. This removes the failure mode where an overlay command reports
“no Herdr review session” merely because the Review was not opened from Herdr.

## Cross-process seam

Herdr invokes Emacs using argv, never shell interpolation:

```text
emacsclient --no-wait --eval \
  '(hc-review-start-project-from-base64 "<base64-json>")'
```

Decoded version 1 intent:

```json
{
  "schema": "hc-review/start@1",
  "root": "/absolute/project",
  "target": {
    "address": "t7",
    "title": "Fix login"
  }
}
```

`target` may be `null`. It is a hint, not a frozen delivery contract. Emacs validates the
schema and absolute root, resolves the Git project, then runs `start-or-resume(root)`. Repeating
the intent is idempotent: it focuses the existing project Review instead of creating a second
cross-process session.

There is no reply channel. A nonzero `emacsclient` exit means only that the launch failed;
success means Emacs accepted evaluation, not that a Review later finished or was sent.

## Emacs project Review

The durable key is the canonical Git root. The persisted model should contain at least:

```text
schema/version
project root
created/updated timestamps
optional target address/title
Findings[]
current navigation position
delivery state and last error
```

Each Finding stores business state independently of an Emacs overlay:

```text
id, repo-relative path, side, line/range, severity,
hunk/anchor context, message
```

The severity vocabulary is `required`, `suggestion`, and `note`. Overlays carry only the
project Review key/Finding id plus presentation properties. When a file buffer is opened or
reverted, the package recreates overlays from the durable model. Killing a buffer therefore
does not delete a Finding.

The package must also support an Emacs-first entry: invoking an add/edit/navigation command
from any ordinary file inside a Git project lazily starts or resumes that project's Review.
No Herdr-originated session variable is a precondition.

## File and hunk traversal

The annotation surface is always an ordinary project file buffer. The package may use Git to
enumerate changed paths and `diff-hl` to locate changed hunks, but it must not require a Magit
or unified-diff buffer.

Deleted, renamed, binary, or otherwise non-visitable changes may use a file-level Finding.
Line Findings are anchored with nearby content so the outgoing message remains meaningful if
line numbers move during the Review. Refreshing `diff-hl` may change navigation facts; it must
not erase the durable Finding model.

Suggested keys:

| Key | Behavior |
| --- | --- |
| `C-c h a` | Lazy start/resume, then add or edit the Finding at point/region |
| `C-c h d` | Delete the Finding at point |
| `C-c h n` / `C-c h p` | Next/previous changed hunk or Finding across project files |
| `C-c h l` | List Findings for the current project |
| `C-c h f` | Preview and Finish the current project Review |
| `C-c h c` | Cancel the current project Review |

## Finish, failure and cancel

`Review Finish` performs these steps inside Emacs:

1. collect the durable Findings for the current project;
2. preview the exact outgoing message;
3. use the start hint if still valid, otherwise choose a terminal through `hc-agents`;
4. revalidate the selected address and call `hc send` without `--force`;
5. only after a confirmed successful send, mark the Review sent and remove its overlays/draft.

If target selection is cancelled, the terminal is blocked/unavailable, `hc` returns failure,
or Emacs cannot confirm success, Finish keeps the Review, Findings and overlays. The user can
retry without returning to Herdr. A target hint can be changed before retrying.

`Review Cancel` is local and project-scoped: it deletes the current project's draft and removes
only overlays belonging to that Review. It sends nothing and does not touch overlays from other
projects or unrelated packages.

## Recovery invariants

- Herdr restart, layout switch, panel hide, or project focus change cannot invalidate a Review.
- Emacs restart restores the draft before reconstructing overlays in visiting buffers.
- Reopening a file reconstructs its overlays from Findings.
- Repeating `Open Review` resumes the same project Review.
- A send failure never clears Review data.
- A successful send is the only normal Finish cleanup boundary.
- No automatic `--force` bypasses an agent permission/question block.
- Version 1 is local-only; remote project roots are rejected visibly.

## Legacy compatibility

Pre-decoupling sessions used
`herdr.emacs-review/request@1`, `result@1`, and `cancel@1` under
`~/.config/herdr-app/review-sessions/`. Herdr may continue polling and delivering those
already-created sessions so existing work is not stranded. The legacy public Emacs entry
`hc-review-open-session-from-base64` may remain for the same reason.

Compatibility is one-way: `Open Review` never creates a mailbox session, and normal Emacs
commands never require one. After outstanding legacy sessions are completed or cancelled, the
mailbox path can be removed in a later version without changing `start@1`.

## Test surface

Herdr tests verify:

1. `Open Review` emits `start@1` with an absolute root and optional target hint;
2. the new start path never calls request creation, session persistence, or mailbox writes;
3. Unicode roots are transported as base64 JSON through an argv-based `emacsclient` call;
4. a Review opens even when Herdr has no live agent candidate;
5. remote spaces remain visibly unsupported.

Emacs tests should verify:

1. add/edit lazily starts from an ordinary Git file buffer without a Herdr session;
2. repeated start intents resume one project Review;
3. buffer kill/reopen and Emacs restart reconstruct Findings and overlays;
4. navigation follows changed hunks across ordinary project files;
5. Finish success sends once and clears only the current Review;
6. target cancel, blocked/unavailable target, and send failure preserve all Review data;
7. Cancel sends nothing and removes only current-project Review state;
8. the legacy mailbox entry remains isolated from the new project-owned path.
