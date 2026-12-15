"""Byte-stream transport for a local serial connection."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Protocol

from .const import CONF_BAUDRATE, CONF_DEVICE, CONF_PARITY, CONF_STOPBITS


class StreamTransport(Protocol):
    """A transport capable of opening an asyncio byte stream."""

    async def open(self) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        """Open the byte stream."""


@dataclass(frozen=True, slots=True)
class SerialTransport:
    """A native serialx transport."""

    url: str
    baudrate: int
    parity: str
    stopbits: int

    async def open(self) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        """Open a local or USB serialx endpoint."""
        from serialx import Parity, StopBits, open_serial_connection

        return await open_serial_connection(
            url=self.url,
            baudrate=self.baudrate,
            parity={"N": Parity.NONE, "E": Parity.EVEN, "O": Parity.ODD}[self.parity],
            stopbits={1: StopBits.ONE, 2: StopBits.TWO}[self.stopbits],
        )


def transport_from_config(data: dict[str, object]) -> StreamTransport:
    """Build the serial transport from config-entry data."""
    return SerialTransport(
        url=str(data[CONF_DEVICE]),
        baudrate=int(data[CONF_BAUDRATE]),
        parity=str(data[CONF_PARITY]),
        stopbits=int(data[CONF_STOPBITS]),
    )
