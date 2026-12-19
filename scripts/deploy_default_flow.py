#!/usr/bin/env python3
"""Deploy one shared default workflow rule through each CLI's global instruction entry."""
from __future__ import annotations

import argparse
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile
import uuid

SOURCE = Path(__file__).resolve().parents[1] / "config/agents/herdr-flow-default.md"
SKILL = Path(__file__).resolve().parents[1] / "skills/herdr-flow-simple-orchestrator/SKILL.md"
CLIS = ("trae", "codex", "claude", "opencode", "aider")
START = "<!-- opcflow:herdr-simple-default:start -->"
END = "<!-- opcflow:herdr-simple-default:end -->"


def targets(home: Path | None = None) -> dict:
    isolated = home is not None
    home = (home or Path.home()).expanduser().resolve()
    def root(variable, fallback):
        return Path(fallback if isolated else os.environ.get(variable, str(fallback))).expanduser().resolve()
    config = root("XDG_CONFIG_HOME", home / ".config")
    roots = {"trae": root("TRAE_HOME", home / ".trae"),
             "codex": root("CODEX_HOME", home / ".codex"),
             "claude": root("CLAUDE_CONFIG_DIR", home / ".claude"),
             "opencode": root("OPENCODE_CONFIG_DIR", config / "opencode")}
    result = {}
    for cli, directory in roots.items():
        name = "CLAUDE.md" if cli == "claude" else "AGENTS.md"
        if cli == "codex" and (directory / "AGENTS.override.md").exists():
            name = "AGENTS.override.md"
        result[cli] = {"cli": cli, "root": directory, "instructions": directory / name,
                       "rule": directory / "opcflow/herdr-flow-default.md", "kind": "markdown"}
    result["aider"] = {"cli": "aider", "root": home, "instructions": home / ".aider.conf.yml",
                       "rule": config / "opcflow/herdr-flow-default.md", "kind": "yaml"}
    return result


def render_markdown(original: str, rule: Path, cli: str) -> str:
    # Include the real skill path for CLIs without shared skill discovery.
    block = (f"{START}\n## Default Herdr Simple Flow\n\n"
             "用户发起任务时，先读取并遵循以下默认规则：交互会话中的 agent 默认是 "
             "Coordinator，只做编排，并把实际操作按合同派发给角色 worker；"
             "角色 worker 只执行已分配任务，不嵌套编排。\n\n"
             f"[Agent CLI 全局默认工作流规则](<{rule}>)\n\n"
             f"完整技能：[{SKILL.name}](<{SKILL}>)。按默认规则确定入口后再读取。\n{END}")
    if START in original or END in original:
        if original.count(START) != 1 or original.count(END) != 1:
            raise ValueError("duplicate or incomplete managed instruction markers")
        begin, finish = original.index(START), original.index(END)
        if finish < begin:
            raise ValueError("managed instruction markers are reversed")
        return original[:begin] + block + original[finish + len(END):]
    separator = "" if not original else ("\n" if original.endswith("\n") else "\n\n")
    return original + separator + block + "\n"


def render_aider(original: str, rule: Path) -> str:
    if original.strip():
        try:
            import yaml
            node = yaml.compose(original)
        except Exception as error:
            raise ValueError("existing Aider config requires PyYAML and valid YAML; no overwrite") from error
        if not isinstance(node, yaml.MappingNode):
            raise ValueError("Aider configuration must be a mapping")
        nodes = [value for key, value in node.value if key.value == "read"]
        if len(nodes) > 1:
            raise ValueError("Aider configuration has duplicate read keys")
        if nodes:
            value = nodes[0]
            values = value.value if isinstance(value, yaml.SequenceNode) else [value]
            if any(not isinstance(item, yaml.ScalarNode) or item.tag != "tag:yaml.org,2002:str" for item in values):
                raise ValueError("Aider read setting must contain file paths")
            paths = [item.value for item in values]
            if str(rule) in paths:
                return original
            replacement = json.dumps(paths + [str(rule)], ensure_ascii=False)
            # Preserve all other settings and comments outside this value.
            end = (value.value[-1].end_mark.index if isinstance(value, yaml.SequenceNode)
                   and not value.flow_style and value.value else value.end_mark.index)
            return original[:value.start_mark.index] + replacement + original[end:]
    separator = "" if not original else ("\n" if original.endswith("\n") else "\n\n")
    return original + separator + "# opcflow:herdr-simple-default\nread: " + json.dumps([str(rule)], ensure_ascii=False) + "\n"


