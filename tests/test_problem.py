"""Tests des Problemsensors und der Fehleranzeige der Saugroboter-Entität."""

from __future__ import annotations

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.components.vacuum import DOMAIN as VACUUM_DOMAIN, VacuumActivity
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.miot_vacuum_rooms.const import (
    CONF_ROOMS,
    CONF_SOURCES,
    DOMAIN,
)
from custom_components.miot_vacuum_rooms.discovery import discover_sources

from .conftest import MESSAGE_SOURCE, VACUUM, sensor_id
from .test_integration import ROOMS, _setup


def _entity(hass: HomeAssistant, entry, domain: str, suffix: str) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(
        domain, DOMAIN, f"{entry.entry_id}_{suffix}"
    )
    assert entity_id
    return entity_id


async def _states(hass: HomeAssistant, entry):
    await hass.async_block_till_done()
    sensor = hass.states.get(_entity(hass, entry, SENSOR_DOMAIN, "problem"))
    vacuum = hass.states.get(_entity(hass, entry, VACUUM_DOMAIN, "vacuum"))
    return sensor, vacuum


async def test_no_problem(hass: HomeAssistant, build_device) -> None:
    entry, _ = await _setup(hass, build_device)
    sensor, vacuum = await _states(hass, entry)
    assert sensor.state == "none"
    assert sensor.attributes["robot_error_code"] == 0
    assert sensor.attributes["station_error_code"] == 0
    assert vacuum.state == VacuumActivity.DOCKED
    assert vacuum.attributes["problem"] is None


async def test_4502_with_empty_fresh_water_tank(
    hass: HomeAssistant, build_device
) -> None:
    """Am Gerät am 09.12.: Tank eingesetzt und leer, Sensor "Uninstalled", Abwasser "Nor"."""
    entry, _ = await _setup(hass, build_device)
    hass.states.async_set(sensor_id("station_error"), "4502")
    sensor, vacuum = await _states(hass, entry)
    assert sensor.state == "station_4502"  # Frischwassertank noch "Normal"
    hass.states.async_set(sensor_id("water_tank"), "Uninstalled")
    sensor, vacuum = await _states(hass, entry)
    assert sensor.state == "station_4502_fresh_water"
    assert vacuum.state == VacuumActivity.ERROR
    assert vacuum.attributes["problem"] == "station_4502_fresh_water"
    assert sensor.attributes["station_error_code"] == 4502
    assert sensor.attributes["fresh_water_tank"] == "Uninstalled"
    assert sensor.attributes["dirty_water_tank"] == "Nor"

    hass.states.async_set(sensor_id("water_tank"), "Normal")  # Tank gefüllt
    sensor, _ = await _states(hass, entry)
    assert sensor.state == "station_4502"
    hass.states.async_set(sensor_id("station_error"), "0")
    sensor, _ = await _states(hass, entry)
    assert sensor.state == "none"


@pytest.mark.parametrize(
    ("fresh", "expected"),
    [
        ("FluidLow", "station_4502_fresh_water"),
        ("Unusable", "station_4502"),  # Bedeutung nicht bestätigt: allgemeiner Text
        ("Normal", "station_4502"),
        ("unavailable", "station_4502"),
    ],
)
async def test_4502_fresh_water_states(
    hass: HomeAssistant, build_device, fresh: str, expected: str
) -> None:
    entry, _ = await _setup(hass, build_device)
    hass.states.async_set(sensor_id("water_tank"), fresh)
    hass.states.async_set(sensor_id("station_error"), "4502")
    sensor, _ = await _states(hass, entry)
    assert sensor.state == expected


async def test_robot_error_ignores_water_tank(
    hass: HomeAssistant, build_device
) -> None:
    entry, _ = await _setup(hass, build_device)
    hass.states.async_set(sensor_id("water_tank"), "Uninstalled")
    hass.states.async_set(sensor_id("station_error"), "4502")
    hass.states.async_set(sensor_id("error"), "4999")
    sensor, _ = await _states(hass, entry)
    assert sensor.state == "robot_unknown"


