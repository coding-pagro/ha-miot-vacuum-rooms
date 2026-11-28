"""Warten auf die Station (wait) und Warteschlange der Starts."""

from __future__ import annotations

import asyncio
import json

import pytest
import voluptuous as vol
from pytest_homeassistant_custom_component.common import async_capture_events

from homeassistant.const import EVENT_CALL_SERVICE
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.miot_vacuum_rooms.const import CONF_REQUIRE_DOCKED, DOMAIN

from .conftest import VACUUM, notify_id, sensor_id
from .test_integration import _setup, _starts, robot_idle
from .test_vacuum import _call, _source_calls, _vacuum

FLUR = '[3, "[5]"]'
KUECHE = '[3, "[4]"]'
FLOOR = '[1, "[]"]'


@pytest.fixture
def fast_confirm(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "custom_components.miot_vacuum_rooms.controller.START_CONFIRM_SECONDS", 0.2
    )


async def _settle() -> None:
    """Lässt wartende Tasks laufen (Listener, Lock, Startverifikation)."""
    await asyncio.sleep(0.05)


def _robot_busy(hass: HomeAssistant, state: str = "cleaning") -> None:
    hass.states.async_set(VACUUM, state)
    hass.states.async_set(sensor_id("task"), "Area Clean")


def _robot_ready(hass: HomeAssistant) -> None:
    hass.states.async_set(VACUUM, "docked")
    robot_idle(hass)


async def _ready_setup(hass: HomeAssistant, build_device, **kwargs):
    """Integration mit Modus Personalisieren, Roboter unterwegs."""
    entry, calls = await _setup(hass, build_device, **kwargs)
    hass.states.async_set(sensor_id("mode"), "Custom")
    _robot_busy(hass)
    return entry, entry.runtime_data, calls


async def _expect_error(task: asyncio.Task, key: str) -> HomeAssistantError:
    with pytest.raises(HomeAssistantError) as err:
        await task
    assert err.value.translation_key == key
    return err.value


# --- Warten auf Bereitschaft ------------------------------------------------


async def test_wait_starts_once_docked_and_idle(
    hass: HomeAssistant, build_device
) -> None:
    _, controller, calls = await _ready_setup(hass, build_device)
    task = hass.async_create_task(controller.async_clean_rooms(["Flur"], wait=60))
    await _settle()
    assert not task.done()
    hass.states.async_set(VACUUM, "docked")
    await _settle()
    # Station erreicht, aber der Auftrag ist noch offen (Mopp waschen)
    assert not task.done()
    robot_idle(hass)
    await task
    assert _starts(calls) == [FLUR]


async def test_wait_docked_with_area_pause_waits_for_idle(
    hass: HomeAssistant, build_device
) -> None:
    _, controller, calls = await _ready_setup(hass, build_device)
    hass.states.async_set(VACUUM, "docked")
    hass.states.async_set(sensor_id("task"), "Area Pause")
    task = hass.async_create_task(controller.async_clean_floor(wait=60))
    await _settle()
    assert not task.done()
    assert _starts(calls) == []
    hass.states.async_set(sensor_id("task"), "Idle")
    await task
    assert _starts(calls) == [FLOOR]


@pytest.mark.parametrize("task_state", ["unavailable", "unknown"])
async def test_wait_without_task_status_docked_is_enough(
    hass: HomeAssistant, build_device, task_state: str
) -> None:
    _, controller, calls = await _ready_setup(hass, build_device)
    hass.states.async_set(sensor_id("task"), task_state)
    task = hass.async_create_task(controller.async_clean_rooms(["Flur"], wait=60))
    await _settle()
    assert not task.done()
    hass.states.async_set(VACUUM, "docked")
    await task
    assert _starts(calls) == [FLUR]


async def test_wait_for_available_vacuum_without_require_docked(
    hass: HomeAssistant, build_device
) -> None:
    """Ohne Docked-Prüfung zählen nur Warteschlange und Verfügbarkeit."""
    _, controller, calls = await _ready_setup(
        hass, build_device, **{CONF_REQUIRE_DOCKED: False}
    )
    await controller.async_clean_rooms(["Flur"], wait=60)
    assert _starts(calls) == [FLUR]

    hass.states.async_set(VACUUM, "unavailable")
    task = hass.async_create_task(controller.async_clean_floor(wait=60))
    await _settle()
    assert not task.done()
    hass.states.async_set(VACUUM, "cleaning")
    await task
    assert _starts(calls) == [FLUR, FLOOR]


