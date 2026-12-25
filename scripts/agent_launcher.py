#!/usr/bin/env python3
"""Thin native agent launcher: read role configuration, show/resolve it or exec the CLI."""
from __future__ import annotations

import argparse
import copy
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
try:
    import tomllib
except ImportError:
    import tomli as tomllib

# Resolve repository imports even when invoked through a deployed symlink.
sys.path.insert(0, str(Path(__file__).resolve().parent))

ROLES = ('coordinator', 'researcher', 'scope', 'document', 'developer', 'reviewer', 'tester')
COORDINATOR, WORKER_ROLES = ROLES[0], ROLES[1:]
FLOW = 'herdr-simple'
# Core records the launched template as a bare name. Only these names are
# recognized as repository-managed; any other name is a user template whose
# role is never guessed. Legacy names only inspect pre-migration installs.
LEGACY_TEMPLATE_ROLES = {'dev': 'developer', 'review': 'reviewer', 'test': 'tester'}
MANAGED_TEMPLATE_ROLES = {role: role for role in ROLES}
MANAGED_TEMPLATE_ROLES.update(LEGACY_TEMPLATE_ROLES)
# The six repository worker templates are dispatched only by a Coordinator.
WORKER_TEMPLATES = frozenset(WORKER_ROLES)
EXAMPLE = Path(__file__).resolve().parents[1] / 'config/agents-role.example.toml'
IDENTIFIER = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}\Z')


class PolicyError(ValueError):
    pass


def _table(value, allowed, where):
    if not isinstance(value, dict):
        raise PolicyError(f'{where}: expected a table')
    extra = set(value) - set(allowed)
    if extra:
        raise PolicyError(f'{where}: unsupported fields {sorted(extra)}')
    return value


def _text(value, where, empty=False):
    if not isinstance(value, str) or '\x00' in value or (not empty and not value.strip()):
        raise PolicyError(f'{where}: expected a nonempty string without NUL')
    return value


def _argv(value, where, nonempty=False):
    if not isinstance(value, list) or (nonempty and not value):
        raise PolicyError(f'{where}: expected an argv array')
    return [_text(item, where) for item in value]


def _read(path):
    try:
        with Path(path).open('rb') as stream:
            return tomllib.load(stream)
    except (OSError, ValueError) as error:
        raise PolicyError(f'{path}: {error}') from error


def _validate(data, path, project=False):
    if not isinstance(data, dict) or type(data.get('schema_version')) is not int or data['schema_version'] != 3:
        raise PolicyError(f'{path}: requires schema_version = 3; migrate legacy runtime/model strategies to agent/model')
    _table(data, ('schema_version', 'roles') if project else
           ('schema_version', 'defaults', 'agents', 'roles'), str(path))
    if not project:
        defaults = _table(data.get('defaults', {}), ('agent', 'permission_mode'), f'{path}:defaults')
        _text(defaults.get('agent'), f'{path}:defaults.agent')
        if defaults.get('permission_mode', 'bypass_permissions') not in ('default', 'bypass_permissions'):
            raise PolicyError(f'{path}:defaults.permission_mode must be default or bypass_permissions')
        agents = data.get('agents')
        if not isinstance(agents, dict) or not agents:
            raise PolicyError(f'{path}: agents profiles are required')
        for name, profile in agents.items():
            if not IDENTIFIER.fullmatch(name):
                raise PolicyError(f'{path}: invalid agent alias {name!r}')
            _table(profile, ('command', 'model', 'model_args', 'bypass_args'), f'{path}:agents.{name}')
            _argv(profile.get('command'), f'{path}:agents.{name}.command', True)
            for field in ('model_args', 'bypass_args'):
                _argv(profile.get(field, []), f'{path}:agents.{name}.{field}')
            if 'model' in profile:
                _text(profile['model'], f'{path}:agents.{name}.model', True)
        if defaults['agent'] not in agents:
            raise PolicyError(f'{path}: default agent is undefined')
    roles = data.get('roles', {})
    if not isinstance(roles, dict):
        raise PolicyError(f'{path}:roles must be a table')
    for role, entry in roles.items():
        if role not in ROLES:
            raise PolicyError(f'{path}: unknown role {role!r}')
        _table(entry, ('agent', 'model', 'skills'), f'{path}:roles.{role}')
        for field in ('agent', 'model'):
            if field in entry:
                _text(entry[field], f'{path}:roles.{role}.{field}', field == 'model')
        if not project and entry.get('agent', data['defaults']['agent']) not in data['agents']:
            raise PolicyError(f'{path}:roles.{role}: undefined agent {entry.get("agent")}')
        if 'skills' in entry:
            from agent_role_skills import validate_names, SkillError
            try:
                validate_names(entry['skills'])
            except SkillError as error:
                raise PolicyError(f'{path}:roles.{role}: {error}') from error
    return data


