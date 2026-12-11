"""Exercise framing, events, recovery, and menu builders without a TV."""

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
entry_point = protocol["entry_point"]
list_menu = protocol["list_menu"]
message_dialog = protocol["message_dialog"]
parse_notification = protocol["parse_notification"]
parse_status = protocol["parse_status"]
single_entry_point = protocol["single_entry_point"]
encode = protocol["encode"]
event_parameters = protocol["event_parameters"]
quoted = protocol["quoted"]


class ProtocolTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.commands = []
        self.events = asyncio.Queue()
        self.connection_states = []
        self.prompt_delay = 0
        self.send_prompt = True
        self.notify_delay = 0
        self.status_reply = b"status tv off pipoff recoff\r\n>"
        self.server = await asyncio.start_server(self.fake_tv, "127.0.0.1", 0)
        self.addAsyncCleanup(self.server.wait_closed)
        self.addCleanup(self.server.close)
        address = self.server.sockets[0].getsockname()
        self.connection = LoeweConnection(
            partial(asyncio.open_connection, *address),
            self.events.put_nowait,
            self.connection_states.append,
            timeout=1,
            reconnect_min=0.01,
            reconnect_max=0.02,
        )
        self.addAsyncCleanup(self.connection.close)

    async def fake_tv(self, reader, writer):
        try:
            while True:
                command = (await reader.readuntil(b"\r")).decode().rstrip("\r")
                self.commands.append(command)
                match command:
                    case "":
                        await asyncio.sleep(self.prompt_delay)
                        if not self.send_prompt:
                            continue
                        writer.write(b">")
                    case "status":
                        if self.status_reply is None:
                            continue
                        writer.write(self.status_reply)
                    case "notify 1 status":
                        await asyncio.sleep(self.notify_delay)
                        writer.write(b"status tv off pipoff recoff\r\n>")
                    case "version":
                        writer.write(b"version V4.1.1\r\n>")
                    case "dmenu status open":
                        writer.write(
                            b"dmenu event onOpen\r\n>"
                            b"dmenu event onSelect 1\r\n>"
                        )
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

    async def test_bootstrap_menu_commands_and_events(self):
        await self.connection.start()
        menu = list_menu("Home", ["First", "Second"])
        await self.connection.execute(*menu)
        kinds = []
        while len(kinds) < 4:
            kinds.append((await asyncio.wait_for(self.events.get(), 1)).kind)
        self.assertEqual(kinds, ["status", "status", "onOpen", "onSelect"])
        await self.connection.execute("dmenu status close", "dmenu undefine")
        self.assertEqual(
            self.commands,
            [
                "",
                "status",
                "notify 1 status",
                *menu,
                "dmenu status close",
                "dmenu undefine",
            ],
        )
        self.assertEqual(self.connection_states, [True])

    async def test_bootstrap_waits_for_initial_prompt(self):
        self.prompt_delay = 0.1
        await self.connection.start()
        self.assertTrue(self.connection.connected)
        self.assertEqual(self.commands[:3], ["", "status", "notify 1 status"])

    async def test_bootstrap_accepts_observed_lf_cr_line_ending(self):
        self.status_reply = b"status tv off pipoff recoff \n\r>"
        await self.connection.start()
        self.assertTrue(self.connection.connected)
        status = await asyncio.wait_for(self.events.get(), 1)
        self.assertEqual(status.raw, "status tv off pipoff recoff ")

    async def test_bootstrap_reports_missing_initial_prompt(self):
        self.send_prompt = False
        with self.assertRaisesRegex(
            ProtocolError, "Timed out waiting for the initial Loewe prompt"
        ):
            await self.connection.start()
        self.assertEqual(self.commands, [""])

    async def test_status_timeout_reports_no_received_bytes(self):
        self.status_reply = None
        with self.assertRaisesRegex(
            ProtocolError,
            "Timed out waiting for a reply to 'status'; no bytes were received",
        ):
            await self.connection.start()

    async def test_status_timeout_reports_partial_raw_response(self):
        self.status_reply = b"status tv"
        with self.assertRaisesRegex(
            ProtocolError,
            r"received 9 byte\(s\).*hex=\[73 74 61 74 75 73 20 74 76\]",
        ):
            await self.connection.start()

    async def test_rejection_and_disconnect_reconnect(self):
        await self.connection.start()
        with self.assertRaises(ProtocolError):
            await self.connection.execute("msg rejected")
        with self.assertRaises(ProtocolError):
            await self.connection.execute("msg disconnect")
        await asyncio.sleep(0.03)
        await self.connection.execute("msg")
        self.assertGreaterEqual(self.commands.count(""), 2)
        self.assertGreaterEqual(self.commands.count("status"), 2)
        self.assertEqual(self.commands[-1], "msg")

    async def test_start_surfaces_first_transport_error(self):
        async def missing_port():
            raise FileNotFoundError("/dev/ttyUSB0")

        connection = LoeweConnection(
            missing_port,
            lambda _event: None,
            timeout=1,
            reconnect_min=0.01,
            reconnect_max=0.02,
        )
        self.addAsyncCleanup(connection.close)
        with self.assertRaisesRegex(FileNotFoundError, "/dev/ttyUSB0"):
            await connection.start()

    async def test_bootstrap_allows_slow_wakeup_reply(self):
        self.notify_delay = 1.1
        await self.connection.start()
        self.assertTrue(self.connection.connected)
        self.assertEqual(
            self.commands[:3], ["", "status", "notify 1 status"]
        )

    async def test_validate_entire_batch_before_writing(self):
        with self.assertRaises(ValueError):
            await self.connection.execute(*list_menu("Home", ["é" * 130]))
        self.assertEqual(self.commands, [])

    def test_text_escaping_and_line_limit(self):
        self.assertEqual(
            encode("msg " + quoted('a"\\\nb')), b'msg "a\\"\\\\\\nb"\r'
        )
        self.assertEqual(len(encode("x" * 255)), 256)
        with self.assertRaises(ValueError):
            encode("x" * 256)

    def test_menu_variants(self):
        menu = list_menu(
            "States", [("Kitchen", "on"), ("Hall", "off")], selected=1
        )
        self.assertIn("cols 2", menu[0])
        self.assertIn("selected 1", menu[0])
        self.assertEqual(menu[-1], "dmenu status open")
        self.assertEqual(
            message_dialog("Alert", "Door", ok_label="Open")[-1],
            "dmenu status open",
        )
        self.assertEqual(entry_point(0, None), "dmenu entry 0 0")

    def test_single_entry_point_disables_old_slot_before_enabling_new(self):
        self.assertEqual(
            single_entry_point(1, True, "Home Assistant", "States", [0, 1]),
            (
                "dmenu entry 0 0",
                'dmenu entry 1 1 "Home Assistant" "States"',
            ),
        )
        self.assertEqual(
            single_entry_point(1, False, "Home Assistant", "", [0, 1]),
            ("dmenu entry 0 0", "dmenu entry 1 0"),
        )

    def test_parse_status_and_events(self):
        status = parse_status(
            parse_notification("status standby off pipoff recoff")
        )
        self.assertEqual(status.power_mode, "standby")
        self.assertFalse(status.osd_available)
        event = parse_notification("dmenu event onKey ok")
        self.assertEqual((event.kind, event.values), ("onKey", ("ok",)))
        self.assertIsNone(parse_notification("ir 0 0 38 3"))

    def test_dynamic_menu_events_have_typed_parameters(self):
        self.assertEqual(
            event_parameters(parse_notification("dmenu event onEntry 1")),
            {"entry_point_id": 1},
        )
        self.assertEqual(
            event_parameters(parse_notification("dmenu event onSelect 3")),
            {"selected_index": 3},
        )
        self.assertEqual(
            event_parameters(parse_notification("dmenu event onKey F1")),
            {"key": "F1"},
        )
        self.assertEqual(
            event_parameters(parse_notification("dmenu event onEntry invalid")),
            {},
        )
        self.assertEqual(
            event_parameters(parse_notification("dmenu event onSelect -1")),
            {},
        )


if __name__ == "__main__":
    unittest.main()
