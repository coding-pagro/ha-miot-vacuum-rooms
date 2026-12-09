"""Tests der eigenen Saugroboter-Entität."""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
from pytest_homeassistant_custom_component.common import (
    async_capture_events,
    async_fire_time_changed,
    async_mock_service,
)

from homeassistant.components.vacuum import DOMAIN as VACUUM_DOMAIN, VacuumEntityFeature
from homeassistant.const import EVENT_CALL_SERVICE
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_track_state_change_event

from homeassistant.util import dt as dt_util

from custom_components.miot_vacuum_rooms.const import (
    CONF_REQUIRE_DOCKED,
    DOMAIN,
    PAUSE_DEBOUNCE_SECONDS,
)

from .conftest import VACUUM, button_id, notify_id, sensor_id
from .test_integration import ROOMS, _setup

FEATURES = (
    VacuumEntityFeature.STATE
    | VacuumEntityFeature.START
    | VacuumEntityFeature.PAUSE
    | VacuumEntityFeature.STOP
    | VacuumEntityFeature.RETURN_HOME
    | VacuumEntityFeature.FAN_SPEED
    | VacuumEntityFeature.CLEAN_AREA
)


def _vacuum(hass: HomeAssistant, entry) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(
        VACUUM_DOMAIN, DOMAIN, f"{entry.entry_id}_vacuum"
    )
    assert entity_id
    return entity_id


def _messages(calls) -> list[tuple[str, str]]:
    return [(c.data["entity_id"], c.data["message"]) for c in calls]


def _source_calls(events) -> list[str]:
    """Dienste, die an den Xiaomi-Saugroboter (Quelle) gingen."""
    return [
        event.data["service"]
        for event in events
        if event.data["domain"] == VACUUM_DOMAIN
        and event.data["service_data"].get("entity_id") == VACUUM
    ]


async def _call(hass: HomeAssistant, service: str, entity_id: str, **data) -> None:
    await hass.services.async_call(
        VACUUM_DOMAIN, service, {"entity_id": entity_id, **data}, blocking=True
    )


def _set_registry_options(hass: HomeAssistant, entity_id: str, **options) -> None:
    er.async_get(hass).async_update_entity_options(entity_id, VACUUM_DOMAIN, options)


def _segments_issue(hass: HomeAssistant, entity_id: str):
    registry_id = er.async_get(hass).async_get(entity_id).id
    return ir.async_get(hass).async_get_issue(
        VACUUM_DOMAIN, f"segments_changed_{registry_id}"
    )


def _last_seen(rooms: dict[str, int]) -> list[dict]:
    return [{"id": str(i), "name": n, "group": None} for n, i in rooms.items()]


# --- Entität und Zustand -------------------------------------------------


async def test_entity_on_own_device(hass: HomeAssistant, build_device) -> None:
    entry, _ = await _setup(hass, build_device)
    entity_id = _vacuum(hass, entry)
    state = hass.states.get(entity_id)
    assert state.attributes["supported_features"] == FEATURES
    assert state.attributes["fan_speed_list"] == ["quiet", "standard", "strong", "max"]

    reg_entry = er.async_get(hass).async_get(entity_id)
    device = dr.async_get(hass).async_get(reg_entry.device_id)
    assert (DOMAIN, entry.entry_id) in device.identifiers
    # Hauptentität des Geräts: trägt den Gerätenamen
    assert state.name == "Robbi"


async def test_activity_follows_source(hass: HomeAssistant, build_device) -> None:
    entry, _ = await _setup(hass, build_device)
    entity_id = _vacuum(hass, entry)
    assert hass.states.get(entity_id).state == "docked"

    for value in ("cleaning", "paused", "returning", "idle", "error", "docked"):
        hass.states.async_set(VACUUM, value)
        await hass.async_block_till_done()
        assert hass.states.get(entity_id).state == value

    hass.states.async_set(VACUUM, "something_new")
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == "unknown"


async def _after_pause_debounce(hass: HomeAssistant) -> None:
    async_fire_time_changed(
        hass, dt_util.utcnow() + timedelta(seconds=PAUSE_DEBOUNCE_SECONDS + 1)
    )
    await hass.async_block_till_done()


