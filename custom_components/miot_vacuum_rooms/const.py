"""Konstanten für MIoT Saugroboter Räume.

Alle Nummern stammen aus der MIoT-Spezifikation des Jonr P20 Pro
(xtl.vacuum.xm2216), Dienst 17 "robotic-vacuum". Die Zuordnung der
Sensorwerte und Befehle wurde am echten Gerät bestätigt (siehe README).
"""

from __future__ import annotations

DOMAIN = "miot_vacuum_rooms"

CONF_VACUUM = "vacuum_entity_id"
CONF_SOURCES = "sources"  # Rolle -> Registry-ID der Quell-Entität
# Xiaomi-Gerät der Quellen (device_id), zuletzt bestimmt. Damit lassen sich
# die Quellen auch dann neu finden, wenn keine gespeicherte ID mehr gilt.
CONF_DEVICE_ID = "device_id"
CONF_ROOMS = "rooms"  # Name -> Raum-ID (Optionen)
CONF_REQUIRE_DOCKED = "require_docked"

DEFAULT_REQUIRE_DOCKED = True

# Dienst-Nummern (siid), gilt für die gesamte Spezifikation
SIID = 17

# Rolle -> (Art, Nummer). "a" = Aktion (notify-Entität), "p" = Eigenschaft (Sensor)
# Der Suffix steht am Ende der Entitäts-ID der Xiaomi-Home-Integration,
# z. B. notify.<gerät>_start_clean_a_17_1 oder sensor.<gerät>_fan_mode_p_17_13.
ROLES: dict[str, tuple[str, int]] = {
    "act_start": ("a", 1),
    "act_fan": ("a", 26),
    "act_water": ("a", 27),
    "act_count": ("a", 28),
    "act_mode": ("a", 46),
    "act_route": ("a", 50),
    "prop_values": ("p", 34),
    "prop_task": ("p", 9),
    "prop_error": ("p", 35),  # Fehlercode des Roboters, 0 = kein Fehler
    "prop_station_error": ("p", 79),  # Fehlercode der Station, 0 = kein Fehler
    "prop_mode": ("p", 10),
    "prop_fan": ("p", 13),
    "prop_count": ("p", 14),
    "prop_route": ("p", 65),
}

# Optionale Rollen: Rolle -> (Domain, Art, Nummer). Fehlen sie am Gerät,
# klappt die Einrichtung trotzdem, nur die zugehörige Funktion fehlt.
# stop-clean (a_17_3) hat keine Parameter, Xiaomi Home legt dafür eine Taste
# an (button.<gerät>_stop_clean_a_17_3). Am Gerät bestätigt: beendet einen
# pausierten Auftrag in der Station ("Area Pause" -> "Idle").
OPTIONAL_ROLES: dict[str, tuple[str, str, int]] = {
    "act_stop_clean": ("button", "a", 3),
    # robot-status (p_17_49): unterscheidet Mopp-Waschen mitten im Auftrag
    # von einem echt pausierten Auftrag in der Station.
    "prop_robot_status": ("sensor", "p", 49),
    # Tanksensoren der Station: Frischwassertank (clean-water-cistern) und
    # Schmutzwassertank (drain-cistern). Nur für Details zum Stationsfehler.
    "prop_clean_water": ("sensor", "p", 51),
    "prop_drain_water": ("sensor", "p", 52),
    # Meldungen: die Ereignis-Entität (e_17_3) trägt jeden Push-Code im Attribut
    # "push-code", der Sensor message (p_17_36) nur den anstehenden Hinweis.
    "event_message": ("event", "e", 3),
    "prop_message": ("sensor", "p", 36),
}

ATTR_PUSH_CODE = "push-code"

# clean-type für start-clean
CLEAN_TYPE_FULL = 1  # nur abgeleitet, am Gerät NICHT gesendet
CLEAN_TYPE_AREA = 3  # bestätigt

