"""Transport-independent Loewe Control Interface V4 protocol client."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass

MAX_COMMAND_BYTES = 255
MAX_RESPONSE_BYTES = 256
MAX_DIAGNOSTIC_BYTES = 256
DEFAULT_TIMEOUT = 5.0
WAKEUP_TIMEOUT = 15.0
IR_RECEIVER_DISABLE_COMMAND = "ir 0 0 0 16"
IR_RECEIVER_ENABLE_COMMAND = "ir 0 0 0 0"
MENU_IR_COMMANDS = frozenset({32, 33, 38, 63})

OpenStream = Callable[[], Awaitable[tuple[asyncio.StreamReader, asyncio.StreamWriter]]]


class ProtocolError(Exception):
    """The TV rejected a command or the stream lost synchronization."""


@dataclass(frozen=True, slots=True)
class LoeweNotification:
    """A parsed unsolicited notification from the television."""

    kind: str
    values: tuple[str, ...]
    raw: str


@dataclass(frozen=True, slots=True)
class LoeweStatus:
    """The four fields returned by the Loewe status command."""

    power_mode: str
    sub_mode: str
    pip_mode: str
    record_mode: str

    @property
    def osd_available(self) -> bool:
        """Return whether the main TV user interface is available."""
        return self.power_mode in {"tv", "radio", "audio"}


@dataclass(frozen=True, slots=True)
class LoeweIrKey:
    """One IR key from Appendix 1 of the Loewe specification."""

    subsystem: int
    command: int
    name: str
    system: int = 0

    @property
    def value(self) -> str:
        """Return the stable options-flow representation."""
        return f"{self.system}:{self.subsystem}:{self.command}"

@dataclass(frozen=True, slots=True)
class LoeweIrEvent:
    """A decoded IR notification received from the television."""

    system: int
    subsystem: int
    command: int
    status: int

    @property
    def is_first_command(self) -> bool:
        """Return whether this is the first telegram of a key press."""
        return bool(self.status & 0x01)


IR_KEYS = (
    *(LoeweIrKey(0, number, f"Key {number}") for number in range(10)),
    LoeweIrKey(0, 11, "MENU"),
    LoeweIrKey(0, 12, "Power on/off"),
    LoeweIrKey(0, 13, "Mute on/off"),
    LoeweIrKey(0, 16, "Cursor right"),
    LoeweIrKey(0, 17, "Cursor left"),
    LoeweIrKey(0, 20, "Volume -"),
    LoeweIrKey(0, 21, "Volume +"),
    LoeweIrKey(0, 22, "TV on"),
    LoeweIrKey(0, 23, "Program -"),
    LoeweIrKey(0, 24, "Program +"),
    LoeweIrKey(0, 25, "TV off"),
    LoeweIrKey(0, 26, "Green key"),
    LoeweIrKey(0, 27, "Red key"),
    LoeweIrKey(0, 32, "Cursor up"),
    LoeweIrKey(0, 33, "Cursor down"),
    LoeweIrKey(0, 38, "OK key"),
    LoeweIrKey(0, 40, "Blue key"),
    LoeweIrKey(0, 43, "Yellow key"),
    LoeweIrKey(0, 49, "HOME"),
    LoeweIrKey(0, 53, "Radio mode"),
    LoeweIrKey(0, 60, "TEXT"),
    LoeweIrKey(0, 63, "BACK"),
    LoeweIrKey(0, 64, "WEB / Sources"),
    LoeweIrKey(0, 78, "EPG"),
    LoeweIrKey(0, 79, "INFO"),
    LoeweIrKey(0, 88, "PIP"),
    LoeweIrKey(0, 90, "Favourite (=)"),
    LoeweIrKey(0, 91, "DR+"),
    LoeweIrKey(0, 114, "AV input"),
    LoeweIrKey(0, 117, "AVS input"),
    LoeweIrKey(0, 118, "PC IN input"),
    LoeweIrKey(0, 119, "HDMI-1 input"),
    LoeweIrKey(0, 121, "HDMI-2 input"),
    LoeweIrKey(0, 122, "HDMI-3 input"),
    LoeweIrKey(0, 123, "HDMI-4 input"),
    LoeweIrKey(6, 41, "HDR: pause"),
    LoeweIrKey(6, 50, "HDR: rewind"),
    LoeweIrKey(6, 52, "HDR: fast forward"),
    LoeweIrKey(6, 53, "HDR: play"),
    LoeweIrKey(6, 54, "HDR: stop"),
    LoeweIrKey(6, 55, "HDR: record"),
    LoeweIrKey(27, 16, "Local + key"),
    LoeweIrKey(27, 17, "Local - key"),
    LoeweIrKey(27, 32, "Local M key"),
    LoeweIrKey(27, 33, "Local R key"),
)
IR_KEYS_BY_VALUE = {key.value: key for key in IR_KEYS}


def quoted(value: str) -> str:
    """Encode a Loewe string parameter."""
    if any(ord(char) < 32 and char not in "\r\n\t" for char in value):
        raise ValueError("Text contains an unsupported control character")
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r", "\\r")
        .replace("\n", "\\n")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


def encode(command: str) -> bytes:
    """Validate and terminate one Loewe command."""
    payload = command.encode("utf-8")
    if (
        not payload
        or len(payload) > MAX_COMMAND_BYTES
        or b"\r" in payload
        or b"\n" in payload
    ):
        raise ValueError("A Loewe command must fit in one 256-byte line")
    return payload + b"\r"


def parse_notification(line: str) -> LoeweNotification | None:
    """Parse notifications needed by the integration."""
    parts = line.split()
    if len(parts) >= 3 and parts[:2] == ["dmenu", "event"]:
        return LoeweNotification(parts[2], tuple(parts[3:]), line)
    if len(parts) == 5 and parts[0].lower() == "status":
        return LoeweNotification("status", tuple(parts[1:]), line)
    if len(parts) == 5 and parts[0].lower() == "ir":
        return LoeweNotification("ir", tuple(parts[1:]), line)
    return None


def _protocol_int(value: str) -> int:
    """Decode a decimal or single-quote-prefixed hexadecimal number."""
    if value.startswith("'"):
        return int(value[1:], 16)
    return int(value)


def parse_ir(notification: LoeweNotification) -> LoeweIrEvent:
    """Decode an IR notification into integer protocol fields."""
    if notification.kind != "ir" or len(notification.values) != 4:
        raise ValueError("Not a Loewe IR notification")
    return LoeweIrEvent(*(_protocol_int(value) for value in notification.values))


def menu_ir_passthrough(event: LoeweIrEvent) -> str | None:
    """Return a simulated IR command for keys used by the current menu."""
    # The TV reports different subsystems for different active input channels.
    # Accept those events, but inject menu navigation on subsystem 0 where the
    # Appendix 1 cursor, OK, and BACK codes are defined.
    if event.system != 0 or event.command not in MENU_IR_COMMANDS:
        return None
    # Physical IR notifications can carry bit 4 to indicate that the receiver
    # is disabled. It must not be sent back as part of the simulated key event.
    status = event.status & 0x0F
    return f"ir {event.system} 0 {event.command} {status}"


def entry_event_from_ir(
    notification: LoeweNotification,
    configured_key: str,
    entry_point_id: int,
) -> LoeweNotification | None:
    """Map the configured key's first press telegram to an onEntry event."""
    key = IR_KEYS_BY_VALUE.get(configured_key)
    if key is None or entry_point_id not in (0, 1):
        return None
    try:
        event = parse_ir(notification)
    except ValueError:
        return None
    if (
        event.is_first_command
        and event.command == key.command
    ):
        return LoeweNotification(
            "onEntry", (str(entry_point_id),), notification.raw
        )
    return None