def plan(target: dict) -> tuple[dict, bytes, str]:
    if not SOURCE.is_file() or not SKILL.is_file():
        raise ValueError("repository default workflow rule or skill is missing")
    instructions, rule = target["instructions"], target["rule"]
    if instructions.is_symlink() or (instructions.exists() and not instructions.is_file()):
        raise ValueError(f"{target['cli']}: instruction entry must be a regular file; preserve its source")
    if rule.is_symlink():
        if rule.resolve() != SOURCE.resolve():
            raise ValueError(f"{target['cli']}: rule link belongs to another source")
    elif rule.exists():
        raise ValueError(f"{target['cli']}: rule path already contains user content")
    original = instructions.read_bytes() if instructions.exists() else b""
    decoded = original.decode("utf-8")
    updated = render_aider(decoded, rule) if target["kind"] == "yaml" else render_markdown(decoded, rule, target["cli"])
    return ({"cli": target["cli"], "instructions": str(instructions), "rule": str(rule),
             "source": str(SOURCE), "instructions_changed": updated.encode() != original,
             "link_changed": not rule.is_symlink(),
             "instructions_digest": "sha256:" + hashlib.sha256(updated.encode()).hexdigest()}, original, updated)


@contextmanager
def locked(root: Path):
    fd = os.open(root / ".opcflow-default-flow.lock", os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def apply(target: dict) -> dict:
    result, original, updated = plan(target)
    instructions, rule = target["instructions"], target["rule"]
    backup = None
    if result["instructions_changed"] and instructions.exists():
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        backup = instructions.with_name(f"{instructions.name}.pre-herdr-flow.{stamp}.{uuid.uuid4().hex[:8]}")
        shutil.copy2(instructions, backup)
    if result["link_changed"]:
        rule.parent.mkdir(parents=True, exist_ok=True)
        rule.symlink_to(SOURCE)
    if result["instructions_changed"]:
        mode = stat.S_IMODE(instructions.stat().st_mode) if instructions.exists() else 0o600
        fd, temporary = tempfile.mkstemp(prefix=".default-flow.", dir=instructions.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(updated.encode("utf-8"))
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temporary, mode)
            if (instructions.read_bytes() if instructions.exists() else b"") != original:
                raise ValueError("instructions changed during deployment; no overwrite")
            os.replace(temporary, instructions)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
    return {"status": "applied" if result["instructions_changed"] or result["link_changed"] else "unchanged",
            **result, "backup": str(backup) if backup else None}


def deploy(selected=CLIS, home: Path | None = None, dry_run=False) -> list:
    entries = targets(home)
    selected = list(dict.fromkeys(selected))
    plans = [plan(entries[cli])[0] for cli in selected]  # Preflight every CLI before any writes.
    if dry_run:
        return [{"status": "planned", **item} for item in plans]
    with ExitStack() as stack:
        roots = sorted({entries[cli]["root"] for cli in selected})
        for directory in roots:
            directory.mkdir(parents=True, exist_ok=True)
            stack.enter_context(locked(directory))
        for cli in selected:
            plan(entries[cli])  # Recheck conflicts under all deployment locks.
        results = []
        for cli in selected:
            results.append(apply(entries[cli]))
        return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli", choices=CLIS, action="append", help="select a CLI; default is all supported CLIs")
    parser.add_argument("--home", type=Path, help="use an isolated home with standard paths (ignores root overrides)")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        print(json.dumps(deploy(args.cli or CLIS, args.home, args.dry_run), ensure_ascii=False, sort_keys=True))
        return 0
    except (ValueError, OSError, UnicodeError) as error:
        print(json.dumps({"status": "error", "error": str(error)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