async def test_other_station_error_ignores_water_tank(
    hass: HomeAssistant, build_device
) -> None:
    entry, _ = await _setup(hass, build_device)
    hass.states.async_set(sensor_id("water_tank"), "Uninstalled")
    hass.states.async_set(sensor_id("station_error"), "9999")
    sensor, _ = await _states(hass, entry)
    assert sensor.state == "station_unknown"


async def test_tank_sensors_update_attributes_without_error(
    hass: HomeAssistant, build_device
) -> None:
    """Ohne Fehlercode bleibt der Sensor auf none, die Tank-Attribute folgen live."""
    entry, _ = await _setup(hass, build_device)
    hass.states.async_set(sensor_id("water_tank"), "Uninstalled")
    hass.states.async_set(sensor_id("drain_tank"), "Uninstall")
    sensor, vacuum = await _states(hass, entry)
    assert sensor.state == "none"
    assert sensor.attributes["fresh_water_tank"] == "Uninstalled"
    assert sensor.attributes["dirty_water_tank"] == "Uninstall"
    assert vacuum.state == VacuumActivity.DOCKED


async def test_4502_without_tank_sensors(hass: HomeAssistant, build_device) -> None:
    """Geräte ohne p_17_51 und p_17_52: allgemeiner Text, Attribute leer."""
    entry, _ = await _setup(
        hass,
        lambda: build_device(skip=("clean_water_cistern_p_17_51", "drain_cistern_p_17_52")),
    )
    assert entry.runtime_data.entity_id("prop_clean_water") is None
    hass.states.async_set(sensor_id("station_error"), "4502")
    sensor, _ = await _states(hass, entry)
    assert sensor.state == "station_4502"
    assert sensor.attributes["fresh_water_tank"] is None
    assert sensor.attributes["dirty_water_tank"] is None


async def test_station_error_4502_and_back(hass: HomeAssistant, build_device) -> None:
    entry, _ = await _setup(hass, build_device)
    hass.states.async_set(sensor_id("task"), "Area Pause")
    hass.states.async_set(sensor_id("station_error"), "4502")
    sensor, vacuum = await _states(hass, entry)
    assert sensor.state == "station_4502"
    assert sensor.attributes["station_error_code"] == 4502
    assert vacuum.state == VacuumActivity.ERROR
    assert vacuum.attributes["problem"] == "station_4502"

    hass.states.async_set(sensor_id("station_error"), "0")
    sensor, vacuum = await _states(hass, entry)
    assert sensor.state == "none"
    assert vacuum.state == VacuumActivity.PAUSED  # nach Fehler ohne Verzögerung
    assert vacuum.attributes["problem"] is None


@pytest.mark.parametrize(
    ("role", "expected"),
    [("error", "robot_unknown"), ("station_error", "station_unknown")],
)
async def test_unknown_code(
    hass: HomeAssistant, build_device, role: str, expected: str
) -> None:
    entry, _ = await _setup(hass, build_device)
    hass.states.async_set(sensor_id(role), "4999")
    sensor, vacuum = await _states(hass, entry)
    assert sensor.state == expected
    key = "robot_error_code" if role == "error" else "station_error_code"
    assert sensor.attributes[key] == 4999
    assert vacuum.state == VacuumActivity.ERROR
    assert vacuum.attributes["problem"] == expected


@pytest.mark.parametrize(
    ("role", "prefix", "code"),
    [
        # Aus der Tabelle im Issue abgeschrieben, bewusst nicht aus const.py
        *(
            ("error", "robot", code)
            for code in (
                *(4001, 4003, 4004, 4005, 4006, 4007, 4008, 4009, 4011),
                *(4012, 4013, 4014, 4016, 4017, 4018, 4020, 4021),
            )
        ),
        *(
            ("station_error", "station", code)
            for code in (4501, 4502, 4503, 4506, 4507, 4901, 4902, 4903)
        ),
    ],
)
async def test_known_code(
    hass: HomeAssistant, build_device, role: str, prefix: str, code: int
) -> None:
    entry, _ = await _setup(hass, build_device)
    hass.states.async_set(sensor_id(role), str(code))
    sensor, vacuum = await _states(hass, entry)
    assert sensor.state == f"{prefix}_{code}"
    assert vacuum.attributes["problem"] == f"{prefix}_{code}"


