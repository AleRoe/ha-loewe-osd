"""Home Assistant integration for the Loewe interactive OSD."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv

from .const import DOMAIN, PLATFORMS
from .protocol import ProtocolError
from .runtime import LoeweRuntime
from .services import async_setup_services
from .transport import transport_from_config

type LoeweConfigEntry = ConfigEntry[LoeweRuntime]

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def _async_entry_updated(_hass: HomeAssistant, entry: LoeweConfigEntry) -> None:
    """Apply menu subentry changes without reloading the serial session."""
    try:
        await entry.runtime_data.apply_subentries()
    except (OSError, TimeoutError, ProtocolError, ValueError) as err:
        # Persisted desired commands remain in runtime state and are retried
        # after the next status transition or reconnect.
        _LOGGER.warning("Could not apply Loewe OSD menu configuration: %s", err)


async def async_setup(hass: HomeAssistant, _config: dict) -> bool:
    """Register integration actions."""
    async_setup_services(hass)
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
    entry.async_on_unload(entry.add_update_listener(_async_entry_updated))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)


async def async_unload_entry(hass: HomeAssistant, entry: LoeweConfigEntry) -> bool:
    """Unload an entry and release its transport."""
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    await entry.runtime_data.close()
    return True
