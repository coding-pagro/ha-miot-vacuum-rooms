"""Tests der Meldungen: Ereignis-Entität "Meldung" und Sensor "Wartung"."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from custom_components.miot_vacuum_rooms.const import DOMAIN
from custom_components.miot_vacuum_rooms.source_feed import SourceChange, SourceFeed

from .conftest import MESSAGE_SOURCE, push, sensor_id
from .test_integration import _setup

# Aus der Tabelle im Issue abgeschrieben, bewusst nicht aus const.py.
MESSAGE_TYPES = {
    **{code: f"message_{code}" for code in range(1001, 1016)},
    **{code: f"maintenance_{code}" for code in range(2001, 2009)},
}
T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def frozen(freezer):
    freezer.move_to(T0)


def _entity(hass: HomeAssistant, entry, domain: str, suffix: str) -> str | None:
    return er.async_get(hass).async_get_entity_id(
        domain, DOMAIN, f"{entry.entry_id}_{suffix}"
    )


async def _event_setup(hass: HomeAssistant, build_device, freezer):
    """Integration plus Liste der ausgelösten Ereignisse (Typ, Code)."""
    entry, _ = await _setup(hass, build_device)
    entity_id = _entity(hass, entry, "event", "message")
    assert entity_id
    fired: list[tuple[str, int]] = []

    @callback
    def _changed(event) -> None:
        old, new = event.data["old_state"], event.data["new_state"]
        if (
            event.data["entity_id"] == entity_id
            and new is not None
            and new.state not in ("unknown", "unavailable")
            and (old is None or old.state != new.state)
        ):
            fired.append((new.attributes["event_type"], new.attributes["code"]))

    hass.bus.async_listen("state_changed", _changed)
    freezer.tick(60)
    return entry, entity_id, fired


# --- Ereignis-Entität ---


async def test_every_message_code(hass: HomeAssistant, build_device, freezer) -> None:
    _, entity_id, fired = await _event_setup(hass, build_device, freezer)
    assert set(hass.states.get(entity_id).attributes["event_types"]) == {
        *MESSAGE_TYPES.values(),
        "message_unknown",
    }
    for code in MESSAGE_TYPES:
        push(hass, code)
        await hass.async_block_till_done()
        freezer.tick(1)
    assert fired == [(key, code) for code, key in MESSAGE_TYPES.items()]


@pytest.mark.parametrize("code", [4003, 4502, 4999, 0, -1, None, "", "abc", True])
async def test_no_event_for_errors_and_unreadable_codes(
    hass: HomeAssistant, build_device, freezer, code
) -> None:
    _, _, fired = await _event_setup(hass, build_device, freezer)
    push(hass, code)
    await hass.async_block_till_done()
    assert fired == []


@pytest.mark.parametrize("code", [1016, 2009, 3001, 5000])
async def test_unknown_message(
    hass: HomeAssistant, build_device, freezer, code
) -> None:
    _, _, fired = await _event_setup(hass, build_device, freezer)
    push(hass, code)
    await hass.async_block_till_done()
    assert fired == [("message_unknown", code)]


async def test_same_code_again_is_a_new_event(
    hass: HomeAssistant, build_device, freezer
) -> None:
    _, _, fired = await _event_setup(hass, build_device, freezer)
    for _ in range(2):
        push(hass, 2003)
        await hass.async_block_till_done()
        freezer.tick(20)
    assert fired == [("maintenance_2003", 2003)] * 2


async def test_source_returns_with_old_message(
    hass: HomeAssistant, build_device, freezer
) -> None:
    _, entity_id, fired = await _event_setup(hass, build_device, freezer)
    push(hass, 1014)
    old = hass.states.get(MESSAGE_SOURCE)
    await hass.async_block_till_done()
    freezer.tick(10)
    hass.states.async_set(MESSAGE_SOURCE, "unavailable")
    await hass.async_block_till_done()
    # Die eigene Entität bleibt stehen, sonst sähe die Rückkehr neu aus.
    assert hass.states.get(entity_id).attributes["code"] == 1014
    freezer.tick(10)
    hass.states.async_set(MESSAGE_SOURCE, old.state, old.attributes)
    await hass.async_block_till_done()
    assert fired == [("message_1014", 1014)]


async def test_source_returns_with_new_message(
    hass: HomeAssistant, build_device, freezer
) -> None:
    _, _, fired = await _event_setup(hass, build_device, freezer)
    hass.states.async_set(MESSAGE_SOURCE, "unavailable")
    freezer.tick(10)
    push(hass, 1008)
    await hass.async_block_till_done()
    assert fired == [("message_1008", 1008)]


async def test_attribute_change_right_after_setup(
    hass: HomeAssistant, build_device, freezer
) -> None:
    _, _, fired = await _event_setup(hass, build_device, freezer)
    state = hass.states.get(MESSAGE_SOURCE)
    hass.states.async_set(
        MESSAGE_SOURCE, state.state, {**state.attributes, "friendly_name": "Neu"}
    )
    await hass.async_block_till_done()
    assert fired == []


async def test_reload_fires_nothing(
    hass: HomeAssistant, build_device, freezer
) -> None:
    entry, entity_id, _ = await _event_setup(hass, build_device, freezer)
    push(hass, 1008)
    await hass.async_block_till_done()
    before = hass.states.get(entity_id).state
    freezer.tick(10)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    # Home Assistant zeigt danach dieselbe Meldung mit altem Zeitstempel oder
    # "unknown", aber nie einen neuen Zeitstempel.
    assert hass.states.get(entity_id).state in (before, "unknown")


async def test_without_source(hass: HomeAssistant, build_device) -> None:
    entry, _ = await _setup(
        hass, lambda: build_device(skip=("e_17_3", "message_p_17_36"))
    )
    assert _entity(hass, entry, "event", "message") is None
    assert _entity(hass, entry, "sensor", "last_run") is None
    assert _entity(hass, entry, "sensor", "maintenance") is None
    assert _entity(hass, entry, "sensor", "problem")


# --- Erkennung neuer Meldungen ---


def _at(seconds: float) -> str:
    return (T0 + timedelta(seconds=seconds)).isoformat(timespec="milliseconds")


OLD = (_at(-3600), 1014)
LOST = ("unavailable", None)


@pytest.mark.parametrize(
    ("states", "expected"),
    [
        ([(_at(1), 1008), (_at(2), 1008)], [1008, 1008]),
        ([(_at(2), 1008), (_at(1), 1014), (_at(3), 1010)], [1008, 1010]),
        # Rücksprung auf eine ältere Meldung und wieder zurück
        ([(_at(2), 1008), LOST, (_at(1), 1008), (_at(2), 1008)], [1008]),
        ([(_at(2), 1008), (_at(1), 1014), (_at(2), 1008)], [1008]),
        # Quelle beim Laden da, dann Ausfall
        ([OLD, LOST, OLD], []),
        ([LOST, OLD, (_at(1), 1008)], [1008]),
        ([(_at(1), 1008), LOST, (_at(1), 1008)], [1008]),
        # Zwei Meldungen in derselben Millisekunde
        ([(_at(1), 1008), (_at(1), 2003), (_at(1), 1008)], [1008, 2003]),
        # Code fehlt vorübergehend oder kommt erst nach
        ([(_at(1), 1008), (_at(1), None), (_at(1), 1008)], [1008]),
        ([(_at(1), None), (_at(1), 1008)], [1008]),
        # Unlesbare Zeitstempel ändern nichts am Stand
        ([("Unsinn", 1008), ("2026-13-45T00:00:00+00:00", 1008), (_at(1), 1010)], [1010]),
        # Ohne Zeitzone gilt die von Home Assistant
        ([("2020-01-01T00:00:00", 1008)], []),
        # Uhr danach zurückgestellt: Die nächsten Meldungen sind trotzdem neu
        (
            [(_at(9999), 1008), LOST, (_at(9999), 1008), (_at(1), 1010), (_at(2), 1010)],
            [1008, 1010, 1010],
        ),
        ([(_at(9999), 1008), (_at(2), 1010), (_at(1), 1014)], [1008, 1010]),
        ([(_at(9999), 1008), (_at(1), 1014), (_at(9999), 1008)], [1008, 1014]),
        # Ab Home Assistant 2026.10 kann der Zeitstempel der Uhr etwas voraus sein
        ([(_at(60.003), 1008), (_at(60.004), 1008), LOST, (_at(60.004), 1008)], [1008] * 2),
    ],
)
async def test_which_messages_are_new(
    hass: HomeAssistant, freezer, states, expected
) -> None:
    hass.states.async_set(MESSAGE_SOURCE, OLD[0], {"push-code": OLD[1]})
    feed = SourceFeed(hass, {"event_message": MESSAGE_SOURCE})
    freezer.tick(60)
    changes: list[SourceChange] = []
    feed.async_subscribe(changes.append)
    for state, code in states:
        hass.states.async_set(MESSAGE_SOURCE, state, {"push-code": code})
        await hass.async_block_till_done()
    feed.async_stop()
    hass.states.async_set(MESSAGE_SOURCE, _at(99), {"push-code": 1015})
    await hass.async_block_till_done()
    assert [change.code for change in changes if change.code is not None] == expected


async def test_message_in_the_millisecond_of_loading(
    hass: HomeAssistant, freezer
) -> None:
    """Der Zustand hat nur Millisekunden, die Uhr Mikrosekunden."""
    hass.states.async_set(MESSAGE_SOURCE, OLD[0], {"push-code": OLD[1]})
    freezer.move_to(T0 + timedelta(microseconds=456))
    feed = SourceFeed(hass, {"event_message": MESSAGE_SOURCE})
    changes: list[SourceChange] = []
    feed.async_subscribe(changes.append)
    push(hass, 1008)
    await hass.async_block_till_done()
    assert [change.code for change in changes] == [None, 1008]
    feed.async_stop()


async def test_old_message_from_the_millisecond_of_loading(
    hass: HomeAssistant, freezer
) -> None:
    """Quelle beim Laden weg: Die Rückkehr zeigt die Meldung von davor."""
    freezer.move_to(T0 + timedelta(microseconds=123800))
    hass.states.async_set(MESSAGE_SOURCE, "unavailable")
    feed = SourceFeed(hass, {"event_message": MESSAGE_SOURCE})
    changes: list[SourceChange] = []
    feed.async_subscribe(changes.append)
    for seconds, code in ((0.123, 1008), (0.124, 1010)):
        hass.states.async_set(MESSAGE_SOURCE, _at(seconds), {"push-code": code})
        await hass.async_block_till_done()
    assert [change.code for change in changes] == [None, None, 1010]
    feed.async_stop()


async def test_clock_set_back_before_loading(hass: HomeAssistant, freezer) -> None:
    """Die alte Meldung liegt dann in der Zukunft und darf nichts blockieren."""
    old = (_at(3600), {"push-code": 1014})
    hass.states.async_set(MESSAGE_SOURCE, *old)
    feed = SourceFeed(hass, {"event_message": MESSAGE_SOURCE})
    changes: list[SourceChange] = []
    feed.async_subscribe(changes.append)
    freezer.tick(1)
    hass.states.async_set(MESSAGE_SOURCE, "unavailable")
    hass.states.async_set(MESSAGE_SOURCE, *old)
    push(hass, 1008)
    await hass.async_block_till_done()
    assert [change.code for change in changes] == [None, None, None, 1008]
    feed.async_stop()


async def test_late_subscriber_gets_everything_in_order(
    hass: HomeAssistant, freezer
) -> None:
    """Zwei Meldungen und ein Ausfall, bevor die zweite Entität zuhört."""
    task = sensor_id("task")
    hass.states.async_set(task, "Area Clean")
    feed = SourceFeed(
        hass, {"event_message": MESSAGE_SOURCE, "prop_task": task}
    )
    early: list[SourceChange] = []
    late: list[SourceChange] = []
    feed.async_subscribe(early.append)
    freezer.tick(1)
    push(hass, 1008)
    hass.states.async_set(task, "Idle")
    freezer.tick(1)
    push(hass, 2003)
    hass.states.async_set(MESSAGE_SOURCE, "unavailable")
    await hass.async_block_till_done()
    remove = feed.async_subscribe(late.append)
    assert late == early
    assert [(c.role, c.code or c.state) for c in late] == [
        ("event_message", None),
        ("prop_task", "Area Clean"),
        ("event_message", 1008),
        ("prop_task", "Idle"),
        ("event_message", 2003),
        ("event_message", "unavailable"),
    ]
    assert late[3].when == T0 + timedelta(seconds=1)

    remove()
    feed.async_stop_recording()
    freezer.tick(1)
    push(hass, 1010)
    await hass.async_block_till_done()
    assert early[-1].code == 1010
    assert len(late) == len(early) - 1
    feed.async_stop()


# --- Sensor "Wartung" ---


@pytest.mark.parametrize(
    ("value", "state", "code"),
    [
        ("0", "none", 0),
        *((str(code), f"maintenance_{code}", code) for code in range(2001, 2009)),
        ("2003.0", "maintenance_2003", 2003),
        ("2099", "maintenance_unknown", 2099),
        ("1008", "none", 1008),
        ("4502", "none", 4502),
    ],
)
async def test_maintenance(
    hass: HomeAssistant, build_device, value: str, state: str, code: int
) -> None:
    entry, _ = await _setup(hass, build_device)
    hass.states.async_set(sensor_id("message"), value)
    await hass.async_block_till_done()
    sensor = hass.states.get(_entity(hass, entry, "sensor", "maintenance"))
    assert sensor.state == state
    assert sensor.attributes["code"] == code


@pytest.mark.parametrize("value", ["unavailable", "unknown", "abc"])
async def test_maintenance_unavailable(
    hass: HomeAssistant, build_device, value: str
) -> None:
    entry, _ = await _setup(hass, build_device)
    hass.states.async_set(sensor_id("message"), value)
    await hass.async_block_till_done()
    sensor = hass.states.get(_entity(hass, entry, "sensor", "maintenance"))
    assert sensor.state == "unavailable"