async def test_sources_unavailable(hass: HomeAssistant, build_device) -> None:
    entry, _ = await _setup(hass, build_device)
    hass.states.async_set(sensor_id("station_error"), "unavailable")
    sensor, vacuum = await _states(hass, entry)
    assert sensor.state == "unavailable"
    assert vacuum.state == VacuumActivity.DOCKED


async def test_existing_entry_gets_new_roles(
    hass: HomeAssistant, build_device
) -> None:
    """Einträge von vor den Fehler- und Meldungsrollen bekommen sie beim Start."""
    build_device()
    sources = discover_sources(hass, VACUUM)
    new_roles = (
        "prop_error",
        "prop_station_error",
        "prop_clean_water",
        "prop_drain_water",
        "event_message",
        "prop_message",
    )
    assert set(new_roles) <= set(sources)
    old = {r: i for r, i in sources.items() if r not in new_roles}
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Robbi",
        unique_id=sources["vacuum"],
        data={CONF_SOURCES: old},
        options={CONF_ROOMS: ROOMS},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.data[CONF_SOURCES] == sources
    assert entry.runtime_data.entity_id("prop_station_error") == sensor_id(
        "station_error"
    )
    hass.states.async_set(sensor_id("station_error"), "4502")
    sensor, _ = await _states(hass, entry)
    assert sensor.state == "station_4502"
    assert entry.runtime_data.entity_id("event_message") == MESSAGE_SOURCE
    assert _entity(hass, entry, "event", "message")
    assert _entity(hass, entry, SENSOR_DOMAIN, "maintenance")
    assert _entity(hass, entry, SENSOR_DOMAIN, "last_run")


async def test_robot_code_unavailable(hass: HomeAssistant, build_device) -> None:
    entry, _ = await _setup(hass, build_device)
    hass.states.async_set(sensor_id("error"), "unavailable")
    sensor, vacuum = await _states(hass, entry)
    assert sensor.state == "unavailable"
    assert vacuum.state == VacuumActivity.DOCKED


async def test_both_codes_robot_wins(hass: HomeAssistant, build_device) -> None:
    entry, _ = await _setup(hass, build_device)
    hass.states.async_set(sensor_id("error"), "4999")
    hass.states.async_set(sensor_id("station_error"), "4502")
    sensor, _ = await _states(hass, entry)
    assert sensor.state == "robot_unknown"
    assert sensor.attributes["station_error_code"] == 4502


async def test_non_numeric_code(hass: HomeAssistant, build_device) -> None:
    entry, _ = await _setup(hass, build_device)
    hass.states.async_set(sensor_id("error"), "inf")
    sensor, _ = await _states(hass, entry)
    assert sensor.state == "unavailable"


async def test_vacuum_source_unavailable_with_error(
    hass: HomeAssistant, build_device
) -> None:
    entry, _ = await _setup(hass, build_device)
    hass.states.async_set(sensor_id("station_error"), "4502")
    hass.states.async_set(VACUUM, "unavailable")
    _, vacuum = await _states(hass, entry)
    assert vacuum.state == "unavailable"


async def test_active_error_reported_when_other_source_unavailable(
    hass: HomeAssistant, build_device
) -> None:
    entry, _ = await _setup(hass, build_device)
    hass.states.async_set(sensor_id("error"), "4999")
    hass.states.async_set(sensor_id("station_error"), "unavailable")
    sensor, vacuum = await _states(hass, entry)
    assert sensor.state == "robot_unknown"
    assert sensor.attributes["robot_error_code"] == 4999
    assert sensor.attributes["station_error_code"] is None
    assert vacuum.state == VacuumActivity.ERROR

    hass.states.async_set(sensor_id("error"), "unavailable")
    hass.states.async_set(sensor_id("station_error"), "4502")
    sensor, vacuum = await _states(hass, entry)
    assert sensor.state == "station_4502"
    assert sensor.attributes["robot_error_code"] is None
    assert sensor.attributes["station_error_code"] == 4502
    assert vacuum.state == VacuumActivity.ERROR