# Auswahlfelder: Schlüssel -> (Aktionsrolle, Sensorrolle oder None, Werte)
# Werte: Optionsschlüssel -> (Befehlswert, Sensorzustand oder None)
SELECTS: dict[str, dict] = {
    "mode": {
        "action": "act_mode",
        "sensor": "prop_mode",
        "options": {
            "both": (0, "BothWork"),  # App: "Saugen&Wischen"
            "sweep": (1, "OnlySweep"),  # App: "Saugen"
            "mop": (2, "OnlyMop"),  # App: "Wischen"
            "sweep_then_mop": (3, "SweepFirst"),  # App: "Saugen und wischen"
            "custom": (4, "Custom"),  # App: "Personalisieren"
        },
    },
    "fan": {
        "action": "act_fan",
        "sensor": "prop_fan",
        "options": {
            "quiet": (0, "Quiet"),
            "standard": (1, "Auto"),
            "strong": (2, "Strong"),
            "max": (3, "Max"),
        },
    },
    "water": {
        "action": "act_water",
        "sensor": None,  # kein Sensor vorhanden, Wert wird nur gemerkt
        "options": {
            "low": (0, None),
            "medium": (1, None),
            "high": (2, None),
        },
    },
    "count": {
        "action": "act_count",
        "sensor": "prop_count",
        "options": {
            "once": (1, "Once"),
            "twice": (2, "Twice"),
        },
    },
    "route": {
        "action": "act_route",
        "sensor": "prop_route",
        "options": {
            "fast": (0, "Fast"),  # App: "Schnell"
            "daily": (1, "Daily"),  # App: "Täglich"
            "deep": (2, "Fine"),  # App: "Tief"
        },
    },
}

MODE_CUSTOM = "custom"

# Auftragsstatus (clean-type-status, p_17_9), am Gerät beobachtet:
# Idle, Area Clean/Pause/Resume, Full Clean/Pause. Während eines Auftrags
# meldet der Xiaomi-Saugroboter beim Mopp-Waschen "docked", der Auftrag
# steht dann auf "... Pause". Nur "Idle" (oder "None") heißt: kein Auftrag offen.
TASK_IDLE = ("Idle", "None")
TASK_PAUSE_SUFFIX = " Pause"

# robot-status (p_17_49), am Gerät beobachtet: ChargeAsleep, Charging, WashMop,
# BackWashMop, Relocate, None. Beim Mopp-Waschen mitten im Auftrag setzt der
# Roboter den Auftragsstatus selbst auf "... Pause" (Area Pause), der Auftrag
# läuft aber weiter. Diese Zustände zählen deshalb als "reinigt".
ROBOT_STATUS_WASHING = ("WashMop", "BackWashMop")

# Zwischen BackWashMop und WashMop liegt ein "Charging" von 30 bis 80 ms, in
# dem der Roboter schon "docked" meldet, der Auftrag aber noch auf "Pause"
# steht. "pausiert" in der Station wird deshalb erst nach dieser Zeit
# stabilen Zustands veröffentlicht.
PAUSE_DEBOUNCE_SECONDS = 2

# Start-Verifikation: Die Cloud bestätigt Befehle, die der Roboter nicht
# ausführt (z. B. bei Stationswäsche oder Akku-Zyklus). Nach dem Senden wird
# bis zu START_CONFIRM_SECONDS auf die Übernahme gewartet, dann erneut gesendet.
# Werte sind am Gerät noch nicht gemessen.
START_CONFIRM_SECONDS = 25
START_ATTEMPTS = 3

# Bekannte Fehlercodes -> Übersetzungsschlüssel des Problems. Die Bedeutungen
# stammen aus dem Mi-Home-Plugin, am Gerät bestätigt ist nur 4502. Der
# Schlüssel trägt deshalb die Codenummer: Ist eine Bedeutung falsch, ändert
# sich nur der Text, nicht der Zustandswert. Die README nennt je Code die Herkunft.
PROBLEM_NONE = "none"
PROBLEM_ROBOT_UNKNOWN = "robot_unknown"
PROBLEM_STATION_UNKNOWN = "station_unknown"
ROBOT_ERROR_CODES: dict[int, str] = {
    code: f"robot_{code}"
    for code in (
        *(4001, 4003, 4004, 4005, 4006, 4007, 4008, 4009),
        *(4011, 4012, 4013, 4014, 4016, 4017, 4018, 4020, 4021),
    )
}
STATION_CODE_WATER = 4502  # Frischwassertank leer oder nicht eingesetzt
STATION_ERROR_CODES: dict[int, str] = {
    code: f"station_{code}"
    for code in (4501, STATION_CODE_WATER, 4503, 4506, 4507, 4901, 4902, 4903)
}
# 4502 mit leerem Frischwassertank: der Sensor (p_17_51) meldet dann "Uninstalled"
# (am Gerät bestätigt, Tank eingesetzt und leer). "FluidLow" ist laut Optionsliste
# des Sensors "Wasser knapp" und wird gleich behandelt, am Gerät nicht gesehen.
STATION_4502_FRESH_WATER = "station_4502_fresh_water"
CLEAN_WATER_LOW = ("Uninstalled", "FluidLow")
PROBLEM_OPTIONS = [
    PROBLEM_NONE,
    PROBLEM_ROBOT_UNKNOWN,
    PROBLEM_STATION_UNKNOWN,
    *ROBOT_ERROR_CODES.values(),
    *STATION_ERROR_CODES.values(),
    STATION_4502_FRESH_WATER,
]

