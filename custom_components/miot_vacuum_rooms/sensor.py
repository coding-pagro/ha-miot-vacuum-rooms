"""Sensoren: Problem, Räume im aktuellen Lauf, Wartung und Ergebnis des letzten Laufs."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    HassJob,
    HomeAssistant,
    callback,
)
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
)
from homeassistant.helpers.restore_state import RestoredExtraData, RestoreEntity
from homeassistant.util import dt as dt_util

from .const import (
    CURRENT_ROOMS_IDLE,
    CURRENT_ROOMS_WHOLE_FLOOR,
    LAST_RUN_CODES,
    LAST_RUN_NO_MESSAGE,
    LAST_RUN_OPTIONS,
    LAST_RUN_WINDOW_SECONDS,
    MAINTENANCE_CODE_RANGE,
    MAINTENANCE_CODES,
    MAINTENANCE_NONE,
    MAINTENANCE_OPTIONS,
    MAINTENANCE_UNKNOWN,
    PROBLEM_OPTIONS,
    TASK_IDLE,
)
from .controller import MiotVacuumConfigEntry, VacuumController
from .run_tracker import RunOutcome, RunTracker, parse_time
from .source_feed import SourceChange
from .util import describe_current_rooms

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MiotVacuumConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    controller = entry.runtime_data
    entities: list[SensorEntity] = [
        ProblemSensor(controller),
        CurrentRoomsSensor(controller),
    ]
    if controller.entity_id("prop_message") is not None:
        entities.append(MaintenanceSensor(controller))
    if controller.entity_id("event_message") is not None:
        entities.append(LastRunSensor(controller))
    async_add_entities(entities)


class ProblemSensor(SensorEntity):
    """"none" ohne Fehler, sonst der übersetzte Text zum Fehlercode."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "problem"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = PROBLEM_OPTIONS
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, controller: VacuumController) -> None:
        self._controller = controller
        self._attr_unique_id = f"{controller.entry.entry_id}_problem"
        self._attr_device_info = controller.device_info

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._update()
        tracked = [
            entity_id
            for role in (
                "prop_error",
                "prop_station_error",
                "prop_clean_water",
                "prop_drain_water",
            )
            if (entity_id := self._controller.entity_id(role)) is not None
        ]
        if tracked:
            self.async_on_remove(
                async_track_state_change_event(self.hass, tracked, self._changed)
            )

    @callback
    def _changed(self, event: Event) -> None:
        self._update()
        self.async_write_ha_state()

    def _update(self) -> None:
        problem = self._controller.problem
        self._attr_available = problem is not None
        if problem is None:
            self._attr_native_value = None
            self._attr_extra_state_attributes = {}
            return
        key, robot, station = problem
        self._attr_native_value = key
        self._attr_extra_state_attributes = {
            "robot_error_code": robot,
            "station_error_code": station,
            "fresh_water_tank": self._controller.state("prop_clean_water"),
            "dirty_water_tank": self._controller.state("prop_drain_water"),
        }


class CurrentRoomsSensor(SensorEntity):
    """Räume des aktuellen Laufs aus clean-values (p_17_34) als Raumnamen.

    "idle" zwischen den Läufen, "whole_floor" beim ganzen Stockwerk, sonst die
    Namen mit ", " verbunden. Die Raumtabelle gilt ab dem Neuladen des Eintrags.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "current_rooms"

    def __init__(self, controller: VacuumController) -> None:
        self._controller = controller
        self._attr_unique_id = f"{controller.entry.entry_id}_current_rooms"
        self._attr_device_info = controller.device_info

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._update()
        if (entity_id := self._controller.entity_id("prop_values")) is not None:
            self.async_on_remove(
                async_track_state_change_event(self.hass, entity_id, self._changed)
            )

    @callback
    def _changed(self, event: Event) -> None:
        self._update()
        self.async_write_ha_state()

    def _update(self) -> None:
        state = self._controller.state("prop_values")
        self._attr_available = state not in (None, "unavailable")
        if not self._attr_available:
            self._attr_native_value = None
            self._attr_extra_state_attributes = {}
            return
        value, room_ids, names = describe_current_rooms(
            state,
            self._controller.rooms,
            idle=CURRENT_ROOMS_IDLE,
            whole_floor=CURRENT_ROOMS_WHOLE_FLOOR,
        )
        self._attr_native_value = value
        self._attr_extra_state_attributes = {"room_ids": room_ids, "rooms": names}


class MaintenanceSensor(SensorEntity):
    """Anstehender Wartungshinweis aus message (p_17_36), "none" ohne Hinweis."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "maintenance"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = MAINTENANCE_OPTIONS
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, controller: VacuumController) -> None:
        self._controller = controller
        self._attr_unique_id = f"{controller.entry.entry_id}_maintenance"
        self._attr_device_info = controller.device_info

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._update()
        if (entity_id := self._controller.entity_id("prop_message")) is not None:
            self.async_on_remove(
                async_track_state_change_event(self.hass, entity_id, self._changed)
            )

    @callback
    def _changed(self, event: Event) -> None:
        self._update()
        self.async_write_ha_state()

    def _update(self) -> None:
        code = self._controller.code("prop_message")
        self._attr_available = code is not None
        if code is None:
            self._attr_native_value = None
            self._attr_extra_state_attributes = {}
            return
        if code in MAINTENANCE_CODE_RANGE:
            self._attr_native_value = MAINTENANCE_CODES.get(code, MAINTENANCE_UNKNOWN)
        else:
            self._attr_native_value = MAINTENANCE_NONE
        self._attr_extra_state_attributes = {"code": code}


