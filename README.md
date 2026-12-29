# MIoT Vacuum Rooms

Add-on integration for the **official Xiaomi Home integration** in Home Assistant. Some robot vacuums only show up there as raw MIoT entities (`notify.…_a_17_1`, `sensor.…_p_17_13`). This integration builds a usable interface on top of them, without the Xiaomi cloud map or extra credentials:

- **Clean rooms by name**, also several rooms in a chosen order
- **Own vacuum entity** with a safe start button, fan speed and **cleaning by Home Assistant areas** (`vacuum.clean_area`)
- **Select entities** for cleaning mode, suction power, water level, passes and route preference
- **One button per room**
- **Error codes, messages and maintenance reminders as text**, and a sensor that tells **how the last run ended**
- **Learn rooms**: briefly start a room in the app, and the integration picks up its room ID

It does not replace a map. The room IDs come from the robot, not from a map file (see Limitations).

The integration's UI is available in English and German.

## Status

| Part | State |
|---|---|
| Commands and values | Confirmed on a real **Jonr P20 Pro** (`xtl.vacuum.xm2216`) via the Xiaomi Home integration |
| Room start `[3, "[ID]"]`, Customised mode | Confirmed on the device (per-room settings from the app apply) |
| Room start with global settings (switch "Use room settings from the app" off) | Confirmed on the device |
| Settings for a single run (`mode`, `fan`, `water`, `count`, `route` on `clean_rooms` and `clean_floor`) | Confirmed on the device with `clean_rooms` and all five fields: one room, all values changed and confirmed in order within about one second (robot asleep on the dock beforehand), started as a room job, values unchanged during the run, vacuum only. Not confirmed on the device: whether `water` is applied (this integration does not read its sensor), and `clean_floor` with these fields |
| Meaning of the error and message codes | Mostly taken from the Mi Home plugin, only a few confirmed on the device; the tables under [Problems and error codes](#problems-and-error-codes) and [Messages and maintenance](#messages-and-maintenance) say which |
| Integration code | Tested in a Home Assistant test environment and installed in a live instance (release 0.1.0) |
| Whole-floor service | **Untested on the device.** The command is derived from app behaviour; the same message is reported for this model in [hass-xiaomi-miot issue 2961](https://github.com/al-one/hass-xiaomi-miot/issues/2961) |
| Start verification with retry | In use on the device since 0.1.0. It is not known whether a retry ever happened there; the retry path itself (interval, deep-sleep behaviour) is tested in the test environment only |
| Other models | Unverified. They only work if they use the same MIoT specification (service 17) with the same numbers and values |

## Requirements

- Home Assistant **2026.3.0** or later (first version with area cleaning for vacuums)
- Official Xiaomi Home integration set up with the robot vacuum
- The device has entities with these suffixes (service 17):
  - Actions (`notify`): `a_17_1`, `a_17_26`, `a_17_27`, `a_17_28`, `a_17_46`, `a_17_50`
  - Sensors (`sensor`): `p_17_9`, `p_17_10`, `p_17_13`, `p_17_14`, `p_17_34`, `p_17_35`, `p_17_65`, `p_17_79`
  - Optional:
    - Button `stop_clean_a_17_3` (`button`): without it, Stop cannot end a job on the dock. Xiaomi Home creates it, but it may be disabled; enable it under the device's entities.
    - Sensor `robot_status_p_17_49` (`sensor`): distinguishes mid-job mop washing from a paused job on the dock. Without it (or if disabled), mop washing during a job still shows as Paused.
    - Sensors `clean_water_cistern_p_17_51` and `drain_cistern_p_17_52` (`sensor`): add fresh-water detail to station error `4502` and expose raw tank states on the problem sensor. Without them (or if disabled), `4502` shows the general text and the tank attributes stay empty.
    - Event entity `message_notification_e_17_3` (`event`): needed for the "Message" event and the "Result of the last run" sensor. Without it, neither exists.
    - Sensor `message_p_17_36` (`sensor`): needed for the "Maintenance" sensor. Without it, that sensor does not exist.
- Existing setups pick up sensors added in later versions (such as `p_17_9`) automatically on the next start.
- If one of them is missing, the setup names it.

## Installation

1. HACS → Integrations → menu → *Custom repositories* → enter the repository URL, category *Integration*.
2. Download, then restart Home Assistant.
3. Settings → Devices & services → *Add integration* → "MIoT Vacuum Rooms" → select the vacuum (`vacuum.…`).

Repository: https://github.com/coding-pagro/ha-miot-vacuum-rooms

## Learning rooms

The robot's room IDs are not the numbers shown on the app map. Example from a Jonr P20 Pro: a room numbered 7 on the map had ID 5 on the robot.

**Option A, dialog:** Settings → Devices & services → MIoT Vacuum Rooms → *Configure* → **Learn a room**. Enter a name (and, if needed, the wait time, default 90 s) and continue. When the dialog asks you to, start exactly that room in the app, wait a moment and cancel the run in the app. The dialog then shows "Learned *name* = ID *n*"; the room button is created. On a timeout or when several rooms were started, the dialog shows the reason and lets you try again; nothing is stored in that case.

**Option B, action:** Developer tools → Actions → `miot_vacuum_rooms.learn_room`, enter a name, run it, then start exactly that room in the app and cancel the run. Same logic as the dialog, usable from automations and scripts.

- Only a *new* change of the sensor counts. The previous run must have finished (sensor empty).
- Starting several rooms at once is rejected.
- A new name for a known ID replaces the old name.

**Option C, text:** Integration → *Configure* → Edit rooms and behaviour, one room per line as `Name=ID`.

Example:

```
Kitchen=2
Living room=7
Hallway=3
Bathroom=5
Bedroom=8
```

## Cleaning rooms

```yaml
action: miot_vacuum_rooms.clean_rooms
data:
  rooms:
    - Kitchen
    - Hallway
```

- The order of the names is the cleaning order.
- By default it only starts when the robot is on its dock (`docked`) **and no job is open** (job status `p_17_9` is `Idle`). Starting in the middle of a job made the robot lose its orientation. The robot also reports `docked` in the middle of a job, when it returns to wash the mop (job status `Area Pause`), and a robot with a paused job ignores new room starts. The condition can be switched off in the options.
- The start is verified: the cloud also confirms commands the robot never runs (e.g. during mop washing or the battery cycle). After sending, the integration waits up to 25 s until the job status (`p_17_9`) is no longer `Idle` and, for rooms, `p_17_34` lists the requested room IDs. Otherwise it sends again, up to 3 attempts, and then raises an error. Without the two sensors it sends once as before. In use on the device; whether a retry ever happened there is not known.

### Waiting for the dock

To clean "after" something (e.g. "the kitchen once the living room is done" or "as soon as it is back"), give `clean_rooms` or `clean_floor` a wait time in seconds (`wait`, 0–14400, default 0):

```yaml
action: miot_vacuum_rooms.clean_rooms
data:
  rooms:
    - Kitchen
  wait: 3600
```

- `wait: 0` (default): if the robot is not ready, the call fails at once as before (`not_docked`, `job_pending`, `vacuum_unavailable`). If another start is running or waiting, it fails with `start_busy` (or `start_in_progress` while a start is being sent).
- `wait` > 0: the call **blocks** until the robot is ready, then starts as usual. Ready means the same as the dock check above: on its dock and no open job (with the dock check switched off, only an available vacuum). Inputs that do not depend on the robot, such as an unknown room, are still refused at once.
- **Queue:** all starts of a vacuum run one after another, in the order of the calls: `clean_rooms`, `clean_floor`, the room buttons, the start button of the vacuum entity and `vacuum.clean_area`. A call that waits behind a start sees the job of that start as open and keeps waiting until it has finished. Only `clean_rooms` and `clean_floor` can wait; the others behave like `wait: 0`. Resuming a paused run with the start button is not queued.
- `wait` limits only the time in the queue and the wait for the robot (one deadline from the call). After that the mode switch or the [settings for a single run](#settings-for-a-single-run) (up to 10 s for each setting that has to be confirmed) and the start verification (up to 3 × 25 s) can still add time. If the deadline passes first, the call fails with `wait_timeout` (or `wait_queue_timeout` if an earlier start is still ahead in the queue) and sends nothing.
- If the integration is reloaded or unloaded while a call waits (saving its options also reloads it), the call fails with `wait_cancelled` and sends nothing. Waiting calls do not survive a restart of Home Assistant.
- Stop and pause only cancel a start that is already being sent; calls waiting in the queue stay queued (so ending an open job with Stop lets the next waiting call start).
- A queued call only sees the previous job as open once the robot reports it. Without the sensors for the start verification (job status `p_17_9`, clean values `p_17_34`), the previous start is not verified, and with the dock check switched off, waiting calls do not wait for the dock or an idle job — in both cases the next queued call can start right after it.
- An automation or script with `wait` stays running while it waits. Give it a fitting `mode` (e.g. `queued` or `parallel`), otherwise the waiting run blocks further triggers (`single`) or is cut off by them (`restart`).

The switch **"Use room settings from the app"** (on the integration's device, default on, survives restarts) decides which settings apply:

| Switch | Behaviour |
|---|---|
| **On** (default) | The service switches to **Customised** mode and waits up to 10 seconds for confirmation. In this mode the **per-room settings from the app** apply (suction power, water level, passes per room). The global select entities have no effect on the run. The mode stays on Customised afterwards. |
| **Off** | The mode is **not** changed. The **global** cleaning mode, suction power, water level and passes apply to the selected rooms. If the global mode is *Customised*, the start is refused: pick another cleaning mode first. Confirmed on the device. |

The switch applies to everything that cleans rooms: `clean_rooms`, the room buttons, the start button of the vacuum entity and `vacuum.clean_area`. Only [settings for a single run](#settings-for-a-single-run) take precedence over it.

Every learned room also gets a "Clean …" button that calls the same service for that one room.

### Settings for a single run

`clean_rooms` and `clean_floor` take optional settings for one run, for example to mop the kitchen twice after cooking:

```yaml
action: miot_vacuum_rooms.clean_rooms
data:
  rooms:
    - Kitchen
  mode: mop
  water: high
  count: twice
```

| Field | Values |
|---|---|
| `mode` | `both`, `sweep`, `mop`, `sweep_then_mop`, `custom` (`custom` only with `clean_rooms`) |
| `fan` | `quiet`, `standard`, `strong`, `max` |
| `water` | `low`, `medium`, `high` |
| `count` | `once`, `twice` |
| `route` | `fast`, `daily`, `deep` |

The values have the same meaning as in the [select entities](#select-entities). Without any of these fields, both services behave as described above.

- **Switch "Use room settings from the app":** with any of these fields except `mode: custom`, the **global** settings apply to this run, even if the switch is on. `mode: custom` alone uses the per-room settings from the app for this run, even if the switch is off. The switch itself is not changed, so the next start without these fields follows it again. After `mode: custom` with the switch **off**, the robot stays in *Customised* mode. Later room starts without these fields, including the room buttons, the start button of the vacuum entity and `vacuum.clean_area`, are then refused (`custom_mode_with_global_settings`) until you change the cleaning mode or turn the switch on.
- **Conflicts:** `mode: custom` cannot be combined with `fan`, `water`, `count` or `route`, and `clean_floor` does not accept it. Both are refused at once, even with `wait`. If the robot is in *Customised* mode when it is the call's turn, `fan`, `water`, `count` and `route` need a `mode` as well; otherwise the start is refused and nothing is sent.
- **The values stay on the robot.** They are not reset after the start or at the end of the run, just as if you had changed the select entities. The "Water level" select shows a `water` value set this way at once.
- **Order and confirmation:** once the robot is ready, the settings are sent in the order `mode`, `fan`, `water`, `count`, `route`, then the start. Settings the sensors already report are skipped. After each of the others, the integration waits up to 10 s until the sensor confirms it; if that fails, the start is aborted (`option_timeout`, or `mode_timeout` for `mode: custom`), and settings already sent stay on the robot. This integration does not read a sensor for `water`, so it is always sent and not confirmed (see [Select entities](#select-entities)). If the command entity (`notify`) of a setting that has to be sent is unavailable or disabled, the start is aborted (`option_unavailable`). This is checked for all settings before the first one is sent, and again right before each one. After each setting (and therefore right before the start), the integration checks again that the robot is ready. If it is not (e.g. because a job was started in the app in the meantime), no further settings or start are sent and the call fails without waiting again, even with `wait`; settings already sent stay on the robot.
- **With `wait`:** each call keeps its own settings. They are only sent when it is the call's turn and the robot is ready, so queued calls do not affect each other's settings before their start. With the dock check switched off, a call does not wait for the previous run to finish, so its settings can be sent while that run is still active. But since values stay on the robot, a later call that uses the global settings also uses every value it does not set itself. `wait` only limits the time in the queue and the wait for the robot, not the confirmation of the settings.
- The room buttons, the start button of the vacuum entity and `vacuum.clean_area` do not take these settings.
- Sending several settings right before the start is confirmed on the device with `clean_rooms`; see [Status](#status) for what is not confirmed yet.

## Rooms in current run

The sensor **"Rooms in current run"** (on the integration's device) shows which rooms the robot is cleaning in the current run. It translates `p_17_34` (clean values) with the learned rooms:

| `p_17_34` | State | Attributes `room_ids` / `rooms` |
|---|---|---|
| `""` (between runs) | `idle` ("No run") | `[]` / `[]` |
| `[]` (whole floor) | `whole_floor` ("Whole floor") | `[]` / `[]` |
| `[12,6]` | `Kitchen, Bathroom` | `[12, 6]` / `["Kitchen", "Bathroom"]` |
| not readable (e.g. `unknown`) | `unknown` | `[]` / `[]` |

- Room names follow the order of `p_17_34`. Duplicate IDs are shown once.
- A room ID that is not learned shows as `ID 12`.
- The state is cut to 255 characters (ending in `…`); the attributes always hold the full lists.
- The sensor is `unavailable` while `p_17_34` is unavailable or missing.
- It only lists the rooms of the run. It does not know the current room or which rooms are already done. Changes to the room list apply after the entry reloads (saving the options does that).

## Vacuum entity

The integration adds its own vacuum entity (`vacuum.<device>`) to its device. It mirrors the state of the Xiaomi vacuum and is unavailable when that one is. One difference: when the robot is on its dock but a job is open, it does not show Docked. With a paused job (job status ends in `Pause`, e.g. after "return to base" during a run) it shows **Paused** once the state has been stable for 2 s, with a running job (washing the mop before it drives off, or in the middle of a job when `robot_status` `p_17_49` reports `WashMop` / `BackWashMop`) **Cleaning**. Without `p_17_49`, mid-job mop washing shows **Paused**. While the robot or its station reports an error code it shows **Error** (see Problems and error codes). The Xiaomi entity starts without a room selection, with whatever global mode is set, and even in the middle of a job. This entity does not:

| Button / action | What happens |
|---|---|
| Start | Robot **paused** away from the dock: resumes the paused run. Job **paused on the dock** (after "return to base" during a run, or while the mop is washed): refuses; end the job with Stop, or resume it in the app (resuming from the dock is untested). Otherwise: cleans **all learned rooms** like `clean_rooms` (same dock check). Without learned rooms it refuses. It never starts a run without a room selection. |
| Pause, return to base | Passed through to the Xiaomi vacuum. |
| Stop | Robot on the dock with an open job: ends the job with `stop-clean` (`a_17_3`). The Xiaomi stop does nothing on the dock. Confirmed on the device for a paused job; for a running job on the dock (mop washing before it drives off) untested. Needs the enabled button `stop_clean_a_17_3`, otherwise Stop refuses with a hint. In all other cases passed through to the Xiaomi vacuum. |
| Fan speed | Global suction power, see below. Hidden while the cleaning mode is *Customised*. |
| `vacuum.clean_area` | Cleans the rooms mapped to the given areas, in the given order. |

**Area cleaning:** open the vacuum entity → settings → map Home Assistant areas to the learned rooms. Then areas work in `vacuum.clean_area`, for example from the vacuum card or a voice assistant:

```yaml
action: vacuum.clean_area
target:
  entity_id: vacuum.my_vacuum
data:
  cleaning_area_id:
    - kitchen
    - hallway
```

If the set of room IDs changes after you mapped the areas (learning a new room, forgetting one, or editing the IDs in the options), Home Assistant shows a repair notice. Open it and check the mapping again. Renaming a room keeps the mapping, because it is stored by room ID.

**Fan speed:** there are two suction power values. The **global** one (shown and set by the fan speed of this entity and by the "Suction power" select) and the **per-room** one from the app, which this integration neither reads nor sets (see [Limitations](#limitations)). In *Customised* mode the robot uses the per-room value, so the fan speed of this entity only matters for room cleaning when **"Use room settings from the app" is off** (see Cleaning rooms). With the switch on, it has no effect on room cleaning, unless a call sets global [settings for a single run](#settings-for-a-single-run).

So while the cleaning mode is *Customised*, the vacuum entity **hides its fan speed** (the control disappears from the dialog and `vacuum.set_fan_speed` is refused). It comes back as soon as another cleaning mode is selected. With the switch on, every room start without global settings for a single run sets *Customised*, so in practice the fan speed only shows when you deliberately pick another mode, which is exactly when it has an effect. The "Suction power" select stays available to set the global value at any time.

**Cleaning mode:** the vacuum dialog has no field for it, so the entity reports it as the attribute `cleaning_mode` (shown translated under *Attributes* in the dialog). To see and change it at a glance, put the "Cleaning mode" select next to the vacuum on your dashboard.

**Tip:** the Xiaomi vacuum entity is no longer needed on dashboards. You can hide it: Settings → Entities → select the Xiaomi vacuum → settings → *Visible* off. Do not disable or delete it, this integration reads its state and sends commands through it.

## Problems and error codes

The robot and its station report error codes as numbers (`0` = no error) in two sensors of the Xiaomi Home integration: `error` (`p_17_35`, robot) and `station_error` (`p_17_79`, station). This integration turns them into text:

- **Problem sensor** (diagnostic, on the integration's device): `No problem` while both codes are `0`, otherwise the translated text for the code. Unknown non-zero codes show as "Robot error (unknown code)" / "Station error (unknown code)"; the underlying state value, for automations, is `robot_unknown` / `station_unknown`. If both report an error at the same time, the robot error decides the text; the station code stays visible in its attribute. The raw codes are always available as the attributes `robot_error_code` and `station_error_code`; the raw states of the station's tank sensors as `fresh_water_tank` (`p_17_51`) and `dirty_water_tank` (`p_17_52`), empty if the device has no such sensor. The sensor is unavailable when the source sensors are.
- **Vacuum entity:** while a code is non-zero it shows **Error** (instead of Paused/Docked) and has the translated problem as the attribute `problem`. When the code returns to `0`, it shows its normal state again.
- Build notifications or automations on the problem sensor; this integration does not send any, and it cannot clear errors. To catch any `4502` error regardless of its cause, check the `station_error_code` attribute (or trigger on a change from `none`), since `4502` with an empty fresh water tank uses its own state (`station_4502_fresh_water`).

Known codes. The state value is `robot_<code>` or `station_<code>`. Source *device* means the code appeared on the device in a situation that fits the meaning. Source *plugin* means the meaning comes from the Mi Home plugin ([hass-xiaomi-miot issue 2961](https://github.com/al-one/hass-xiaomi-miot/issues/2961)) and is not confirmed on the device. If a text turns out to be wrong, only the text changes; the state value stays, so automations keep working.

| Reported by | Code | Meaning | Source |
|---|---|---|---|
| Robot | 4001 | Dust box not installed | plugin |
| Robot | 4003 | Main brush tangled | plugin |
| Robot | 4004 | Side brush tangled | plugin |
| Robot | 4005 | Drive wheel blocked | plugin |
| Robot | 4006 | Cliff sensor dirty | plugin |
| Robot | 4007 | Laser sensor covered | plugin |
| Robot | 4008 | Laser sensor blocked | plugin |
| Robot | 4009 | Drive wheel slipping | plugin |
| Robot | 4011 | Laser sensor cover stuck | plugin |
| Robot | 4012 | Robot stuck | plugin |
| Robot | 4013 | Bumper sensor stuck | plugin |
| Robot | 4014 | Robot lifted off the floor | plugin |
| Robot | 4016 | Robot tilted | plugin |
| Robot | 4017 | Cannot start in a restricted zone | plugin |
| Robot | 4018 | Cannot start on a carpet | plugin |
| Robot | 4020 | Mop pad holder tangled | plugin |
| Robot | 4021 | Mop pad holder not installed | plugin |
| Station | 4501 | Dust bag not installed | plugin |
| Station | 4502 | Fresh water tank empty or not installed (`station_4502`). With the fresh water tank sensor on `Uninstalled` (confirmed: tank inserted but empty) or `FluidLow` the problem sensor shows "Fresh water tank empty or not detected" (`station_4502_fresh_water`). The robot's German voice message names the dirty water tank instead; the plugin and the tank sensor point to the fresh water tank. | device |
| Station | 4503 | Dirty water tank full or not installed | plugin |
| Station | 4506 | Mop wash tray full or not installed | plugin |
| Station | 4507 | Mop wash tray full or not installed | plugin |
| Station | 4901 | Automatic water refill failed | plugin |
| Station | 4902 | Automatic water drainage failed | plugin |
| Station | 4903 | Not enough cleaning solution | plugin |

**Fresh water tank** (`clean_water_cistern_p_17_51`): `Normal`, `Uninstalled`, `Unusable`, `FluidLow`. Other station sensors on the device: dirty water tank `drain_cistern_p_17_52` (`Nor`, `Uninstall`, `Unusable`), mop wash tank `mop_clean_tank_p_17_54` and dust bag `dust_bag_p_17_53` (`Nor`, `Uninstall`).

**Reporting a new code:** an unknown code shows as "Robot/Station error (unknown code)" (state value `robot_unknown` / `station_unknown`). Open an issue with the code (from the attributes), what the robot announced or the app showed at that moment, and what you did to clear it. To add a code yourself, add the number to `ROBOT_ERROR_CODES` or `STATION_ERROR_CODES` in `const.py` (the key is then `robot_<code>` or `station_<code>`) and add that key under `entity.sensor.problem.state` and `entity.vacuum.vacuum.state_attributes.problem.state` in `translations/en.json` and `de.json`. Add the code to the table above and state where its meaning comes from.

## Messages and maintenance

The robot also sends messages, for example when a run is completed. Xiaomi Home passes them on as numbers.

- **Event "Message"** (`event.…`, on the integration's device): fires for every new message. The event type is `message_<code>`, `maintenance_<code>` or `message_unknown`; the attribute `code` holds the number. Error codes (`4…`) do not fire it, they belong to the problem sensor.
- **Sensor "Maintenance"** (diagnostic): the reminder that is currently pending (`maintenance_<code>`), otherwise `none`. A reminder without a known text shows as `maintenance_unknown`. The attribute `code` holds the number.

| Code | Meaning | Source |
|---|---|---|
| 1001 | Battery charged, resuming cleaning | plugin |
| 1002 | Battery low, returning to the station | plugin |
| 1003 | Firmware update failed | plugin |
| 1004 | Firmware update completed | plugin |
| 1005 | New firmware available | plugin |
| 1006 | Battery almost empty, robot will shut down soon | plugin |
| 1007 | Robot is about to shut down, place it on the station | plugin |
| 1008 | Cleaning completed | device |
| 1009 | Clean the dirty water tank | plugin |
| 1010 | Scheduled cleaning started | device |
| 1011 | Scheduled cleaning not possible, another job is running | plugin |
| 1012 | Scheduled cleaning skipped because of Do Not Disturb | plugin |
| 1013 | Scheduled cleaning not possible, battery too low | plugin |
| 1014 | Area not found, cleaning ended | plugin |
| 1015 | Robot is lost, place it on the station | plugin |
| 2001 | Check or replace the side brush | plugin |
| 2002 | Check or replace the main brush | plugin |
| 2003 | Check or replace the dust box filter | plugin |
| 2004 | Check or replace the mop pads | plugin |
| 2005 | Check or replace the dust bag | plugin |
| 2006 | Clean the mop wash tray | plugin |
| 2007 | Check or replace the dirty water tank filter | plugin |
| 2008 | Clean the robot's sensors | plugin |

- Old messages do not fire again: after a restart, a reload or an outage, Xiaomi Home shows the last message once more with its old time, and the integration ignores it. Messages sent while Home Assistant or this integration is not running are lost.
- The event entity stays available when Xiaomi Home is not. Reloading this integration (for example by saving the options) briefly makes it `unavailable`, so exclude that in automations:

```yaml
triggers:
  - trigger: state
    entity_id: event.my_vacuum_message
    not_from: unavailable
    not_to: unavailable
conditions:
  - condition: state
    entity_id: event.my_vacuum_message
    attribute: event_type
    state: message_1014
```

## Result of the last run

The sensor **"Result of the last run"** tells how the last run ended. In the Xiaomi entities, a run that the robot gave up looks the same as a completed one.

| State | Meaning |
|---|---|
| `completed` | The robot reported "cleaning completed" (`1008`) |
| `area_not_found` | The robot reported that it did not find the area (`1014`) and ended the run |
| `no_message` | The run ended without either message, for example because someone stopped it |
| `unknown` | The end or the message was not observed (Home Assistant restarted, this integration was reloaded, or Xiaomi Home was unavailable), the message could belong to another run, or there was no run yet |

Attributes: `rooms`, `room_ids`, `whole_floor`, `duration_seconds` (including pauses and mop washing) and `ended` (end time, UTC). `ended` changes with every observed run, so automations can also react to two equal results in a row.

- A run ends when the job status (`p_17_9`) returns to `Idle`. Pauses and mop washing do not end it. A message counts for a run if it arrives at most 5 s before or after its end; `no_message` therefore appears a few seconds after the end. Later messages do not change the result.
- For 5 s after the end of a run, a message can still belong to that run, so it does not count for the next one. The same applies to messages during an outage and up to 5 s after an outage, a reload or a restart, because a run may have ended in the meantime. A run without a message of its own is then `unknown`, not `no_message`.
- If the start was not observed, there is no duration. If the end was not observed, there is neither a duration nor an end time. After an outage or a restart during a run, the sensor cannot tell whether it is still the same run: the duration is then missing, and the rooms are the ones reported since the outage began. If no run is active afterwards, the result is `unknown` with the rooms known before. A run that started and ended while Home Assistant was not running does not show up at all.
- The sensor keeps its value after a restart and while Xiaomi Home is unavailable.

## Select entities

| Select | Values (command) | Source of state |
|---|---|---|
| Cleaning mode | Vacuum & mop (0), Vacuum (1), Mop (2), Vacuum, then mop (3), Customised (4) | Sensor |
| Suction power | Quiet (0), Standard (1), Strong (2), Max (3) | Sensor |
| Water level | Low (0), Medium (1), High (2) | **Remembered only**, sensor not used (see below) |
| Passes | Once (1), Twice (2) | Sensor |
| Route preference | Fast (0), Daily (1), Deep (2) | Sensor |

All values were confirmed on the device by switching them in the app and reading the sensors. Suction power "Max" and "Strong" partly come from the specification. "Strong" was observed.

**Cleaning mode:** The app has two similar modes, "Vacuum & mop" (both at once) and "Vacuum, then mop" (value 3). The app label does not make the difference obvious, only the value does.

**Water level:** Xiaomi Home has a sensor for it (`water_mode_p_17_12`, values `Low`, `Mid`, `High`; it may be disabled), but this integration does not use it yet. The entity shows the value last set *from Home Assistant*, either with the select or with the `water` field of `clean_rooms` or `clean_floor`. Changes made in the app stay invisible here. If the select is disabled while a call sets `water`, it does not keep that value: after you enable it again, it can show an older one.

## Other services

- `miot_vacuum_rooms.forget_room`: remove a room and its button
- `miot_vacuum_rooms.clean_floor`: whole floor with the global settings (optionally with [settings for a single run](#settings-for-a-single-run)), **untested on the device** (message `[1, "[]"]`)

With several vacuums, pass `entry_id` each time.

## Repairs and diagnostics

The integration stores its source entities (the Xiaomi vacuum and the action, sensor, button and event entities) by their entity registry ID, so renaming them does no harm. When Xiaomi Home creates an entity anew (for example after an update or after setting it up again), the entity gets a new registry ID. On startup, the integration searches the Xiaomi device again for every source whose registry ID is gone (by the numbers at the end of the entity ID, as during setup) and takes over what it finds. Working sources are never replaced. The Xiaomi vacuum itself is only replaced if exactly one other vacuum entity of the Xiaomi integration is on the device and no other vacuum of this integration uses it. The integration also remembers the Xiaomi device, so it can find the sources even when Xiaomi Home recreated all of them at once, as long as the device itself still exists.

What cannot be fixed this way shows up under **Settings → System → Repairs**:

- **Source entities missing** (error): required sources that could not be found on the device, for example `sensor p_17_34`. Check in Xiaomi Home that the device and these entities still exist. If they do not come back, remove the vacuum from this integration and set it up again. Missing optional sources (`stop_clean_a_17_3`, `robot_status_p_17_49`, `clean_water_cistern_p_17_51`, `drain_cistern_p_17_52`, `message_notification_e_17_3`, `message_p_17_36`) do not raise this message.
- **Source entities disabled** (warning): sources that are disabled in Home Assistant, listed by entity ID. Enable them under Settings → Entities. The integration does not enable them by itself.

Both messages appear and disappear without a restart: the integration checks again a few seconds after a source entity, an entity with a matching number or an entity on the Xiaomi device is added, removed, renamed, enabled or disabled. If that check finds a replacement, the integration reloads itself. While the integration entry is disabled, it shows no messages. The messages have no repair dialog.

**Diagnostics:** when you report a problem, attach the diagnostics file: Settings → Devices & services → MIoT Vacuum Rooms → ⋮ next to the vacuum → *Download diagnostics*. It contains the entry title, the rooms and options, every source (entity ID, state, disabled, missing; for the message event also the last code), the integration's own state (room settings switch, open or paused job, problem), the Xiaomi device's manufacturer, model and firmware, and which repair messages are active. In every entity ID, digit runs of six or more (the Xiaomi device ID) are replaced by `**REDACTED**`, for example `sensor.xtl_de_**REDACTED**_xm2216_clean_values_p_17_34`. Registry IDs, device IDs and device identifiers are not included. Room IDs, the title and the firmware version are not redacted.

## Limitations

- **No map.** The map data lives in the Xiaomi cloud. Through the official integration, the robot only reports a map ID locally. The robot names its map file over the LAN, but the file itself has to be downloaded from the cloud with a Xiaomi account; [JONR Local](#alternatives) does this once. This integration does not.
- **No zones.** They would need coordinates from the map. Zone cleaning (`start-clean` type 4) is reported to work on this model, but this integration does not use it.
- **Per-room settings** (the icons below the rooms in the app) are neither read nor set by this integration; set them in the app. No Xiaomi Home entity that reports them is known. Setting them is possible: Xiaomi Home creates an entity for the MIoT action 17.53 (`notify.…_customization_rooms_a_17_53`), and a message in the format used by [JONR Local](#alternatives) changed one room's settings on the device (cleaning mode, suction power, passes and route confirmed in the app; water level not confirmed).
- **New map, new IDs:** [Assumption] If rooms are re-divided in the app or the map is recreated, the IDs change. Learn the rooms again.
- Entities are recognised by the numbers at the end of their entity ID. Renaming entities does no harm (the mapping uses the entity registry), but a different naming scheme in the Xiaomi integration does.

## Alternatives

This integration is a small add-on to the official Xiaomi Home integration. It needs no token, no second account and no cloud map. If you need more than that, there are two related projects for the same robot (`xtl.vacuum.xm2216`, JONR P20 Pro). They are not tested together with this integration.

| | This integration | [JONR Local](https://github.com/Krystianpoprostu/jonr-local) |
|---|---|---|
| Connection | Through the official Xiaomi Home integration (cloud) | Direct to the robot over the LAN (miIO, port 54321) |
| Setup | Pick the vacuum, learn the rooms | Robot IP and device token, one Xiaomi sign-in for the token and the map |
| Rooms | By name, learned from the app | By ID from the saved map, names from the map |
| Map | No | Camera and card, saved copy, no live position |
| Zones | No | Yes |
| Per-room settings and room order | No | Yes (action 17.53) |
| Works with a blocked internet connection | No (Xiaomi Home needs the cloud) | Yes, according to the author's test |
| Other robots | [Assumption] Possibly, if they share the MIoT specification (service 17); not verified | No, JONR P20 Pro only |

**Choose this integration** if you already use Xiaomi Home, want rooms and a clean vacuum entity, and do not want to handle a device token.

**Choose JONR Local** if you want the map, zones, per-room settings from Home Assistant or a connection that works without the cloud. It replaces the Xiaomi Home integration for this robot; do not run both on the same robot without testing.

Lineage: [`xiaomi-vac`](https://github.com/letitbe-dull/xiaomi-vac) → [`jonr-vac`](https://github.com/moriceh/jonr-vac) (JONR P20 Pro only, live cloud map) → [`jonr-local`](https://github.com/Krystianpoprostu/jonr-local) (adds the fully local mode). The command formats listed in these projects match what was confirmed on a device here for room starts (`[3, "[ids]"]`); the rest of their findings come from their own tests.

## Development

The tests use [`pytest-homeassistant-custom-component`](https://github.com/MatthewFlamm/pytest-homeassistant-custom-component), which runs on Linux and macOS, not on Windows. `requirements_test.txt` pins the release that matches the current Home Assistant version. Home Assistant 2026.3 and later need **Python 3.14**.

**One command for all environments:**

```
python scripts/check.py
```

It picks the mode from the environment and prints which one it chose and why. The exit code is the test result. Extra arguments go to pytest (local and WSL mode), e.g. `python scripts/check.py -k vacuum`.

| Environment | Mode |
|---|---|
| Linux, macOS | Runs `python -m pytest` locally. Needs a venv with `requirements_test.txt` installed (`python3.14 -m venv .venv && .venv/bin/pip install -r requirements_test.txt`). |
| Windows with WSL | Runs the tests inside WSL with the venv from the environment variable `MIOT_WSL_VENV` (a Linux path) or `.venv-wsl/` in the repository. If `requirements_test.txt` changed since the last run, it updates the venv first (with `uv` inside WSL). |
| Windows without WSL | **CI mode:** pushes the current branch and waits for the GitHub Actions run of this commit (needs a logged-in `gh`). It refuses to run on `main` or with uncommitted changes, because CI only tests commits. On failure it prints the failed log. |

Setting up the WSL venv (once, inside WSL, from the repository folder; later updates happen automatically):

```
curl -LsSf https://astral.sh/uv/install.sh | sh
uv venv --python 3.14 ~/.venvs/miot-vacuum-rooms
uv pip install --python ~/.venvs/miot-vacuum-rooms -r requirements_test.txt
```

Then set `MIOT_WSL_VENV=/home/<user>/.venvs/miot-vacuum-rooms` on Windows. A venv in your Linux home is much faster than one on the Windows drive and works for all checkouts. In git worktrees `MIOT_WSL_VENV` is required, because a `.venv-wsl/` only exists in the checkout where it was created.

**CI:** `.github/workflows/validate.yml` runs hassfest and the HACS validation (daily and on every push and pull request). `.github/workflows/tests.yml` runs the tests on every push and pull request against the minimum (2026.3.x) and the current (2026.10.x) Home Assistant version.