def event_parameters(notification: LoeweNotification) -> dict[str, int | str]:
    """Return typed parameters for a dynamic-menu event notification."""
    if not notification.values:
        return {}
    value = notification.values[0]
    if notification.kind == "onEntry":
        try:
            entry_point_id = int(value)
        except ValueError:
            return {}
        if entry_point_id in (0, 1):
            return {"entry_point_id": entry_point_id}
    elif notification.kind == "onSelect":
        try:
            selected_index = int(value)
        except ValueError:
            return {}
        if selected_index >= 0:
            return {"selected_index": selected_index}
    elif notification.kind == "onKey":
        return {"key": value}
    return {}


def parse_status(notification: LoeweNotification) -> LoeweStatus:
    """Convert a status notification into a typed value."""
    if notification.kind != "status" or len(notification.values) != 4:
        raise ValueError("Not a Loewe status notification")
    return LoeweStatus(*notification.values)


def list_menu(
    title: str,
    items: Sequence[Sequence[str]],
    *,
    selected: int = 0,
    ok_label: str = "Select",
) -> tuple[str, ...]:
    """Build a selectable list menu with exactly three columns."""
    raw_rows = tuple(items)
    if not 1 <= len(raw_rows) <= 10:
        raise ValueError("A list menu requires 1-10 items")
    if any(
        isinstance(row, str)
        or len(row) != 3
        or any(not isinstance(value, str) for value in row)
        for row in raw_rows
    ):
        raise ValueError("All menu rows must contain exactly three text columns")
    rows = tuple(tuple(row) for row in raw_rows)
    if not 0 <= selected < len(rows):
        raise ValueError("The selected menu row is out of range")

    commands = [
        f"dmenu define type list rows {len(rows)} cols 3 "
        f"items {len(rows)} selected {selected} key ok 1",
        f"dmenu content title {quoted(title)}",
    ]
    commands.extend(
        f"dmenu content item {index} " + " ".join(quoted(value) for value in row)
        for index, row in enumerate(rows)
    )
    commands.extend(
        (f"dmenu content keyinfo ok {quoted(ok_label)}", "dmenu status open")
    )
    for command in commands:
        encode(command)
    return tuple(commands)