def load_config(workspace=None, global_config=None):
    """Missing machine config uses the repository defaults; explicit missing paths fail."""
    workspace = Path(workspace or Path.cwd()).expanduser().resolve(strict=True)
    if not workspace.is_dir():
        raise PolicyError(f'workspace is not a directory: {workspace}')
    configured = global_config or os.environ.get('OPCFLOW_AGENTS_ROLE_CONFIG')
    machine = Path(configured).expanduser() if configured else Path(
        os.environ.get('XDG_CONFIG_HOME', str(Path.home() / '.config'))) / 'opcflow/agents_role.toml'
    if not machine.exists() and not configured:
        legacy = machine.with_name('agent-model-policy.toml')
        if legacy.exists():
            raise PolicyError(f'{legacy}: legacy configuration detected; migrate to {machine} (schema 3)')
    source = machine if configured or machine.exists() else EXAMPLE
    global_data = _validate(_read(source), source)
    project_path = workspace / '.herdr/agents_role.toml'
    project = _validate(_read(project_path), project_path, True) if project_path.exists() else {'schema_version': 3, 'roles': {}}
    for path, data in ((source, global_data), (project_path, project)):
        for role, entry in data.get('roles', {}).items():
            if entry.get('agent', global_data['defaults']['agent']) not in global_data['agents']:
                raise PolicyError(f'{path}:roles.{role}: undefined agent {entry.get("agent")}')
    return {'workspace': str(workspace), 'global_config': str(machine), 'global_source': str(source),
            'global_explicit': bool(configured), 'project_config': str(project_path),
            'global': global_data, 'project': project}