@pytest.mark.parametrize(
    ("source", "task", "expected"),
    [
        ("docked", "Area Pause", "paused"),  # Mopp waschen / zurückgeschickt
        ("docked", "Full Pause", "paused"),
        ("docked", "Area Clean", "cleaning"),  # Mopp waschen vor dem Losfahren
        ("docked", "Area Resume", "cleaning"),
        ("docked", "Idle", "docked"),
        ("docked", "None", "docked"),
        ("docked", "unavailable", "docked"),
        ("returning", "Area Pause", "returning"),
        ("cleaning", "Area Resume", "cleaning"),
    ],
)
async def test_activity_with_job_status(
    hass: HomeAssistant, build_device, source: str, task: str, expected: str
) -> None:
    entry, _ = await _setup(hass, build_device)
    hass.states.async_set(VACUUM, source)
    hass.states.async_set(sensor_id("task"), task)
    await hass.async_block_till_done()
    await _after_pause_debounce(hass)
    assert hass.states.get(_vacuum(hass, entry)).state == expected


@pytest.mark.parametrize(
    ("robot_status", "expected"),
    [
        ("WashMop", "cleaning"),  # Mopp-Waschen mitten im Auftrag (am Gerät gesehen)
        ("BackWashMop", "cleaning"),
        ("Charging", "paused"),  # echt pausiert in der Station
        ("ChargeAsleep", "paused"),
        ("unavailable", "paused"),
    ],
)
async def test_area_pause_while_washing_pads_is_cleaning(
    hass: HomeAssistant, build_device, robot_status: str, expected: str
) -> None:
    """Der Roboter setzt beim Mopp-Waschen den Auftrag selbst auf "Area Pause"."""
    entry, _ = await _setup(hass, build_device)
    hass.states.async_set(VACUUM, "docked")
    hass.states.async_set(sensor_id("task"), "Area Pause")
    hass.states.async_set(sensor_id("robot_status"), robot_status)
    await hass.async_block_till_done()
    await _after_pause_debounce(hass)
    assert hass.states.get(_vacuum(hass, entry)).state == expected


async def test_wash_sequence_does_not_flicker_to_paused(
    hass: HomeAssistant, build_device
) -> None:
    """Verlauf vom 09.12.: BackWashMop, 80 ms Charging mit docked, dann WashMop."""
    entry, _ = await _setup(hass, build_device)
    entity_id = _vacuum(hass, entry)
    seen: list[str] = []

    @callback
    def _record(event) -> None:
        seen.append(event.data["new_state"].state)

    async_track_state_change_event(hass, [entity_id], _record)
    hass.states.async_set(VACUUM, "cleaning")
    hass.states.async_set(sensor_id("task"), "Area Clean")
    await hass.async_block_till_done()
    hass.states.async_set(sensor_id("task"), "Area Pause")
    hass.states.async_set(sensor_id("robot_status"), "BackWashMop")
    hass.states.async_set(VACUUM, "returning")
    await hass.async_block_till_done()
    hass.states.async_set(sensor_id("robot_status"), "Charging")
    hass.states.async_set(VACUUM, "docked")
    await hass.async_block_till_done()
    hass.states.async_set(sensor_id("robot_status"), "WashMop")
    await hass.async_block_till_done()
    await _after_pause_debounce(hass)
    assert "paused" not in seen
    assert hass.states.get(entity_id).state == "cleaning"


async def test_pause_at_base_is_delayed_until_stable(
    hass: HomeAssistant, build_device
) -> None:
    """Vor Ablauf der Verzögerung bleibt die vorige Aktivität, danach "paused"."""
    entry, _ = await _setup(hass, build_device)
    entity_id = _vacuum(hass, entry)
    hass.states.async_set(VACUUM, "returning")
    hass.states.async_set(sensor_id("task"), "Area Pause")
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == "returning"
    hass.states.async_set(VACUUM, "docked")
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == "returning"  # noch nicht stabil
    await _after_pause_debounce(hass)
    assert hass.states.get(entity_id).state == "paused"