async def test_wait_timeout_while_waiting_for_ready(
    hass: HomeAssistant, build_device
) -> None:
    _, controller, calls = await _ready_setup(hass, build_device)
    loop = asyncio.get_running_loop()
    begin = loop.time()
    task = hass.async_create_task(controller.async_clean_rooms(["Flur"], wait=0.4))
    err = await _expect_error(task, "wait_timeout")
    assert 0.35 <= loop.time() - begin < 2
    # Gültige Eingabe, nur der Roboter war nicht bereit: kein Validierungsfehler
    assert not isinstance(err, ServiceValidationError)
    assert err.translation_placeholders == {
        "seconds": "0",
        "reason": "cleaning, Area Clean",
    }
    assert _starts(calls) == []
    assert not controller._start_lock.locked()


async def test_unknown_room_fails_before_waiting(
    hass: HomeAssistant, build_device
) -> None:
    _, controller, calls = await _ready_setup(hass, build_device)
    async with asyncio.timeout(1):
        with pytest.raises(ServiceValidationError) as err:
            await controller.async_clean_rooms(["Keller"], wait=60)
    assert err.value.translation_key == "unknown_room"
    assert calls == []


# --- Warteschlange ----------------------------------------------------------


async def test_two_waiting_calls_start_in_order(
    hass: HomeAssistant, build_device
) -> None:
    _, controller, calls = await _ready_setup(hass, build_device)
    first = hass.async_create_task(controller.async_clean_rooms(["Flur"], wait=60))
    second = hass.async_create_task(
        controller.async_clean_rooms(["Küche"], wait=60)
    )
    await _settle()
    _robot_ready(hass)
    await first
    await _settle()
    # Der Roboter hat den ersten Auftrag übernommen, der zweite wartet weiter
    assert _starts(calls) == [FLUR]
    assert not second.done()
    robot_idle(hass)
    await second
    assert _starts(calls) == [FLUR, KUECHE]


async def test_busy_without_wait_rejected(hass: HomeAssistant, build_device) -> None:
    _, controller, calls = await _ready_setup(hass, build_device)
    waiting = hass.async_create_task(
        controller.async_clean_rooms(["Flur"], wait=60)
    )
    await _settle()
    with pytest.raises(ServiceValidationError) as err:
        await controller.async_clean_rooms(["Küche"])
    assert err.value.translation_key == "start_busy"
    with pytest.raises(ServiceValidationError) as err_floor:
        await controller.async_clean_floor()
    assert err_floor.value.translation_key == "start_busy"
    waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    # Nach Abbruch eines wartenden Aufrufs ist die Warteschlange sofort frei
    with pytest.raises(ServiceValidationError) as err_state:
        await controller.async_clean_floor()
    assert err_state.value.translation_key == "not_docked"
    assert _starts(calls) == []


async def test_timeout_while_waiting_for_lock(
    hass: HomeAssistant, build_device
) -> None:
    _, controller, calls = await _ready_setup(hass, build_device)
    holder = hass.async_create_task(controller.async_clean_rooms(["Flur"], wait=60))
    await _settle()
    queued = hass.async_create_task(controller.async_clean_floor(wait=0.3))
    await _settle()
    behind = hass.async_create_task(
        controller.async_clean_rooms(["Küche"], wait=60)
    )
    await _expect_error(queued, "wait_queue_timeout")
    assert not holder.done()
    _robot_ready(hass)
    await holder
    robot_idle(hass)
    await behind
    # Der abgelaufene Aufruf startet nie, der nächste bekommt das Lock
    assert _starts(calls) == [FLUR, KUECHE]


async def test_queue_timeout_while_earlier_start_in_progress(
    hass: HomeAssistant, build_device
) -> None:
    """Blockiert ein aktiver Start bei bereitem Roboter, meldet Timeout die Warteschlange."""
    _, controller, calls = await _ready_setup(
        hass, build_device, start_accepts=lambda n: False
    )
    _robot_ready(hass)
    holder = hass.async_create_task(controller.async_clean_rooms(["Flur"], wait=60))
    await _settle()
    queued = hass.async_create_task(controller.async_clean_floor(wait=0.1))
    err = await _expect_error(queued, "wait_queue_timeout")
    assert err.translation_placeholders == {"seconds": "0", "reason": "docked, Idle"}
    holder.cancel()
    with pytest.raises(asyncio.CancelledError):
        await holder
    assert _starts(calls) == [FLUR]


