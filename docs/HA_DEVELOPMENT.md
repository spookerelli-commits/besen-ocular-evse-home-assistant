# Home Assistant development audit

Reviewed for v0.4.0 against the [Integration Quality Scale rule list](https://contributors.home-assistant.io/core/quality-scale/rules/),
[custom integration packaging guide](https://contributors.home-assistant.io/marketplace/guides/integrations/),
and [Bluetooth guidance](https://contributors.home-assistant.io/core/integrations/bluetooth/).
Ocular EVSE is a custom integration. These rules guide the review and no Core
tier or official approval is claimed.

| Area | Current implementation and evidence | Remaining work |
| --- | --- | --- |
| Setup and identity | UI configuration, Bluetooth discovery, validated manual addresses, duplicate protection and typed entry runtime data. Stable entity and device identifiers are retained on update. | The setup form validates input format. It does not connect and verify the PIN before saving. Authentication and connection are established by the client in the background. Full HA config-flow testing, reauth and reconfiguration remain open. |
| Bluetooth and availability | HA-managed adapters, a fresh BLE client per connection, notifications, cached reads and explicit platform parallel limits. The client serializes BLE writes across platforms. Entities subscribe during setup and unsubscribe at removal. Availability changes log once after the first usable connection. | Run a real HA install, reload and proxy drop/recovery test. Connection diagnostics intentionally stay available during outages. |
| Device and entity model | Separate registry devices for charger controls, repeated settings, once-off settings and diagnostics. Existing entities use device-aware names and English translations. Numeric telemetry uses appropriate units and device classes. | A later pass can identify noisy diagnostics suitable for disabled-by-default on new installs. Review firmware and model metadata across more devices. Static and conditional icon translations are not audited as complete. |
| Actions and exceptions | Standard HA entity actions, staged weekly edits, a confirmed once-off start and translated errors for the start-current guard. Stop/start cooldown and command serialization remain in the BLE client. | Not every control exception is translated. Manual start and stop still issue a request without waiting for charger acceptance. End-to-end response tests and broader error translation remain open. |
| Diagnostics and repair | Download diagnostics uses an explicit allowlist of cached state. Protocol debug logs omit decoded charging-record contents. Availability, startup and compatibility tests use local HA/BLE stubs. | No automatic Repairs or PIN reauth flow. Test the diagnostics download and debug controls on installed HA. |
| Dependencies and typing | No extra integration requirement is installed. It uses HA's Bluetooth adapter stack and bundled BLE libraries. The client is async and purely local. | Measure per-module coverage before claiming a coverage threshold. Full strict typing and HA runtime integration tests remain open. A web session is irrelevant to Bluetooth transport. |
| Packaging and user documentation | Manifest, installer metadata, integration-local brand artwork, complete English translation files, prerequisites, setup fields, removal, data update behaviour, diagnosis and dashboard instructions. | Verify artwork display and the custom repository install/update path on HA. Adding a charger always creates its own entry; removed or replaced chargers are managed by the user. |
| Repository validation | Unit tests run with package metadata checks. GitHub workflows include Hassfest and HACS checks on push and pull request. | The new GitHub workflows require a remote CI run to establish their result. Package checks and stubbed tests cannot establish real charger operation. |

Before releasing a change that affects controls, validate it on a configured
charger. Check identity preservation after an update, availability after a
proxy dropout, fresh current readback, explicit rejection versus an accepted
write, and actual current and power after start/stop or schedule changes.
Run the local suite with `python -B -m unittest discover -s tests -v`.