def resolve_role(config, role):
    if role not in ROLES:
        raise PolicyError(f'unknown role {role!r}; expected one of {ROLES}')
    data = config['global']
    base = data.get('roles', {}).get(role, {})
    override = config['project'].get('roles', {}).get(role, {})
    base_agent = base.get('agent', data['defaults']['agent'])
    agent = override.get('agent', base_agent)
    profile = data['agents'][agent]
    # A project changing agent does not inherit a model from the previous agent.
    model = override.get('model', base.get('model', profile.get('model')) if agent == base_agent else profile.get('model'))
    model = model or None  # empty string explicitly selects the CLI native default
    command = list(profile['command'])
    if model:
        if not profile.get('model_args'):
            raise PolicyError(f'{config["global_source"]}: agent {agent} needs model_args for explicit model')
        command += profile['model_args'] + [model]
    permissions = data['defaults'].get('permission_mode', 'bypass_permissions')
    if permissions == 'bypass_permissions':
        command += profile.get('bypass_args', [])
    launch = {'agent': agent, 'model': model, 'argv': command}
    digest = hashlib.sha256(json.dumps(launch, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return {'role': role, 'workspace': config['workspace'], **launch, 'launch_digest': 'sha256:' + digest,
            'skills': override.get('skills', base.get('skills', [])), 'permission_mode': permissions,
            'bypass_requested': permissions == 'bypass_permissions' and bool(profile.get('bypass_args')),
            'global_config': config['global_config'], 'global_source': config['global_source'],
            'project_config': config['project_config']}


def core_terminal(address=None):
    address = address or os.environ.get('HC_TERMINAL_ID')
    args = ['hc', 'get'] + ([address] if address else []) + ['--json']
    result = subprocess.run(args, capture_output=True, text=True, timeout=10)
    if result.returncode:
        raise PolicyError(f'current Herdr terminal unavailable: {result.stderr.strip() or result.stdout.strip()}')
    terminal = json.loads(result.stdout)
    if terminal.get('state') != 'live' or not terminal.get('address'):
        raise PolicyError('current Herdr terminal is not live')
    return terminal


def template_role(terminal):
    """Canonical role of a recognized managed Core template; None when absent or custom."""
    template = terminal.get('template') if isinstance(terminal, dict) else None
    return MANAGED_TEMPLATE_ROLES.get(template) if isinstance(template, str) else None


def _require_template_agreement(role, terminal):
    launched = template_role(terminal)
    if launched is not None and launched != role:
        raise PolicyError(f'command role {role!r} differs from Core template {terminal.get("template")!r} (role {launched!r})')


def effective_role(role, workspace=None, global_config=None, terminal=None):
    """Resolve the command role; Core context may confirm it but never selects another role."""
    if terminal is not None:
        labels = terminal.get('labels') or {}
        template = terminal.get('template')
        if isinstance(template, str) and template in WORKER_TEMPLATES:
            # A repository worker template is always started by a Coordinator.
            # Without a Core-reported parent and worker labels it has no managed
            # identity, so it is rejected instead of becoming an orphan worker.
            if not terminal.get('parent'):
                raise PolicyError(f'worker template {template!r} requires a Coordinator parent terminal')
            if labels.get('flow') != FLOW:
                raise PolicyError(f'worker template {template!r} requires Simple Flow worker labels')
        if labels.get('flow') == FLOW:
            # A Simple Flow worker's labels define its identity. The command
            # role and a known managed template must both agree with them.
            if not labels.get('role') or not labels.get('workspace'):
                raise PolicyError('simple worker requires role and source workspace labels')
            if role == COORDINATOR or labels['role'] not in WORKER_ROLES:
                raise PolicyError(f'role {COORDINATOR!r} is not a Simple Flow worker; a Coordinator never becomes a worker')
            if role != labels['role']:
                raise PolicyError(f'command role {role!r} differs from Simple Flow label role {labels["role"]!r}')
            _require_template_agreement(role, terminal)
            role, workspace = labels['role'], labels['workspace']
        else:
            if template_role(terminal) == COORDINATOR and terminal.get('parent'):
                raise PolicyError('nested Coordinator template launch is rejected; start the Coordinator template with no parent')
            _require_template_agreement(role, terminal)
    return resolve_role(load_config(workspace, global_config), role)


def validate_executable(role):
    if not shutil.which(role['argv'][0]):
        raise PolicyError(f'CLI executable unavailable: {role["argv"][0]} (config: {role["global_source"]})')
    return role


def _file_snapshot(path):
    """Describe both the named path and the file it currently resolves to."""
    named = Path(path).expanduser().absolute()
    try:
        link = os.readlink(named) if named.is_symlink() else None
        canonical = named.resolve(strict=True)
        content = canonical.read_bytes()
        info = canonical.stat()
        return {'path': str(named), 'canonical_path': str(canonical), 'symlink': link,
                'exists': True, 'device': info.st_dev, 'inode': info.st_ino,
                'digest': 'sha256:' + hashlib.sha256(content).hexdigest()}
    except FileNotFoundError:
        return {'path': str(named), 'canonical_path': str(named.resolve(strict=False)),
                'symlink': None, 'exists': False, 'device': None, 'inode': None, 'digest': None}
    except OSError as error:
        raise PolicyError(f'{named}: cannot inspect config path: {error}') from error


def _editor_revision(config, scope):
    target = config['project_config'] if scope == 'project' else config['global_config']
    dependency_paths = [config['global_source']]
    if Path(config['project_config']).exists():
        dependency_paths.append(config['project_config'])
    dependencies = []
    for path in dependency_paths:
        snapshot = _file_snapshot(path)
        if snapshot not in dependencies:
            dependencies.append(snapshot)
    return {'scope': scope, 'target': _file_snapshot(target), 'dependencies': dependencies}


def _consistent_editor_config(workspace, global_config, scope, discovered=None):
    """Return a parse bracketed by identical dependency snapshots."""
    current = discovered or load_config(workspace, global_config)
    for _attempt in range(3):
        before = _editor_revision(current, scope)
        parsed = load_config(workspace, global_config)
        after = _editor_revision(parsed, scope)
        if before == after:
            return parsed, after
        current = parsed
    raise PolicyError('configuration conflict: files changed while reading; retry')


def _consistent_reload(config, scope):
    global_config = config['global_config'] if config.get('global_explicit') else None
    return _consistent_editor_config(config['workspace'], global_config, scope)


def _source_for(config, role):
    global_data, project_data = config['global'], config['project']
    base = global_data.get('roles', {}).get(role, {})
    override = project_data.get('roles', {}).get(role, {})
    if 'agent' in override:
        agent, agent_source = override['agent'], 'project'
    elif 'agent' in base:
        agent, agent_source = base['agent'], 'global-role'
    else:
        agent, agent_source = global_data['defaults']['agent'], 'global-default'
    if 'model' in override:
        model_source = 'project' if override['model'] else 'cli-default'
    elif 'agent' in override and override['agent'] != base.get('agent', global_data['defaults']['agent']):
        model_source = 'agent-default' if global_data['agents'][agent].get('model') else 'cli-default'
    elif 'model' in base:
        model_source = 'global-role' if base['model'] else 'cli-default'
    else:
        model_source = 'agent-default' if global_data['agents'][agent].get('model') else 'cli-default'
    return agent_source, model_source


def _configured_value(entry, field):
    if field not in entry:
        return {'kind': 'inherit'}
    if field == 'model' and entry[field] == '':
        return {'kind': 'native'}
    return {'kind': 'set', 'value': entry[field]}


def _editor_result(config, scope, revision=None):
    revision = revision or _editor_revision(config, scope)
    selected = config['project'] if scope == 'project' else config['global']
    roles = []
    for role in ROLES:
        effective = resolve_role(config, role)
        agent_source, model_source = _source_for(config, role)
        entry = selected.get('roles', {}).get(role, {})
        inherited_config = copy.deepcopy(config)
        inherited_selected = inherited_config['project'] if scope == 'project' else inherited_config['global']
        inherited_entry = inherited_selected.get('roles', {}).get(role, {})
        inherited_entry.pop('agent', None)
        inherited_entry.pop('model', None)
        inherited = resolve_role(inherited_config, role)
        roles.append({'role': role, 'agent': effective['agent'], 'model': effective['model'],
                      'upper_agent': inherited['agent'], 'upper_model': inherited['model'],
                      'agent_source': agent_source, 'model_source': model_source,
                      'configured': {'agent': _configured_value(entry, 'agent'),
                                     'model': _configured_value(entry, 'model')}})
    return {'schema_version': 1, 'scope': scope, 'workspace': config['workspace'],
            'agents': sorted(config['global']['agents']), 'roles': roles,
            'target': revision['target'], 'revision': revision}


def _apply_changes(config, scope, changes):
    if not isinstance(changes, dict):
        raise PolicyError('changes must be an object keyed by role')
    result = copy.deepcopy(config)
    selected = result['project'] if scope == 'project' else result['global']
    roles = selected.setdefault('roles', {})
    for role, fields in changes.items():
        if role not in ROLES or not isinstance(fields, dict) or set(fields) - {'agent', 'model'}:
            raise PolicyError(f'invalid role edit: {role!r}')
        entry = roles.setdefault(role, {})
        for field, edit in fields.items():
            if not isinstance(edit, dict) or edit.get('kind') not in ('inherit', 'native', 'set'):
                raise PolicyError(f'roles.{role}.{field}: invalid edit')
            kind = edit['kind']
            if field == 'agent' and kind == 'native':
                raise PolicyError(f'roles.{role}.agent: native is only valid for model')
            if kind == 'inherit':
                entry.pop(field, None)
            elif kind == 'native':
                entry[field] = ''
            else:
                value = _text(edit.get('value'), f'roles.{role}.{field}', field == 'model')
                if field == 'agent' and value not in result['global']['agents']:
                    raise PolicyError(f'roles.{role}.agent: undefined agent {value!r}')
                entry[field] = value
        if not entry:
            roles.pop(role, None)
    _validate(result['global'], result['global_source'])
    _validate(result['project'], result['project_config'], True)
    for role in ROLES:
        resolve_role(result, role)
    return result


def _toml_string(value):
    return json.dumps(value, ensure_ascii=False)


def _replace_role_fields(text, role, fields):
    """Edit only a conventional [roles.NAME] table, or append one."""
    lines = text.splitlines(keepends=True)
    header = re.compile(rf'^\s*\[roles\.{re.escape(role)}\]\s*(?:#.*)?(?:\r?\n)?$')
    indexes = [index for index, line in enumerate(lines) if header.match(line)]
    dotted = re.compile(rf'^\s*roles\.{re.escape(role)}(?:\.|\s*=)')
    if len(indexes) > 1 or any(dotted.match(line) for line in lines):
        raise PolicyError(f'roles.{role}: ambiguous TOML layout; no changes written')
    if not indexes:
        if not fields:
            return text
        prefix = '' if not text or text.endswith(('\n', '\r')) else '\n'
        body = ''.join(f'{name} = {_toml_string(value)}\n' for name, value in fields.items())
        return text + prefix + f'\n[roles.{role}]\n' + body
    start = indexes[0] + 1
    end = next((index for index in range(start, len(lines)) if re.match(r'^\s*\[', lines[index])), len(lines))
    found = {}
    key_pattern = re.compile(r'^([ \t]*)(agent|model)([ \t]*)=')
    for index in range(start, end):
        match = key_pattern.match(lines[index])
        if match:
            if match.group(2) in found:
                raise PolicyError(f'roles.{role}.{match.group(2)}: duplicate key; no changes written')
            found[match.group(2)] = (index, match)
    for name in ('model', 'agent'):
        if name not in found:
            continue
        index, match = found[name]
        if name not in fields:
            del lines[index]
            end -= 1
            for key, (other, other_match) in list(found.items()):
                if other > index:
                    found[key] = (other - 1, other_match)
        else:
            raw = lines[index]
            newline = '\r\n' if raw.endswith('\r\n') else '\n' if raw.endswith('\n') else ''
            body = raw[:-len(newline)] if newline else raw
            quote = False
            escaped = False
            comment = ''
            for position in range(match.end(), len(body)):
                char = body[position]
                if escaped:
                    escaped = False
                elif char == '\\' and quote:
                    escaped = True
                elif char == '"':
                    quote = not quote
                elif char == '#' and not quote:
                    comment = body[position:]
                    break
            suffix = (' ' + comment.lstrip()) if comment else ''
            lines[index] = f'{match.group(1)}{name}{match.group(3)}= {_toml_string(fields[name])}{suffix}{newline}'
    additions = [f'{name} = {_toml_string(fields[name])}\n' for name in ('agent', 'model') if name in fields and name not in found]
    if additions:
        lines[start:start] = additions
    return ''.join(lines)


def _render_config_text(original, before, after, changes):
    text = original
    before_roles = before.get('roles', {})
    after_roles = after.get('roles', {})
    for role in changes:
        desired = {field: after_roles.get(role, {})[field] for field in ('agent', 'model')
                   if field in after_roles.get(role, {})}
        text = _replace_role_fields(text, role, desired)
    return text


def _artifact_identity(snapshot):
    return (snapshot.get('exists'), snapshot.get('device'), snapshot.get('inode'), snapshot.get('digest'))


def _expected_commit(snapshot, candidate, named=None):
    if _artifact_identity(snapshot) != _artifact_identity(candidate):
        return False
    if named is None:
        return True
    return (snapshot.get('path') == named.get('path')
            and snapshot.get('canonical_path') == named.get('canonical_path')
            and snapshot.get('symlink') == named.get('symlink'))


def _create_backup(canonical, content, mode):
    fd, name = tempfile.mkstemp(prefix=canonical.name + '.bak.', dir=canonical.parent)
    path = Path(name)
    try:
        with os.fdopen(fd, 'wb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise PolicyError(f'{path}: backup destination is not a regular file')
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(path, mode)
        return path
    except Exception:
        path.unlink(missing_ok=True)
        raise


def _verify_saved_changes(readback, updated, scope, changes):
    actual_roles = (readback['project'] if scope == 'project' else readback['global']).get('roles', {})
    expected_roles = (updated['project'] if scope == 'project' else updated['global']).get('roles', {})
    for role, fields in changes.items():
        actual = actual_roles.get(role, {})
        expected = expected_roles.get(role, {})
        for field in fields:
            if field in expected:
                if field not in actual or actual[field] != expected[field]:
                    raise PolicyError(f'readback conflict: roles.{role}.{field} was not saved')
            elif field in actual:
                raise PolicyError(f'readback conflict: roles.{role}.{field} should be inherited')


def _save_editor(config, loaded_revision, scope, changes, expected_revision):
    if not isinstance(expected_revision, dict):
        raise PolicyError('save requires the revision returned by read or preview')
    if loaded_revision != expected_revision:
        raise PolicyError('configuration conflict: files or target path changed; refresh before saving')
    target_name = Path(config['project_config'] if scope == 'project' else config['global_config'])
    updated = _apply_changes(config, scope, changes)
    source = target_name if target_name.exists() else Path(config['global_source']) if scope == 'global' else None
    original = source.read_text() if source else 'schema_version = 3\n'
    before = config['project'] if scope == 'project' else config['global']
    after = updated['project'] if scope == 'project' else updated['global']
    candidate = _render_config_text(original, before, after, changes)
    try:
        parsed = tomllib.loads(candidate)
    except (ValueError, TypeError) as error:
        raise PolicyError(f'edited config is invalid: {error}') from error
    _validate(parsed, target_name, scope == 'project')

    target_snapshot = loaded_revision['target']
    canonical = Path(target_snapshot['canonical_path'])
    canonical.parent.mkdir(parents=True, exist_ok=True)
    # Always lock a stable sidecar. Locking the config inode is unsafe because
    # atomic replacement changes that inode while the critical section is live.
    lock_path = canonical.with_name(canonical.name + '.lock')
    with lock_path.open('a+b') as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        _current, current_revision = _consistent_reload(config, scope)
        if current_revision != expected_revision:
            raise PolicyError('configuration conflict: files or target path changed; no changes written')
        old_content = canonical.read_bytes() if canonical.exists() else None
        old_mode = canonical.stat().st_mode & 0o777 if canonical.exists() else 0o600
        backup = None
        temporary = None
        candidate_snapshot = None
        replace_returned = False
        try:
            with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=canonical.parent,
                                             prefix='.' + canonical.name + '.', delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(candidate)
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temporary, old_mode)
            candidate_snapshot = _file_snapshot(temporary)
            if old_content is not None:
                backup = _create_backup(canonical, old_content, old_mode)
            # Temp/backup creation can take time. Reparse under snapshots and
            # compare the named path, canonical identity and content immediately
            # adjacent to the commit so late edits never get silently replaced.
            _latest, final_revision = _consistent_reload(config, scope)
            if final_revision != expected_revision:
                raise PolicyError('configuration conflict: files or target path changed before commit; no changes written')
            os.replace(temporary, canonical)
            replace_returned = True
            temporary = None
            committed_target = _file_snapshot(canonical)
            committed_named = _file_snapshot(target_name)
            if (not _expected_commit(committed_target, candidate_snapshot)
                    or not _expected_commit(committed_named, candidate_snapshot, target_snapshot)):
                raise PolicyError('configuration conflict: committed artifact ownership was lost')
            readback, readback_revision = _consistent_reload(config, scope)
            result = _editor_result(readback, scope, readback_revision)
            for role in changes:
                resolve_role(readback, role)
            _verify_saved_changes(readback, updated, scope, changes)
            # Do not classify an observed foreign file as ours: the target must
            # still be the exact temp inode/device/digest recorded before replace.
            if (not _expected_commit(_file_snapshot(canonical), candidate_snapshot)
                    or not _expected_commit(_file_snapshot(target_name), candidate_snapshot, target_snapshot)):
                raise PolicyError('configuration conflict: target changed during readback')
            result['backup_path'] = str(backup) if backup is not None else None
            return result
        except Exception:
            # A rollback artifact may be prepared early, but replacement/removal
            # happens only if our replace returned and the canonical target is
            # still the exact candidate artifact recorded before that replace.
            if replace_returned and candidate_snapshot is not None and old_content is not None:
                with tempfile.NamedTemporaryFile('wb', dir=canonical.parent,
                                                 prefix='.' + canonical.name + '.rollback.', delete=False) as stream:
                    rollback = Path(stream.name)
                    stream.write(old_content)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.chmod(rollback, old_mode)
                if _expected_commit(_file_snapshot(canonical), candidate_snapshot):
                    os.replace(rollback, canonical)
                else:
                    rollback.unlink(missing_ok=True)
            elif (replace_returned and candidate_snapshot is not None and old_content is None
                  and _expected_commit(_file_snapshot(canonical), candidate_snapshot)):
                canonical.unlink()
            raise
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)


def _codex_label(raw):
    """Codex display_name may carry a trailing '排N' suffix; strip it before showing."""
    trimmed = (raw or '').strip()
    label = re.sub(r'\s*排\d+\s*$', '', trimmed).strip()
    return label or trimmed


def _catalog_item(value, label, selectable=True, kind='model'):
    return {'value': value if selectable else None, 'label': label,
            'selectable': selectable, 'kind': kind}


def _catalog_response(agent, status, source, models=(), freshness=None, complete=False, message=None):
    return {'schema_version': 1, 'op': 'models', 'agent': agent, 'status': status,
            'source': source, 'freshness': freshness, 'complete': bool(complete),
            'message': message, 'models': list(models)}


def _read_catalog_json(path):
    try:
        if path.stat().st_size > 8 * 1024 * 1024:
            raise ValueError('catalog is too large')
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, TypeError) as error:
        raise PolicyError('model catalog cache is unavailable or malformed') from error


