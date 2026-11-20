from __future__ import annotations

from dataclasses import dataclass, field
import difflib
import errno
import hashlib
import json
import os
from pathlib import Path, PurePath
import stat
import subprocess
import sys
from typing import Any, Mapping


PROVIDER_TOOL_SERVER_VERSION = "herdr-flow.provider-tools@1"
_READ_ROLES = frozenset({"analyzer", "developer", "reviewer", "tester"})
_ROLES = _READ_ROLES | {"committer"}
_MAX_FILE_BYTES = 1024 * 1024
_MAX_OUTPUT_BYTES = 256 * 1024
_MAX_LINES = 1000
_MAX_MATCHES = 500
_MAX_FILES = 10_000
_MAX_PATTERN_BYTES = 4096
_MAX_GIT_BLOB_BYTES = 16 * 1024 * 1024
_MAX_GIT_METADATA_BYTES = 8 * 1024 * 1024
_DIRECTORY_FLAGS = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_GIT_EXECUTABLE = Path("/usr/bin/git")


class ProviderToolError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class _GitEntry:
    mode: str
    object_id: str
    stage: int = 0


@dataclass(frozen=True, slots=True)
class ProviderToolPolicy:
    role: str
    source_roots: tuple[Path, ...]
    _root_identities: tuple[tuple[int, int], ...] = field(
        init=False, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        if self.role not in _ROLES or not self.source_roots or not _NOFOLLOW:
            raise ProviderToolError("provider tool policy is unsupported")
        roots: list[Path] = []
        identities: list[tuple[int, int]] = []
        for value in self.source_roots:
            candidate = Path(value)
            if not candidate.is_absolute() or candidate.is_symlink():
                raise ProviderToolError("provider source root is unsafe")
            try:
                resolved = candidate.resolve(strict=True)
            except OSError as exc:
                raise ProviderToolError("provider source root is unavailable") from exc
            if resolved != candidate:
                raise ProviderToolError("provider source root is unsafe")
            descriptor = self._open_absolute_directory(candidate)
            try:
                metadata = os.fstat(descriptor)
                if not stat.S_ISDIR(metadata.st_mode):
                    raise ProviderToolError("provider source root is unsafe")
                roots.append(candidate)
                identities.append((metadata.st_dev, metadata.st_ino))
            finally:
                os.close(descriptor)
        if len(set(roots)) != len(roots):
            raise ProviderToolError("provider source roots must be unique")
        object.__setattr__(self, "source_roots", tuple(roots))
        object.__setattr__(self, "_root_identities", tuple(identities))

    @classmethod
    def from_environment(
        cls, environment: Mapping[str, str] | None = None
    ) -> "ProviderToolPolicy":
        values = os.environ if environment is None else environment
        role = values.get("HERDR_FLOW_ROLE")
        raw_roots = values.get("HERDR_FLOW_SOURCE_ROOTS")
        if role not in _ROLES or raw_roots is None:
            raise ProviderToolError("provider tool environment is incomplete")
        try:
            decoded = json.loads(raw_roots)
        except json.JSONDecodeError as exc:
            raise ProviderToolError("provider source roots are malformed") from exc
        if (
            not isinstance(decoded, list)
            or not decoded
            or any(not isinstance(item, str) or not item for item in decoded)
        ):
            raise ProviderToolError("provider source roots are malformed")
        roots: list[Path] = []
        for item in decoded:
            candidate = Path(item)
            if not candidate.is_absolute() or candidate.is_symlink():
                raise ProviderToolError("provider source root is unsafe")
            try:
                resolved = candidate.resolve(strict=True)
            except OSError as exc:
                raise ProviderToolError("provider source root is unavailable") from exc
            if resolved != candidate or not resolved.is_dir():
                raise ProviderToolError("provider source root is unsafe")
            roots.append(resolved)
        return cls(role=role, source_roots=tuple(roots))

    def tool_definitions(self) -> tuple[dict[str, object], ...]:
        if self.role == "committer":
            return (
                {
                    "name": "inspect_git",
                    "description": (
                        "Read one Coordinator-approved Git fact without changing "
                        "the repository or Git metadata."
                    ),
                    "inputSchema": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "repository": {"type": "string"},
                            "operation": {
                                "type": "string",
                                "enum": ["head", "status", "diff", "diff_cached"],
                            },
                        },
                        "required": ["repository", "operation"],
                    },
                },
            )
        return (
            {
                "name": "read_source",
                "description": (
                    "Read UTF-8 text from a Coordinator-approved source root. "
                    "The tool cannot write files or follow symlinks."
                ),
                "inputSchema": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "path": {"type": "string"},
                        "start_line": {"type": "integer", "minimum": 1},
                        "max_lines": {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": _MAX_LINES,
                        },
                    },
                    "required": ["path"],
                },
            },
            {
                "name": "list_source",
                "description": (
                    "List regular non-symlink files below a Coordinator-approved "
                    "source directory."
                ),
                "inputSchema": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "root": {"type": "string"},
                        "pattern": {"type": "string"},
                    },
                    "required": ["root"],
                },
            },
            {
                "name": "search_source",
                "description": (
                    "Search for a literal UTF-8 string below a Coordinator-approved "
                    "source directory without executing a command."
                ),
                "inputSchema": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "root": {"type": "string"},
                        "query": {"type": "string", "minLength": 1},
                        "pattern": {"type": "string"},
                        "max_matches": {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": _MAX_MATCHES,
                        },
                    },
                    "required": ["root", "query"],
                },
            },
        )

    def call(self, name: object, arguments: object) -> str:
        if not isinstance(name, str) or not isinstance(arguments, dict):
            raise ProviderToolError("provider tool call is malformed")
        if name == "read_source" and self.role in _READ_ROLES:
            return self._read_source(arguments)
        if name == "list_source" and self.role in _READ_ROLES:
            return self._list_source(arguments)
        if name == "search_source" and self.role in _READ_ROLES:
            return self._search_source(arguments)
        if name == "inspect_git" and self.role == "committer":
            return self._inspect_git(arguments)
        raise ProviderToolError("provider tool is not allowed for this role")

    @staticmethod
    def _open_absolute_directory(path: Path) -> int:
        descriptor = os.open("/", _DIRECTORY_FLAGS | _NOFOLLOW)
        try:
            for part in path.parts[1:]:
                child = os.open(
                    part,
                    _DIRECTORY_FLAGS | _NOFOLLOW,
                    dir_fd=descriptor,
                )
                os.close(descriptor)
                descriptor = child
            return descriptor
        except OSError as exc:
            os.close(descriptor)
            raise ProviderToolError("provider path cannot be opened safely") from exc

    def _open_root(self, index: int) -> int:
        descriptor = self._open_absolute_directory(self.source_roots[index])
        metadata = os.fstat(descriptor)
        if (metadata.st_dev, metadata.st_ino) != self._root_identities[index]:
            os.close(descriptor)
            raise ProviderToolError("provider source root identity changed")
        return descriptor

    def _locate_path(self, value: object) -> tuple[Path, int, tuple[str, ...]]:
        if not isinstance(value, str) or not value or "\x00" in value:
            raise ProviderToolError("provider path is malformed")
        candidate = Path(value)
        if (
            not candidate.is_absolute()
            or any(part in {"", ".", ".."} for part in candidate.parts[1:])
        ):
            raise ProviderToolError("provider path is unsafe")
        matches = tuple(
            (len(root.parts), index, root)
            for index, root in enumerate(self.source_roots)
            if candidate == root or candidate.is_relative_to(root)
        )
        if not matches:
            raise ProviderToolError("provider path is outside approved roots")
        _, index, root = max(matches)
        return candidate, index, candidate.relative_to(root).parts

    def _open_approved_path(
        self, value: object, *, directory: bool
    ) -> tuple[int, Path]:
        candidate, root_index, relative_parts = self._locate_path(value)
        descriptor = self._open_root(root_index)
        try:
            for offset, part in enumerate(relative_parts):
                final = offset == len(relative_parts) - 1
                flags = os.O_RDONLY | _NOFOLLOW
                if not final or directory:
                    flags |= getattr(os, "O_DIRECTORY", 0)
                child = os.open(part, flags, dir_fd=descriptor)
                os.close(descriptor)
                descriptor = child
            metadata = os.fstat(descriptor)
            expected = stat.S_ISDIR if directory else stat.S_ISREG
            if not expected(metadata.st_mode):
                raise ProviderToolError(
                    "provider path is not a directory"
                    if directory
                    else "provider path is not a regular file"
                )
            return descriptor, candidate
        except ProviderToolError:
            os.close(descriptor)
            raise
        except OSError as exc:
            os.close(descriptor)
            raise ProviderToolError("provider path cannot be opened safely") from exc

    @staticmethod
    def _valid_pattern(value: object) -> str:
        if (
            not isinstance(value, str)
            or not value
            or "\x00" in value
            or len(value.encode("utf-8")) > _MAX_PATTERN_BYTES
            or Path(value).is_absolute()
            or ".." in Path(value).parts
        ):
            raise ProviderToolError("provider file pattern is invalid")
        return value

    @staticmethod
    def _pattern_matches(path: str, pattern: str) -> bool:
        if "/" not in pattern:
            return "/" not in path and PurePath(path).match(pattern)
        if PurePath(path).match(pattern):
            return True
        return pattern.startswith("**/") and PurePath(path).match(pattern[3:])

    @classmethod
    def _walk_files(
        cls,
        descriptor: int,
        pattern: str,
        visitor: Any,
    ) -> None:
        visited = 0

        def walk(directory_fd: int, prefix: tuple[str, ...]) -> None:
            nonlocal visited
            try:
                names = sorted(os.listdir(directory_fd))
            except OSError as exc:
                raise ProviderToolError("provider source directory is unreadable") from exc
            for name in names:
                relative_parts = prefix + (name,)
                if ".git" in relative_parts:
                    continue
                try:
                    metadata = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
                except OSError as exc:
                    raise ProviderToolError("provider source tree changed") from exc
                if stat.S_ISDIR(metadata.st_mode):
                    try:
                        child = os.open(
                            name,
                            _DIRECTORY_FLAGS | _NOFOLLOW,
                            dir_fd=directory_fd,
                        )
                    except OSError as exc:
                        raise ProviderToolError("provider source tree changed") from exc
                    try:
                        opened = os.fstat(child)
                        if (opened.st_dev, opened.st_ino) != (
                            metadata.st_dev,
                            metadata.st_ino,
                        ):
                            raise ProviderToolError("provider source tree changed")
                        walk(child, relative_parts)
                    finally:
                        os.close(child)
                elif stat.S_ISREG(metadata.st_mode):
                    visited += 1
                    if visited > _MAX_FILES:
                        raise ProviderToolError("provider source tree exceeds its limit")
                    relative = "/".join(relative_parts)
                    if cls._pattern_matches(relative, pattern):
                        visitor(directory_fd, name, relative, metadata)

        walk(descriptor, ())

    @staticmethod
    def _exact_keys(arguments: dict[object, object], allowed: set[str]) -> None:
        if any(not isinstance(key, str) for key in arguments) or set(arguments) - allowed:
            raise ProviderToolError("provider tool arguments are malformed")

    def _read_source(self, arguments: dict[object, object]) -> str:
        self._exact_keys(arguments, {"path", "start_line", "max_lines"})
        start_line = arguments.get("start_line", 1)
        max_lines = arguments.get("max_lines", 400)
        if (
            isinstance(start_line, bool)
            or not isinstance(start_line, int)
            or start_line < 1
            or isinstance(max_lines, bool)
            or not isinstance(max_lines, int)
            or not 1 <= max_lines <= _MAX_LINES
        ):
            raise ProviderToolError("provider line range is invalid")
        descriptor, _ = self._open_approved_path(
            arguments.get("path"), directory=False
        )
        try:
            metadata = os.fstat(descriptor)
            if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > _MAX_FILE_BYTES:
                raise ProviderToolError("provider source file is unsupported")
            with os.fdopen(descriptor, "rb") as source:
                descriptor = -1
                payload = source.read(_MAX_FILE_BYTES + 1)
        finally:
            if descriptor >= 0:
                os.close(descriptor)
        if len(payload) > _MAX_FILE_BYTES:
            raise ProviderToolError("provider source file is unsupported")
        try:
            lines = payload.decode("utf-8").splitlines()
        except UnicodeDecodeError as exc:
            raise ProviderToolError("provider source is not UTF-8 text") from exc
        selected = lines[start_line - 1 : start_line - 1 + max_lines]
        result = "\n".join(
            f"{number}:{line}"
            for number, line in enumerate(selected, start=start_line)
        )
        return self._bounded(result)

    def _list_source(self, arguments: dict[object, object]) -> str:
        self._exact_keys(arguments, {"root", "pattern"})
        descriptor, _ = self._open_approved_path(
            arguments.get("root"), directory=True
        )
        pattern = self._valid_pattern(arguments.get("pattern", "**/*"))
        files: list[str] = []
        try:
            self._walk_files(
                descriptor,
                pattern,
                lambda _parent, _name, relative, _metadata: files.append(relative),
            )
        finally:
            os.close(descriptor)
        return self._bounded("\n".join(sorted(files)))

    def _search_source(self, arguments: dict[object, object]) -> str:
        self._exact_keys(arguments, {"root", "query", "pattern", "max_matches"})
        query = arguments.get("query")
        pattern = self._valid_pattern(arguments.get("pattern", "**/*"))
        max_matches = arguments.get("max_matches", 100)
        if (
            not isinstance(query, str)
            or not query
            or "\x00" in query
            or len(query.encode("utf-8")) > _MAX_PATTERN_BYTES
        ):
            raise ProviderToolError("provider search query is invalid")
        if (
            isinstance(max_matches, bool)
            or not isinstance(max_matches, int)
            or not 1 <= max_matches <= _MAX_MATCHES
        ):
            raise ProviderToolError("provider search arguments are invalid")
        matches: list[str] = []
        descriptor, _ = self._open_approved_path(
            arguments.get("root"), directory=True
        )

        def search(
            parent_fd: int,
            name: str,
            relative: str,
            expected: os.stat_result,
        ) -> None:
            if len(matches) >= max_matches:
                return
            try:
                source_fd = os.open(
                    name, os.O_RDONLY | _NOFOLLOW, dir_fd=parent_fd
                )
            except OSError as exc:
                raise ProviderToolError("provider source tree changed") from exc
            try:
                observed = os.fstat(source_fd)
                if (observed.st_dev, observed.st_ino) != (
                    expected.st_dev,
                    expected.st_ino,
                ):
                    raise ProviderToolError("provider source tree changed")
                if observed.st_size > _MAX_FILE_BYTES:
                    return
                with os.fdopen(source_fd, "rb") as source:
                    source_fd = -1
                    payload = source.read(_MAX_FILE_BYTES + 1)
                if len(payload) > _MAX_FILE_BYTES:
                    return
                try:
                    text = payload.decode("utf-8")
                except UnicodeDecodeError:
                    return
            finally:
                if source_fd >= 0:
                    os.close(source_fd)
            for number, line in enumerate(text.splitlines(), start=1):
                if query in line:
                    matches.append(f"{relative}:{number}:{line}")
                    if len(matches) >= max_matches:
                        return

        try:
            self._walk_files(descriptor, pattern, search)
        finally:
            os.close(descriptor)
        return self._bounded("\n".join(matches))

    def _inspect_git(self, arguments: dict[object, object]) -> str:
        self._exact_keys(arguments, {"repository", "operation"})
        operation = arguments.get("operation")
        if operation not in {"head", "status", "diff", "diff_cached"}:
            raise ProviderToolError("provider Git operation is not allowed")
        repository_fd, _ = self._open_approved_path(
            arguments.get("repository"), directory=True
        )
        try:
            try:
                git_fd = os.open(
                    ".git",
                    _DIRECTORY_FLAGS | _NOFOLLOW,
                    dir_fd=repository_fd,
                )
            except OSError as exc:
                raise ProviderToolError(
                    "provider repository metadata is unsupported"
                ) from exc
            try:
                self._reject_linked_git_metadata(git_fd)
                if operation == "head":
                    return self._bounded(
                        self._run_git(
                            repository_fd,
                            git_fd,
                            "rev-parse",
                            "--verify",
                            "HEAD",
                        ).decode("ascii")
                    )
                head = self._git_tree_entries(repository_fd, git_fd)
                index, unmerged = self._git_index_entries(repository_fd, git_fd)
                if operation == "status":
                    return self._bounded(
                        self._git_status(repository_fd, git_fd, head, index, unmerged)
                    )
                if unmerged:
                    raise ProviderToolError(
                        "provider Git inspection does not support unmerged entries"
                    )
                if operation == "diff_cached":
                    return self._bounded(
                        self._git_cached_diff(repository_fd, git_fd, head, index)
                    )
                return self._bounded(
                    self._git_worktree_diff(repository_fd, git_fd, index)
                )
            finally:
                os.close(git_fd)
        finally:
            os.close(repository_fd)

    @staticmethod
    def _reject_linked_git_metadata(git_fd: int) -> None:
        def exists(parts: tuple[str, ...]) -> bool:
            descriptor = os.dup(git_fd)
            try:
                for offset, part in enumerate(parts):
                    final = offset == len(parts) - 1
                    try:
                        metadata = os.stat(
                            part, dir_fd=descriptor, follow_symlinks=False
                        )
                    except FileNotFoundError:
                        return False
                    if final:
                        return True
                    if not stat.S_ISDIR(metadata.st_mode):
                        return True
                    child = os.open(
                        part,
                        _DIRECTORY_FLAGS | _NOFOLLOW,
                        dir_fd=descriptor,
                    )
                    os.close(descriptor)
                    descriptor = child
                return False
            finally:
                os.close(descriptor)

        if exists(("commondir",)) or exists(("objects", "info", "alternates")):
            raise ProviderToolError("provider repository metadata is linked externally")

    @staticmethod
    def _run_git(repository_fd: int, git_fd: int, *arguments: str) -> bytes:
        try:
            executable = _GIT_EXECUTABLE.resolve(strict=True)
        except OSError as exc:
            raise ProviderToolError("provider Git executable is unavailable") from exc
        if not os.access(executable, os.X_OK):
            raise ProviderToolError("provider Git executable is unavailable")
        environment = {
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_ATTR_NOSYSTEM": "1",
            "GIT_DIR": ".git",
            "GIT_WORK_TREE": ".",
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_NO_LAZY_FETCH": "1",
            "GIT_NO_REPLACE_OBJECTS": "1",
            "GIT_PAGER": "cat",
            "GIT_TERMINAL_PROMPT": "0",
            "HOME": "/",
            "LANG": "C",
            "LC_ALL": "C",
            "PATH": "/usr/bin:/bin",
        }
        completed = subprocess.run(
            (
                sys.executable,
                "-c",
                (
                    "import os,sys; os.fchdir(int(sys.argv[1])); "
                    "os.execve(sys.argv[2], sys.argv[2:], os.environ)"
                ),
                str(repository_fd),
                str(executable),
                "--no-pager",
                "-c",
                "core.fsmonitor=false",
                "-c",
                "core.hooksPath=/dev/null",
                "-c",
                "core.excludesFile=/dev/null",
                *arguments,
            ),
            env=environment,
            pass_fds=(repository_fd, git_fd),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
            timeout=15,
        )
        if completed.returncode != 0:
            raise ProviderToolError("provider Git inspection failed")
        if len(completed.stdout) > _MAX_GIT_METADATA_BYTES:
            raise ProviderToolError("provider Git metadata exceeds its limit")
        return completed.stdout

    @staticmethod
    def _safe_git_path(payload: bytes) -> str:
        try:
            value = payload.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ProviderToolError("provider Git path is not UTF-8") from exc
        path = PurePath(value)
        if (
            not value
            or "\n" in value
            or "\r" in value
            or path.is_absolute()
            or any(part in {"", ".", "..", ".git"} for part in path.parts)
        ):
            raise ProviderToolError("provider Git path is unsafe")
        return value

    def _git_index_entries(
        self, repository_fd: int, git_fd: int
    ) -> tuple[dict[str, _GitEntry], set[str]]:
        output = self._run_git(repository_fd, git_fd, "ls-files", "--stage", "-z")
        entries: dict[str, _GitEntry] = {}
        unmerged: set[str] = set()
        for record in output.split(b"\x00"):
            if not record:
                continue
            try:
                header, raw_path = record.split(b"\t", 1)
                raw_mode, raw_object, raw_stage = header.split(b" ")
                mode = raw_mode.decode("ascii")
                object_id = raw_object.decode("ascii")
                stage = int(raw_stage)
            except (ValueError, UnicodeDecodeError) as exc:
                raise ProviderToolError("provider Git index is malformed") from exc
            path = self._safe_git_path(raw_path)
            if stage:
                unmerged.add(path)
            else:
                entries[path] = _GitEntry(mode=mode, object_id=object_id)
        return entries, unmerged

    def _git_tree_entries(
        self, repository_fd: int, git_fd: int
    ) -> dict[str, _GitEntry]:
        output = self._run_git(
            repository_fd,
            git_fd,
            "ls-tree",
            "-r",
            "-z",
            "--full-tree",
            "HEAD",
        )
        entries: dict[str, _GitEntry] = {}
        for record in output.split(b"\x00"):
            if not record:
                continue
            try:
                header, raw_path = record.split(b"\t", 1)
                raw_mode, _raw_type, raw_object = header.split(b" ")
                mode = raw_mode.decode("ascii")
                object_id = raw_object.decode("ascii")
            except (ValueError, UnicodeDecodeError) as exc:
                raise ProviderToolError("provider Git tree is malformed") from exc
            path = self._safe_git_path(raw_path)
            entries[path] = _GitEntry(mode=mode, object_id=object_id)
        return entries

    @staticmethod
    def _open_relative_parent(
        repository_fd: int, path: str
    ) -> tuple[int, str] | None:
        parts = PurePath(path).parts
        descriptor = os.dup(repository_fd)
        try:
            for part in parts[:-1]:
                try:
                    child = os.open(
                        part,
                        _DIRECTORY_FLAGS | _NOFOLLOW,
                        dir_fd=descriptor,
                    )
                except FileNotFoundError:
                    os.close(descriptor)
                    return None
                os.close(descriptor)
                descriptor = child
            return descriptor, parts[-1]
        except OSError as exc:
            os.close(descriptor)
            raise ProviderToolError("provider worktree path changed") from exc

    @classmethod
    def _worktree_blob(
        cls, repository_fd: int, path: str
    ) -> tuple[str, bytes] | None:
        parent = cls._open_relative_parent(repository_fd, path)
        if parent is None:
            return None
        parent_fd, name = parent
        try:
            try:
                metadata = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
            except FileNotFoundError:
                return None
            if stat.S_ISLNK(metadata.st_mode):
                try:
                    target = os.readlink(name, dir_fd=parent_fd)
                except OSError as exc:
                    raise ProviderToolError("provider worktree path changed") from exc
                return "120000", os.fsencode(target)
            if not stat.S_ISREG(metadata.st_mode):
                return None
            if metadata.st_size > _MAX_GIT_BLOB_BYTES:
                raise ProviderToolError("provider Git blob exceeds its limit")
            try:
                descriptor = os.open(
                    name, os.O_RDONLY | _NOFOLLOW, dir_fd=parent_fd
                )
            except OSError as exc:
                raise ProviderToolError("provider worktree path changed") from exc
            try:
                opened = os.fstat(descriptor)
                if (opened.st_dev, opened.st_ino) != (
                    metadata.st_dev,
                    metadata.st_ino,
                ):
                    raise ProviderToolError("provider worktree path changed")
                with os.fdopen(descriptor, "rb") as source:
                    descriptor = -1
                    payload = source.read(_MAX_GIT_BLOB_BYTES + 1)
            finally:
                if descriptor >= 0:
                    os.close(descriptor)
            if len(payload) > _MAX_GIT_BLOB_BYTES:
                raise ProviderToolError("provider Git blob exceeds its limit")
            mode = "100755" if metadata.st_mode & 0o111 else "100644"
            return mode, payload
        finally:
            os.close(parent_fd)

    def _git_object_format(self, repository_fd: int, git_fd: int) -> str:
        try:
            value = self._run_git(
                repository_fd, git_fd, "rev-parse", "--show-object-format"
            ).decode("ascii").strip()
        except UnicodeDecodeError as exc:
            raise ProviderToolError("provider Git object format is malformed") from exc
        if value not in {"sha1", "sha256"}:
            raise ProviderToolError("provider Git object format is unsupported")
        return value

    @staticmethod
    def _blob_object_id(payload: bytes, algorithm: str) -> str:
        digest = hashlib.new(algorithm)
        digest.update(f"blob {len(payload)}\0".encode("ascii"))
        digest.update(payload)
        return digest.hexdigest()

    def _git_status(
        self,
        repository_fd: int,
        git_fd: int,
        head: Mapping[str, _GitEntry],
        index: Mapping[str, _GitEntry],
        unmerged: set[str],
    ) -> str:
        algorithm = self._git_object_format(repository_fd, git_fd)
        lines: list[str] = []
        for path in sorted(set(head) | set(index) | unmerged):
            if path in unmerged:
                lines.append(f"UU {path}")
                continue
            before = head.get(path)
            staged = index.get(path)
            if before is None:
                staged_code = "A"
            elif staged is None:
                staged_code = "D"
            elif (before.mode, before.object_id) != (staged.mode, staged.object_id):
                staged_code = "M"
            else:
                staged_code = " "
            worktree_code = " "
            if staged is not None and staged.mode != "160000":
                observed = self._worktree_blob(repository_fd, path)
                if observed is None:
                    worktree_code = "D"
                else:
                    mode, payload = observed
                    if (
                        mode != staged.mode
                        or self._blob_object_id(payload, algorithm)
                        != staged.object_id
                    ):
                        worktree_code = "M"
            if staged_code != " " or worktree_code != " ":
                lines.append(f"{staged_code}{worktree_code} {path}")
        untracked = self._run_git(
            repository_fd,
            git_fd,
            "ls-files",
            "--others",
            "--exclude-standard",
            "-z",
        )
        for raw_path in sorted(item for item in untracked.split(b"\x00") if item):
            lines.append(f"?? {self._safe_git_path(raw_path)}")
        return "\n".join(lines) + ("\n" if lines else "")

    def _git_blob(
        self, repository_fd: int, git_fd: int, object_id: str
    ) -> bytes:
        payload = self._run_git(repository_fd, git_fd, "cat-file", "blob", object_id)
        if len(payload) > _MAX_FILE_BYTES:
            raise ProviderToolError("provider Git diff blob exceeds its limit")
        return payload

    @staticmethod
    def _render_diff(
        path: str,
        before: tuple[str, bytes] | None,
        after: tuple[str, bytes] | None,
    ) -> str:
        if before == after:
            return ""
        before_mode = before[0] if before else None
        after_mode = after[0] if after else None
        prefix = [f"diff --herdr a/{path} b/{path}"]
        if before_mode is None:
            prefix.append(f"new file mode {after_mode}")
        elif after_mode is None:
            prefix.append(f"deleted file mode {before_mode}")
        elif before_mode != after_mode:
            prefix.extend(
                (f"old mode {before_mode}", f"new mode {after_mode}")
            )
        before_payload = before[1] if before else b""
        after_payload = after[1] if after else b""
        try:
            before_text = before_payload.decode("utf-8")
            after_text = after_payload.decode("utf-8")
        except UnicodeDecodeError:
            prefix.append(f"Binary files a/{path} and b/{path} differ")
            return "\n".join(prefix) + "\n"
        fromfile = f"a/{path}" if before is not None else "/dev/null"
        tofile = f"b/{path}" if after is not None else "/dev/null"
        body = difflib.unified_diff(
            before_text.splitlines(),
            after_text.splitlines(),
            fromfile=fromfile,
            tofile=tofile,
            lineterm="",
        )
        return "\n".join(prefix + list(body)) + "\n"

    def _git_cached_diff(
        self,
        repository_fd: int,
        git_fd: int,
        head: Mapping[str, _GitEntry],
        index: Mapping[str, _GitEntry],
    ) -> str:
        chunks: list[str] = []
        for path in sorted(set(head) | set(index)):
            before_entry = head.get(path)
            after_entry = index.get(path)
            if before_entry == after_entry:
                continue
            if (before_entry and before_entry.mode == "160000") or (
                after_entry and after_entry.mode == "160000"
            ):
                raise ProviderToolError("provider Git submodule diff is unsupported")
            before = (
                (
                    before_entry.mode,
                    self._git_blob(repository_fd, git_fd, before_entry.object_id),
                )
                if before_entry
                else None
            )
            after = (
                (
                    after_entry.mode,
                    self._git_blob(repository_fd, git_fd, after_entry.object_id),
                )
                if after_entry
                else None
            )
            chunks.append(self._render_diff(path, before, after))
        return "".join(chunks)

    def _git_worktree_diff(
        self,
        repository_fd: int,
        git_fd: int,
        index: Mapping[str, _GitEntry],
    ) -> str:
        chunks: list[str] = []
        algorithm = self._git_object_format(repository_fd, git_fd)
        for path, entry in sorted(index.items()):
            if entry.mode == "160000":
                continue
            observed = self._worktree_blob(repository_fd, path)
            if observed is not None and (
                observed[0] == entry.mode
                and self._blob_object_id(observed[1], algorithm) == entry.object_id
            ):
                continue
            before = (
                entry.mode,
                self._git_blob(repository_fd, git_fd, entry.object_id),
            )
            chunks.append(self._render_diff(path, before, observed))
        return "".join(chunks)

    @staticmethod
    def _bounded(value: str) -> str:
        encoded = value.encode("utf-8")
        if len(encoded) > _MAX_OUTPUT_BYTES:
            raise ProviderToolError("provider tool output exceeds its limit")
        return value


