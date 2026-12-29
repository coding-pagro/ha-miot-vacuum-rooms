"""Steuerlogik: übersetzt Aktionen in Befehle der Xiaomi-Home-Integration."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import contextlib
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.event import async_track_state_change_event

from .const import (
    ATTR_MODE,
    CLEAN_TYPE_AREA,
    CLEAN_TYPE_FULL,
    CLEAN_WATER_LOW,
    CONF_REQUIRE_DOCKED,
    CONF_ROOMS,
    CONF_SOURCES,
    DEFAULT_REQUIRE_DOCKED,
    DOMAIN,
    MODE_CUSTOM,
    OVERRIDE_KEYS,
    PROBLEM_NONE,
    PROBLEM_ROBOT_UNKNOWN,
    PROBLEM_STATION_UNKNOWN,
    ROBOT_ERROR_CODES,
    ROBOT_STATUS_WASHING,
    SELECTS,
    START_ATTEMPTS,
    START_CONFIRM_SECONDS,
    STATION_4502_FRESH_WATER,
    STATION_CODE_WATER,
    STATION_ERROR_CODES,
    TASK_IDLE,
    TASK_PAUSE_SUFFIX,
    WAIT_MODE_SECONDS,
)
from .source_feed import SourceFeed
from .util import (
    build_start_message,
    build_value_message,
    parse_clean_values,
    parse_code,
    resolve_room_ids,
    start_accepted,
)

type MiotVacuumConfigEntry = ConfigEntry[VacuumController]

_LOGGER = logging.getLogger(__name__)
_UNAVAILABLE = (None, "unknown", "unavailable")


async def async_wait_until(
    hass: HomeAssistant,
    entity_ids: list[str],
    condition: Callable[[], bool],
    timeout: float,
    *,
    check_current: bool = True,
) -> bool:
    """Wartet, bis condition wahr ist; geprüft bei jeder Zustandsänderung.

    Mit check_current wird zuerst der aktuelle Zustand geprüft, nachdem der
    Listener registriert ist, damit keine Änderung zwischen Senden und Warten
    verloren geht. Gibt False bei Zeitüberschreitung zurück.
    """
    future: asyncio.Future[None] = hass.loop.create_future()

    @callback
    def _changed(event: Event) -> None:
        if not future.done() and condition():
            future.set_result(None)

    unsub = async_track_state_change_event(hass, entity_ids, _changed)
    try:
        if check_current and condition():
            return True
        async with asyncio.timeout(timeout):
            await future
        return True
    except TimeoutError:
        return False
    finally:
        unsub()


async def async_wait_for_state(
    hass: HomeAssistant,
    entity_id: str,
    predicate: Callable[[str], bool],
    timeout: float,
    *,
    check_current: bool = True,
) -> str | None:
    """Wartet, bis der Zustand der Entität das Prädikat erfüllt.

    Gibt den passenden Zustand zurück oder None bei Zeitüberschreitung.
    Mit check_current=False zählen nur neue Zustandswechsel.
    """

    def _matches() -> bool:
        state = hass.states.get(entity_id)
        return state is not None and predicate(state.state)

    if not await async_wait_until(
        hass, [entity_id], _matches, timeout, check_current=check_current
    ):
        return None
    state = hass.states.get(entity_id)
    return state.state if state else None


class VacuumController:
    """Kapselt alle Befehle an einen Saugroboter."""

    def __init__(self, hass: HomeAssistant, entry: MiotVacuumConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Xiaomi Home (MIoT)",
            model="Vacuum Rooms",
            entry_type=DeviceEntryType.SERVICE,
        )
        # Schalter "Raumeinstellungen der App verwenden"; der Schalter stellt
        # seinen letzten Zustand beim Start wieder her (nicht in den Optionen,
        # sonst würde jedes Umschalten den Eintrag neu laden).
        self.use_app_room_settings: bool = True
        # Zuletzt gesetzte Werte der Optionen ohne Sensor (Nässe) und die
        # Auswahlfelder, die Änderungen daran erfahren wollen.
        self._remembered_options: dict[str, str] = {}
        self._option_listeners: dict[str, list[Callable[[], None]]] = {}
        # Warteschlange der Starts: jeder Aufruf läuft in einer eigenen Task
        # (_jobs) und hält das Lock von der Bereitschaftsprüfung bis zum Ende
        # der Startverifikation. _active_start ist die Task, die gerade startet
        # (nach dem Warten), nur sie brechen Stopp und Pause ab.
        self._start_lock = asyncio.Lock()
        self._jobs: set[asyncio.Task[None]] = set()
        self._shutdown_jobs: set[asyncio.Task[None]] = set()
        self._sent_jobs: set[asyncio.Task[None]] = set()
        self._active_start: asyncio.Task[None] | None = None
        self._unloaded = False
        # Quellen der Entitäten "Meldung" und "Ergebnis des letzten Laufs".
        # Der Auftragsstatus steht am Ende, er braucht die anderen Werte.
        self.feed = SourceFeed(
            hass,
            {
                role: entity_id
                for role in ("prop_values", "event_message", "prop_task")
                if (entity_id := self.entity_id(role)) is not None
            },
        )

    @property
    def start_in_progress(self) -> bool:
        task = self._active_start
        return task is not None and not task.done()

    @property
    def _start_busy(self) -> bool:
        """Ein Start läuft oder ein Aufruf wartet auf seinen Start."""
        return any(not job.done() for job in self._jobs)

    @callback
    def async_cancel_start(self) -> None:
        """Bricht einen laufenden Startvorgang ab (Stopp, Pause).

        Abgebrochen wird nur die eigene Start-Task, nie die des Aufrufers
        (Automation, Skript, Dienstaufruf). Der Aufrufer bekommt dann den
        Fehler start_cancelled. Aufrufe, die noch warten, bleiben in der
        Warteschlange.
        """
        if self.start_in_progress:
            assert self._active_start is not None
            self._active_start.cancel()

    @callback
    def async_shutdown(self) -> None:
        """Bricht beim Entladen alle Starts ab, auch wartende.

        Wer noch wartet oder den Modus umschaltet, bekommt wait_cancelled und
        sendet keinen Start. Ist der Start schon gesendet, gilt start_cancelled.
        """
        self._unloaded = True
        for job in list(self._jobs):
            self._shutdown_jobs.add(job)
            job.cancel()

    @callback
    def async_reopen(self) -> None:
        """Nimmt nach einem gescheiterten Entladen wieder Starts an."""
        self._unloaded = False

    def _check_no_start(self) -> None:
        if self.start_in_progress:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="start_in_progress"
            )

    def _busy_error(self) -> ServiceValidationError:
        key = "start_in_progress" if self.start_in_progress else "start_busy"
        return ServiceValidationError(translation_domain=DOMAIN, translation_key=key)

    def _check_not_unloaded(self, task: asyncio.Task[None] | None = None) -> None:
        if self._unloaded or (task is not None and task in self._shutdown_jobs):
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="wait_cancelled"
            )

    @callback
    def _on_job_done(self, finished: asyncio.Task[None]) -> None:
        self._jobs.discard(finished)
        if self._active_start is finished:
            self._active_start = None

    @staticmethod
    def _consume_exception(finished: asyncio.Task[None]) -> None:
        if not finished.cancelled():
            finished.exception()

    async def _async_run_start(
        self,
        clean_type: int,
        room_ids: list[int] | None,
        wait: float,
        overrides: dict[str, str],
    ) -> None:
        """Führt einen Start in einer eigenen Task aus, eingereiht ins Lock.

        Mit wait = 0 wird abgelehnt, wenn ein anderer Start läuft oder wartet.
        Wird der Aufrufer abgebrochen, endet auch der Start; wird der Start
        abgebrochen (async_cancel_start), erhält der Aufrufer einen
        HomeAssistantError statt CancelledError.
        """
        if wait <= 0 and self._start_busy:
            raise self._busy_error()
        self._check_not_unloaded()
        task = self.hass.async_create_task(
            self._async_job(clean_type, room_ids, wait, overrides),
            f"{DOMAIN} start",
        )
        self._jobs.add(task)
        if wait <= 0 and self._active_start is None:
            self._active_start = task
        task.add_done_callback(self._on_job_done)
        try:
            await asyncio.wait([task])
        except asyncio.CancelledError:
            task.cancel()
            # Wartende Jobs haben nur lokale asyncio-Waits und geben Lock und
            # Listener sofort frei; laufende Starts könnten in notify hängen.
            if task is not self._active_start:
                with contextlib.suppress(asyncio.CancelledError):
                    await asyncio.wait([task])
            if task.done():
                self._on_job_done(task)
                self._consume_exception(task)
                self._shutdown_jobs.discard(task)
                self._sent_jobs.discard(task)
            else:

                def _cleanup(finished: asyncio.Task[None]) -> None:
                    self._consume_exception(finished)
                    self._shutdown_jobs.discard(finished)
                    self._sent_jobs.discard(finished)

                task.add_done_callback(_cleanup)
            raise
        try:
            if task.cancelled():
                key = (
                    "wait_cancelled"
                    if task in self._shutdown_jobs and task not in self._sent_jobs
                    else "start_cancelled"
                )
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key=key
                )
            task.result()
        finally:
            self._shutdown_jobs.discard(task)
            self._sent_jobs.discard(task)

    async def _async_job(
        self,
        clean_type: int,
        room_ids: list[int] | None,
        wait: float,
        overrides: dict[str, str],
    ) -> None:
        """Wartet auf Lock und Bereitschaft (eine Frist), dann der Start."""
        loop = self.hass.loop
        deadline = loop.time() + wait
        current = asyncio.current_task()
        assert current is not None
        if wait > 0:
            try:
                async with asyncio.timeout_at(deadline):
                    await self._start_lock.acquire()
            except TimeoutError:
                raise self._wait_timeout(wait, queued=True) from None
        else:
            try:
                async with asyncio.timeout(0):
                    await self._start_lock.acquire()
            except TimeoutError:
                # Diese Task ist schon als aktiver Start markiert; ein anderer
                # Job läuft hier nicht mehr, nur das Lock ist noch belegt.
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="start_busy"
                ) from None
        try:
            # Schleife: der Zustand kann sich zwischen der Meldung und dem
            # Weiterlaufen dieser Task noch einmal ändern.
            while wait > 0 and not self._is_ready():
                if not await async_wait_until(
                    self.hass,
                    [
                        entity_id
                        for role in ("vacuum", "prop_task")
                        if (entity_id := self.entity_id(role)) is not None
                    ],
                    self._is_ready,
                    max(0.0, deadline - loop.time()),
                ):
                    raise self._wait_timeout(wait)
            self._active_start = current
            self._check_ready()
            if overrides:
                await self._async_apply_overrides(overrides)
            elif room_ids is not None:
                if self.use_app_room_settings:
                    await self._async_ensure_option(ATTR_MODE, MODE_CUSTOM)
                else:
                    self._check_global_mode()
            self._check_not_unloaded(current)
            self._sent_jobs.add(current)
            await self._async_start_verified(clean_type, room_ids)
        finally:
            if self._active_start is current:
                self._active_start = None
            self._start_lock.release()

    def _is_ready(self) -> bool:
        try:
            self._check_ready()
        except ServiceValidationError:
            return False
        return True

    def _wait_timeout(
        self, wait: float, *, queued: bool = False
    ) -> HomeAssistantError:
        reason = f"{self.state('vacuum')}, {self.state('prop_task')}"
        return HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="wait_queue_timeout" if queued else "wait_timeout",
            translation_placeholders={"seconds": str(int(wait)), "reason": reason},
        )

    # --- Konfiguration -------------------------------------------------

    @property
    def rooms(self) -> dict[str, int]:
        raw = self.entry.options.get(CONF_ROOMS, {})
        return {str(name): int(room_id) for name, room_id in raw.items()}

    @property
    def require_docked(self) -> bool:
        return bool(
            self.entry.options.get(CONF_REQUIRE_DOCKED, DEFAULT_REQUIRE_DOCKED)
        )

    # --- Zugriff auf die Quell-Entitäten --------------------------------

    def entity_id(self, role: str) -> str | None:
        """Aktuelle Entitäts-ID einer Rolle (folgt Umbenennungen)."""
        registry_id = self.entry.data[CONF_SOURCES].get(role)
        if registry_id is None:
            return None
        registry_entry = er.async_get(self.hass).async_get(registry_id)
        return registry_entry.entity_id if registry_entry else None

    def _require_entity_id(self, role: str) -> str:
        entity_id = self.entity_id(role)
        if entity_id is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="source_missing",
                translation_placeholders={"role": role},
            )
        return entity_id

    def state(self, role: str) -> str | None:
        entity_id = self.entity_id(role)
        if entity_id is None:
            return None
        state = self.hass.states.get(entity_id)
        return state.state if state else None

    # --- Befehle --------------------------------------------------------

    async def async_send(self, role: str, message: str) -> None:
        """Schickt eine Nachricht an eine notify-Entität der Xiaomi-Integration."""
        await self.hass.services.async_call(
            "notify",
            "send_message",
            {"entity_id": self._require_entity_id(role), "message": message},
            blocking=True,
        )

    async def async_vacuum_command(self, service: str) -> None:
        """Reicht start, pause, stop oder return_to_base an den Quell-Roboter durch.

        start wird während eines laufenden Startvorgangs abgelehnt. Die übrigen
        Befehle brechen ihn ab, sonst würde er den Start erneut senden, sobald
        der Status wieder Idle ist.
        """
        if service == "start":
            self._check_no_start()
        else:
            self.async_cancel_start()
        await self.hass.services.async_call(
            "vacuum",
            service,
            {"entity_id": self._require_entity_id("vacuum")},
            blocking=True,
        )

    async def async_stop_job(self) -> None:
        """Beendet den offenen Auftrag mit stop-clean (a_17_3).

        Der Stopp des Xiaomi-Saugroboters (stop-sweeping, 2.2) wirkt in der
        Station nicht: ein pausierter Auftrag bleibt offen. stop-clean beendet
        ihn (am Gerät bestätigt für "Area Pause"). Die Taste dafür legt Xiaomi
        Home an; ist sie deaktiviert, hat sie keinen Zustand.
        """
        self.async_cancel_start()
        entity_id = self.entity_id("act_stop_clean")
        state = self.hass.states.get(entity_id) if entity_id else None
        if state is None or state.state == "unavailable":
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="stop_clean_unavailable",
                translation_placeholders={
                    "entity_id": entity_id or "button.…_stop_clean_a_17_3"
                },
            )
        await self.hass.services.async_call(
            "button", "press", {"entity_id": entity_id}, blocking=True
        )

    async def async_set_option(self, key: str, option: str) -> None:
        """Setzt Modus, Saugleistung, Nässe, Durchgänge oder Routenpräferenz."""
        spec = SELECTS[key]
        value = spec["options"][option][0]
        await self.async_send(spec["action"], build_value_message(value))
        if spec["sensor"] is None:
            self._remembered_options[key] = option
            for listener in list(self._option_listeners.get(key, ())):
                listener()

    def remembered_option(self, key: str) -> str | None:
        """Zuletzt gesetzter Wert einer Option ohne Sensor."""
        return self._remembered_options.get(key)

    @callback
    def async_restore_option(self, key: str, option: str) -> None:
        """Übernimmt einen wiederhergestellten Wert, falls noch keiner gesetzt ist."""
        self._remembered_options.setdefault(key, option)

    @callback
    def async_listen_option(
        self, key: str, listener: Callable[[], None]
    ) -> CALLBACK_TYPE:
        """Ruft listener auf, wenn eine Option ohne Sensor gesetzt wird."""
        listeners = self._option_listeners.setdefault(key, [])
        listeners.append(listener)

        @callback
        def _remove() -> None:
            listeners.remove(listener)

        return _remove

    def _check_ready(self) -> None:
        state = self.state("vacuum")
        if state in _UNAVAILABLE:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="vacuum_unavailable"
            )
        if not self.require_docked:
            return
        if state != "docked":
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="not_docked",
                translation_placeholders={"state": str(state)},
            )
        # "docked" kommt auch mitten im Auftrag (Mopp waschen). Nur ein
        # Auftragsstatus "Idle" heißt, dass kein Auftrag offen ist.
        if self.job_pending:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="job_pending",
                translation_placeholders={"status": str(self.state("prop_task"))},
            )

    @property
    def job_pending(self) -> bool:
        """Ein Auftrag läuft oder ist pausiert (Status bekannt und nicht Idle)."""
        task = self.state("prop_task")
        return task not in _UNAVAILABLE and task not in TASK_IDLE

    @property
    def job_paused(self) -> bool:
        task = self.state("prop_task")
        return task is not None and task.endswith(TASK_PAUSE_SUFFIX)

    @property
    def pads_washing(self) -> bool:
        """Der Roboter wäscht den Mopp (optionale Rolle, sonst immer False).

        Dabei steht der Auftragsstatus auf "... Pause", der Auftrag läuft aber.
        job_paused bleibt der rohe Auftragsstatus (Startsperre, Diagnose).
        """
        return self.state("prop_robot_status") in ROBOT_STATUS_WASHING

    def code(self, role: str) -> int | None:
        """Zahlencode einer Rolle, None ohne lesbaren Wert."""
        return parse_code(self.state(role))

    @property
    def problem(self) -> tuple[str, int | None, int | None] | None:
        """Aktuelles Problem als (Schlüssel, Roboter-Code, Stations-Code).

        Ein aktiver Fehlercode wird auch dann gemeldet, wenn die andere Quelle
        nicht verfügbar ist. Ohne aktiven Fehler liefert fehlende oder nicht
        verfügbare Quelle None. Schlüssel "none" heißt: beide Codes sind 0.
        """
        robot = self.code("prop_error")
        station = self.code("prop_station_error")
        if robot:
            return ROBOT_ERROR_CODES.get(robot, PROBLEM_ROBOT_UNKNOWN), robot, station
        if station:
            key = STATION_ERROR_CODES.get(station, PROBLEM_STATION_UNKNOWN)
            if (
                station == STATION_CODE_WATER
                and self.state("prop_clean_water") in CLEAN_WATER_LOW
            ):
                key = STATION_4502_FRESH_WATER
            return key, robot, station
        if robot is None or station is None:
            return None
        return PROBLEM_NONE, robot, station

    def _option_reached(self, key: str, option: str) -> bool:
        """Der Sensor meldet die Option schon (ohne Sensor immer False)."""
        sensor_role = SELECTS[key]["sensor"]
        return (
            sensor_role is not None
            and self.state(sensor_role) == SELECTS[key]["options"][option][1]
        )

    def _check_option_command(self, key: str, option: str) -> None:
        """Lehnt ab, wenn der Befehl für eine nötige Option nicht ankäme.

        Home Assistant überspringt nicht verfügbare und deaktivierte
        notify-Entitäten nur mit einer Warnung im Log. Eine aktive Entität ohne
        Zustand gilt wie bei den Auswahlfeldern als verfügbar.
        """
        if self._option_reached(key, option):
            return
        action_role = SELECTS[key]["action"]
        entity_id = self._require_entity_id(action_role)
        registry_entry = er.async_get(self.hass).async_get(entity_id)
        if self.state(action_role) == "unavailable" or (
            registry_entry is not None and registry_entry.disabled_by is not None
        ):
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="option_unavailable",
                translation_placeholders={"option": key, "entity_id": entity_id},
            )

    async def _async_ensure_option(self, key: str, option: str) -> None:
        """Setzt eine Option, falls nötig, und wartet auf die Bestätigung.

        Ohne Sensor (Nässe) wird immer gesendet und nicht gewartet.
        """
        sensor_role = SELECTS[key]["sensor"]
        if sensor_role is None:
            await self.async_set_option(key, option)
            return
        if self._option_reached(key, option):
            return
        target = SELECTS[key]["options"][option][1]
        sensor_entity = self._require_entity_id(sensor_role)
        await self.async_set_option(key, option)
        reached = await async_wait_for_state(
            self.hass,
            sensor_entity,
            lambda value: value == target,
            WAIT_MODE_SECONDS,
        )
        if reached is not None:
            return
        if key == ATTR_MODE and option == MODE_CUSTOM:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="mode_timeout"
            )
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="option_timeout",
            translation_placeholders={"option": key, "value": option},
        )

    @staticmethod
    def _validate_overrides(
        overrides: dict[str, str] | None, *, allow_custom: bool
    ) -> dict[str, str]:
        """Prüft, was nicht vom Roboter abhängt, und ordnet nach OVERRIDE_KEYS."""
        if not overrides:
            return {}
        for key, option in overrides.items():
            if (
                key not in OVERRIDE_KEYS
                or not isinstance(option, str)
                or option not in SELECTS[key]["options"]
            ):
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="invalid_override",
                    translation_placeholders={
                        "option": str(key),
                        "value": str(option),
                    },
                )
        if overrides.get(ATTR_MODE) == MODE_CUSTOM:
            if not allow_custom:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="custom_mode_not_allowed_for_floor",
                )
            if len(overrides) > 1:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="custom_mode_with_overrides",
                )
        return {key: overrides[key] for key in OVERRIDE_KEYS if key in overrides}

    async def _async_apply_overrides(self, overrides: dict[str, str]) -> None:
        """Setzt die Einstellungen für diesen Lauf (geprüft und geordnet).

        use_app_room_settings bleibt unverändert, die Werte bleiben danach im
        Roboter stehen. Im Modus Personalisieren wären globale Werte ohne
        Wirkung, deshalb muss der Modus dann mit angegeben sein.
        """
        if (
            ATTR_MODE not in overrides
            and self.state("prop_mode") == SELECTS["mode"]["options"][MODE_CUSTOM][1]
        ):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="overrides_require_mode"
            )
        # Erst alle Befehle prüfen, damit bei einem Ausfall nichts gesendet
        # wird, dann jeden noch einmal: bis dahin kann er ausgefallen sein.
        for key, option in overrides.items():
            self._check_option_command(key, option)
        for key, option in overrides.items():
            self._check_option_command(key, option)
            await self._async_ensure_option(key, option)
            # Die Bestätigungen können dauern, inzwischen kann z. B. in der App
            # ein anderer Auftrag gestartet worden sein.
            self._check_ready()

    def _check_global_mode(self) -> None:
        """Ohne Raumeinstellungen der App darf der Modus nicht Personalisieren sein."""
        if self.state("prop_mode") == SELECTS["mode"]["options"][MODE_CUSTOM][1]:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="custom_mode_with_global_settings",
            )

    async def async_clean_rooms(
        self,
        names: list[str],
        wait: float = 0,
        overrides: dict[str, str] | None = None,
    ) -> None:
        """Startet die Reinigung der genannten Räume.

        Mit use_app_room_settings (Standard) im Modus Personalisieren, es gelten
        die Raumeinstellungen der App. Sonst bleibt der globale Modus wie er
        ist. Die Reihenfolge der Namen bestimmt die Reihenfolge der IDs in der
        Liste. Mit wait > 0 wird bis zu wait Sekunden auf die Warteschlange und
        einen bereiten Roboter gewartet. overrides (Schlüssel aus
        OVERRIDE_KEYS) hat für diesen Lauf Vorrang vor use_app_room_settings:
        globale Werte oder nur der Modus Personalisieren.
        """
        settings = self._validate_overrides(overrides, allow_custom=True)
        if not names:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="no_rooms_selected"
            )
        try:
            room_ids = resolve_room_ids(self.rooms, names)
        except KeyError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="unknown_room",
                translation_placeholders={"room": str(err.args[0])},
            ) from err
        await self._async_run_start(CLEAN_TYPE_AREA, room_ids, wait, settings)

    async def async_clean_floor(
        self, wait: float = 0, overrides: dict[str, str] | None = None
    ) -> None:
        """Startet eine Reinigung des ganzen Stockwerks.

        overrides wie bei async_clean_rooms, aber ohne den Modus Personalisieren.

        UNGETESTET: Die Nachricht [1, "[]"] ist aus dem Zustand abgeleitet,
        den die App beim Start meldet (Full Clean, clean-values = []).
        """
        settings = self._validate_overrides(overrides, allow_custom=False)
        await self._async_run_start(CLEAN_TYPE_FULL, None, wait, settings)

    async def _async_start_verified(
        self, clean_type: int, room_ids: list[int] | None
    ) -> None:
        """Sendet den Start und prüft, ob der Roboter ihn übernimmt.

        Die Cloud bestätigt auch Befehle, die der Roboter verwirft. Bleibt die
        Übernahme (Status nicht Idle, bei Räumen passende clean-values) aus,
        wird nach START_CONFIRM_SECONDS erneut gesendet, höchstens
        START_ATTEMPTS-mal. Fehlt ein Sensor, wird einmal gesendet.
        """
        message = build_start_message(clean_type, room_ids)
        task_entity = self.entity_id("prop_task")
        values_entity = self.entity_id("prop_values")
        if (
            task_entity is None
            or values_entity is None
            or self.state("prop_task") in _UNAVAILABLE
            or self.state("prop_values") in _UNAVAILABLE
            # Offener Auftrag (nur ohne Docked-Prüfung möglich): "Status nicht
            # Idle" sagt dann nichts über diesen Start aus.
            or self.job_pending
        ):
            await self.async_send("act_start", message)
            return

        def accepted() -> bool:
            return start_accepted(
                self.state("prop_task"),
                self.state("prop_values"),
                room_ids,
                TASK_IDLE,
            )

        for _ in range(START_ATTEMPTS):
            await self.async_send("act_start", message)
            if await async_wait_until(
                self.hass, [task_entity, values_entity], accepted, START_CONFIRM_SECONDS
            ):
                return
            if self.job_pending:
                # Der Roboter hat einen Auftrag übernommen, nur die Räume
                # stimmen (noch) nicht. Nicht erneut senden, sonst Doppelstart.
                _LOGGER.warning(
                    "Roboter hat den Start übernommen (Status %s), clean-values "
                    "zeigt aber %s statt %s. Kein erneutes Senden.",
                    self.state("prop_task"),
                    self.state("prop_values"),
                    room_ids,
                )
                return
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="start_not_confirmed",
            translation_placeholders={
                "attempts": str(START_ATTEMPTS),
                "seconds": str(START_CONFIRM_SECONDS),
            },
        )

    # --- Räume anlernen -------------------------------------------------

    def _store_rooms(self, rooms: dict[str, int]) -> None:
        self.hass.config_entries.async_update_entry(
            self.entry, options={**self.entry.options, CONF_ROOMS: rooms}
        )

    async def async_learn_room(self, name: str, timeout: float) -> int:
        """Wartet auf einen in der App gestarteten Raum und speichert dessen ID."""
        name = name.strip()
        if not name:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="empty_name"
            )
        values_entity = self._require_entity_id("prop_values")
        reached = await async_wait_for_state(
            self.hass,
            values_entity,
            lambda value: bool(parse_clean_values(value)),
            timeout,
            check_current=False,
        )
        if reached is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="learn_timeout",
                translation_placeholders={"seconds": str(int(timeout))},
            )
        room_ids = parse_clean_values(reached) or []
        if len(room_ids) != 1:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="learn_not_single",
                translation_placeholders={"ids": reached},
            )
        room_id = room_ids[0]
        # Pro ID genau ein Name: ein älterer Name für dieselbe ID wird ersetzt.
        rooms = {n: i for n, i in self.rooms.items() if i != room_id and n != name}
        rooms[name] = room_id
        self._store_rooms(rooms)
        return room_id

    def forget_room(self, name: str) -> None:
        rooms = self.rooms
        if name not in rooms:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="unknown_room",
                translation_placeholders={"room": name},
            )
        del rooms[name]
        self._store_rooms(rooms)