def _dedupe_catalog(items):
    seen, result = set(), []
    for item in items:
        key = (item['value'], item['label'], item['selectable'])
        if key not in seen:
            seen.add(key)
            result.append(item)
    return result


def _catalog_command_context(command):
    executable = Path(command[0]).name.lower() if command else ''
    allowed = {'codex': {'--no-alt-screen', '--no-daemon'}, 'traecli': {'--no-daemon'},
               'traex': {'--no-daemon'}, 'claude': set()}
    if executable not in allowed:
        return executable, False
    return executable, all(argument in allowed[executable] for argument in command[1:])


def discover_models(config, agent):
    if agent not in config['global']['agents']:
        raise PolicyError(f'undefined agent alias {agent!r}')
    profile = config['global']['agents'][agent]
    command = profile.get('command') or []
    executable, safe_context = _catalog_command_context(command)
    if not safe_context:
        return _catalog_response(agent, 'unavailable', 'Unsupported command context',
                                 message='Configured command/profile cannot be cataloged safely; use Custom')
    if executable in ('traecli', 'traex'):
        # --no-daemon is only valid for interactive sessions; keep it out of the
        # catalog query without mutating the configured launch command.
        catalog_command = command[:1] + [argument for argument in command[1:]
                                         if argument != '--no-daemon']
        try:
            result = subprocess.run(catalog_command + ['models', '--json'], capture_output=True, text=True,
                                    timeout=5, check=False)
            if result.returncode:
                return _catalog_response(agent, 'unavailable', 'TRAE native model list',
                                         message='native model list command failed')
            payload = json.loads(result.stdout)
            if not isinstance(payload, list):
                raise ValueError('expected array')
            items, missing = [], 0
            for entry in payload:
                if not isinstance(entry, dict) or not isinstance(entry.get('name'), str):
                    continue
                selector = entry.get('config_name')
                if isinstance(selector, str) and selector.strip():
                    items.append(_catalog_item(selector, entry['name']))
                else:
                    missing += 1
                    items.append(_catalog_item(None, entry['name'], False))
            status = 'partial' if missing else 'available'
            return _catalog_response(agent, status, 'TRAE native model list', _dedupe_catalog(items),
                                     complete=not missing,
                                     message='Some entries have no CLI selector' if missing else None)
        except (OSError, ValueError, TypeError, subprocess.TimeoutExpired):
            return _catalog_response(agent, 'unavailable', 'TRAE native model list',
                                     message='native model list unavailable')
    if executable == 'codex':
        if os.environ.get('OPENAI_BASE_URL'):
            return _catalog_response(agent, 'unavailable', 'Unsupported Codex provider context',
                                     message='Provider routing has no matching catalog; use Custom')
        home = Path(os.environ.get('CODEX_HOME', str(Path.home() / '.codex'))).expanduser()
        try:
            payload = _read_catalog_json(home / 'models_cache.json')
            entries = payload.get('models') if isinstance(payload, dict) else None
            if not isinstance(entries, list):
                raise PolicyError('model catalog cache is unavailable or malformed')
            items = [_catalog_item(entry['slug'], _codex_label(entry.get('display_name') or entry['slug']))
                     for entry in entries if isinstance(entry, dict)
                     and entry.get('visibility') == 'list' and isinstance(entry.get('slug'), str)
                     and entry['slug'].strip()]
            return _catalog_response(agent, 'cached', 'Codex account cache', _dedupe_catalog(items),
                                     freshness=payload.get('fetched_at'), complete=False,
                                     message='Cached list may be incomplete or stale')
        except PolicyError:
            return _catalog_response(agent, 'unavailable', 'Codex account cache',
                                     message='cache unavailable; use Custom')
    if executable == 'claude':
        if any(os.environ.get(name) for name in (
                'CLAUDE_CODE_USE_BEDROCK', 'CLAUDE_CODE_USE_VERTEX', 'CLAUDE_CODE_USE_FOUNDRY')):
            return _catalog_response(agent, 'unavailable', 'Unsupported Claude provider context',
                                     message='Provider mode has no matching catalog; use Custom')
        endpoint = os.environ.get('ANTHROPIC_BASE_URL')
        home = Path(os.environ.get('CLAUDE_CONFIG_DIR', str(Path.home() / '.claude'))).expanduser()
        try:
            payload = _read_catalog_json(home / 'cache/gateway-models.json')
            if endpoint and (not isinstance(payload, dict) or
                             not isinstance(payload.get('baseUrl'), str) or
                             payload['baseUrl'].rstrip('/') != endpoint.rstrip('/')):
                return _catalog_response(agent, 'unavailable', 'Unsupported Claude provider context',
                                         message='Provider endpoint does not match cached list; use Custom')
            entries = payload.get('models') if isinstance(payload, dict) else None
            if not isinstance(entries, list):
                raise PolicyError('model catalog cache is unavailable or malformed')
            items = [_catalog_item(entry['id'], entry.get('display_name') or entry['id'])
                     for entry in entries if isinstance(entry, dict)
                     and isinstance(entry.get('id'), str) and entry['id'].strip()]
            return _catalog_response(agent, 'cached', 'Claude gateway account cache',
                                     _dedupe_catalog(items), freshness=payload.get('fetchedAt'),
                                     complete=False, message='Gateway cache is not a universal model list')
        except PolicyError:
            if endpoint:
                return _catalog_response(agent, 'unavailable', 'Unsupported Claude provider context',
                                         message='Matching provider cache unavailable; use Custom')
            try:
                result = subprocess.run(command + ['--help'], capture_output=True, text=True,
                                        timeout=3, check=False)
                help_text = result.stdout + '\n' + result.stderr if result.returncode == 0 else ''
                aliases = [_catalog_item(name, name.title(), True, 'alias')
                           for name in ('fable', 'opus', 'sonnet')
                           if re.search(rf'(?<![A-Za-z0-9_-]){name}(?![A-Za-z0-9_-])', help_text, re.I)]
                if aliases:
                    return _catalog_response(agent, 'aliases', 'Claude installed help aliases', aliases,
                                             complete=False, message='Aliases may move; Custom remains available')
            except (OSError, subprocess.TimeoutExpired):
                pass
            return _catalog_response(agent, 'unavailable', 'Claude installed help aliases',
                                     message='cache/help unavailable; use Custom')
    return _catalog_response(agent, 'unavailable', 'Unsupported custom command',
                             message='No safe model-list adapter; use Custom')


