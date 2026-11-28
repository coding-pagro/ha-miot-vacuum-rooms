"""Auswahlfelder für Modus, Saugleistung, Nässe, Durchgänge und Route."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.core import Event, HomeAssistant, State, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.restore_state import RestoreEntity

from .const import SELECTS
from .controller import MiotVacuumConfigEntry, VacuumController

PARALLEL_UPDATES = 1


def _unavailable(state: State | None) -> bool:
    return state is not None and state.state == "unavailable"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MiotVacuumConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    controller = entry.runtime_data
    async_add_entities(MiotVacuumSelect(controller, key) for key in SELECTS)


class MiotVacuumSelect(SelectEntity, RestoreEntity):
    """Zustand kommt vom Sensor des Roboters, Änderungen gehen als Befehl raus.

    Die Nässe hat keinen Sensor. Dort merkt sich der Controller den zuletzt
    aus HA gesetzten Wert (Auswahlfeld oder Start mit Nässe); Änderungen in der
    App bleiben für HA unsichtbar.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, controller: VacuumController, key: str) -> None:
        self._controller = controller
        self._key = key
        spec = SELECTS[key]
        self._action_role: str = spec["action"]
        self._sensor_role: str | None = spec["sensor"]
        self._action_entity: str | None = None
        self._sensor_entity: str | None = None
        self._from_sensor = {
            sensor_value: option
            for option, (_, sensor_value) in spec["options"].items()
            if sensor_value is not None
        }
        self._attr_translation_key = key
        self._attr_options = list(spec["options"])
        self._attr_unique_id = f"{controller.entry.entry_id}_{key}"
        self._attr_device_info = controller.device_info

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._action_entity = self._controller.entity_id(self._action_role)
        self._sensor_entity = (
            self._controller.entity_id(self._sensor_role)
            if self._sensor_role is not None
            else None
        )
        if self._sensor_role is None:
            if (last := await self.async_get_last_state()) is not None:
                if last.state in self._attr_options:
                    self._controller.async_restore_option(self._key, last.state)
            self._attr_current_option = self._controller.remembered_option(self._key)
            self.async_on_remove(
                self._controller.async_listen_option(self._key, self._remembered)
            )
        self._refresh()
        tracked = [e for e in (self._action_entity, self._sensor_entity) if e]
        if tracked:
            self.async_on_remove(
                async_track_state_change_event(self.hass, tracked, self._changed)
            )

    @callback
    def _changed(self, event: Event) -> None:
        self._refresh()
        self.async_write_ha_state()

    @callback
    def _remembered(self) -> None:
        self._attr_current_option = self._controller.remembered_option(self._key)
        self.async_write_ha_state()

    def _refresh(self) -> None:
        """Verfügbar, wenn Befehlsentität und (falls vorhanden) Sensor verfügbar sind.

        Eine registrierte notify-Entität ohne Zustand gilt als verfügbar, nur
        "unavailable" oder eine fehlende Entität machen das Feld unverfügbar.
        """
        available = self._action_entity is not None and not _unavailable(
            self.hass.states.get(self._action_entity)
        )
        if self._sensor_role is not None:
            state = (
                self.hass.states.get(self._sensor_entity)
                if self._sensor_entity
                else None
            )
            if state is None or _unavailable(state):
                available = False
                self._attr_current_option = None
            else:
                self._attr_current_option = self._from_sensor.get(state.state)
        self._attr_available = available

    async def async_select_option(self, option: str) -> None:
        await self._controller.async_set_option(self._key, option)
