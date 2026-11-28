"""Einstellungen für einen einzelnen Lauf (Overrides) und Nässe-Abgleich."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
import voluptuous as vol
from pytest_homeassistant_custom_component.common import mock_restore_cache

from homeassistant.core import HomeAssistant, ServiceCall, State
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.util.yaml import load_yaml_dict

from custom_components.miot_vacuum_rooms import const
from custom_components.miot_vacuum_rooms.const import DOMAIN, OVERRIDE_KEYS, SELECTS

from .conftest import VACUUM, notify_id, sensor_id
from .test_integration import _select, _setup, _starts, robot_idle

FLUR = '[3, "[5]"]'
KUECHE = '[3, "[4]"]'
FLOOR = '[1, "[]"]'
ALL_GLOBAL = {
    "mode": "both",
    "fan": "max",
    "water": "high",
    "count": "twice",
    "route": "fast",
}
WATER_SELECT = "select.robbi_water_level"
COMPONENT = Path(const.__file__).parent
SERVICES = [("clean_rooms", {"rooms": ["Flur"]}), ("clean_floor", {})]


def _messages(calls: list[ServiceCall]) -> list[tuple[str, str]]:
    return [(c.data["entity_id"], c.data["message"]) for c in calls]


async def _settle() -> None:
    """Lässt wartende Tasks laufen (Listener, Lock, Startverifikation)."""
    await asyncio.sleep(0.05)


async def _robot_setup(
    hass: HomeAssistant, build_device, *, follows=lambda key: True
):
    """Integration mit einem Mock-Roboter, dessen Sensoren allen Optionen folgen.

    Der Sensor einer Option folgt dem Befehl nur, wenn follows(Schlüssel) wahr ist.
    """
    entry, _ = await _setup(hass, build_device)
    calls: list[ServiceCall] = []

    async def _send_message(call: ServiceCall) -> None:
        calls.append(call)
        message = json.loads(call.data["message"])
        if call.data["entity_id"] == notify_id("start"):
            clean_type, values = message
            hass.states.async_set(
                sensor_id("task"), "Full Clean" if clean_type == 1 else "Area Clean"
            )
            hass.states.async_set(sensor_id("values"), values)
            return
        for key, spec in SELECTS.items():
            if call.data["entity_id"] != notify_id(key) or spec["sensor"] is None:
                continue
            for value, sensor_value in spec["options"].values():
                if [value] == message and follows(key):
                    hass.states.async_set(sensor_id(key), sensor_value)

    hass.services.async_register("notify", "send_message", _send_message)
    return entry, entry.runtime_data, calls


async def _clean(controller, target: str, **kwargs) -> None:
    if target == "rooms":
        await controller.async_clean_rooms(["Flur"], **kwargs)
    else:
        await controller.async_clean_floor(**kwargs)


@pytest.fixture
def fast_option_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "custom_components.miot_vacuum_rooms.controller.WAIT_MODE_SECONDS", 0.2
    )


def test_override_keys_match_selects() -> None:
    assert OVERRIDE_KEYS == ("mode", "fan", "water", "count", "route")
    assert set(OVERRIDE_KEYS) == set(SELECTS)


# --- Anwenden ---------------------------------------------------------------


@pytest.mark.parametrize(("target", "start"), [("rooms", FLUR), ("floor", FLOOR)])
@pytest.mark.parametrize("use_app_settings", [True, False])
async def test_global_overrides_in_fixed_order(
    hass: HomeAssistant, build_device, target: str, start: str, use_app_settings: bool
) -> None:
    """Modus zuerst, dann der Rest; der Schalter bleibt, wie er ist."""
    _, controller, calls = await _robot_setup(hass, build_device)
    controller.use_app_room_settings = use_app_settings
    overrides = dict(reversed(ALL_GLOBAL.items()))
    await _clean(controller, target, overrides=overrides)
    assert _messages(calls) == [
        (notify_id("mode"), "[0]"),
        (notify_id("fan"), "[3]"),
        (notify_id("water"), "[2]"),
        (notify_id("count"), "[2]"),
        (notify_id("route"), "[0]"),
        (notify_id("start"), start),
    ]
    assert controller.use_app_room_settings is use_app_settings
    # Nichts wird zurückgesetzt
    assert hass.states.get(sensor_id("mode")).state == "BothWork"
    assert hass.states.get(sensor_id("count")).state == "Twice"


async def test_global_mode_leaves_customised_with_switch_on(
    hass: HomeAssistant, build_device
) -> None:
    _, controller, calls = await _robot_setup(hass, build_device)
    hass.states.async_set(sensor_id("mode"), "Custom")
    await controller.async_clean_rooms(
        ["Flur"], overrides={"mode": "mop", "count": "twice"}
    )
    assert _messages(calls) == [
        (notify_id("mode"), "[2]"),
        (notify_id("count"), "[2]"),
        (notify_id("start"), FLUR),
    ]


async def test_overrides_without_mode_keep_the_global_mode(
    hass: HomeAssistant, build_device
) -> None:
    """Auch mit eingeschaltetem Schalter wird nicht auf Personalisieren gestellt."""
    _, controller, calls = await _robot_setup(hass, build_device)
    assert controller.use_app_room_settings
    await controller.async_clean_rooms(["Flur"], overrides={"fan": "strong"})
    assert _messages(calls) == [
        (notify_id("fan"), "[2]"),
        (notify_id("start"), FLUR),
    ]
    assert hass.states.get(sensor_id("mode")).state == "OnlySweep"


async def test_matching_sensors_are_skipped(hass: HomeAssistant, build_device) -> None:
    """Nur die Nässe (ohne Sensor) wird immer gesendet."""
    _, controller, calls = await _robot_setup(hass, build_device)
    overrides = {
        "mode": "sweep",
        "fan": "quiet",
        "water": "low",
        "count": "once",
        "route": "deep",
    }
    await controller.async_clean_rooms(["Flur"], overrides=overrides)
    assert _messages(calls) == [
        (notify_id("water"), "[0]"),
        (notify_id("start"), FLUR),
    ]


@pytest.mark.parametrize("use_app_settings", [True, False])
async def test_custom_mode_alone(
    hass: HomeAssistant, build_device, use_app_settings: bool
) -> None:
    _, controller, calls = await _robot_setup(hass, build_device)
    controller.use_app_room_settings = use_app_settings
    await controller.async_clean_rooms(["Flur"], overrides={"mode": "custom"})
    assert _messages(calls) == [
        (notify_id("mode"), "[4]"),
        (notify_id("start"), FLUR),
    ]
    assert controller.use_app_room_settings is use_app_settings


async def test_custom_mode_already_set_is_not_sent_again(
    hass: HomeAssistant, build_device
) -> None:
    _, controller, calls = await _robot_setup(hass, build_device)
    controller.use_app_room_settings = False
    hass.states.async_set(sensor_id("mode"), "Custom")
    await controller.async_clean_rooms(["Flur"], overrides={"mode": "custom"})
    assert _messages(calls) == [(notify_id("start"), FLUR)]


@pytest.mark.parametrize("overrides", [None, {}])
async def test_without_overrides_unchanged(
    hass: HomeAssistant, build_device, overrides: dict | None
) -> None:
    _, controller, calls = await _robot_setup(hass, build_device)
    await controller.async_clean_floor(overrides=overrides)
    robot_idle(hass)
    await controller.async_clean_rooms(["Flur"], overrides=overrides)
    robot_idle(hass)
    controller.use_app_room_settings = False
    with pytest.raises(ServiceValidationError) as err:
        await controller.async_clean_rooms(["Flur"], overrides=overrides)
    assert err.value.translation_key == "custom_mode_with_global_settings"
    assert _messages(calls) == [
        (notify_id("start"), FLOOR),
        (notify_id("mode"), "[4]"),
        (notify_id("start"), FLUR),
    ]


async def test_not_ready_sends_no_overrides(hass: HomeAssistant, build_device) -> None:
    _, controller, calls = await _robot_setup(hass, build_device)
    hass.states.async_set(VACUUM, "cleaning")
    with pytest.raises(ServiceValidationError) as err:
        await controller.async_clean_rooms(["Flur"], overrides=ALL_GLOBAL)
    assert err.value.translation_key == "not_docked"
    assert calls == []


# --- Ablehnen ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("target", "overrides", "key"),
    [
        ("rooms", {"mode": "custom", "fan": "max"}, "custom_mode_with_overrides"),
        ("rooms", {"water": "low", "mode": "custom"}, "custom_mode_with_overrides"),
        ("rooms", {"mode": "custom", "count": "twice"}, "custom_mode_with_overrides"),
        ("rooms", {"mode": "custom", "route": "deep"}, "custom_mode_with_overrides"),
        ("floor", {"mode": "custom"}, "custom_mode_not_allowed_for_floor"),
        (
            "floor",
            {"mode": "custom", "fan": "max"},
            "custom_mode_not_allowed_for_floor",
        ),
        ("rooms", {"speed": "max"}, "invalid_override"),
        ("rooms", {"fan": "turbo"}, "invalid_override"),
        ("rooms", {"fan": ["max"]}, "invalid_override"),
        ("floor", {"count": "thrice"}, "invalid_override"),
    ],
)
async def test_invalid_overrides_fail_before_the_queue(
    hass: HomeAssistant, build_device, target: str, overrides: dict, key: str
) -> None:
    """Auch mit wait und belegter Warteschlange kommt der Fehler sofort."""
    _, controller, calls = await _robot_setup(hass, build_device)
    hass.states.async_set(VACUUM, "cleaning")
    holder = hass.async_create_task(controller.async_clean_rooms(["Küche"], wait=60))
    await _settle()
    async with asyncio.timeout(1):
        with pytest.raises(ServiceValidationError) as err:
            await _clean(controller, target, wait=60, overrides=overrides)
    assert err.value.translation_key == key
    assert len(controller._jobs) == 1
    holder.cancel()
    with pytest.raises(asyncio.CancelledError):
        await holder
    assert calls == []


@pytest.mark.parametrize("target", ["rooms", "floor"])
@pytest.mark.parametrize(
    "overrides", [{"fan": "max"}, {"water": "low"}, {"count": "once", "route": "deep"}]
)
async def test_overrides_in_customised_mode_need_a_mode(
    hass: HomeAssistant, build_device, target: str, overrides: dict
) -> None:
    _, controller, calls = await _robot_setup(hass, build_device)
    hass.states.async_set(sensor_id("mode"), "Custom")
    with pytest.raises(ServiceValidationError) as err:
        await _clean(controller, target, overrides=overrides)
    assert err.value.translation_key == "overrides_require_mode"
    assert calls == []
    assert controller.remembered_option("water") is None
    assert not controller._start_lock.locked()


# --- Bestätigung bleibt aus --------------------------------------------------


async def test_option_timeout_aborts_and_frees_the_queue(
    hass: HomeAssistant, build_device, fast_option_wait
) -> None:
    _, controller, calls = await _robot_setup(
        hass, build_device, follows=lambda key: key != "count"
    )
    first = hass.async_create_task(
        controller.async_clean_rooms(["Flur"], wait=60, overrides=ALL_GLOBAL)
    )
    second = hass.async_create_task(
        controller.async_clean_rooms(["Küche"], wait=60, overrides={"fan": "max"})
    )
    with pytest.raises(HomeAssistantError) as err:
        await first
    assert err.value.translation_key == "option_timeout"
    assert err.value.translation_placeholders == {"option": "count", "value": "twice"}
    assert not isinstance(err.value, ServiceValidationError)
    await second
    # Nach dem Fehler folgt weder route noch der Start des ersten Aufrufs
    assert _messages(calls) == [
        (notify_id("mode"), "[0]"),
        (notify_id("fan"), "[3]"),
        (notify_id("water"), "[2]"),
        (notify_id("count"), "[2]"),
        (notify_id("start"), KUECHE),
    ]
    assert not controller._start_lock.locked()


@pytest.mark.parametrize(
    ("mode", "key"), [("custom", "mode_timeout"), ("mop", "option_timeout")]
)
async def test_mode_not_confirmed(
    hass: HomeAssistant, build_device, fast_option_wait, mode: str, key: str
) -> None:
    _, controller, calls = await _robot_setup(
        hass, build_device, follows=lambda key: False
    )
    with pytest.raises(HomeAssistantError) as err:
        await controller.async_clean_rooms(["Flur"], overrides={"mode": mode})
    assert err.value.translation_key == key
    assert _starts(calls) == []
    assert not controller._start_lock.locked()


async def test_missing_sensor_sends_nothing(hass: HomeAssistant, build_device) -> None:
    _, controller, calls = await _robot_setup(hass, build_device)
    er.async_get(hass).async_remove(sensor_id("fan"))
    with pytest.raises(HomeAssistantError) as err:
        await controller.async_clean_rooms(["Flur"], overrides={"fan": "max"})
    assert err.value.translation_key == "source_missing"
    assert calls == []


def _break_command(hass: HomeAssistant, key: str, problem: str) -> None:
    """Die Befehlsentität fällt aus oder wird deaktiviert."""
    if problem == "unavailable":
        hass.states.async_set(notify_id(key), "unavailable")
    else:
        er.async_get(hass).async_update_entity(
            notify_id(key), disabled_by=er.RegistryEntryDisabler.USER
        )


@pytest.mark.parametrize("problem", ["unavailable", "disabled"])
@pytest.mark.parametrize(
    ("target", "key"), [("rooms", "water"), ("floor", "water"), ("rooms", "route")]
)
async def test_broken_command_sends_nothing(
    hass: HomeAssistant, build_device, target: str, key: str, problem: str
) -> None:
    """Auch die Einstellungen davor werden nicht gesendet, und es wird nicht gewartet."""
    _, controller, calls = await _robot_setup(hass, build_device)
    _break_command(hass, key, problem)
    with pytest.raises(HomeAssistantError) as err:
        async with asyncio.timeout(1):
            await _clean(controller, target, overrides=ALL_GLOBAL)
    assert err.value.translation_key == "option_unavailable"
    assert err.value.translation_placeholders == {
        "option": key,
        "entity_id": notify_id(key),
    }
    assert calls == []
    assert controller.remembered_option("water") is None
    assert not controller._start_lock.locked()


async def test_missing_command_sends_nothing(hass: HomeAssistant, build_device) -> None:
    _, controller, calls = await _robot_setup(hass, build_device)
    er.async_get(hass).async_remove(notify_id("water"))
    with pytest.raises(HomeAssistantError) as err:
        await controller.async_clean_rooms(["Flur"], overrides=ALL_GLOBAL)
    assert err.value.translation_key == "source_missing"
    assert calls == []


@pytest.mark.parametrize("problem", ["unavailable", "disabled"])
async def test_command_breaks_during_an_earlier_option(
    hass: HomeAssistant, build_device, problem: str
) -> None:
    _, controller, calls = await _robot_setup(
        hass, build_device, follows=lambda option_key: option_key != "mode"
    )
    task = hass.async_create_task(
        controller.async_clean_rooms(
            ["Flur"], overrides={"mode": "both", "water": "high"}
        )
    )
    await _settle()
    assert _messages(calls) == [(notify_id("mode"), "[0]")]
    _break_command(hass, "water", problem)
    hass.states.async_set(sensor_id("mode"), "BothWork")
    with pytest.raises(HomeAssistantError) as err:
        async with asyncio.timeout(1):
            await task
    assert err.value.translation_key == "option_unavailable"
    assert _messages(calls) == [(notify_id("mode"), "[0]")]
    assert controller.remembered_option("water") is None
    assert not controller._start_lock.locked()


async def test_only_needed_commands_are_checked(
    hass: HomeAssistant, build_device
) -> None:
    """Passt der Sensor schon, stört der Ausfall nicht; "unknown" ist verfügbar."""
    _, controller, calls = await _robot_setup(hass, build_device)
    _break_command(hass, "fan", "unavailable")
    _break_command(hass, "route", "disabled")
    hass.states.async_set(notify_id("water"), "unknown")
    await controller.async_clean_rooms(
        ["Flur"], overrides={"fan": "quiet", "water": "low"}
    )
    assert _messages(calls) == [
        (notify_id("water"), "[0]"),
        (notify_id("start"), FLUR),
    ]


async def test_without_overrides_commands_are_not_checked(
    hass: HomeAssistant, build_device
) -> None:
    _, controller, calls = await _robot_setup(hass, build_device)
    _break_command(hass, "mode", "unavailable")
    await controller.async_clean_rooms(["Flur"])
    assert _messages(calls) == [
        (notify_id("mode"), "[4]"),
        (notify_id("start"), FLUR),
    ]


async def test_stop_while_option_is_unconfirmed(
    hass: HomeAssistant, build_device
) -> None:
    _, controller, calls = await _robot_setup(
        hass, build_device, follows=lambda key: key != "fan"
    )
    task = hass.async_create_task(
        controller.async_clean_rooms(["Flur"], wait=60, overrides=ALL_GLOBAL)
    )
    await _settle()
    assert _messages(calls)[-1] == (notify_id("fan"), "[3]")
    controller.async_cancel_start()
    with pytest.raises(HomeAssistantError) as err:
        await task
    assert err.value.translation_key == "start_cancelled"
    hass.states.async_set(sensor_id("fan"), "Max")
    await _settle()
    assert _messages(calls)[-1] == (notify_id("fan"), "[3]")
    assert not controller._start_lock.locked()


@pytest.mark.parametrize("target", ["rooms", "floor"])
@pytest.mark.parametrize(
    ("vacuum", "task_state", "key"),
    [
        ("cleaning", "Area Clean", "not_docked"),
        ("docked", "Area Pause", "job_pending"),
        ("unavailable", "unavailable", "vacuum_unavailable"),
    ],
)
async def test_not_ready_after_confirmation_sends_no_start(
    hass: HomeAssistant,
    build_device,
    target: str,
    vacuum: str,
    task_state: str,
    key: str,
) -> None:
    """Während der Bestätigung beginnt ein fremder Auftrag oder der Roboter fällt aus."""
    _, controller, calls = await _robot_setup(
        hass, build_device, follows=lambda option_key: option_key != "fan"
    )
    task = hass.async_create_task(
        _clean(controller, target, wait=60, overrides={"fan": "max"})
    )
    await _settle()
    assert _messages(calls) == [(notify_id("fan"), "[3]")]
    hass.states.async_set(VACUUM, vacuum)
    hass.states.async_set(sensor_id("task"), task_state)
    hass.states.async_set(sensor_id("fan"), "Max")
    with pytest.raises(ServiceValidationError) as err:
        async with asyncio.timeout(1):
            await task
    assert err.value.translation_key == key
    assert _messages(calls) == [(notify_id("fan"), "[3]")]
    assert not controller._start_lock.locked()


async def test_not_ready_mid_overrides_stops_sending_later_options(
    hass: HomeAssistant, build_device
) -> None:
    """Wird der Roboter während einer früheren Option belegt, folgen keine weiteren."""
    _, controller, calls = await _robot_setup(
        hass, build_device, follows=lambda option_key: option_key != "mode"
    )
    task = hass.async_create_task(
        controller.async_clean_rooms(["Flur"], wait=60, overrides=ALL_GLOBAL)
    )
    await _settle()
    assert _messages(calls) == [(notify_id("mode"), "[0]")]
    hass.states.async_set(VACUUM, "cleaning")
    hass.states.async_set(sensor_id("task"), "Area Clean")
    hass.states.async_set(sensor_id("mode"), "BothWork")
    with pytest.raises(ServiceValidationError) as err:
        async with asyncio.timeout(1):
            await task
    assert err.value.translation_key == "not_docked"
    assert _messages(calls) == [(notify_id("mode"), "[0]")]
    assert controller.remembered_option("water") is None
    assert not controller._start_lock.locked()


async def test_unload_while_option_is_unconfirmed(
    hass: HomeAssistant, build_device
) -> None:
    entry, controller, calls = await _robot_setup(
        hass, build_device, follows=lambda key: key != "fan"
    )
    task = hass.async_create_task(
        controller.async_clean_floor(wait=60, overrides=ALL_GLOBAL)
    )
    await _settle()
    assert _messages(calls)[-1] == (notify_id("fan"), "[3]")
    assert await hass.config_entries.async_unload(entry.entry_id)
    with pytest.raises(HomeAssistantError) as err:
        await task
    assert err.value.translation_key == "wait_cancelled"
    hass.states.async_set(sensor_id("fan"), "Max")
    await _settle()
    assert _messages(calls)[-1] == (notify_id("fan"), "[3]")


# --- Warteschlange ----------------------------------------------------------


async def test_queued_starts_keep_their_own_overrides(
    hass: HomeAssistant, build_device
) -> None:
    _, controller, calls = await _robot_setup(hass, build_device)
    hass.states.async_set(VACUUM, "cleaning")
    first_overrides = {"mode": "mop", "count": "twice", "water": "high"}
    first = hass.async_create_task(
        controller.async_clean_rooms(["Küche"], wait=60, overrides=first_overrides)
    )
    second = hass.async_create_task(
        controller.async_clean_rooms(
            ["Flur"], wait=60, overrides={"mode": "sweep", "count": "once"}
        )
    )
    third = hass.async_create_task(controller.async_clean_rooms(["Flur"], wait=60))
    await _settle()
    assert calls == []
    # Spätere Änderungen am übergebenen Dict wirken nicht auf den Start
    first_overrides["mode"] = "both"
    hass.states.async_set(VACUUM, "docked")
    await first
    await _settle()
    first_messages = [
        (notify_id("mode"), "[2]"),
        (notify_id("water"), "[2]"),
        (notify_id("count"), "[2]"),
        (notify_id("start"), KUECHE),
    ]
    # Der zweite Aufruf ändert nichts, solange der erste Auftrag offen ist
    assert _messages(calls) == first_messages
    robot_idle(hass)
    await second
    second_messages = [
        (notify_id("mode"), "[1]"),
        (notify_id("count"), "[1]"),
        (notify_id("start"), FLUR),
    ]
    assert _messages(calls) == first_messages + second_messages
    robot_idle(hass)
    await third
    # Ohne Overrides gilt wieder der Schalter (Personalisieren)
    assert _messages(calls)[-2:] == [
        (notify_id("mode"), "[4]"),
        (notify_id("start"), FLUR),
    ]


# --- Nässe ohne Sensor ------------------------------------------------------


async def test_water_select_follows_overrides(
    hass: HomeAssistant, build_device
) -> None:
    entry, controller, _ = await _robot_setup(hass, build_device)
    assert _select(hass, entry, "water") == WATER_SELECT
    assert hass.states.get(WATER_SELECT).state == "unknown"
    await controller.async_clean_rooms(["Flur"], overrides={"water": "high"})
    assert hass.states.get(WATER_SELECT).state == "high"
    robot_idle(hass)
    await controller.async_clean_floor(overrides={"water": "low"})
    assert hass.states.get(WATER_SELECT).state == "low"
    # Auch das Auswahlfeld setzt den Wert über den Controller
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": WATER_SELECT, "option": "medium"},
        blocking=True,
    )
    assert hass.states.get(WATER_SELECT).state == "medium"
    assert controller.remembered_option("water") == "medium"


async def test_water_not_remembered_when_sending_fails(
    hass: HomeAssistant, build_device
) -> None:
    _, controller, _ = await _robot_setup(hass, build_device)

    async def _fail(call: ServiceCall) -> None:
        raise HomeAssistantError("offline")

    hass.services.async_register("notify", "send_message", _fail)
    with pytest.raises(HomeAssistantError):
        await controller.async_clean_rooms(["Flur"], overrides={"water": "high"})
    assert controller.remembered_option("water") is None
    assert hass.states.get(WATER_SELECT).state == "unknown"


async def test_water_restored_into_controller(
    hass: HomeAssistant, build_device
) -> None:
    mock_restore_cache(hass, [State(WATER_SELECT, "medium")])
    _, controller, _ = await _robot_setup(hass, build_device)
    assert hass.states.get(WATER_SELECT).state == "medium"
    assert controller.remembered_option("water") == "medium"


async def test_invalid_restored_water_is_ignored(
    hass: HomeAssistant, build_device
) -> None:
    mock_restore_cache(hass, [State(WATER_SELECT, "soaked")])
    _, controller, _ = await _robot_setup(hass, build_device)
    assert hass.states.get(WATER_SELECT).state == "unknown"
    assert controller.remembered_option("water") is None


async def test_restore_does_not_replace_a_newer_value(
    hass: HomeAssistant, build_device
) -> None:
    _, controller, _ = await _robot_setup(hass, build_device)
    await controller.async_set_option("water", "high")
    controller.async_restore_option("water", "low")
    assert controller.remembered_option("water") == "high"


async def test_renamed_water_select_keeps_the_newer_value(
    hass: HomeAssistant, build_device
) -> None:
    """Beim Umbenennen wird neu angemeldet, ein alter Wert ersetzt den neuen nicht."""
    renamed = "select.renamed_water"
    mock_restore_cache(hass, [State(renamed, "medium")])
    _, controller, _ = await _robot_setup(hass, build_device)
    await controller.async_clean_rooms(["Flur"], overrides={"water": "low"})
    robot_idle(hass)
    er.async_get(hass).async_update_entity(WATER_SELECT, new_entity_id=renamed)
    await hass.async_block_till_done()
    assert hass.states.get(WATER_SELECT) is None
    assert hass.states.get(renamed).state == "low"
    assert len(controller._option_listeners["water"]) == 1
    await controller.async_clean_rooms(["Flur"], overrides={"water": "high"})
    assert hass.states.get(renamed).state == "high"


async def test_water_survives_reload(hass: HomeAssistant, build_device) -> None:
    entry, controller, _ = await _robot_setup(hass, build_device)
    await controller.async_clean_rooms(["Flur"], overrides={"water": "high"})
    robot_idle(hass)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data is not controller
    assert entry.runtime_data.remembered_option("water") == "high"
    assert hass.states.get(WATER_SELECT).state == "high"
    # Das alte Auswahlfeld hat sich abgemeldet
    assert controller._option_listeners["water"] == []
    await entry.runtime_data.async_clean_rooms(["Flur"], overrides={"water": "low"})
    assert hass.states.get(WATER_SELECT).state == "low"


# --- Dienste ----------------------------------------------------------------


@pytest.mark.parametrize(("service", "data"), SERVICES)
async def test_service_passes_overrides(
    hass: HomeAssistant, build_device, service: str, data: dict
) -> None:
    _, controller, calls = await _robot_setup(hass, build_device)
    await hass.services.async_call(
        DOMAIN, service, {**data, **ALL_GLOBAL}, blocking=True
    )
    assert _messages(calls) == [
        (notify_id("mode"), "[0]"),
        (notify_id("fan"), "[3]"),
        (notify_id("water"), "[2]"),
        (notify_id("count"), "[2]"),
        (notify_id("route"), "[0]"),
        (notify_id("start"), FLUR if data else FLOOR),
    ]
    assert controller.use_app_room_settings
    assert hass.states.get(WATER_SELECT).state == "high"


async def test_service_custom_mode_with_switch_off(
    hass: HomeAssistant, build_device
) -> None:
    _, controller, calls = await _robot_setup(hass, build_device)
    controller.use_app_room_settings = False
    await hass.services.async_call(
        DOMAIN, "clean_rooms", {"rooms": ["Flur"], "mode": "custom"}, blocking=True
    )
    assert _messages(calls) == [
        (notify_id("mode"), "[4]"),
        (notify_id("start"), FLUR),
    ]
    assert not controller.use_app_room_settings


@pytest.mark.parametrize(("service", "data"), SERVICES)
async def test_service_rejects_unknown_values(
    hass: HomeAssistant, build_device, service: str, data: dict
) -> None:
    _, _, calls = await _robot_setup(hass, build_device)
    for key in OVERRIDE_KEYS:
        for value in ("turbo", 1, None, ["max"]):
            with pytest.raises(vol.Invalid):
                await hass.services.async_call(
                    DOMAIN, service, {**data, key: value}, blocking=True
                )
    assert calls == []


async def test_service_floor_rejects_custom_mode(
    hass: HomeAssistant, build_device
) -> None:
    _, _, calls = await _robot_setup(hass, build_device)
    with pytest.raises(vol.Invalid):
        await hass.services.async_call(
            DOMAIN, "clean_floor", {"mode": "custom"}, blocking=True
        )
    assert calls == []


async def test_service_rooms_rejects_custom_mode_with_fan(
    hass: HomeAssistant, build_device
) -> None:
    """Auch mit wait und beschäftigtem Roboter kommt der Fehler sofort."""
    _, _, calls = await _robot_setup(hass, build_device)
    hass.states.async_set(VACUUM, "cleaning")
    async with asyncio.timeout(1):
        with pytest.raises(ServiceValidationError) as err:
            await hass.services.async_call(
                DOMAIN,
                "clean_rooms",
                {"rooms": ["Flur"], "mode": "custom", "fan": "max", "wait": 60},
                blocking=True,
            )
    assert err.value.translation_key == "custom_mode_with_overrides"
    assert calls == []


@pytest.mark.parametrize(("service", "data"), SERVICES)
async def test_service_wait_with_overrides(
    hass: HomeAssistant, build_device, service: str, data: dict
) -> None:
    """Die Einstellungen werden erst gesendet, wenn der Roboter bereit ist."""
    _, _, calls = await _robot_setup(hass, build_device)
    hass.states.async_set(VACUUM, "cleaning")
    task = hass.async_create_task(
        hass.services.async_call(
            DOMAIN,
            service,
            {**data, "wait": 60, "mode": "mop", "water": "low"},
            blocking=True,
        )
    )
    await _settle()
    assert not task.done()
    assert calls == []
    hass.states.async_set(VACUUM, "docked")
    await task
    assert _messages(calls) == [
        (notify_id("mode"), "[2]"),
        (notify_id("water"), "[0]"),
        (notify_id("start"), FLUR if data else FLOOR),
    ]


# --- services.yaml und Übersetzungen ----------------------------------------


def _translations(language: str) -> dict:
    path = COMPONENT / "translations" / f"{language}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _keys(value) -> dict | None:
    """Nur die Schlüssel, ohne Texte."""
    if not isinstance(value, dict):
        return None
    return {key: _keys(item) for key, item in value.items()}


@pytest.mark.parametrize("service", ["clean_rooms", "clean_floor"])
def test_service_selectors_match_selects(service: str) -> None:
    fields = load_yaml_dict(str(COMPONENT / "services.yaml"))[service]["fields"]
    for key in OVERRIDE_KEYS:
        options = list(SELECTS[key]["options"])
        if service == "clean_floor" and key == "mode":
            options.remove("custom")
        assert fields[key]["required"] is False
        assert "default" not in fields[key]
        assert fields[key]["selector"] == {
            "select": {"translation_key": key, "options": options}
        }


@pytest.mark.parametrize("language", ["de", "en"])
def test_selector_translations_match_selects(language: str) -> None:
    translations = _translations(language)
    assert set(translations["selector"]) == set(OVERRIDE_KEYS)
    for key in OVERRIDE_KEYS:
        options = translations["selector"][key]["options"]
        assert list(options) == list(SELECTS[key]["options"])
        assert options == translations["entity"]["select"][key]["state"]
        for service in ("clean_rooms", "clean_floor"):
            field = translations["services"][service]["fields"][key]
            assert field["name"] == translations["entity"]["select"][key]["name"]
            assert field["description"]


def test_translations_have_the_same_keys() -> None:
    assert _keys(_translations("de")) == _keys(_translations("en"))