def models_request(request):
    agent = _text(request.get('agent'), 'agent alias')
    config = load_config(request.get('workspace'), request.get('global_config'))
    return discover_models(config, agent)


def editor_request(request):
    if not isinstance(request, dict):
        raise PolicyError('request must be a JSON object')
    op = request.get('op')
    if op == 'models':
        return models_request(request)
    scope = request.get('scope', 'project')
    if op not in ('read', 'preview', 'save') or scope not in ('project', 'global'):
        raise PolicyError('request op must be read, preview or save and scope must be project or global')
    config, revision = _consistent_editor_config(
        request.get('workspace'), request.get('global_config'), scope)
    if op == 'read':
        return _editor_result(config, scope, revision)
    if op == 'preview':
        changed = _apply_changes(config, scope, request.get('changes', {}))
        return _editor_result(changed, scope, revision)
    return _save_editor(config, revision, scope, request.get('changes', {}), request.get('revision'))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('show', 'resolve', 'launch'):
        entry = sub.add_parser(name)
        entry.add_argument('--workspace')
        entry.add_argument('--global-config')
        if name != 'show':
            entry.add_argument('--role', required=True, choices=ROLES)
            entry.add_argument('--terminal', help='explicit Core address for labelled worker context')
            if name == 'resolve':
                entry.add_argument('--check-command', action='store_true')
            else:
                entry.add_argument('--dry-run', action='store_true')
    editor = sub.add_parser('config-json', help='read, preview or save role config using one JSON request')
    request_group = editor.add_mutually_exclusive_group(required=True)
    request_group.add_argument('--request', help='literal JSON request argv (never evaluated by a shell)')
    request_group.add_argument('--stdin', action='store_true', help='read one JSON request from stdin')
    # Menu entry for a top-level Coordinator. It only starts the Core template;
    # the template's own command resolves the configured agent and model.
    sub.add_parser('start-coordinator', help='start a Coordinator through the Core template, from the current directory')
    args = parser.parse_args(argv)
    try:
        if args.command == 'start-coordinator':
            # --no-parent: no parent even when started from a terminal. --bg: return at once.
            # --cwd: keep the folder the menu launched in; through the API it would be Core's.
            os.execvp('hc', ['hc', 'run', '--bg', '--no-parent', '--cwd', os.getcwd(),
                             'coordinator', 'Ready. Wait for the user\'s first instruction.'])
        if args.command == 'config-json':
            payload = sys.stdin.read() if args.stdin else args.request
            result = editor_request(json.loads(payload))
        elif args.command == 'show':
            config = load_config(args.workspace, args.global_config)
            result = {role: resolve_role(config, role) for role in ROLES}
        else:
            terminal = core_terminal(args.terminal) if args.terminal or (
                args.command == 'launch' and os.environ.get('HC_TERMINAL_ID')) else None
            result = effective_role(args.role, args.workspace, args.global_config, terminal)
            if args.command == 'launch' or args.check_command:
                validate_executable(result)
            if args.command == 'launch' and not args.dry_run:
                if terminal and (terminal.get('labels') or {}).get('flow') == 'herdr-simple':
                    labels = terminal['labels']
                    if labels.get('launch_digest') != result['launch_digest']:
                        raise PolicyError('launch configuration changed after hc run; inspect terminal before replacing')
                    if labels.get('agent') != result['agent'] or labels.get('model') != (result['model'] or 'native-default'):
                        raise PolicyError('worker agent/model labels differ from launch configuration')
                os.environ['OPCFLOW_AGENT_ROLE'] = result['role']
                os.execvp(result['argv'][0], result['argv'])
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    except (PolicyError, OSError, ValueError, subprocess.TimeoutExpired) as error:
        print(json.dumps({'error': str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