def entity_menu_row(name: str, area_name: str, value: str) -> tuple[str, str, str]:
    """Return an entity row in the fixed OSD column order."""
    return name, area_name, value


def message_dialog(
    title: str, message: str, *, ok_label: str = "OK"
) -> tuple[str, ...]:
    """Build an interactive message dialog."""
    commands = (
        "dmenu define type message info 1 key ok 1",
        f"dmenu content info {quoted(title)} {quoted(message)}",
        f"dmenu content keyinfo ok {quoted(ok_label)}",
        "dmenu status open",
    )
    for command in commands:
        encode(command)
    return commands


def entry_point(entry_id: int, name: str | None, description: str = "") -> str:
    """Build an entry-point definition or disable command."""
    if entry_id not in (0, 1):
        raise ValueError("A Loewe entry point ID must be 0 or 1")
    command = (
        f"dmenu entry {entry_id} 0"
        if name is None
        else f"dmenu entry {entry_id} 1 {quoted(name)} {quoted(description)}"
    )
    encode(command)
    return command


def single_entry_point(
    entry_id: int,
    enabled: bool,
    name: str,
    description: str,
    managed_entry_ids: Sequence[int],
) -> tuple[str, ...]:
    """Build commands for one enabled slot and any stale managed slots."""
    managed = set(managed_entry_ids)
    managed.add(entry_id)
    if any(value not in (0, 1) for value in managed):
        raise ValueError("A Loewe entry point ID must be 0 or 1")
    commands = [
        entry_point(value, None)
        for value in sorted(managed)
        if not enabled or value != entry_id
    ]
    if enabled:
        commands.append(entry_point(entry_id, name, description))
    return tuple(commands)


