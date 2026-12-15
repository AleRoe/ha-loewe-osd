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
    ConfigEntryState,
    ConfigFlowResult,
    ConfigSubentry,
    ConfigSubentryFlow,
    SubentryFlowResult,
)
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
)

from .const import (
    CONF_BAUDRATE,
    CONF_DEVICE,
    CONF_ENTRY_POINT_DESCRIPTION,
    CONF_ENTRY_POINT_NAME,
    CONF_ENTRY_POINT_REMOTE_KEY,
    CONF_ENTRY_POINT_SLOT,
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
    SUBENTRY_TYPE_MENU,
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

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Return the OSD menu subentry supported by this integration."""
        return {SUBENTRY_TYPE_MENU: LoeweMenuSubentryFlow}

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


def _menu_schema(
    defaults: dict[str, Any], available_slots: set[int], *, read_only_slot: bool
) -> vol.Schema:
    """Build a native Home Assistant form for one OSD menu."""
    selected_slot = int(defaults.get(CONF_ENTRY_POINT_SLOT, min(available_slots)))
    slot_options = [
        {"value": str(slot), "label": f"Slot {slot}"}
        for slot in sorted(available_slots)
    ]
    return vol.Schema(
        {
            vol.Required(
                CONF_ENTRY_POINT_SLOT, default=str(selected_slot)
            ): SelectSelector(
                SelectSelectorConfig(
                    options=slot_options,
                    mode=SelectSelectorMode.DROPDOWN,
                    read_only=read_only_slot,
                )
            ),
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
        CONF_ENTRY_POINT_SLOT: int(user_input[CONF_ENTRY_POINT_SLOT]),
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
    entry: ConfigEntry,
    data: dict[str, Any],
    current_subentry: ConfigSubentry | None,
) -> dict[str, str]:
    """Validate one menu and return translated field errors."""
    errors: dict[str, str] = {}
    if not data[CONF_ENTRY_POINT_NAME]:
        errors[CONF_ENTRY_POINT_NAME] = "menu_name_required"
    if not data[CONF_MENU_TITLE]:
        errors[CONF_MENU_TITLE] = "menu_title_required"
    entity_ids = data[CONF_MENU_ENTITY_IDS]
    if not entity_ids:
        errors[CONF_MENU_ENTITY_IDS] = "menu_entities_required"
    elif len(entity_ids) > 10:
        errors[CONF_MENU_ENTITY_IDS] = "too_many_menu_entities"

    other_menus = (
        subentry
        for subentry in entry.get_subentries_of_type(SUBENTRY_TYPE_MENU)
        if current_subentry is None
        or subentry.subentry_id != current_subentry.subentry_id
    )
    other_data = [subentry.data for subentry in other_menus]
    if any(
        int(menu[CONF_ENTRY_POINT_SLOT]) == data[CONF_ENTRY_POINT_SLOT]
        for menu in other_data
    ):
        errors[CONF_ENTRY_POINT_SLOT] = "menu_slot_already_configured"
    remote_key = data[CONF_ENTRY_POINT_REMOTE_KEY]
    if remote_key and any(
        menu.get(CONF_ENTRY_POINT_REMOTE_KEY) == remote_key for menu in other_data
    ):
        errors[CONF_ENTRY_POINT_REMOTE_KEY] = "remote_key_already_configured"

    try:
        entry_point(
            data[CONF_ENTRY_POINT_SLOT],
            data[CONF_ENTRY_POINT_NAME],
            data[CONF_ENTRY_POINT_DESCRIPTION],
        )
        list_menu(data[CONF_MENU_TITLE], [("", "", "")])
    except ValueError:
        errors["base"] = "invalid_menu_configuration"
    return errors


class LoeweMenuSubentryFlow(ConfigSubentryFlow):
    """Add and reconfigure one optional Loewe OSD menu."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Add an OSD menu in an available television slot."""
        entry = self._get_entry()
        if entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="entry_not_loaded")
        occupied_slots = {
            int(subentry.data[CONF_ENTRY_POINT_SLOT])
            for subentry in entry.get_subentries_of_type(SUBENTRY_TYPE_MENU)
        }
        available_slots = {0, 1} - occupied_slots
        if not available_slots:
            return self.async_abort(reason="all_menu_slots_configured")
        return await self._async_step_menu(user_input, available_slots, None)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Change an existing OSD menu without reloading the TV connection."""
        subentry = self._get_reconfigure_subentry()
        slot = int(subentry.data[CONF_ENTRY_POINT_SLOT])
        return await self._async_step_menu(user_input, {slot}, subentry)

    async def _async_step_menu(
        self,
        user_input: dict[str, Any] | None,
        available_slots: set[int],
        subentry: ConfigSubentry | None,
    ) -> SubentryFlowResult:
        """Render and validate the shared add/reconfigure menu form."""
        entry = self._get_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = _normalized_menu_data(user_input)
            errors = _menu_errors(entry, data, subentry)
            if not errors:
                title = data[CONF_ENTRY_POINT_NAME]
                if subentry is None:
                    return self.async_create_entry(
                        title=title,
                        data=data,
                        unique_id=f"slot_{data[CONF_ENTRY_POINT_SLOT]}",
                    )
                return self.async_update_and_abort(
                    entry,
                    subentry,
                    title=title,
                    data=data,
                )

        defaults = {
            **({} if subentry is None else dict(subentry.data)),
            **(user_input or {}),
        }
        return self.async_show_form(
            step_id="user" if subentry is None else "reconfigure",
            data_schema=_menu_schema(
                defaults,
                available_slots,
                read_only_slot=subentry is not None,
            ),
            errors=errors,
        )
