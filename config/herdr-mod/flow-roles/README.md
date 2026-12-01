# Flow roles

Herdr panel for previewing and editing the seven simple-flow role agent/model selections on the active Space machine. Open it with the `Flow roles` button beside Quick Commands (or native `mod.open`). Project scope is the default. Changes are previewed before an explicit save and are sent as literal JSON argv to `opc-agent-model config-json` on the captured Space host.

The panel edits only role `agent` and `model` fields. Scope, agent and model use keyboard-operable native dropdowns. Model choices are read-only snapshots from the selected CLI's supported local/native source; `Inherit`, `CLI default`, and `Custom` remain distinct. Changing the effective agent resets the model draft to inherit; confirming the same tool preserves the model. Discovery does not launch a model or alter a running session.

## Validation limits

`herdr-app check config/herdr-mod/flow-roles` covers module loading, supported GPUI methods, and basic rendering. Node controller/render tests cover preview-to-save, conflict → refresh → intent rebase → re-preview → save, queued and in-flight scope/Space transitions, keyboard highlight/focus restoration, and bounded vertically scrolling dropdown lists with wrapping agent/model controls. The render tests inspect real View builder calls; they are not pixel/screenshot tests.

The Node tests use a fake backend. A real remote machine still requires the updated `opc-agent-model` and Python, and explicit model availability is intentionally deferred until a later CLI launch. Profiles with unsupported context-changing command prefixes are shown as discovery unavailable/Custom-only rather than reusing a default cache or appending a guessed list command.

Provider-routing environment also limits discovery. A custom Codex service address or a Claude Bedrock/Vertex/Foundry mode has no supported matching cache adapter and uses Custom-only discovery. A custom Claude service address can use its gateway cache only when the cached address matches; absent or mismatched caches do not supply another service's models or default aliases. Addresses and environment values are never included in catalog responses.