class ProviderToolServer:
    def __init__(self, policy: ProviderToolPolicy) -> None:
        self.policy = policy

    def handle(self, request: object) -> dict[str, object] | None:
        if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
            return self._error(None, -32600, "invalid request")
        identifier = request.get("id")
        method = request.get("method")
        if not isinstance(method, str):
            return self._error(identifier, -32600, "invalid request")
        if identifier is None:
            return None
        if method == "initialize":
            return self._result(
                identifier,
                {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {
                        "name": "herdr-flow",
                        "version": PROVIDER_TOOL_SERVER_VERSION,
                    },
                },
            )
        if method == "ping":
            return self._result(identifier, {})
        if method == "tools/list":
            return self._result(
                identifier, {"tools": list(self.policy.tool_definitions())}
            )
        if method == "tools/call":
            parameters = request.get("params")
            if not isinstance(parameters, dict):
                return self._tool_error(identifier, "provider tool call is malformed")
            try:
                output = self.policy.call(
                    parameters.get("name"), parameters.get("arguments", {})
                )
            except ProviderToolError as exc:
                return self._tool_error(identifier, str(exc))
            return self._result(
                identifier,
                {"content": [{"type": "text", "text": output}], "isError": False},
            )
        return self._error(identifier, -32601, "method not found")

    @staticmethod
    def _result(identifier: object, value: object) -> dict[str, object]:
        return {"jsonrpc": "2.0", "id": identifier, "result": value}

    @classmethod
    def _tool_error(cls, identifier: object, message: str) -> dict[str, object]:
        return cls._result(
            identifier,
            {"content": [{"type": "text", "text": message}], "isError": True},
        )

    @staticmethod
    def _error(
        identifier: object, code: int, message: str
    ) -> dict[str, object]:
        return {
            "jsonrpc": "2.0",
            "id": identifier,
            "error": {"code": code, "message": message},
        }


def main() -> int:
    try:
        server = ProviderToolServer(ProviderToolPolicy.from_environment())
    except ProviderToolError:
        return 2
    for raw_line in sys.stdin.buffer:
        if len(raw_line) > _MAX_FILE_BYTES:
            return 2
        try:
            request = json.loads(raw_line)
        except (UnicodeDecodeError, json.JSONDecodeError):
            response = ProviderToolServer._error(None, -32700, "parse error")
        else:
            response = server.handle(request)
        if response is not None:
            sys.stdout.buffer.write(
                json.dumps(
                    response, sort_keys=True, separators=(",", ":")
                ).encode("utf-8")
                + b"\n"
            )
            sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
