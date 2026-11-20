from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from types import MappingProxyType
from typing import Any, Mapping

from .herdr_connection import (
    HerdrConnection,
    HerdrConnectionError,
    HerdrProtocolError,
    HerdrRpcError,
    HerdrWelcome,
)

_TERMINAL_NAME = re.compile(r"[a-z0-9][a-z0-9._-]{0,31}\Z")


class HerdrAdapterError(RuntimeError):
    def __init__(
        self, reason_code: str, message: str, *, facts: Mapping[str, Any] | None = None
    ) -> None:
        super().__init__(message)
        self.reason_code = reason_code
        self.facts = dict(facts or {})


@dataclass(frozen=True, slots=True)
class TemplateInfo:
    name: str
    description: str
    command: str


@dataclass(frozen=True, slots=True)
class FirstMessageFacts:
    sent: bool
    started: bool | None
    turn: int | None
    reason: str | None


@dataclass(frozen=True, slots=True)
class StatusFacts:
    state: str
    kind: str | None
    message: str | None
    progress: int | None
    app: str | None
    title: str | None
    raw: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class TerminalFacts:
    address: str
    name: str | None
    template: str | None
    parent: str | None
    labels: Mapping[str, str]
    state: str
    status: str | None
    status_facts: StatusFacts | None
    turn: int
    reported: bool
    exit_code: int | None
    reason: str | None
    raw: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class TemplateLaunch:
    terminal: TerminalFacts
    first_message: FirstMessageFacts


@dataclass(frozen=True, slots=True)
class VersionedDocument:
    value: Any
    version: int


@dataclass(frozen=True, slots=True)
class TerminalListing:
    terminals: tuple[TerminalFacts, ...]
    hidden_finished: int
    machines: tuple[Mapping[str, Any], ...]


@dataclass(frozen=True, slots=True)
class TerminalRead:
    text: str
    complete: bool
    how: str
    why: str | None


@dataclass(frozen=True, slots=True)
class TerminalWait:
    terminal: str
    ended: bool
    reason: str
    turn: int
    children: tuple["TerminalWait", ...]
    status: str | None
    exit_code: int | None
    signal: int | None
    sender: str | None


@dataclass(frozen=True, slots=True)
class TerminalSend:
    turn: int
    started: bool | None
    status: str | None
    wait: TerminalWait | None


@dataclass(frozen=True, slots=True)
class TerminalInterrupt:
    outcome: str
    key: str


@dataclass(frozen=True, slots=True)
class EventSnapshot:
    seq: int
    terminals: tuple[TerminalFacts, ...]


@dataclass(frozen=True, slots=True)
class ObserverUpdate:
    kind: str
    seq: int
    event_type: str | None = None
    data: Mapping[str, Any] | None = None
    terminals: tuple[TerminalFacts, ...] = ()
    replace_snapshot: bool = False


class HerdrEventObserver:
    def __init__(self, connection: HerdrConnection, snapshot: EventSnapshot) -> None:
        self._connection = connection
        self.snapshot = snapshot
        self._seq = snapshot.seq

    def next_update(self) -> ObserverUpdate:
        while True:
            try:
                notification = self._connection.read_notification()
            except HerdrProtocolError as error:
                raise HerdrAdapterError("protocol_invalid", str(error)) from error
            except HerdrConnectionError as error:
                raise HerdrAdapterError(
                    "observer_disconnected",
                    str(error),
                    facts={"last_seq": self._seq},
                ) from error
            params = notification.params
            seq = _notification_seq(params, notification.method)
            if notification.method == "heartbeat":
                if seq < self._seq:
                    continue
                if seq > self._seq:
                    self._raise_missed(seq)
                return ObserverUpdate(kind="heartbeat", seq=seq)
            if notification.method == "event":
                if seq <= self._seq:
                    continue
                if seq != self._seq + 1:
                    self._raise_missed(seq)
                event_type = params.get("type")
                data = params.get("data")
                if not isinstance(event_type, str) or not isinstance(data, dict):
                    raise HerdrAdapterError(
                        "protocol_invalid", "event notification is malformed"
                    )
                self._seq = seq
                return ObserverUpdate(
                    kind="event",
                    seq=seq,
                    event_type=event_type,
                    data=MappingProxyType(dict(data)),
                )
            if notification.method == "missed":
                if seq < self._seq:
                    continue
                terminals = _parse_snapshot_terminals(params, "missed")
                self._seq = seq
                self.snapshot = EventSnapshot(seq=seq, terminals=terminals)
                return ObserverUpdate(
                    kind="missed",
                    seq=seq,
                    terminals=terminals,
                    replace_snapshot=True,
                )
            raise HerdrAdapterError(
                "protocol_invalid",
                f"unknown observer notification: {notification.method}",
            )

    def cancel(self) -> None:
        self._connection.close()

    def _raise_missed(self, observed_seq: int) -> None:
        raise HerdrAdapterError(
            "observer_missed_events",
            "event observer sequence has a gap",
            facts={"last_seq": self._seq, "observed_seq": observed_seq},
        )


