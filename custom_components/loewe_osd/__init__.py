"""Home Assistant actions and events for the Loewe OSD."""

import asyncio
from functools import partial

import voluptuous as vol

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv

from .protocol import LoeweConnection, ProtocolError, list_menu, quoted

DOMAIN = "loewe_osd"


async def async_setup(hass, config):
    """Register actions once for the single configured TV."""
    async def handle(call):
        connection = hass.data.get(DOMAIN)
        if connection is None:
            raise HomeAssistantError("Add the Loewe OSD integration first")
        try:
            match call.service:
                case "show_message":
                    await connection.execute(f"msg {quoted(call.data['message'])}")
                case "clear_message":
                    await connection.execute("msg")
                case "show_menu":
                    await connection.execute(*list_menu(call.data["title"], call.data["items"]))
                case "close_menu":
                    await connection.execute("dmenu status close", "dmenu undefine")
        except (OSError, ProtocolError, ValueError) as err:
            raise HomeAssistantError(f"Loewe OSD command failed: {err}") from err

    schemas = {
        "show_message": vol.Schema(
            {vol.Required("message"): vol.All(cv.string, vol.Length(min=1))}
        ),
        "clear_message": vol.Schema({}),
        "show_menu": vol.Schema(
            {
                vol.Required("title"): cv.string,
                vol.Required("items"): vol.All(
                    [vol.All(cv.string, vol.Length(min=1))], vol.Length(min=1, max=10)
                ),
            }
        ),
        "close_menu": vol.Schema({}),
    }
    for action, schema in schemas.items():
        hass.services.async_register(DOMAIN, action, handle, schema=schema)
    return True


async def async_setup_entry(hass, entry):
    """Prepare a lazy connection for the chosen endpoint."""
    data = entry.data
    if data["transport"] == "serial":
        from serial_asyncio_fast import open_serial_connection

        open_stream = partial(
            open_serial_connection,
            url=data["device"],
            baudrate=data["baudrate"],
            parity=data["parity"],
            stopbits=data["stopbits"],
            exclusive=True,
        )
    else:
        open_stream = partial(asyncio.open_connection, data["host"], data["port"])

    def on_event(event_type, parameter):
        hass.bus.async_fire(
            "loewe_osd_menu_event",
            {"event_type": event_type, "parameter": parameter},
        )

    hass.data[DOMAIN] = LoeweConnection(open_stream, on_event)
    return True


async def async_unload_entry(hass, entry):
    """Release the serial or TCP connection."""
    await hass.data.pop(DOMAIN).close()
    return True
