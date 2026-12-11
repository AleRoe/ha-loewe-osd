"""Connectivity entity for Loewe OSD."""

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import LoeweConfigEntry
from .entity import LoeweEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LoeweConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the connection entity."""
    async_add_entities([LoeweConnectionEntity(entry)])


class LoeweConnectionEntity(LoeweEntity, BinarySensorEntity):
    """Report connection availability."""

    _attr_translation_key = "connection"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    def __init__(self, entry: LoeweConfigEntry) -> None:
        super().__init__(entry, "connection")

    @property
    def is_on(self) -> bool:
        """Return whether the protocol session is initialized."""
        return self._runtime.connected
