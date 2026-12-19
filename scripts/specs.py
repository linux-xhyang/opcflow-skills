#!/usr/bin/env python3
"""Local SDD specs backend: manage `.herdr/specs` requirements through one JSON request.

Executable protocol: `opc-specs --request '<json>'`.  A request carries an `op`
and a `workspace` (an already-known absolute CLI cwd directory).  The backend
accesses only `<workspace>/.herdr/specs` — no ancestor traversal and no Git-based
project detection.  Without an explicit `workspace`, `bind` resolves the CLI's own
terminal (`HC_TERMINAL_ID`, or an explicit `terminal`) via `hc get`, reading its
`foreground.cwd` (then the terminal `cwd`), and never guesses from a saved
Space.folder, another terminal or the process cwd.

Every successful response is a JSON object with `schema_version = 1` and an
echoed `op`; failures print `{"error": ...}` to stderr and exit 2.

The backend is intentionally local-only and stdlib-only.  It owns no state
engine: the `active` selection is a relative symlink, spec metadata lives in
`codebase.json`, and the static index is regenerated on demand.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.parse
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = 1

# A spec directory is a single path segment: no separators, no leading dot,
# no escape sequences.  The display name is separate and may be arbitrary.
SAFE_DIRECTORY = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z')
# A document basename inside tickets/research/reports.
SAFE_BASENAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z')
RESERVED = frozenset(('active', '.trash', '.opc-specs.lock'))
RESERVED_LOWER = frozenset(name.lower() for name in RESERVED)

FIXED_DOCS = {'discussion': 'discussion.md', 'spec': 'spec.md', 'overview': 'overview.md'}
SUBDIR_DOCS = {'ticket': 'tickets', 'research': 'research', 'report': 'reports'}

# Report metadata: structured final-report series.  Optional on kind=report and
# never inferred by the backend; the index uses it only to group history and to
# surface exactly one authoritative final per task series.
REPORT_ROLES = frozenset(('developer', 'reviewer', 'tester', 'scope-plan', 'scope-review', 'coordinator'))
REPORT_ARTIFACTS = frozenset(('attempt', 'final'))
REPORT_VERDICTS = frozenset(('passed', 'changes_required', 'failed', 'blocked',
                             'ready', 'accepted', 'complete', 'partial'))
TASK_ID_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z')
LEGACY_PREFIX_ROLES = (
    ('developer-report-', 'developer'),
    ('reviewer-report-', 'reviewer'),
    ('tester-report-', 'tester'),
    ('scope-plan-', 'scope-plan'),
    ('scope-review-', 'scope-review'),
)


class SpecsError(ValueError):
    pass


def _text(value, where, empty=False):
    if not isinstance(value, str) or '\x00' in value or (not empty and not value.strip()):
        raise SpecsError(f'{where}: expected a string without NUL')
    return value


def _now():
    return datetime.now(timezone.utc).isoformat(timespec='microseconds')


def _rand():
    return secrets.token_hex(6)


def _is_reserved_name(value):
    return value.lower() in RESERVED_LOWER


def _safe_directory(value):
    if not isinstance(value, str) or not SAFE_DIRECTORY.fullmatch(value) or _is_reserved_name(value):
        raise SpecsError(f'invalid spec directory name {value!r}')
    return value


def _safe_basename(value):
    if not isinstance(value, str) or not SAFE_BASENAME.fullmatch(value) or value in ('.', '..'):
        raise SpecsError(f'invalid document filename {value!r}')
    return value


def _canonical(path):
    """Canonicalize an absolute path without requiring it to exist."""
    if not isinstance(path, (str, os.PathLike)):
        return None
    path = Path(path).expanduser()
    if not path.is_absolute():
        return None
    return str(path.resolve(strict=False))


def _read_json_file(path, what):
    if not isinstance(path, str) or not path.strip() or '\x00' in path:
        raise SpecsError(f'{what} must be an absolute path')
    file_path = Path(path).expanduser()
    if not file_path.is_absolute():
        raise SpecsError(f'{what} must be an absolute path')
    if file_path.is_symlink():
        raise SpecsError(f'{what} is a symlink and cannot be read')
    try:
        data = json.loads(file_path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise SpecsError(f'{what}: {error}') from error
    return data


def _reject_symlink_components(root, target, what):
    """Reject any symlink on the lexical path from `root` to `target`.

    `root` must already be a real (non-symlink) directory.  The check walks each
    remaining component with lstat so a named symlink is rejected rather than
    resolved away.
    """
    root = Path(root)
    target = Path(target)
    try:
        relative = target.relative_to(root)
    except ValueError:
        raise SpecsError(f'{what} escapes the specs root: {target}') from None
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise SpecsError(f'{what}: symlink component not allowed: {current}')
    return target


def _resolve_workspace(workspace):
    if workspace is None:
        raise SpecsError('workspace (cwd) is required')
    if not isinstance(workspace, str) or '\x00' in workspace:
        raise SpecsError('workspace must be a path string')
    path = Path(workspace).expanduser()
    if not path.is_absolute():
        raise SpecsError('workspace must be an absolute path')
    try:
        path = path.resolve(strict=True)
    except OSError as error:
        raise SpecsError(f'workspace is not a directory: {workspace}: {error}') from error
    if not path.is_dir():
        raise SpecsError(f'workspace is not a directory: {workspace}')
    return path


def _specs_root(workspace):
    """Return `<workspace>/.herdr/specs` (may not exist); reject symlinked parents."""
    workspace = workspace if isinstance(workspace, Path) else _resolve_workspace(workspace)
    herdr = workspace / '.herdr'
    if herdr.is_symlink():
        raise SpecsError('.herdr is a symlink and cannot be used')
    specs_root = herdr / 'specs'
    if specs_root.is_symlink():
        raise SpecsError('.herdr/specs is a symlink and cannot be used')
    return specs_root


def _require_specs_root(workspace):
    specs_root = _specs_root(workspace)
    if not specs_root.is_dir():
        raise SpecsError('no .herdr/specs in this cwd')
    return specs_root


def _git_branch(directory):
    try:
        result = subprocess.run(
            ['git', 'symbolic-ref', '--quiet', '--short', 'HEAD'],
            cwd=str(directory), capture_output=True, text=True, timeout=5)
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip()
        return None
    except (OSError, subprocess.TimeoutExpired):
        return None


def _git_exclude_path(directory):
    """Resolve Git's info/exclude path for the repository containing `directory`."""
    try:
        result = subprocess.run(
            ['git', 'rev-parse', '--git-path', 'info/exclude'],
            cwd=str(directory), capture_output=True, text=True, timeout=5)
        if result.returncode != 0 or not result.stdout.strip():
            return None
        raw = result.stdout.strip()
        path = Path(raw)
        if not path.is_absolute():
            path = directory / path
        return path
    except (OSError, subprocess.TimeoutExpired):
        return None


def _atomic_write(path, text, mode=None):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.' + path.name + '.', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        if mode is not None:
            os.chmod(temporary, mode)
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def _prepare_git_ignore(project_root):
    """Return `(new_content_or_None, status)`, raising for a broken Git repo ignore.

    `(None, 'none')` means not a Git repository (allowed).  A Git repository whose
    info/exclude is unreadable or unwritable raises instead of silently reporting
    success without an ignore, so a failed ignore never leaves an exposed spec.
    """
    exclude = _git_exclude_path(project_root)
    if exclude is None:
        return None, 'none'
    entry = '**/.herdr/specs/'
    try:
        text = exclude.read_text(encoding='utf-8') if exclude.exists() else ''
    except OSError as error:
        raise SpecsError(f'Git info/exclude is unreadable: {error}') from error
    lines = [line.rstrip('\r\n') for line in text.splitlines()]
    if entry.rstrip('/') in {line.rstrip('/') for line in lines}:
        return None, 'already'
    exclude.parent.mkdir(parents=True, exist_ok=True)
    # Pre-flight writability without committing so a broken repo fails before
    # any spec/active/lock is published.
    try:
        fd, temporary = tempfile.mkstemp(prefix='.exclude.', dir=str(exclude.parent))
        os.close(fd)
        os.unlink(temporary)
    except OSError as error:
        raise SpecsError(f'Git info/exclude is unwritable: {error}') from error
    suffix = '' if not text or text.endswith('\n') else '\n'
    return text + suffix + entry + '\n', 'added'


