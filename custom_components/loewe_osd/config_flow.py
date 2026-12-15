"""Config flow for Loewe OSD transports."""

from __future__ import annotations

import errno
import logging
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.components.usb import SerialDevice, async_scan_serial_ports
from homeassistant.config_entries import ConfigEntry, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .const import (
    CONF_BAUDRATE,
    CONF_DEVICE,
    CONF_ENTRY_POINT_DESCRIPTION,
    CONF_ENTRY_POINT_ENABLED,
    CONF_ENTRY_POINT_MANAGED_SLOTS,
    CONF_ENTRY_POINT_NAME,
    CONF_ENTRY_POINT_REMOTE_KEY,
    CONF_ENTRY_POINT_SLOT,
    CONF_MENU_ENABLED,
    CONF_MENU_ENTITY_IDS,
    CONF_MENU_TITLE,
    CONF_PARITY,
    CONF_STOPBITS,
    DEFAULT_BAUDRATE,
    DEFAULT_ENTRY_POINT_NAME,
    DEFAULT_MENU_TITLE,
    DEFAULT_PARITY,
    DEFAULT_STOPBITS,
    DOMAIN,
    TRANSPORT_SERIAL,
)
from .protocol import IR_KEYS, LoeweConnection, ProtocolError
from .transport import transport_from_config

_LOGGER = logging.getLogger(__name__)

