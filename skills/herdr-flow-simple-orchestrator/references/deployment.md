# Deploy and check the lightweight flow

The repository contains the skill, native launcher and templates. Resolve the
skill's canonical directory to locate its repository; run these commands there.
The existing deployment convention uses symlinks, so source updates are read on
the next invocation. The old repository compatibility entry and the formal
`herdr-flow` release system have been retired; deployment links repository files
directly and needs no Python package, lock file or release receipt.

```bash
./deploy-skills.sh --default-flow --dry-run
./deploy-skills.sh --default-flow
```

This deploys the native launcher, schema 3 role configuration, the seven
name-matched role templates (`coordinator`, `researcher`, `scope`, `document`,
`developer`, `reviewer`, `tester`), the flow-roles configuration panel and
quick-tabs toolbar entry when available,
skills and CLI global routing. It does not launch an agent, request a model,
restart Core, switch layout or install status hooks. Runtime/routing preflight
runs before default flow is enabled. Preserve user-owned settings.

For just launcher/config/templates:

```bash
./deploy-herdr.sh --simple-only --dry-run
./deploy-herdr.sh --simple-only
```

`--models-only` remains an alias. The installed `opc-agent-model` points directly
to repository `scripts/agent_launcher.py`. Existing links to the old entry are
repointed by deployment. The repository-owned dangling legacy configuration link
is removed; live/unowned old configuration requires migration first.

Every target is checked before the first write. A role template that exists as
different content, as a link to another source, or as a directory stops deployment
with nothing written. The retired `dev`, `review`, `test` and `bug-*` templates
are removed only when deployment can prove they came from this repository: a link
whose target is exactly the retired repository source, or a file whose content
matches the last content this repository shipped. Anything else, including
`*.pre-model-policy` backups, is kept and reported for manual review.

Read [configuration](../../../docs/herdr-flow/SIMPLE_FLOW_CONFIGURATION.md) for
paths, overrides and model/permission settings. Missing global config uses the
repository example; deployment installs the explicit global path and preserves
existing schema 3 user config. Project config remains in the source workspace.

After deployment, check `opc-agent-model show --workspace SOURCE`, then resolve
required roles with `--check-command` and resolve their selected skill paths.
The default distribution is Codex Coordinator/Researcher/Scope, Claude Code
Developer/Reviewer, TRAE Document/Tester. Existing Coordinator CLI stays intact.

Verify parent using the current Core terminal context. A stale HC_TERMINAL_ID
must be corrected from independently known session context; verify address and
created_ms, then pass the parent explicitly. Do not select another terminal by
matching workspace or agent name. State integration must be supplied by the
installed native CLI's Herdr hook/built-in reporting. Changing skill/config files
does not install a hook or prove its lifecycle behavior.

Distinguish configuration/deployment success from end-to-end acceptance. A
launch dry-run validates argv, not task execution, worker completion or parent
notification. A real smoke task requires authorization; use a unique name,
explicit parent/labels, a designated report and a single completion message.
Check get/read, report and the received parent message; retain evidence and
clean up only the owned smoke worker. No fallback or blind task retry.

Open the role configuration panel with the `Flow roles` toolbar button beside
Quick Commands, or with `herdr-app do mod.open '{"name":"flow-roles"}'` after
deployment. The button opens the same native overlay and does not change remembered
side-panel state. The panel edits the selected global/project role fields in configuration files; saved changes are
read by the next task. It does not switch working workers. Model values describe
requested configuration, not live CLI model verification.