class LoeweConnection:
    """Maintain a Loewe session over any asynchronous byte stream."""

    def __init__(
        self,
        open_stream: OpenStream,
        on_notification: Callable[[LoeweNotification], None],
        on_connection: Callable[[bool], None] | None = None,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        reconnect_min: float = 1.0,
        reconnect_max: float = 30.0,
        ir_notifications: bool = False,
    ) -> None:
        self._open_stream = open_stream
        self._on_notification = on_notification
        self._on_connection = on_connection or (lambda _connected: None)
        self._timeout = timeout
        self._reconnect_min = reconnect_min
        self._reconnect_max = reconnect_max
        self._ir_notifications = ir_notifications
        self._command_lock = asyncio.Lock()
        self._runner: asyncio.Task[None] | None = None
        self._reader_task: asyncio.Task[None] | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._reply: asyncio.Future[list[str]] | None = None
        self._command: bytes | None = None
        self._response_bytes = bytearray()
        self._response_byte_count = 0
        self._connected = asyncio.Event()
        self._first_attempt: asyncio.Future[None] | None = None
        self._closed = False

    @property
    def connected(self) -> bool:
        """Return whether the transport is initialized."""
        return self._connected.is_set()

    async def start(self) -> None:
        """Start the reconnecting session and wait for its first connection."""
        if self._closed:
            raise ProtocolError("The connection has been closed")
        if self._runner is None:
            self._first_attempt = asyncio.get_running_loop().create_future()
            self._runner = asyncio.create_task(self._run(), name="loewe-osd-session")
        # Bootstrap first synchronizes with the command prompt, then sends the
        # immediate ``status`` command and the wake-up ``notify`` command. The
        # latter may wait for the television's main controller to boot, so each
        # phase needs its own timeout allowance.
        startup_timeout = 2 * self._timeout + max(self._timeout, WAKEUP_TIMEOUT)
        async with asyncio.timeout(startup_timeout):
            if self._first_attempt is not None:
                await asyncio.shield(self._first_attempt)
            else:
                await self._connected.wait()

    async def execute(self, *commands: str) -> list[list[str]]:
        """Run a command batch without interleaving another caller's commands."""
        payloads = [encode(command) for command in commands]
        if not payloads:
            return []
        if self._runner is None:
            await self.start()
        async with asyncio.timeout(self._timeout):
            await self._connected.wait()
        async with self._command_lock:
            return [await self._exchange(payload) for payload in payloads]

    async def set_ir_notifications(self, enabled: bool) -> None:
        """Change the desired IR subscription and apply it when connected."""
        if enabled == self._ir_notifications:
            return
        self._ir_notifications = enabled
        if self.connected:
            await self.execute(f"notify {1 if enabled else 0} ir")

    async def _run(self) -> None:
        delay = self._reconnect_min
        while not self._closed:
            try:
                reader, self._writer = await self._open_stream()
                self._reader_task = asyncio.create_task(
                    self._read(reader), name="loewe-osd-reader"
                )
                async with self._command_lock:
                    # The Loewe link layer requires Return before the first
                    # command so both peers are synchronized at a fresh prompt.
                    await self._exchange(
                        b"\r", description="the initial Loewe prompt"
                    )
                    status_lines = await self._exchange(encode("status"))
                    if not any(
                        line.lower().startswith("status ") for line in status_lines
                    ):
                        raise ProtocolError(
                            "The endpoint did not return a Loewe status"
                        )
                    notification_ids = (
                        "status ir" if self._ir_notifications else "status"
                    )
                    await self._exchange(
                        encode(f"notify 1 {notification_ids}"),
                        timeout=max(self._timeout, WAKEUP_TIMEOUT),
                    )
                self._connected.set()
                self._on_connection(True)
                if self._first_attempt is not None and not self._first_attempt.done():
                    self._first_attempt.set_result(None)
                delay = self._reconnect_min
                await self._reader_task
                raise ProtocolError("The Loewe stream disconnected")
            except asyncio.CancelledError:
                raise
            except (OSError, TimeoutError, ProtocolError) as err:
                if self._first_attempt is not None and not self._first_attempt.done():
                    self._first_attempt.set_exception(err)
            finally:
                if self._connected.is_set():
                    self._connected.clear()
                    self._on_connection(False)
                await self._disconnect_stream()
            if not self._closed:
                await asyncio.sleep(delay)
                delay = min(delay * 2, self._reconnect_max)

    async def _exchange(
        self,
        payload: bytes,
        *,
        timeout: float | None = None,
        description: str | None = None,
    ) -> list[str]:
        if (
            self._reader_task is None
            or self._reader_task.done()
            or self._writer is None
        ):
            raise ProtocolError("The Loewe stream is not connected")
        reply = self._reply = asyncio.get_running_loop().create_future()
        self._command = payload
        self._response_bytes.clear()
        self._response_byte_count = 0
        try:
            # One write is required for Global Cache multi-client packet integrity.
            self._writer.write(payload)
            await self._writer.drain()
            try:
                async with asyncio.timeout(timeout or self._timeout):
                    lines = await reply
            except TimeoutError as err:
                if description is not None:
                    message = f"Timed out waiting for {description}"
                else:
                    command = payload.rstrip(b"\r").decode(
                        "ascii", errors="replace"
                    )
                    message = f"Timed out waiting for a reply to '{command}'"
                raise ProtocolError(
                    f"{message}; {self._response_diagnostic()}"
                ) from err
        finally:
            self._reply = None
            self._command = None
            self._response_bytes.clear()
            self._response_byte_count = 0
        if "?" in lines:
            raise ProtocolError("The TV rejected the command")
        return lines

    def _response_diagnostic(self) -> str:
        """Describe bounded raw input received for the pending command."""
        if self._response_byte_count == 0:
            return "no bytes were received"
        raw = bytes(self._response_bytes)
        hexadecimal = raw.hex(" ")
        printable = "".join(
            chr(byte) if 32 <= byte <= 126 else "." for byte in raw
        )
        truncated = (
            f", first {len(raw)} shown"
            if self._response_byte_count > len(raw)
            else ""
        )
        return (
            f"received {self._response_byte_count} byte(s) before timeout"
            f"{truncated}: hex=[{hexadecimal}], ascii={printable!r}"
        )

    async def _read(self, reader: asyncio.StreamReader) -> None:
        line = bytearray()
        response_lines: list[str] = []
        event_kinds: set[str] = set()
        failure = "The Loewe stream disconnected"
        try:
            while chunk := await reader.read(1024):
                for byte in chunk:
                    if self._reply is not None and not self._reply.done():
                        self._response_byte_count += 1
                        if len(self._response_bytes) < MAX_DIAGNOSTIC_BYTES:
                            self._response_bytes.append(byte)
                    if byte == ord(">") and not line:
                        expected = {
                            b"dmenu status open\r": "onOpen",
                            b"dmenu status close\r": "onClose",
                        }.get(self._command)
                        should_complete = (
                            bool(response_lines)
                            or not event_kinds
                            or expected in event_kinds
                        )
                        if (
                            should_complete
                            and self._reply is not None
                            and not self._reply.done()
                        ):
                            self._reply.set_result(response_lines.copy())
                        response_lines.clear()
                        event_kinds.clear()
                    elif byte in (10, 13):
                        # The specification says CR/LF, while the target SL420
                        # has been observed sending LF/CR. Treat either byte as
                        # a terminator so both orders and single terminators
                        # leave the buffer empty for the following prompt.
                        value = line.decode("utf-8", errors="replace")
                        line.clear()
                        if not value:
                            continue
                        notification = parse_notification(value)
                        if notification is not None:
                            self._on_notification(notification)
                            event_kinds.add(notification.kind)
                            if notification.kind == "status":
                                response_lines.append(value)
                        else:
                            response_lines.append(value)
                        if len(response_lines) > 64:
                            raise ProtocolError(
                                "Too many lines without a Loewe prompt"
                            )
                    else:
                        line.append(byte)
                        if len(line) > MAX_RESPONSE_BYTES:
                            raise ProtocolError("Overlong Loewe response line")
        except (OSError, ProtocolError) as err:
            failure = str(err)
        finally:
            if self._reply is not None and not self._reply.done():
                self._reply.set_exception(ProtocolError(failure))

    async def close(self) -> None:
        """Stop reconnecting and release the stream."""
        self._closed = True
        if self._runner is not None:
            self._runner.cancel()
            with suppress(asyncio.CancelledError):
                await self._runner
            self._runner = None
        await self._disconnect_stream()

    async def _disconnect_stream(self) -> None:
        if self._reader_task is not None:
            self._reader_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._reader_task
            self._reader_task = None
        if self._writer is not None:
            self._writer.close()
            with suppress(OSError, TimeoutError):
                async with asyncio.timeout(self._timeout):
                    await self._writer.wait_closed()
            self._writer = None
