"""Config flow for Loewe OSD transports."""

from __future__ import annotations

import errno
import logging
from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .const import (
    CONF_AUTH_KEY,
    CONF_BAUDRATE,
    CONF_DEVICE,
    CONF_HOST,
    CONF_PARITY,
    CONF_PORT,
    CONF_STOPBITS,
    CONF_TRANSPORT,
    DEFAULT_BAUDRATE,
    DEFAULT_GLOBAL_CACHE_PORT,
    DEFAULT_PARITY,
    DEFAULT_STOPBITS,
    DOMAIN,
    TRANSPORT_ESPHOME,
    TRANSPORT_GLOBAL_CACHE,
    TRANSPORT_SERIAL,
)
from .protocol import LoeweConnection, ProtocolError
from .transport import transport_from_config

_LOGGER = logging.getLogger(__name__)

SERIAL_SETTINGS = {
    vol.Required(CONF_BAUDRATE, default=DEFAULT_BAUDRATE): vol.In(
        [2400, 4800, 9600, 19200, 28800, 38400, 57600]
    ),
    vol.Required(CONF_PARITY, default=DEFAULT_PARITY): SelectSelector(
        SelectSelectorConfig(
            options=["N", "E", "O"],
            mode=SelectSelectorMode.DROPDOWN,
        )
    ),
    vol.Required(CONF_STOPBITS, default=str(DEFAULT_STOPBITS)): SelectSelector(
        SelectSelectorConfig(
            options=["1", "2"],
            mode=SelectSelectorMode.DROPDOWN,
        )
    ),
}


class LoeweConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Configure one Loewe television endpoint."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the transport."""
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        if user_input is not None:
            return await getattr(
                self, f"async_step_{user_input[CONF_TRANSPORT]}"
            )()
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_TRANSPORT, default=TRANSPORT_SERIAL): vol.In(
                        [
                            TRANSPORT_SERIAL,
                            TRANSPORT_ESPHOME,
                            TRANSPORT_GLOBAL_CACHE,
                        ]
                    )
                }
            ),
        )

    async def async_step_serial(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure a Raspberry Pi UART or USB serial adapter."""
        schema = vol.Schema(
            {
                vol.Required(CONF_DEVICE, default="/dev/ttyAMA10"): cv.string,
                **SERIAL_SETTINGS,
            }
        )
        return await self._async_validate_step(
            TRANSPORT_SERIAL, user_input, schema, "Local serial"
        )

    async def async_step_esphome(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure an ESPHome serial_proxy URL."""
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_DEVICE,
                    default="esphome://device.local:6053/?port_name=Loewe",
                ): vol.All(cv.string, vol.Match(r"^esphome://")),
                vol.Optional(CONF_AUTH_KEY, default=""): cv.string,
                **SERIAL_SETTINGS,
            }
        )
        return await self._async_validate_step(
            TRANSPORT_ESPHOME, user_input, schema, "ESPHome serial proxy"
        )

    async def async_step_global_cache(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure Global Cache transparent serial port 4999."""
        schema = vol.Schema(
            {
                vol.Required(CONF_HOST): vol.All(cv.string, vol.Length(min=1)),
                vol.Required(
                    CONF_PORT, default=DEFAULT_GLOBAL_CACHE_PORT
                ): vol.All(vol.Coerce(int), vol.Range(min=1, max=65535)),
            }
        )
        return await self._async_validate_step(
            TRANSPORT_GLOBAL_CACHE, user_input, schema, "Global Cache"
        )

    async def _async_validate_step(
        self,
        transport_name: str,
        user_input: dict[str, Any] | None,
        schema: vol.Schema,
        title: str,
    ) -> ConfigFlowResult:
        """Validate an endpoint without changing television state."""
        errors: dict[str, str] = {}
        if user_input is not None:
            normalized_input = user_input
            if CONF_STOPBITS in user_input:
                normalized_input = {
                    **user_input,
                    CONF_STOPBITS: int(user_input[CONF_STOPBITS]),
                }
            data = {CONF_TRANSPORT: transport_name, **normalized_input}
            transport = transport_from_config(data)
            connection = LoeweConnection(transport.open, lambda _notification: None)
            try:
                await connection.start()
            except (OSError, TimeoutError, ProtocolError) as err:
                errors["base"] = _connection_error_key(transport_name, err)
                _LOGGER.warning(
                    "Could not validate %s endpoint %s: %s",
                    transport_name,
                    user_input.get(CONF_DEVICE, user_input.get(CONF_HOST, "")),
                    err,
                )
            else:
                return self.async_create_entry(title=title, data=data)
            finally:
                await connection.close()
        return self.async_show_form(
            step_id=transport_name, data_schema=schema, errors=errors
        )


def _connection_error_key(transport_name: str, err: BaseException) -> str:
    """Return a useful config-flow error for local serial failures."""
    if transport_name != TRANSPORT_SERIAL:
        return "cannot_connect"
    if isinstance(err, FileNotFoundError):
        return "serial_port_not_found"
    if isinstance(err, PermissionError) or (
        isinstance(err, OSError) and err.errno in {errno.EACCES, errno.EPERM}
    ):
        return "serial_port_permission_denied"
    if isinstance(err, OSError) and err.errno in {errno.EBUSY, errno.EAGAIN}:
        return "serial_port_busy"
    return "cannot_connect"
