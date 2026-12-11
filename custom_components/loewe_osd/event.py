"""Native Home Assistant event entity for Loewe remote and OSD events."""

from typing import Any

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import LoeweConfigEntry
from .const import SIGNAL_EVENT
from .entity import LoeweEntity

EVENT_TYPES = ["onOpen", "onClose", "onKey", "onSelect", "onEntry", "ir"]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LoeweConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the event entity."""
    async_add_entities([LoeweEventEntity(entry)])


class LoeweEventEntity(LoeweEntity, EventEntity):
    """Publish interactive OSD and optional remote-control notifications."""

    _attr_translation_key = "remote_event"
    _attr_event_types = EVENT_TYPES

    def __init__(self, entry: LoeweConfigEntry) -> None:
        super().__init__(entry, "remote_event")

    async def async_added_to_hass(self) -> None:
        """Subscribe to protocol events."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(self.hass, SIGNAL_EVENT, self._handle_event)
        )

    @callback
    def _handle_event(
        self,
        entry_id: str,
        event_type: str,
        event_data: dict[str, Any],
    ) -> None:
        """Publish a dispatcher event in the event loop."""
        if entry_id != self._entry.entry_id or event_type == "status":
            return
        self._trigger_event(event_type, event_data)
        self.async_write_ha_state()
