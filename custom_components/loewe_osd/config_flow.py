"""Choose a local serial port or a raw TCP serial bridge."""

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.helpers import config_validation as cv

from . import DOMAIN


class LoeweConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Store the endpoint without opening the TV connection during setup."""

    VERSION = 1

    async def async_step_user(self, user_input=None):
        """Choose the transport."""
        if user_input is not None:
            if user_input["transport"] == "serial":
                return await self.async_step_serial()
            return await self.async_step_tcp()
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {vol.Required("transport", default="serial"): vol.In(["serial", "tcp"])}
            ),
        )

    async def async_step_serial(self, user_input=None):
        """Configure the local serial connection."""
        if user_input is not None:
            return self.async_create_entry(
                title="Loewe OSD", data={"transport": "serial", **user_input}
            )
        return self.async_show_form(
            step_id="serial",
            data_schema=vol.Schema(
                {
                    vol.Required("device", default="/dev/ttyAMA10"): cv.string,
                    vol.Required("baudrate", default=9600): vol.In(
                        [2400, 4800, 9600, 19200, 28800, 38400, 57600]
                    ),
                    vol.Required("parity", default="N"): vol.In(["N", "E", "O"]),
                    vol.Required("stopbits", default=1): vol.In([1, 2]),
                }
            ),
        )

    async def async_step_tcp(self, user_input=None):
        """Configure a raw TCP serial bridge."""
        if user_input is not None:
            return self.async_create_entry(
                title="Loewe OSD", data={"transport": "tcp", **user_input}
            )
        return self.async_show_form(
            step_id="tcp",
            data_schema=vol.Schema(
                {
                    vol.Required("host"): vol.All(cv.string, vol.Length(min=1)),
                    vol.Required("port", default=4999): vol.All(
                        vol.Coerce(int), vol.Range(min=1, max=65535)
                    ),
                }
            ),
        )
