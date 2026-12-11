"""Home Assistant integration for the Loewe interactive OSD."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers import config_validation as cv
import voluptuous as vol

from .const import DOMAIN, PLATFORMS
from .protocol import ProtocolError
from .runtime import LoeweRuntime
from .transport import transport_from_config

type LoeweConfigEntry = ConfigEntry[LoeweRuntime]

_LOGGER = logging.getLogger(__name__)


async def _async_options_updated(
    _hass: HomeAssistant, entry: LoeweConfigEntry
) -> None:
    """Apply entry-point option changes without reloading the serial session."""
    try:
        await entry.runtime_data.apply_entry_point_options(entry.options)
    except (OSError, TimeoutError, ProtocolError) as err:
        # Persisted desired commands remain in runtime state and are retried
        # after the next status transition or reconnect.
        _LOGGER.warning("Could not apply Loewe entry-point options: %s", err)


def _runtime(hass: HomeAssistant) -> LoeweRuntime:
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        raise HomeAssistantError("Add the Loewe OSD integration first")
    return entries[0].runtime_data


async def async_setup(hass: HomeAssistant, _config: dict) -> bool:
    """Register integration actions."""

    async def handle(call: ServiceCall) -> None:
        runtime = _runtime(hass)
        try:
            match call.service:
                case "show_message":
                    await runtime.show_message(call.data["message"])
                case "clear_message":
                    await runtime.clear_message()
                case "show_menu":
                    await runtime.show_menu(call.data["title"], call.data["items"])
                case "show_entity_menu":
                    await runtime.show_entity_menu(
                        call.data["title"], call.data["entity_ids"]
                    )
                case "show_dialog":
                    await runtime.show_dialog(
                        call.data["title"],
                        call.data["message"],
                        call.data.get("ok_label", "OK"),
                    )
                case "close_menu":
                    await runtime.close_menu()
                case "set_entry_point":
                    await runtime.set_entry_point(
                        call.data["entry_id"],
                        call.data.get("name") or None,
                        call.data.get("description", ""),
                    )
        except (OSError, TimeoutError, ProtocolError, ValueError) as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="command_failed",
                translation_placeholders={"error": str(err)},
            ) from err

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
        "show_entity_menu": vol.Schema(
            {
                vol.Required("title", default="Home Assistant"): cv.string,
                vol.Required("entity_ids"): vol.All(
                    cv.entity_ids, vol.Length(min=1, max=10)
                ),
            }
        ),
        "show_dialog": vol.Schema(
            {
                vol.Required("title"): cv.string,
                vol.Required("message"): vol.All(cv.string, vol.Length(min=1)),
                vol.Optional("ok_label", default="OK"): cv.string,
            }
        ),
        "close_menu": vol.Schema({}),
        "set_entry_point": vol.Schema(
            {
                vol.Required("entry_id"): vol.In([0, 1]),
                vol.Optional("name"): vol.Any(None, cv.string),
                vol.Optional("description", default=""): cv.string,
            }
        ),
    }
    for action, schema in schemas.items():
        hass.services.async_register(DOMAIN, action, handle, schema=schema)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: LoeweConfigEntry) -> None:
    """Set up one Loewe television."""
    runtime = LoeweRuntime(hass, entry, transport_from_config(dict(entry.data)))
    try:
        await runtime.start()
    except (OSError, TimeoutError, ProtocolError) as err:
        await runtime.close()
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="cannot_connect",
        ) from err
    entry.runtime_data = runtime
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)


async def async_unload_entry(hass: HomeAssistant, entry: LoeweConfigEntry) -> bool:
    """Unload an entry and release its transport."""
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    await entry.runtime_data.close()
    return True