async def test_pause_timer_cancelled_on_unload(
    hass: HomeAssistant, build_device
) -> None:
    entry, _ = await _setup(hass, build_device)
    hass.states.async_set(VACUUM, "docked")
    hass.states.async_set(sensor_id("task"), "Area Pause")
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    await _after_pause_debounce(hass)  # darf nicht mehr auf die Entität schreiben


async def test_pause_without_robot_status_sensor(
    hass: HomeAssistant, build_device
) -> None:
    """Geräte ohne p_17_49: wie bisher, "pausiert" aus dem Auftragsstatus."""
    entry, _ = await _setup(
        hass, lambda: build_device(skip=("robot_status_p_17_49",))
    )
    assert entry.runtime_data.entity_id("prop_robot_status") is None
    hass.states.async_set(VACUUM, "docked")
    hass.states.async_set(sensor_id("task"), "Area Pause")
    await hass.async_block_till_done()
    await _after_pause_debounce(hass)
    assert hass.states.get(_vacuum(hass, entry)).state == "paused"


async def test_start_still_refused_while_washing_pads(
    hass: HomeAssistant, build_device
) -> None:
    """Auch ohne Dock-Prüfung: Auftragsstatus "Pause" in der Station sperrt den Start."""
    entry, calls = await _setup(hass, build_device, **{CONF_REQUIRE_DOCKED: False})
    hass.states.async_set(VACUUM, "docked")
    hass.states.async_set(sensor_id("task"), "Area Pause")
    hass.states.async_set(sensor_id("robot_status"), "WashMop")
    await hass.async_block_till_done()
    with pytest.raises(ServiceValidationError) as err:
        await _call(hass, "start", _vacuum(hass, entry))
    assert err.value.translation_key == "paused_at_base"
    assert calls == []


async def test_start_refused_when_paused_at_base(
    hass: HomeAssistant, build_device
) -> None:
    """Neuer Raumstart würde ignoriert, Fortsetzen aus der Station ist ungeprüft."""
    entry, calls = await _setup(hass, build_device)
    hass.states.async_set(sensor_id("task"), "Area Pause")
    events = async_capture_events(hass, EVENT_CALL_SERVICE)
    with pytest.raises(ServiceValidationError) as err:
        await _call(hass, "start", _vacuum(hass, entry))
    assert err.value.translation_key == "paused_at_base"
    assert calls == []
    assert _source_calls(events) == []


@pytest.mark.parametrize("value", ["unavailable", "unknown"])
async def test_unavailable_with_source(
    hass: HomeAssistant, build_device, value: str
) -> None:
    entry, _ = await _setup(hass, build_device)
    entity_id = _vacuum(hass, entry)
    hass.states.async_set(VACUUM, value)
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == "unavailable"

    hass.states.async_set(VACUUM, "docked")
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == "docked"


# --- Start ----------------------------------------------------------------


async def test_start_cleans_all_rooms(hass: HomeAssistant, build_device) -> None:
    entry, calls = await _setup(hass, build_device)
    events = async_capture_events(hass, EVENT_CALL_SERVICE)
    await _call(hass, "start", _vacuum(hass, entry))
    ids = ",".join(str(i) for i in ROOMS.values())
    assert _messages(calls) == [
        (notify_id("mode"), "[4]"),
        (notify_id("start"), f'[3, "[{ids}]"]'),
    ]
    assert _source_calls(events) == []


async def test_start_resumes_when_paused(hass: HomeAssistant, build_device) -> None:
    entry, calls = await _setup(hass, build_device)
    hass.states.async_set(VACUUM, "paused")
    events = async_capture_events(hass, EVENT_CALL_SERVICE)
    await _call(hass, "start", _vacuum(hass, entry))
    assert _source_calls(events) == ["start"]
    assert calls == []


async def test_start_without_rooms(hass: HomeAssistant, build_device) -> None:
    entry, calls = await _setup(hass, build_device, rooms={})
    events = async_capture_events(hass, EVENT_CALL_SERVICE)
    with pytest.raises(ServiceValidationError) as err:
        await _call(hass, "start", _vacuum(hass, entry))
    assert err.value.translation_key == "no_rooms"
    assert calls == []
    assert _source_calls(events) == []


