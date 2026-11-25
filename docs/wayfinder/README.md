# Local Markdown Wayfinder Tracker

This repository uses Markdown files as the fallback Wayfinder tracker.

Each map and ticket is one file with YAML frontmatter:

- `id`: stable local identity.
- `title`: the human-readable identity used in narration and links.
- `status`: `open` or `closed`.
- `labels`: exactly one `wayfinder:*` label.
- `parent`: the map id for child tickets.
- `assignee`: empty until a session claims an open ticket.
- `blocked_by`: ticket ids that must all be closed first.

The frontier consists of open, unassigned tickets whose `blocked_by` entries
are all closed. Claim a ticket by setting `assignee` before doing any work.
Resolve it by appending a `## Resolution` section, setting `status: closed`,
and adding a named link with a one-line gist to the map's
`## Decisions so far` section.

Map files never list their open children. The ticket files and their metadata
are the queryable source of truth for the open frontier and dependencies.

