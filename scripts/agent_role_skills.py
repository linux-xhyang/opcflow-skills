#!/usr/bin/env python3
"""Resolve selected skill names to installed on-disk SKILL.md references (read-only, no scan/install)."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys

# Same identifier syntax as the role configuration, so a configured name is always resolvable.
SKILL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
MAX_SKILL_BYTES = 256 * 1024
MAX_SKILLS = 64
SNAPSHOT_KIND = "selected_skills"
# Runtime alias -> CLI skills directory. Unknown runtimes need explicit trusted roots.
CLI_SKILLS_DIRS = {"traex": ("TRAE_HOME", ".trae"), "claude": ("CLAUDE_CONFIG_DIR", ".claude"), "claude-code": ("CLAUDE_CONFIG_DIR", ".claude"), "codex": ("CODEX_HOME", ".codex")}
SHARED_SKILLS_DIR = Path(".agents") / "skills"


class SkillError(ValueError):
    """Raised for any invalid name, root, or unreadable/oversized skill file."""


def _match_name(name):
    if not isinstance(name, str) or not SKILL.fullmatch(name):
        raise SkillError(f"invalid skill name {name!r}: expected a simple identifier "
                         f"matching {SKILL.pattern}")
    return name


def validate_names(names):
    """Return the validated, order-preserving list; repeated names collapse to one reference."""
    if not isinstance(names, list) or len(names) > MAX_SKILLS:
        raise SkillError(f"skills must be a list of at most {MAX_SKILLS} names")
    seen, unique = set(), []
    for name in names:
        _match_name(name)
        if name not in seen:
            seen.add(name)
            unique.append(name)
    return unique


def default_roots(runtime):
    """Trusted ordered roots: the runtime CLI skills dir first, then the shared ~/.agents/skills."""
    if runtime is None:
        raise SkillError("runtime is required for default roots (or pass explicit --root directories)")
    if not isinstance(runtime, str) or runtime not in CLI_SKILLS_DIRS:
        raise SkillError(f"unsupported runtime {runtime!r} for skill lookup; known: {sorted(CLI_SKILLS_DIRS)}")
    env, folder = CLI_SKILLS_DIRS[runtime]
    base = Path(os.environ[env]) if env and os.environ.get(env) else Path.home() / folder
    return [base / "skills", Path.home() / SHARED_SKILLS_DIR]


def _roots(roots):
    if not roots:
        raise SkillError("at least one trusted skill root is required")
    out = []
    for root in roots:
        if not isinstance(root, (str, os.PathLike)):
            raise SkillError(f"skill root must be a path, got {type(root).__name__}")
        path = Path(root)
        if not path.is_absolute():
            raise SkillError(f"skill root must be absolute: {root}")
        out.append(path)
    return out


def read_skill(path):
    """Bounded read of one SKILL.md; returns (data, canonical_path). Symlinks are followed."""
    try:
        info = path.stat()  # follows symlinks; a broken link raises here
    except OSError as exc:
        raise SkillError(f"skill file {path} is missing or unreadable: {exc.strerror or exc}") from exc
    if not stat.S_ISREG(info.st_mode):
        raise SkillError(f"skill file {path} is not a regular file")
    if info.st_size > MAX_SKILL_BYTES:
        raise SkillError(f"skill file {path} exceeds {MAX_SKILL_BYTES} bytes")
    try:
        with path.open("rb") as stream:
            data = stream.read(MAX_SKILL_BYTES + 1)
    except OSError as exc:
        raise SkillError(f"skill file {path} cannot be read: {exc.strerror or exc}") from exc
    if len(data) > MAX_SKILL_BYTES:
        raise SkillError(f"skill file {path} exceeds {MAX_SKILL_BYTES} bytes")
    try:
        data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SkillError(f"skill file {path} is not valid UTF-8: {exc}") from exc
    return data, path.resolve()


def resolve_skills(names, roots=None, runtime=None):
    """Resolve exactly the requested names under ordered trusted roots; never scan or install.

    First root containing <root>/<name>/SKILL.md wins. The result is an on-disk readability proof
    only: nothing here claims the skill is loaded, enabled, or supported by any runtime.
    """
    names = validate_names(names)
    if names or roots or runtime:
        roots = _roots(roots) if roots else default_roots(runtime)
    else:
        roots = []  # empty selection needs no root
    skills, collapsed = [], []
    by_canonical = {}
    for name in names:
        # lexists on the skill directory: a broken link or a directory without SKILL.md in an earlier
        # root is an error from read_skill, never a silent fallback to a later root.
        candidates = [root for root in roots if os.path.lexists(root / name)]
        if not candidates:
            raise SkillError(f"skill {name!r} not found in any trusted root: {[str(r) for r in roots]}")
        root = candidates[0]
        path = root / name / "SKILL.md"
        data, canonical = read_skill(path)
        key = (str(canonical), hashlib.sha256(data).hexdigest())
        if key in by_canonical:
            collapsed.append({"name": name, "same_as": by_canonical[key]})
            continue
        by_canonical[key] = name
        skills.append({"name": name, "path": str(path), "canonical_path": str(canonical),
                       "digest": "sha256:" + key[1], "bytes": len(data), "root": str(root),
                       "also_found_in_roots": [str(r) for r in candidates[1:]],
                       "proof": "readable_on_disk"})
    return {"schema_version": 1, "kind": SNAPSHOT_KIND, "runtime": runtime, "roots": [str(r) for r in roots],
            "skills": skills, "deduplicated": collapsed, "status": "readable_on_disk"}


def _load_json(source):
    try:
        raw = sys.stdin.read() if source == "-" else Path(source).read_text(encoding="utf-8")
        value = json.loads(raw)
    except (OSError, ValueError) as exc:
        raise SkillError(f"cannot read JSON from {source}: {exc}") from exc
    if not isinstance(value, dict):
        raise SkillError("role JSON must be an object")
    return value


def _role_skills(role):
    """Selected skill names from an effective role object; malformed shapes are SkillError, never tracebacks."""
    skills = role.get("skills")
    if not isinstance(skills, list):
        raise SkillError("role JSON has no skills list")
    return skills


def _role_runtime(role):
    agent = role.get("agent")
    if agent is not None and not isinstance(agent, str):
        raise SkillError("role JSON agent must be a string")
    return agent


def _emit(value):
    print(json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("resolve",))
    parser.add_argument("--skill", action="append", help="selected skill name (repeatable); empty list is allowed")
    parser.add_argument("--role-json", help="effective role JSON (file or -): uses its skills and agent")
    parser.add_argument("--runtime", help="agent alias for default roots (traex, claude, codex)")
    parser.add_argument("--root", action="append", help="explicit trusted skills root (repeatable, absolute)")
    args = parser.parse_args(argv)
    try:
        names, runtime = list(args.skill or []), args.runtime
        if args.role_json is not None:
            role = _load_json(args.role_json)
            names += _role_skills(role)
            runtime = runtime or _role_runtime(role)
        _emit(resolve_skills(names, args.root, runtime))
    except SkillError as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
