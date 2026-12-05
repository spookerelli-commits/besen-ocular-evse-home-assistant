# BESEN / Ocular EVSE for Home Assistant

Unofficial local Bluetooth integration for BESEN BS20-based chargers, including
the Australian Ocular LTE Plus. It uses Home Assistant's Bluetooth layer and
works through a local adapter or ESPHome Bluetooth proxy without MQTT or proxy
firmware changes.

> [!WARNING]
> This reverse-engineered integration is experimental. It has been exercised
> on one single-phase Ocular LTE Plus / BESEN BS20, originally with firmware
> `405.3251.0Q03196`. v0.3.7 connection, telemetry and schedule tests used
> firmware `405.3251.0Q03199`. Supervise the first use of every charging control and
> schedule. It is not affiliated with BESEN, Ocular or EVSEMaster.

## Origin and attribution

This integration originated as a native Home Assistant port of
[`spudstuff/HA-ESP32-Ocular-EVSE`](https://github.com/spudstuff/HA-ESP32-Ocular-EVSE),
a GPL-3.0 ESP32 BLE-to-MQTT bridge. Spudstuff's work established the EVSEMaster
BLE framing, authentication, heartbeat handling, initial telemetry and state
decoding, and basic charging-control behaviour on which this project was built.

This repository is independent because it has a substantially different
architecture: it is a Python integration using Home Assistant's native
Bluetooth stack rather than ESP32 firmware and MQTT. Charger-stored repeated
schedules, independent weekday records, charging-session records, once-off
charging, charger-clock synchronisation, readback verification and the current
connection-management implementation were subsequently developed from
controlled EVSEMaster/vendor-tool captures and field testing.

The upstream contribution remains fundamental to this project and is retained
under the same GPL-compatible terms. See [CREDITS.md](CREDITS.md) for the
detailed acknowledgement and [LICENSE](LICENSE) for the licence.

## Confirmed features

- Bluetooth discovery and six-character EVSEMaster PIN authentication
- ESPHome Bluetooth proxy support
- Live status, plug state, voltage, current, power, energy and temperature
- Start/stop control and live 0â€“32 A current limiting, including zero-current suspension
- Seven independent charger-stored weekday schedules
- Staged schedule edits with exact seven-record write/readback verification
- Charger-stored once-off delay, duration and energy limit
- Automatic charger-clock maintenance after connection, daily and across
  daylight-saving changes, deferred safely while charging
- Manual charger-clock synchronisation while idle
- Charging-record clock-drift comparison and last-sync diagnostics
- Charging-session records and a vehicle-plugged-in sensor
- Connection, packet, unknown-command and schedule diagnostics
- Advertisement signal history with reporting proxy, observation age and stale detection
- Local-midnight reset of the daily reconnect counter

The repeated schedule continues operating without Home Assistant, Wi-Fi or the
Bluetooth proxy. A live test confirmed an all-days schedule write, exact charger
readback and autonomous scheduled charging at the stored start time.

## Compatibility

| Charger | Status |
| --- | --- |
| Ocular LTE Plus, single-phase, firmware `405.3251.0Q03196` | Field tested |
| Ocular LTE Plus, single-phase, firmware `405.3251.0Q03199` | v0.3.7 connection, telemetry and schedule write/readback tested |
| BESEN BS20 APP variants | Expected; community testing required |
| Three-phase BS20 | Unverified |
| Other EVSEMaster models (BN70, BS30, BN30, SQ20, SQW45, CC40) | Protocol compatibility unknown |

Matching enclosure or EVSEMaster support alone does not prove protocol
compatibility. Please submit the compatibility-report issue form for another
brand, firmware or electrical configuration.

## Requirements

- Home Assistant 2026.8 or newer recommended
- A connectable Bluetooth adapter or ESPHome proxy in range
- The six-character PIN used by EVSEMaster
- EVSEMaster fully closed while Home Assistant is connected; tested BS20
  firmware appears to permit only one BLE client

## Installation

### Marketplace (Home Assistant 2026.11+)

Open **Settings > Marketplace**, add
`https://github.com/spookerelli-commits/besen-ocular-evse-home-assistant` as a
custom integration repository, and install **BESEN / Ocular EVSE**. Follow HA's
installation/restart prompts. Older supported HA versions use HACS instead.
The repository still uses `hacs.json`, as required by Marketplace compatibility.

### Manual

1. Download the release ZIP.
2. Copy `custom_components/ocular_evse` to
   `/config/custom_components/ocular_evse`.
3. Restart Home Assistant.

Open **Settings > Devices & services**. A compatible charger advertising the
`FFE4` or `FFE9` service should be discovered. Otherwise select **Add
integration**, search for **BESEN / Ocular EVSE**, and enter the Bluetooth
address, EVSEMaster PIN and optional charging-record user ID.

### Setup fields

- **Bluetooth address** identifies the charger. Discovery fills it in. If
  entering it manually, use six hexadecimal pairs separated by colons.
- **EVSEMaster PIN** is the charger's six-character Bluetooth PIN.
- **Charging record user ID** is optional. It labels charging requests and
  records on the charger. Use up to 16 ASCII characters.

### Removal

To remove the configured charger, open **Settings → Devices & services** and
delete its integration entry from the entry menu. Update dashboards and
automations that reference its entities. To uninstall the code after removing
the entry, use Marketplace or HACS, or remove the integration folder if you
installed it manually. Restart Home Assistant when prompted.

## Data updates and troubleshooting

Live charging data arrives in Bluetooth notifications. Sensors share that
connection and do not poll the charger individually. The advertisement signal
entity checks HA's cached observations every 15 seconds and shows unknown
after 120 seconds without a new observation. A connected charger may stop
advertising, so this entity can be unknown while the link still works.

- **Charger not discovered:** Check the Bluetooth advertisement monitor and
  verify your nearby ESPHome proxy has active connections enabled. Close
  EVSEMaster while Home Assistant is connecting.
- **Entities unavailable:** Check Bluetooth connected, the connection monitor,
  and the diagnostic download. If reconnects recur, compare proxy placement
  and signal at connection. A weak advertisement reading alone cannot
  establish the cause of a dropped link.
- **Start refused while waiting for current:** Wait for the charger to report
  its limit. If a limit change is pending, check Last command result and
  Current limit. Reconnect if the charger has stopped reporting updates.
- **Schedule did not verify:** Refresh the schedule and check the draft and
  the last verified time before retrying.

For consumption charts, use **Total energy**. For charger-stored unattended
overnight charging, use the repeated schedule with write verification. For
automations triggered by a completed charge, listen for the **Charging session
history** event entity changing state and inspect its completed-record
attributes. See the dashboard guide for a setup example.

## Optional dashboard

See the [built-in dashboard guide](docs/DASHBOARD.md) for step-by-step GUI
instructions and a [complete four-view example](examples/evse-dashboard.yaml).
It includes consumption bars, live values, schedule drafts and diagnostics.
No extra Marketplace card is needed. The integration does not create dashboards
automatically or change your existing dashboards.

Current source is **v0.4.1**. It restores the 6 A minimum for current requests
and keeps charger-confirmed readback, active session ID and cached diagnostics.
It also includes v0.3.8's **Bluetooth advertisement signal** with reporting
proxy, last-seen time and freshness attributes. This is advertisement RSSI,
not continuous active-link RSSI, and becomes unknown after 120 seconds without
a fresh observation. The existing connection snapshot is retained.
v0.3.7 testing on firmware
`405.3251.0Q03199` confirmed startup, telemetry, preserved device links and a
schedule write/readback followed by restoration. Natural clock-maintenance and
midnight callback validation is still pending; their dispatch is covered by
regression tests. The v0.3.6 schedule-readback crash fix is retained; the issue
reporter's firmware encoding remains unverified.
Use lifetime **Total energy** for consumption bars. **Session energy** resets
between charges; the newest completed record provides a session summary.
See the guide for measurement freshness, updated session-statistics semantics
and the difference between schedule receipt and write verification.

## Device layout

Entities retain their established unique IDs but are separated into related
devices to reduce clutter:

- **BESEN / Ocular EVSE** â€” live telemetry, manual charging, current limit,
  plug state, clock sync and charging history
- **Repeated charging** â€” all-days and weekday schedule controls, Apply daily
  schedule, discard, refresh and verification state
- **Once-off charging** â€” delay, duration, energy limit and start action
- **Diagnostics** â€” Bluetooth health, RSSI, packets, reconnects, charger-clock
  difference, last clock synchronization and errors

## Current limit and solar charging

The **Current limit** number accepts 6–32 A requests in 1 A steps and displays
the last charger-reported value. **Last readback** shows when it was received.
Manual and once-off starts require a charger-reported limit of at least 6 A.
The existing 30-second start/stop cooldown still applies.

On tested Ocular LTE Plus firmware `405.3251.0Q03199`, the charger rejected
**0 A** over Bluetooth both while idle and while charging. It retained the
previous limit in both tests. For solar automations, use the **Charging**
switch for explicit stop/start. Check
actual power and charger status to verify the outcome. **Active charging session
ID** shows the charger-reported ID while the session is active, including a
vehicle-requested pause when the charger still reports an active session.

## Download diagnostics

In **Settings → Devices & services**, open the integration entry menu and choose
**Download diagnostics**. The export includes cached Bluetooth health, packet
counts, current readback and schedule/clock status. It excludes credentials,
charger addresses, session IDs, raw packets, free-text errors and schedule
times. Review the download before sharing.

## Charger clock

The charger stores repeated schedules against its own wall clock. The
integration synchronizes that clock after each BLE connection and at least once
per local day. It also detects a change to Home Assistant's UTC offset, such as
the start or end of daylight saving, and queues another synchronization.

The confirmed clock-setting command is only used while the charger reports an
idle output. If a synchronization becomes due during charging, it remains
pending and is sent after the charger next reports idle. Completed charging
records provide a separate wall-clock comparison; differences over two minutes
also queue a correction. The manual **Synchronize charger time** button remains
available.

## Repeated charging

Each weekday has its own enable switch, start time and stop time. Edits are
local drafts until **Apply daily schedule** is pressed. The integration writes
all seven records and accepts success only when the charger echoes an exact
match. **Discard schedule changes** restores the last confirmed values and
**Refresh schedule from charger** rereads them.

Changing **All-days start** or **All-days stop** stages that value across all
seven records. Merely pressing **Apply daily schedule** preserves existing
per-day differences. A stop time earlier than its start time means the following
day, matching EVSEMaster.

## Once-off charging

Set the delay, maximum duration and/or energy limit, then press **Start once-off
charging**. Zero duration or energy means unlimited. The integration waits for
the charger acknowledgement before reporting success.

## First live test

Keep the vehicle and charger supervised. Verify read-only values first. Set a
conservative current, start charging, confirm the vehicle starts, wait at least
30 seconds for the anti-cycling cooldown, then stop. Test repeated and once-off
schedules only after manual operation is confirmed.

Enable sanitised debug logging when needed:

```yaml
logger:
  logs:
    custom_components.ocular_evse: debug
```

Logs contain command numbers and payload lengths, not the PIN or raw packet
body. Charging-record attributes can contain the configured record user ID, so
review exports before posting them publicly.

## Development

See the [Home Assistant development audit](docs/HA_DEVELOPMENT.md) for the
checks applied to this custom integration and the remaining work.

The protocol and session-health tests require only Python:

```bash
python -m compileall -q custom_components
python -m unittest discover -s tests -v
```

See [CONTRIBUTING.md](CONTRIBUTING.md) before proposing protocol or charging
control changes. See [CHANGELOG.md](CHANGELOG.md) for protocol findings and the
complete release history, and [CREDITS.md](CREDITS.md) for project lineage.

## Licence and attribution

GPL-3.0-or-later. Original protocol framing and behaviour were ported from
`spudstuff/HA-ESP32-Ocular-EVSE`, also GPL-3.0. See [LICENSE](LICENSE) and
[CREDITS.md](CREDITS.md).
