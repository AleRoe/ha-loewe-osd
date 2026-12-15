"""Notification entity for the Loewe television OSD."""

from homeassistant.components.notify import NotifyEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import LoeweConfigEntry
from .entity import LoeweEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LoeweConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the Loewe OSD notification entity."""
    async_add_entities([LoeweNotifyEntity(entry)])


class LoeweNotifyEntity(LoeweEntity, NotifyEntity):
    """Send a non-interactive message to the television."""

    _attr_translation_key = "notifications"

    def __init__(self, entry: LoeweConfigEntry) -> None:
        super().__init__(entry, "notifications")

    async def async_send_message(self, message: str, title: str | None = None) -> None:
        """Show a message through Home Assistant's native notify action."""
        await self._runtime.show_message(message)
