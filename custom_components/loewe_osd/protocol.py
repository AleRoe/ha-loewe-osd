"""Loewe SL3xx/SL4xx control interface over a bidirectional byte stream."""

import asyncio
from collections.abc import Callable
from contextlib import suppress

MAX_LINE_BYTES = 256
TIMEOUT = 5


class ProtocolError(Exception):
    """The TV rejected a command or the stream lost synchronization."""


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
    """Validate the entire command before it reaches the transport."""
    payload = command.encode("utf-8")
    if len(payload) > MAX_LINE_BYTES or b"\r" in payload or b"\n" in payload:
        raise ValueError("A Loewe command must fit in one 256-byte line")
    return payload + b"\r"


def list_menu(title: str, items: list[str]) -> tuple[str, ...]:
    """Build a selectable single-column menu."""
    if not 1 <= len(items) <= 10:
        raise ValueError("A list menu requires 1–10 items")
    size = len(items)
    return (
        f"dmenu define type list rows {size} cols 1 items {size} selected 0 key ok 1",
        f"dmenu content title {quoted(title)}",
        *(f"dmenu content item {index} {quoted(item)}" for index, item in enumerate(items)),
        'dmenu content keyinfo ok "Select"',
        "dmenu status open",
    )


class LoeweConnection:
    """Serialize command batches and receive menu events while idle."""

    def __init__(
        self,
        open_stream: Callable,
        on_event: Callable[[str, str], None],
    ) -> None:
        self._open_stream = open_stream
        self._on_event = on_event
        self._lock = asyncio.Lock()
        self._task: asyncio.Task | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._reply: asyncio.Future | None = None
        self._closed = False
        self._command: bytes | None = None

    async def execute(self, *commands: str) -> None:
        """Run commands in order, waiting for the TV prompt after each."""
        payloads = [encode(command) for command in commands]
        async with self._lock:
            if self._closed:
                raise ProtocolError("The integration has been unloaded")
            try:
                if self._task is None or self._task.done():
                    await self._disconnect()
                    async with asyncio.timeout(TIMEOUT):
                        reader, self._writer = await self._open_stream()
                    self._task = asyncio.create_task(self._read(reader))
                    reply = await self._exchange(encode("version"))
                    if not any(line.startswith("version ") for line in reply):
                        raise ProtocolError("The serial endpoint did not identify as Loewe")
                for payload in payloads:
                    await self._exchange(payload)
            except (OSError, ProtocolError, asyncio.CancelledError):
                await self._disconnect()
                raise

    async def _exchange(self, payload: bytes) -> list[str]:
        if self._task.done():
            raise ProtocolError("The Loewe stream disconnected")
        reply = self._reply = asyncio.get_running_loop().create_future()
        self._command = payload
        try:
            async with asyncio.timeout(TIMEOUT):
                self._writer.write(payload)
                await self._writer.drain()
                lines = await reply
        finally:
            self._reply = None
            self._command = None
        if "?" in lines:
            raise ProtocolError("The TV rejected the command")
        return lines

    async def _read(self, reader: asyncio.StreamReader) -> None:
        line = bytearray()
        lines: list[str] = []
        event = None
        failure = "The Loewe stream disconnected"
        try:
            while chunk := await reader.read(1024):
                for byte in chunk:
                    if byte == ord(">") and not line:
                        expected_event = {
                            b"dmenu status open\r": "onOpen",
                            b"dmenu status close\r": "onClose",
                        }.get(self._command)
                        command_prompt = (
                            bool(lines)
                            or (self._command != b"version\r" and event is None)
                            or (event is not None and event == expected_event)
                        )
                        if command_prompt and self._reply is not None and not self._reply.done():
                            self._reply.set_result(lines)
                        event = None
                        lines = []
                    elif byte == 10:
                        value = line.rstrip(b"\r").decode("utf-8", errors="replace")
                        line.clear()
                        if value.startswith("dmenu event "):
                            event_type, _, parameter = value[12:].partition(" ")
                            self._on_event(event_type, parameter)
                            event = event_type
                        elif value:
                            lines.append(value)
                            if len(lines) > 64:
                                raise ProtocolError("Too many lines without a Loewe prompt")
                    else:
                        line.append(byte)
                        if len(line) > MAX_LINE_BYTES + 1:
                            raise ProtocolError("Overlong Loewe response line")
        except (OSError, ProtocolError) as err:
            failure = str(err)
        finally:
            if self._reply is not None and not self._reply.done():
                self._reply.set_exception(ProtocolError(failure))

    async def close(self) -> None:
        """Prevent queued work from opening another connection."""
        self._closed = True
        async with self._lock:
            await self._disconnect()

    async def _disconnect(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        if self._writer is not None:
            self._writer.close()
            with suppress(OSError):
                await asyncio.wait_for(self._writer.wait_closed(), TIMEOUT)
            self._writer = None