async def test_shared_deadline_for_lock_and_ready(
    hass: HomeAssistant, build_device
) -> None:
    """Die Zeit in der Warteschlange zählt zur Frist fürs Bereitschaftswarten."""
    _, controller, calls = await _ready_setup(hass, build_device)
    loop = asyncio.get_running_loop()
    holder = hass.async_create_task(controller.async_clean_rooms(["Flur"], wait=1))
    await _settle()
    assert controller._start_lock.locked()
    begin = loop.time()
    queued = hass.async_create_task(controller.async_clean_floor(wait=1.5))
    await _expect_error(holder, "wait_timeout")
    await _expect_error(queued, "wait_timeout")
    elapsed = loop.time() - begin
    # Getrennte Fristen ergäben ~2,45 s
    assert 1.4 <= elapsed < 2.2
    assert _starts(calls) == []


async def test_cancelled_caller_frees_the_queue(
    hass: HomeAssistant, build_device
) -> None:
    _, controller, calls = await _ready_setup(hass, build_device)
    first = hass.async_create_task(controller.async_clean_rooms(["Flur"], wait=60))
    second = hass.async_create_task(
        controller.async_clean_rooms(["Küche"], wait=60)
    )
    await _settle()
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    _robot_ready(hass)
    await second
    await _settle()
    assert _starts(calls) == [KUECHE]
    assert not controller._start_lock.locked()


async def test_start_not_confirmed_frees_the_queue(
    hass: HomeAssistant, build_device, fast_confirm
) -> None:
    _, controller, calls = await _ready_setup(
        hass, build_device, start_accepts=lambda n: n > 3
    )
    _robot_ready(hass)
    first = hass.async_create_task(controller.async_clean_rooms(["Flur"], wait=60))
    second = hass.async_create_task(
        controller.async_clean_rooms(["Küche"], wait=60)
    )
    await _expect_error(first, "start_not_confirmed")
    await second
    assert _starts(calls) == [FLUR] * 3 + [KUECHE]


def _register_robot(hass: HomeAssistant, *, mode_follows) -> list[ServiceCall]:
    """Ersetzt den Mock-Roboter: der Modus folgt nur, wenn mode_follows(n) wahr ist."""
    calls: list[ServiceCall] = []
    mode_values = {"[0]": "BothWork", "[1]": "OnlySweep", "[4]": "Custom"}
    modes = 0

    async def _send_message(call: ServiceCall) -> None:
        nonlocal modes
        calls.append(call)
        if call.data["entity_id"] == notify_id("start"):
            clean_type, values = json.loads(call.data["message"])
            hass.states.async_set(
                sensor_id("task"), "Full Clean" if clean_type == 1 else "Area Clean"
            )
            hass.states.async_set(sensor_id("values"), values)
        if call.data["entity_id"] == notify_id("mode"):
            modes += 1
            if mode_follows(modes):
                hass.states.async_set(
                    sensor_id("mode"), mode_values[call.data["message"]]
                )

    hass.services.async_register("notify", "send_message", _send_message)
    return calls


async def test_mode_timeout_frees_the_queue(
    hass: HomeAssistant, build_device, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "custom_components.miot_vacuum_rooms.controller.WAIT_MODE_SECONDS", 0.2
    )
    _, controller, _ = await _ready_setup(hass, build_device)
    calls = _register_robot(hass, mode_follows=lambda n: n > 1)
    hass.states.async_set(sensor_id("mode"), "OnlySweep")
    _robot_ready(hass)
    first = hass.async_create_task(controller.async_clean_rooms(["Flur"], wait=60))
    second = hass.async_create_task(
        controller.async_clean_rooms(["Küche"], wait=60)
    )
    await _expect_error(first, "mode_timeout")
    await second
    assert _starts(calls) == [KUECHE]


# --- Entladen ---------------------------------------------------------------


async def test_unload_while_waiting_for_ready_or_lock(
    hass: HomeAssistant, build_device
) -> None:
    entry, controller, calls = await _ready_setup(hass, build_device)
    waiting = hass.async_create_task(
        controller.async_clean_rooms(["Flur"], wait=60)
    )
    queued = hass.async_create_task(controller.async_clean_floor(wait=60))
    await _settle()
    assert await hass.config_entries.async_unload(entry.entry_id)
    await _expect_error(waiting, "wait_cancelled")
    await _expect_error(queued, "wait_cancelled")
    _robot_ready(hass)
    await _settle()
    assert _starts(calls) == []


