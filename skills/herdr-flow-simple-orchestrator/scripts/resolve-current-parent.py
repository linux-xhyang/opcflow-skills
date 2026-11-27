#!/usr/bin/env python3
"""Resolve the Herdr terminal hosting the current TRAE thread."""

from __future__ import annotations

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any


TRAE_APPS = {"traecli", "traex"}
MAX_SESSION_START_LAG_MS = 120_000
MAX_SESSION_START_LEAD_MS = 10_000


def _hc(*args: str) -> Any:
    completed = subprocess.run(
        ["hc", *args, "--json"],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if completed.returncode != 0:
        message = completed.stderr.strip() or completed.stdout.strip()
        raise RuntimeError(f"hc {' '.join(args)} failed: {message}")
    return json.loads(completed.stdout)


def _is_trae_terminal(terminal: dict[str, Any]) -> bool:
    foreground = terminal.get("foreground") or {}
    status = terminal.get("status") or {}
    argv = foreground.get("argv") or []
    return (
        status.get("app") in TRAE_APPS
        or foreground.get("name") in TRAE_APPS
        or (argv and argv[0] in TRAE_APPS)
    )


def _local_process_identity(pid: int) -> dict[str, str]:
    identity_keys = {"HC_TERMINAL_ID", "TRAECLI_THREAD_ID"}
    identity: dict[str, str] = {}
    proc_environ = f"/proc/{pid}/environ"
    try:
        with open(proc_environ, "rb") as stream:
            entries = stream.read().split(b"\0")
        for entry in entries:
            key_bytes, separator, value_bytes = entry.partition(b"=")
            if not separator:
                continue
            key = key_bytes.decode("ascii", errors="strict")
            if key in identity_keys:
                identity[key] = value_bytes.decode("utf-8", errors="strict")
        if identity:
            return identity
    except (FileNotFoundError, PermissionError, OSError, UnicodeError):
        pass

    completed = subprocess.run(
        ["ps", "eww", "-p", str(pid)],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    if completed.returncode != 0:
        return identity
    for match in re.finditer(
        r"(?:^|\s)(HC_TERMINAL_ID|TRAECLI_THREAD_ID)=([^\s]+)",
        completed.stdout,
    ):
        identity[match.group(1)] = match.group(2)
    return identity


def _candidate_details() -> list[dict[str, Any]]:
    listing = _hc("ls")
    addresses = [
        item["address"]
        for item in listing.get("terminals", [])
        if item.get("state") == "live"
        and item.get("agent") in TRAE_APPS
        and isinstance(item.get("address"), str)
    ]
    details = []
    for address in addresses:
        terminal = _hc("get", address)
        if terminal.get("state") == "live" and _is_trae_terminal(terminal):
            details.append(terminal)
    return details


def _current_session_meta(thread_id: str) -> dict[str, Any] | None:
    inbox = os.environ.get("TRAECLI_SESSION_INBOX", "").strip()
    marker = ".jsonl.artifacts/"
    if marker not in inbox:
        return None
    session_path = Path(inbox.partition(marker)[0] + ".jsonl")
    try:
        with session_path.open(encoding="utf-8") as stream:
            first_line = stream.readline()
        record = json.loads(first_line)
    except (FileNotFoundError, OSError, UnicodeError, json.JSONDecodeError):
        return None
    if record.get("type") != "session_meta":
        return None
    payload = record.get("payload") or {}
    session_id = payload.get("id") or payload.get("session_id")
    if session_id != thread_id:
        return None
    timestamp = payload.get("timestamp")
    cwd = payload.get("cwd")
    if not isinstance(timestamp, str) or not isinstance(cwd, str):
        return None
    try:
        started_ms = int(
            datetime.fromisoformat(timestamp.replace("Z", "+00:00")).timestamp()
            * 1000
        )
    except ValueError:
        return None
    return {
        "session_id": session_id,
        "started_ms": started_ms,
        "cwd": os.path.realpath(cwd),
        "path": str(session_path),
    }


def _foreground_owns_address(terminal: dict[str, Any]) -> bool:
    address = terminal.get("address")
    foreground = terminal.get("foreground") or {}
    pid = foreground.get("pid")
    if not isinstance(address, str) or "/" in address or not isinstance(pid, int):
        return False
    return _local_process_identity(pid).get("HC_TERMINAL_ID") == address


def _matches_session_start(
    terminal: dict[str, Any], session_meta: dict[str, Any]
) -> bool:
    created_ms = terminal.get("created_ms")
    foreground = terminal.get("foreground") or {}
    cwd = foreground.get("cwd") or terminal.get("cwd")
    if not isinstance(created_ms, int) or not isinstance(cwd, str):
        return False
    lag_ms = session_meta["started_ms"] - created_ms
    if not -MAX_SESSION_START_LEAD_MS <= lag_ms <= MAX_SESSION_START_LAG_MS:
        return False
    if os.path.realpath(cwd) != session_meta["cwd"]:
        return False
    return _foreground_owns_address(terminal)


def _emit(
    terminal: dict[str, Any],
    *,
    thread_id: str,
    evidence: str,
    session_meta: dict[str, Any] | None = None,
) -> int:
    result: dict[str, Any] = {
        "address": terminal["address"],
        "thread_id": thread_id,
        "evidence": evidence,
    }
    if session_meta is not None:
        result.update(
            {
                "session_id": session_meta["session_id"],
                "session_started_ms": session_meta["started_ms"],
                "session_cwd": session_meta["cwd"],
            }
        )
    print(json.dumps(result, sort_keys=True))
    return 0


def _validate_frozen(address: str, recorded_thread: str, thread_id: str) -> int:
    if recorded_thread != thread_id:
        print("frozen Coordinator belongs to another TRAE thread", file=sys.stderr)
        return 2
    terminal = _hc("get", address)
    if terminal.get("state") != "live" or not _is_trae_terminal(terminal):
        print("frozen Coordinator is not a live TRAE terminal", file=sys.stderr)
        return 2
    argv = (terminal.get("foreground") or {}).get("argv") or []
    if "resume" in argv:
        resume_index = argv.index("resume")
        resumed_thread = argv[resume_index + 1] if resume_index + 1 < len(argv) else None
        if resumed_thread != thread_id:
            print("frozen Coordinator foreground belongs to another thread", file=sys.stderr)
            return 2
    if not _foreground_owns_address(terminal):
        print("frozen Coordinator foreground identity is invalid", file=sys.stderr)
        return 2
    return _emit(
        terminal,
        thread_id=thread_id,
        evidence="frozen_run_record+foreground.HC_TERMINAL_ID",
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--frozen")
    parser.add_argument("--recorded-thread")
    args = parser.parse_args()
    if bool(args.frozen) != bool(args.recorded_thread):
        parser.error("--frozen and --recorded-thread must be used together")

    thread_id = os.environ.get("TRAECLI_THREAD_ID", "").strip()
    if not thread_id:
        print("current TRAECLI_THREAD_ID is unavailable", file=sys.stderr)
        return 2

    if args.frozen:
        return _validate_frozen(args.frozen, args.recorded_thread, thread_id)

    candidates = _candidate_details()
    direct = [
        terminal
        for terminal in candidates
        if thread_id in ((terminal.get("foreground") or {}).get("argv") or [])
    ]
    if len(direct) > 1:
        print("current TRAE thread matches multiple live Herdr terminals", file=sys.stderr)
        return 2

    matches = direct
    evidence = "foreground.argv"
    session_meta = None
    if not matches:
        session_meta = _current_session_meta(thread_id)
        evidence = "session_meta+terminal_created_ms+foreground.HC_TERMINAL_ID"
        matches = (
            [
                terminal
                for terminal in candidates
                if _matches_session_start(terminal, session_meta)
            ]
            if session_meta is not None
            else []
        )

    if not matches:
        session_meta = None
        evidence = "foreground.process.TRAECLI_THREAD_ID"
        matches = []
        for terminal in candidates:
            address = terminal["address"]
            foreground = terminal.get("foreground") or {}
            pid = foreground.get("pid")
            if "/" in address or not isinstance(pid, int):
                continue
            if _local_process_identity(pid).get("TRAECLI_THREAD_ID") == thread_id:
                matches.append(terminal)

    if not matches:
        evidence = "validated_foreground.HC_TERMINAL_ID"
        hinted_address = os.environ.get("HC_TERMINAL_ID", "").strip()
        matches = []
        for terminal in candidates:
            address = terminal["address"]
            foreground = terminal.get("foreground") or {}
            pid = foreground.get("pid")
            argv = foreground.get("argv") or []
            if address != hinted_address or "/" in address or not isinstance(pid, int):
                continue
            if "resume" in argv:
                resume_index = argv.index("resume")
                resumed_thread = (
                    argv[resume_index + 1] if resume_index + 1 < len(argv) else None
                )
                if resumed_thread != thread_id:
                    continue
            if _foreground_owns_address(terminal):
                matches.append(terminal)

    if len(matches) != 1:
        print(
            f"current TRAE thread matched {len(matches)} live Herdr terminals",
            file=sys.stderr,
        )
        return 2

    return _emit(
        matches[0],
        thread_id=thread_id,
        evidence=evidence,
        session_meta=session_meta,
    )


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (RuntimeError, json.JSONDecodeError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(2) from error