@pytest.mark.parametrize("value", ["idle", "cleaning", "returning"])
async def test_start_requires_dock(
    hass: HomeAssistant, build_device, value: str
) -> None:
    entry, calls = await _setup(hass, build_device)
    hass.states.async_set(VACUUM, value)
    events = async_capture_events(hass, EVENT_CALL_SERVICE)
    with pytest.raises(ServiceValidationError) as err:
        await _call(hass, "start", _vacuum(hass, entry))
    assert err.value.translation_key == "not_docked"
    assert calls == []
    assert _source_calls(events) == []


async def test_start_dock_check_can_be_disabled(
    hass: HomeAssistant, build_device
) -> None:
    entry, calls = await _setup(hass, build_device, **{CONF_REQUIRE_DOCKED: False})
    hass.states.async_set(VACUUM, "idle")
    hass.states.async_set(sensor_id("mode"), "Custom")
    await _call(hass, "start", _vacuum(hass, entry))
    assert [c.data["entity_id"] for c in calls] == [notify_id("start")]


# --- Durchreichen ---------------------------------------------------------


async def test_pause_stop_return_reach_source(
    hass: HomeAssistant, build_device
) -> None:
    entry, calls = await _setup(hass, build_device)
    entity_id = _vacuum(hass, entry)
    hass.states.async_set(VACUUM, "cleaning")
    events = async_capture_events(hass, EVENT_CALL_SERVICE)
    for service in ("pause", "stop", "return_to_base"):
        await _call(hass, service, entity_id)
    assert _source_calls(events) == ["pause", "stop", "return_to_base"]
    assert calls == []


@pytest.mark.parametrize(
    ("source", "task"),
    [
        ("docked", "Area Pause"),  # am Gerät bestätigt
        ("docked", "Full Pause"),
        ("idle", "Area Pause"),
        ("docked", "Area Clean"),  # Mopp waschen vor dem Losfahren, ungetestet
    ],
)
async def test_stop_at_base_ends_open_job(
    hass: HomeAssistant, build_device, source: str, task: str
) -> None:
    """Der Xiaomi-Stopp wirkt in der Station nicht; stop-clean beendet den Auftrag."""
    entry, calls = await _setup(hass, build_device)
    presses = async_mock_service(hass, "button", "press")
    hass.states.async_set(VACUUM, source)
    hass.states.async_set(sensor_id("task"), task)
    events = async_capture_events(hass, EVENT_CALL_SERVICE)
    await _call(hass, "stop", _vacuum(hass, entry))
    assert [c.data["entity_id"] for c in presses] == [button_id("stop_clean")]
    assert _source_calls(events) == []
    assert calls == []


@pytest.mark.parametrize(
    ("source", "task"),
    [
        ("docked", "Idle"),  # nichts offen: wie bisher durchreichen
        ("paused", "Area Pause"),  # pausiert unterwegs
        ("returning", "Area Pause"),
    ],
)
async def test_stop_away_or_without_job_reaches_source(
    hass: HomeAssistant, build_device, source: str, task: str
) -> None:
    entry, _ = await _setup(hass, build_device)
    presses = async_mock_service(hass, "button", "press")
    hass.states.async_set(VACUUM, source)
    hass.states.async_set(sensor_id("task"), task)
    events = async_capture_events(hass, EVENT_CALL_SERVICE)
    await _call(hass, "stop", _vacuum(hass, entry))
    assert _source_calls(events) == ["stop"]
    assert presses == []


async def test_stop_at_base_without_stop_clean_button(
    hass: HomeAssistant, build_device
) -> None:
    """Gerät ohne Taste: Einrichtung klappt, Stopp erklärt den Ausweg."""
    entry, _ = await _setup(
        hass, lambda: build_device(skip=("stop_clean_a_17_3",))
    )
    assert entry.runtime_data.entity_id("act_stop_clean") is None
    presses = async_mock_service(hass, "button", "press")
    hass.states.async_set(sensor_id("task"), "Area Pause")
    events = async_capture_events(hass, EVENT_CALL_SERVICE)
    with pytest.raises(ServiceValidationError) as err:
        await _call(hass, "stop", _vacuum(hass, entry))
    assert err.value.translation_key == "stop_clean_unavailable"
    assert presses == []
    assert _source_calls(events) == []