async def test_unload_during_mode_switch_sends_no_start(
    hass: HomeAssistant, build_device
) -> None:
    entry, controller, _ = await _ready_setup(hass, build_device)
    calls = _register_robot(hass, mode_follows=lambda n: False)
    hass.states.async_set(sensor_id("mode"), "OnlySweep")
    _robot_ready(hass)
    task = hass.async_create_task(controller.async_clean_rooms(["Flur"], wait=60))
    await _settle()
    assert [c.data["entity_id"] for c in calls] == [notify_id("mode")]
    assert await hass.config_entries.async_unload(entry.entry_id)
    await _expect_error(task, "wait_cancelled")
    hass.states.async_set(sensor_id("mode"), "Custom")
    await _settle()
    assert _starts(calls) == []


# --- Fortsetzen -------------------------------------------------------------


async def test_resume_paused_job_while_a_call_waits(
    hass: HomeAssistant, build_device
) -> None:
    entry, controller, calls = await _ready_setup(hass, build_device)
    hass.states.async_set(VACUUM, "paused")
    hass.states.async_set(sensor_id("task"), "Area Pause")
    waiting = hass.async_create_task(
        controller.async_clean_rooms(["Flur"], wait=60)
    )
    await _settle()
    assert controller._start_lock.locked()
    events = async_capture_events(hass, EVENT_CALL_SERVICE)
    await _call(hass, "start", _vacuum(hass, entry))
    assert _source_calls(events) == ["start"]
    assert not waiting.done()
    waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    assert _starts(calls) == []


# --- Dienste ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("service", "data", "expected"),
    [
        ("clean_rooms", {"rooms": ["Flur"]}, FLUR),
        ("clean_floor", {}, FLOOR),
    ],
)
async def test_service_wait_starts_when_ready(
    hass: HomeAssistant, build_device, service: str, data: dict, expected: str
) -> None:
    _, _, calls = await _ready_setup(hass, build_device)
    task = hass.async_create_task(
        hass.services.async_call(
            DOMAIN, service, {**data, "wait": 60}, blocking=True
        )
    )
    await _settle()
    assert not task.done()
    _robot_ready(hass)
    await task
    assert _starts(calls) == [expected]


@pytest.mark.parametrize("service", ["clean_rooms", "clean_floor"])
async def test_service_without_wait_rejects_at_once(
    hass: HomeAssistant, build_device, service: str
) -> None:
    _, _, calls = await _ready_setup(hass, build_device)
    data = {"rooms": ["Flur"]} if service == "clean_rooms" else {}
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(DOMAIN, service, data, blocking=True)
    assert err.value.translation_key == "not_docked"
    assert calls == []


@pytest.mark.parametrize("service", ["clean_rooms", "clean_floor"])
@pytest.mark.parametrize("wait", [-1, 14401, "soon"])
async def test_service_wait_out_of_range(
    hass: HomeAssistant, build_device, service: str, wait
) -> None:
    _, _, calls = await _ready_setup(hass, build_device)
    _robot_ready(hass)
    data = {"rooms": ["Flur"]} if service == "clean_rooms" else {}
    with pytest.raises((vol.Invalid, ServiceValidationError)):
        await hass.services.async_call(
            DOMAIN, service, {**data, "wait": wait}, blocking=True
        )
    assert calls == []


async def test_service_wait_bounds_accepted(
    hass: HomeAssistant, build_device
) -> None:
    _, _, calls = await _ready_setup(hass, build_device)
    _robot_ready(hass)
    await hass.services.async_call(
        DOMAIN, "clean_rooms", {"rooms": ["Flur"], "wait": 0}, blocking=True
    )
    robot_idle(hass)
    await hass.services.async_call(
        DOMAIN, "clean_floor", {"wait": 14400}, blocking=True
    )
    assert _starts(calls) == [FLUR, FLOOR]


