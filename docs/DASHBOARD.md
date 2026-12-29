# BESEN / Ocular EVSE dashboard

This is an optional dashboard made entirely from Home Assistant built-in cards.
It is not installed or created by the integration. It needs no Marketplace card,
JavaScript resource, helper, automation or configuration.yaml change. These are
instructions for a user to apply later; development of this example does not
change an existing Home Assistant installation.

## Status and reminders for both profiles

Use a fresh copy of the example map when upgrading. Reuse the existing
plug entity ID for **Vehicle plugged in**. It uses recent Bluetooth
readings in standalone or confirmed Offline mode. Online it requires fresh
mode and OCPP reports and includes Preparing, charging, paused and Finishing
states. Lost contact leaves the reading unavailable.

**Charging source** shows Solar or Overnight for a matching managed OCPP
transaction. Overnight covers the weekly window, even during daytime.
Manual / external means the scheduler cannot claim the transaction.
Bluetooth covers charger-side starts because the initiator is uncertain.
Idle includes pauses. Check power to verify actual consumption.

**Charging expected** uses the saved weekly window or positive solar request
when plugged in. A vehicle pause, finishing or a deliberate solar hold
normally clears it. A manual OCPP charge counts while reported Charging.
Bluetooth uses active output or the schedule read back from the charger.
Without readback, a plugged-in idle charger can show unavailable.

**Charging problem** reports explicit faults immediately. Otherwise it
requires two minutes of expected charging without evidence of delivery.
Online it checks Charging status and, if mapped, fresh EV power above 1 W.
Missing meter data during Charging can make the result unavailable.
This indicator cannot determine battery charge level.

### Optional local reminders

Render [the two automations](../examples/charging-reminders.yaml) using
either filled map. Only plug and problem IDs are required.

```sh
python tools/render_dashboard.py --reminders --map /private/map.json --output /private/reminders.yaml
```

In **Settings > Automations & scenes**, create an empty automation and
choose **Edit in YAML**. Paste one complete object from the generated list
without the outer square brackets or separating comma. Save and repeat for
the second object. Adjust the 20:30 plug reminder and 00:05 charging check
to local needs. Allow more than two minutes after scheduled start. Both
run daily, including unscheduled days, and can remind you if unplugged.
The second checks the problem indicator at that instant. Missing data gets
a separate message. These create persistent notifications inside Home
Assistant only. They never start or stop a charge.

## OCPP companion

### Import the five-view example

Use [the dashboard](../examples/companion-dashboard.yaml) with
[its entity map](../examples/companion-entity-map.json). Keep your filled
map and rendered output outside the repository. Replace empty strings with
your own entity IDs, keeping the keys intact. The placeholder suffixes
match the integration keys. For `ocpp_` entries select Charge Control,
Connector Status, Current Import, Session Current Limit, Energy Session
and Version Firmware from the separate OCPP integration. Enable diagnostic
entities if required. Use the same device throughout.

```sh
python tools/render_dashboard.py --companion --map /private/map.json --output /private/dashboard.yaml
```

In **Settings > Dashboards**, create an empty dashboard. Open it, choose
**Edit dashboard > Raw configuration editor** and paste the rendered file.
Save and review the cards. If generation or firmware is unavailable, remove
its rows from the example before mapping and remove its map key too.
Apply and Discard appear only for pending edits. Manual control
buttons require confirmation. A manual start can bypass solar limits.

### Reading the status cards

**Charging status** describes the observed connector and scheduler state.
**Next scheduled charge** is the next enabled weekly start in HA local time.
It excludes unpredictable solar starts and cannot guarantee vehicle readiness
or that an Offline schedule has been written. An empty week shows unknown.
**Configuration health** flags link and meter issues. Export above reported
PV can also be caused by batteries, other generation or reporting delays.
Confirm grid polarity against a known import before adjusting the source.

### Build with the GUI

For the experimental profile, create a separate view. In dashboard edit
mode add a view called **Charger links**. Choose **Add card** and select
**Entities**. Turn off the header toggle. Add these rows by entity name
from the same charger's Diagnostics device.

