"""Byte-stream transports for local, proxied, and network serial links."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Protocol

from .const import (
    CONF_AUTH_KEY,
    CONF_BAUDRATE,
    CONF_DEVICE,
    CONF_HOST,
    CONF_PARITY,
    CONF_PORT,
    CONF_STOPBITS,
    CONF_TRANSPORT,
    TRANSPORT_ESPHOME,
    TRANSPORT_GLOBAL_CACHE,
)


class StreamTransport(Protocol):
    """A transport capable of opening an asyncio byte stream."""

    async def open(self) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        """Open the byte stream."""


@dataclass(frozen=True, slots=True)
class SerialTransport:
    """A native serialx transport, including ESPHome serial proxies."""

    url: str
    baudrate: int
    parity: str
    stopbits: int
    auth_key: str | None = None

    async def open(self) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        """Open a local, USB, or ESPHome serialx endpoint."""
        from serialx import Parity, StopBits, open_serial_connection

        kwargs: dict[str, object] = {
            "url": self.url,
            "baudrate": self.baudrate,
            "parity": {"N": Parity.NONE, "E": Parity.EVEN, "O": Parity.ODD}[
                self.parity
            ],
            "stopbits": {1: StopBits.ONE, 2: StopBits.TWO}[self.stopbits],
        }
        if self.auth_key:
            kwargs["key"] = self.auth_key
        return await open_serial_connection(**kwargs)


@dataclass(frozen=True, slots=True)
class TcpTransport:
    """A transparent TCP-to-serial bridge."""

    host: str
    port: int

    async def open(self) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        """Open the TCP byte stream."""
        return await asyncio.open_connection(self.host, self.port)


def transport_from_config(data: dict[str, object]) -> StreamTransport:
    """Build a transport from config-entry data."""
    if data[CONF_TRANSPORT] == TRANSPORT_GLOBAL_CACHE:
        return TcpTransport(str(data[CONF_HOST]), int(data[CONF_PORT]))
    return SerialTransport(
        url=str(data[CONF_DEVICE]),
        baudrate=int(data[CONF_BAUDRATE]),
        parity=str(data[CONF_PARITY]),
        stopbits=int(data[CONF_STOPBITS]),
        auth_key=(
            str(data[CONF_AUTH_KEY])
            if data[CONF_TRANSPORT] == TRANSPORT_ESPHOME
            and data.get(CONF_AUTH_KEY)
            else None
        ),
    )
