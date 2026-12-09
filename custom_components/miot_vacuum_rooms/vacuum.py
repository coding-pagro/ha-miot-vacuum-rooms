"""Eigene Saugroboter-Entität: sicherer Start, Saugleistung, Reinigung nach Bereichen."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.vacuum import (
    DOMAIN as VACUUM_DOMAIN,
    Segment,
    StateVacuumEntity,
    VacuumActivity,
    VacuumEntityFeature,
)
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
)

from .const import (
    DOMAIN,
    MODE_CUSTOM,
    PAUSE_DEBOUNCE_SECONDS,
    PROBLEM_NONE,
    SELECTS,
)
from .controller import _UNAVAILABLE, MiotVacuumConfigEntry, VacuumController

# Schlüssel der Reparaturmeldung in Core (homeassistant.components.vacuum)
ISSUE_SEGMENTS_CHANGED = "segments_changed"

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 1

_ACTIVITIES = {
    activity.value: activity
    for activity in (
        VacuumActivity.CLEANING,
        VacuumActivity.DOCKED,
        VacuumActivity.IDLE,
        VacuumActivity.PAUSED,
        VacuumActivity.RETURNING,
        VacuumActivity.ERROR,
    )
}
_AT_BASE = ("docked", "idle")

_BASE_FEATURES = (
    VacuumEntityFeature.STATE
    | VacuumEntityFeature.START
    | VacuumEntityFeature.PAUSE
    | VacuumEntityFeature.STOP
    | VacuumEntityFeature.RETURN_HOME
    | VacuumEntityFeature.CLEAN_AREA
)
# Sensorwert des Modus Personalisieren: dann gelten die Raumeinstellungen der
# App und die globale Saugleistung ist ohne Wirkung.
_MODE_CUSTOM_STATE = SELECTS["mode"]["options"][MODE_CUSTOM][1]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MiotVacuumConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities([MiotRoomsVacuum(entry.runtime_data)])


class MiotRoomsVacuum(StateVacuumEntity):
    """Spiegelt den Xiaomi-Saugroboter und startet nur mit Raumauswahl."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_should_poll = False
    _attr_translation_key = "vacuum"
    _attr_supported_features = _BASE_FEATURES | VacuumEntityFeature.FAN_SPEED

    def __init__(self, controller: VacuumController) -> None:
        self._controller = controller
        fan = SELECTS["fan"]["options"]
        self._attr_fan_speed_list = list(fan)
        self._fan_from_sensor = {sensor: option for option, (_, sensor) in fan.items()}
        self._mode_from_sensor = {
            sensor: option for option, (_, sensor) in SELECTS["mode"]["options"].items()
        }
        self._attr_unique_id = f"{controller.entry.entry_id}_vacuum"
        self._attr_device_info = controller.device_info
        self._logged_states: set[str] = set()
        self._pause_unsub: CALLBACK_TYPE | None = None
        self._pause_confirmed = False

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._async_check_segments_changed()
        tracked = [
            entity_id
            for role in (
                "vacuum",
                "prop_fan",
                "prop_mode",
                "prop_task",
                "prop_robot_status",
                "prop_error",
                "prop_station_error",
                "prop_clean_water",
            )
            if (entity_id := self._controller.entity_id(role)) is not None
        ]
        self.async_on_remove(self._cancel_pause_timer)
        self._update()
        if tracked:
            self.async_on_remove(
                async_track_state_change_event(self.hass, tracked, self._changed)
            )

    # --- Zustand ---------------------------------------------------------

    @callback
    def _cancel_pause_timer(self) -> None:
        if self._pause_unsub is not None:
            self._pause_unsub()
            self._pause_unsub = None
        self._pause_confirmed = False

    @callback
    def _pause_elapsed(self, _now: Any) -> None:
        self._pause_unsub = None
        self._pause_confirmed = True
        self._update()
        self.async_write_ha_state()

    @callback
    def _changed(self, event: Event) -> None:
        self._update()
        self.async_write_ha_state()

    def _debounced_pause(self, previous: VacuumActivity | None) -> VacuumActivity | None:
        """PAUSED in der Station erst nach PAUSE_DEBOUNCE_SECONDS stabilem Zustand.

        Bis dahin bleibt die vorige Aktivität stehen. Ohne vorige Aktivität,
        bei schon angezeigter Pause und nach einem Fehler gibt es keine
        Verzögerung.
        """
        if (
            self._pause_confirmed
            or previous in (None, VacuumActivity.PAUSED, VacuumActivity.ERROR)
        ):
            return VacuumActivity.PAUSED
        if self._pause_unsub is None:
            self._pause_unsub = async_call_later(
                self.hass, PAUSE_DEBOUNCE_SECONDS, self._pause_elapsed
            )
        return previous

    def _update(self) -> None:
        state = self._controller.state("vacuum")
        previous = self._attr_activity
        self._attr_available = state not in _UNAVAILABLE
        self._attr_activity = _ACTIVITIES.get(state) if state else None
        problem = self._controller.problem
        has_problem = problem is not None and problem[0] != PROBLEM_NONE
        # In der Station, aber ein Auftrag ist offen: "pausiert" nur, wenn der
        # Auftrag pausiert und zurückgeschickt wurde. Ein laufender Auftrag
        # (Mopp waschen vor dem Losfahren oder mitten im Auftrag, dort steht
        # der Auftragsstatus trotzdem auf "Pause") zeigt "reinigt".
        if has_problem and state not in _UNAVAILABLE:
            self._cancel_pause_timer()
            self._attr_activity = VacuumActivity.ERROR
        elif state in _AT_BASE and self._controller.job_pending:
            if self._controller.job_paused and not self._controller.pads_washing:
                self._attr_activity = self._debounced_pause(previous)
            else:
                self._cancel_pause_timer()
                self._attr_activity = VacuumActivity.CLEANING
        else:
            self._cancel_pause_timer()
        if state not in _UNAVAILABLE and state not in _ACTIVITIES:
            if state not in self._logged_states:
                self._logged_states.add(state)
                _LOGGER.debug("Unbekannter Zustand des Saugroboters: %s", state)
        self._attr_fan_speed = self._fan_from_sensor.get(
            self._controller.state("prop_fan")
        )
        mode = self._controller.state("prop_mode")
        self._attr_extra_state_attributes = {
            "cleaning_mode": self._mode_from_sensor.get(mode),
            "problem": problem[0] if has_problem else None,
        }
        # Im Modus Personalisieren ist die globale Saugleistung ohne Wirkung:
        # die Steuerung verschwindet aus dem Dialog (wie bei Dreame).
        self._attr_supported_features = (
            _BASE_FEATURES
            if mode == _MODE_CUSTOM_STATE
            else _BASE_FEATURES | VacuumEntityFeature.FAN_SPEED
        )

    # --- Steuerung -------------------------------------------------------

    async def async_start(self) -> None:
        """Pausiert: fortsetzen. Sonst alle angelernten Räume reinigen."""
        state = self._controller.state("vacuum")
        if state == VacuumActivity.PAUSED:
            await self._controller.async_vacuum_command("start")
            return
        if state in _AT_BASE and self._controller.job_paused:
            # Fortsetzen aus der Station ist am Gerät ungeprüft (der Xiaomi-
            # Start könnte einen neuen Auftrag beginnen). Ein neuer Raumstart
            # würde ignoriert. Deshalb klar ablehnen.
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="paused_at_base",
                translation_placeholders={
                    "status": str(self._controller.state("prop_task"))
                },
            )
        rooms = list(self._controller.rooms)
        if not rooms:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="no_rooms"
            )
        await self._controller.async_clean_rooms(rooms)

    async def async_pause(self) -> None:
        await self._controller.async_vacuum_command("pause")

    async def async_stop(self, **kwargs: Any) -> None:
        """In der Station mit offenem Auftrag: Auftrag beenden. Sonst durchreichen.

        Der Stopp des Xiaomi-Saugroboters wird in der Station ignoriert, der
        Auftrag bliebe offen. Bestätigt ist das Beenden für einen pausierten
        Auftrag; für einen laufenden in der Station (Mopp waschen vor dem
        Losfahren) ist stop-clean ungetestet.
        """
        state = self._controller.state("vacuum")
        if state in _AT_BASE and self._controller.job_pending:
            await self._controller.async_stop_job()
            return
        await self._controller.async_vacuum_command("stop")

    async def async_return_to_base(self, **kwargs: Any) -> None:
        await self._controller.async_vacuum_command("return_to_base")

    async def async_set_fan_speed(self, fan_speed: str, **kwargs: Any) -> None:
        """Setzt die globale Saugleistung (nicht die Raumeinstellung der App)."""
        if fan_speed not in self._attr_fan_speed_list:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="unknown_fan_speed",
                translation_placeholders={
                    "fan_speed": fan_speed,
                    "options": ", ".join(self._attr_fan_speed_list),
                },
            )
        # Der Dienst prüft das ausgeblendete Feature schon selbst; das hier
        # fängt direkte Aufrufe und einen Moduswechsel kurz davor ab.
        if self._controller.state("prop_mode") == _MODE_CUSTOM_STATE:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="fan_speed_customised"
            )
        await self._controller.async_set_option("fan", fan_speed)

    # --- Bereiche --------------------------------------------------------

    def _segments(self) -> list[Segment]:
        return [
            Segment(id=str(room_id), name=name)
            for name, room_id in self._controller.rooms.items()
        ]

    async def async_get_segments(self) -> list[Segment]:
        return self._segments()

    async def async_clean_segments(self, segment_ids: list[str], **kwargs: Any) -> None:
        """Reinigt die Räume zu den Segmenten, Reihenfolge bleibt erhalten."""
        names_by_id = {str(room_id): name for name, room_id in self._controller.rooms.items()}
        names: list[str] = []
        for segment_id in segment_ids:
            if (name := names_by_id.get(segment_id)) is None:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="unknown_segment",
                    translation_placeholders={"segment": segment_id},
                )
            names.append(name)
        await self._controller.async_clean_rooms(names)

    @callback
    def _async_check_segments_changed(self) -> None:
        """Meldet geänderte Raum-IDs, damit die Bereiche neu zugeordnet werden.

        Verglichen werden nur die IDs: die Zuordnung hängt an der ID, eine
        Umbenennung lässt sie gültig.
        """
        if self.registry_entry is None:
            return
        last_seen = self.last_seen_segments
        if last_seen is None:
            return
        current = {segment.id for segment in self._segments()}
        if {segment.id for segment in last_seen} != current:
            self.async_create_segments_issue()
        else:
            # Eine frühere Instanz kann die Meldung erzeugt haben (z. B. Raum
            # angelernt und wieder entfernt). Core löscht sie nur aus der
            # Instanz, die sie erzeugt hat.
            ir.async_delete_issue(
                self.hass,
                VACUUM_DOMAIN,
                f"{ISSUE_SEGMENTS_CHANGED}_{self.registry_entry.id}",
            )
