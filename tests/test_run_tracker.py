"""Tests der Lauf-Logik ohne Home Assistant, Abläufe wie am Gerät beobachtet."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import importlib.util
import json
import pathlib
import sys

import pytest

_PATH = (
    pathlib.Path(__file__).parent.parent
    / "custom_components"
    / "miot_vacuum_rooms"
    / "run_tracker.py"
)
_spec = importlib.util.spec_from_file_location("miot_run_tracker", _PATH)
run_tracker = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = run_tracker  # dataclass sucht dort nach dem Modul
_spec.loader.exec_module(run_tracker)

RunOutcome = run_tracker.RunOutcome

T0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
DONE, NOT_FOUND, NONE = "completed", "area_not_found", "no_message"
AREA, PAUSE, RESUME, IDLE = "Area Clean", "Area Pause", "Area Resume", "Idle"


def at(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


def task(tracker, state, values, now):
    """Erst clean-values, dann der Auftragsstatus, wie am Gerät."""
    tracker.values(values)
    return tracker.task(state, now)


def results(outcomes) -> list[str | None]:
    return [outcome.result for outcome in outcomes]


def new_tracker():
    return run_tracker.RunTracker(
        idle=("Idle", "None"),
        results={1008: DONE, 1014: NOT_FOUND},
        no_message=NONE,
        window=timedelta(seconds=5),
    )


@pytest.fixture
def tracker():
    result = new_tracker()
    assert task(result, IDLE, "", at(-60)) == []
    return result


def start(tracker, values: str = "[4,5]", state: str = AREA, seconds: float = 0) -> None:
    assert task(tracker, state, values, at(seconds)) == []
    assert tracker.open_run is not None


# --- Ergebnis ---


@pytest.mark.parametrize(("code", "result"), [(1008, DONE), (1014, NOT_FOUND)])
def test_code_before_idle(tracker, code, result) -> None:
    start(tracker)
    assert tracker.code(code, at(91.92)) == []
    tracker.values("")  # wird kurz vor Idle geleert
    assert task(tracker, IDLE, "", at(92)) == [
        RunOutcome(result, "[4,5]", False, 92, at(92))
    ]
    assert tracker.open_run is None
    assert tracker.ended is None


@pytest.mark.parametrize(("code", "result"), [(1008, DONE), (1014, NOT_FOUND)])
def test_code_after_idle(tracker, code, result) -> None:
    start(tracker)
    tracker.values("")
    assert task(tracker, IDLE, "", at(92)) == []
    assert tracker.ended == RunOutcome(None, "[4,5]", False, 92, at(92))
    assert tracker.code(code, at(92.035)) == [
        RunOutcome(result, "[4,5]", False, 92, at(92))
    ]
    assert tracker.ended is None
    assert tracker.expire() == []


def test_no_code(tracker) -> None:
    """Von Hand beendet: aus der Pause auf Idle, danach nur ein Wartungshinweis."""
    start(tracker)
    task(tracker, PAUSE, "[4,5]", at(600))
    assert task(tracker, IDLE, "", at(660)) == []
    assert tracker.code(2003, at(660.2)) == []
    assert tracker.expire() == [RunOutcome(NONE, "[4,5]", False, 660, at(660))]


def test_pause_is_no_end_and_counts_as_duration(tracker) -> None:
    start(tracker)
    for seconds, state in ((100, PAUSE), (200, RESUME), (300, PAUSE), (400, RESUME)):
        assert task(tracker, state, "[4,5]", at(seconds)) == []
        assert tracker.open_run is not None
        assert tracker.ended is None
    tracker.code(1008, at(500))
    assert task(tracker, IDLE, "", at(500))[0].duration == 500


@pytest.mark.parametrize(("age", "result"), [(5, DONE), (5.1, NONE)])
def test_code_counts_only_close_to_the_end(tracker, age, result) -> None:
    start(tracker)
    tracker.code(1008, at(100 - age))
    assert results([*task(tracker, IDLE, "", at(100)), *tracker.expire()]) == [result]


def test_code_before_a_pause_does_not_count(tracker) -> None:
    start(tracker)
    tracker.code(1008, at(10))
    task(tracker, PAUSE, "[4,5]", at(20))
    task(tracker, RESUME, "[4,5]", at(30))
    assert task(tracker, IDLE, "", at(60)) == []
    assert results(tracker.expire()) == [NONE]


def test_unchanged_status_is_ignored(tracker) -> None:
    start(tracker)
    tracker.code(1008, at(59))
    assert task(tracker, AREA, "[4,5]", at(59.5)) == []
    assert task(tracker, IDLE, "", at(60)) == [
        RunOutcome(DONE, "[4,5]", False, 60, at(60))
    ]
    assert task(tracker, IDLE, "", at(61)) == []


# --- Zwei Läufe dicht hintereinander ---


def test_code_between_two_runs_is_not_assigned(tracker) -> None:
    """Beendeter und neuer Lauf kommen in Frage: für den ersten "unbekannt"."""
    start(tracker)
    task(tracker, IDLE, "", at(60))
    start(tracker, "[12]", seconds=61)
    assert tracker.code(1014, at(61.1)) == []
    assert task(tracker, IDLE, "", at(161)) == [
        RunOutcome(None, "[4,5]", False, 60, at(60))
    ]
    # Der zweite lief lange weiter, für ihn zählt die Meldung nicht mehr
    assert tracker.expire() == [RunOutcome(NONE, "[12]", False, 100, at(161))]


def _two_runs(tracker, first_end, second_start, second_end) -> list[RunOutcome]:
    """Zwei Läufe ohne Meldung dazwischen. Liefert, was mit dem Ende des zweiten kommt."""
    start(tracker)
    task(tracker, IDLE, "", at(first_end))
    start(tracker, "[12]", seconds=second_start)
    return task(tracker, IDLE, "", at(second_end))


def test_code_between_two_ends_is_not_assigned(tracker) -> None:
    start(tracker)
    task(tracker, IDLE, "", at(60))
    start(tracker, "[12]", seconds=61)
    assert tracker.code(1014, at(62.95)) == []
    assert results(task(tracker, IDLE, "", at(63))) == [None]
    assert tracker.expire() == [RunOutcome(None, "[12]", False, 2, at(63))]


@pytest.mark.parametrize(
    ("code_at", "expected"),
    [
        (62.95, None),  # auch die zweite Meldung kann noch zum ersten Lauf gehören
        (65, None),  # letzter Moment, in dem das möglich ist
        (65.45, NOT_FOUND),
        (65.535, NOT_FOUND),
        (70.6, None),  # zu spät für den zweiten Lauf
    ],
)
def test_clear_code_after_an_unclear_one(tracker, code_at, expected) -> None:
    start(tracker)
    task(tracker, IDLE, "", at(60))
    start(tracker, "[12]", seconds=61)
    done = tracker.code(1008, at(61.1))
    if code_at < 65.5:
        done += tracker.code(1014, at(code_at))
    done += task(tracker, IDLE, "", at(65.5))
    if code_at > 65.5:
        done += tracker.code(1014, at(code_at))
    done += tracker.expire()
    assert done == [
        RunOutcome(None, "[4,5]", False, 60, at(60)),
        RunOutcome(expected, "[12]", False, 4, at(65.5)),
    ]


@pytest.mark.parametrize(
    ("code_at", "expected"),
    [(62.5, None), (65, None), (65.1, DONE), (67, DONE)],
)
def test_code_after_both_ends(tracker, code_at, expected) -> None:
    """Der erste Lauf wartete noch, als der zweite endete."""
    assert _two_runs(tracker, 60, 61, 62) == [
        RunOutcome(None, "[4,5]", False, 60, at(60))
    ]
    done = [*tracker.code(1008, at(code_at)), *tracker.expire()]
    assert done == [RunOutcome(expected, "[12]", False, 1, at(62))]


def test_late_code_of_the_first_and_own_code_of_the_second(tracker) -> None:
    _two_runs(tracker, 60, 61, 62)
    assert tracker.code(1008, at(62.5)) == []
    assert results(tracker.code(1014, at(65.1))) == [NOT_FOUND]


def test_two_runs_without_any_code(tracker) -> None:
    """Beim ersten war das Fenster noch offen, beim zweiten kam sicher nichts."""
    assert results(_two_runs(tracker, 60, 61, 62)) == [None]
    assert results(tracker.expire()) == [NONE]


@pytest.mark.parametrize("first_code", [59.95, 60.03])
@pytest.mark.parametrize(
    ("code_at", "expected"), [(62.03, None), (65, None), (65.1, DONE)]
)
def test_code_of_the_first_run_may_repeat(
    tracker, first_code, code_at, expected
) -> None:
    """Er hat schon ein Ergebnis, dieselbe Meldung kann aber noch einmal kommen."""
    start(tracker)
    done = tracker.code(1008, at(first_code)) if first_code < 60 else []
    done += task(tracker, IDLE, "", at(60))
    done += tracker.code(1008, at(first_code)) if first_code > 60 else []
    assert results(done) == [DONE]
    start(tracker, "[12]", seconds=61)
    assert task(tracker, IDLE, "", at(62)) == []
    assert results([*tracker.code(1008, at(code_at)), *tracker.expire()]) == [expected]


def test_repeated_code_does_not_change_the_result(tracker) -> None:
    start(tracker)
    task(tracker, IDLE, "", at(60))
    assert results(tracker.code(1008, at(60.03))) == [DONE]
    assert tracker.code(1014, at(61)) == []
    assert tracker.expire() == []


def test_unobserved_end_comes_after_the_waiting_run(tracker) -> None:
    """Der ältere Lauf darf den neueren später nicht überschreiben."""
    start(tracker)
    task(tracker, IDLE, "", at(60))
    start(tracker, "[12]", seconds=61)
    task(tracker, "unavailable", None, at(62))
    assert task(tracker, IDLE, "", at(63)) == [
        RunOutcome(None, "[4,5]", False, 60, at(60)),
        RunOutcome(None, "[12]", False, None, None),
    ]
    assert tracker.code(1008, at(63.1)) == []
    assert tracker.expire() == []


@pytest.mark.parametrize(("delay", "first"), [(5, DONE), (5.1, NONE)])
def test_code_after_the_window(tracker, delay, first) -> None:
    """Auch wenn die Uhr noch nicht abgelaufen ist, zählt nur das Fenster."""
    start(tracker)
    task(tracker, IDLE, "", at(60))
    assert results(tracker.code(1008, at(60 + delay))) == [first]


@pytest.mark.parametrize(
    ("code_at", "now", "expected"),
    [(None, 65, None), (None, 65.1, NONE), (61.5, 65.1, None)],
)
def test_ended_at(tracker, code_at, now, expected) -> None:
    """Der Stand zum Speichern, ohne den Lauf abzuschließen."""
    assert tracker.ended_at(at(0)) is None
    start(tracker)
    task(tracker, IDLE, "", at(60))
    if code_at is not None:
        start(tracker, "[12]", seconds=61)
        tracker.code(1008, at(code_at))
    outcome = RunOutcome(expected, "[4,5]", False, 60, at(60))
    assert tracker.ended_at(at(now)) == outcome
    assert tracker.ended is not None


def test_next_run_starts_before_the_late_timer(tracker) -> None:
    start(tracker)
    task(tracker, IDLE, "", at(60))
    assert results(task(tracker, AREA, "[12]", at(65.1))) == [NONE]


def test_unclear_code_does_not_affect_later_runs(tracker) -> None:
    _two_runs(tracker, 60, 61, 62)
    tracker.code(1008, at(62.5))
    assert results(tracker.expire()) == [None]
    start(tracker, seconds=100)
    task(tracker, IDLE, "", at(160))
    assert results(tracker.expire()) == [NONE]


def test_code_after_the_window_belongs_to_the_next_run(tracker) -> None:
    start(tracker)
    task(tracker, IDLE, "", at(60))
    start(tracker, "[12]", seconds=61)
    assert results(tracker.code(1014, at(66))) == [NONE]
    assert results(task(tracker, IDLE, "", at(66.05))) == [NOT_FOUND]


# --- Lücken im Auftragsstatus ---


@pytest.mark.parametrize("gap", [None, "unknown", "unavailable"])
def test_gap_then_run_goes_on(tracker, gap) -> None:
    """Es könnte ein anderer Lauf sein: Ergebnis ja, Dauer nein."""
    start(tracker)
    assert task(tracker, gap, None, at(30)) == []
    assert tracker.open_run is not None
    assert task(tracker, AREA, "[5]", at(90)) == []
    tracker.code(1008, at(120))
    assert task(tracker, IDLE, "", at(120)) == [
        RunOutcome(DONE, "[5]", False, None, at(120))
    ]


@pytest.mark.parametrize("code_at", [29.9, 31])
def test_gap_then_idle_is_unknown(tracker, code_at) -> None:
    """Das Ende wurde nicht beobachtet, auch eine Meldung davor zählt nicht."""
    start(tracker)
    if code_at < 30:
        tracker.code(1008, at(code_at))
    task(tracker, "unavailable", None, at(30))
    if code_at > 30:
        tracker.code(1008, at(code_at))
    assert task(tracker, IDLE, "", at(32)) == [
        RunOutcome(None, "[4,5]", False, None, None)
    ]
    assert tracker.ended is None


@pytest.mark.parametrize(("end", "expected"), [(33, None), (40, NONE)])
@pytest.mark.parametrize("code_at", [29.9, 31])
def test_code_around_a_gap_does_not_count_for_the_next_end(
    tracker, code_at, end, expected
) -> None:
    """Kurz danach ist aber auch "ohne Meldung" nicht belegt."""
    start(tracker)
    if code_at < 30:
        tracker.code(1008, at(code_at))
    task(tracker, "unavailable", None, at(30))
    if code_at > 30:
        tracker.code(1008, at(code_at))
    task(tracker, AREA, "[4,5]", at(32))
    assert task(tracker, IDLE, "", at(end)) == []
    assert results(tracker.expire()) == [expected]


@pytest.mark.parametrize(
    ("code_at", "expected"), [(60.5, DONE), (61.5, None), (62.1, None), (None, NONE)]
)
def test_gap_right_after_the_end(tracker, code_at, expected) -> None:
    """Darin kann ein weiterer Lauf liegen, dem die Meldung gehört."""
    start(tracker)
    events = [(61, "unavailable"), (62, IDLE), *([(code_at, 1008)] if code_at else [])]
    done = task(tracker, IDLE, "", at(60))
    for seconds, event in sorted(events):
        if event == 1008:
            done += tracker.code(event, at(seconds))
        else:
            done += tracker.task(event, at(seconds))
    done += tracker.expire()
    assert done == [RunOutcome(expected, "[4,5]", False, 60, at(60))]


@pytest.mark.parametrize("idle_first", [False, True])
@pytest.mark.parametrize(("end", "expected"), [(14, None), (16, None), (17.1, DONE)])
def test_gap_without_open_run(tracker, idle_first, end, expected) -> None:
    """Auch dann kann in der Lücke ein ganzer Lauf liegen."""
    tracker.task("unavailable", at(10))
    if idle_first:
        tracker.task(IDLE, at(11.5))
    start(tracker, seconds=12)
    done = [*tracker.code(1008, at(end)), *task(tracker, IDLE, "", at(end))]
    assert results([*done, *tracker.expire()]) == [expected]


@pytest.mark.parametrize(("code_at", "expected"), [(66, None), (68, None), (68.1, DONE)])
def test_waiting_run_does_not_shorten_the_time_after_a_gap(
    tracker, code_at, expected
) -> None:
    """Der erste Lauf endet vor der Lücke, wird aber erst danach abgeschlossen."""
    start(tracker)
    task(tracker, IDLE, "", at(60))
    start(tracker, "[12]", seconds=61)
    task(tracker, "unavailable", None, at(62))
    task(tracker, AREA, "[12]", at(63))
    assert results(task(tracker, IDLE, "", at(64))) == [None]
    assert results([*tracker.code(1008, at(code_at)), *tracker.expire()]) == [expected]


def test_run_already_open_at_the_beginning() -> None:
    tracker = new_tracker()
    start(tracker)
    tracker.code(1008, at(60))
    assert task(tracker, IDLE, "", at(60)) == [
        RunOutcome(DONE, "[4,5]", False, None, at(60))
    ]


# --- Ausfall der Meldungsquelle ---


@pytest.mark.parametrize(
    ("gap", "result"),
    [
        ((10, 20), NONE),  # lange vor dem Ende
        ((50, 54), NONE),  # gerade außerhalb des Fensters
        ((50, 55), None),
        ((50, 56), None),
        ((61, 62), None),  # während der Wartezeit, kehrt zurück
        ((61, None), None),
        ((10, None), None),
        ((10, 62), None),  # fehlt am Ende, kehrt vor Ablauf zurück
        ((10, 56), None),
    ],
)
def test_missing_message_source(tracker, gap, result) -> None:
    start(tracker)
    lost, back = gap
    events = [(lost, False), *([(back, True)] if back else [])]
    for seconds, available in events:
        if seconds < 60:
            tracker.messages(available, at(seconds))
    task(tracker, IDLE, "", at(60))
    for seconds, available in events:
        if seconds >= 60:
            tracker.messages(available, at(seconds))
    assert tracker.expire() == [RunOutcome(result, "[4,5]", False, 60, at(60))]


def test_message_source_lost_after_the_window(tracker) -> None:
    """Die Uhr läuft etwas später ab: Das Fenster wurde ganz beobachtet."""
    start(tracker)
    task(tracker, IDLE, "", at(60))
    assert results(tracker.messages(False, at(65.1))) == [NONE]
    assert tracker.expire() == []


def test_unchanged_rooms_from_before_a_gap_are_dropped(tracker) -> None:
    """Nur der Auftragsstatus fiel aus, clean-values meldet sich nicht neu."""
    start(tracker)
    tracker.task("unavailable", at(30))
    tracker.task("unknown", at(31))
    tracker.task(AREA, at(32))
    assert tracker.open_run == (None, False)


def test_rooms_reported_during_a_gap(tracker) -> None:
    """Sie gelten für den Lauf danach, nicht für den davor."""
    start(tracker)
    tracker.task("unavailable", at(30))
    tracker.values("[7]")
    tracker.task("unknown", at(31))
    assert tracker.open_run == ("[4,5]", False)
    tracker.task(AREA, at(32))
    assert tracker.open_run == ("[7]", False)


def test_rooms_of_a_run_that_ended_in_a_gap(tracker) -> None:
    start(tracker)
    tracker.task("unavailable", at(30))
    tracker.values("[7]")
    assert tracker.task(IDLE, at(32)) == [
        RunOutcome(None, "[4,5]", False, None, None)
    ]


@pytest.mark.parametrize(("end", "expected"), [(34, None), (38, DONE)])
def test_code_right_after_a_gap_is_unclear(tracker, end, expected) -> None:
    """Sie kann zu dem Lauf gehören, der in der Lücke endete."""
    start(tracker)
    task(tracker, "unavailable", None, at(30))
    task(tracker, AREA, "[7]", at(32))
    done = [*tracker.code(1008, at(end)), *task(tracker, IDLE, "", at(end))]
    assert results([*done, *tracker.expire()]) == [expected]


def test_code_after_an_unobserved_end_is_unclear(tracker) -> None:
    start(tracker)
    task(tracker, "unavailable", None, at(30))
    assert results(task(tracker, IDLE, "", at(32))) == [None]
    start(tracker, "[12]", seconds=33)
    tracker.code(1008, at(34))
    assert task(tracker, IDLE, "", at(35)) == []
    assert results(tracker.expire()) == [None]


@pytest.mark.parametrize(("end", "expected"), [(33, None), (40, NONE)])
def test_code_before_an_unobserved_end(tracker, end, expected) -> None:
    start(tracker)
    tracker.code(1008, at(29.9))
    task(tracker, "unavailable", None, at(30))
    task(tracker, IDLE, "", at(31))
    start(tracker, seconds=32)
    task(tracker, IDLE, "", at(end))
    assert results(tracker.expire()) == [expected]


@pytest.mark.parametrize(("end", "expected"), [(3, None), (6, NONE)])
def test_code_before_the_run_starts(tracker, end, expected) -> None:
    """Sie bringt kein Ergebnis, nah am Ende ist aber auch "ohne Meldung" unbelegt."""
    assert tracker.code(1008, at(-1)) == []
    start(tracker)
    task(tracker, IDLE, "", at(end))
    assert results(tracker.expire()) == [expected]


def test_rooms_from_before_a_gap_are_dropped(tracker) -> None:
    start(tracker)
    task(tracker, "unavailable", "unavailable", at(30))
    task(tracker, AREA, "", at(90))
    assert tracker.open_run == (None, False)
    tracker.values("[7]")  # kommt nach dem Ausfall oft erst nach dem Status
    assert tracker.open_run == ("[7]", False)


# --- Fortsetzen nach Neustart oder Neuladen ---


@pytest.mark.parametrize(
    ("state", "values", "expected"),
    [
        (AREA, "[4,5]", ("[4,5]", False)),
        (AREA, "[7]", ("[7]", False)),
        (AREA, "", (None, False)),
        (AREA, "unknown", (None, False)),
        ("Full Clean", "", (None, True)),
    ],
)
def test_resume_and_run_goes_on(state, values, expected) -> None:
    tracker = new_tracker()
    tracker.resume(at(-1), ("[4,5]", False))
    assert task(tracker, state, values, at(0)) == []
    assert tracker.open_run == expected
    tracker.code(1008, at(60))
    assert task(tracker, IDLE, "", at(60)) == [
        RunOutcome(DONE, *expected, None, at(60))
    ]


@pytest.mark.parametrize("values", ["", "[7]"])
def test_resume_and_run_is_over(values) -> None:
    tracker = new_tracker()
    tracker.resume(at(-1), ("[4,5]", False))
    assert task(tracker, "unknown", None, at(0)) == []  # beim HA-Start
    assert task(tracker, IDLE, values, at(1)) == [
        RunOutcome(None, "[4,5]", False, None, None)
    ]


@pytest.mark.parametrize(("end", "expected"), [(4, None), (6, NONE)])
def test_nothing_is_known_from_before_the_beginning(end, expected) -> None:
    """Die Meldung kann kurz vor dem Laden gekommen sein, auch beim ersten Mal."""
    tracker = new_tracker()
    tracker.resume(at(0))
    start(tracker)
    task(tracker, IDLE, "", at(end))
    assert results(tracker.expire()) == [expected]


@pytest.mark.parametrize(("end", "expected"), [(5, None), (5.1, DONE)])
def test_code_right_after_the_beginning_is_unclear(end, expected) -> None:
    """Kurz vor dem Laden kann ein anderer Lauf geendet haben."""
    tracker = new_tracker()
    tracker.resume(at(-1))
    start(tracker)
    done = [*tracker.code(1008, at(end)), *task(tracker, IDLE, "", at(end))]
    assert results([*done, *tracker.expire()]) == [expected]


# --- Räume und Dauer ---


@pytest.mark.parametrize(
    ("state", "values", "expected"),
    [("Full Clean", "", None), ("Full Clean", "[]", "[]"), (AREA, "[]", "[]")],
)
def test_whole_floor(tracker, state, values, expected) -> None:
    start(tracker, values, state)
    tracker.code(1008, at(60))
    assert task(tracker, IDLE, "", at(60)) == [
        RunOutcome(DONE, expected, True, 60, at(60))
    ]


def test_last_readable_rooms_count(tracker) -> None:
    start(tracker, "")
    for values in ("[4]", "[4,5]", None, "unknown", "unavailable", ""):
        tracker.values(values)
    assert tracker.open_run == ("[4,5]", False)


def test_values_without_run_are_ignored(tracker) -> None:
    tracker.values("[9]")
    start(tracker, "")
    assert tracker.open_run == (None, False)


@pytest.mark.parametrize(
    ("codes", "end", "expected"),
    [
        ([-3000], -3000, DONE),
        ([], -3000, NONE),
        ([], 100, NONE),  # Uhr hat den Beginn wieder überholt
        ([59.9], -3600, None),  # von vor dem Zurückstellen
        ([-3598], -3597, None),  # kurz danach
    ],
)
def test_clock_set_back_during_a_run(tracker, codes, end, expected) -> None:
    """Danach gilt dasselbe wie nach dem Laden: Ergebnis ja, Dauer nein."""
    start(tracker)
    for seconds in codes:
        if seconds > 0:
            tracker.code(1008, at(seconds))
    task(tracker, PAUSE, "[4,5]", at(60))
    task(tracker, RESUME, "[4,5]", at(-3600))
    for seconds in codes:
        if seconds < 0:
            tracker.code(1008, at(seconds))
    done = [*task(tracker, IDLE, "", at(end)), *tracker.expire()]
    assert done == [RunOutcome(expected, "[4,5]", False, None, at(end))]


def test_clock_set_back_while_waiting(tracker) -> None:
    start(tracker)
    task(tracker, IDLE, "", at(60))
    assert tracker.code(1008, at(-3600)) == [
        RunOutcome(None, "[4,5]", False, 60, at(60))
    ]


def test_clock_set_back_does_not_affect_later_runs(tracker) -> None:
    """Ausfälle und Meldungen von vorher liegen sonst lange in der Zukunft."""
    tracker.messages(False, at(0))
    tracker.messages(True, at(1))
    tracker.code(1008, at(2))
    start(tracker, seconds=-3600)
    assert task(tracker, IDLE, "", at(-3000)) == []
    assert results(tracker.expire()) == [NONE]


def test_clock_set_back_a_little(tracker) -> None:
    """Weniger als das Fenster ändert nichts, nur die Dauer darf nicht negativ sein."""
    start(tracker)
    tracker.code(1008, at(0.1))
    assert task(tracker, IDLE, "", at(-1)) == [
        RunOutcome(DONE, "[4,5]", False, None, at(-1))
    ]


# --- Speichern ---


def test_outcome_survives_json() -> None:
    outcome = RunOutcome(DONE, "[4,5]", True, 92, at(92))
    data = json.loads(json.dumps(outcome.as_dict()))
    assert RunOutcome.from_dict(data, [DONE]) == outcome


@pytest.mark.parametrize("data", [None, "kaputt", 5, []])
def test_unusable_outcome(data) -> None:
    assert RunOutcome.from_dict(data, [DONE]) is None


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"result": "neu", "values": 5, "whole_floor": 1, "duration": -1, "ended": "x"},
        {"result": [DONE], "duration": True, "ended": 7},
        {"duration": 1.5, "ended": "2026-01-01T10:00:00"},  # ohne Zeitzone
    ],
)
def test_unusable_values_are_dropped(data) -> None:
    assert RunOutcome.from_dict(data, [DONE]) == RunOutcome(None, None, False, None, None)