def _verify_git_ignore(project_root):
    """Check effective rules before publishing data; repo rules can override exclude."""
    target = str(project_root / '.herdr' / 'specs') + '/'
    try:
        result = subprocess.run(
            ['git', 'check-ignore', '--quiet', '--no-index', target],
            cwd=str(project_root), capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise SpecsError(f'cannot verify local specs Git ignore: {error}') from error
    if result.returncode != 0:
        raise SpecsError('Git rules do not ignore .herdr/specs; adjust the project rules before creating a local spec')


@contextmanager
def _specs_lock(specs_root):
    specs_root.mkdir(parents=True, exist_ok=True)
    lock_path = specs_root / '.opc-specs.lock'
    if lock_path.is_symlink():
        raise SpecsError(f'{lock_path}: lock path is a symlink and cannot be used')
    with lock_path.open('a+b') as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def _dir_identity(spec_dir):
    info = spec_dir.stat()
    return {'device': info.st_dev, 'inode': info.st_ino}


def _read_codebase(spec_dir):
    path = spec_dir / 'codebase.json'
    if path.is_symlink():
        raise SpecsError(f'{path}: codebase.json is a symlink and cannot be read')
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise SpecsError(f'{path}: invalid codebase.json: {error}') from error
    if not isinstance(data, dict) or data.get('schema_version') != SCHEMA_VERSION:
        raise SpecsError(f'{path}: requires schema_version = {SCHEMA_VERSION}')
    name = data.get('name')
    branch = data.get('branch')
    if not isinstance(name, str) or not name.strip() or '\x00' in name:
        raise SpecsError(f'{path}: invalid name')
    if not (branch is None or branch == '' or (isinstance(branch, str) and '\x00' not in branch)):
        raise SpecsError(f'{path}: invalid branch')
    for field in ('created_at', 'updated_at'):
        value = data.get(field)
        if not isinstance(value, str) or not value.strip():
            raise SpecsError(f'{path}: invalid {field}')
    return data


def _resolve_spec_dir(specs_root, directory, must_exist=True):
    directory = _safe_directory(directory)
    path = specs_root / directory
    if path.is_symlink():
        raise SpecsError(f'spec directory is a symlink and cannot be used: {directory}')
    if must_exist and not path.is_dir():
        raise SpecsError(f'spec directory does not exist: {directory}')
    return path


def _is_normal_spec(specs_root, directory):
    try:
        path = _resolve_spec_dir(specs_root, directory, must_exist=True)
    except SpecsError:
        return False
    try:
        _read_codebase(path)
    except SpecsError:
        return False
    return True


def _read_active_directory(specs_root):
    active_path = specs_root / 'active'
    if not active_path.is_symlink():
        return None
    try:
        target = os.readlink(active_path)
    except OSError:
        return None
    if not isinstance(target, str) or not SAFE_DIRECTORY.fullmatch(target) or _is_reserved_name(target):
        return None
    if not _is_normal_spec(specs_root, target):
        return None
    return target


def _set_active(specs_root, directory):
    _safe_directory(directory)
    if not _is_normal_spec(specs_root, directory):
        raise SpecsError(f'cannot activate missing spec: {directory}')
    active_path = specs_root / 'active'
    if active_path.exists() and not active_path.is_symlink():
        raise SpecsError('active path exists and is not a symlink; refusing to replace it')
    temporary = specs_root / ('.active.' + str(os.getpid()) + '.' + _rand())
    try:
        os.symlink(directory, temporary)
        os.replace(temporary, active_path)
    except Exception:
        try:
            if temporary.is_symlink() or temporary.exists():
                temporary.unlink()
        except OSError:
            pass
        raise


def _clear_active(specs_root):
    active_path = specs_root / 'active'
    if active_path.is_symlink():
        active_path.unlink()
    elif active_path.exists():
        raise SpecsError('active path exists and is not a symlink; refusing to remove it')


def _spec_entry(specs_root, directory, active):
    path = specs_root / directory
    codebase = _read_codebase(path)
    return {
        'directory': directory,
        'name': codebase['name'],
        'branch': codebase.get('branch') or None,
        'created_at': codebase['created_at'],
        'updated_at': codebase['updated_at'],
        'active': bool(active),
        'path': str(path),
        'index_path': str(path / 'index.html'),
    }


def _list_normal_specs(specs_root, active):
    entries = []
    for child in sorted(specs_root.iterdir(), key=lambda p: p.name):
        if not child.is_dir() or child.is_symlink() or _is_reserved_name(child.name):
            continue
        if not _is_normal_spec(specs_root, child.name):
            continue
        entries.append(_spec_entry(specs_root, child.name, child.name == active))
    return entries


def _binding(spec_dir, directory):
    codebase = _read_codebase(spec_dir)
    return {
        'spec_dir': str(spec_dir),
        'directory': directory,
        'name': codebase['name'],
        'branch': codebase.get('branch') or None,
        'identity': {**_dir_identity(spec_dir), 'created_at': codebase['created_at']},
    }


def _verify_binding(binding):
    """Return (valid, current_binding). The named target must still be the same real directory."""
    if not isinstance(binding, dict):
        return False, None
    spec_dir = binding.get('spec_dir')
    identity = binding.get('identity')
    if not isinstance(spec_dir, str) or not isinstance(identity, dict):
        return False, None
    path = Path(spec_dir)
    if not path.is_absolute():
        return False, None
    # Do not resolve away named symlinks: the binding path itself and its
    # `.herdr/specs` parents must be literal, non-symlink entries.
    if path.is_symlink() or not SAFE_DIRECTORY.fullmatch(path.name) or _is_reserved_name(path.name):
        return False, None
    parent = path.parent
    if parent.is_symlink() or parent.name != 'specs':
        return False, None
    if parent.parent.is_symlink() or parent.parent.name != '.herdr':
        return False, None
    if not path.is_dir():
        return False, None
    if _dir_identity(path) != {k: identity.get(k) for k in ('device', 'inode')}:
        return False, None
    try:
        codebase = _read_codebase(path)
    except SpecsError:
        return False, None
    if identity.get('created_at') is not None and identity.get('created_at') != codebase['created_at']:
        return False, None
    return True, _binding(path, path.name)


def _require_valid_binding(binding):
    valid, current = _verify_binding(binding)
    if not valid:
        raise SpecsError('binding is no longer valid; the target was deleted or replaced')
    return current


@contextmanager
def _binding_lock(binding):
    """Validate the binding, hold the shared lock, and revalidate identity under it."""
    current = _require_valid_binding(binding)
    specs_root = Path(current['spec_dir']).parent
    with _specs_lock(specs_root):
        current = _require_valid_binding(binding)
        yield specs_root, current


# --------------------------------------------------------------------------
# Markdown -> safe static HTML
# --------------------------------------------------------------------------

def _escape_html(text):
    return (text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
            .replace('"', '&quot;').replace("'", '&#39;'))


_SAFE_URL_SCHEMES = frozenset(('http', 'https', 'mailto'))


def _safe_url(raw):
    """Return a URL safe to place in href/src, or None to deactivate the link.

    Rejects any C0/DEL control character (WHATWG trims leading C0 as ignorable,
    which would turn `\\x01javascript:` into `javascript:`), then only allows
    http/https/mailto and relative destinations.
    """
    if any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in raw):
        return None
    url = raw.strip()
    if len(url) >= 2 and url.startswith('<') and url.endswith('>'):
        url = url[1:-1].strip()
    if not url:
        return None
    match = re.match(r'^([a-zA-Z][a-zA-Z0-9+.-]*):', url)
    if match and match.group(1).lower() not in _SAFE_URL_SCHEMES:
        return None
    return url


_LINK_DEST = r'((?:[^()\s]|\([^()]*\))*)'


def _render_inline(text):
    codes = []

    def _grab(match):
        codes.append(match.group(2))
        return '\x01' + str(len(codes) - 1) + '\x02'

    def _image(match):
        label = match.group(1)
        url = _safe_url(match.group(2))
        if url is None:
            return label
        return f'<img src="{url}" alt="{label}"/>'

    def _link(match):
        label = match.group(1)
        url = _safe_url(match.group(2))
        if url is None:
            return label
        return f'<a href="{url}">{label}</a>'

    text = re.sub(r'(`+)([^`]*?)\1', _grab, text)
    text = _escape_html(text)
    text = re.sub(r'!\[([^\]]*)\]\(\s*' + _LINK_DEST + r'\s*\)', _image, text)
    text = re.sub(r'\[([^\]]+)\]\(\s*' + _LINK_DEST + r'\s*\)', _link, text)
    text = re.sub(r'\*\*([^*\n]+)\*\*', r'<strong>\1</strong>', text)
    text = re.sub(r'__([^_\n]+)__', r'<strong>\1</strong>', text)
    text = re.sub(r'\*([^*\n]+)\*', r'<em>\1</em>', text)

    def _restore(match):
        return '<code>' + _escape_html(codes[int(match.group(1))]) + '</code>'

    text = re.sub(r'\x01(\d+)\x02', _restore, text)
    return text


def _split_table_row(line):
    stripped = line.strip()
    if stripped.startswith('|'):
        stripped = stripped[1:]
    if stripped.endswith('|'):
        stripped = stripped[:-1]
    cells = []
    current = []
    i = 0
    in_code = False
    while i < len(stripped):
        ch = stripped[i]
        if ch == '`':
            j = i
            while j < len(stripped) and stripped[j] == '`':
                j += 1
            current.append(stripped[i:j])
            if (j - i) % 2 == 1:
                in_code = not in_code
            i = j
            continue
        if ch == '\\' and not in_code and i + 1 < len(stripped) and stripped[i + 1] == '|':
            current.append('|')
            i += 2
            continue
        if ch == '|' and not in_code:
            cells.append(''.join(current).strip())
            current = []
            i += 1
            continue
        current.append(ch)
        i += 1
    cells.append(''.join(current).strip())
    return cells


def _is_table_delimiter(line):
    if '|' not in line:
        return False
    cells = _split_table_row(line)
    return bool(cells) and all(re.fullmatch(r':?-{1,}:?', cell) for cell in cells)


def _heading_plain_text(raw):
    """Strip inline Markdown from a heading so it reads as plain text."""
    text = raw
    text = re.sub(r'!\[([^\]]*)\]\([^)\s]*\)', r'\1', text)
    text = re.sub(r'\[([^\]]+)\]\([^)\s]*\)', r'\1', text)
    text = re.sub(r'`+([^`]*)`+', r'\1', text)
    text = re.sub(r'\*\*([^*\n]+)\*\*', r'\1', text)
    text = re.sub(r'__([^_\n]+)__', r'\1', text)
    text = re.sub(r'\*([^*\n]+)\*', r'\1', text)
    text = re.sub(r'~~([^~\n]+)~~', r'\1', text)
    return re.sub(r'\s+', ' ', text).strip()


