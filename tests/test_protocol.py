"""Exercise framing, events, and recovery without a physical TV."""

import asyncio
from functools import partial
from pathlib import Path
import runpy
import unittest

protocol = runpy.run_path(
    str(Path(__file__).resolve().parents[1] / "custom_components/loewe_osd/protocol.py")
)
LoeweConnection = protocol["LoeweConnection"]
ProtocolError = protocol["ProtocolError"]
list_menu = protocol["list_menu"]
encode = protocol["encode"]
quoted = protocol["quoted"]


class ProtocolTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.commands = []
        self.events = asyncio.Queue()
        self.server = await asyncio.start_server(self.fake_tv, "127.0.0.1", 0)
        self.addAsyncCleanup(self.server.wait_closed)
        self.addCleanup(self.server.close)
        address = self.server.sockets[0].getsockname()
        self.connection = LoeweConnection(
            partial(asyncio.open_connection, *address),
            lambda *event: self.events.put_nowait(event),
        )
        self.addAsyncCleanup(self.connection.close)

    async def fake_tv(self, reader, writer):
        try:
            while True:
                command = (await reader.readuntil(b"\r")).decode().rstrip("\r")
                self.commands.append(command)
                match command:
                    case "version":
                        writer.write(b"version 4.1.")
                        await writer.drain()
                        await asyncio.sleep(0)
                        writer.write(b"1\r\n>")
                    case "dmenu status open":
                        writer.write(b"dmenu event onOpen\r\n>dmenu event onSelect 1\r\n>")
                    case "dmenu status close":
                        writer.write(b"dmenu event onClose\r\n>")
                    case "msg rejected":
                        writer.write(b"?\r\n>")
                    case "msg disconnect":
                        return
                    case _:
                        writer.write(b">")
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()
            await writer.wait_closed()

    async def test_menu_commands_and_events(self):
        menu = list_menu("Home", ["First", "Second"])
        await self.connection.execute(*menu)
        self.assertEqual(await asyncio.wait_for(self.events.get(), 1), ("onOpen", ""))
        self.assertEqual(await asyncio.wait_for(self.events.get(), 1), ("onSelect", "1"))
        await self.connection.execute("dmenu status close", "dmenu undefine")
        self.assertEqual(await asyncio.wait_for(self.events.get(), 1), ("onClose", ""))
        self.assertEqual(
            self.commands, ["version", *menu, "dmenu status close", "dmenu undefine"]
        )

    async def test_rejection_and_disconnect_reopen_on_next_action(self):
        for command in ("msg rejected", "msg disconnect"):
            with self.assertRaises(ProtocolError):
                await self.connection.execute(command)
        await self.connection.execute("msg")
        self.assertEqual(
            self.commands, ["version", "msg rejected", "version", "msg disconnect",
                            "version", "msg"]
        )

    async def test_validate_entire_batch_before_writing(self):
        with self.assertRaises(ValueError):
            await self.connection.execute(*list_menu("Home", ["é" * 130]))
        self.assertEqual(self.commands, [])

    def test_text_escaping(self):
        self.assertEqual(encode("msg " + quoted('a"\\\nb')), b'msg "a\\"\\\\\\nb"\r')

    async def test_concurrent_batches_do_not_interleave(self):
        menu = list_menu("Home", ["First"])
        await asyncio.gather(
            self.connection.execute(*menu), self.connection.execute("msg")
        )
        self.assertEqual(self.commands, ["version", *menu, "msg"])
