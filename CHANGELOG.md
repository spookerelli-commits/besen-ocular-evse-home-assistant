# BESEN / Ocular EVSE for Home Assistant — Project History

This document records the development of the unofficial native Bluetooth
integration for the Ocular LTE Plus / EVSE BS20. The integration was developed
against charger firmware `405.3251.0Q03196` and communicates locally through
Home Assistant's Bluetooth layer, including ESPHome Bluetooth proxies.

The project began as a Home Assistant port of the reverse-engineered
[`spudstuff/HA-ESP32-Ocular-EVSE`](https://github.com/spudstuff/HA-ESP32-Ocular-EVSE)
firmware. Repeated scheduling was subsequently decoded from an Android HCI
snoop capture of EVSEMaster communicating with the charger.

## Current project status

- Current source: **v0.6.5** (experimental companion, standalone by default).
- Discovery, authentication, telemetry, charge control, current limiting and
  charger-stored repeated schedules are working in live use.
- Live charging values have been compared with the EVSE display, and a schedule
  written by Home Assistant was read back correctly by EVSEMaster.
- The schedule UI exposes the protocol's seven independent weekday records and
  stages edits until they are explicitly applied.
- The observed development connection is weak, approximately -95 to -98 dBm.
  Connection diagnostics are included so proxy placement can be evaluated.
- This remains an unofficial integration tested with one BS20 charger; firmware
  versions and validation coverage are listed in the README compatibility table.

## Protocol findings

- BLE service UUIDs: `FFE4` and `FFE9`.
- EVSEMaster uses the charger's six-character PIN for authentication.
- Repeated-schedule write command: `0x810E`.
- Repeated-schedule response/readback: `0x010E`.
- The repeated-schedule payload contains seven discrete nine-byte records,
  ordered Monday through Sunday.
- Each day stores enabled state, start minute and duration. The app derives the
  displayed stop time; a stop earlier than the start represents the next day.
- EVSEMaster sends the schedule only when Enable or Disable is pressed, not
  while individual fields are being edited.
- The schedule is stored in the charger and continues to operate without Home
  Assistant, Wi-Fi or the Bluetooth proxy.

## Release history

### v0.6.5 - 2026-12-29

- Reuse the plug sensor across profiles. Add charging source, expected
  charging and problem indicators with a two-minute start grace period.
- Hide inactive standalone controls in companion mode and restore them on
  return. Preserve user hides and remember manual reveals. Group individual
  day and time inputs under Configuration and hide Offline maintenance
  buttons by default.
- Update the optional built-in dashboards, add conditional OCPP controls
  and provide two local notification examples. No charging logic changes.

### v0.6.4 - 2026-12-29

Stable update for standalone Bluetooth users. OCPP companion and single-phase surplus solar remain opt-in and experimental.

- Choose a profile first. Guided setup checks Bluetooth visibility, suggests OCPP entities and reviews the connection before saving.
- Edit one of six configuration sections at a time. Existing settings and entity identifiers are retained. Conflicting OCPP devices and connection changes during a managed transaction are blocked.
- Add companion Charging status, Next scheduled charge and Configuration health, plus a five-view dashboard example.
- Includes the shared weekly schedule, optional immediate saving, all-day solar, companion power and estimated energy tracking from the prereleases.

Back up Home Assistant and update in place. Leave the existing entry installed. No dashboard is installed automatically. Before changing profiles, unplug the vehicle, review automations and check Energy sources to avoid double counting. See the README for setup and limitations.

### v0.6.4b2 - 2026-12-28

- Retain a previously measured zero when the charger is Online, OCPP is responding, the connector is Available or Preparing, Charge Control is off and there is no transaction. An unavailable meter or stale charging reading still shows unavailable.
- Report the EV power source in the companion sensor attributes. Idle display values never enter solar control.
- Publish companion energy on power or source transitions and the ten-second timer. Continue sampling between updates without creating recorder entries for unrelated Bluetooth packets.
- Update the dashboard guide with companion meter selection and energy migration advice.

Standalone Bluetooth operation, scheduling rules and charging commands are unchanged. This is an experimental prerelease. Back up Home Assistant before updating.

### v0.6.4b1 - 2026-12-27

- Choose separate grid, EV and optional solar generation power sensors in Configure. EV power can come from OCPP or a dedicated circuit meter. Generation is for display only.
- Add companion grid, solar and EV power sensors with stable identities when meters change. EV power follows the selected meter Online and fresh Bluetooth readings Offline.
- Add a persistent EV energy estimate in kWh. It starts at zero, skips telemetry gaps and does not backfill earlier sessions.
- Reject duplicate selections, incompatible power units and feedback from companion outputs.

Change meters between sessions. For Home Assistant Energy, prefer a dedicated cumulative EV meter where available. Avoid counting the same charging periods twice. Existing dashboards and recorder history are unchanged.

190 local tests passed. Startup and suspended operation were verified on hardware. Positive-load energy accuracy and recovery of a nonzero total after restart still need live testing.

### v0.6.3 - 2026-12-27

- Hold the solar current limit during confirmed charging when grid export
  falls below the reserve. Keep the reserve for starts, resumes and increases.
- Reduce the limit by the measured grid deficit rounded up to whole amps,
  pausing when the resulting limit would be below 6 A.

### v0.6.2 - 2026-12-27

- Add optional immediate saving for companion schedule edits. Serialize
  edits and restore the saved week if validation or storage fails.
- Add a Surplus solar charging switch for all-day surplus or overnight only.
  Overnight takes priority. Using this switch clears timed solar day
  selections but keeps their times. Existing schedules remain unchanged
  until edited. Manual saving remains the default.
- Preserve transaction ownership checks and verified Offline schedule sync.

### v0.6.1 - 2026-12-27

- React to fresh grid measurements and default to a 15-second solar start
  and resume delay. Existing saved delays remain configurable in Options.
- Increase by up to 1 A per fresh reading about 15 seconds apart after
  confirming charging power. Account for slower OCPP power updates.
- Preserve the overnight schedule, meter watchdog and transaction checks.

### v0.6.0 - 2026-12-25

- Add opt-in single-phase surplus solar scheduling in OCPP companion mode.
  Stage per-day solar and overnight windows together. Existing overnight
  schedules retain their behaviour unless a solar weekday is enabled.
- Wait for Preparing and sustained export, request a limited 6 A start,
  adjust the session limit and use 0 A pauses between windows. Give
  overnight charging priority on the owned transaction.
- Add power freshness checks, mapping checks, schedule status attributes
  and simulated charging, pause, midnight and restart tests. Hardware
  verification of limited starts and prolonged pauses is pending.

### v0.5.5 - 2026-12-24

- Add one persistent weekly schedule for companion mode. Online uses the
  selected HA OCPP entities and tracks the scheduled transaction. Offline
  compares all seven days and synchronises an unplugged idle charger with
  echo and readback verification. No schedule is active until applied.
- Add schedule status, draft discard and apply buttons, and regression
  tests for midnight, restart, mode changes and conflicting sessions.
  Live hardware validation pending.

### v0.5.4 - 2026-12-24

- Bundle the opt-in companion changes from development builds v0.5.0 to
  v0.5.3. Existing standalone entries retain their charging controls.
- Flag OCPP latency at or above the configured ping timeout. Validate units
  and distinguish stale readings from a fresh timeout.
- On an unexpected single-byte mode acknowledgement, read back the mode
  once and report uncertainty without retrying the write or syncing time.
- Include cached mode, reply time and Offline data availability in diagnostics
  without exporting schedules or sensor IDs. Add a companion dashboard guide.
- Earlier builds confirmed unplugged mode changes, schedule readback and
  OCPP recovery on one BS20. See the README for outstanding hardware checks.

### v0.5.3 - 2026-12-24

- Queue a single local clock sync after a confirmed companion transition to
  Offline. Recheck Offline mode and idle output before setting the clock.
- Add an opt-in manual Offline clock button and restore the source and time
  of the last acknowledged sync across restarts.
- Allow 1 W idle power during Offline stop verification while requiring idle
  output and zero reported phase currents. Live confirmation is pending.

### v0.5.2 - 2026-12-24

- Added companion start-policy readback and fresh Offline AC output status.
- Added a disabled-by-default Offline Stop button with mode and output
  checks, a single stop request and separate AC verification.
- Wait for outstanding mode and AC polls before a manual exchange. Added
  tests for delayed replies, disconnects, stale readings and stop failures.
- Live verification of the new functions is pending.

### v0.5.1 - 2026-12-24

- Added disabled-by-default manual Offline and Online companion buttons.
  Each change requires an acknowledgement and a separate mode query.
- Read the seven-day schedule on confirmed Offline and expose a timestamped
  snapshot. No automatic failover, schedule writes or charge commands.
- Added synthetic mode transition and failure tests. Hardware validation pending.

### v0.5.0 - 2026-12-24

- Added an optional OCPP companion profile with separate Bluetooth mode
  readback and Home Assistant OCPP latency report freshness diagnostics.
- Restricted companion Bluetooth traffic to login, acknowledgements and
  mode queries. Charging and clock controls remain available in standalone.
- Added synthetic regression tests and an idle Ethernet outage test procedure.
  Live validation is pending. Automatic fallback is outside this version.

### v0.4.1 - 2026-12-05

- Restore the 6–32 A range for Current limit requests. Live Ocular LTE Plus
  tests on firmware `405.3251.0Q03199` rejected 0 A while idle and while
  charging, retaining 32 A and 6 A respectively.
- Retain charger-reported readback, including a reported value below 6 A if
  seen, so a stale higher limit cannot permit a start. Existing charging
  controls, entity identity and cooldown are unchanged.

### v0.4.0 - 2026-12-05

- Show the charger-reported current limit and its readback time. Manual and
  once-off starts require a reported limit of at least 6 A.
- Document the live Ocular test where a 0 A Bluetooth request returned 6 A and
  charging continued.
- Add a cached Home Assistant diagnostics download and an Active charging
  session ID sensor. Existing entity identities and storage keys are retained.
- Follow HA runtime data, push entity and parallel-action conventions. Add
  package-local Marketplace icons, categories, connectivity and validation jobs.
- Keep the first control available immediately after a host boot. Apply the
  30-second cooldown once a control request has been issued.
- Validate manually entered Bluetooth addresses and log availability changes
  once per outage and recovery. Translate current-limit start validation.

### v0.3.9 - 2026-12-05 (live hardware validation pending)

#### Fixed

- Remove the integration's 6 A input minimum: Current limit now accepts 0–32 A
  in 1 A steps so solar automations can request native zero-current suspension
  and restore a positive limit using the same current-setting command.
- Accept 0 A current readbacks, including after reconnect, instead of retaining
  a stale positive limit. Keep the 32 A upper bound, entity identity, protocol
  framing, write timeouts and separate start/stop cooldown unchanged.
- Add real number/client/protocol regressions for zero writes and readbacks,
  restoring a positive limit, bounds, invalid readback and failed-write state.
  Tests verify command behaviour; live suspend/resume validation is pending.

Includes the v0.3.8 advertisement-signal diagnostics below.

### v0.3.8 - 2026-11-29 (local revision; live validation pending)

#### Added

- Add **Bluetooth advertisement signal**, using passive HA advertisement updates
  and a 15-second cache/freshness refresh. Include reporting proxy/source,
  last-seen time, observation age and stale status. Mark the numeric reading
  unknown after 120 seconds without a fresh observation; cached/replayed data
  retains its original age. No active scans, GATT polling or forced reconnects.
- Keep **Bluetooth signal at connection** and its existing entity identity.
  Advertisement RSSI is separate from active-connection RSSI; reporting proxies
  may differ, and connected chargers may stop advertising altogether.
- Extend the generic dashboard example, blank entity map and GUI instructions.
  Existing dashboards are not changed automatically.
- Add regression coverage for freshness, stale/replayed/invalid observations,
  proxy changes, passive subscription, event-loop callbacks and unload cleanup.

### v0.3.7 - 2026-11-29

#### Fixed

- Keep the midnight reconnect-counter reset and scheduled clock maintenance on
  Home Assistant's event loop. Mark both timer handlers as callbacks so state
  publication, diagnostic persistence and background-task scheduling do not run
  in an executor thread. Existing clock charging/idle guards remain unchanged.
- Add thread-aware regression coverage for daily rollover, clock maintenance,
  UTC-offset changes, charging deferral and timer cleanup.
- Replace deprecated related-device `via_device` links with `via_device_id`.
  Register or reuse the main charger before loading entity platforms; preserve
  the existing main/related identifiers, entity unique IDs and device grouping.
- Include the command, write response mode and timeout limit in BLE write
  timeout errors, and retain the exception type/cause in connection-failure
  diagnostics. Add a successful-write debug message. Serialized writes, the
  shared timeout budget, existing fallback and reconnect recovery are unchanged.
- Add regression coverage for parent registration/reuse and related-device IDs,
  primary/fallback timeouts, packet-worker failure signalling, cancellation,
  payload compatibility and write serialization.

#### Validation

- All 84 local regression tests pass. Live v0.3.7 testing used a single-phase
  Ocular LTE Plus / BESEN BS20 on charger firmware `405.3251.0Q03199`.
- Confirmed startup, telemetry, existing entity/device identities and links,
  and a changed weekday schedule with charger readback and verified restoration.
  No device-link/thread-safety warnings or connection failures appeared in the
  checked post-deployment window.
- The next natural clock-maintenance and midnight callbacks have not yet been
  observed on v0.3.7. Thread-aware regression tests cover their dispatch; this
  does not establish long-term stability or compatibility with other firmware.

### v0.3.6 - 2026-11-28 (test build)

#### Fixed

- Prevent invalid repeated-schedule readbacks from raising an out-of-range time
  error and stopping the Bluetooth packet worker (issue #1). Reject unsupported
  day flags and invalid enabled-day start/duration values before changing state;
  preserve the previous schedule and pending edits without confirming a write.
- Ignore unused out-of-range time fields in disabled schedule records. Schedule
  time entities return unknown for invalid draft values instead of raising or
  wrapping an invalid start into a plausible time.
- Add regression coverage for the reported hour-93 failure, continued heartbeat
  processing, pending-write verification, disabled records and valid boundaries.
  Fixtures are synthetic: the reported firmware's raw response is unavailable,
  so its schedule encoding and real-hardware compatibility remain unverified.

### v0.3.5 - 2026-11-28 (source update; live validation pending)

#### Fixed

- Keep completed charging records chronologically sorted and deduplicated;
  old/replayed records no longer replace the newest completed-session display.
  Restore the newest 100 records without replaying completion events.
- Separate **Schedule last received** from successful write verification.
  A mismatched or unsolicited readback no longer advances **Schedule last verified**.
- Treat Session energy as a reset-aware `total_increasing` counter and initialise
  it as unknown until genuine charging-status telemetry. Use lifetime Total
  energy for hourly/daily/monthly consumption. Existing statistics are not repaired.
- Require fresh, explicit idle AC status for manual clock synchronization too,
  including rechecking state after waiting for the clock lock.
- Add measurement receipt times, session context, RSSI snapshot context and clock
  observation basis. Hide fabricated startup measurements before source telemetry.
- Replace repository placeholders with the confirmed owner `spookerelli-commits`.

#### Added

- Optional four-view dashboard using built-in HA cards, an entity mapping example,
  a local rendering helper and detailed GUI instructions. No automatic dashboard
  creation, custom frontend dependency or HA configuration edits.
- Regression coverage for record ordering/replay/restore, schedule verification,
  session counters, measurement context and manual clock guards.

#### Compatibility and validation

- Existing entity unique IDs and the lifetime Total energy startup fix remain.
- Session energy's state class changes from `total` to `total_increasing`.
  Previously accumulated session-statistics errors require a separately approved
  HA review; no existing history is deleted or rewritten by this integration.
- The new **Schedule last received** entity is additive. Existing Last verified
  now specifically means a successful requested schedule write echo.
- Current documentation uses Marketplace for HA 2026.11+, with HACS noted for
  older versions. The metadata filename remains `hacs.json`.
- Publishing this source does not install it into Home Assistant or establish
  live acceptance. Old v0.3.4 release ZIPs are unchanged; v0.3.5 release assets
  must be built separately from the chosen source commit.


### v0.3.4 - 2026-11-14

#### Fixed

- Initialize lifetime **Total energy** as unknown until the first genuine
  AC-status measurement. Authentication before telemetry no longer exposes a
  synthetic zero that can inflate Home Assistant energy statistics.
- Preserve genuine decoded zero readings, `total_increasing` metadata, entity
  unique IDs and the last measured lifetime total across BLE reconnects.

#### Tests

- Add five regression tests exercising the production client, packet parser
  and sensor with HA/BLE boundaries stubbed: startup/login, heartbeat
  authentication, both AC-status variants with genuine zero, reconnect/reload,
  and truncated AC status. Four fail against v0.3.3 and pass with this fix.
- All previous 33 tests remain in place. Clock, schedule and BLE control logic
  are unchanged.

This prevents future startup spikes; it does not repair existing statistics.
Review and correct an existing outlier separately using Home Assistant's
Statistics adjustment tools. Live restart/reload validation remains pending.

### v0.3.3 — 2026-11-13

#### Fixed

- Automatically synchronize the charger wall clock after a successful BLE
  connection once a fresh idle status has been received.
- Detect changes to Home Assistant's local UTC offset, including daylight-saving
  transitions, and queue a clock correction.
- Use Home Assistant's configured local timezone when building the clock-setting
  payload instead of relying on the Python process timezone.

#### Added

- Daily charger-clock maintenance as a fallback for missed offset-change events.
- Safe deferral of automatic clock writes while charging, followed by an
  automatic attempt when the charger reports idle.
- Compare new charging-session end times with Home Assistant wall time. A
  difference over two minutes queues a clock correction; historical/replayed
  records are excluded from the comparison.
- **Charger clock difference** and **Last clock synchronization** diagnostics.
  The clock-difference attributes show the observation time, synchronization
  status and reason.
- Persist the last successful clock-synchronization time across Home Assistant
  restarts.

The manual **Synchronize charger time** action remains available.

### v0.3.2 — 2026-08-27

#### Fixed

- Reset **Reconnects today** at Home Assistant local midnight even when the BLE
  connection remains continuously healthy. The existing connection-time date
  check remains as a fallback for restarts, missed callbacks and clock changes.
- Corrected documentation to use the actual **Apply daily schedule** button
  label and clarified that pressing it without editing preserves independent
  weekday records.
- Removed the development charger's Bluetooth address from public examples.

#### Changed

- Grouped entities into related **Repeated charging**, **Once-off charging** and
  **Diagnostics** devices while retaining every existing entity unique ID.
- Broadened the displayed integration identity to **BESEN / Ocular EVSE** to
  reflect the underlying BS20 platform. Confirmed support remains limited to
  the field-tested Ocular LTE Plus firmware.

#### Project and collaboration

- Added HACS custom-repository metadata, automated compile/JSON/unit-test
  checks, contribution and security guidance, pull-request checks, and issue
  forms for bugs and regional charger compatibility.
- Added clear experimental status, supported/untested model boundaries, live
  validation results and privacy guidance.
- Added prominent upstream project attribution and a dedicated `CREDITS.md`
  describing inherited protocol foundations and subsequent development.
- Replaced the abbreviated licence notice with the complete GPL-3.0 text and
  retained upstream attribution.

### v0.3.1 — 2026-08-24

#### Fixed

- Corrected charger-clock synchronization from the incorrectly split
  `0x079C` command to the captured OCPP Set Tool exchange: command `0x8207`,
  payload `9C YY MM DD HH MM SS`, and response `0x0207` with success byte `01`.
- Clock synchronization now distinguishes a positive charger acknowledgement
  from a rejection instead of treating any response as success.

#### Improved

- Renamed the compatible common schedule controls to **All-days start** and
  **All-days stop**. They now stage the chosen time across all seven weekday
  records; **Apply daily schedule** performs the single verified write.
- Schedule debug logging now reports all seven requested and returned daily
  records, confirms exact matches, and identifies individual mismatched days.
- Existing entity IDs and unique IDs are retained for the renamed all-days
  controls.

### v0.3.0 — 2026-08-24

#### Added

- Independent start time, stop time and enable controls for Monday through
  Sunday, matching the seven discrete records in command `0x810E`.
- Staged schedule editing with **Apply daily schedule**, **Discard schedule
  changes** and **Refresh schedule from charger** actions.
- Exact seven-record readback verification after every staged schedule write.
- Charger-stored once-off charging settings for delay, maximum duration and
  energy target, plus an explicit start action using captured command `0x8007`.
- Manual charger-clock synchronization using the OCPP Set Tool protocol. The
  action is intentionally blocked while the charger is actively outputting.
- **Vehicle plugged in** binary sensor for reminder automations.
- Persisted **Reconnects today**, **Last reconnect** and **Integration health**
  diagnostics.
- A startup grace period for Home Assistant's connectable Bluetooth path.
- A **Schedule changes pending** diagnostic exposing the staged records.

#### Changed

- Renamed the measured Current sensor to **Charge current**. The writable
  control remains **Current limit** and retains its existing entity identity.
- Reconnect count now rolls over by local calendar day instead of increasing
  forever, and survives Home Assistant restarts during that day.
- Existing common schedule start/stop controls are retained for compatibility;
  using them deliberately writes one common window to selected days.

#### Safety and verification

- Once-off charging waits for the charger acknowledgement and reports a timeout
  or rejected result instead of assuming that the write succeeded.
- Daily schedule writes are accepted only when every enabled weekday's echoed
  start and duration exactly match the requested records.
- OCPP/network/password configuration observed in the separate OCPP Set Tool is
  not exposed by this release.

#### Field-test focus

- Confirm that this firmware persists different time windows for different
  weekdays after reconnecting EVSEMaster or power-cycling the charger.
- Supervise the first once-off delayed session and confirm its delay, duration
  and energy target in EVSEMaster.
- Continue monitoring daily reconnects at the development proxy's weak signal
  level; a closer proxy remains the preferred remedy for repeated dropouts.

### v0.2.11 — 2026-08-23

#### Added

- Decode manual/user charging records (`0x0009`) as well as scheduled/clock
  records (`0x000A`) and acknowledge them with `0x8009` or `0x800A`.
- Persist the most recent 100 decoded records in Home Assistant storage so the
  Last charging session survives integration and Home Assistant restarts.
- Record diagnostics now include record type, source command, raw flag bytes,
  raw mode/source values and the complete raw payload.

#### Fixed

- Match EVSEMaster current reads (`02 00 00`) and writes
  (`01 <amps> 0B`) exactly.
- Match EVSEMaster's 17-byte manual-stop payload.
- Match the captured manual-start layout by clearing its unused timestamp
  bytes.
- Render charger record timestamps using the firmware's fixed UTC+8 wall-clock
  convention, preventing Adelaide times from appearing 90 minutes late.
- Remove the incorrect interpretation of the raw record mode byte as
  configured current.

#### Test focus

- Start and stop a short manual charging session from Home Assistant. Confirm
  the requested current in EVSEMaster, then verify that HA creates a manual
  completed-session event and retains Last charging session after a restart.

### v0.2.10 — 2026-08-23

#### Added

- Decode charger command `0x000A` into a session record with charge ID, user
  ID, termination reason, start/end timestamps, duration, meter readings,
  configured current and session energy.
- A **Charging session history** event entity. Home Assistant records one
  `completed` event per unique stored charging session, with all decoded fields
  as event attributes.
- A **Last charging session** sensor with the newest record as attributes.
- Recognition of the observed `0x0009` charge-completion notification.

#### Fixed

- Acknowledge every charging record with the captured `0x800A` response. This
  stops repeated delivery of the same record and lets the charger advance
  through any stored history backlog.
- Map raw protocol state 14 plus output state 2 to **Stopped by EV**. The
  Charging switch remains on while the vehicle has paused an active session.

Existing entity identities are retained. The event timestamp is when Home
Assistant receives the record; charger start/end times are event attributes.

### v0.2.9 — 2026-08-23

#### Added

- Diagnostic sensors for the raw plug, output and protocol-state values.
- A `source_packet` attribute on each raw-state sensor, identifying the most
  recent Bluetooth packet that supplied the value.

#### Changed

- Renamed the displayed **Start current limit** control to **Current limit**.
  Its unique ID and entity identity remain unchanged.

This release is deliberately limited to state-mapping diagnostics and the
current-control label. It does not infer or rename “Stop by EV” yet; the raw
values will establish whether that condition has its own protocol code.

### v0.2.8 — 2026-08-23

#### Fixed

- Serialised Bluetooth notifications through a single receive-order queue.
- Published decoded AC and charging status before sending the corresponding
  acknowledgement, preventing a slow BLE write from withholding entity updates.
- Added a finite timeout to every BLE write.
- A parser failure, write timeout or queue overflow now stops the protocol
  worker and causes a clean reconnect instead of allowing packet timestamps to
  advance while packet-type and status entities remain stale.
- Reset the packet reassembly buffer when reconnecting.

#### Retained

- The v0.2.7 operational watchdog, recovery logic and command counters.

This release addressed a concurrency risk discovered while investigating an
incident where traffic timestamps continued updating but decoded packet and
status entities did not. It does not claim that the recorded login beacon was
the cause; that beacon was simply the last packet successfully published.

### v0.2.7 — 2026-08-23

#### Added

- A separate **Last operational packet received** diagnostic.
- Command counters, consecutive-login count and reauthentication count as
  attributes of **Last packet type**.
- Session-health monitoring that distinguishes BLE traffic from authenticated
  heartbeat and status traffic.

#### Changed

- Repeated login beacons after 45 seconds without operational traffic trigger
  one guarded reauthentication and initial synchronisation.
- A missing login response or prolonged absence of operational traffic causes
  a clean reconnect.

This release improved recovery and observability. v0.2.8 subsequently hardened
the underlying notification-processing path.

### v0.2.6 — 2026-08-23

#### Added

- **Last connection error**, separate from **Last disconnect reason**.

#### Changed

- Wait for Home Assistant's Bluetooth-adapter layer during startup.
- Changed the integration dependency from `bluetooth` to
  `bluetooth_adapters`.
- Labelled plug-state value `3` as **Negotiating**.

#### Fixed

- Startup failures such as “No connectable Bluetooth path” no longer appear as
  disconnects from an established session.

### v0.2.5 — 2026-08-23

#### Added

- Persistent **Last unknown packet** diagnostic.
- Unknown command, receive time, payload length and direction attributes.

Raw packet bodies and credentials are deliberately not exposed.

### v0.2.4 — 2026-08-23

#### Added

- **Last packet type** diagnostic with decoded command name, hexadecimal
  command, payload length and direction.

### v0.2.3 — 2026-08-23

#### Fixed

- Acknowledge AC-status pushes with `0x8004` and charging-status pushes with
  `0x8005`, matching the behaviour captured from EVSEMaster.
- Preserve the most recent disconnect reason after an automatic reconnection.

### v0.2.2 — 2026-08-23

#### Fixed

- Made login and initial synchronisation idempotent.
- Ignore duplicate login beacons after authentication so they do not repeatedly
  trigger current and schedule queries.

### v0.2.1 — 2026-08-22

#### Added

- Passive diagnostics for Bluetooth connectivity, last packet time, connection
  uptime, reconnect count, disconnect reason and last schedule verification.
- Debug logging of command numbers and payload lengths without logging the PIN
  or raw packet body.

This release intentionally did not alter connection, retry, polling, schedule
or control behaviour.

### v0.2.0 — 2026-08-22

#### Added

- Read and write support for the charger-stored repeated schedule.
- Master schedule switch, weekday switches and common start/stop controls.
- Readback confirmation after schedule writes.
- Protocol tests for the decoded seven-day schedule format.

#### Validated

- A Home Assistant schedule of 00:09 to 05:59 was subsequently displayed
  correctly by EVSEMaster.

### v0.1.3 — 2026-08-22

#### Changed

- Replaced direct `BleakClient.connect()` use with Home Assistant's recommended
  retry connector for reliable connection establishment and Bluetooth-proxy
  connection-slot coordination.

### v0.1.2 — 2026-08-22

#### Fixed

- Corrected Home Assistant metadata types for session-energy and diagnostic
  sensors.
- Used Home Assistant's `EntityCategory` enum for diagnostic entities.

### v0.1.1 — 2026-08-22

#### Fixed

- Corrected the session-energy state class to a value valid for an energy
  sensor.

### v0.1.0 — 2026-08-22

#### Added

- Initial native Home Assistant Bluetooth integration.
- Bluetooth discovery and manual configuration flow.
- EVSEMaster PIN authentication.
- Charging start/stop switch and 6–32 A current control.
- Voltage, current, power, total energy, session energy, session duration,
  maximum current, temperature, plug state, output state and protocol status.
- ESPHome Bluetooth-proxy support through Home Assistant's Bluetooth layer.
- Initial protocol parser tests.

## Known limitations

- Only the Ocular LTE Plus / EVSE BS20 with firmware `405.3251.0Q03196` has
  been exercised during development.
- BESEN-branded, three-phase and other EVSEMaster-compatible models have not yet
  been tested and may use different payloads or state mappings.
- The charger may allow only one BLE client, so EVSEMaster should be fully
  closed while Home Assistant is connected.
- BLE stability is sensitive to proxy placement and radio conditions.
- Long-term multi-device and multi-firmware testing is still in progress.

## Attribution

The integration is licensed under GPL-3.0. Protocol framing and original
behaviour were ported from `spudstuff/HA-ESP32-Ocular-EVSE`, also GPL-3.0.