class LastRunSensor(RestoreEntity, SensorEntity):
    """Wie der letzte Lauf endete, mit Räumen, Dauer und Endzeit.

    Immer verfügbar: Der Wert beschreibt einen vergangenen Lauf und hängt
    nicht davon ab, ob Xiaomi Home gerade erreichbar ist.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "last_run"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = LAST_RUN_OPTIONS

    def __init__(self, controller: VacuumController) -> None:
        self._controller = controller
        self._attr_unique_id = f"{controller.entry.entry_id}_last_run"
        self._attr_device_info = controller.device_info
        self._tracker = RunTracker(
            idle=TASK_IDLE,
            results=LAST_RUN_CODES,
            no_message=LAST_RUN_NO_MESSAGE,
            window=timedelta(seconds=LAST_RUN_WINDOW_SECONDS),
        )
        self._last: RunOutcome | None = None
        # Beendeter Lauf, für den gerade die Wartezeit läuft
        self._timed: RunOutcome | None = None
        self._cancel_timer: CALLBACK_TYPE | None = None
        self._ready = False

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        stored = await self.async_get_last_extra_data()
        self._restore(stored.as_dict() if stored else {})
        self.async_on_remove(self._stop_timer)
        # Erst alles seit dem Laden nachholen, dann entscheiden, ob die Wartezeit
        # um ist: Die Meldung kann inzwischen rechtzeitig gekommen sein. Den
        # Zustand schreibt Home Assistant danach, ohne Zwischenstände.
        self.async_on_remove(self._controller.feed.async_subscribe(self._changed))
        self._finished(self._tracker.overdue(dt_util.utcnow()))
        self._update()
        self._ready = True

    @property
    def extra_restore_state_data(self) -> RestoredExtraData:
        """Letztes Ergebnis, wartender und offener Lauf."""
        waiting, open_run = self._tracker.ended, self._tracker.open_run
        unclear_until = self._tracker.unclear_until
        return RestoredExtraData(
            {
                "last_run": self._last.as_dict() if self._last else None,
                "waiting": waiting.as_dict() if waiting else None,
                "unclear_until": unclear_until.isoformat() if unclear_until else None,
                "open_run": (
                    {"values": open_run[0], "full": open_run[1]} if open_run else None
                ),
            }
        )

    def _restore(self, data: dict[str, Any]) -> None:
        self._last = RunOutcome.from_dict(data.get("last_run"), LAST_RUN_OPTIONS)
        open_run = None
        if isinstance(stored := data.get("open_run"), dict):
            values = stored.get("values")
            open_run = (
                values if isinstance(values, str) else None,
                stored.get("full") is True,
            )
        waiting = RunOutcome.from_dict(data.get("waiting"), LAST_RUN_OPTIONS)
        self._tracker.resume(
            self._controller.feed.started,
            open_run,
            waiting,
            parse_time(data.get("unclear_until")),
        )

    @callback
    def _changed(self, change: SourceChange) -> None:
        tracker = self._tracker
        outcomes: list[RunOutcome] = []
        if change.role == "prop_values":
            tracker.values(change.state)
        elif change.role == "prop_task":
            outcomes = tracker.task(change.state, change.when)
        else:
            available = change.state not in (None, "unavailable")
            outcomes = tracker.messages(available, change.when)
            if change.code is not None:
                outcomes += tracker.code(change.code, change.when)
        self._finished(outcomes)

    @callback
    def _expired(self, now: datetime) -> None:
        self._cancel_timer = None
        self._finished(self._tracker.expire())

    def _finished(self, outcomes: list[RunOutcome]) -> None:
        self._sync_timer()
        if outcomes:
            self._last = outcomes[-1]
            self._update()
            if self._ready:
                self.async_write_ha_state()

    def _update(self) -> None:
        last = self._last
        _, room_ids, names = describe_current_rooms(
            last.values if last else None, self._controller.rooms
        )
        self._attr_native_value = last.result if last else None
        self._attr_extra_state_attributes = {
            "rooms": names,
            "room_ids": room_ids,
            "whole_floor": last.whole_floor if last else None,
            "duration_seconds": last.duration if last else None,
            "ended": last.ended.isoformat() if last and last.ended else None,
        }

    def _sync_timer(self) -> None:
        """Die Uhr gehört immer zu genau dem Lauf, der gerade wartet."""
        waiting = self._tracker.ended
        if waiting is self._timed:
            return
        self._stop_timer()
        if waiting is not None and waiting.ended is not None:
            self._timed = waiting
            # Nach einem Neuladen ist ein Teil der Wartezeit schon um
            passed = (dt_util.utcnow() - waiting.ended).total_seconds()
            self._cancel_timer = async_call_later(
                self.hass,
                min(max(LAST_RUN_WINDOW_SECONDS - passed, 0), LAST_RUN_WINDOW_SECONDS),
                # Beim Beenden nicht abwarten: Der wartende Lauf ist gespeichert
                HassJob(self._expired, cancel_on_shutdown=True),
            )

    @callback
    def _stop_timer(self) -> None:
        self._timed = None
        if self._cancel_timer is not None:
            self._cancel_timer()
            self._cancel_timer = None