async def test_stop_at_base_with_disabled_stop_clean_button(
    hass: HomeAssistant, build_device
) -> None:
    """Xiaomi Home legt die Taste an, sie kann aber deaktiviert sein (kein Zustand)."""
    entry, _ = await _setup(hass, build_device)
    # Deaktivierte Entitäten stehen in der Registry, haben aber keinen Zustand.
    hass.states.async_remove(button_id("stop_clean"))
    presses = async_mock_service(hass, "button", "press")
    hass.states.async_set(sensor_id("task"), "Area Pause")
    with pytest.raises(ServiceValidationError) as err:
        await _call(hass, "stop", _vacuum(hass, entry))
    assert err.value.translation_key == "stop_clean_unavailable"
    assert err.value.translation_placeholders == {
        "entity_id": button_id("stop_clean")
    }
    assert presses == []


# --- Saugleistung ---------------------------------------------------------


async def test_fan_speed_follows_sensor(hass: HomeAssistant, build_device) -> None:
    entry, _ = await _setup(hass, build_device)
    entity_id = _vacuum(hass, entry)
    assert hass.states.get(entity_id).attributes["fan_speed"] == "quiet"

    hass.states.async_set(sensor_id("fan"), "Max")
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).attributes["fan_speed"] == "max"

    hass.states.async_set(sensor_id("fan"), "unknown")
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).attributes["fan_speed"] is None


async def test_set_fan_speed_sends_global_value(
    hass: HomeAssistant, build_device
) -> None:
    entry, calls = await _setup(hass, build_device)
    await _call(hass, "set_fan_speed", _vacuum(hass, entry), fan_speed="strong")
    assert _messages(calls) == [(notify_id("fan"), "[2]")]


async def test_set_fan_speed_unknown_value(hass: HomeAssistant, build_device) -> None:
    entry, calls = await _setup(hass, build_device)
    with pytest.raises(ServiceValidationError) as err:
        await _call(hass, "set_fan_speed", _vacuum(hass, entry), fan_speed="turbo")
    assert err.value.translation_key == "unknown_fan_speed"
    assert calls == []


async def test_fan_speed_hidden_in_customised_mode(
    hass: HomeAssistant, build_device
) -> None:
    entry, calls = await _setup(hass, build_device)
    entity_id = _vacuum(hass, entry)

    hass.states.async_set(sensor_id("mode"), "Custom")
    await hass.async_block_till_done()
    state = hass.states.get(entity_id)
    assert state.attributes["supported_features"] == FEATURES & ~VacuumEntityFeature.FAN_SPEED
    assert "fan_speed" not in state.attributes
    # Der Dienst lehnt ab, weil das Feature fehlt.
    with pytest.raises(HomeAssistantError):
        await _call(hass, "set_fan_speed", entity_id, fan_speed="max")
    assert calls == []

    hass.states.async_set(sensor_id("mode"), "SweepFirst")
    await hass.async_block_till_done()
    state = hass.states.get(entity_id)
    assert state.attributes["supported_features"] == FEATURES
    assert state.attributes["fan_speed"] == "quiet"


async def test_set_fan_speed_refused_in_customised_mode(
    hass: HomeAssistant, build_device
) -> None:
    """Direkter Aufruf, auch wenn der Modus gerade erst gewechselt hat."""
    entry, calls = await _setup(hass, build_device)
    entity = hass.data[VACUUM_DOMAIN].get_entity(_vacuum(hass, entry))
    hass.states.async_set(sensor_id("mode"), "Custom")
    with pytest.raises(ServiceValidationError) as err:
        await entity.async_set_fan_speed("max")
    assert err.value.translation_key == "fan_speed_customised"
    assert calls == []


