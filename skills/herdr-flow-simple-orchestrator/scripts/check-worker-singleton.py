#!/usr/bin/env python3
"""Read-only Core singleton decision for parent + source workspace + logical role."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

FLOW = 'herdr-simple'
ROLES = ('researcher', 'document', 'scope', 'developer', 'reviewer', 'tester')


def _hc(*args):
    result = subprocess.run(['hc', *args, '--json'], capture_output=True, text=True, timeout=10)
    if result.returncode:
        raise ValueError(result.stderr.strip() or result.stdout.strip())
    return json.loads(result.stdout)


def worker_name(parent, workspace, role):
    key = json.dumps([parent, str(Path(workspace).resolve()), role], separators=(',', ':'))
    return f'hs-{role}-' + hashlib.sha256(key.encode()).hexdigest()[:16]


def _role(labels):
    explicit = labels.get('role')
    if explicit is not None:
        return 'researcher' if explicit == 'research' else explicit
    stage = labels.get('stage', '')
    for prefix, role in (('scope-plan', 'scope'), ('development', 'developer'),
                         ('repair', 'developer'), ('review', 'reviewer'),
                         ('test', 'tester'), ('research', 'researcher'), ('document', 'document')):
        if stage == prefix or stage.startswith(prefix + '-'):
            return role
    return None


def decide(terminals, parent, workspace, role, launch_digest=None, result_handled=False):
    if role not in ROLES:
        raise ValueError(f'invalid logical role: {role}')
    workspace = str(Path(workspace).resolve(strict=True))
    name = worker_name(parent, workspace, role)
    matches, problems = [], []
    for terminal in terminals:
        if terminal.get('state') != 'live':
            continue
        labels = terminal.get('labels') or {}
        owned = terminal.get('parent') == parent and labels.get('flow') == FLOW
        if owned:
            source = labels.get('workspace')
            if not source:
                problems.append(f'{terminal.get("address")}: legacy worker has no source workspace; inspect before adoption')
                continue
            if str(Path(source).resolve()) != workspace:
                owned = False
            elif _role(labels) not in ROLES:
                problems.append(f'{terminal.get("address")}: cannot map logical role')
                continue
            elif _role(labels) != role:
                owned = False
        if owned:
            matches.append(terminal)
        elif terminal.get('name') == name:
            problems.append(f'{terminal.get("address")}: stable name is occupied by another identity')
    base = {'name': name, 'parent': parent, 'workspace': workspace, 'role': role}
    if problems or len(matches) > 1:
        return {**base, 'decision': 'blocked', 'problems': problems,
                'terminals': [item['address'] for item in matches]}
    if not matches:
        return {**base, 'decision': 'create'}
    terminal = matches[0]
    # Names aid navigation; labels define identity. Preserve older live names
    # so a naming-format update never rejects or recreates a reusable worker.
    base['name'] = terminal.get('name') or name
    status = terminal.get('status')
    status = status.get('state') if isinstance(status, dict) else status
    base.update(terminal=terminal['address'], status=status, created_ms=terminal.get('created_ms'))
    if status == 'working':
        return {**base, 'decision': 'wait'}
    if status in ('blocked', 'error'):
        return {**base, 'decision': 'inspect'}
    if status not in ('idle', 'done'):
        return {**base, 'decision': 'blocked', 'problems': ['unknown readiness; inspect get/read, do not resend']}
    if not result_handled:
        return {**base, 'decision': 'collect'}
    if launch_digest and (terminal.get('labels') or {}).get('launch_digest') != launch_digest:
        return {**base, 'decision': 'replace_when_ready'}
    return {**base, 'decision': 'reuse', 'send_condition': 'idle' if status == 'idle' else None}


def check_role(parent, workspace, role, launch_digest=None, result_handled=False):
    current = _hc('get', parent)
    if current.get('state') != 'live':
        raise ValueError('Coordinator terminal is not live')
    parent = current['address']
    listing = _hc('ls', '--all')
    terminals = [_hc('get', item['address']) for item in listing.get('terminals', [])
                 if item.get('state') == 'live']
    return decide(terminals, parent, workspace, role, launch_digest, result_handled)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['check'])
    parser.add_argument('--coordinator', required=True)
    parser.add_argument('--workspace', required=True)
    parser.add_argument('--role', required=True, choices=ROLES)
    parser.add_argument('--launch-digest')
    parser.add_argument('--result-handled', action='store_true')
    args = parser.parse_args(argv)
    try:
        result = check_role(args.coordinator, args.workspace, args.role, args.launch_digest, args.result_handled)
        print(json.dumps(result, sort_keys=True))
        return 2 if result['decision'] == 'blocked' else 0
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        print(json.dumps({'error': str(error)}), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
