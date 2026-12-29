"""Tests des Sensors "Ergebnis des letzten Laufs" mit Home Assistant."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    mock_restore_cache_with_extra_data,
)

from homeassistant.core import HomeAssistant, State, callback
from homeassistant.helpers import entity_registry as er

from custom_components.miot_vacuum_rooms.const import CONF_ROOMS, CONF_SOURCES, DOMAIN
from custom_components.miot_vacuum_rooms.discovery import discover_sources

from .conftest import MESSAGE_SOURCE, VACUUM, push, sensor_id
from .test_integration import ROOMS, _setup

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
LAST_RUN = "sensor.robbi_last_run"
TWO_ROOMS = {"rooms": ["Küche", "Flur"], "room_ids": [4, 5], "whole_floor": False}


@pytest.fixture(autouse=True)
def frozen(freezer):
    freezer.move_to(T0)


def _iso(seconds: float) -> str:
    return (T0 + timedelta(seconds=seconds)).isoformat()


def _result(hass: HomeAssistant) -> tuple[str, dict]:
    entity_id = next(
        entry.entity_id
        for entry in er.async_get(hass).entities.values()
        if entry.platform == DOMAIN and entry.unique_id.endswith("_last_run")
    )
    state = hass.states.get(entity_id)
    keys = ("rooms", "room_ids", "whole_floor", "duration_seconds", "ended")
    return state.state, {key: state.attributes.get(key) for key in keys}


async def _set(hass: HomeAssistant, **states: str) -> None:
    for key, value in states.items():
        hass.states.async_set(sensor_id(key), value)
    await hass.async_block_till_done()


async def _tick(hass: HomeAssistant, freezer, seconds: float) -> None:
    freezer.tick(seconds)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def _run(hass: HomeAssistant, freezer, seconds: float, rooms="[4,5]") -> None:
    """Ein Lauf ohne Meldung, bis zum Ende."""
    await _set(hass, values=rooms, task="Area Clean")
    await _tick(hass, freezer, seconds)
    await _set(hass, values="", task="Idle")


async def test_no_run_yet(hass: HomeAssistant, build_device) -> None:
    await _setup(hass, build_device)
    state, attributes = _result(hass)
    assert state == "unknown"
    assert attributes["ended"] is None


@pytest.mark.parametrize(
    ("code", "expected"), [(1008, "completed"), (1014, "area_not_found")]
)
async def test_message_before_and_after_the_end(
    hass: HomeAssistant, build_device, freezer, code, expected
) -> None:
    await _setup(hass, build_device)
    await _tick(hass, freezer, 60)
    await _set(hass, values="[4,5]", task="Area Clean")
    await _tick(hass, freezer, 92)
    push(hass, code)
    await _set(hass, values="", task="Idle")
    assert _result(hass) == (
        expected,
        {**TWO_ROOMS, "duration_seconds": 92, "ended": _iso(152)},
    )

    await _tick(hass, freezer, 60)
    await _run(hass, freezer, 30, "[12]")
    assert _result(hass)[1]["ended"] == _iso(152)  # wartet noch auf die Meldung
    push(hass, code)
    await hass.async_block_till_done()
    assert _result(hass) == (
        expected,
        {
            "rooms": ["Büro"],
            "room_ids": [12],
            "whole_floor": False,
            "duration_seconds": 30,
            "ended": _iso(242),
        },
    )


async def test_no_message(hass: HomeAssistant, build_device, freezer) -> None:
    await _setup(hass, build_device)
    await _run(hass, freezer, 600)
    await _tick(hass, freezer, 4)
    assert _result(hass)[0] == "unknown"
    await _tick(hass, freezer, 2)
    assert _result(hass) == (
        "no_message",
        {**TWO_ROOMS, "duration_seconds": 600, "ended": _iso(600)},
    )


async def test_message_at_the_edge_of_the_window(
    hass: HomeAssistant, build_device, freezer
) -> None:
    """Die Uhr darf den Lauf nicht vorher abschließen."""
    await _setup(hass, build_device)
    await _run(hass, freezer, 60)
    await _tick(hass, freezer, 5)
    push(hass, 1008)
    await hass.async_block_till_done()
    assert _result(hass)[0] == "completed"


async def test_source_without_any_message_yet(
    hass: HomeAssistant, build_device, freezer
) -> None:
    """Der Zustand "unknown" ist kein Ausfall der Quelle."""
    await _setup(hass, build_device)
    hass.states.async_set(MESSAGE_SOURCE, "unknown")
    await _run(hass, freezer, 60)
    await _tick(hass, freezer, 6)
    assert _result(hass)[0] == "no_message"


async def test_whole_floor(hass: HomeAssistant, build_device, freezer) -> None:
    await _setup(hass, build_device)
    await _set(hass, task="Full Clean")
    await _tick(hass, freezer, 60)
    push(hass, 1008)
    await _set(hass, task="Idle")
    state, attributes = _result(hass)
    assert state == "completed"
    assert attributes["whole_floor"] is True
    assert attributes["rooms"] == []


async def test_old_timer_does_not_end_the_next_run(
    hass: HomeAssistant, build_device, freezer
) -> None:
    await _setup(hass, build_device)
    await _run(hass, freezer, 60)
    await _tick(hass, freezer, 1)
    await _run(hass, freezer, 2, "[12]")  # schließt den ersten ohne Meldung ab
    assert _result(hass)[1]["ended"] == _iso(60)
    await _tick(hass, freezer, 3)  # Uhr des ersten Laufs wäre jetzt abgelaufen
    assert _result(hass)[1]["ended"] == _iso(60)
    push(hass, 1008)
    await hass.async_block_till_done()
    state, attributes = _result(hass)
    assert (state, attributes["room_ids"]) == ("completed", [12])
    await _tick(hass, freezer, 10)
    assert _result(hass) == (state, attributes)


async def test_message_that_fits_two_runs(
    hass: HomeAssistant, build_device, freezer
) -> None:
    """Auch nach dem Neuladen bekommt sie keiner von beiden."""
    entry, _ = await _setup(hass, build_device)
    await _tick(hass, freezer, 60)
    await _run(hass, freezer, 60)
    await _tick(hass, freezer, 1)
    await _run(hass, freezer, 1, "[12]")
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    push(hass, 1008)
    await hass.async_block_till_done()
    await _tick(hass, freezer, 5.1)
    state, attributes = _result(hass)
    assert (state, attributes["room_ids"]) == ("unknown", [12])
    assert attributes["ended"] == _iso(122)


async def test_message_source_lost_while_waiting(
    hass: HomeAssistant, build_device, freezer
) -> None:
    await _setup(hass, build_device)
    old = hass.states.get(MESSAGE_SOURCE)
    await _run(hass, freezer, 60)
    hass.states.async_set(MESSAGE_SOURCE, "unavailable")
    await _tick(hass, freezer, 1)
    hass.states.async_set(MESSAGE_SOURCE, old.state, old.attributes)
    await _tick(hass, freezer, 5)
    assert _result(hass) == (
        "unknown",
        {**TWO_ROOMS, "duration_seconds": 60, "ended": _iso(60)},
    )


async def test_stays_available_without_xiaomi_home(
    hass: HomeAssistant, build_device, freezer
) -> None:
    await _setup(hass, build_device)
    await _run(hass, freezer, 60)
    await _tick(hass, freezer, 6)
    before = _result(hass)
    hass.states.async_set(MESSAGE_SOURCE, "unavailable")
    await _set(hass, values="unavailable", task="unavailable")
    assert _result(hass) == before
    await _set(hass, values="", task="Idle")
    assert _result(hass) == before


# --- Neuladen und Neustart ---


async def test_reload_while_waiting(
    hass: HomeAssistant, build_device, freezer
) -> None:
    """Die Meldung könnte beim Neuladen gekommen sein, das Ergebnis bleibt offen."""
    entry, _ = await _setup(hass, build_device)
    await _run(hass, freezer, 60)
    await _tick(hass, freezer, 1)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    result = ("unknown", {**TWO_ROOMS, "duration_seconds": 60, "ended": _iso(60)})
    assert _result(hass) == result
    # Eine spätere kann zu einem Lauf gehören, der beim Neuladen lief
    await _tick(hass, freezer, 1)
    push(hass, 1008)
    await hass.async_block_till_done()
    assert _result(hass) == result
    await _tick(hass, freezer, 10)
    assert _result(hass) == result


async def test_reload_after_the_window(
    hass: HomeAssistant, build_device, freezer
) -> None:
    """Das Ergebnis steht fest, auch wenn die Uhr noch nicht abgelaufen ist."""
    entry, _ = await _setup(hass, build_device)
    await _run(hass, freezer, 60)
    freezer.tick(5.1)
    assert _result(hass)[1]["ended"] is None
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert _result(hass) == (
        "no_message",
        {**TWO_ROOMS, "duration_seconds": 60, "ended": _iso(60)},
    )


async def test_reload_during_a_run(
    hass: HomeAssistant, build_device, freezer
) -> None:
    """Zum Beispiel ein Raum angelernt: Ergebnis und Räume ja, Dauer nein."""
    entry, _ = await _setup(hass, build_device)
    await _set(hass, values="[4,5]", task="Area Clean")
    await _tick(hass, freezer, 60)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await _tick(hass, freezer, 60)
    push(hass, 1008)
    await _set(hass, values="", task="Idle")
    assert _result(hass) == (
        "completed",
        {**TWO_ROOMS, "duration_seconds": None, "ended": _iso(120)},
    )


async def _restart(hass: HomeAssistant, build_device, data, **states: str) -> None:
    """Integration laden, als hätte Home Assistant diese Daten gespeichert."""
    build_device()
    for key, value in states.items():
        hass.states.async_set(sensor_id(key), value)
    sources = discover_sources(hass, VACUUM)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Robbi",
        unique_id=sources["vacuum"],
        data={CONF_SOURCES: sources},
        options={CONF_ROOMS: ROOMS},
    )
    entry.add_to_hass(hass)
    er.async_get(hass).async_get_or_create(
        "sensor",
        DOMAIN,
        f"{entry.entry_id}_last_run",
        suggested_object_id=LAST_RUN.removeprefix("sensor."),
        config_entry=entry,
    )
    mock_restore_cache_with_extra_data(hass, [(State(LAST_RUN, "completed"), data)])
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


STORED = {
    "result": "completed",
    "values": "[4,5]",
    "whole_floor": False,
    "duration": 92,
    "ended": _iso(-3600),
}


async def test_restart_after_a_run(hass: HomeAssistant, build_device) -> None:
    data = {"last_run": STORED, "open_run": None}
    await _restart(hass, build_device, data)
    assert _result(hass) == (
        "completed",
        {**TWO_ROOMS, "duration_seconds": 92, "ended": _iso(-3600)},
    )


@pytest.mark.parametrize("values", ["", "[12]", "[5]"])
async def test_restart_missed_the_end(
    hass: HomeAssistant, build_device, values
) -> None:
    states: list[str] = []
    hass.bus.async_listen(
        "state_changed",
        callback(
            lambda event: states.append(event.data["new_state"].state)
            if event.data["entity_id"] == LAST_RUN
            else None
        ),
    )
    open_run = {"values": "[12]", "full": False}
    await _restart(
        hass, build_device, {"last_run": STORED, "open_run": open_run}, values=values
    )
    assert _result(hass) == (
        "unknown",
        {
            "rooms": ["Büro"],
            "room_ids": [12],
            "whole_floor": False,
            "duration_seconds": None,
            "ended": None,
        },
    )
    assert "completed" not in states  # kein kurzer Wechsel über das alte Ergebnis


async def test_restart_during_a_run(
    hass: HomeAssistant, build_device, freezer
) -> None:
    """Beim Start sind die Sensoren kurz "unknown", danach läuft er weiter.

    Räume von vorher gelten dann nicht mehr, es könnte ein anderer Lauf sein.
    """
    await _restart(
        hass,
        build_device,
        {"last_run": STORED, "open_run": {"values": "[12]", "full": False}},
        task="unknown",
        values="unknown",
    )
    assert _result(hass)[0] == "completed"  # noch der Lauf davor
    await _set(hass, task="Area Resume")
    await _set(hass, values="[5]")
    await _tick(hass, freezer, 60)
    push(hass, 1014)
    await _set(hass, task="Idle")
    state, attributes = _result(hass)
    assert (state, attributes["room_ids"]) == ("area_not_found", [5])
    assert (attributes["duration_seconds"], attributes["ended"]) == (None, _iso(60))


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"last_run": "kaputt", "open_run": "kaputt"},
        {"open_run": {"values": 5, "full": "x"}},
        {"last_run": {"result": "neu", "values": 5, "duration": "x", "ended": "y"}},
        {"last_run": {"result": ["completed"], "duration": True, "ended": 7}},
    ],
)
async def test_broken_stored_data(hass: HomeAssistant, build_device, data) -> None:
    await _restart(hass, build_device, data)
    state, attributes = _result(hass)
    assert state == "unknown"
    assert attributes["duration_seconds"] is None
    assert attributes["ended"] is None