async def test_set_fan_speed_while_cleaning_in_other_mode(
    hass: HomeAssistant, build_device
) -> None:
    entry, calls = await _setup(hass, build_device)
    hass.states.async_set(VACUUM, "cleaning")
    await _call(hass, "set_fan_speed", _vacuum(hass, entry), fan_speed="max")
    assert _messages(calls) == [(notify_id("fan"), "[3]")]


async def test_cleaning_mode_attribute(hass: HomeAssistant, build_device) -> None:
    entry, _ = await _setup(hass, build_device)
    entity_id = _vacuum(hass, entry)
    assert hass.states.get(entity_id).attributes["cleaning_mode"] == "sweep"

    for sensor, option in (("Custom", "custom"), ("BothWork", "both"), ("unknown", None)):
        hass.states.async_set(sensor_id("mode"), sensor)
        await hass.async_block_till_done()
        assert hass.states.get(entity_id).attributes["cleaning_mode"] == option


# --- Bereiche -------------------------------------------------------------


async def test_get_segments_returns_learned_rooms(
    hass: HomeAssistant, build_device
) -> None:
    entry, _ = await _setup(hass, build_device)
    entity = hass.data[VACUUM_DOMAIN].get_entity(_vacuum(hass, entry))
    segments = await entity.async_get_segments()
    assert [(s.id, s.name) for s in segments] == [
        (str(room_id), name) for name, room_id in ROOMS.items()
    ]


async def test_clean_area_keeps_order(hass: HomeAssistant, build_device) -> None:
    entry, calls = await _setup(hass, build_device)
    entity_id = _vacuum(hass, entry)
    areas = ar.async_get(hass)
    office = areas.async_create("Office").id
    kitchen = areas.async_create("Kitchen").id
    living = areas.async_create("Living room").id
    _set_registry_options(
        hass,
        entity_id,
        area_mapping={kitchen: ["4"], office: ["12"], living: ["3", "5"]},
        last_seen_segments=_last_seen(ROOMS),
    )
    await hass.async_block_till_done()

    await _call(hass, "clean_area", entity_id, cleaning_area_id=[office, living, kitchen])
    assert _messages(calls)[-1] == (notify_id("start"), '[3, "[12,3,5,4]"]')


async def test_clean_segments_unknown_id(hass: HomeAssistant, build_device) -> None:
    entry, calls = await _setup(hass, build_device)
    entity = hass.data[VACUUM_DOMAIN].get_entity(_vacuum(hass, entry))
    with pytest.raises(ServiceValidationError) as err:
        await entity.async_clean_segments(["4", "99"])
    assert err.value.translation_key == "unknown_segment"
    assert calls == []


async def test_clean_segments_empty_list(hass: HomeAssistant, build_device) -> None:
    entry, calls = await _setup(hass, build_device)
    entity = hass.data[VACUUM_DOMAIN].get_entity(_vacuum(hass, entry))
    with pytest.raises(ServiceValidationError) as err:
        await entity.async_clean_segments([])
    assert err.value.translation_key == "no_rooms_selected"
    assert calls == []


async def test_clean_area_requires_dock(hass: HomeAssistant, build_device) -> None:
    entry, calls = await _setup(hass, build_device)
    entity_id = _vacuum(hass, entry)
    kitchen = ar.async_get(hass).async_create("Kitchen").id
    _set_registry_options(hass, entity_id, area_mapping={kitchen: ["4"]})
    hass.states.async_set(VACUUM, "cleaning")
    with pytest.raises(ServiceValidationError) as err:
        await _call(hass, "clean_area", entity_id, cleaning_area_id=[kitchen])
    assert err.value.translation_key == "not_docked"
    assert calls == []


# --- Geänderte Segmente ---------------------------------------------------


async def _reload(hass: HomeAssistant, entry) -> None:
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()


def _assert_added(hass: HomeAssistant, entity_id: str) -> None:
    """Die Prüfung läuft beim Hinzufügen; ein Fehler dort ließe die Entität weg."""
    assert hass.states.get(entity_id).state == "docked"


