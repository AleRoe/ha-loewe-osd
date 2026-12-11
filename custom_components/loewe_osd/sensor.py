"""Television power status entity for Loewe OSD."""

from homeassistant.components.sensor import SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import LoeweConfigEntry
from .entity import LoeweEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LoeweConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the status entity."""
    async_add_entities([LoeweStatusEntity(entry)])


class LoeweStatusEntity(LoeweEntity, SensorEntity):
    """Expose live status notifications from the television."""

    _attr_translation_key = "power_mode"

    def __init__(self, entry: LoeweConfigEntry) -> None:
        super().__init__(entry, "power_mode")

    @property
    def native_value(self) -> str | None:
        """Return the current Loewe power mode."""
        return self._runtime.status.power_mode if self._runtime.status else None

    @property
    def extra_state_attributes(self) -> dict[str, str] | None:
        """Return the remaining status fields."""
        status = self._runtime.status
        if status is None:
            return None
        return {
            "sub_mode": status.sub_mode,
            "pip_mode": status.pip_mode,
            "record_mode": status.record_mode,
        }
