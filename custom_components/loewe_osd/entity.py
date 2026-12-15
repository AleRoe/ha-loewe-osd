"""Shared entity implementation for Loewe OSD."""

from __future__ import annotations

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from . import LoeweConfigEntry
from .const import DOMAIN, SIGNAL_UPDATE


class LoeweEntity(Entity):
    """Base class for push-updated Loewe entities."""

    _attr_has_entity_name = True

    def __init__(self, entry: LoeweConfigEntry, suffix: str) -> None:
        self._entry = entry
        self._runtime = entry.runtime_data
        self._attr_unique_id = f"{entry.entry_id}_{suffix}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            manufacturer="Loewe",
            model="Control Interface",
            name="Loewe TV",
        )

    async def async_added_to_hass(self) -> None:
        """Subscribe to runtime state updates."""
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, SIGNAL_UPDATE, self._handle_runtime_update
            )
        )

    @callback
    def _handle_runtime_update(self, entry_id: str) -> None:
        """Handle a dispatcher update in the event loop."""
        if entry_id == self._entry.entry_id:
            self.async_write_ha_state()

    @property
    def available(self) -> bool:
        """Return whether the television transport is connected."""
        return self._runtime.connected