- Bluetooth connected
- Charger mode over Bluetooth
- OCPP pong reports
- Charger start policy
- Offline charging status
- Last clock synchronization

Add another Entities card using the separate OCPP integration's connector
status, current, power and session energy. Use a built-in History graph
card for the first three diagnostic rows over 24 hours. Compare changes
in link status with the OCPP charging data. Offline charging status is
expected to be unavailable while Online. Keep mode and Stop buttons off
the monitoring dashboard.

### Companion power and energy

Under **Settings > Devices & services**, open the integration and choose
**Configure**. Select net grid power (positive import), EV power and
optionally solar generation. Use different W or kW sensors. Change these
mappings between transactions.

In the dashboard editor, choose **Add card > Entities**. Add **Companion
EV power**, **Companion EV energy estimate**, **Companion net grid power**
and, if configured, **Companion solar generation**. Use the companion
entities so changing an input does not require editing the card. To show
daily bars, add a **Statistics graph** for the energy estimate, choose
**Change**, **Day** and **Bar**.

The EV meter's `power_source` shows `selected_meter`, `bluetooth` or
`confirmed_idle`. A stale zero can be retained only while Online with a
recent pong, no active transaction, Charge Control off and an Available
or Preparing connector. A missing source or stale nonzero reading is
unavailable. Check the connector and transaction before interpreting a zero.

If upgrading from standalone Bluetooth, review the individual devices in
Energy. Keep one active source per charging period. Do not add the
estimate alongside an OCPP or circuit meter recording the same usage.
The estimate starts at first use and does not reconstruct past sessions.

### Weekly editor

Create a single Entities card using the Repeated charging device. Add
Weekly schedule status, Schedule changes pending, the all-days time fields
and each weekday's switch, start and stop. Turn off the header toggle.
Add two Button cards for Discard weekly edits and Apply weekly schedule.
Use confirmation for Apply. Leave this editor visible for both modes.
Show Charger mode over Bluetooth and OCPP pong reports alongside the week.
The integration chooses the execution path. No helper automations are needed.

### Save edits immediately

In companion options enable **Save each companion schedule edit immediately**.
Then omit Apply and Discard from the companion dashboard. Each valid day or
time edit saves the whole week in Home Assistant. An invalid edit rolls back.
Disable a day before changing both times if an intermediate value would overlap.
With instant saving, even an intermediate valid window can start charging.
Disabling every overnight day can allow unrestricted Offline charging.
Offline writes still wait for an idle unplugged charger and verified readback.

For a simple dashboard add **Surplus solar charging** and the overnight
controls. Turning it on uses surplus at any hour outside overnight charging.
Turning it off selects overnight only. Either action clears the timed solar
day selections and retains the time fields. Enabling a solar weekday returns
to timed operation. Existing timed schedules stay active until edited.
End a managed transaction before switching between solar and overnight-only.
Status attributes `schedule_autosave` and `solar_always` describe the saved mode.

### Solar controls

On the same Repeated charging device add Solar start and Solar stop for
common times. For each weekday add its solar switch and start and stop
times alongside the existing overnight controls. Both use the same Apply
and Discard buttons. Keep the header toggle disabled.