async def test_unload_blocks_start_before_platforms_are_unloaded(
    hass: HomeAssistant, build_device, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Wird der Roboter während des Entladens bereit, startet nichts mehr."""
    entry, controller, calls = await _ready_setup(hass, build_device)
    waiting = hass.async_create_task(
        controller.async_clean_rooms(["Flur"], wait=60)
    )
    await _settle()
    original = hass.config_entries.async_unload_platforms

    async def _slow_unload(*args, **kwargs):
        _robot_ready(hass)
        await _settle()
        return await original(*args, **kwargs)

    monkeypatch.setattr(hass.config_entries, "async_unload_platforms", _slow_unload)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await _expect_error(waiting, "wait_cancelled")
    assert _starts(calls) == []


async def test_failed_unload_accepts_starts_again(
    hass: HomeAssistant, build_device, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry, controller, calls = await _ready_setup(hass, build_device)
    waiting = hass.async_create_task(
        controller.async_clean_rooms(["Flur"], wait=60)
    )
    await _settle()

    async def _fail(*args, **kwargs):
        return False

    monkeypatch.setattr(hass.config_entries, "async_unload_platforms", _fail)
    assert not await hass.config_entries.async_unload(entry.entry_id)
    await _expect_error(waiting, "wait_cancelled")
    _robot_ready(hass)
    await controller.async_clean_rooms(["Flur"], wait=60)
    assert _starts(calls) == [FLUR]


async def test_wait_rechecks_readiness_when_state_flips_back(
    hass: HomeAssistant, build_device
) -> None:
    """Ändert sich der Zustand direkt nach dem Aufwachen zurück, wird weitergewartet."""
    _, controller, calls = await _ready_setup(hass, build_device)
    task = hass.async_create_task(controller.async_clean_rooms(["Flur"], wait=60))
    await _settle()
    _robot_ready(hass)
    _robot_busy(hass)
    await _settle()
    assert not task.done()
    assert _starts(calls) == []
    _robot_ready(hass)
    await task
    assert _starts(calls) == [FLUR]


@pytest.mark.parametrize("command", ["stop", "pause"])
async def test_stop_or_pause_keeps_waiting_calls(
    hass: HomeAssistant, build_device, command: str
) -> None:
    """Stopp und Pause brechen nur einen laufenden Start ab, nicht die Warteschlange."""
    _, controller, calls = await _ready_setup(hass, build_device)
    waiting = hass.async_create_task(
        controller.async_clean_rooms(["Flur"], wait=60)
    )
    await _settle()
    await controller.async_vacuum_command(command)
    await _settle()
    assert not waiting.done()
    _robot_ready(hass)
    await waiting
    assert _starts(calls) == [FLUR]


async def test_room_button_busy_while_a_call_waits(
    hass: HomeAssistant, build_device
) -> None:
    entry, controller, calls = await _ready_setup(hass, build_device)
    button = er.async_get(hass).async_get_entity_id(
        "button", DOMAIN, f"{entry.entry_id}_room_4"
    )
    waiting = hass.async_create_task(
        controller.async_clean_rooms(["Flur"], wait=60)
    )
    await _settle()
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            "button", "press", {"entity_id": button}, blocking=True
        )
    assert err.value.translation_key == "start_busy"
    with pytest.raises(ServiceValidationError) as err_start:
        await _call(hass, "start", _vacuum(hass, entry))
    assert err_start.value.translation_key == "start_busy"
    waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    assert _starts(calls) == []


async def test_start_after_unload_is_cancelled(
    hass: HomeAssistant, build_device
) -> None:
    """Ein Aufruf, der den alten Controller nach dem Entladen erreicht, sendet nichts."""
    entry, controller, calls = await _ready_setup(hass, build_device)
    _robot_ready(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    with pytest.raises(HomeAssistantError) as err:
        await controller.async_clean_floor()
    assert err.value.translation_key == "wait_cancelled"
    assert calls == []


async def test_busy_without_wait_when_lock_held_without_job(
    hass: HomeAssistant, build_device
) -> None:
    """Ohne wait wird nie auf das Lock gewartet, auch wenn kein Job mehr läuft."""
    _, controller, calls = await _ready_setup(hass, build_device)
    _robot_ready(hass)
    await controller._start_lock.acquire()
    try:
        with pytest.raises(ServiceValidationError) as err:
            await controller.async_clean_floor()
        assert err.value.translation_key == "start_busy"
    finally:
        controller._start_lock.release()
    assert calls == []
    await controller.async_clean_floor()
    assert _starts(calls) == [FLOOR]


async def test_caller_cancelled_after_job_failed(
    hass: HomeAssistant, build_device
) -> None:
    """Der Fehler des Jobs wird abgeholt, auch wenn der Aufrufer zugleich abbricht."""
    _, controller, calls = await _ready_setup(hass, build_device)
    caller = hass.async_create_task(controller.async_clean_floor(wait=0.2))
    await _settle()
    (job,) = controller._jobs
    # Läuft nach dem Ende des Jobs, bevor der Aufrufer weiterläuft
    job.add_done_callback(lambda _: caller.cancel())
    with pytest.raises(asyncio.CancelledError):
        await caller
    assert job.done()
    assert job.exception().translation_key == "wait_timeout"
    assert not controller._jobs
    assert not controller._start_lock.locked()
    assert calls == []
