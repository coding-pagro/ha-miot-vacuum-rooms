"""Jeder Zustand hat einen Text, deutsch und englisch passen zusammen."""

from __future__ import annotations

import json
import pathlib

import pytest

from custom_components.miot_vacuum_rooms.const import (
    LAST_RUN_OPTIONS,
    MAINTENANCE_OPTIONS,
    MESSAGE_EVENT_TYPES,
    PROBLEM_NONE,
    PROBLEM_OPTIONS,
)

_DIR = (
    pathlib.Path(__file__).parent.parent
    / "custom_components"
    / "miot_vacuum_rooms"
    / "translations"
)
LANGUAGES = ("de", "en")


def _load(language: str) -> dict:
    return json.loads((_DIR / f"{language}.json").read_text(encoding="utf-8"))


def _keys(data: dict, prefix: str = "") -> set[str]:
    keys: set[str] = set()
    for key, value in data.items():
        keys |= _keys(value, f"{prefix}{key}.") if isinstance(value, dict) else {prefix + key}
    return keys


def test_same_keys_in_both_languages() -> None:
    assert _keys(_load("de")) == _keys(_load("en"))


@pytest.mark.parametrize("language", LANGUAGES)
def test_every_state_has_a_text(language: str) -> None:
    entity = _load(language)["entity"]
    sensor = entity["sensor"]
    vacuum = entity["vacuum"]["vacuum"]["state_attributes"]["problem"]["state"]
    message = entity["event"]["message"]["state_attributes"]["event_type"]["state"]
    for texts, options in (
        (sensor["problem"]["state"], PROBLEM_OPTIONS),
        (vacuum, [option for option in PROBLEM_OPTIONS if option != PROBLEM_NONE]),
        (sensor["maintenance"]["state"], MAINTENANCE_OPTIONS),
        (sensor["last_run"]["state"], LAST_RUN_OPTIONS),
        (message, MESSAGE_EVENT_TYPES),
    ):
        assert set(texts) == set(options)
        assert all(text.strip() for text in texts.values())
