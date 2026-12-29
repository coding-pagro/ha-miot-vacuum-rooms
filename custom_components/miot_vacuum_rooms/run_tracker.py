"""Lauf-Logik ohne Home Assistant: erkennt Ende und Ergebnis eines Laufs.

Der Auftragsstatus (p_17_9) sagt, ob ein Lauf offen ist, die Meldungen
(Push-Codes) sagen, wie er endete. Beide kommen unabhängig voneinander an:
Am Gerät lag der Push-Code bis zu 80 ms vor und bis zu 35 ms nach "Idle".
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any

_UNAVAILABLE = (None, "", "unknown", "unavailable")
_FULL_PREFIX = "Full"  # Auftragsstatus "Full Clean", "Full Pause"
_WHOLE_FLOOR = "[]"  # clean-values beim ganzen Stockwerk


@dataclass(frozen=True)
class RunOutcome:
    """Ein beendeter Lauf.

    result None: Ende oder Meldung wurde nicht beobachtet.
    duration und ended None: Beginn bzw. Ende wurde nicht beobachtet.
    """

    result: str | None
    values: str | None
    whole_floor: bool
    duration: int | None
    ended: datetime | None

    def as_dict(self) -> dict[str, Any]:
        """Zum Speichern als JSON."""
        return {
            "result": self.result,
            "values": self.values,
            "whole_floor": self.whole_floor,
            "duration": self.duration,
            "ended": self.ended.isoformat() if self.ended else None,
        }

    @classmethod
    def from_dict(cls, data: Any, results: Collection[str]) -> RunOutcome | None:
        """Gegenstück zu as_dict. Unbrauchbare Werte werden einzeln verworfen."""
        if not isinstance(data, dict):
            return None
        result, values, duration = data.get("result"), data.get("values"), data.get("duration")
        return cls(
            result if isinstance(result, str) and result in results else None,
            values if isinstance(values, str) else None,
            data.get("whole_floor") is True,
            duration if type(duration) is int and duration >= 0 else None,
            parse_time(data.get("ended")),
        )


def parse_time(value: Any) -> datetime | None:
    """Gespeicherter Zeitpunkt mit Zeitzone, sonst None."""
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo is not None else None


@dataclass
class _Run:
    """Der offene Lauf."""

    started: datetime | None = None
    values: str | None = None
    full: bool = False
    code: tuple[str, datetime] | None = None  # letzte Meldung: (Ergebnis, Zeit)


class RunTracker:
    """Verfolgt den offenen Lauf und den beendeten, der auf seine Meldung wartet.

    Beide sind getrennt, weil der nächste Lauf schon beginnen kann, bevor die
    Meldung zum vorigen da ist. idle: Auftragsstatus ohne offenen Auftrag.
    results: Push-Code -> Ergebnis. window: So weit dürfen Meldung und Ende
    auseinanderliegen. Abgeschlossene Läufe kommen immer in ihrer Reihenfolge.

    Eine Meldung nennt ihren Lauf nicht. Ein Fenster lang nach jedem Ende kann
    sie zu diesem Lauf gehören, auch wenn er schon eine hatte (sie kann sich
    wiederholen). Dasselbe gilt nach jeder Lücke im Auftragsstatus, denn darin
    kann ein ganzer Lauf liegen. Kommt so mehr als ein Lauf in Frage, bekommt
    sie keiner. Ein Lauf ohne eigene Meldung, in dessen Fenster sie liegt, hat
    dann kein Ergebnis: "ohne Meldung" wäre genauso unbelegt.
    """

    def __init__(
        self,
        *,
        idle: tuple[str, ...],
        results: dict[int, str],
        no_message: str,
        window: timedelta,
    ) -> None:
        self._idle = idle
        self._results = results
        self._no_message = no_message
        self._window = window
        self._now: datetime | None = None  # Zeit des letzten Aufrufs
        self._task: str | None = None
        self._gap = True  # Auftragsstatus unbekannt, auch vor dem ersten Wert
        self._values: str | None = None
        self._run: _Run | None = None
        self._ended: RunOutcome | None = None
        # Letztes Ende oder letzte Rückkehr aus einer Lücke. Ein Fenster lang
        # danach ist eine Meldung für den offenen Lauf nicht eindeutig.
        self._unclear_from: datetime | None = None
        self._ended_unclear_from: datetime | None = None  # dasselbe für _ended
        self._unclear_code: datetime | None = None  # letzte Meldung ohne Zuordnung
        self._messages_available = True
        self._messages_gap: datetime | None = None  # letzter Zeitpunkt ohne Quelle

    @property
    def open_run(self) -> tuple[str | None, bool] | None:
        """(clean-values, ganzes Stockwerk) des offenen Laufs, sonst None."""
        return None if self._run is None else (self._run.values, self._run.full)

    @property
    def ended(self) -> RunOutcome | None:
        """Der beendete Lauf, der noch auf seine Meldung wartet (result None)."""
        return self._ended

    def ended_at(self, now: datetime) -> RunOutcome | None:
        """Wie ended, aber mit Ergebnis, wenn das Fenster now schon vorbei ist."""
        if self._ended is None or now - self._ended.ended <= self._window:
            return self._ended
        return replace(self._ended, result=self._result_without_code())

    def resume(
        self, now: datetime, open_run: tuple[str | None, bool] | None = None
    ) -> None:
        """Beginnt zu beobachten, mit dem offenen Lauf von vor dem Laden.

        Was vor now geschah, ist unbekannt, auch welche Meldungen kamen.
        """
        if open_run is not None:
            self._run = _Run(values=open_run[0], full=open_run[1])
        self._messages_gap = now

    def values(self, state: str | None) -> None:
        """Neuer clean-values-Wert. Vor dem Ende wird er geleert: letzter Wert gilt.

        In einer Lücke kann er schon zu einem anderen Lauf gehören. Dann gilt er
        erst, wenn danach ein Lauf offen ist.
        """
        self._values = state
        if self._run is not None and not self._gap and state not in _UNAVAILABLE:
            self._run.values = state

    def messages(self, available: bool, now: datetime) -> list[RunOutcome]:
        """Verfügbarkeit der Meldungsquelle. Liefert abgelaufene Läufe."""
        done = self._advance(now)
        if not self._messages_available or not available:
            self._messages_gap = now
        self._messages_available = available
        return done

    def task(self, state: str | None, now: datetime) -> list[RunOutcome]:
        """Neuer Auftragsstatus. Liefert die dadurch abgeschlossenen Läufe."""
        done = self._advance(now)
        previous, self._task = self._task, state
        if state in _UNAVAILABLE:
            if not self._gap:
                self._gap = True
                self._values = None  # gilt nicht für einen Lauf nach der Lücke
                if self._run is not None and self._run.code is not None:
                    self._unclear_code = self._run.code[1]
            return done
        lost, self._gap = self._gap, False
        if lost:
            self._unclear_from = self._ended_unclear_from = now
        if state in self._idle:
            return done + self._end(now, lost)
        if self._run is None or lost:
            # Nach einer Lücke kann es ein anderer Lauf sein: nichts übernehmen
            self._run = _Run(started=now if previous in self._idle else None)
        self._run.full = state.startswith(_FULL_PREFIX)
        self.values(self._values)
        return done

    def code(self, code: int, now: datetime) -> list[RunOutcome]:
        """Neue Meldung. Liefert die dadurch abgeschlossenen Läufe."""
        done = self._advance(now)
        if (result := self._results.get(code)) is None:
            return done
        if self._is_unclear(now):
            self._unclear_code = now
        elif self._run is not None:
            self._run.code = (result, now)
        else:
            done.append(self._finish(result))
        return done

    def expire(self) -> list[RunOutcome]:
        """Die Wartezeit ist um: Zum beendeten Lauf kam keine eindeutige Meldung."""
        if self._ended is None:
            return []
        return [self._finish(self._result_without_code())]

    def _result_without_code(self) -> str | None:
        """Ergebnis des wartenden Laufs, wenn ihm keine Meldung sicher gehört."""
        begin = self._ended.ended - self._window
        missed = not self._messages_available or any(
            when is not None and when >= begin
            for when in (self._messages_gap, self._unclear_code)
        )
        return None if missed else self._no_message

    def _advance(self, now: datetime) -> list[RunOutcome]:
        """Schließt den wartenden Lauf ab, wenn sein Fenster schon vorbei ist.

        Der Aufruf von expire kann später kommen als das nächste Ereignis.
        """
        last, self._now = self._now, now
        if last is not None and last - now > self._window:
            # Uhr zurückgestellt: Zeiten von vorher sind nicht mehr vergleichbar,
            # es gilt dasselbe wie nach dem Laden
            done = [] if self._ended is None else [self._finish(None)]
            if self._run is not None:
                self._run.started = self._run.code = None
            self._unclear_from = self._messages_gap = now
            self._unclear_code = None
            return done
        if self._ended is None or now - self._ended.ended <= self._window:
            return []
        return self.expire()

    def _end(self, now: datetime, lost: bool) -> list[RunOutcome]:
        """Kein Auftrag mehr offen. lost: Das Ende lag in einer Lücke."""
        run, self._run = self._run, None
        if run is None:
            return []
        # Der Lauf davor zuerst. Seine Meldung könnte noch kommen.
        done = [] if self._ended is None else [self._finish(None)]
        whole_floor = run.full or run.values == _WHOLE_FLOOR
        if lost:
            return [*done, RunOutcome(None, run.values, whole_floor, None, None)]
        duration = None
        if run.started is not None and now >= run.started:
            duration = round((now - run.started).total_seconds())
        self._ended = RunOutcome(None, run.values, whole_floor, duration, now)
        self._ended_unclear_from, self._unclear_from = self._unclear_from, now
        if run.code is not None and now - run.code[1] <= self._window:
            done.append(self._finish(run.code[0]))
        return done

    def _is_unclear(self, now: datetime) -> bool:
        """Ob eine Meldung keinem Lauf sicher gehört."""
        if self._gap or (self._run is None and self._ended is None):
            return True
        since = self._ended_unclear_from if self._run is None else self._unclear_from
        return since is not None and now - since <= self._window

    def _finish(self, result: str | None) -> RunOutcome:
        ended, self._ended = self._ended, None
        return replace(ended, result=result)
