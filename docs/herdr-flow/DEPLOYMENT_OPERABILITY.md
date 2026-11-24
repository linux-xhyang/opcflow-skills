# Deployment, Compatibility, and Operability Contract

This contract defines how `herdr-flow` is packaged, installed, activated,
rolled back, diagnosed, and retained without changing Herdr Core state, active
terminals, Run truth, Project workspaces, or user-owned configuration.

It consumes the
[configuration-boundary ADR](../adr/0001-herdr-flow-configuration-boundary.md),
[role and Provider policy](ROLE_PROVIDER_POLICY.md),
[Workspace safety contract](WORKSPACE_SAFETY.md),
[Run-state and recovery contract](RUN_STATE_RECOVERY.md),
[Coordinator CLI contract](COORDINATOR_RUNTIME_CLI.md), and
[verification and acceptance contract](TEST_ACCEPTANCE.md).

## Non-negotiable boundaries

- `deploy.sh` remains the human entrypoint. There is no daemon, service,
  automatic startup, or automatic Run resume.
- Installation is per-user and never uses `sudo` or a system-wide prefix.
- Deployment never reads, stops, restarts, migrates, or mutates the operator's
  default Herdr Core state or its live terminals.
- Deployment and rollback never mutate Run directories, Project workspaces,
  provider credentials, auth stores, or external test/device state.
- A live Coordinator continues using its loaded, pinned release. Changing
  `current` affects only later process launches.
- Existing skill/mod symlink deployment and non-overwriting Herdr-app key
  merging remain separate deployment subsystems. Their success cannot make a
  failed `herdr-flow` activation appear successful.
- Unknown versions, fields, state, paths, platforms, or qualification records
  fail closed. No Provider, model, profile, command, or permission fallback is
  allowed.

## Initial support envelope

The first release supports only:

- per-user arm64 macOS;
- Python 3.11 or 3.12;
- Herdr Core 0.1.22, protocol generation 1, and the pinned OpenRPC 1.3.2 schema
  digest admitted by the release manifest;
- a local filesystem providing same-volume atomic rename, durable advisory
  locks, symlinks, and POSIX ownership and mode bits.

Linux, x86_64, containers, network or shared filesystems, system-wide installs,
`sudo`, and multi-user shared state are unsupported until independently
qualified and added to the manifest. Unsupported environments fail preflight
before staging, Run admission, or terminal launch.

## Installation layout

`XDG_DATA_HOME` and `XDG_STATE_HOME` use their standard defaults when unset.
The logical layout is:

```text
${XDG_DATA_HOME:-~/.local/share}/herdr-flow/
  releases/
    <version>-<release-digest>/
      venv/
      package/
      config/
      compatibility-manifest.json
  current -> releases/<version>-<release-digest>

~/.local/bin/herdr-flow
  -> ${XDG_DATA_HOME:-~/.local/share}/herdr-flow/current/venv/bin/herdr-flow

${XDG_STATE_HOME:-~/.local/state}/herdr-flow/
  deployments/
    <operation-id>/
      events.jsonl
      journal.json
      receipt.json
      backups/
  deployment.lock
  certifications/

~/.config/herdr-flow/
  providers.local.yaml
  projects/
    *.local.yaml
```

Each release is immutable after validation. The stable executable resolves
through the atomic `current` symlink. Portable Workflow, Schema, Project,
provider-default, and Herdr-template files are bundled inside the release.
Machine-local override files remain outside it and are never overwritten or
deleted by deploy, rollback, recovery, or garbage collection.

`herdr-flow --version --json` reports at least:

- semantic version, exact source revision, and release/build digest;
- interpreter realpath and version;
- dependency-lock and wheel digests;
- readable and writable Run-state versions;
- bundled portable-config and schema-set digests;
- accepted Herdr Core protocol and schema tuples;
- compatibility-manifest identity and digest;
- clean or development release identity.

## Release provenance and integrity

A release is built offline from a locally trusted opcflow checkout. Deployment
does no network dependency resolution. The receipt records:

- exact Git revision and release-relevant dirty-path manifest;
- wheel, dependency-lock, builder, and interpreter identities;
- every bundled file path, mode, size, and digest;
- compatibility and acceptance manifest digests;
- host and filesystem facts used for admission.

Content digests prove integrity and identity; they do not prove publisher
authenticity.

A normal release requires all release-relevant tracked inputs to be clean.
`--allow-dirty` creates a distinct development identity containing the dirty
manifest digest. A development release:

- cannot reuse Provider certification belonging to a clean release;
- cannot be selected by unattended deployment or rollback;
- remains eligible for explicit local inspection and development only;
- is never presented as deployment-qualified.

## Compatibility manifest

Every release contains one canonical, content-addressed
`compatibility-manifest.json`. It declares:

- release/build identity and supported Python/host/filesystem envelope;
- readable and writable Run-state format ranges;
- Input Set, common Artifact envelope, fingerprint, operation-ID, canonical
  JSON, and Development Context versions;
- every bundled Workflow, Gate, Schema, Project, provider-default, launcher,
  probe, and native-template identity and digest;
- the CLI and acceptance-case catalog versions;
- an explicit allowlist of Herdr Core executable, version, protocol generation,
  and OpenRPC schema tuples.

Semantic-version ranges alone never admit a Core. A new Core patch, minor
version, protocol generation, or schema digest requires isolated T3
qualification and an explicit manifest update.

Before creating a Run or launching a terminal, `start` validates:

1. the release and every bundled-file digest;
2. the complete effective portable configuration;
3. machine-local binding and override schemas;
4. unknown-field and secret-placement prohibitions;
5. the exact Core tuple;
6. the exact Provider certification tuple;
7. the selected Project and required T5 capabilities.

An unknown or unsupported version, missing digest, altered packaged file,
invalid configuration, or missing qualification fails readiness with exit 10.
It creates no admitted Run and launches no terminal.

After deployment, live Provider and Project qualification are summarized in a
separate canonical `herdr-flow.deployment-qualification-manifest@1` handoff.
It does not change or replace the merge acceptance manifest embedded in the
release. The handoff binds the clean release, exact Core and readiness
identities, all five immutable T4 records, the exact structural T5 record, and
the status of every declared optional build/device capability. Only required
capabilities must pass; unselected capabilities are retained explicitly as
`not_applicable`. Any required missing or failed capability makes the handoff
`not_qualified`.

Verification independently requires one passing record for each of the five
distinct role/profile entries, unique T4 key/record identities, exact
readiness/T4/Core identity agreement, one required structural T5 capability,
catalog counts recomputed from their entries, and the same source revision in
the merge manifest and clean release.

Generating or verifying this handoff is read-only with respect to Core,
Provider, Project repositories, credentials, and devices. It may publish only
the requested local manifest file using an atomic, conflict-refusing write.

## Configuration and Herdr-template ownership

Portable configuration follows the immutable release. A Run pins its
release-relative paths and digests at admission. Machine-local provider and
Project overrides:

- contain paths and non-secret bindings only;
- are user-owned and schema validated;
- participate in effective-config and certification fingerprints;
- are not copied into a release, receipt, log, or support bundle;
- are never modified by deployment tooling.

Native Herdr templates are installed as individually managed files in the
existing Herdr template directory. The deployment receipt records ownership,
prior state, installed digest, release source, and backup reference for every
managed file.

Deployment may replace a template only when it is absent or still byte-equal
to the version previously installed by opcflow. An unowned collision or user
edit fails preflight. Unrelated templates are never removed. Backups remain
outside Herdr Core configuration.

Managed templates invoke the stable `herdr-flow agent launch` entrypoint. A
successful install reports whether the existing Core must be manually
reloaded or restarted, but never performs that action.

The current blind `cp -R` of `config/herdr-core/*` must be removed before the
first release. It cannot coexist with managed-file ownership.

## Deployment transaction

Deploy, rollback, and deployment recovery share one per-user advisory lock.
The lock is outside immutable releases and records the owning PID, operation
ID, start time, and process-liveness observation. A second writer fails as busy
and never steals a live lock.

A deployment is one durable transaction:

1. resolve and validate every realpath, owner, mode, filesystem, version, and
   effective configuration;
2. refuse or reconcile any abandoned deployment transaction;
3. create an operation ID and durable journal;
4. stage the release and managed files without changing `current`;
5. build the wheel offline and validate package, lock, config, schema,
   template, CLI, compatibility, and acceptance manifests;
6. record exact backups and previous managed-file/current state;
7. atomically install each managed file after rechecking its expected digest;
8. atomically switch `current` last;
9. durably record activation and the final immutable receipt;
10. run read-only postflight and report manual Core reload requirements.

The journal records the intended step and expected digests before each effect,
then its observed receipt afterward. Any failure before activation leaves the
old release active. A post-activation failure does not guess: it leaves a
recoverable journal and reports the exact recovery command.

`deploy.sh --dry-run` performs the complete read-only preflight and produces no
release, backup, journal, lock residue, template change, or symlink change.