def _heading_slug(text):
    slug = re.sub(r'[^\w]+', '-', text, flags=re.UNICODE)
    return re.sub(r'-{2,}', '-', slug).strip('-')


def _doc_slug(label):
    base = label[:-3] if label.endswith('.md') else label
    slug = re.sub(r'[^\w]+', '-', base, flags=re.UNICODE).strip('-')
    return slug or 'doc'


def _unique_anchor(base, used):
    anchor = base
    n = 2
    while anchor in used:
        anchor = f'{base}-{n}'
        n += 1
    used.add(anchor)
    return anchor


def _anchor_href(anchor):
    return '#' + urllib.parse.quote(anchor, safe='-_.~')


def _strip_ids(html):
    # Only the renderer's own heading anchors carry an id attribute; strip them
    # for the bounded preview so the full body keeps the unique ids.
    return re.sub(r' id="[^"]*"', '', html)


def render_markdown(markdown, anchor_prefix=None, headings=None, used_ids=None, blocks=None):
    """Render Markdown to a static, escaped HTML fragment.

    Default callers receive the same output as before.  When `anchor_prefix` is
    given, headings get unique `id` anchors and, if `headings` is a list,
    ``(anchor, level, text)`` entries are appended in document order.  If
    `blocks` is a list, each top-level rendered block is appended so callers can
    build a bounded preview from the same traversal (no TOC/heading drift).
    """
    lines = markdown.split('\n')
    output = []
    block_starts = []
    paragraph = []
    list_stack = []  # list of ('ul'|'ol')
    in_code = False
    code_fence = ''
    code_lines = []
    quote = False

    if used_ids is None:
        used_ids = set()

    def emit(html, start=False):
        if start:
            block_starts.append(len(output))
        output.append(html)

    def flush_paragraph():
        if paragraph:
            emit('<p>' + _render_inline(' '.join(paragraph)) + '</p>', start=True)
            paragraph.clear()

    def close_lists(depth):
        while len(list_stack) > depth:
            output.append('</' + list_stack.pop() + '>')

    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        fence = re.match(r'^(\s{0,3})(`{3,}|~{3,})(.*)$', line)
        if fence and not in_code:
            flush_paragraph()
            close_lists(0)
            in_code = True
            code_fence = fence.group(2)[0]
            code_lines = []
            i += 1
            continue
        if in_code:
            close = re.match(r'^\s{0,3}' + re.escape(code_fence) + r'{3,}\s*$', line)
            if close:
                emit('<pre><code>' + _escape_html('\n'.join(code_lines)) + '</code></pre>', start=True)
                in_code = False
                code_lines = []
            else:
                code_lines.append(line)
            i += 1
            continue

        if stripped.startswith('|') and i + 1 < len(lines) and _is_table_delimiter(lines[i + 1]):
            flush_paragraph()
            close_lists(0)
            header = _split_table_row(stripped)
            body = []
            j = i + 2
            while j < len(lines) and lines[j].strip().startswith('|'):
                body.append(_split_table_row(lines[j]))
                j += 1
            cells = max([len(header)] + [len(row) for row in body])
            cells_html = ['<table><thead><tr>']
            cells_html += ['<th>' + _render_inline(header[c] if c < len(header) else '') + '</th>'
                           for c in range(cells)]
            cells_html += ['</tr></thead><tbody>']
            for row in body:
                cells_html.append('<tr>')
                cells_html += ['<td>' + _render_inline(row[c] if c < len(row) else '') + '</td>'
                               for c in range(cells)]
                cells_html.append('</tr>')
            cells_html.append('</tbody></table>')
            emit('<div class="table-wrap">' + ''.join(cells_html) + '</div>', start=True)
            i = j
            continue

        if not stripped:
            flush_paragraph()
            close_lists(0)
            quote = False
            i += 1
            continue

        if quote and not line.lstrip().startswith('>'):
            quote = False

        if line.lstrip().startswith('>'):
            if not quote:
                flush_paragraph()
                close_lists(0)
                quote = True
            content = re.sub(r'^\s*>\s?', '', line)
            emit('<blockquote>' + _render_inline(content) + '</blockquote>', start=True)
            i += 1
            continue

        heading = re.match(r'^(#{1,6})\s+(.*)$', stripped)
        if heading:
            flush_paragraph()
            close_lists(0)
            level = len(heading.group(1))
            raw = heading.group(2)
            inline = _render_inline(raw)
            if anchor_prefix is not None:
                plain = _heading_plain_text(raw) or f'heading-{level}'
                slug = _heading_slug(plain) or f'heading-{level}'
                anchor = _unique_anchor(f'{anchor_prefix}-{slug}', used_ids)
                if headings is not None:
                    headings.append({'anchor': anchor, 'level': level, 'text': plain})
                emit(f'<h{level} id="{anchor}">{inline}</h{level}>', start=True)
            else:
                emit(f'<h{level}>{inline}</h{level}>', start=True)
            i += 1
            continue

        if re.match(r'^(\s{0,3})(-{3,}|\*{3,}|_{3,})\s*$', line):
            flush_paragraph()
            close_lists(0)
            emit('<hr/>', start=True)
            i += 1
            continue

        unordered = re.match(r'^(\s{0,3})[-*+]\s+(.*)$', line)
        ordered = re.match(r'^(\s{0,3})\d+[.)]\s+(.*)$', line)
        if unordered or ordered:
            flush_paragraph()
            kind = 'ul' if unordered else 'ol'
            content = (unordered or ordered).group(2)
            if not list_stack or list_stack[-1] != kind:
                close_lists(len(list_stack))
                emit('<' + kind + '>', start=True)
                list_stack.append(kind)
            emit('<li>' + _render_inline(content) + '</li>')
            i += 1
            continue

        paragraph.append(stripped)
        i += 1

    if in_code:
        emit('<pre><code>' + _escape_html('\n'.join(code_lines)) + '</code></pre>', start=True)
    flush_paragraph()
    close_lists(0)
    if blocks is not None:
        for k, start in enumerate(block_starts):
            end = block_starts[k + 1] if k + 1 < len(block_starts) else len(output)
            blocks.append('\n'.join(output[start:end]))
    return '\n'.join(output)


def _index_normal_docs(spec_dir):
    docs = []
    for name in ('discussion.md', 'spec.md'):
        path = spec_dir / name
        if path.is_file() and not path.is_symlink():
            docs.append((name, path))
    for sub in ('tickets', 'research'):
        folder = spec_dir / sub
        if folder.is_dir() and not folder.is_symlink():
            for path in sorted(folder.glob('*.md')):
                if path.is_file() and not path.is_symlink():
                    docs.append((f'{sub}/{path.name}', path))
    return docs


def _index_overview(spec_dir):
    path = spec_dir / 'overview.md'
    return path if path.is_file() and not path.is_symlink() else None


def _index_reports(spec_dir):
    folder = spec_dir / 'reports'
    if not folder.is_dir() or folder.is_symlink():
        return []
    return [p for p in sorted(folder.glob('*.md')) if p.is_file() and not p.is_symlink()]


def _index_href(label):
    return urllib.parse.quote(label, safe='/')


def _render_markdown_doc(path, docslug, used):
    headings = []
    try:
        source = path.read_text(encoding='utf-8')
    except OSError:
        return '<p class="missing">（无法读取）</p>', '<p class="missing">（无法读取）</p>', [], False
    if not source.strip():
        return '<p class="empty">（空文档）</p>', '<p class="empty">（空文档）</p>', [], False
    full = render_markdown(source, anchor_prefix=docslug, headings=headings, used_ids=used)
    return _strip_ids(full), full, headings, True


def _chapters_html(headings):
    if headings:
        items = []
        for h in headings:
            items.append(f'<li class="lvl-{h["level"]}"><a href="{_anchor_href(h["anchor"])}">'
                         + _escape_html(h['text']) + '</a></li>')
        return ('<nav class="doc-chapters" aria-label="章节"><ul class="chapters">'
                + '\n'.join(items) + '</ul></nav>')
    return ('<nav class="doc-chapters" aria-label="章节"><ul class="chapters">'
            '<li class="empty">（无标题）</li></ul></nav>')


def _badge_html(badge):
    if not badge:
        return ''
    kind, label = badge
    return f'<span class="badge {kind}">{_escape_html(label)}</span>'


def _render_doc_section(label, doc_anchor, headings, preview, full, has_body, title=None, badge=None):
    raw = '<a class="raw" href="' + _index_href(label) + '">查看原文件</a>'
    name_html = _escape_html(title if title is not None else label)
    details = (f'<details class="doc-full"><summary>展开全文</summary>'
               f'<div class="content">{full}</div></details>') if has_body else ''
    return (f'<section class="doc" id="{doc_anchor}">'
            f'<h2 class="doc-title"><span class="doc-name">{name_html}</span> {_badge_html(badge)} {raw}</h2>'
            + _chapters_html(headings)
            + f'<div class="preview">{preview}</div>'
            + details
            + '</section>')


def _render_overview_section(label, doc_anchor, headings, full):
    """Whole-spec outline: the full rendered Markdown shown directly once.

    Unlike normal documents it has no bounded preview and no full-body toggle, so
    the outline is never clipped behind a `max-height` preview.
    """
    raw = '<a class="raw" href="' + _index_href(label) + '">查看原文件</a>'
    return (f'<section class="doc overview" id="{doc_anchor}">'
            f'<h2 class="doc-title"><span class="doc-name">总览</span> {raw}</h2>'
            + _chapters_html(headings)
            + full
            + '</section>')