For monitoring, show net grid power, OCPP Active Import Power, measured
current and the Weekly schedule status entity. Its attributes include
`solar_enabled`, `solar_week`, `solar_status`, `surplus_w` and `target_a`.
Each saved weekday stores its enabled flag, local start minute and duration
in minutes. Display the target separately from measured current. Solar
regulation works only Online. See the [setup and test procedure](../README.md#surplus-solar-and-overnight-handover-experimental).

## Standalone dashboard

The four-view example targets Home Assistant 2026.11+ and standalone
Bluetooth operation from v0.3.5 onwards. Earlier versions lack the Schedule
last received entity and reading-context attributes.

All graph configuration was checked locally, but the full HA frontend and real
charger have not been exercised with this example yet.

## Four views

| View | Contents |
| --- | --- |
| Charging | Status, plug/connection state, actual power/current, explicit start/stop, current limit, current/latest session, electrical values and separate recent line graphs |
| Energy and history | Hourly/daily/monthly consumption bars, lifetime total, latest completed charge summary, completion-event timestamp |
| Schedules | Confirmed master state, seven weekday drafts, all-days draft times, Apply/Discard/Refresh, once-off controls |
| Diagnostics | Connection health, packet age, sampled RSSI, reconnects, clock context, protocol details and errors |

**Charger Bluetooth connected** means Home Assistant has connected and
authenticated with the charger. It does not indicate that a vehicle is plugged
in or charging. Check **Vehicle plugged in**, charger **Status**, and actual
**Power** / **Charge current** separately.

The complete example is [examples/evse-dashboard.yaml](../examples/evse-dashboard.yaml).
It uses **JSON syntax, which is also valid YAML**, allowing strict validation
with Python's standard library. You can paste it into HA's YAML/raw editor;
HA may reformat it as conventional YAML when saved. It contains entity
placeholders and must be mapped before use. It is a whole dashboard, not one card.

## Find your entities first

Entity IDs are assigned by your HA registry and may differ by installation and
related device. Do not rename existing entities just to match this example.

1. Open Settings > Devices & services > BESEN / Ocular EVSE.
2. Inspect the main, Repeated charging, Once-off charging and Diagnostics devices.
3. Open the entity settings to copy its entity ID. You can also use the entity
   selector while adding cards or search the States tool for the charger.
4. Match the labels below. Prefixes such as `sensor.evse_` in the example are
   **placeholders**, not a promise of the IDs the integration will create.

| Placeholder/key | Entity label to select |
| --- | --- |
| `sensor.evse_total_energy` | Total energy, on the main charger |
| `sensor.evse_session_energy` | Session energy |
| `sensor.evse_l1_current` | Charge current |
| `sensor.evse_l1_voltage` | Voltage |
| `number.evse_start_current` | Current limit (the historical key is start_current) |
| `binary_sensor.evse_plug_connected` | Vehicle plugged in |
| `binary_sensor.evse_bluetooth_connected` | Bluetooth connected |
| `switch.evse_charging` | Charging, on the main charger |
| `switch.evse_repeated_schedule` | Repeated schedule, on the related Repeated charging device |
| `switch.evse_schedule_day_0` ... `_6` | Schedule Monday ... Sunday |
| `time.evse_schedule_day_0_start/stop` ... `_6_start/stop` | Weekday start/stop draft controls |
| `time.evse_schedule_start/stop` | All-days start/stop |
| `sensor.evse_schedule_draft` | Schedule changes pending |
| `sensor.evse_schedule_last_received` | Schedule last received (v0.3.5+) |
| `sensor.evse_schedule_last_verified` | Schedule last verified (successful write echo only in v0.3.5+) |
| `sensor.evse_last_charging_record` | Last charging session |
| `event.evse_charging_session` | Charging session history |
| `sensor.evse_rssi` | Bluetooth signal at connection (previously Bluetooth signal) |
| `sensor.evse_advertisement_rssi` | Bluetooth advertisement signal; new in v0.3.8 |
| `button.evse_apply_schedule` | Apply daily schedule |
| `button.evse_discard_schedule` | Discard schedule changes |
| `button.evse_refresh_schedule` | Refresh schedule from charger |
| `button.evse_start_once_off` | Start once-off charging |
| `button.evse_synchronize_time` | Synchronize charger time |

The complete list is in [evse-entity-map.json](../examples/evse-entity-map.json).
Remaining keys closely match their labels, including status, power, duration,
clock, packet, reconnect, once-off settings and error entities. Resolve each
against your own registry. Names on related devices often use a different prefix.

## Option A: build through the GUI

1. Go to Settings > Dashboards > Add dashboard > New dashboard from scratch.
   Name it EV charging and choose `mdi:ev-station`. This leaves your existing
   dashboards unchanged.
2. Open it and choose Edit dashboard. If HA offers an automatically populated
   view, take control of **this new dashboard** through its menu. Add four views:
   Charging, Energy and history, Schedules, Diagnostics; choose Sections layout.
3. On Charging, Add card > Tile for Status, Vehicle plugged in, Bluetooth
   connected, Power and Charge current. Set informational tile taps/icons to
   More info, rather than toggle. Add an Entities card for Current limit and
   the session values. Label session values "Current / latest".
4. Add separate History graph cards for Power and Charge current, each showing
   12 hours. Add Voltage and Charger temperature as smaller tiles/entities.
5. Add Button cards for Start and Stop. In their interactions, choose Perform
   action, `switch.turn_on` or `switch.turn_off`, targeting the verified main
   Charging switch. Enable confirmation for Start. These are real charger
   controls; merely viewing the dashboard should not operate anything.
6. On Energy and history, Add card > Statistics graph. Choose **Total energy**,
   **Bar**, **Day**, **Change**, and 14 days. Repeat for Hour/2 days and Month/365
   days if wanted. Do not select Sum (running cumulative total), Max, Session
   energy or Power as a replacement for consumption change.
7. Add an Entities card for Last charging session and Charging session history.
   To reproduce the formatted completed-charge summary, add a Markdown card and
   paste the `content` template from the mapped example using Show code editor.
   Complex templates are not available as ordinary visual form fields.
8. On Schedules, add Entities cards for each weekday's draft enable/start/stop.
   Add All-days start/stop separately. Show Changes pending, Last received and
   Last verified next to Apply/Discard/Refresh Button cards using `button.press`.
   The example includes explicit, confirmed master-enable/disable actions.
9. Add a separate once-off settings card for delay, duration and energy. Add a
   Start once-off button targeting its own button entity, with confirmation.
10. On Diagnostics, add Entities cards for health, packet timestamps, RSSI,
    reconnects, errors, command result and clock diagnostics. Add a History
    graph for Bluetooth connected if desired. Leave manual clock sync here.

You may start with just the daily consumption graph and status tiles. GUI
labels can vary slightly by HA release; the full example shows the exact card
configuration. No hidden frontend plugin is required.

## Option B: paste the complete example into a new dashboard

Never paste a whole dashboard into the configuration of an existing card or
overwrite an existing dashboard. First make a new empty dashboard as above.

Keep actual entity mappings and personal rendered dashboards **outside the
public repository**, even if a file would be ignored by Git. Only the blank
placeholder map and generic dashboard belong in this checkout. Do not copy
private agent instructions, HA exports, logs or handoffs into this repository.

For a reproducible mapping on your development PC, create a separate private
folder. This generic example uses your local application-data folder:

```powershell
$privateDashboardDirectory = Join-Path $env:LOCALAPPDATA 'EVSE-Dashboard-Private'
New-Item -ItemType Directory -Path $privateDashboardDirectory -Force
Copy-Item examples/evse-entity-map.json (Join-Path $privateDashboardDirectory 'entity-map.json')
```

Fill every blank value in the local map with the matching entity ID copied
from HA. Do not edit the keys. Then run from the repository folder:

```powershell
python -B tools/render_dashboard.py --map (Join-Path $privateDashboardDirectory 'entity-map.json') --output (Join-Path $privateDashboardDirectory 'dashboard.yaml')
```

This local-only tool checks complete mapping and matching entity domains,
replaces references in cards, actions and templates, and refuses to overwrite
an existing output file. It never connects to HA. The map and rendered
file stay outside the public checkout; keep the distributed blank map unchanged.
The repository's local-file ignore rules are only a fallback, not a reason to
store personal data there. To regenerate, choose a different private output
filename or remove only your previous generated file.

Open the new dashboard > Edit > menu > Raw configuration editor. Paste the
rendered file, save, and verify all entities resolve before using controls.
You can also manually replace all placeholders in a copy of the distributed
example, but the helper catches omissions. Existing registry IDs are preserved.

## Interpreting the data correctly

- **Total energy** is the lifetime meter and the source for consumption bars and
  HA Energy's individual-device configuration. Its unknown-before-first-real-AC
  behaviour remains. Existing energy-statistics outliers are not repaired here.
- **Session energy** is now `total_increasing` and unknown before real session
  telemetry. HA can recognise a reported drop as a new counter cycle. Missing
  packets/resets and small-drop filtering still mean it is not a substitute for
  the lifetime meter or a completed-session archive. Earlier incorrect session
  statistics are not rewritten. A separately approved HA statistics review may
  be needed after changing from the previous `total` metadata.
- **Session energy/duration/maximum current** remain the current or latest
  reported session after charging stops. Their attributes show `charge_id`,
  `session_active` and `measurement_received_at`; they are not a new charge just
  because HA has restarted or reconnected. Other measured sensor attributes
  carry their own source-packet receipt time. Unknown remains unknown, not 0.
- **Charging switch on** means protocol session active, including a vehicle pause.
  Look at actual power/current and status to know whether energy is flowing.
- **RSSI** is a connection snapshot. `sampled_at` is when HA retrieved the cached
  BLE observation; it is not a continuously measured signal trace.
- **Bluetooth advertisement signal** updates from HA's selected advertisement
  observations, including proxies that only forward advertisements. Open its
  More info attributes for `proxy_name`, `source`, `last_seen`, `age_seconds`
  and `stale`. Freshness is checked every 15 seconds; the numeric state becomes
  unknown after 120 seconds without a new observation. Re-reading cached data
  never refreshes its timestamp. The reporting proxy can differ from the active
  connection's proxy. The charger may stop advertising while connected, so this
  sensor cannot provide continuous connected-link RSSI. Unknown periods are
  expected when observations stop; the last observation remains in attributes.
  HA records received signal updates normally unless excluded from Recorder.
- Existing private mappings made before v0.3.8 need the new advertisement-signal
  placeholder mapped before rendering the updated example. Add it through the
  GUI to an existing dashboard; installing the integration does not edit it.
- **Clock difference** is an observation, with `basis` and `checked_at`. After a
  clock-setting acknowledgement, zero is assumed rather than independently read
  back. Comparing record end time with receipt time also includes delivery delay.
- **Schedule last received** means a valid readback arrived. **Last verified**
  means a requested write matched all enable flags and enabled-day times. A
  mismatched/unsolicited response does not advance Last verified. These schedule
  timestamps are runtime diagnostics and start unknown after a fresh client.
- **Draft edits** are not active until Apply. The master switch writes immediately.
  If no weekdays are enabled, master-enable enables all seven; it does not restore
  a remembered weekday selection. Disabled times are retained only in memory.
  Refresh replaces pending edits. Overnight stop is next day; equal times mean
  a full 24-hour window. Once-off 0 duration/energy means unlimited.
- **Completed-charge summaries** use the chronologically newest valid charger
  record, not last arrival. No charger timestamps can be independently corrected
  by this dashboard; a charger with a wrong clock can still produce wrong dates.
  Event state is receipt time. The integration retains 100 sorted records but
  this built-in example shows only the newest, not a per-session bar chart/table.
- There is no vehicle battery percentage, remaining range, vehicle charging ETA,
  tariff/cost, solar/grid split or guaranteed next-charge prediction in the
  current integration. Do not label guessed values as charger measurements.

## Validation and rollout

The example and entity map are parsed and checked locally by the test suite.
That does not establish that HA's frontend has rendered every card, that the
recorder has compiled statistics, or that the charger has accepted a control.
A later approved installation should check entity resolution, unknown/loading
states, EV pause, a new session, energy bars across midnight, pending schedule
edits, matching/mismatching echoes and clock deferral. Preserve existing data;
do not trigger charging just to test a graph. The standard entity popup remains
controlled by HA and is not changed by this dashboard.

References checked against current Home Assistant documentation:

- [Dashboards](https://www.home-assistant.io/dashboards/dashboards/)
- [Sections](https://www.home-assistant.io/dashboards/sections/)
- [Statistics graph](https://www.home-assistant.io/dashboards/statistics-graph/)
- [Actions and confirmation](https://www.home-assistant.io/dashboards/actions/)
- [Sensor statistics semantics](https://contributors.home-assistant.io/core/entities/sensor/)
- [Marketplace](https://contributors.home-assistant.io/marketplace/)
