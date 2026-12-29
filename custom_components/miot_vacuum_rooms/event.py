"""Ereignis-Entität "Meldung": neue Meldungen des Roboters mit übersetztem Typ."""

from __future__ import annotations

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    ERROR_CODE_RANGE,
    MESSAGE_CODES,
    MESSAGE_EVENT_TYPES,
    MESSAGE_UNKNOWN,
)
from .controller import MiotVacuumConfigEntry, VacuumController
from .source_feed import SourceChange

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MiotVacuumConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    controller = entry.runtime_data
    if controller.entity_id("event_message") is not None:
        async_add_entities([MessageEvent(controller)])


class MessageEvent(EventEntity):
    """Gibt neue Meldungen weiter, Fehlercodes gehören zum Problem-Sensor.

    Bleibt verfügbar, wenn die Quelle ausfällt: Sonst sähe jede Rückkehr mit
    altem Zeitstempel für Automationen wie eine neue Meldung aus.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "message"
    _attr_event_types = MESSAGE_EVENT_TYPES

    def __init__(self, controller: VacuumController) -> None:
        self._controller = controller
        self._attr_unique_id = f"{controller.entry.entry_id}_message"
        self._attr_device_info = controller.device_info

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._controller.feed.async_subscribe(self._changed))

    @callback
    def _changed(self, change: SourceChange) -> None:
        code = change.code
        if code is None or code <= 0 or code in ERROR_CODE_RANGE:
            return
        self._trigger_event(MESSAGE_CODES.get(code, MESSAGE_UNKNOWN), {"code": code})
        self.async_write_ha_state()
