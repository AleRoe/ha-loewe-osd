"""Config flow for Loewe OSD transports."""

from __future__ import annotations

import errno
import logging
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.components.usb import SerialDevice, async_scan_serial_ports
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
)
from homeassistant.helpers.translation import async_invalidate_translations

from .const import (
    CONF_BAUDRATE,
    CONF_DEVICE,
    CONF_ENTRY_POINT_DESCRIPTION,
    CONF_ENTRY_POINT_NAME,
    CONF_ENTRY_POINT_REMOTE_KEY,
    CONF_MENU_ENABLED,
    CONF_MENU_ENTITY_IDS,
    CONF_MENU_TITLE,
    CONF_MENUS,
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
from .protocol import (
    IR_KEYS,
    LoeweConnection,
    ProtocolError,
    entry_point,
    list_menu,
)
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
        """Create the OSD menu options flow."""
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
        available_devices = getattr(self, "_available_devices", None)
        if user_input is None or available_devices is None:
            try:
                available_devices = _serial_options(
                    list(await async_scan_serial_ports(self.hass))
                )
            except OSError as err:
                available_devices = {}
                errors["base"] = "serial_connections_unavailable"
                _LOGGER.warning("Could not list available serial connections: %s", err)
            else:
                self._available_devices = available_devices

        schema = _serial_schema(available_devices)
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
            connection = LoeweConnection(
                transport.open,
                lambda _notification: None,
                subscribe_notifications=False,
            )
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


def _menu_schema(defaults: dict[str, Any]) -> vol.Schema:
    """Build a native Home Assistant form for one fixed OSD menu slot."""
    return vol.Schema(
        {
            vol.Required(
                CONF_MENU_ENABLED,
                default=defaults.get(CONF_MENU_ENABLED, False),
            ): BooleanSelector(),
            vol.Required(
                CONF_ENTRY_POINT_NAME,
                default=defaults.get(CONF_ENTRY_POINT_NAME, DEFAULT_ENTRY_POINT_NAME),
            ): TextSelector(TextSelectorConfig()),
            vol.Optional(
                CONF_ENTRY_POINT_DESCRIPTION,
                default=defaults.get(CONF_ENTRY_POINT_DESCRIPTION, ""),
            ): TextSelector(TextSelectorConfig()),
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
                CONF_MENU_TITLE,
                default=defaults.get(CONF_MENU_TITLE, DEFAULT_MENU_TITLE),
            ): TextSelector(TextSelectorConfig()),
            vol.Required(
                CONF_MENU_ENTITY_IDS,
                default=defaults.get(CONF_MENU_ENTITY_IDS, []),
            ): EntitySelector(EntitySelectorConfig(multiple=True)),
        }
    )


def _normalized_menu_data(user_input: dict[str, Any]) -> dict[str, Any]:
    """Normalize one submitted menu definition for storage."""
    return {
        CONF_MENU_ENABLED: bool(user_input[CONF_MENU_ENABLED]),
        CONF_ENTRY_POINT_NAME: str(user_input[CONF_ENTRY_POINT_NAME]).strip(),
        CONF_ENTRY_POINT_DESCRIPTION: str(
            user_input.get(CONF_ENTRY_POINT_DESCRIPTION, "")
        ).strip(),
        CONF_ENTRY_POINT_REMOTE_KEY: str(
            user_input.get(CONF_ENTRY_POINT_REMOTE_KEY, "")
        ),
        CONF_MENU_TITLE: str(user_input[CONF_MENU_TITLE]).strip(),
        CONF_MENU_ENTITY_IDS: list(user_input[CONF_MENU_ENTITY_IDS]),
    }


def _menu_errors(
    options: dict[str, Any], slot: int, data: dict[str, Any]
) -> dict[str, str]:
    """Validate one menu and return translated field errors."""
    errors: dict[str, str] = {}
    enabled = data[CONF_MENU_ENABLED]
    if enabled and not data[CONF_ENTRY_POINT_NAME]:
        errors[CONF_ENTRY_POINT_NAME] = "menu_name_required"
    if enabled and not data[CONF_MENU_TITLE]:
        errors[CONF_MENU_TITLE] = "menu_title_required"
    entity_ids = data[CONF_MENU_ENTITY_IDS]
    if enabled and not entity_ids:
        errors[CONF_MENU_ENTITY_IDS] = "menu_entities_required"
    elif len(entity_ids) > 10:
        errors[CONF_MENU_ENTITY_IDS] = "too_many_menu_entities"

    other_data = _menu_options(options, 1 - slot)
    remote_key = data[CONF_ENTRY_POINT_REMOTE_KEY]
    if (
        enabled
        and remote_key
        and other_data.get(CONF_MENU_ENABLED, False)
        and other_data.get(CONF_ENTRY_POINT_REMOTE_KEY) == remote_key
    ):
        errors[CONF_ENTRY_POINT_REMOTE_KEY] = "remote_key_already_configured"

    if enabled:
        try:
            entry_point(
                slot,
                data[CONF_ENTRY_POINT_NAME],
                data[CONF_ENTRY_POINT_DESCRIPTION],
            )
            list_menu(data[CONF_MENU_TITLE], [("", "", "")])
        except ValueError:
            errors["base"] = "invalid_menu_configuration"
    return errors


def _menu_options(options: dict[str, Any], slot: int) -> dict[str, Any]:
    """Return the stored options for one fixed menu slot."""
    menus = options.get(CONF_MENUS, {})
    if not isinstance(menus, dict):
        return {}
    menu = menus.get(str(slot), {})
    return dict(menu) if isinstance(menu, dict) else {}


class LoeweOptionsFlow(OptionsFlow):
    """Configure the two fixed television OSD menu slots."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose which television menu slot to configure."""
        # Updates can leave Home Assistant's in-memory custom-integration catalog
        # older than this flow. Refresh it before the frontend resolves menu labels.
        async_invalidate_translations(self.hass, [DOMAIN])
        return self.async_show_menu(
            step_id="init", menu_options=["menu_slot_0", "menu_slot_1"]
        )

    async def async_step_menu_slot_0(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure television menu slot 0."""
        return await self._async_step_menu(0, user_input)

    async def async_step_menu_slot_1(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure television menu slot 1."""
        return await self._async_step_menu(1, user_input)

    async def _async_step_menu(
        self, slot: int, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        """Render, validate, and save one menu slot."""
        options = dict(self.config_entry.options)
        errors: dict[str, str] = {}
        if user_input is not None:
            data = _normalized_menu_data(user_input)
            errors = _menu_errors(options, slot, data)
            if not errors:
                stored_menus = options.get(CONF_MENUS, {})
                menus = dict(stored_menus) if isinstance(stored_menus, dict) else {}
                menus[str(slot)] = data
                return self.async_create_entry(data={CONF_MENUS: menus})

        defaults = {
            **_menu_options(options, slot),
            **(user_input or {}),
        }
        return self.async_show_form(
            step_id=f"menu_slot_{slot}",
            data_schema=_menu_schema(defaults),
            errors=errors,
        )