class HerdrAdapter:
    def __init__(self, connection: HerdrConnection, welcome: HerdrWelcome) -> None:
        self._connection = connection
        self.welcome = welcome

    @classmethod
    def open(cls, connection: HerdrConnection) -> "HerdrAdapter":
        return cls(connection, connection.handshake())

    def require_template(self, name: str) -> TemplateInfo:
        _validate_identifier(name, "template")
        self._require_method("templates.list")
        result = self._connection.call("templates.list", {})
        templates = result.get("templates")
        if not isinstance(templates, list):
            raise HerdrAdapterError(
                "protocol_invalid", "templates.list result is malformed"
            )
        for value in templates:
            template = _parse_template(value)
            if template.name == name:
                return template
        raise HerdrAdapterError(
            "template_not_found", f"Herdr template does not exist: {name}"
        )

    def run_program(
        self,
        *,
        argv: tuple[str, ...],
        cwd: Path,
        name: str,
        parent: str | None,
        labels: Mapping[str, str],
        environment: Mapping[str, str] | None = None,
    ) -> TerminalFacts:
        """Start a raw program without creating or sending a template task."""

        if (
            not isinstance(argv, tuple)
            or not argv
            or not all(
                isinstance(value, str)
                and value
                and "\x00" not in value
                and "\n" not in value
                for value in argv
            )
        ):
            raise HerdrAdapterError(
                "protocol_invalid", "program argv must contain safe non-empty strings"
            )
        _validate_identifier(name, "terminal name")
        _validate_labels(labels)
        _validate_environment(environment)
        if parent is not None:
            _validate_terminal_ref(parent)
        if not cwd.is_absolute():
            raise HerdrAdapterError(
                "invalid_identifier", "terminal working directory must be absolute"
            )
        self._require_method("terminal.run")
        params: dict[str, Any] = {
            "argv": list(argv),
            "cwd": str(cwd),
            "labels": dict(labels),
            "name": name,
            "wait": False,
        }
        if parent is not None:
            params["parent"] = parent
        if environment is not None:
            params["env"] = dict(environment)
        try:
            return _parse_terminal(self._connection.call("terminal.run", params))
        except HerdrRpcError as error:
            if error.kind in {"unavailable", "spawn_failed", "machine_unknown"}:
                raise HerdrAdapterError(
                    "launch_unavailable", error.message, facts=error.data
                ) from error
            raise

    def run_template(
        self,
        *,
        template: str,
        task: str,
        cwd: Path,
        name: str,
        parent: str | None,
        labels: Mapping[str, str],
        environment: Mapping[str, str] | None = None,
    ) -> TemplateLaunch:
        _validate_identifier(template, "template")
        _validate_identifier(name, "terminal name")
        _validate_labels(labels)
        _validate_environment(environment)
        if not isinstance(task, str):
            raise HerdrAdapterError(
                "protocol_invalid", "template task must be a string"
            )
        if parent is not None:
            _validate_terminal_ref(parent)
        if not cwd.is_absolute():
            raise HerdrAdapterError(
                "invalid_identifier", "terminal working directory must be absolute"
            )
        self._require_method("terminal.run")
        params: dict[str, Any] = {
            "argv": [template, task],
            "cwd": str(cwd),
            "labels": dict(labels),
            "name": name,
            "wait": False,
        }
        if parent is not None:
            params["parent"] = parent
        if environment is not None:
            params["env"] = dict(environment)
        try:
            result = self._connection.call("terminal.run", params)
        except HerdrRpcError as error:
            if error.kind in {"unavailable", "spawn_failed", "machine_unknown"}:
                raise HerdrAdapterError(
                    "launch_unavailable", error.message, facts=error.data
                ) from error
            if error.kind in {"not_found", "invalid_template"}:
                raise HerdrAdapterError(
                    "template_not_found", error.message, facts=error.data
                ) from error
            raise
        terminal = _parse_terminal(result)
        try:
            first_message = _parse_first_message(result.get("first_message"))
        except HerdrAdapterError as error:
            facts = {
                "address": terminal.address,
                "name": terminal.name,
                "template": terminal.template,
                "parent": terminal.parent,
                "labels": dict(terminal.labels),
                "first_message": result.get("first_message"),
            }
            facts.update(error.facts)
            raise HerdrAdapterError(
                error.reason_code, str(error), facts=facts
            ) from error
        if not first_message.sent:
            raise HerdrAdapterError(
                "first_message_not_sent",
                first_message.reason or "template first message was not sent",
                facts={
                    "address": terminal.address,
                    "name": terminal.name,
                    "template": terminal.template,
                    "parent": terminal.parent,
                    "labels": dict(terminal.labels),
                    "first_message": {
                        "sent": first_message.sent,
                        "started": first_message.started,
                        "turn": first_message.turn,
                        "reason": first_message.reason,
                    },
                },
            )
        if first_message.started is False:
            raise HerdrAdapterError(
                "first_message_not_started",
                first_message.reason or "template first message was not started",
                facts={
                    "address": terminal.address,
                    "name": terminal.name,
                    "template": terminal.template,
                    "parent": terminal.parent,
                    "labels": dict(terminal.labels),
                    "first_message": {
                        "sent": first_message.sent,
                        "started": first_message.started,
                        "turn": first_message.turn,
                        "reason": first_message.reason,
                    },
                },
            )
        return TemplateLaunch(terminal=terminal, first_message=first_message)

    def get_document(self, name: str) -> VersionedDocument:
        _validate_identifier(name, "document")
        self._require_method("doc.get")
        result = self._connection.call("doc.get", {"name": name})
        if "value" not in result:
            raise HerdrAdapterError(
                "protocol_invalid", "doc.get result is missing value"
            )
        return VersionedDocument(
            value=result["value"],
            version=_parse_version(result, "doc.get"),
        )

    def compare_and_swap_document(
        self, name: str, *, expected_version: int, value: Any
    ) -> int:
        _validate_identifier(name, "document")
        if type(expected_version) is not int or expected_version < 0:
            raise HerdrAdapterError(
                "protocol_invalid", "expected document version must be non-negative"
            )
        self._require_method("doc.set")
        try:
            result = self._connection.call(
                "doc.set",
                {"name": name, "value": value, "version": expected_version},
            )
        except HerdrRpcError as error:
            if error.kind == "conflict":
                raise HerdrAdapterError(
                    "document_conflict", error.message, facts=error.data
                ) from error
            raise
        return _parse_version(result, "doc.set")

    def get_terminal(
        self, terminal: str, *, caller: str | None = None
    ) -> TerminalFacts:
        _validate_terminal_ref(terminal)
        self._require_method("terminal.get")
        params = _terminal_params(terminal, caller=caller)
        return _parse_terminal(self._terminal_call("terminal.get", params))

    def list_terminals(
        self,
        *,
        labels: Mapping[str, str],
        include_finished: bool = False,
    ) -> TerminalListing:
        _validate_labels(labels)
        self._require_method("terminal.list")
        result = self._connection.call(
            "terminal.list", {"all": include_finished, "labels": dict(labels)}
        )
        terminals = result.get("terminals")
        hidden_finished = result.get("hidden_finished")
        machines = result.get("machines")
        if (
            not isinstance(terminals, list)
            or type(hidden_finished) is not int
            or hidden_finished < 0
            or not isinstance(machines, list)
            or not all(isinstance(machine, dict) for machine in machines)
        ):
            raise HerdrAdapterError(
                "protocol_invalid", "terminal.list result is malformed"
            )
        return TerminalListing(
            terminals=tuple(_parse_terminal(item) for item in terminals),
            hidden_finished=hidden_finished,
            machines=tuple(MappingProxyType(dict(machine)) for machine in machines),
        )

    def resolve_terminal(self, labels: Mapping[str, str]) -> TerminalFacts:
        listing = self.list_terminals(labels=labels, include_finished=True)
        if not listing.terminals:
            raise HerdrAdapterError(
                "terminal_lost",
                "no terminal matches the durable binding labels",
                facts={"labels": dict(labels)},
            )
        if len(listing.terminals) != 1:
            raise HerdrAdapterError(
                "ambiguous_terminal_binding",
                "multiple terminals match the durable binding labels",
                facts={
                    "labels": dict(labels),
                    "addresses": [item.address for item in listing.terminals],
                },
            )
        return listing.terminals[0]

    def read_terminal(
        self, terminal: str, *, lines: int = 0, caller: str | None = None
    ) -> TerminalRead:
        _validate_terminal_ref(terminal)
        if type(lines) is not int or lines < 0:
            raise HerdrAdapterError(
                "protocol_invalid", "terminal history lines must be non-negative"
            )
        self._require_method("terminal.read")
        params: dict[str, Any] = {"lines": lines, "terminal": terminal}
        if caller is not None:
            _validate_terminal_ref(caller)
            params["caller"] = caller
        result = self._terminal_call("terminal.read", params)
        try:
            text = _string(result, "text")
            complete = result["complete"]
            how = _string(result, "how")
            why = _optional_string(result, "why")
            if type(complete) is not bool:
                raise TypeError("complete must be a boolean")
        except (KeyError, TypeError) as error:
            raise HerdrAdapterError("protocol_invalid", str(error)) from error
        return TerminalRead(text=text, complete=complete, how=how, why=why)

    def send_terminal(
        self,
        terminal: str,
        text: str,
        *,
        caller: str | None = None,
        force: bool = False,
        expected_status: str | None = None,
        wait: bool = False,
        timeout: float | None = None,
    ) -> TerminalSend:
        _validate_terminal_ref(terminal)
        if not isinstance(text, str):
            raise HerdrAdapterError(
                "protocol_invalid", "terminal text must be a string"
            )
        if type(force) is not bool or type(wait) is not bool:
            raise HerdrAdapterError(
                "protocol_invalid", "terminal send flags must be booleans"
            )
        if expected_status not in {None, "idle", "working"}:
            raise HerdrAdapterError(
                "protocol_invalid", "expected status must be idle or working"
            )
        self._require_method("terminal.send")
        params: dict[str, Any] = {
            "force": force,
            "terminal": terminal,
            "text": text,
            "wait": wait,
        }
        if caller is not None:
            _validate_terminal_ref(caller)
            params["caller"] = caller
        if expected_status is not None:
            params["if"] = expected_status
        if timeout is not None:
            _validate_timeout(timeout)
            params["timeout"] = timeout
        return _parse_send(self._terminal_call("terminal.send", params))

    def wait_terminal(
        self,
        terminal: str,
        *,
        caller: str | None = None,
        children: str | None = None,
        output: str | None = None,
        timeout: float | None = None,
    ) -> TerminalWait:
        _validate_terminal_ref(terminal)
        if children not in {None, "any", "all"}:
            raise HerdrAdapterError(
                "protocol_invalid", "children wait mode must be any or all"
            )
        if output is not None and not isinstance(output, str):
            raise HerdrAdapterError("protocol_invalid", "wait output must be a string")
        self._require_method("terminal.wait")
        params: dict[str, Any] = {"terminal": terminal}
        if caller is not None:
            _validate_terminal_ref(caller)
            params["caller"] = caller
        if children is not None:
            params["children"] = children
        if output is not None:
            params["output"] = output
        if timeout is not None:
            _validate_timeout(timeout)
            params["timeout"] = timeout
        return _parse_wait(self._terminal_call("terminal.wait", params))

    def interrupt_terminal(
        self, terminal: str, *, timeout: float = 10.0
    ) -> TerminalInterrupt:
        _validate_terminal_ref(terminal)
        _validate_timeout(timeout)
        self._require_method("terminal.interrupt")
        result = self._terminal_call(
            "terminal.interrupt", {"terminal": terminal, "timeout": timeout}
        )
        try:
            return TerminalInterrupt(
                outcome=_string(result, "outcome"), key=_string(result, "key")
            )
        except (KeyError, TypeError) as error:
            raise HerdrAdapterError("protocol_invalid", str(error)) from error

    def label_terminal(self, terminal: str, labels: Mapping[str, str]) -> TerminalFacts:
        _validate_terminal_ref(terminal)
        _validate_labels(labels)
        self._require_method("terminal.label")
        return _parse_terminal(
            self._terminal_call(
                "terminal.label", {"labels": dict(labels), "terminal": terminal}
            )
        )

    def kill_terminal(
        self, terminal: str, *, caller: str | None = None
    ) -> TerminalFacts:
        _validate_terminal_ref(terminal)
        self._require_method("terminal.kill")
        return _parse_terminal(
            self._terminal_call(
                "terminal.kill", _terminal_params(terminal, caller=caller)
            )
        )

    def subscribe_events(
        self,
        *,
        labels: Mapping[str, str],
        terminal: str | None = None,
        children_of: str | None = None,
    ) -> HerdrEventObserver:
        _validate_labels(labels)
        params: dict[str, Any] = {"labels": dict(labels)}
        if terminal is not None:
            _validate_terminal_ref(terminal)
            params["terminal"] = terminal
        if children_of is not None:
            _validate_terminal_ref(children_of)
            params["children_of"] = children_of
        self._require_method("events.subscribe")
        result = self._connection.call("events.subscribe", params)
        channel = result.get("channel")
        if channel is not None:
            raise HerdrAdapterError(
                "protocol_invalid", "plain event subscription returned a channel"
            )
        seq = _notification_seq(result, "events.subscribe")
        snapshot = EventSnapshot(
            seq=seq,
            terminals=_parse_snapshot_terminals(result, "events.subscribe"),
        )
        return HerdrEventObserver(self._connection, snapshot)

    def _require_method(self, method: str) -> None:
        if method not in self.welcome.methods:
            raise HerdrAdapterError(
                "protocol_incompatible", f"Herdr Core does not expose {method}"
            )

    def _terminal_call(
        self, method: str, params: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            return self._connection.call(method, params)
        except HerdrRpcError as error:
            if error.kind in {"not_found", "finished"}:
                reason_code = "terminal_lost"
            elif error.kind in {"blocked", "status_mismatch"}:
                reason_code = "blocked"
            elif error.kind == "cancelled":
                reason_code = "operation_cancelled"
            else:
                raise
            raise HerdrAdapterError(
                reason_code, error.message, facts=error.data
            ) from error


def _validate_identifier(value: str, label: str) -> None:
    if not isinstance(value, str) or _TERMINAL_NAME.fullmatch(value) is None:
        raise HerdrAdapterError(
            "invalid_identifier", f"{label} must be 1-32 safe lowercase characters"
        )


def _validate_terminal_ref(value: str) -> None:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise HerdrAdapterError(
            "invalid_identifier", "terminal reference must be a non-empty string"
        )


def _validate_labels(labels: Mapping[str, str]) -> None:
    if not isinstance(labels, Mapping) or not all(
        isinstance(key, str) and key and isinstance(value, str)
        for key, value in labels.items()
    ):
        raise HerdrAdapterError(
            "invalid_identifier", "terminal labels must be non-empty string keys"
        )


def _validate_timeout(value: float) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        raise HerdrAdapterError(
            "protocol_invalid", "terminal timeout must be non-negative"
        )


def _validate_environment(environment: Mapping[str, str] | None) -> None:
    if environment is not None and (
        not isinstance(environment, Mapping)
        or not all(
            isinstance(key, str)
            and key
            and "\x00" not in key
            and "\n" not in key
            and isinstance(value, str)
            and "\x00" not in value
            for key, value in environment.items()
        )
    ):
        raise HerdrAdapterError(
            "invalid_identifier", "terminal environment must use safe strings"
        )


def _terminal_params(terminal: str, *, caller: str | None) -> dict[str, Any]:
    params: dict[str, Any] = {"terminal": terminal}
    if caller is not None:
        _validate_terminal_ref(caller)
        params["caller"] = caller
    return params


def _parse_template(value: object) -> TemplateInfo:
    if not isinstance(value, dict):
        raise HerdrAdapterError("protocol_invalid", "template must be an object")
    try:
        name = _string(value, "name")
        description = _string(value, "description")
        command = _string(value, "command")
    except (KeyError, TypeError) as error:
        raise HerdrAdapterError("protocol_invalid", str(error)) from error
    error_value = value.get("error")
    if error_value is not None:
        if not isinstance(error_value, str):
            raise HerdrAdapterError("protocol_invalid", "template error is invalid")
        raise HerdrAdapterError(
            "template_not_found", f"template {name} is invalid: {error_value}"
        )
    return TemplateInfo(name=name, description=description, command=command)


def _parse_version(value: Mapping[str, Any], method: str) -> int:
    version = value.get("version")
    if type(version) is not int or version < 0:
        raise HerdrAdapterError(
            "protocol_invalid", f"{method} version must be a non-negative integer"
        )
    return version


def _parse_send(value: Mapping[str, Any]) -> TerminalSend:
    try:
        turn = value["turn"]
        started = value.get("started")
        status = _optional_string(value, "status")
        wait_value = value.get("wait")
        if type(turn) is not int or turn < 0:
            raise TypeError("send turn must be a non-negative integer")
        if started is not None and type(started) is not bool:
            raise TypeError("send started must be a boolean or null")
        if wait_value is not None and not isinstance(wait_value, dict):
            raise TypeError("send wait must be an object or null")
    except (KeyError, TypeError) as error:
        raise HerdrAdapterError("protocol_invalid", str(error)) from error
    return TerminalSend(
        turn=turn,
        started=started,
        status=status,
        wait=None if wait_value is None else _parse_wait(wait_value),
    )


def _parse_wait(value: Mapping[str, Any]) -> TerminalWait:
    try:
        terminal = _string(value, "terminal")
        ended = value["ended"]
        reason = _string(value, "reason")
        turn = value["turn"]
        children_value = value["children"]
        if type(ended) is not bool:
            raise TypeError("wait ended must be a boolean")
        if type(turn) is not int or turn < 0:
            raise TypeError("wait turn must be a non-negative integer")
        if not isinstance(children_value, list) or not all(
            isinstance(child, dict) for child in children_value
        ):
            raise TypeError("wait children must be an object array")
        return TerminalWait(
            terminal=terminal,
            ended=ended,
            reason=reason,
            turn=turn,
            children=tuple(_parse_wait(child) for child in children_value),
            status=_optional_string(value, "status"),
            exit_code=_optional_int(value, "exit_code"),
            signal=_optional_int(value, "signal"),
            sender=_optional_string(value, "from"),
        )
    except (KeyError, TypeError) as error:
        raise HerdrAdapterError("protocol_invalid", str(error)) from error


def _notification_seq(value: Mapping[str, Any], source: str) -> int:
    seq = value.get("seq")
    if type(seq) is not int or seq < 0:
        raise HerdrAdapterError(
            "protocol_invalid", f"{source} sequence must be a non-negative integer"
        )
    return seq


def _parse_snapshot_terminals(
    value: Mapping[str, Any], source: str
) -> tuple[TerminalFacts, ...]:
    terminals = value.get("terminals")
    if not isinstance(terminals, list) or not all(
        isinstance(terminal, dict) for terminal in terminals
    ):
        raise HerdrAdapterError(
            "protocol_invalid", f"{source} terminals must be an object array"
        )
    return tuple(_parse_terminal(terminal) for terminal in terminals)


def _parse_first_message(value: object) -> FirstMessageFacts:
    if not isinstance(value, dict) or type(value.get("sent")) is not bool:
        raise HerdrAdapterError(
            "first_message_not_sent", "template launch has no delivery fact"
        )
    started = value.get("started")
    turn = value.get("turn")
    reason = value.get("reason")
    if started is not None and type(started) is not bool:
        raise HerdrAdapterError("protocol_invalid", "first-message started is invalid")
    if turn is not None and (type(turn) is not int or turn < 0):
        raise HerdrAdapterError("protocol_invalid", "first-message turn is invalid")
    if reason is not None and not isinstance(reason, str):
        raise HerdrAdapterError("protocol_invalid", "first-message reason is invalid")
    return FirstMessageFacts(
        sent=value["sent"], started=started, turn=turn, reason=reason
    )


def _parse_terminal(value: Mapping[str, Any]) -> TerminalFacts:
    try:
        address = _string(value, "address")
        labels_value = value["labels"]
        state = _string(value, "state")
        turn = value.get("turn", 0)
        if not isinstance(labels_value, dict) or not all(
            isinstance(key, str) and isinstance(item, str)
            for key, item in labels_value.items()
        ):
            raise TypeError("terminal labels must be strings")
        if type(turn) is not int or turn < 0:
            raise TypeError("terminal turn must be a non-negative integer")
        status_value = value.get("status")
        reported = value.get("reported", False)
        if type(reported) is not bool:
            raise TypeError("terminal reported must be a boolean")
        status: str | None = None
        status_facts: StatusFacts | None = None
        if status_value is not None:
            if not isinstance(status_value, dict):
                raise TypeError("terminal status must be an object")
            status_facts = _parse_status(status_value)
            status = status_facts.state
        return TerminalFacts(
            address=address,
            name=_optional_string(value, "name"),
            template=_optional_string(value, "template"),
            parent=_optional_string(value, "parent"),
            labels=MappingProxyType(dict(labels_value)),
            state=state,
            status=status,
            status_facts=status_facts,
            turn=turn,
            reported=reported,
            exit_code=_optional_int(value, "exit_code"),
            reason=_optional_string(value, "reason"),
            raw=MappingProxyType(dict(value)),
        )
    except (KeyError, TypeError) as error:
        raise HerdrAdapterError("protocol_invalid", str(error)) from error


def _parse_status(value: Mapping[str, Any]) -> StatusFacts:
    state = _string(value, "state")
    kind = _optional_string(value, "kind")
    message = _optional_string(value, "msg")
    app = _optional_string(value, "app")
    title = _optional_string(value, "title")
    progress = value.get("progress")
    if progress is not None and (
        type(progress) is not int or progress < 0 or progress > 255
    ):
        raise TypeError("status progress must be an integer from 0 through 255")
    return StatusFacts(
        state=state,
        kind=kind,
        message=message,
        progress=progress,
        app=app,
        title=title,
        raw=MappingProxyType(dict(value)),
    )


def _string(value: Mapping[str, Any], key: str) -> str:
    item = value[key]
    if not isinstance(item, str):
        raise TypeError(f"{key} must be a string")
    return item


def _optional_string(value: Mapping[str, Any], key: str) -> str | None:
    item = value.get(key)
    if item is not None and not isinstance(item, str):
        raise TypeError(f"{key} must be a string or null")
    return item


def _optional_int(value: Mapping[str, Any], key: str) -> int | None:
    item = value.get(key)
    if item is not None and type(item) is not int:
        raise TypeError(f"{key} must be an integer or null")
    return item