def _history_entries_html(entries):
    items = []
    for e in entries:
        label = 'reports/' + e['filename']
        if e['kind'] == 'structured':
            meta = e['meta']
            note = f'{meta.get("role")} · r{meta.get("round")}'
            if meta.get('inferred'):
                note += ' · inferred'
        elif e['kind'] == 'legacy':
            note = f'{e["role"]} · r{e["round"]} · inferred'
        else:
            note = ''
        items.append(f'<li><a href="{_index_href(label)}">{_escape_html(e["filename"])}</a>'
                     f' <span class="note">{_escape_html(note)}</span></li>')
    return '<ul class="history">' + ''.join(items) + '</ul>'


def _history_section(doc_anchor, title, entries, badge=None):
    return (f'<section class="doc history-group" id="{doc_anchor}">'
            f'<h2 class="doc-title"><span class="doc-name">{_escape_html(title)}</span> {_badge_html(badge)}</h2>'
            f'<details class="report-history"><summary>历史（{len(entries)}）</summary>'
            f'{_history_entries_html(entries)}</details></section>')


def render_index_html(spec_dir, directory, codebase):
    name = codebase['name']
    branch = codebase.get('branch') or None
    used = set()
    nav_items = []
    sections = []

    def add(anchor, nav_title, html):
        nav_items.append(f'<li><a href="{_anchor_href(anchor)}">{_escape_html(nav_title)}</a></li>')
        sections.append(html)

    # 1. Whole-spec outline (full body, no preview/toggle).
    overview = _index_overview(spec_dir)
    if overview is not None:
        slug = 'overall-outline'
        anchor = _unique_anchor(slug, used)
        _preview, full, headings, _has_body = _render_markdown_doc(overview, slug, used)
        add(anchor, '总览', _render_overview_section('overview.md', anchor, headings, full))

    # 2. Canonical documents (discussion/spec/tickets/research).
    for label, path in _index_normal_docs(spec_dir):
        slug = _doc_slug(label)
        anchor = _unique_anchor('doc-' + slug, used)
        preview, full, headings, has_body = _render_markdown_doc(path, slug, used)
        add(anchor, label, _render_doc_section(label, anchor, headings, preview, full, has_body))

    # 3. Report series grouped by task_id (structured sidecar or legacy filename
    #    inference); legacy entries are never authoritative and merge into a
    #    matching structured series' history.
    reports = [_classify_report(p) for p in _index_reports(spec_dir)]
    structured = {}
    legacy = {}
    unclassified = []
    errors = []
    for r in reports:
        if r['kind'] == 'structured':
            structured.setdefault(r['task_id'], []).append(r)
        elif r['kind'] == 'legacy':
            legacy.setdefault(r['task_id'], []).append(r)
        elif r['kind'] == 'error':
            errors.append(r)
        else:
            unclassified.append(r)

    def _report_raw_links(filenames):
        return '、'.join(
            f'<a class="raw" href="{_index_href("reports/" + name)}">{_escape_html(name)}</a>'
            for name in sorted(filenames))

    for task_id in sorted(set(structured) | set(legacy)):
        items = structured.get(task_id, [])
        legacy_items = legacy.get(task_id, [])
        finals = [r for r in items if r['final']]
        attempts = [r for r in items if not r['final']]
        history = sorted(attempts + legacy_items,
                         key=lambda r: (r.get('round', 0), r['filename']))
        series_anchor = _unique_anchor('series-' + _doc_slug(task_id), used)
        if items:
            if len(finals) == 1:
                final = finals[0]
                fslug = _doc_slug('final-' + task_id)
                preview, full, headings, has_body = _render_markdown_doc(final['path'], fslug, used)
                add(series_anchor, '最终汇总 · ' + task_id,
                    _render_doc_section('reports/' + final['filename'], series_anchor, headings, preview, full, has_body,
                                        title='最终汇总 · ' + task_id, badge=('final', '最终')))
            elif len(finals) > 1:
                add(series_anchor, '任务 · ' + task_id,
                    (f'<section class="doc warning" id="{series_anchor}">'
                     f'<h2 class="doc-title"><span class="doc-name">任务 · {_escape_html(task_id)}</span>'
                     f' {_badge_html(("warn", "冲突"))}</h2>'
                     f'<p class="warning-text">存在多个最终汇总，未自动选择：'
                     f'{_report_raw_links([f["filename"] for f in finals])}</p></section>'))
            else:
                add(series_anchor, '任务 · ' + task_id,
                    (f'<section class="doc notice" id="{series_anchor}">'
                     f'<h2 class="doc-title"><span class="doc-name">任务 · {_escape_html(task_id)}</span></h2>'
                     f'<p class="notice-text">尚无最终汇总</p></section>'))
        if history:
            hist_anchor = _unique_anchor('history-' + _doc_slug(task_id), used)
            badge = ('inferred', 'inferred') if (legacy_items and not items) else None
            add(hist_anchor, '报告历史 · ' + task_id,
                _history_section(hist_anchor, '报告历史 · ' + task_id, history, badge=badge))

    if unclassified:
        anchor = _unique_anchor('history-unclassified', used)
        add(anchor, '未分类历史', _history_section(anchor, '未分类历史', unclassified))

    for r in errors:
        anchor = _unique_anchor('report-error-' + _doc_slug(r['filename']), used)
        add(anchor, '报告元数据错误',
            (f'<section class="doc warning" id="{anchor}">'
             f'<h2 class="doc-title"><span class="doc-name">报告元数据错误：{_escape_html(r["filename"])}</span>'
             f' {_badge_html(("warn", "警告"))}</h2>'
             f'<p class="warning-text">{_escape_html(r["error"])} '
             f'<a class="raw" href="{_index_href("reports/" + r["filename"])}">查看原文件</a></p></section>'))

    nav_html = ''.join(nav_items) or '<li class="empty">（暂无文档）</li>'
    sections_html = ''.join(sections) or '<p class="empty">（暂无文档内容）</p>'
    branch_text = branch if branch else '（未设置）'
    script = (
        '<script>(function(){'
        'function r(i){var e=document.getElementById(i);if(!e)return;'
        'for(var n=e;n;n=n.parentElement){if(n.tagName==="DETAILS")n.open=true;}'
        'if(e.classList&&e.classList.contains("doc")){var d=e.querySelector("details.doc-full");if(d)d.open=true;'
        'var h=e.querySelector("details.report-history");if(h)h.open=true;}'
        'e.scrollIntoView();}'
        'function f(){if(!location.hash)return;var i;'
        'try{i=decodeURIComponent(location.hash.slice(1));}catch(_){return;}'
        'if(i)r(i);}'
        'function c(ev){var a=ev.target&&ev.target.closest?ev.target.closest("a[href^=\\"#\\"]"):null;'
        'if(!a)return;var h=a.getAttribute("href")||"";if(h.charAt(0)!=="#")return;'
        'var i;try{i=decodeURIComponent(h.slice(1));}catch(_){return;}'
        'if(i)r(i);}'
        'window.addEventListener("hashchange",f);'
        'document.addEventListener("click",c);'
        'f();})();</script>'
    )
    return (
        '<!DOCTYPE html>\n<html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<title>' + _escape_html(name) + '</title><style>'
        'body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;'
        'max-width:860px;margin:0 auto;padding:32px 20px;line-height:1.6;color:#1a1a1a}'
        'header{border-bottom:1px solid #ddd;padding-bottom:16px;margin-bottom:24px}'
        'h1{font-size:1.7em;margin:0 0 8px}h2{font-size:1.15em;margin:28px 0 8px}'
        '.meta{color:#666;font-size:.9em;margin:2px 0}'
        '.doc-list{background:#f6f7f9;border-radius:8px;padding:12px 16px;margin-bottom:8px}'
        '.doc{border-top:1px solid #eee;padding-top:12px;margin-top:12px}'
        '.doc-title{display:flex;align-items:baseline;gap:8px;margin:12px 0 6px}'
        '.doc-title .doc-name{font-weight:600}.doc-title .raw{font-size:.8em;font-weight:400}'
        '.doc-chapters{font-size:.9em}.doc-chapters ul{list-style:none;margin:4px 0;padding-left:6px}'
        '.doc-chapters li{margin:2px 0}.doc-chapters li.lvl-2{padding-left:10px}'
        '.doc-chapters li.lvl-3,.doc-chapters li.lvl-4{padding-left:20px}'
        '.doc-chapters li.lvl-5,.doc-chapters li.lvl-6{padding-left:30px}'
        '.preview{overflow:hidden;max-height:10em;position:relative;margin-bottom:6px}'
        '.doc-full>summary{cursor:pointer;color:#2563eb;font-size:.95em;margin:4px 0}'
        '.doc-full{border:1px solid #eee;border-radius:6px;padding:4px 10px}'
        '.source{font-size:.85em}'
        'pre{background:#f6f7f9;padding:12px;border-radius:6px;overflow-x:auto}'
        'code{background:#f0f1f3;padding:1px 5px;border-radius:4px;font-size:.92em}'
        'pre code{background:none;padding:0}blockquote{border-left:3px solid #ccc;'
        'margin:8px 0;padding:2px 12px;color:#555}a{color:#2563eb;text-decoration:none}'
        '.table-wrap{overflow-x:auto;max-width:100%}'
        'table{border-collapse:collapse;margin:12px 0;font-size:.92em}'
        'th,td{border:1px solid #ddd;padding:6px 10px;text-align:left}'
        'th{background:#f6f7f9;font-weight:600}'
        '.badge{font-size:.72em;padding:1px 7px;border-radius:8px;font-weight:500;vertical-align:middle}'
        '.badge.final{background:#dcfce7;color:#166534}.badge.warn{background:#fef3c7;color:#92400e}'
        '.badge.inferred{background:#e2e8f0;color:#475569}'
        '.report-history>summary{cursor:pointer;color:#2563eb;font-size:.95em}'
        '.history{list-style:none;margin:6px 0;padding-left:4px}.history li{margin:2px 0;font-size:.92em}'
        '.history .note{color:#666;font-size:.88em}'
        '.warning-text{color:#92400e}.notice-text{color:#666}'
        '.empty,.missing{color:#999;font-style:italic}</style></head><body>'
        '<header><h1>' + _escape_html(name) + '</h1>'
        '<p class="meta">分支：' + _escape_html(branch_text) + '</p>'
        '<p class="meta">目录：' + _escape_html(directory) + '</p>'
        '<p class="meta">更新：' + _escape_html(codebase['updated_at']) + '</p></header>'
        '<nav class="doc-list"><h2>文档</h2><ul>' + nav_html + '</ul></nav>'
        '<main>' + sections_html + '</main>'
        + script + '</body></html>\n')


