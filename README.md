# BESEN / Ocular EVSE for Home Assistant

Unofficial local Bluetooth integration for BESEN BS20-based chargers, including
the Australian Ocular LTE Plus. It uses Home Assistant's Bluetooth layer and
works through a local adapter or ESPHome Bluetooth proxy without MQTT or proxy
firmware changes.

## Quick start

1. [Install the integration](#installation), close EVSEMaster and open the
   discovered charger under **Settings > Devices & services**.
2. For Bluetooth alone leave **Use OCPP companion** off. Confirm the address
   and PIN. The review checks Bluetooth visibility. Authentication happens
   after saving. Verify **Bluetooth connected** on the Diagnostics device.
3. For [OCPP companion](#experimental-ocpp-companion), set up OCPP first.
   Pick the charger's Latency Pong sensor and check the suggested controls.
   Suggestions require one identifiable OCPP device and standard entity names.
   Choose meters if needed. Solar control remains off until explicitly enabled.
4. Choose a [dashboard example](docs/DASHBOARD.md). Add EV consumption to
   Energy once. Select Total energy for standalone or see
   [companion metering](#choosing-meters-and-tracking-ev-energy).

![Illustrative standalone and companion dashboard cards with sample readings](docs/dashboard-preview.svg)

## Charging indicators

Both profiles provide **Vehicle plugged in**, **Charging source**, **Charging
expected** and **Charging problem**. The plug sensor keeps its existing unique
ID. See the [dashboard and reminder examples](docs/DASHBOARD.md) for details.

Companion mode hides inactive standalone controls from automatic dashboards.
Offline Stop and Offline clock sync are hidden by default. Existing entities
and history are retained. Individual day switches and time inputs appear
under Configuration. Review entity visibility in Settings to show a hidden
control. Existing custom dashboards require manual edits.

## Upgrading from v0.4.1 or a prerelease

Back up Home Assistant, update the existing installation in place and restart
when prompted. Keep the config entry. Existing standalone users stay on
Bluetooth. Existing companion users retain mappings and saved schedules.
No new profile, automation, Energy source or dashboard is enabled by upgrading.
Review **Configure** one section at a time. Each save reloads the integration.
Make changes between transactions. To switch to a different OCPP device,
clear dependent OCPP meter and limit links before changing charger links.

## Choose a charging profile

| Profile | Who controls charging? | What this integration provides |
| --- | --- | --- |
| Standalone (default) | Home Assistant over Bluetooth | Charging controls, current limit, schedules, clock maintenance and telemetry |
| OCPP companion (experimental) | Your separate OCPP integration | Bluetooth diagnostics, supervised mode changes, shared weekly scheduling, clock sync and manual Offline Stop |

Upgrading preserves the existing standalone profile. If you use Bluetooth
alone, skip to [Installation](#installation).

## Experimental OCPP companion

First configure your charger and OCPP server separately. Confirm that the
charger communicates with the server. The companion does not provision an
OCPP URL or charger ID. Selecting the profile only changes Home Assistant's
Bluetooth behaviour. It does not put the charger Online.

Before switching profiles, unplug the vehicle and review any automations
that use standalone entities. Standalone start and current controls are unavailable in companion
mode. The weekday and time entities are shared.

1. Choose **Use OCPP companion** during setup. For an existing entry go to
   **Settings > Devices & services > BESEN / Ocular EVSE > Configure** and
   select **Operating mode**. Then open **Charger connection**. Check the
   suggested entities against the charger. Use **Advanced** for pong timeout.
2. If an old entry is disabled, keep it disabled until you can select the
   profile or isolate its Bluetooth path during setup. Enabling an unconfigured
   entry with Bluetooth access can send the standalone clock update.
3. In **Diagnostics**, compare **OCPP pong reports**, **Bluetooth connected**
   and **Charger mode over Bluetooth**. The standalone dashboard and charging
   entities are for standalone use. Returning to standalone restores controls
   and clock maintenance. Review automations before switching profiles.

The companion sends Bluetooth login and protocol acknowledgements and reads
the configured mode after authentication and roughly every minute. A valid
reply gives `online` or `offline`. It expires after 90 seconds. Online can
remain selected throughout an Ethernet outage. Use OCPP for charging status,
current, power and session data. Bluetooth may show idle during charging.
The companion never changes mode automatically. A network outage while Online
does not put the charger Offline.

### One weekly schedule for both modes

In Configure > Charger connection, select **Charge Control**, **Connector Status**, **Transaction
ID** and **Latency Pong** from the same OCPP charger. Leave these unmapped
for Bluetooth-only operation. Disable competing charging automations before
using this feature. No saved week exists until you press **Apply weekly schedule**.

1. Choose weekdays and start and stop times in Repeated charging. The
   all-days fields set a common time. Each weekday can then be edited.
   Earlier stops cross midnight. Equal times and overlaps are blocked.
2. **Discard weekly edits** restores the last saved week. **Apply weekly
   schedule** saves all seven days in HA. This authorises future automatic
   Offline synchronisation, including after reconnection or HA restart.
3. Check **Weekly schedule status**. Its attributes include the saved week,
   last event and scheduled OCPP stop timestamp. Review the physical charger
   before relying on a newly synced schedule.

**Online with solar disabled** uses the HA local clock and the OCPP Charge Control switch. HA
must be running. Plug in before the start. The scheduler checks every ten
seconds during the start minute for fresh Online mode and pong data,
Preparing status, no transaction and Charge Control off. It does not catch
up missed starts. It tracks the observed transaction ID and original stop
deadline across restarts and later edits. A stop is attempted only for that
transaction. If the connection drops, check the vehicle directly. HA cannot
guarantee a stop while unavailable. Avoid concurrent manual starts or
changing mappings or profiles during a session.

**Offline** uses the charger's clock. The integration waits for fresh idle,
unplugged readings and compares the saved week with the charger. A difference
replaces the entire stored week, including edits made in other apps. A write
requires an echo and separate readback. Wait for **Bluetooth verified**.
Until then the previous schedule may still operate. Verify local time on
the charger. Disabling every weekday removes the schedule and may permit
charging outside your preferred hours.

Unknown mode blocks new starts. An already tracked OCPP stop is still
checked if Bluetooth becomes unavailable. There is no automatic failover.

### Choosing meters and tracking EV energy

In **Settings > Devices & services > BESEN / Ocular EVSE > Configure**, choose
the power sensors listed below. Use distinct source entities, including meters
without a device class if they report W or kW. Check the grid sign while
importing and exporting. Change meters between transactions. Changing a grid
or EV mapping during a managed solar session blocks further automatic
adjustments for that session.

For dashboard cards, select **Companion net grid power**, **Companion EV power**
and optionally **Companion solar generation**. Their identities stay the same
when you replace the inputs. Existing cards linked directly to a source
still need to be changed once. Grid readings expire after 45 seconds and
Online EV and generation readings after 90 seconds. With a recent OCPP
pong, confirmed Online mode, no transaction and Charge Control off, an
Available or Preparing connector can retain a previous zero. The EV power
attribute `power_source` identifies this as `confirmed_idle`. The solar
controller still checks the actual source meter independently.

For **Energy > Individual devices**, use one of these approaches.

- Prefer a dedicated EV circuit meter's cumulative kWh and matching power
  when it measures the charger in both modes.
- Otherwise pair **Companion EV energy estimate** with **Companion EV power**.
  Select EV power and the OCPP pong sensor in Configure. Confirmed Online
  mode with recent pong reports uses the selected power. Confirmed Offline
  mode uses fresh charger Bluetooth AC frames. This works in the companion
  profile only. Standalone Bluetooth retains its original lifetime total.

The estimate starts at zero on the first valid sample. It integrates the
previous measured watts over elapsed time, skips missing readings, mode
transitions and sampling gaps over 20 seconds, and restores saved kWh on
reload. It cannot recover charging during downtime. An abrupt shutdown can
lose about a minute of updates. It does not import older sessions.

Never add two sources covering the same charging periods. Review the
cutover date before changing sources. Removing a device from Energy can
hide its earlier statistics from that dashboard. The integration does
not edit Energy preferences, recorder history, grid or solar energy sources.

### Surplus solar and overnight handover (experimental)

Solar is off after an upgrade. Keep all solar weekdays off to retain the
existing overnight-only start and stop behaviour. This feature targets a
single-phase charger on connector 1 with OCPP Smart Charging. Test with the
car able to accept charge and supervise the first sessions. The charger
may draw more than requested at startup. A command acknowledgement alone
does not prove that the current limit is being enforced.

**Configure the inputs** under Energy meters, Solar charging and Advanced. Keep
the four OCPP mappings above. Add the following fields for the same charger.

| Field | Selection |
| --- | --- |
| OCPP charger ID | Charger identity accepted by [OCPP start transaction](https://github.com/lbbrhzn/ocpp/blob/main/custom_components/ocpp/services.yaml). |
| Net grid power | Signed W or kW, positive for import, negative for export. Must include the EV. Do not select solar generation. |
| EV active import power | Measured OCPP active import or a dedicated EV circuit power sensor, positive W or kW. |
| Solar generation | Optional gross PV output in W or kW for display only. Surplus control uses net grid export. |
| Session Current Limit | OCPP session number in amps with an entity ID ending in `_session_current_limit`. The station maximum is a separate control. |
| Nominal voltage / maximum | Defaults of 240 V and 32 A. Set the cap within the installation and charger limits. It also applies to overnight charging when solar mode is enabled. |
| Export reserve / delay | Defaults of 200 W and 15 seconds of continuous surplus before starting or resuming. |

**Optional simple controls.** Under Scheduling enable **Save each companion schedule edit
immediately** in options to skip Apply. The **Surplus solar charging** switch
selects all-day surplus or overnight only. Overnight takes priority. See
[dashboard setup](docs/DASHBOARD.md#save-edits-immediately) before switching
from timed solar. Existing installations keep manual saving by default.

**Set the week** on Repeated charging. Solar start and stop initially show
08:00 and 18:00. Set common or individual times, enable the desired solar
weekdays and press **Apply weekly schedule**. At least one enabled solar
day selects continuous transaction management for the whole week. Each
window belongs to its start day and can cross midnight. Overnight wins when
windows overlap. To run solar only, disable the overnight weekdays. Remember
that an empty overnight week can remove restrictions in Bluetooth Offline mode.

| State | Controller behaviour |
| --- | --- |
| Plugged in outside a qualifying window | Wait in Preparing without starting a transaction. |
| Eligible solar window | Request 6 A through the OCPP limited start action. No unrestricted retry. |
| Charging from surplus | Hold the limit while exporting or at zero grid flow. An increase needs at least the reserve plus one amp of headroom (440 W at the defaults). Measured EV power and timing checks still apply. |
| Importing while charging | Divide the imported watts by nominal voltage and round up to whole amps. Reduce the session limit by that amount, without subtracting the reserve again. |
| Reduction below 6 A or outside both windows | Request 0 A on the tracked transaction. Resume after sustained surplus or when the overnight window opens. |
| Overnight window | Start or resume at the configured cap, including a late plug-in. |
| Unplug or manual stop | Release the transaction. After a completed session the charger may need unplugging and reconnecting. |

Grid changes trigger solar decisions. A ten-second watchdog also checks
unchanged meter reports, stale data and schedule boundaries. Starting and
resuming require two qualifying reports about 15 seconds apart by default.
Existing installations keep their saved delay until changed in Options.
After charging power is confirmed, increases are limited to 1 A per fresh
report, about 15 seconds apart or longer. Reductions and pauses can occur
on the next report. For solar regulation the controller rejects
grid samples older than 45 seconds and EV power older than 90 seconds.
It allows for slower EV reporting during startup and ramp steps. With
fresh OCPP control, loss of valid power data during solar charging requests
a pause. HA or network loss can leave the previous limit in force. Check the
charger directly after any failure. The export reserve reduces incidental
imports but cannot eliminate them. The controller does not manage batteries
or change charger mode.

Use **Weekly schedule status** for the saved windows, solar status,
estimated surplus, target amps and last event. Compare actual power with
the target. Stop an owned session before enabling or disabling solar,
changing mappings or switching profiles. No solar windows are written
to Bluetooth. Only the overnight week is synchronised Offline.

**First test** Confirm that grid power goes negative when exporting and
check that the car waits in Preparing. Watch the first 6 A request and
measured power, a 0 A suspension and a resumption. Check that the transaction
ID stays the same at the overnight boundaries. Verify physical behaviour
after a prolonged pause. Automated tests do not establish hardware support.

### Offline clock

When **Set Offline and read schedule** changes the charger from Online to
Offline, the companion queues one clock sync using Home Assistant local time.
It waits for fresh idle output, then checks mode and AC again. Changing mode
or losing the connection cancels a pending sync. Startup, reconnection and
reading an already Offline schedule do not trigger a clock write.

For an already Offline charger, enable **Synchronize Offline clock** in
the device's disabled entities. It is available only with fresh idle readings.
Check **Last clock synchronization** in Diagnostics for the latest acknowledged
time, source and status. Older entries may have no recorded source. An
acknowledgement cannot verify the display or the charger's timezone handling.
Compare the display with local time before relying on a schedule. Correcting
the clock may move the charger into a scheduled window.

### Offline diagnostics and manual Stop

- **Charger start policy** reads the stored setting about once per minute
  and expires after 90 seconds. App and button, App only and Automatic
  describe the configured policy. They do not identify who started a session.
- **Offline charging status** shows the output state from Bluetooth AC
  reports. Its attributes include measurement time, watts, L1 amps, plug and
  protocol state. The companion requests AC readings about every 15 seconds
  while Offline and accepts live AC notifications. Readings expire after
  45 seconds. The sensor becomes unavailable without confirmed Offline mode.
- **Stop Offline charging** is a separate, disabled-by-default button.
  Under **Settings → Devices & services → Entities**, include disabled
  entities, find the button on the charger and enable it for supervised use.
  It is available only with a fresh Offline charging sample. Pressing it
  rechecks mode and output before sending a single stop request using the
  configured user ID. The 30-second control cooldown applies. The button
  cannot start a session or change modes.

After a stop response, the integration requests up to three AC readings
and requires idle output, zero current on every reported phase and 0–1 W
of power. This allows for the observed 1 W idle reading. A timeout,
disconnect or error leaves the outcome uncertain. Check the car and charger
directly before retrying. A device may refuse a stop from a different user.
This experimental button is not an emergency stop. Stored schedules alone
do not guarantee that plugging in outside the scheduled window prevents
charging.

### Supervised mode changes

Both mode buttons are disabled by default. Find them on the main device under
**Settings → Devices & services → Entities** by including disabled entities.
Enable only for supervised use. A mode change may activate stored charging
behaviour or interrupt a session. Check the physical charger and ensure no
transaction is active. Unplug the vehicle first. On one BS20 the mode change
failed with the vehicle connected and succeeded after unplugging. The reason
for the failed request is unknown. Avoid automating these buttons.

- **Set Offline and read schedule** reads the current mode, requests Offline
  only if needed, then checks the reply and queries the mode again after a
  write. Once Offline is confirmed, it requests all seven stored weekdays.
  Inspect the **Charger mode over Bluetooth** attributes for weekly_schedule
  and schedule_read_at. Times use the charger clock. Pressing while already
  Offline refreshes the snapshot without rewriting the mode.
- **Set Online** follows the same mode checks. Confirm OCPP communication
  separately after reconnecting the network.

A missing acknowledgement or readback leaves the outcome uncertain. Check
the device before retrying. A failed schedule read can leave the charger
Offline. No automatic rollback occurs. A schedule read does not establish
that the charger will execute it.

### Interpreting OCPP pong reports

Select the charger's **Latency Pong** entity and match **OCPP WebSocket
ping timeout** to your OCPP settings (default 20 seconds). This setting
only affects the monitor. Leave the sensor blank for Bluetooth-only checks.

| State | What to check |
| --- | --- |
| `recent` | HA received a value below the threshold in the last 90 seconds since setup. A republished value can still be cached. |
| `timeout` | Latency reached or exceeded the threshold. With a 20-second timeout, even a fresh 20,000 ms sample signals a possible outage. |
| `stale` / `waiting` | The last report is at least 90 seconds old or predates setup. |
| `no_data` / `missing` | The entity is unknown or unavailable, or HA cannot find it. |
| `invalid` / `unconfigured` | Choose a non-negative latency sensor in ms or s. Check the timestamp and selection. |

The monitor checks HA every 10 seconds, even without Bluetooth. Compare
it with the OCPP connection events and transaction status before acting.
See the [companion dashboard guide](docs/DASHBOARD.md#ocpp-companion).

**First Ethernet test** — Keep the vehicle disconnected and confirm no open
transaction. Establish a baseline for two minutes with recent reports and
fresh mode replies. Disconnect only the charger's Ethernet cable, record the
time and watch for at least two minutes. Reconnect it and compare recovery
with OCPP disconnect/reconnect events and Bluetooth reply times. If reports
remain recent during a confirmed outage, the selected sensor is unsuitable
for outage detection. Leave the configured mode unchanged throughout.

> [!WARNING]
> This reverse-engineered integration is experimental. It has been exercised
> on one single-phase Ocular LTE Plus / BESEN BS20, originally with firmware
> `405.3251.0Q03196`. v0.3.7 connection, telemetry and schedule tests used
> firmware `405.3251.0Q03199`. Supervise the first use of every charging control and
> schedule. It is not affiliated with BESEN, Ocular or EVSEMaster.

### Hardware verification

On one Ocular LTE Plus running firmware `405.3251.0Q03199`, earlier
companion builds demonstrated mode changes with the vehicle unplugged,
seven-day schedule readback, a manual clock acknowledgement and OCPP
reconnection. The charger stayed configured Online during Ethernet loss.
Check the display clock before plugging in. A stored schedule can allow
immediate charging if the clock is wrong.

The new timeout classification and unexpected reply handling have local
test coverage. Automatic Offline clock adjustment and stopping an active
Offline session still require supervised hardware verification.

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
- Start/stop control and live 6–32 A current limiting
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

For standalone consumption charts, use **Total energy**. For charger-stored unattended
overnight charging, use the repeated schedule with write verification. For
automations triggered by a completed charge, listen for the **Charging session
history** event entity changing state and inspect its completed-record
attributes. See the dashboard guide for a setup example.

## Optional dashboard

See the [built-in dashboard guide](docs/DASHBOARD.md) for step-by-step GUI
instructions and a [complete four-view example](examples/evse-dashboard.yaml).
It includes consumption bars, live values, schedule drafts and diagnostics.
A [five-view companion example](examples/companion-dashboard.yaml) is also available.
No extra Marketplace card is needed. The integration does not create dashboards
automatically or change your existing dashboards.

Current source is **v0.6.5**. Standalone operation retains the 6 A minimum for current requests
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