async def test_no_issue_without_mapping(hass: HomeAssistant, build_device) -> None:
    entry, _ = await _setup(hass, build_device)
    entity_id = _vacuum(hass, entry)
    # Raum-IDs ändern sich, aber ohne gespeicherte Zuordnung gibt es nichts zu melden.
    await hass.services.async_call(
        DOMAIN, "forget_room", {"name": "Flur"}, blocking=True
    )
    await hass.async_block_till_done()
    _assert_added(hass, entity_id)
    assert _segments_issue(hass, entity_id) is None


async def test_no_issue_when_ids_equal(hass: HomeAssistant, build_device) -> None:
    entry, _ = await _setup(hass, build_device)
    entity_id = _vacuum(hass, entry)
    _set_registry_options(hass, entity_id, last_seen_segments=_last_seen(ROOMS))
    await _reload(hass, entry)
    _assert_added(hass, entity_id)
    assert _segments_issue(hass, entity_id) is None


async def test_no_issue_on_rename(hass: HomeAssistant, build_device) -> None:
    entry, _ = await _setup(hass, build_device)
    entity_id = _vacuum(hass, entry)
    renamed = {f"{name} (old)": room_id for name, room_id in ROOMS.items()}
    _set_registry_options(hass, entity_id, last_seen_segments=_last_seen(renamed))
    await _reload(hass, entry)
    _assert_added(hass, entity_id)
    assert _segments_issue(hass, entity_id) is None


async def test_issue_when_room_learned(hass: HomeAssistant, build_device) -> None:
    entry, _ = await _setup(hass, build_device)
    entity_id = _vacuum(hass, entry)
    _set_registry_options(hass, entity_id, last_seen_segments=_last_seen(ROOMS))
    await hass.async_block_till_done()

    task = hass.async_create_task(
        hass.services.async_call(
            DOMAIN, "learn_room", {"name": "Bad", "timeout": 10}, blocking=True
        )
    )
    await asyncio.sleep(0.05)
    hass.states.async_set(sensor_id("values"), "[7]")
    await asyncio.wait_for(task, 5)
    await hass.async_block_till_done()
    assert _segments_issue(hass, entity_id) is not None


async def test_stale_issue_cleared_when_ids_match_again(
    hass: HomeAssistant, build_device
) -> None:
    entry, _ = await _setup(hass, build_device)
    entity_id = _vacuum(hass, entry)
    _set_registry_options(hass, entity_id, last_seen_segments=_last_seen(ROOMS))
    await hass.async_block_till_done()

    await hass.services.async_call(
        DOMAIN, "forget_room", {"name": "Flur"}, blocking=True
    )
    await hass.async_block_till_done()
    assert _segments_issue(hass, entity_id) is not None

    # Raum wieder eintragen: die IDs passen wieder zur gespeicherten Zuordnung.
    hass.config_entries.async_update_entry(entry, options={**entry.options, "rooms": ROOMS})
    await hass.async_block_till_done()
    _assert_added(hass, entity_id)
    assert _segments_issue(hass, entity_id) is None


async def test_issue_when_room_forgotten(hass: HomeAssistant, build_device) -> None:
    entry, _ = await _setup(hass, build_device)
    entity_id = _vacuum(hass, entry)
    _set_registry_options(hass, entity_id, last_seen_segments=_last_seen(ROOMS))
    await hass.async_block_till_done()
    assert _segments_issue(hass, entity_id) is None

    # Entfernen lädt den Eintrag neu, die Entität vergleicht beim Hinzufügen.
    await hass.services.async_call(
        DOMAIN, "forget_room", {"name": "Flur"}, blocking=True
    )
    await hass.async_block_till_done()
    assert _segments_issue(hass, entity_id) is not None


async def test_issue_when_ids_change_in_options(
    hass: HomeAssistant, build_device
) -> None:
    entry, _ = await _setup(hass, build_device)
    entity_id = _vacuum(hass, entry)
    _set_registry_options(hass, entity_id, last_seen_segments=_last_seen(ROOMS))
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "rooms"}
    )
    await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"rooms": "Küche=4\nWohnzimmer=3\nFlur=5\nBüro=12\nBad=7", CONF_REQUIRE_DOCKED: True},
    )
    await hass.async_block_till_done()
    assert _segments_issue(hass, entity_id) is not None