def _write_index(spec_dir, directory):
    codebase = _read_codebase(spec_dir)
    html = render_index_html(spec_dir, directory, codebase)
    index_path = spec_dir / 'index.html'
    if index_path.is_symlink():
        raise SpecsError(f'{index_path}: index.html is a symlink and cannot be written')
    _atomic_write(index_path, html)
    return str(index_path)


# --------------------------------------------------------------------------
# Terminal cwd resolution
# --------------------------------------------------------------------------

def _terminal_address(request):
    address = request.get('terminal')
    if isinstance(address, str) and address.strip():
        return address.strip()
    return os.environ.get('HC_TERMINAL_ID') or None


def _is_remote_address(address):
    # Local terminals use a bare address (e.g. t8d); remote terminals use
    # machine/terminal (e.g. yun-pc/t1).
    return '/' in address


def _resolve_terminal_cwd(request):
    """Resolve the CLI's own terminal cwd via `hc get`; return (cwd, reason)."""
    address = _terminal_address(request)
    if address is None:
        return None, 'no workspace and no terminal context'
    if _is_remote_address(address):
        return None, f'remote terminal is not supported: {address}'
    try:
        result = subprocess.run(['hc', 'get', address, '--json'],
                                capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as error:
        return None, f'hc get unavailable: {error}'
    if result.returncode != 0:
        return None, 'hc get failed'
    try:
        data = json.loads(result.stdout)
    except ValueError:
        return None, 'hc get returned invalid JSON'
    if not isinstance(data, dict):
        return None, 'hc get returned an unexpected value'
    if data.get('address') != address:
        return None, f'hc get returned a different terminal: {data.get("address")!r}'
    foreground = data.get('foreground')
    live = foreground.get('cwd') if isinstance(foreground, dict) else None
    if live is not None and live != '':
        if not isinstance(live, str):
            return None, 'terminal has an invalid live cwd'
        cwd = live
    else:
        top = data.get('cwd')
        if isinstance(top, str) and top != '':
            cwd = top
        else:
            return None, 'terminal has no live cwd'
    try:
        return _resolve_workspace(cwd), None
    except SpecsError as error:
        return None, str(error)


# --------------------------------------------------------------------------
# Operations
# --------------------------------------------------------------------------

def _list(request):
    raw = request.get('workspace')
    if raw is None:
        workspace, reason = _resolve_terminal_cwd(request)
        if workspace is None:
            return {'schema_version': SCHEMA_VERSION, 'op': 'list',
                    'workspace': None, 'root': None, 'git_branch': None,
                    'active': None, 'specs': [], 'reason': reason}
    else:
        workspace = _resolve_workspace(raw)
    specs_root = _specs_root(workspace)
    active = _read_active_directory(specs_root) if specs_root.is_dir() else None
    specs = _list_normal_specs(specs_root, active) if specs_root.is_dir() else []
    return {
        'schema_version': SCHEMA_VERSION, 'op': 'list',
        'workspace': str(workspace), 'root': str(workspace),
        'git_branch': _git_branch(workspace), 'active': active, 'specs': specs,
    }


def _create(request):
    raw = request.get('workspace')
    if raw is None:
        workspace, reason = _resolve_terminal_cwd(request)
        if workspace is None:
            raise SpecsError(reason)
    else:
        workspace = _resolve_workspace(raw)
    name = _text(request.get('name'), 'name')
    directory = _safe_directory(request.get('directory'))
    branch = request.get('branch')
    if branch is None:
        branch = _git_branch(workspace) or ''
    elif not (branch == '' or isinstance(branch, str)):
        raise SpecsError('branch must be a string or empty')
    elif '\x00' in branch:
        raise SpecsError('branch must not contain NUL')
    active = request.get('active', True)
    if not isinstance(active, bool):
        raise SpecsError('active must be a boolean')

    specs_root = _specs_root(workspace)
    # Legacy explicit root must match the CLI cwd; never follow a linked root.
    root = request.get('root')
    if root is not None and isinstance(root, str) and root.strip():
        if _resolve_workspace(root) != workspace:
            raise SpecsError('create root must match the cwd workspace')

    # Establish Git ignore before exposing any spec/active/lock.
    new_ignore, git_status = _prepare_git_ignore(workspace)
    if new_ignore is not None:
        _atomic_write(_git_exclude_path(workspace), new_ignore)
    if git_status != 'none':
        _verify_git_ignore(workspace)

    with _specs_lock(specs_root):
        spec_dir = specs_root / directory
        if spec_dir.exists() or spec_dir.is_symlink():
            raise SpecsError(f'spec directory already exists: {directory}')
        trash_target = specs_root / '.trash' / directory
        if trash_target.exists():
            raise SpecsError(f'a trashed spec with the same name exists: {directory}')
        spec_dir.mkdir(parents=False)
        try:
            now = _now()
            codebase = {'schema_version': SCHEMA_VERSION, 'name': name, 'branch': branch,
                        'created_at': now, 'updated_at': now}
            _atomic_write(spec_dir / 'codebase.json',
                          json.dumps(codebase, ensure_ascii=False, indent=2) + '\n')
            _write_index(spec_dir, directory)
            if active:
                _set_active(specs_root, directory)
        except Exception:
            shutil.rmtree(spec_dir, ignore_errors=True)
            raise
    current_active = _read_active_directory(specs_root)
    return {
        'schema_version': SCHEMA_VERSION, 'op': 'create',
        'root': str(workspace), 'git_ignore': git_status,
        'active': current_active,
        'spec': _spec_entry(specs_root, directory, current_active == directory),
    }


def _update(request):
    workspace = _resolve_workspace(request.get('workspace'))
    specs_root = _require_specs_root(workspace)
    directory = _safe_directory(request.get('directory'))
    fields = {}
    if 'name' in request:
        fields['name'] = _text(request.get('name'), 'name')
    if 'branch' in request:
        branch = request.get('branch')
        if not (branch == '' or branch is None or (isinstance(branch, str) and '\x00' not in branch)):
            raise SpecsError('branch must be a string or empty')
        fields['branch'] = branch
    if not fields:
        raise SpecsError('update requires a name or branch change')

    with _specs_lock(specs_root):
        spec_dir = _resolve_spec_dir(specs_root, directory)
        codebase = _read_codebase(spec_dir)
        codebase.update(fields)
        codebase['updated_at'] = _now()
        _atomic_write(spec_dir / 'codebase.json',
                      json.dumps(codebase, ensure_ascii=False, indent=2) + '\n')
        _write_index(spec_dir, directory)
    active = _read_active_directory(specs_root)
    return {
        'schema_version': SCHEMA_VERSION, 'op': 'update',
        'active': active, 'spec': _spec_entry(specs_root, directory, directory == active),
    }


def _activate(request):
    workspace = _resolve_workspace(request.get('workspace'))
    specs_root = _require_specs_root(workspace)
    value = request.get('directory')
    with _specs_lock(specs_root):
        if value is None:
            _clear_active(specs_root)
        else:
            _set_active(specs_root, _safe_directory(value))
    return {'schema_version': SCHEMA_VERSION, 'op': 'activate',
            'active': _read_active_directory(specs_root)}


def _delete(request):
    workspace = _resolve_workspace(request.get('workspace'))
    specs_root = _require_specs_root(workspace)
    directory = _safe_directory(request.get('directory'))
    with _specs_lock(specs_root):
        spec_dir = _resolve_spec_dir(specs_root, directory)
        trash_root = _trash_root(specs_root)
        trash_root.mkdir(exist_ok=True)
        trash_target = trash_root / directory
        if trash_target.exists() or trash_target.is_symlink():
            raise SpecsError(f'trash already contains a same-named spec: {directory}')
        was_active = _read_active_directory(specs_root) == directory
        spec_dir.rename(trash_target)
        if was_active:
            _clear_active(specs_root)
    return {'schema_version': SCHEMA_VERSION, 'op': 'delete', 'deleted': directory,
            'active': _read_active_directory(specs_root)}


def _trash_root(specs_root):
    trash_root = specs_root / '.trash'
    if trash_root.is_symlink():
        raise SpecsError('.trash is a symlink and cannot be used')
    return trash_root


def _trash_items(specs_root):
    trash_root = specs_root / '.trash'
    items = []
    if not trash_root.is_dir() or trash_root.is_symlink():
        return items
    for child in sorted(trash_root.iterdir(), key=lambda p: p.name):
        if not child.is_dir() or child.is_symlink():
            continue
        try:
            codebase = _read_codebase(child)
        except SpecsError:
            name, branch = child.name, None
        else:
            name, branch = codebase['name'], codebase.get('branch') or None
        items.append({'directory': child.name, 'name': name, 'branch': branch})
    return items


def _trash(request):
    workspace = _resolve_workspace(request.get('workspace'))
    specs_root = _specs_root(workspace)
    items = _trash_items(specs_root) if specs_root.is_dir() else []
    return {'schema_version': SCHEMA_VERSION, 'op': 'trash',
            'workspace': str(workspace), 'root': str(workspace), 'items': items}


def _restore(request):
    workspace = _resolve_workspace(request.get('workspace'))
    specs_root = _require_specs_root(workspace)
    directory = _safe_directory(request.get('directory'))
    with _specs_lock(specs_root):
        trash_target = _trash_root(specs_root) / directory
        if trash_target.is_symlink() or not trash_target.is_dir():
            raise SpecsError(f'trashed spec does not exist: {directory}')
        normal_target = specs_root / directory
        if normal_target.exists() or normal_target.is_symlink():
            raise SpecsError(f'a normal spec with the same name already exists: {directory}')
        trash_target.rename(normal_target)
    return {'schema_version': SCHEMA_VERSION, 'op': 'restore', 'directory': directory,
            'active': _read_active_directory(specs_root)}


def _purge(request):
    workspace = _resolve_workspace(request.get('workspace'))
    specs_root = _require_specs_root(workspace)
    directory = _safe_directory(request.get('directory'))
    with _specs_lock(specs_root):
        trash_target = _trash_root(specs_root) / directory
        if trash_target.is_symlink():
            raise SpecsError(f'trashed spec is a symlink and cannot be purged: {directory}')
        if not trash_target.is_dir():
            raise SpecsError(f'trashed spec does not exist: {directory}')
        shutil.rmtree(trash_target)
    return {'schema_version': SCHEMA_VERSION, 'op': 'purge', 'directory': directory}


def _index(request):
    binding = request.get('binding')
    if binding is not None:
        with _binding_lock(binding) as (specs_root, current):
            spec_dir = Path(current['spec_dir'])
            index_path = _write_index(spec_dir, current['directory'])
        return {'schema_version': SCHEMA_VERSION, 'op': 'index',
                'directory': current['directory'], 'index_path': index_path}
    workspace = _resolve_workspace(request.get('workspace'))
    specs_root = _require_specs_root(workspace)
    directory = _safe_directory(request.get('directory'))
    with _specs_lock(specs_root):
        spec_dir = _resolve_spec_dir(specs_root, directory)
        index_path = _write_index(spec_dir, directory)
    return {'schema_version': SCHEMA_VERSION, 'op': 'index',
            'directory': directory, 'index_path': index_path}


def _bind(request):
    raw = request.get('workspace')
    reason = None
    if raw is None:
        workspace, reason = _resolve_terminal_cwd(request)
        if workspace is None:
            return {'schema_version': SCHEMA_VERSION, 'op': 'bind',
                    'workspace': None, 'root': None, 'active': None,
                    'binding': None, 'reason': reason}
    else:
        try:
            workspace = _resolve_workspace(raw)
        except SpecsError as error:
            return {'schema_version': SCHEMA_VERSION, 'op': 'bind',
                    'workspace': None, 'root': None, 'active': None,
                    'binding': None, 'reason': str(error)}
    try:
        specs_root = _specs_root(workspace)
    except SpecsError as error:
        return {'schema_version': SCHEMA_VERSION, 'op': 'bind',
                'workspace': str(workspace), 'root': str(workspace), 'active': None,
                'binding': None, 'reason': str(error)}
    active = _read_active_directory(specs_root) if specs_root.is_dir() else None
    binding = _binding(specs_root / active, active) if active else None
    return {'schema_version': SCHEMA_VERSION, 'op': 'bind',
            'workspace': str(workspace), 'root': str(workspace),
            'active': active, 'binding': binding}


def _check(request):
    binding = request.get('binding')
    if binding is None:
        raise SpecsError('check requires a binding')
    valid, current = _verify_binding(binding)
    if valid:
        with _specs_lock(Path(current['spec_dir']).parent):
            valid, current = _verify_binding(binding)
    return {'schema_version': SCHEMA_VERSION, 'op': 'check', 'valid': valid,
            'binding': current}


# --------------------------------------------------------------------------
# Report metadata (final-report series)
# --------------------------------------------------------------------------

def _report_sidecar_path(report_path):
    return report_path.with_name(report_path.name + '.report.json')


def _safe_report_basename(value):
    if not isinstance(value, str) or not value.endswith('.md'):
        raise SpecsError('report reference must be a .md basename')
    if not SAFE_BASENAME.fullmatch(value):
        raise SpecsError(f'invalid report basename {value!r}')
    return value


def _validate_report_metadata(meta, filename=None):
    """Validate a report metadata object; return it (unsanitized) on success."""
    if not isinstance(meta, dict):
        raise SpecsError('report metadata must be an object')
    if meta.get('schema_version') != SCHEMA_VERSION:
        raise SpecsError('report metadata requires schema_version = 1')
    task_id = meta.get('task_id')
    if not isinstance(task_id, str) or not TASK_ID_RE.fullmatch(task_id):
        raise SpecsError('report metadata task_id must be stable ASCII')
    role = meta.get('role')
    if role not in REPORT_ROLES:
        raise SpecsError('report metadata role must be one of ' + '/'.join(sorted(REPORT_ROLES)))
    round_no = meta.get('round')
    if not isinstance(round_no, int) or isinstance(round_no, bool) or round_no <= 0:
        raise SpecsError('report metadata round must be a positive integer')
    artifact = meta.get('artifact')
    if artifact not in REPORT_ARTIFACTS:
        raise SpecsError('report metadata artifact must be attempt or final')
    verdict = meta.get('verdict')
    if verdict not in REPORT_VERDICTS:
        raise SpecsError('report metadata verdict must be one of ' + '/'.join(sorted(REPORT_VERDICTS)))
    final = meta.get('final', False)
    if not isinstance(final, bool):
        raise SpecsError('report metadata final must be a boolean')
    inferred = meta.get('inferred', False)
    if not isinstance(inferred, bool):
        raise SpecsError('report metadata inferred must be a boolean')
    if final and (artifact != 'final' or role != 'coordinator'):
        raise SpecsError('an authoritative final requires artifact=final and role=coordinator')
    if final and inferred:
        raise SpecsError('an authoritative final cannot be inferred')
    if artifact == 'final':
        if not final or role != 'coordinator':
            raise SpecsError('a final artifact requires final=true and role=coordinator')
        if inferred:
            raise SpecsError('a final artifact cannot be inferred')
    else:  # attempt
        if final:
            raise SpecsError('an attempt cannot claim final')
        if role == 'coordinator':
            raise SpecsError('an attempt must use a non-coordinator role')
        if meta.get('joined_with'):
            raise SpecsError('an attempt report cannot have joined_with')
    for field in ('candidate_digest', 'cohort'):
        value = meta.get(field)
        if value is not None and (not isinstance(value, str) or not value.strip() or '\x00' in value):
            raise SpecsError(f'report metadata {field} must be a nonempty string')
    for field in ('supersedes', 'joined_with'):
        value = meta.get(field, [])
        if not isinstance(value, list):
            raise SpecsError(f'report metadata {field} must be an array')
        for name in value:
            _safe_report_basename(name)
            if filename is not None and name == filename:
                raise SpecsError(f'report metadata {field} cannot self-reference')
    return meta


def _read_joined_report(reports_dir, filename):
    """Read and validate a joined report's structured sidecar."""
    path = reports_dir / filename
    if path.is_symlink() or not path.is_file():
        raise SpecsError(f'joined report does not exist: {filename}')
    meta, error = _load_report_metadata(path)
    if error is not None:
        raise SpecsError(f'joined report has invalid metadata: {filename}: {error}')
    if meta is None:
        raise SpecsError(f'joined report has no metadata: {filename}')
    return meta


def _validate_final_join(report_meta, spec_dir):
    """Validate a final summary's joined_with under the binding lock."""
    joined = report_meta.get('joined_with', [])
    if not joined:
        raise SpecsError('a final summary requires joined_with reviewer and tester reports')
    candidate = report_meta.get('candidate_digest')
    cohort = report_meta.get('cohort')
    if not isinstance(candidate, str) or not candidate.strip():
        raise SpecsError('a final summary requires a nonempty candidate_digest')
    if not isinstance(cohort, str) or not cohort.strip():
        raise SpecsError('a final summary requires a nonempty cohort')
    reports_dir = spec_dir / 'reports'
    roles = set()
    for name in joined:
        meta = _read_joined_report(reports_dir, name)
        if meta.get('artifact') != 'attempt':
            raise SpecsError(f'joined report must be an attempt: {name}')
        if meta.get('final') or meta.get('inferred'):
            raise SpecsError(f'joined report cannot be final or inferred: {name}')
        if meta.get('task_id') != report_meta['task_id']:
            raise SpecsError(f'joined report task_id mismatch: {name}')
        if meta.get('round') != report_meta['round']:
            raise SpecsError(f'joined report round mismatch: {name}')
        if meta.get('candidate_digest') != candidate:
            raise SpecsError(f'joined report candidate_digest mismatch: {name}')
        if meta.get('cohort') != cohort:
            raise SpecsError(f'joined report cohort mismatch: {name}')
        role = meta.get('role')
        verdict = meta.get('verdict')
        if role in ('reviewer', 'tester') and verdict != 'passed':
            raise SpecsError(f'joined {role} report must be passed: {name}')
        elif role in ('developer', 'scope-review') and verdict not in ('passed', 'complete'):
            raise SpecsError(f'joined {role} report must be passed or complete: {name}')
        elif role not in ('reviewer', 'tester', 'developer', 'scope-review'):
            raise SpecsError(f'joined report has an unsupported role: {name}')
        roles.add(role)
    if 'reviewer' not in roles or 'tester' not in roles:
        raise SpecsError('a final summary requires at least one reviewer and one tester in joined_with')
    return report_meta


def _validate_supersedes(report_meta, spec_dir):
    reports_dir = spec_dir / 'reports'
    for name in report_meta.get('supersedes', []):
        path = reports_dir / name
        if path.is_symlink() or not path.is_file():
            raise SpecsError(f'superseded report does not exist: {name}')
    return report_meta


def _load_report_metadata(report_path):
    """Return (metadata, error).  A missing sidecar is (None, None)."""
    sidecar = _report_sidecar_path(report_path)
    if sidecar.is_symlink():
        return None, 'report metadata sidecar is a symlink'
    if not sidecar.is_file():
        return None, None
    try:
        data = json.loads(sidecar.read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        return None, f'report metadata unreadable: {error}'
    try:
        return _validate_report_metadata(data, report_path.name), None
    except SpecsError as error:
        return None, str(error)


def _legacy_report_info(filename):
    """Best-effort legacy role/task/round for a flat report filename (display only)."""
    stem = filename[:-3] if filename.endswith('.md') else filename
    for prefix, role in LEGACY_PREFIX_ROLES:
        if stem.startswith(prefix):
            body = stem[len(prefix):]
            match = re.match(r'^(.*?)(?:-r(\d+))?$', body)
            task_id = match.group(1) or 'unknown'
            return {'role': role, 'task_id': task_id, 'round': int(match.group(2) or 1)}
    return None


def _classify_report(report_path):
    filename = report_path.name
    meta, error = _load_report_metadata(report_path)
    if error is not None:
        return {'kind': 'error', 'filename': filename, 'path': report_path, 'error': error}
    if meta is not None:
        return {'kind': 'structured', 'filename': filename, 'path': report_path,
                'meta': meta, 'task_id': meta['task_id'], 'round': meta['round'],
                'final': bool(meta.get('final', False))}
    legacy = _legacy_report_info(filename)
    if legacy is not None:
        return {'kind': 'legacy', 'filename': filename, 'path': report_path,
                'role': legacy['role'], 'task_id': legacy['task_id'], 'round': legacy['round']}
    return {'kind': 'unclassified', 'filename': filename, 'path': report_path}


def _write(request):
    binding = request.get('binding')
    if binding is None:
        raise SpecsError('write requires a binding')
    kind = request.get('kind')
    content = request.get('content')
    if not isinstance(kind, str) or (kind not in FIXED_DOCS and kind not in SUBDIR_DOCS):
        raise SpecsError('kind must be one of discussion/spec/overview/ticket/research/report')
    if not isinstance(content, str) or '\x00' in content:
        raise SpecsError('content must be a string without NUL')

    report_meta = request.get('report')
    provenance = request.get('provenance')
    if kind != 'report' and report_meta is not None:
        raise SpecsError('report metadata is only valid for kind=report')
    # Content-level metadata validation happens before taking the lock.
    if kind == 'report' and report_meta is not None:
        _validate_report_metadata(report_meta)

    with _binding_lock(binding) as (specs_root, current):
        spec_dir = Path(current['spec_dir'])
        if kind in FIXED_DOCS:
            target = spec_dir / FIXED_DOCS[kind]
            filename = target.name
        else:
            filename = _safe_basename(request.get('filename'))
            target = spec_dir / SUBDIR_DOCS[kind] / filename
        _reject_symlink_components(specs_root, target, 'write target')

        report_sidecar = None
        provenance_sidecar = None
        if kind == 'report':
            if report_meta is not None:
                if not filename.endswith('.md'):
                    raise SpecsError('a structured report filename must end in .md')
                _validate_report_metadata(report_meta, filename)
                if report_meta.get('artifact') == 'final':
                    _validate_final_join(report_meta, spec_dir)
                _validate_supersedes(report_meta, spec_dir)
                report_sidecar = target.with_name(target.name + '.report.json')
                _reject_symlink_components(specs_root, report_sidecar, 'report metadata sidecar')
            else:
                existing = target.with_name(target.name + '.report.json')
                if existing.exists() or existing.is_symlink():
                    raise SpecsError('report already has a metadata sidecar; supply report metadata to rewrite it')
            if isinstance(provenance, dict):
                provenance_sidecar = target.with_name(target.name + '.provenance.json')
                _reject_symlink_components(specs_root, provenance_sidecar, 'provenance sidecar')

        # Every requested sidecar path is preflighted before the document write so a
        # symlink/unsafe sidecar cannot mutate the report document.
        _atomic_write(target, content)
        if report_sidecar is not None:
            _atomic_write(report_sidecar, json.dumps(report_meta, ensure_ascii=False, indent=2) + '\n')
        if provenance_sidecar is not None:
            _atomic_write(provenance_sidecar, json.dumps(
                {'schema_version': SCHEMA_VERSION, 'written_at': _now(),
                 'provenance': provenance}, ensure_ascii=False, indent=2) + '\n')
        index_path = _write_index(spec_dir, current['directory'])

    digest = 'sha256:' + hashlib.sha256(content.encode('utf-8')).hexdigest()
    result = {'schema_version': SCHEMA_VERSION, 'op': 'write', 'path': str(target),
              'digest': digest, 'index_path': index_path}
    if report_sidecar is not None:
        result['report_sidecar'] = str(report_sidecar)
    return result


def _inputs(request):
    binding = request.get('binding')
    if binding is None:
        raise SpecsError('inputs requires a binding')
    with _binding_lock(binding) as (specs_root, current):
        spec_dir = Path(current['spec_dir'])

        def _summarize(path, kind):
            if not path.is_file() or path.is_symlink():
                return None
            digest = 'sha256:' + hashlib.sha256(path.read_bytes()).hexdigest()
            return {'path': str(path), 'digest': digest, 'kind': kind}

        inputs = []
        for rel, kind in (('codebase.json', 'metadata'), ('spec.md', 'spec'),
                          ('discussion.md', 'discussion'), ('overview.md', 'overview')):
            item = _summarize(spec_dir / rel, kind)
            if item:
                inputs.append(item)
        for sub, kind in (('tickets', 'ticket'), ('research', 'research')):
            folder = spec_dir / sub
            if folder.is_dir() and not folder.is_symlink():
                for path in sorted(folder.glob('*.md')):
                    item = _summarize(path, kind)
                    if item:
                        inputs.append(item)
    return {'schema_version': SCHEMA_VERSION, 'op': 'inputs',
            'binding': current, 'inputs': inputs}


# --------------------------------------------------------------------------
# Routing and delivery verification
# --------------------------------------------------------------------------

def _validate_kind_filename(kind, filename):
    if not isinstance(kind, str) or (kind not in FIXED_DOCS and kind not in SUBDIR_DOCS):
        raise SpecsError('kind must be one of discussion/spec/overview/ticket/research/report')
    if kind in SUBDIR_DOCS:
        _safe_basename(filename)
    return kind


def _validate_context(context):
    """A context is a saved schema_version=1 bind response with explicit keys."""
    if not isinstance(context, dict):
        raise SpecsError('context must be a saved bind response object')
    if context.get('schema_version') != SCHEMA_VERSION:
        raise SpecsError('context requires schema_version = 1')
    if context.get('op') != 'bind':
        raise SpecsError('context must be a bind response (op = bind)')
    if 'binding' not in context:
        raise SpecsError('context is missing the binding key (a null binding is explicit)')
    if 'root' not in context:
        raise SpecsError('context is missing the root key')
    binding = context.get('binding')
    if binding is not None and not isinstance(binding, dict):
        raise SpecsError('context binding must be null or an object')
    root = context.get('root')
    if root is not None:
        if not isinstance(root, str) or '\x00' in root or not root.strip():
            raise SpecsError('context root must be a nonempty string or null')
        if not Path(root).expanduser().is_absolute():
            raise SpecsError('context root must be an absolute path')
    return context


def _load_context(request):
    context = request.get('context')
    if context is None and request.get('context_file') is not None:
        context = _read_json_file(request.get('context_file'), 'context_file')
    return _validate_context(context)


def _resolve_user_output(user_output, root):
    if not isinstance(user_output, dict):
        raise SpecsError('user_output must be an object with path and quote')
    path = user_output.get('path')
    quote = user_output.get('quote')
    if not isinstance(path, str) or not path.strip() or '\x00' in path:
        raise SpecsError('user_output.path must be a nonempty string without NUL')
    if not isinstance(quote, str) or not quote.strip() or '\x00' in quote:
        raise SpecsError('user_output.quote must be a nonempty string without NUL')
    if path not in quote:
        raise SpecsError('user_output.quote must contain the exact user_output.path')
    expanded = Path(path).expanduser()
    if not expanded.is_absolute():
        if not isinstance(root, str) or not root.strip():
            raise SpecsError('a relative user_output path requires a saved root')
        expanded = Path(root) / expanded
    return str(expanded.resolve(strict=False))


def _bound_target_path(current, kind, filename):
    """Absolute target path inside a validated binding, without symlink escape checks."""
    spec_dir = Path(current['spec_dir'])
    if kind in FIXED_DOCS:
        return spec_dir / FIXED_DOCS[kind]
    return spec_dir / SUBDIR_DOCS[kind] / _safe_basename(filename)


def _bound_rel_parts(kind, filename):
    """Relative path components inside a spec directory for the given kind."""
    if kind in FIXED_DOCS:
        return (FIXED_DOCS[kind],)
    return (SUBDIR_DOCS[kind], _safe_basename(filename))


def _read_pinned_artifact(spec_dir, rel_parts, expected_identity):
    """Read an artifact through a pinned spec-directory descriptor.

    Opens the spec directory with O_NOFOLLOW|O_DIRECTORY, checks its fstat
    device/inode against the saved binding identity, then opens each remaining
    component with O_NOFOLLOW (intermediate components also O_DIRECTORY) relative
    to the pinned descriptor.  The descriptor pins the original directory inode,
    so a same-name replacement directory — even one renamed back before a final
    named-path check — can never contribute its bytes.  Returns the file bytes.
    """
    try:
        dirfd = os.open(str(spec_dir), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as error:
        raise SpecsError(f'cannot pin spec directory: {error}') from error
    fds = [dirfd]
    try:
        info = os.fstat(dirfd)
        if info.st_dev != expected_identity.get('device') or info.st_ino != expected_identity.get('inode'):
            raise SpecsError('binding changed during verification; nothing accepted')
        current = dirfd
        for part in rel_parts[:-1]:
            next_fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=current)
            fds.append(next_fd)
            current = next_fd
        file_fd = os.open(rel_parts[-1], os.O_RDONLY | os.O_NOFOLLOW, dir_fd=current)
        fds.append(file_fd)
        file_info = os.fstat(file_fd)
        if not stat.S_ISREG(file_info.st_mode):
            raise SpecsError('actual path is not a regular file')
        chunks = []
        while True:
            chunk = os.read(file_fd, 65536)
            if not chunk:
                break
            chunks.append(chunk)
        return b''.join(chunks)
    except SpecsError:
        raise
    except OSError as error:
        raise SpecsError(f'cannot read pinned artifact: {error}') from error
    finally:
        for fd in reversed(fds):
            os.close(fd)


def _route_resolve(context, kind, filename, fallback_output, user_output):
    """Return (mode, path, current_binding_or_none) without touching the filesystem."""
    binding = context.get('binding')
    root = context.get('root')

    if user_output is not None:
        return 'user', _resolve_user_output(user_output, root), None

    if binding is not None:
        if not isinstance(root, str) or not root.strip():
            raise SpecsError('bound context requires a saved root')
        valid, current = _verify_binding(binding)
        if not valid:
            raise SpecsError('binding is no longer valid; the target was deleted or replaced')
        spec_dir = Path(current['spec_dir'])
        specs_root = spec_dir.parent
        # The saved root must agree with the actual spec-root derived from the binding.
        project_root = spec_dir.parents[2]
        if _canonical(project_root) != _canonical(root):
            raise SpecsError('bound context root does not agree with the actual spec root')
        target = _bound_target_path(current, kind, filename)
        # The route path's directories must not escape the spec root; the final
        # filename is a delivery-time concern handled by verify-output/write.
        _reject_symlink_components(specs_root, target.parent, 'route target directory')
        return 'bound', str(target), current

    # Explicit null binding: ordinary mode requires a fallback path.
    if not isinstance(fallback_output, str) or not fallback_output.strip() or '\x00' in fallback_output:
        raise SpecsError('ordinary mode requires a fallback_output path')
    fallback = Path(fallback_output).expanduser()
    if not fallback.is_absolute():
        raise SpecsError('fallback_output must be an absolute path')
    return 'ordinary', str(fallback.resolve(strict=False)), None


def _route(request):
    context = _load_context(request)
    kind = _validate_kind_filename(request.get('kind'), request.get('filename'))
    fallback_output = request.get('fallback_output')
    user_output = request.get('user_output')
    mode, path, current = _route_resolve(context, kind, request.get('filename'),
                                         fallback_output, user_output)
    return {
        'schema_version': SCHEMA_VERSION, 'op': 'route',
        'mode': mode, 'path': path, 'kind': kind,
        'filename': request.get('filename') if kind in SUBDIR_DOCS else None,
        'fallback_output': fallback_output,
        'user_output': user_output,
        'context': context,
        'root': context.get('root'),
        'directory': current['directory'] if current else None,
        'binding': current,
    }


def _verify_output(request):
    route = request.get('route')
    if route is None and request.get('route_file') is not None:
        route = _read_json_file(request.get('route_file'), 'route_file')
    if not isinstance(route, dict):
        raise SpecsError('verify-output requires a route record or route_file')
    if route.get('schema_version') != SCHEMA_VERSION or route.get('op') != 'route':
        raise SpecsError('route record is invalid (schema_version/op)')
    context = _validate_context(route.get('context'))
    kind = _validate_kind_filename(route.get('kind'), route.get('filename'))
    actual_raw = request.get('actual_path')
    if not isinstance(actual_raw, str) or not actual_raw.strip() or '\x00' in actual_raw:
        raise SpecsError('verify-output requires an actual_path')
    actual_lexical = Path(actual_raw).expanduser()
    if not actual_lexical.is_absolute():
        raise SpecsError('actual_path must be an absolute path')

    filename = route.get('filename')
    fallback_output = route.get('fallback_output')
    user_output = route.get('user_output')
    binding = context.get('binding')
    root = context.get('root')

    errors = []
    digest = None
    actual = str(actual_lexical.resolve(strict=False))

    def _check_regular_and_digest():
        nonlocal digest
        try:
            if actual_lexical.is_symlink() or not actual_lexical.is_file():
                errors.append('actual path is not a regular file')
                return
        except OSError as error:
            errors.append(f'actual path cannot be inspected: {error}')
            return
        try:
            digest = 'sha256:' + hashlib.sha256(actual_lexical.read_bytes()).hexdigest()
        except OSError as error:
            errors.append(f'actual path cannot be read: {error}')

    if user_output is not None:
        mode = 'user'
        expected = _resolve_user_output(user_output, root)
        if actual != expected:
            errors.append('actual path does not match the expected route path')
        _check_regular_and_digest()
    elif binding is not None:
        mode = 'bound'
        with _binding_lock(binding) as (specs_root, current):
            spec_dir = Path(current['spec_dir'])
            project_root = spec_dir.parents[2]
            if _canonical(project_root) != _canonical(root):
                errors.append('bound context root does not agree with the actual spec root')
            expected = str(_bound_target_path(current, kind, filename))
            if actual != expected:
                errors.append('actual path does not match the expected route path')
            try:
                _reject_symlink_components(specs_root, actual_lexical, 'actual path')
            except SpecsError as error:
                errors.append(str(error))
            if not errors:
                # Read through a pinned directory descriptor (O_NOFOLLOW on each
                # component) so a same-name replacement directory swapped in and
                # back out cannot contribute its bytes as the original's.
                rel_parts = _bound_rel_parts(kind, filename)
                try:
                    content = _read_pinned_artifact(spec_dir, rel_parts, binding['identity'])
                    digest = 'sha256:' + hashlib.sha256(content).hexdigest()
                except SpecsError as error:
                    errors.append(str(error))
                    digest = None
            # Final named-path identity check to reject a permanently moved target.
            valid_after, _ = _verify_binding(binding)
            if not valid_after:
                errors.append('binding changed during verification; nothing accepted')
                digest = None
    else:
        mode = 'ordinary'
        if not isinstance(fallback_output, str) or not fallback_output.strip() or '\x00' in fallback_output:
            raise SpecsError('ordinary mode requires a fallback_output path')
        fallback = Path(fallback_output).expanduser()
        if not fallback.is_absolute():
            raise SpecsError('fallback_output must be an absolute path')
        expected = str(fallback.resolve(strict=False))
        if actual != expected:
            errors.append('actual path does not match the expected route path')
        _check_regular_and_digest()

    return {
        'schema_version': SCHEMA_VERSION, 'op': 'verify-output',
        'valid': not errors,
        'mode': mode,
        'expected': expected,
        'actual': actual,
        'errors': errors or None,
        'reason': '; '.join(errors) if errors else None,
        'digest': digest,
    }


_HANDLERS = {
    'list': _list, 'create': _create, 'update': _update, 'activate': _activate,
    'delete': _delete, 'trash': _trash, 'restore': _restore, 'purge': _purge,
    'index': _index, 'bind': _bind, 'check': _check, 'write': _write, 'inputs': _inputs,
    'route': _route, 'verify-output': _verify_output,
}


def handle_request(request):
    if not isinstance(request, dict):
        raise SpecsError('request must be a JSON object')
    if request.get('schema_version') not in (None, SCHEMA_VERSION):
        raise SpecsError(f'unsupported schema_version {request.get("schema_version")!r}')
    op = request.get('op')
    if op not in _HANDLERS:
        raise SpecsError(f'unknown op {op!r}')
    return _HANDLERS[op](request)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--request', help='literal JSON request argv (never evaluated by a shell)')
    group.add_argument('--stdin', action='store_true', help='read one JSON request from stdin')
    args = parser.parse_args(argv)
    try:
        payload = sys.stdin.read() if args.stdin else args.request
        result = handle_request(json.loads(payload))
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    except (SpecsError, OSError, ValueError) as error:
        print(json.dumps({'error': str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