SERIAL_SETTINGS = {
    vol.Required(CONF_BAUDRATE, default=DEFAULT_BAUDRATE): vol.In(
        [2400, 4800, 9600, 19200, 28800, 38400, 57600]
    ),
    vol.Required(CONF_PARITY, default=DEFAULT_PARITY): SelectSelector(
        SelectSelectorConfig(
            options=[
                {"value": "N", "label": "None (N)"},
                {"value": "E", "label": "Even (E)"},
                {"value": "O", "label": "Odd (O)"},
            ],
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


def _serial_label(port: SerialDevice) -> str:
    """Return a friendly label without exposing the internal connection path."""
    internal_names = {
        port.device.casefold(),
        port.device.rsplit("/", maxsplit=1)[-1].casefold(),
    }
    descriptive_names = (
        port.interface_description,
        port.description,
        port.manufacturer,
    )
    label = next(
        (
            name.strip()
            for name in descriptive_names
            if name
            and name.strip().casefold() not in internal_names
            and name.strip().casefold() not in {"n/a", "unknown"}
        ),
        None,
    )
    if label is None:
        label = (
            "Network serial connection" if "://" in port.device else "Local serial port"
        )
    if port.serial_number and port.serial_number.casefold() not in label.casefold():
        label = f"{label} ({port.serial_number})"
    return label


def _serial_options(ports: list[SerialDevice]) -> dict[str, str]:
    """Map internal connection paths to unique, friendly dropdown labels."""
    labels: dict[str, str] = {}
    label_counts: dict[str, int] = {}
    for port in sorted(ports, key=lambda item: item.device):
        base_label = _serial_label(port)
        label_counts[base_label] = label_counts.get(base_label, 0) + 1
        occurrence = label_counts[base_label]
        labels[port.device] = (
            base_label if occurrence == 1 else f"{base_label} ({occurrence})"
        )
    return labels


def _serial_schema(available_devices: dict[str, str]) -> vol.Schema:
    """Build a dropdown containing only currently available serial devices."""
    return vol.Schema(
        {
            vol.Required(CONF_DEVICE): SelectSelector(
                SelectSelectorConfig(
                    options=[
                        {"value": device, "label": label}
                        for device, label in available_devices.items()
                    ],
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            **SERIAL_SETTINGS,
        }
    )


class LoeweConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Configure one Loewe television endpoint."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> LoeweOptionsFlow:
        """Create the entry-point options flow."""
        return LoeweOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose and validate an available serial connection."""
        return await self.async_step_serial(user_input)

    async def async_step_serial(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure a connection from Home Assistant's serial inventory."""
        errors: dict[str, str] = {}
        previous_devices = getattr(self, "_available_devices", {})
        try:
            available_devices = _serial_options(
                list(await async_scan_serial_ports(self.hass))
            )
        except OSError as err:
            available_devices = {}
            errors["base"] = "serial_connections_unavailable"
            _LOGGER.warning("Could not list available serial connections: %s", err)

        if available_devices:
            self._available_devices = available_devices
        schema_devices = available_devices or previous_devices
        schema = _serial_schema(schema_devices)
        if user_input is None:
            if not errors and not available_devices:
                errors["base"] = "serial_connections_not_found"
            return self.async_show_form(
                step_id=TRANSPORT_SERIAL,
                data_schema=schema,
                errors=errors,
            )

        if errors:
            return self.async_show_form(
                step_id=TRANSPORT_SERIAL,
                data_schema=schema,
                errors=errors,
            )
        if user_input[CONF_DEVICE] not in available_devices:
            return self.async_show_form(
                step_id=TRANSPORT_SERIAL,
                data_schema=schema,
                errors={CONF_DEVICE: "serial_connection_unavailable"},
            )
        return await self._async_validate_step(user_input, schema, "Loewe TV")

    async def _async_validate_step(
        self,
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
            data = normalized_input
            transport = transport_from_config(data)
            connection = LoeweConnection(transport.open, lambda _notification: None)
            try:
                await connection.start()
            except (OSError, TimeoutError, ProtocolError) as err:
                errors["base"] = _connection_error_key(err)
                _LOGGER.warning(
                    "Could not validate serial endpoint %s: %s",
                    user_input.get(CONF_DEVICE, ""),
                    err,
                )
            else:
                return self.async_create_entry(title=title, data=data)
            finally:
                await connection.close()
        return self.async_show_form(
            step_id=TRANSPORT_SERIAL, data_schema=schema, errors=errors
        )


def _connection_error_key(err: BaseException) -> str:
    """Return a useful config-flow error for local serial failures."""
    if isinstance(err, FileNotFoundError):
        return "serial_port_not_found"
    if isinstance(err, PermissionError) or (
        isinstance(err, OSError) and err.errno in {errno.EACCES, errno.EPERM}
    ):
        return "serial_port_permission_denied"
    if isinstance(err, OSError) and err.errno in {errno.EBUSY, errno.EAGAIN}:
        return "serial_port_busy"
    return "cannot_connect"


class LoeweOptionsFlow(OptionsFlow):
    """Configure the integration's entry point and automatic OSD menu."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure the entry point, remote shortcut, and automatic menu."""
        current = self.config_entry.options
        errors: dict[str, str] = {}
        if user_input is not None:
            menu_entity_ids = list(user_input[CONF_MENU_ENTITY_IDS])
            if user_input[CONF_MENU_ENABLED] and not menu_entity_ids:
                errors[CONF_MENU_ENTITY_IDS] = "menu_entities_required"
            elif len(menu_entity_ids) > 10:
                errors[CONF_MENU_ENTITY_IDS] = "too_many_menu_entities"

        if user_input is not None and not errors:
            slot = int(user_input[CONF_ENTRY_POINT_SLOT])
            managed_slots = {
                int(value)
                for value in current.get(CONF_ENTRY_POINT_MANAGED_SLOTS, [])
                if int(value) in (0, 1)
            }
            managed_slots.add(slot)
            return self.async_create_entry(
                data={
                    **current,
                    CONF_ENTRY_POINT_ENABLED: user_input[CONF_ENTRY_POINT_ENABLED],
                    CONF_ENTRY_POINT_SLOT: slot,
                    CONF_ENTRY_POINT_NAME: user_input[CONF_ENTRY_POINT_NAME],
                    CONF_ENTRY_POINT_DESCRIPTION: user_input[
                        CONF_ENTRY_POINT_DESCRIPTION
                    ],
                    CONF_ENTRY_POINT_MANAGED_SLOTS: sorted(managed_slots),
                    CONF_ENTRY_POINT_REMOTE_KEY: user_input[
                        CONF_ENTRY_POINT_REMOTE_KEY
                    ],
                    CONF_MENU_ENABLED: user_input[CONF_MENU_ENABLED],
                    CONF_MENU_TITLE: user_input[CONF_MENU_TITLE],
                    CONF_MENU_ENTITY_IDS: menu_entity_ids,
                }
            )

        defaults = {**current, **(user_input or {})}

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_ENTRY_POINT_ENABLED,
                        default=defaults.get(CONF_ENTRY_POINT_ENABLED, False),
                    ): cv.boolean,
                    vol.Required(
                        CONF_ENTRY_POINT_SLOT,
                        default=str(defaults.get(CONF_ENTRY_POINT_SLOT, 0)),
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=["0", "1"],
                            mode=SelectSelectorMode.DROPDOWN,
                        )
                    ),
                    vol.Required(
                        CONF_ENTRY_POINT_NAME,
                        default=defaults.get(
                            CONF_ENTRY_POINT_NAME, DEFAULT_ENTRY_POINT_NAME
                        ),
                    ): vol.All(cv.string, vol.Length(min=1)),
                    vol.Optional(
                        CONF_ENTRY_POINT_DESCRIPTION,
                        default=defaults.get(CONF_ENTRY_POINT_DESCRIPTION, ""),
                    ): cv.string,
                    vol.Optional(
                        CONF_ENTRY_POINT_REMOTE_KEY,
                        default=defaults.get(CONF_ENTRY_POINT_REMOTE_KEY, ""),
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=[
                                {"value": "", "label": "None"},
                                *(
                                    {"value": key.value, "label": key.name}
                                    for key in IR_KEYS
                                    if key.subsystem == 0
                                ),
                            ],
                            mode=SelectSelectorMode.DROPDOWN,
                        )
                    ),
                    vol.Required(
                        CONF_MENU_ENABLED,
                        default=defaults.get(CONF_MENU_ENABLED, False),
                    ): cv.boolean,
                    vol.Required(
                        CONF_MENU_TITLE,
                        default=defaults.get(CONF_MENU_TITLE, DEFAULT_MENU_TITLE),
                    ): vol.All(cv.string, vol.Length(min=1)),
                    vol.Optional(
                        CONF_MENU_ENTITY_IDS,
                        default=defaults.get(CONF_MENU_ENTITY_IDS, []),
                    ): EntitySelector(EntitySelectorConfig(multiple=True)),
                }
            ),
            errors=errors,
        )