## Rollback

`deploy.sh rollback <receipt-or-version>` selects an exact retained release and
its managed-file set. It:

- verifies release integrity and the target receipt;
- refuses dirty development releases as unattended targets;
- verifies every currently managed file still matches the installing receipt;
- backs up and restores only opcflow-owned managed files;
- switches `current` only after managed files are ready;
- preserves local overrides, Run state, certification history, Core state,
  terminals, workspaces, and credentials;
- emits a new transaction journal and receipt.

Rollback refuses to overwrite intervening user edits or unowned files. It
changes future command resolution only; it never changes the code or semantics
already loaded in a live Coordinator.

## Interrupted deployment recovery

A later deploy or rollback first checks for abandoned journals. Reconciliation
uses exact file and symlink digests, never timestamps or assumptions.

- Before activation, recovery removes only staging content owned by that
  operation and restores any managed file whose expected post-effect receipt
  is present and unmodified.
- After activation, automatic cleanup is forbidden. The operator chooses
  `recover --complete <operation-id>` or
  `recover --rollback <operation-id>`.
- Either path is idempotent, verifies all current digests, refuses intervening
  edits, and creates its own journal and receipt.
- Ambiguous ownership, missing backups, corrupt journals, or unexpected
  digests fail with inspection-only exit 23.

Deployment recovery takes no Run lock, sends no Core message or event, and
does not stop or re-exec a Coordinator.

## Active Run and release compatibility

Run admission immutably records:

- creating release ID and complete compatibility-manifest digest;
- all state, canonicalization, business, Workflow, Gate, Artifact, Schema,
  Project, provider, and configuration identities already required by the
  Run-state contract.

A binary may mutate or resume a Run only when its manifest declares the pinned
state readable and writable and it implements the exact pinned semantics.
Otherwise `status`, `inspect`, and `export` remain read-only, while every
mutation exits 23 and names the required retained release when known.

No active, stopped, `human_required`, or externally active Run is automatically
migrated. The first implementation has no in-place migration:

- compatible Runs resume unchanged;
- incompatible incomplete Runs use the pinned retained release or start a new
  Run;
- terminal Runs remain immutable and inspectable.

A future offline migrator must acquire the Run lock, prove the absence of live
terminals, leases, processes, devices, and unresolved effects, and create a
copy-on-write Run directory with a migration manifest. It verifies every
digest and permanently preserves the source. Partial source mutation is never
allowed.

## Retention and garbage collection

There is no scheduled or automatic garbage collection in the first release.
An explicit dry-run-first GC may remove only releases that are:

- not `current` and not a rollback target required by an incomplete
  transaction;
- not pinned by a nonterminal Run;
- not the last compatible reader/exporter for retained terminal Runs;
- not referenced by a live Coordinator process;
- not required to interpret a retained deployment or migration receipt.

GC never removes Run state, receipts, certification history, local overrides,
backups still referenced by receipts, or user files. An uncertain reference
makes a release ineligible.

## Provider certification selection

Qualification history is immutable. A T4 pass is selected only by an exact key
containing:

- Core executable identity, version, protocol, and schema digest;
- Provider executable realpath, binary digest, and reported version;
- resolved provider, model, launcher, and permission profiles;
- wrapper and native-template digests;
- probe version, OS, and architecture;
- every effective non-secret local override digest that influences launch or
  capability.

An unexpired pass may be reused only when the complete relevant key is
byte-identical. An unrelated document or package change need not invalidate
it. Any executable replacement, override change, template/launcher change,
Core/schema change, probe change, newer failure, or seven-day expiry
invalidates it immediately.

A multi-role qualification freezes the first observed executable path, binary
digest, and reported version for each configured Provider identity. Every
later role and the final catalog boundary must observe the same identity or the
qualification fails closed with `provider_identity_changed`. A catalog result
also rejects otherwise passing records whose Core, Provider, probe, OS, or
architecture identities differ; mixed identities can never report `ready`.

Deploy and rollback preserve history but select only records matching the
newly active release context. Missing certification fails closed. There is no
fallback to a different Provider, profile, model, or permission set.

## Operational records and diagnostics

Every deploy, rollback, recovery, doctor call, and Coordinator Run operation
has a stable operation ID. Deployment operations write append-only `events.jsonl`
and a final immutable receipt beneath their operation directory. Run-time
events remain in the pinned Run directory.

Records contain only:

- UTC time, operation ID, phase, stable reason code, and outcome;
- release/config/schema/Core/provider fingerprints;
- managed-path identity and expected/observed digests;
- references and digests for relevant Artifacts and receipts.

Records do not copy Artifact bodies, prompts, terminal output, environment
values, command-line secrets, credentials, auth-store content, provider
transcripts, or unrelated repository/device data.

`herdr-flow doctor --json` is read-only and checks:

- installation layout, ownership, modes, symlinks, and release integrity;
- compatibility, config, schema, Core, Provider, and Project readiness;
- Provider certification key, mismatch fields, age, and latest outcome;
- Run readability and required retained releases;
- pending or abandoned deployment transactions.

It does not launch a terminal, invoke a Provider, mutate Core/doc state, acquire
a device, run a build/test, or change a Run.

`herdr-flow diagnose <run> --json` explains admission, resume, terminal
reconciliation, Gate, qualification, and external-effect failures by stable
reason code and digest/reference. Human output is concise. JSON is the stable
automation surface, and diagnostics use stderr without contaminating stdout.

An explicit support-bundle command exports only an allowlisted manifest,
redacted diagnostic records, receipts, and requested Artifact metadata.
Artifact bodies and provider transcripts require explicit opt-in for exact
named files and still pass redaction. Prompts, environment values, credentials,
tokens, and auth stores are never exportable.

## Path and permission safety

Before every write, deployment resolves and validates the destination,
ancestors, ownership, mode, filesystem, and allowed root. It rejects:

- symlink escapes and path traversal;
- non-user-owned destinations;
- world-writable parents;
- activation across filesystems;
- realpaths outside declared release, config, state, and managed-template
  roots;
- special files where a regular file, directory, or symlink is expected.

Private state, locks, journals, backups, certification records, and local
overrides use user-only permissions. Executables and portable configuration
may be readable by other users but are writable only by the owner. Deployment
never weakens an existing safer mode.

## Exit and automation behavior

Deployment-facing commands reuse the stable CLI exit classes:

- 0 for a completed read or successful transaction;
- 2 for usage or input validation errors;
- 4 for deployment or Run ownership conflicts;
- 10 for configuration, platform, Core, Provider, Project, or readiness
  failure before admission;
- 23 for incompatible, corrupt, or ambiguous durable state that permits
  inspection only;
- 70 for an unexpected internal error.

Receipts and JSON output, not human text, are the automation contract.

## Verification requirements

Implementation is not complete until the acceptance catalog covers:

- clean, dirty-development, unsupported-host, path-escape, ownership, mode,
  cross-device, and altered-release preflight;
- atomic activation, every crash boundary, abandoned lock/journal handling,
  idempotent complete/rollback recovery, and user-edit conflict refusal;
- managed-template ownership, backup, collision, upgrade, rollback, and
  unrelated-file preservation;
- exact Core/config/state admission and exit 10/23 behavior;
- pinned-release resume, incompatible inspection, retention, and GC
  eligibility;
- every Provider-certification invalidation key and seven-day expiry;
- structured record schemas, stdout/stderr separation, redaction, and
  support-bundle allowlisting;
- proof that deploy/rollback/recovery never touches default Core state, live
  terminals, Runs, workspaces, credentials, or devices.

T0/T1 cover pure compatibility, transaction, path, redaction, and filesystem
behavior. T2 covers Coordinator admission/resume decisions against scripted
state. T3 qualifies the exact Core tuple in isolation. T4/T5 remain
fingerprinted deployment qualifications and are never run implicitly by
deploy.

## Deferred behavior

The first release does not provide:

- in-place Run migration;
- automatic or scheduled release GC;
- Core restart/reload;
- remote installation or a development-server workspace provider;
- Linux, x86_64, container, network-filesystem, system-wide, or multi-user
  support;
- package signing or publisher-authenticity verification;
- a graphical deployment or recovery interface.

These require a new versioned decision and qualification evidence. They cannot
be inferred from a compatible semantic version.

## Planning-time observations

The following were observed during planning and are not qualification records:

- Herdr Core/`hc` 0.1.21;
- OpenRPC 1.3.2 and protocol generation 1;
- TRAE CLI 0.215.1-alpha.5;
- Python 3.12.11 on arm64 macOS;
- the existing `deploy.sh` performs blind recursive Herdr-template copying and
  does not yet implement this contract;
- the existing `dev`, `review`, and `test` templates invoke Claude directly
  and are not final provider-neutral launcher templates.

No release, deploy, rollback, Core, Provider, Project build, or device
qualification was executed while defining this contract.