# Meldungen des Roboters (Push-Codes), Bedeutungen wie bei den Fehlercodes aus
# dem Mi-Home-Plugin, am Gerät bestätigt sind 1008 und 1010. 4000 bis 4999 sind
# Fehlercodes und gehören zum Problem-Sensor.
ERROR_CODE_RANGE = range(4000, 5000)
MAINTENANCE_CODE_RANGE = range(2000, 3000)
MAINTENANCE_CODES: dict[int, str] = {
    code: f"maintenance_{code}" for code in range(2001, 2009)
}
MESSAGE_CODES: dict[int, str] = {
    **{code: f"message_{code}" for code in range(1001, 1016)},
    **MAINTENANCE_CODES,
}
MESSAGE_UNKNOWN = "message_unknown"
MESSAGE_EVENT_TYPES = [*MESSAGE_CODES.values(), MESSAGE_UNKNOWN]
MAINTENANCE_NONE = "none"
MAINTENANCE_UNKNOWN = "maintenance_unknown"
MAINTENANCE_OPTIONS = [
    MAINTENANCE_NONE,
    *MAINTENANCE_CODES.values(),
    MAINTENANCE_UNKNOWN,
]

# Sensor "Ergebnis des letzten Laufs": Meldung -> Ergebnis. Am Gerät lag die
# Meldung höchstens 80 ms vor und 35 ms nach dem Ende ("Idle"). Das Fenster
# lässt Reserve für Verzögerungen der Cloud.
LAST_RUN_CODES: dict[int, str] = {1008: "completed", 1014: "area_not_found"}
LAST_RUN_NO_MESSAGE = "no_message"
LAST_RUN_OPTIONS = [*LAST_RUN_CODES.values(), LAST_RUN_NO_MESSAGE]
LAST_RUN_WINDOW_SECONDS = 5

# Sensor "Räume im aktuellen Lauf": Zustände ohne Raumnamen. clean-values
# (p_17_34) ist zwischen den Läufen "" und beim ganzen Stockwerk "[]".
CURRENT_ROOMS_IDLE = "idle"
CURRENT_ROOMS_WHOLE_FLOOR = "whole_floor"

SERVICE_CLEAN_ROOMS = "clean_rooms"
SERVICE_CLEAN_FLOOR = "clean_floor"
SERVICE_LEARN_ROOM = "learn_room"
SERVICE_FORGET_ROOM = "forget_room"

ATTR_ENTRY_ID = "entry_id"
ATTR_ROOMS = "rooms"
ATTR_NAME = "name"
ATTR_TIMEOUT = "timeout"
ATTR_WAIT = "wait"
ATTR_MODE = "mode"
ATTR_FAN = "fan"
ATTR_WATER = "water"
ATTR_COUNT = "count"
ATTR_ROUTE = "route"

# Schlüssel aus SELECTS, die clean_rooms und clean_floor für einen Lauf
# annehmen, in der Reihenfolge, in der sie gesetzt werden (Modus zuerst).
OVERRIDE_KEYS = (ATTR_MODE, ATTR_FAN, ATTR_WATER, ATTR_COUNT, ATTR_ROUTE)

WAIT_MODE_SECONDS = 10
LEARN_TIMEOUT_DEFAULT = 90
# Höchstwert für wait bei clean_rooms und clean_floor (4 Stunden)
WAIT_MAX_SECONDS = 14400
