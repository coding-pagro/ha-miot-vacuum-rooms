"""Änderungen der Quellen, für alle Entitäten in derselben Reihenfolge.

Die Entitäten "Meldung" und "Ergebnis des letzten Laufs" werden beim Laden
nacheinander eingerichtet. Was dazwischen passiert, zeichnet SourceFeed ab dem
Laden auf und spielt es jeder Entität bei der Anmeldung vor.

Hier wird auch entschieden, welche Meldung neu ist: Der Zustand der Quelle
(e_17_3) ist der Zeitstempel der letzten Meldung, der Code steht im Attribut
"push-code". Nach einem Ausfall, Neuladen oder Neustart zeigt Xiaomi Home
wieder die alte Meldung (am Gerät beobachtet), sie ist nicht neu.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta

from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util import dt as dt_util

from .const import ATTR_PUSH_CODE
from .util import parse_code

MESSAGE_ROLE = "event_message"
_MILLISECOND = timedelta(milliseconds=1)


@dataclass(frozen=True)
class SourceChange:
    """Neuer Zustand einer Quelle, None wenn sie fehlt. code: neue Meldung."""

    role: str
    state: str | None
    when: datetime
    code: int | None = None


def _timestamp(state: State | None) -> datetime | None:
    """Der Zeitstempel der letzten Meldung, None wenn keiner lesbar ist."""
    if state is None:
        return None
    try:
        timestamp = dt_util.parse_datetime(state.state)
    except ValueError:  # richtige Form, aber z. B. Monat 13
        return None
    return None if timestamp is None else dt_util.as_utc(timestamp)


class SourceFeed:
    """Verfolgt die Quellen, beginnend mit ihrem Zustand beim Laden.

    sources: Rolle -> Entitäts-ID. Die Anfangszustände kommen in dieser
    Reihenfolge.
    """

    def __init__(self, hass: HomeAssistant, sources: Mapping[str, str]) -> None:
        now = self.started = dt_util.utcnow()
        self._roles = {entity_id: role for role, entity_id in sources.items()}
        # Zeitstempel der neuesten Meldung. Die Zustände haben nur Millisekunden.
        self._newest = now.replace(microsecond=now.microsecond // 1000 * 1000)
        self._seen: set[tuple[datetime, int]] = set()  # ab _newest
        self._listeners: list[Callable[[SourceChange], None]] = []
        self._recorded: list[SourceChange] | None = []
        for role, entity_id in sources.items():
            state = hass.states.get(entity_id)
            if role == MESSAGE_ROLE:
                self._new_code(state, now)  # steht schon da, ist also nicht neu
                if _timestamp(state) is None:
                    # Welche Meldung zuletzt da war, ist unbekannt. Sie kann aus
                    # der Millisekunde des Ladens sein, also erst ab der nächsten.
                    self._newest += _MILLISECOND
            self._recorded.append(
                SourceChange(role, state.state if state else None, now)
            )
        self._unsub = async_track_state_change_event(
            hass, list(self._roles), self._changed
        )

    @callback
    def async_subscribe(
        self, action: Callable[[SourceChange], None]
    ) -> CALLBACK_TYPE:
        """Ruft action für alles seit dem Laden auf und für jede weitere Änderung."""
        for change in self._recorded or ():
            action(change)
        self._listeners.append(action)

        @callback
        def _remove() -> None:
            self._listeners.remove(action)

        return _remove

    @callback
    def async_stop_recording(self) -> None:
        """Alle Entitäten sind eingerichtet, ab jetzt genügt das Weitergeben."""
        self._recorded = None

    @callback
    def async_stop(self) -> None:
        self._unsub()

    @callback
    def _changed(self, event: Event[EventStateChangedData]) -> None:
        role = self._roles[event.data["entity_id"]]
        state = event.data["new_state"]
        change = SourceChange(
            role,
            state.state if state else None,
            event.time_fired,
            self._new_code(state, event.time_fired) if role == MESSAGE_ROLE else None,
        )
        if self._recorded is not None:
            self._recorded.append(change)
        for action in list(self._listeners):
            action(change)

    def _new_code(self, state: State | None, now: datetime) -> int | None:
        """Der Code, wenn dieser Zustand eine neue Meldung ist.

        Der Zeitstempel steigt an, außer die Uhr wurde zurückgestellt: Dann liegt
        der bisher neueste in der Zukunft, und jeder andere ist neu. Ein zweiter
        Code mit demselben Zeitstempel zählt: Vor Home Assistant 2026.10 können
        zwei Meldungen in derselben Millisekunde liegen.
        """
        if (timestamp := _timestamp(state)) is None:
            return None
        if timestamp < self._newest <= now + _MILLISECOND:
            return None
        self._newest = timestamp
        self._seen = {entry for entry in self._seen if entry[0] >= timestamp}
        code = parse_code(state.attributes.get(ATTR_PUSH_CODE))
        if code is None or (timestamp, code) in self._seen:
            return None
        self._seen.add((timestamp, code))
        return code
