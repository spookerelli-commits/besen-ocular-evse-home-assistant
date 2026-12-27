"""Asynchronous BLE client for an Ocular/EVSEMaster BS20."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import logging
import time

from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_change, async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .weekly import WeeklyPlan
from .clock import CLOCK_DRIFT_THRESHOLD_SECONDS, charging_record_clock_difference
from .const import (
    BLE_WRITE_TIMEOUT_SECONDS, BLUETOOTH_PATH_RETRY_SECONDS,
    BLUETOOTH_PATH_STARTUP_GRACE_SECONDS, CONTROL_COOLDOWN_SECONDS,
    CLOCK_SYNC_RETRY_SECONDS,
    HEARTBEAT_TIMEOUT_SECONDS,
    DOMAIN, MAX_CURRENT, MIN_CURRENT,
    LOGIN_RESPONSE_TIMEOUT_SECONDS, OPERATIONAL_STALE_SECONDS,
    OPERATIONAL_TIMEOUT_SECONDS, PACKET_QUEUE_MAXSIZE,
    RX_CHARACTERISTIC_UUID, TX_CHARACTERISTIC_UUID,
)
from .daily import roll_daily_counter
from .protocol import (
    CMD_AC_STATUS, CMD_AC_STATUS_ACK, CMD_AC_STATUS_ALTERNATE,
    CMD_CHARGE_START, CMD_CHARGE_START_RESPONSE,
    CMD_CHARGE_STATUS, CMD_CHARGE_STATUS_ALTERNATE, CMD_CHARGE_STOP,
    CMD_CHARGE_STATUS_ACK, CMD_CHARGE_STOP_RESPONSE, CMD_HEARTBEAT,
    CMD_HEARTBEAT_RESPONSE, CMD_MODE, CMD_MODE_RESPONSE, MODE_QUERY, MODE_WRITES,
    CMD_MANUAL_CHARGING_RECORD, CMD_MANUAL_CHARGING_RECORD_ACK,
    CMD_SCHEDULED_CHARGING_RECORD, CMD_SCHEDULED_CHARGING_RECORD_ACK,
    CMD_LOGIN_BEACON, CMD_LOGIN_CONFIRM, CMD_LOGIN_REQUEST, CMD_LOGIN_RESPONSE,
    CMD_OUTPUT_CURRENT_RESPONSE, CMD_PASSWORD_ERROR, CMD_REQUEST_CHARGE_STATUS,
    CMD_REPEATED_SCHEDULE_RESPONSE, CMD_SET_GET_OUTPUT_CURRENT,
    CMD_SET_GET_REPEATED_SCHEDULE, PacketBuffer, build_packet, charge_start_payload,
    charge_stop_payload, charging_record_ack_payload, command_name,
    is_known_command, output_current_payload,
    packet_parts, parse_ac_status,
    parse_charge_status, parse_charging_record, parse_repeated_schedule,
    repeated_schedule_payload, repeated_schedule_records_payload,
    CMD_SET_TIME, CMD_SET_TIME_RESPONSE, set_time_payload,
    CMD_START_POLICY, CMD_POLICY_RESPONSE, POLICY_QUERY, START_POLICIES,
)
from .records import ordered_records, record_identity
from .session import SessionHealth

_LOGGER = logging.getLogger(__name__)
MODE_REPLY_SECONDS = 10

_SCHEDULE_DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def _format_schedule_record(
    day: int, record: tuple[bool, int, int],
) -> str:
    """Format one charger schedule record."""
    enabled, start, duration = record
    stop = (start + duration) % (24 * 60)
    return (
        f"{_SCHEDULE_DAY_NAMES[day]}="
        f"{start // 60:02d}:{start % 60:02d}-"
        f"{stop // 60:02d}:{stop % 60:02d}"
        f"({'on' if enabled else 'off'})"
    )


def _format_schedule_records(
    records: tuple[tuple[bool, int, int], ...],
) -> str:
    """Format all seven charger schedule records for concise diagnostics."""
    return ", ".join(
        _format_schedule_record(day, record)
        for day, record in enumerate(records)
    )


@dataclass
class ChargerState:
    connected: bool = False
    authenticated: bool = False
    charger_mode: str | None = None
    mode_received_at: datetime | None = None
    start_policy: str | None = None
    policy_received_at: datetime | None = None
    offline_ac: dict[str, object] | None = None
    offline_schedule: dict[str, str] | None = None
    rssi: int | None = None
    rssi_sampled_at: datetime | None = None
    last_ac_status_received: datetime | None = None
    last_charge_status_received: datetime | None = None
    status: str = "Unavailable"
    plug_state: str = "Unknown"
    output_state: str = "Unknown"
    protocol_state: str = "Unknown"
    raw_plug_state: int | None = None
    raw_output_state: int | None = None
    raw_protocol_state: int | None = None
    raw_plug_state_source: str = "None"
    raw_output_state_source: str = "None"
    raw_protocol_state_source: str = "None"
    power: int = 0
    total_energy: float | None = None
    session_energy: float | None = None
    session_duration: int = 0
    session_max_current: int = 0
    configured_current: int | None = None
    last_current_readback: datetime | None = None
    current_readback_pending: bool = False
    schedule_available: bool = False
    schedule_enabled_days: tuple[bool, ...] = (False,) * 7
    schedule_start_minute: int = 0
    schedule_duration_minutes: int = 359
    schedule_start_minutes: tuple[int, ...] = (0,) * 7
    schedule_duration_minutes_by_day: tuple[int, ...] = (359,) * 7
    schedule_draft_enabled_days: tuple[bool, ...] = (False,) * 7
    schedule_draft_start_minutes: tuple[int, ...] = (0,) * 7
    schedule_draft_duration_minutes: tuple[int, ...] = (359,) * 7
    schedule_draft_dirty: bool = False
    once_delay_minutes: int = 0
    once_duration_minutes: int = 0
    once_energy_kwh: float = 0.0
    l1_voltage: float = 0.0
    l1_current: float = 0.0
    temperature: float | None = None
    emergency_state: int = 0
    error_bitfield: int = 0
    errors: str = "None"
    charge_id: str = ""
    active_charge_id: str | None = None
    last_command_result: str = "No command sent"
    connected_since: datetime | None = None
    last_packet_received: datetime | None = None
    last_operational_packet_received: datetime | None = None
    last_packet_type: str = "None"
    last_packet_command: int | None = None
    last_packet_payload_length: int = 0
    total_packet_count: int = 0
    operational_packet_count: int = 0
    login_beacon_count: int = 0
    consecutive_login_beacon_count: int = 0
    reauthentication_count: int = 0
    packet_command_counts: dict[str, int] = field(default_factory=dict)
    last_unknown_packet: str = "None"
    last_unknown_packet_command: int | None = None
    last_unknown_packet_payload_length: int = 0
    last_unknown_packet_received: datetime | None = None
    reconnect_count: int = 0
    reconnect_count_date: str = ""
    last_reconnect: datetime | None = None
    last_disconnect_reason: str = "None"
    last_connection_error: str = "None"
    last_connection_error_time: datetime | None = None
    schedule_last_received: datetime | None = None
    schedule_last_verified: datetime | None = None
    charger_clock_difference: int | None = None
    clock_difference_basis: str = "Not yet observed"
    last_clock_check: datetime | None = None
    last_clock_sync: datetime | None = None
    last_clock_sync_source: str | None = None
    clock_sync_status: str = "Not yet synchronized"
    clock_sync_reason: str = "None"
    last_charging_record: str = "None"
    last_charging_record_data: dict[str, object] = field(default_factory=dict)
    integration_health: str = "Starting"
    extra: dict[str, object] = field(default_factory=dict)


class OcularEvseClient:
    """Maintain one authenticated BLE session."""

    def __init__(self, hass: HomeAssistant, address: str, pin: str, user_id: str) -> None:
        self.hass = hass
        self.address = address
        self.weekly = WeeklyPlan(self)
        self.companion = False
        self._next_mode_query = 0.0
        self._next_policy_query = self._next_ac_query = 0.0
        self._poll_pending: dict[int, float] = {}
        self._poll_received = asyncio.Event()
        self._mode_busy = False
        self._mode_armed = False
        self._mode_session = None
        self._mode_waiting: str | None = None
        self._mode_future: asyncio.Future | None = None
        self.main_device_id: str | None = None
        self.pin = pin
        self.user_id = user_id
        self.state = ChargerState()
        self._client: BleakClientWithServiceCache | None = None
        self._serial: bytes | None = None
        self._buffer = PacketBuffer()
        self._listeners: set[Callable[[], None]] = set()
        self._charging_record_listeners: set[Callable[[dict[str, object]], None]] = set()
        self._seen_charging_records: set[str] = set()
        self._charging_records: list[dict[str, object]] = []
        storage_key = f"ocular_evse.{address.replace(':', '').lower()}_charging_records"
        self._record_store: Store[dict[str, object]] = Store(hass, 1, storage_key)
        diagnostics_key = f"ocular_evse.{address.replace(':', '').lower()}_diagnostics"
        self._diagnostics_store: Store[dict[str, object]] = Store(
            hass, 1, diagnostics_key
        )
        self._runner: asyncio.Task[None] | None = None
        self._packet_worker_task: asyncio.Task[None] | None = None
        self._packet_queue: asyncio.Queue[bytes] = asyncio.Queue(
            maxsize=PACKET_QUEUE_MAXSIZE
        )
        self._protocol_failed = asyncio.Event()
        self._protocol_error: Exception | None = None
        self._stop = asyncio.Event()
        self._write_lock = asyncio.Lock()
        self._schedule_lock = asyncio.Lock()
        self._schedule_response = asyncio.Event()
        self._schedule_refresh_response = asyncio.Event()
        self._schedule_expected: tuple[tuple[bool, int, int], ...] | None = None
        self._start_response = asyncio.Event()
        self._start_response_result: tuple[int, int, int] | None = None
        self._time_response = asyncio.Event()
        self._time_response_success: bool | None = None
        self._offline_clock_pending = False
        self._offline_schedule_payload: bytes | None = None
        self._offline_clock_payload: bytes | None = None
        self._clock_sync_lock = asyncio.Lock()
        self._clock_sync_task: asyncio.Task[None] | None = None
        self._clock_sync_pending = False
        self._clock_sync_pending_reason = "None"
        self._clock_sync_retry_after = 0.0
        self._last_local_utc_offset: int | None = None
        self._fresh_output_state = False
        self._session_health = SessionHealth(
            packet_timeout=HEARTBEAT_TIMEOUT_SECONDS,
            operational_stale=OPERATIONAL_STALE_SECONDS,
            operational_timeout=OPERATIONAL_TIMEOUT_SECONDS,
            login_timeout=LOGIN_RESPONSE_TIMEOUT_SECONDS,
        )
        self._last_control: float | None = None
        self._has_connected = False
        self._was_available = False
        self._outage_logged = False
        self._session_sync_done = False
        self._startup_grace_complete = False
        self._remove_midnight_listener: Callable[[], None] | None = None
        self._remove_clock_listener: Callable[[], None] | None = None

    def add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.add(listener)
        return lambda: self._listeners.discard(listener)

    def add_charging_record_listener(
        self, listener: Callable[[dict[str, object]], None]
    ) -> Callable[[], None]:
        self._charging_record_listeners.add(listener)
        return lambda: self._charging_record_listeners.discard(listener)

    @property
    def charging_records(self) -> tuple[dict[str, object], ...]:
        return tuple(self._charging_records)

    async def load_charging_records(self) -> None:
        """Restore the last record and deduplication keys without replaying events."""
        stored = await self._record_store.async_load() or {}
        records = stored.get("records", [])
        if not isinstance(records, list):
            records = []
        self._charging_records = ordered_records(records)
        self._seen_charging_records.update(record_identity(record) for record in self._charging_records)
        if self._charging_records:
            record = self._charging_records[-1]
            self.state.last_charging_record = str(
                record.get("charge_id") or "Unknown session"
            )
            self.state.last_charging_record_data = record
        diagnostics = await self._diagnostics_store.async_load() or {}
        today = dt_util.now().date().isoformat()
        if diagnostics.get("date") == today:
            self.state.reconnect_count = int(diagnostics.get("count", 0))
        self.state.reconnect_count_date = today
        last_reconnect = diagnostics.get("last_reconnect")
        if isinstance(last_reconnect, str):
            with suppress(ValueError):
                self.state.last_reconnect = datetime.fromisoformat(last_reconnect)
        last_clock_sync = diagnostics.get("last_clock_sync")
        if isinstance(last_clock_sync, str):
            with suppress(ValueError):
                self.state.last_clock_sync = datetime.fromisoformat(last_clock_sync)
                self.state.last_clock_sync_source = diagnostics.get("last_clock_sync_source")
                self.state.clock_sync_status = "Restored last acknowledgement"

    def _save_diagnostics(self) -> None:
        self._diagnostics_store.async_delay_save(
            lambda: {
                "date": self.state.reconnect_count_date,
                "count": self.state.reconnect_count,
                "last_reconnect": (
                    self.state.last_reconnect.isoformat()
                    if self.state.last_reconnect else None
                ),
                "last_clock_sync_source": self.state.last_clock_sync_source,
                "last_clock_sync": (
                    self.state.last_clock_sync.isoformat()
                    if self.state.last_clock_sync else None
                ),
            },
            1,
        )

    def _roll_daily_reconnect_count(self) -> bool:
        """Roll the reconnect counter to the current local calendar day."""
        today = dt_util.now().date().isoformat()
        date, count, changed = roll_daily_counter(
            self.state.reconnect_count_date,
            self.state.reconnect_count,
            today,
        )
        if changed:
            self.state.reconnect_count_date = date
            self.state.reconnect_count = count
            self._save_diagnostics()
            return True
        return False

    @callback
    def _handle_local_midnight(self, _now: datetime) -> None:
        """Publish the daily reconnect reset even on a continuously healthy link."""
        if self._roll_daily_reconnect_count():
            self._notify()

    @callback
    def _handle_clock_maintenance(self, now: datetime) -> None:
        """Detect local UTC-offset changes and provide a daily fallback sync."""
        offset = now.utcoffset()
        offset_seconds = int(offset.total_seconds()) if offset else 0
        if (
            self._last_local_utc_offset is not None
            and offset_seconds != self._last_local_utc_offset
        ):
            self._request_clock_sync("Home Assistant UTC offset changed")
        self._last_local_utc_offset = offset_seconds
        last_sync = self.state.last_clock_sync
        if (
            last_sync is None
            or dt_util.as_local(last_sync).date() != now.date()
        ):
            self._request_clock_sync("Daily clock maintenance")
        self._schedule_clock_sync_attempt()

    def _publish_charging_record(self, record: dict[str, object]) -> bool:
        dedupe_key = record_identity(record)
        if dedupe_key in self._seen_charging_records:
            return False
        self._seen_charging_records.add(dedupe_key)
        self._charging_records = ordered_records([*self._charging_records, record])
        newest = self._charging_records[-1]
        self.state.last_charging_record = str(newest.get("charge_id") or "Unknown session")
        self.state.last_charging_record_data = newest
        self._record_store.async_delay_save(
            lambda: {"records": self._charging_records}, 1
        )
        for listener in tuple(self._charging_record_listeners):
            listener(record)
        return True

    def _notify(self) -> None:
        available = self.state.connected and self.state.authenticated
        if not self._stop.is_set() and available != self._was_available:
            if not available:
                _LOGGER.info("Ocular charger connection became unavailable")
                self._outage_logged = True
            elif self._outage_logged:
                _LOGGER.info("Ocular charger connection recovered")
                self._outage_logged = False
        self._was_available = available
        if self.state.raw_protocol_state == 14 and self.state.raw_output_state == 2:
            self.state.status = "Stopped by EV"
        elif self.state.output_state == "Charging":
            self.state.status = "Charging"
        else:
            self.state.status = self.state.protocol_state
        for listener in tuple(self._listeners):
            listener()

    async def start(self) -> None:
        local_now = dt_util.now()
        offset = local_now.utcoffset()
        self._last_local_utc_offset = int(offset.total_seconds()) if offset else 0
        if self._remove_midnight_listener is None:
            self._remove_midnight_listener = async_track_time_change(
                self.hass,
                self._handle_local_midnight,
                hour=0,
                minute=0,
                second=0,
            )
        if not self.companion and self._remove_clock_listener is None:
            self._remove_clock_listener = async_track_time_change(
                self.hass,
                self._handle_clock_maintenance,
                minute=5,
                second=0,
            )
        if self.companion and self.weekly.remove_timer is None:
            await self.weekly.load()

            async def check_week(_now):
                await self.weekly.tick(dt_util.now())

            remove_timer = async_track_time_interval(
                self.hass, check_week, timedelta(seconds=10)
            )
            grid = self.weekly.options.get("solar_grid")
            if grid:
                async def grid_changed(_event):
                    if self.weekly.solar.enabled:
                        await check_week(None)

                remove_grid = async_track_state_change_event(self.hass, [grid], grid_changed)

                def unsubscribe():
                    remove_grid()
                    remove_timer()

                self.weekly.remove_timer = unsubscribe
            else:
                self.weekly.remove_timer = remove_timer
        if self._runner is None:
            self._runner = self.hass.async_create_background_task(self._run(), "ocular_evse_ble")

    async def stop(self) -> None:
        if self.weekly.remove_timer:
            self.weekly.remove_timer()
            self.weekly.remove_timer = None
        self._invalidate_mode()
        if self._remove_clock_listener is not None:
            self._remove_clock_listener()
            self._remove_clock_listener = None
        if self._remove_midnight_listener is not None:
            self._remove_midnight_listener()
            self._remove_midnight_listener = None
        self._stop.set()
        if self._clock_sync_task is not None:
            self._clock_sync_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._clock_sync_task
            self._clock_sync_task = None
        if self._runner:
            self._runner.cancel()
            with suppress(asyncio.CancelledError):
                await self._runner
            self._runner = None
        await self._disconnect()

    async def _run(self) -> None:
        while not self._stop.is_set():
            self._roll_daily_reconnect_count()
            disconnect_reason = "Bluetooth connection closed"
            connection_established = False
            try:
                await self._connect_and_watch()
                connection_established = self.state.connected
            except asyncio.CancelledError:
                raise
            except Exception as err:  # connection errors vary by proxy backend
                disconnect_reason = f"{type(err).__name__}: {err}"
                connection_established = self.state.connected
                _LOGGER.debug("Ocular EVSE connection ended: %s", disconnect_reason)
            self.state.connected = self.state.authenticated = False
            self.state.connected_since = None
            if connection_established:
                self.state.last_disconnect_reason = disconnect_reason
                self.state.integration_health = "Reconnecting"
            else:
                self.state.last_connection_error = disconnect_reason
                self.state.last_connection_error_time = datetime.now(timezone.utc)
                self.state.integration_health = "Waiting for Bluetooth path"
            self.state.status = "Unavailable"
            self._notify()
            await self._disconnect()
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=15)
            except TimeoutError:
                pass

    async def _connect_and_watch(self) -> None:
        grace_deadline = time.monotonic() + (
            BLUETOOTH_PATH_STARTUP_GRACE_SECONDS
            if not self._startup_grace_complete else 0
        )
        ble_device = bluetooth.async_ble_device_from_address(
            self.hass, self.address, connectable=True
        )
        while ble_device is None and time.monotonic() < grace_deadline:
            self.state.integration_health = "Waiting for Bluetooth path"
            self._notify()
            try:
                await asyncio.wait_for(
                    self._stop.wait(), timeout=BLUETOOTH_PATH_RETRY_SECONDS
                )
                return
            except TimeoutError:
                pass
            ble_device = bluetooth.async_ble_device_from_address(
                self.hass, self.address, connectable=True
            )
        self._startup_grace_complete = True
        if ble_device is None:
            raise BleakError("No connectable Bluetooth path to charger")
        info = bluetooth.async_last_service_info(self.hass, self.address, connectable=True)
        self.state.rssi = info.rssi if info else None
        self.state.rssi_sampled_at = datetime.now(timezone.utc) if info else None
        _LOGGER.debug("Connecting to Ocular EVSE via Bluetooth; RSSI=%s dBm", self.state.rssi)
        disconnected = asyncio.Event()
        self._protocol_failed.clear()
        self._protocol_error = None
        self._buffer = PacketBuffer()
        while not self._packet_queue.empty():
            self._packet_queue.get_nowait()
            self._packet_queue.task_done()
        self._session_sync_done = False
        self._fresh_output_state = False
        self.state.authenticated = False
        self._client = await establish_connection(
            BleakClientWithServiceCache,
            ble_device,
            "BESEN / Ocular EVSE",
            disconnected_callback=lambda _c: self.hass.loop.call_soon_threadsafe(disconnected.set),
            max_attempts=3,
        )
        await self._client.start_notify(RX_CHARACTERISTIC_UUID, self._notification)
        self._packet_worker_task = self.hass.async_create_background_task(
            self._packet_worker(), "ocular_evse_packet_worker"
        )
        if self._has_connected:
            self._roll_daily_reconnect_count()
            self.state.reconnect_count += 1
            self.state.last_reconnect = datetime.now(timezone.utc)
            self._save_diagnostics()
        self._has_connected = True
        self.state.connected = True
        self.state.connected_since = datetime.now(timezone.utc)
        self.state.integration_health = "Connected; authenticating"
        self._session_health.connection_started(time.monotonic())
        self._clock_sync_retry_after = 0.0
        self._request_clock_sync("Bluetooth connection established")
        _LOGGER.debug("Bluetooth connection established; notifications enabled")
        self._notify()
        while self._client.is_connected and not disconnected.is_set() and not self._stop.is_set():
            if self._protocol_failed.is_set():
                error = self._protocol_error
                detail = (
                    f"{type(error).__name__}: {error}"
                    if error is not None else "unknown error"
                )
                raise BleakError(f"Protocol worker failed: {detail}") from error
            if reason := self._session_health.failure_reason(
                time.monotonic(), self.state.authenticated
            ):
                raise BleakError(reason)
            if self.companion:
                await self._poll_companion()
            try:
                await asyncio.wait_for(disconnected.wait(), timeout=5)
            except TimeoutError:
                continue

    def _notification(self, _characteristic: object, data: bytearray) -> None:
        for packet in self._buffer.feed(bytes(data)):
            try:
                self._packet_queue.put_nowait(packet)
            except asyncio.QueueFull:
                self._protocol_error = BleakError("EVSE packet queue overflow")
                self._protocol_failed.set()

    async def _packet_worker(self) -> None:
        """Process complete packets strictly in their received order."""
        while True:
            packet = await self._packet_queue.get()
            try:
                await self._process_packet(packet)
            except asyncio.CancelledError:
                raise
            except Exception as err:
                self._protocol_error = err
                self._protocol_failed.set()
                _LOGGER.debug(
                    "Ocular EVSE protocol worker stopped: %s: %s",
                    type(err).__name__, err,
                )
                return
            finally:
                self._packet_queue.task_done()

    async def _process_packet(self, packet: bytes) -> None:
        serial, command, data = packet_parts(packet)
        self._serial = serial
        now_monotonic = time.monotonic()
        now_utc = datetime.now(timezone.utc)
        self._session_health.packet_received(now_monotonic)
        if self._poll_pending.pop(command, None) is not None:
            self._poll_received.set()
        self.state.last_packet_received = now_utc
        self.state.last_packet_type = f"{command_name(command)} (0x{command:04X})"
        self.state.last_packet_command = command
        self.state.last_packet_payload_length = len(data)
        self.state.total_packet_count += 1
        command_key = f"0x{command:04X}"
        self.state.packet_command_counts[command_key] = (
            self.state.packet_command_counts.get(command_key, 0) + 1
        )
        if command == CMD_LOGIN_BEACON:
            self.state.login_beacon_count += 1
            self.state.consecutive_login_beacon_count += 1
        else:
            self.state.consecutive_login_beacon_count = 0
        if not is_known_command(command):
            self.state.last_unknown_packet = f"Unknown command (0x{command:04X})"
            self.state.last_unknown_packet_command = command
            self.state.last_unknown_packet_payload_length = len(data)
            self.state.last_unknown_packet_received = self.state.last_packet_received
        _LOGGER.debug("RX command=0x%04X payload_length=%d", command, len(data))
        live_operational = command in {
            CMD_HEARTBEAT, CMD_AC_STATUS, CMD_AC_STATUS_ALTERNATE,
            CMD_CHARGE_STATUS, CMD_CHARGE_STATUS_ALTERNATE,
        }
        authentication_evidence = live_operational or command in {
            CMD_CHARGE_START_RESPONSE, CMD_CHARGE_STOP_RESPONSE, CMD_OUTPUT_CURRENT_RESPONSE,
            CMD_REPEATED_SCHEDULE_RESPONSE, CMD_SET_TIME_RESPONSE,
        }
        recovering_login = live_operational and self._session_health.login_requested is not None
        if live_operational:
            self.state.operational_packet_count += 1
            self._session_health.operational_received(now_monotonic)
            self.state.last_operational_packet_received = now_utc
        if authentication_evidence and not self.state.authenticated:
            self.state.authenticated = True
            self.state.integration_health = "Healthy"
            _LOGGER.debug("Ocular EVSE session authenticated from operational traffic")
            await self._initial_sync()
        elif recovering_login:
            self._session_sync_done = False
            _LOGGER.debug("Ocular EVSE operational traffic resumed during reauthentication")
            await self._initial_sync()
        if command == CMD_LOGIN_BEACON:
            # Ignore isolated duplicate beacons while operational traffic is
            # healthy. If beacons continue after operational traffic stops,
            # request one guarded reauthentication instead of remaining stuck
            # or restarting the sync cycle on every beacon.
            if self._session_health.should_request_login(
                now_monotonic, self.state.authenticated
            ):
                recovering = self.state.authenticated
                self._session_health.mark_login_requested(
                    now_monotonic, recovering=recovering
                )
                if recovering:
                    self._invalidate_mode()
                    self.state.reauthentication_count += 1
                    self._session_sync_done = False
                    self.state.last_command_result = (
                        "Operational traffic stale; requested EVSE reauthentication"
                    )
                    _LOGGER.debug(
                        "Login beacons continued after operational traffic stopped; "
                        "requesting guarded reauthentication"
                    )
                await self._send(CMD_LOGIN_REQUEST)
        elif command == CMD_LOGIN_RESPONSE:
            if (
                not self.state.authenticated
                or self._session_health.login_requested is not None
            ):
                await self._send(CMD_LOGIN_CONFIRM, b"\x01")
                self._session_health.login_succeeded(now_monotonic)
                self.state.authenticated = True
                self.state.integration_health = "Healthy"
                _LOGGER.debug("Ocular EVSE login accepted")
                await self._initial_sync()
        elif command == CMD_HEARTBEAT:
            await self._send(CMD_HEARTBEAT_RESPONSE, b"\x01")
        elif command in (CMD_AC_STATUS, CMD_AC_STATUS_ALTERNATE):
            ac = parse_ac_status(data)
            if self.offline_confirmed():
                self.state.offline_ac = {**ac, "received_at": now_utc}
                if command == CMD_AC_STATUS_ALTERNATE:
                    self._mode_reply("ac", self.state.offline_ac)
            for key, value in ac.items():
                if hasattr(self.state, key):
                    setattr(self.state, key, value)
                else:
                    self.state.extra[key] = value
            source = f"{command_name(command)} (0x{command:04X})"
            self.state.raw_plug_state_source = source
            self.state.raw_output_state_source = source
            self.state.raw_protocol_state_source = source
            if self.state.raw_protocol_state != 14:
                self.state.active_charge_id = None
            self.state.last_ac_status_received = now_utc
            self._fresh_output_state = True
            # Publish decoded measurements before a potentially slow BLE ACK.
            self._notify()
            if command == CMD_AC_STATUS:
                await self._send(CMD_AC_STATUS_ACK, b"\x00")
            self._schedule_clock_sync_attempt()
            return
        elif command in (CMD_CHARGE_STATUS, CMD_CHARGE_STATUS_ALTERNATE):
            for key, value in parse_charge_status(data).items():
                setattr(self.state, key, value)
            self.state.active_charge_id = (
                self.state.charge_id.strip("\x00 ") or None
                if self.state.raw_protocol_state == 14 else None
            )
            self.state.last_charge_status_received = now_utc
            self.state.raw_protocol_state_source = (
                f"{command_name(command)} (0x{command:04X})"
            )
            # Publish session values before a potentially slow BLE ACK.
            self._notify()
            if command == CMD_CHARGE_STATUS:
                await self._send(CMD_CHARGE_STATUS_ACK, b"\x00")
            return
        elif command == CMD_POLICY_RESPONSE and self.companion and self.state.authenticated:
            if len(data) == 4 and data[0] == 2:
                self.state.start_policy = START_POLICIES.get(data[1])
                self.state.policy_received_at = now_utc
        elif command == CMD_MODE_RESPONSE and self.companion and self.state.authenticated:
            # A write ACK or malformed response is never a mode reading.
            mode = {b"\xaa": "online", b"\x55": "offline"}.get(bytes(data))
            if mode:
                if mode != self.state.charger_mode or (mode == "offline" and not self.offline_confirmed()):
                    self._clear_companion_samples()
                self.state.charger_mode = mode
                self.state.mode_received_at = now_utc
                if mode != "offline":
                    self.state.offline_schedule = None
                self._mode_reply("mode", mode)
            elif len(data) == 1:
                self._mode_reply("ack", data == b"\x01")
        elif command == CMD_OUTPUT_CURRENT_RESPONSE and len(data) >= 2:
            # Preserve low charger-reported limits so they cannot leave a stale
            # higher limit in state or pass the start guard.
            if data[1] <= MAX_CURRENT:
                self.state.configured_current = data[1]
                self.state.last_current_readback = now_utc
                # A query reply (2) can arrive while a set request is pending.
                if data[0] in (0, 1):
                    self.state.current_readback_pending = False
            self.state.last_command_result = f"Current response: action={data[0]}, current={data[1]} A"
        elif command == CMD_REPEATED_SCHEDULE_RESPONSE:
            try:
                schedule = parse_repeated_schedule(data)
            except ValueError as err:
                # A bad optional schedule must not tear down an otherwise live
                # telemetry session. Keep confirmed state and pending edits;
                # do not acknowledge a write or complete a refresh with bad data.
                self.state.last_command_result = f"Ignored invalid repeated schedule response: {err}"
                _LOGGER.warning("Ignored invalid repeated schedule response: %s", err)
                self._notify()
                return
            if self.companion:
                kind = "schedule" if schedule["action"] == 2 else "schedule_write"
                if self.offline_confirmed():
                    self._mode_reply(kind, schedule["records"])
                return
            enabled_days = schedule["enabled_days"]
            self.state.schedule_enabled_days = enabled_days
            records = schedule["records"]
            starts = list(self.state.schedule_start_minutes)
            durations = list(self.state.schedule_duration_minutes_by_day)
            for day, record in enumerate(records):
                if record["enabled"] or not self.state.schedule_available:
                    candidate_start = int(record["start_minute"])
                    if 0 <= candidate_start < 24 * 60:
                        starts[day] = candidate_start
                    candidate_duration = int(record["duration_minutes"])
                    if 1 <= candidate_duration <= 24 * 60:
                        durations[day] = candidate_duration
            self.state.schedule_start_minutes = tuple(starts)
            self.state.schedule_duration_minutes_by_day = tuple(durations)
            # A disabled charger response clears its time fields. Preserve the
            # last desired times in memory so the schedule can be re-enabled.
            if any(enabled_days) or not self.state.schedule_available:
                start = int(schedule["start_minute"])
                if 0 <= start < 24 * 60:
                    self.state.schedule_start_minute = start
                duration = schedule["duration_minutes"]
                if 1 <= duration <= 24 * 60:
                    self.state.schedule_duration_minutes = duration
            self.state.schedule_available = True
            if not self.state.schedule_draft_dirty:
                self._reset_schedule_draft()
            self.state.schedule_last_received = now_utc
            self.state.last_command_result = "Repeated schedule received from charger"
            self._schedule_refresh_response.set()
            actual = tuple(
                (
                    bool(record["enabled"]),
                    int(record["start_minute"]),
                    int(record["duration_minutes"]),
                )
                for record in records
            )
            _LOGGER.debug(
                "Repeated schedule received: %s",
                _format_schedule_records(actual),
            )
            expected = self._schedule_expected
            if expected is not None:
                confirmed = all(
                    actual_day[0] == expected_day[0]
                    and (
                        not expected_day[0]
                        or actual_day[1:] == expected_day[1:]
                    )
                    for actual_day, expected_day in zip(actual, expected, strict=True)
                )
                if confirmed:
                    self.state.schedule_last_verified = now_utc
                    self.state.last_command_result = "Repeated schedule write verified by charger"
                    _LOGGER.debug("Repeated schedule confirmed: all 7 records matched")
                    self.state.schedule_draft_dirty = False
                    self._reset_schedule_draft()
                    self._schedule_response.set()
                else:
                    self.state.last_command_result = "Repeated schedule response did not match request"
                    mismatches = []
                    for day, (expected_day, actual_day) in enumerate(
                        zip(expected, actual, strict=True)
                    ):
                        if expected_day[0] != actual_day[0] or (
                            expected_day[0] and expected_day[1:] != actual_day[1:]
                        ):
                            mismatches.append(
                                f"requested {_format_schedule_record(day, expected_day)}; "
                                f"received {_format_schedule_record(day, actual_day)}"
                            )
                    _LOGGER.debug(
                        "Repeated schedule mismatch: %s", "; ".join(mismatches),
                    )
        elif command in (CMD_MANUAL_CHARGING_RECORD, CMD_SCHEDULED_CHARGING_RECORD):
            record = parse_charging_record(data, command)
            clock_difference = charging_record_clock_difference(
                record.get("end_time") if isinstance(record.get("end_time"), str) else None,
                dt_util.now(),
            )
            if clock_difference is not None:
                record["clock_difference_seconds"] = clock_difference
            is_new_record = self._publish_charging_record(record)
            if is_new_record and clock_difference is not None:
                self.state.charger_clock_difference = clock_difference
                self.state.clock_difference_basis = "Charging record end time versus HA receipt time"
                self.state.last_clock_check = now_utc
                if abs(clock_difference) > CLOCK_DRIFT_THRESHOLD_SECONDS:
                    self._request_clock_sync(
                        "Charging record clock difference exceeded two minutes"
                    )
                else:
                    self.state.clock_sync_status = "Charging record clock is within tolerance"
            self.state.last_command_result = (
                f"Charging record received: {record['charge_id']}"
            )
            _LOGGER.debug("Charging record received: command=0x%04X", command)
            self._notify()
            ack_command = (
                CMD_MANUAL_CHARGING_RECORD_ACK
                if command == CMD_MANUAL_CHARGING_RECORD
                else CMD_SCHEDULED_CHARGING_RECORD_ACK
            )
            await self._send(ack_command, charging_record_ack_payload(data))
            self._schedule_clock_sync_attempt()
            return
        elif command == CMD_CHARGE_START_RESPONSE and len(data) >= 5:
            self._start_response_result = (data[2], data[3], data[4])
            self.state.last_command_result = f"Start response: result={data[2]}, error={data[3]}, current={data[4]} A"
            self._start_response.set()
        elif command == CMD_CHARGE_STOP_RESPONSE and len(data) >= 3:
            if self.companion:
                self._mode_reply("stop", True)
            self.state.last_command_result = f"Stop response: result={data[1]}, error={data[2]}"
        elif command == CMD_PASSWORD_ERROR:
            self._invalidate_mode()
            self.state.authenticated = False
            self.state.last_command_result = "Charger rejected the configured Bluetooth PIN"
        elif command == CMD_SET_TIME_RESPONSE:
            self._time_response_success = data[:1] == b"\x01"
            self.state.last_command_result = (
                "Charger clock synchronized"
                if self._time_response_success
                else "Charger rejected clock synchronization"
            )
            if self.companion:
                self._mode_reply("clock", data == b"\x01")
            self._time_response.set()
        self._notify()

    def _mode_reply(self, kind: str, value: object) -> None:
        if (self._mode_armed and self._mode_waiting == kind
                and self._mode_future and not self._mode_future.done()):
            self._mode_future.set_result(value)

    def _clear_companion_samples(self) -> None:
        if self.companion:
            self.state.schedule_available = False
            self.state.offline_schedule = None
            self.weekly.pending = bool(self.weekly.week)
            self.weekly.offline_status = "Waiting for unplugged idle charger"
        if self._offline_clock_pending:
            self.state.clock_sync_status = "Offline sync cancelled"
            self._offline_clock_pending = False
        self.state.offline_ac = None
        self.state.start_policy = self.state.policy_received_at = None
        self._next_policy_query = self._next_ac_query = 0.0

    def _invalidate_mode(self) -> None:
        self._poll_pending.clear()
        self._poll_received.set()
        self._clear_companion_samples()
        self.state.charger_mode = self.state.mode_received_at = None
        self.state.offline_schedule = None
        self._mode_session = None
        if self._mode_future and not self._mode_future.done():
            self._mode_future.set_result(None)

    async def _mode_exchange(self, kind: str, command: int, payload: bytes):
        """Wait outside the receive worker. Only accept the expected reply type."""
        # Periodic and manual reads share response IDs. Drain any previous
        # poll before arming a manual exchange without blocking packet handling.
        while self._poll_pending:
            remaining = max(self._poll_pending.values()) - time.monotonic()
            if remaining <= 0:
                self._poll_pending.clear()
                raise BleakError("Previous Bluetooth read timed out. Check the charger")
            self._poll_received.clear()
            try:
                await asyncio.wait_for(self._poll_received.wait(), remaining)
            except TimeoutError as err:
                self._poll_pending.clear()
                raise BleakError("Previous Bluetooth read timed out. Check the charger") from err
        self._mode_waiting = kind
        self._mode_future = asyncio.get_running_loop().create_future()
        try:
            await self._send(command, payload, manual=True)
            reply = await asyncio.wait_for(self._mode_future, timeout=MODE_REPLY_SECONDS)
            if reply is None or self._mode_session is not self._client:
                raise BleakError(f"Lost Bluetooth session during {kind}")
            return reply
        except TimeoutError as err:
            raise BleakError(f"No confirmation during {kind}. Check the charger before retrying") from err
        finally:
            self._mode_armed = False
            self._mode_waiting = self._mode_future = None

    def offline_confirmed(self) -> bool:
        state = self.state
        return bool(
            self.companion and state.connected and state.authenticated
            and state.charger_mode == "offline" and state.mode_received_at
            and 0 <= (datetime.now(timezone.utc) - state.mode_received_at).total_seconds() < 90
        )

    def offline_sample(self) -> dict[str, object] | None:
        """Only AC frames received during this confirmed Offline period count."""
        sample = self.state.offline_ac
        if self.offline_confirmed() and sample:
            age = (datetime.now(timezone.utc) - sample["received_at"]).total_seconds()
            if 0 <= age < 45:
                return sample
        return None

    def offline_charging(self) -> bool:
        sample = self.offline_sample()
        return bool(sample and sample["raw_output_state"] == 1)

    def offline_idle(self) -> bool:
        """One watt was reported at rest. Still require zero current on every phase."""
        sample = self.offline_sample()
        return bool(
            sample and sample["raw_output_state"] == 2 and 0 <= sample["power"] <= 1
            and sample["l1_current"] == 0 and sample.get("l2_current", 0) == 0
            and sample.get("l3_current", 0) == 0
        )

    async def sync_offline_clock(self, *, automatic: bool = False) -> None:
        """Recheck mode and AC before a single local wall-clock write."""
        if self._mode_busy or not self.offline_idle():
            raise BleakError("Clock sync requires fresh Offline idle readings")
        self._mode_busy = True
        self._mode_session = self._client
        self._offline_clock_pending = False
        self.state.clock_sync_status = "Checking Offline mode and idle output"
        try:
            if await self._mode_exchange("mode", CMD_MODE, MODE_QUERY) != "offline":
                raise BleakError("Clock sync blocked because the charger is Online")
            await self._mode_exchange("ac", CMD_REQUEST_CHARGE_STATUS, b"")
            if not self.offline_idle():
                if automatic and self.offline_confirmed():
                    self._offline_clock_pending = True
                    self.state.clock_sync_status = "Deferred until idle"
                    return
                raise BleakError("Idle output no longer confirmed")
            self._offline_clock_payload = set_time_payload(dt_util.now())
            if not await self._mode_exchange("clock", CMD_SET_TIME, self._offline_clock_payload):
                raise BleakError("Charger rejected clock synchronization")
            if not self.offline_confirmed():
                raise BleakError("Lost Offline mode during clock synchronization")
            self.state.last_clock_sync = datetime.now(timezone.utc)
            self.state.last_clock_sync_source = "Offline transition" if automatic else "Manual Offline"
            self.state.clock_sync_status = "Acknowledged, display time unverified"
            self._save_diagnostics()
        except (BleakError, TimeoutError):
            self.state.clock_sync_status = "Offline sync unconfirmed"
            raise
        finally:
            self._offline_clock_payload = None
            self._mode_session = None
            self._mode_busy = False
            self._notify()

    async def _poll_companion(self) -> None:
        if self._mode_busy or not self.state.authenticated:
            return
        now = time.monotonic()
        if self._offline_clock_pending and self.offline_idle():
            try:
                await self.sync_offline_clock(automatic=True)
            except (BleakError, TimeoutError) as err:
                _LOGGER.warning("Offline clock synchronization failed: %s", err)
        elif self.weekly.pending and not self.weekly.busy and self._schedule_safe():
            self.weekly.pending = False
            self.weekly.offline_status = "Checking stored week"
            try:
                await self.edit_offline_schedule(apply=True)
                self.weekly.offline_status = "Bluetooth verified"
            except (BleakError, TimeoutError, ValueError) as err:
                self.weekly.offline_status = "Sync failed. Check charger and apply again"
                _LOGGER.warning("Weekly schedule not verified (%s)", type(err).__name__)
            finally:
                self.weekly.pending = False
                self._notify()
        elif now >= self._next_mode_query:
            await self._query_mode()
        elif now >= self._next_policy_query and self.state.charger_mode:
            self._next_policy_query = now + 60
            await self._send(CMD_START_POLICY, POLICY_QUERY)
        elif self.offline_confirmed() and now >= self._next_ac_query:
            self._next_ac_query = now + 15
            await self._send(CMD_REQUEST_CHARGE_STATUS)

    async def stop_offline(self) -> None:
        """One explicit stop. Never retry a write or infer success from an ACK."""
        if self._mode_busy or not self.offline_charging():
            raise BleakError("Fresh Offline charging status required and no pending operation")
        self._mode_busy = True
        self._mode_session = self._client
        try:
            if await self._mode_exchange("mode", CMD_MODE, MODE_QUERY) != "offline":
                raise BleakError("Charger no longer reports Offline")
            await self._mode_exchange("ac", CMD_REQUEST_CHARGE_STATUS, b"")
            if not self.offline_charging():
                raise BleakError("Charging no longer confirmed")
            await self._mode_exchange("stop", CMD_CHARGE_STOP, charge_stop_payload(self.user_id))
            for attempt in range(3):
                if attempt:
                    await asyncio.sleep(2)
                await self._mode_exchange("ac", CMD_REQUEST_CHARGE_STATUS, b"")
                if self.offline_idle():
                    return
            raise BleakError("Stop unconfirmed. Check the vehicle and charger")
        finally:
            self._mode_session = None
            self._mode_busy = False
            self._notify()

    async def set_companion_mode(self, target: str) -> None:
        """Explicit supervised request only. Never change mode on loss of OCPP."""
        if target not in ("online", "offline") or not self.companion:
            raise BleakError("Invalid companion mode request")
        if self._mode_busy or self.weekly.busy or self.weekly.data.get("run"):
            raise BleakError("Wait for the current operation or scheduled session to finish")
        if not self.state.authenticated or not self.state.connected or not self._client:
            raise BleakError("Charger is not authenticated")
        self._mode_busy = True
        self._mode_session = self._client
        self.state.offline_schedule = None
        self.state.schedule_available = False
        try:
            self._notify()
            current = await self._mode_exchange("mode", CMD_MODE, MODE_QUERY)
            if current != target:
                self.state.charger_mode = self.state.mode_received_at = None
                self._clear_companion_samples()
                self._notify()
                acknowledged = await self._mode_exchange("ack", CMD_MODE, MODE_WRITES[target])
                actual = await self._mode_exchange("mode", CMD_MODE, MODE_QUERY)
                if not acknowledged:
                    raise BleakError(
                        f"Mode change not acknowledged. Charger now reports {actual}. "
                        "Check the charger and unplug the vehicle before retrying"
                    )
                if actual != target:
                    raise BleakError(f"Charger reported {actual} after requesting {target}")
            if target == "offline":
                if current != target:
                    self._offline_clock_pending = True
                    self.state.clock_sync_status = "Waiting for Offline idle reading"
                records = await self._mode_exchange(
                    "schedule", CMD_SET_GET_REPEATED_SCHEDULE, repeated_schedule_payload()
                )
                if self.state.charger_mode != "offline":
                    raise BleakError("Charger mode changed during schedule readback")
                self._accept_offline_records(records)
        finally:
            self._mode_session = None
            self._mode_busy = False
            self._next_mode_query = time.monotonic() + 60
            self._notify()

    @staticmethod
    def _offline_records(records):
        # Disabled records can contain sentinel times. Use editable defaults.
        return tuple(
            (True, r["start_minute"], r["duration_minutes"]) if r["enabled"]
            else (False, 0, 359) for r in records
        )

    def _accept_offline_records(self, records):
        if not self.offline_confirmed():
            raise BleakError("Lost Offline mode during schedule readback")
        state = self.state
        values = self._offline_records(records)
        state.schedule_enabled_days = tuple(r[0] for r in values)
        state.schedule_start_minutes = tuple(r[1] for r in values)
        state.schedule_duration_minutes_by_day = tuple(r[2] for r in values)
        state.offline_schedule = {}
        for day, (enabled, start, duration) in zip(_SCHEDULE_DAY_NAMES, values, strict=True):
            end = (start + duration) % 1440
            state.offline_schedule[day] = (
                f"{start // 60:02}:{start % 60:02}-{end // 60:02}:{end % 60:02}"
                if enabled else "disabled"
            )
        state.schedule_available = True
        state.schedule_last_received = datetime.now(timezone.utc)
        if not self.weekly.week and not state.schedule_draft_dirty:
            self._reset_schedule_draft()

    def _schedule_safe(self):
        return (
            self.companion and self.offline_idle() and not self._offline_clock_pending
            and self.state.offline_ac["raw_plug_state"] == 1
            and self.state.offline_ac["raw_protocol_state"] == 12
            and not self.state.offline_ac["error_bitfield"]
        )

    def can_apply_offline_schedule(self):
        return bool(self.weekly.week and self._schedule_safe() and not self._mode_busy)

    async def edit_offline_schedule(self, *, apply=False):
        """Reconcile only the committed plan. Never send an in-progress draft."""
        if not self.companion or self._mode_busy or not self.offline_confirmed():
            raise BleakError("Wait for confirmed Offline mode")
        if apply and not self.can_apply_offline_schedule():
            raise BleakError("A saved week and unplugged idle charger are required")
        state = self.state
        draft = self.weekly.week
        self._mode_busy = True
        self._mode_session = self._client
        state.schedule_available = False
        state.offline_schedule = None
        try:
            self._notify()
            if await self._mode_exchange("mode", CMD_MODE, MODE_QUERY) != "offline":
                raise BleakError("Schedule access blocked while Online")
            command = CMD_SET_GET_REPEATED_SCHEDULE
            query = repeated_schedule_payload()
            records = await self._mode_exchange("schedule", command, query)
            if not apply:
                self._accept_offline_records(records)
                return
            payload = repeated_schedule_records_payload(draft)
            expected = self._offline_records(parse_repeated_schedule(payload)["records"])
            if self._offline_records(records) == expected:
                self._accept_offline_records(records)
                state.schedule_last_verified = state.schedule_last_received
                return
            await self._mode_exchange("ac", CMD_REQUEST_CHARGE_STATUS, b"")
            if not self._schedule_safe():
                raise BleakError("Offline idle and disconnected vehicle required")
            self._offline_schedule_payload = payload
            echo = await self._mode_exchange("schedule_write", command, payload)
            actual = await self._mode_exchange("schedule", command, query)
            if self._offline_records(echo) != expected or self._offline_records(actual) != expected:
                raise BleakError("Schedule not verified. Read again and check the charger")
            self._accept_offline_records(actual)
            state.schedule_last_verified = state.schedule_last_received
        finally:
            self._offline_schedule_payload = None
            self._mode_session = None
            self._mode_busy = False
            self._notify()

    async def _query_mode(self) -> None:
        if self._mode_busy:
            return
        self._next_mode_query = time.monotonic() + 60
        await self._send(CMD_MODE, MODE_QUERY)

    async def _initial_sync(self) -> None:
        """Request initial state exactly once per BLE connection."""
        if self._session_sync_done:
            return
        self._session_sync_done = True
        try:
            if self.companion:
                await self._query_mode()
                return
            await self._send(CMD_SET_GET_OUTPUT_CURRENT, output_current_payload())
            await self._send(CMD_REQUEST_CHARGE_STATUS)
            await self._send(CMD_SET_GET_REPEATED_SCHEDULE, repeated_schedule_payload())
            self._schedule_clock_sync_attempt()
        except Exception:
            self._session_sync_done = False
            raise

    async def _send(self, command: int, data: bytes = b"", *, manual: bool = False) -> None:
        # Enforce the profile at the single transport boundary, even for
        # callers outside the entity platforms. Mode shares a read/write ID.
        if manual:
            if not self.companion or not self._mode_busy or not (
                (self._mode_waiting == "mode" and command == CMD_MODE and data == MODE_QUERY)
                or (self._mode_waiting == "ack" and command == CMD_MODE and data in MODE_WRITES.values())
                or (self._mode_waiting == "ac" and command == CMD_REQUEST_CHARGE_STATUS and not data)
                or (self._mode_waiting == "clock" and command == CMD_SET_TIME
                    and self._offline_clock_payload is not None and data == self._offline_clock_payload)
                or (self._mode_waiting == "stop" and command == CMD_CHARGE_STOP
                    and data == charge_stop_payload(self.user_id))
                or (self._mode_waiting == "schedule_write" and command == CMD_SET_GET_REPEATED_SCHEDULE
                    and self._offline_schedule_payload is not None and data == self._offline_schedule_payload)
                or (self._mode_waiting == "schedule" and command == CMD_SET_GET_REPEATED_SCHEDULE
                    and data == repeated_schedule_payload())
            ):
                raise BleakError("Manual command blocked")
        elif self.companion and (command, data) not in (
            (CMD_START_POLICY, POLICY_QUERY), (CMD_REQUEST_CHARGE_STATUS, b""),
            (CMD_LOGIN_REQUEST, b""), (CMD_LOGIN_CONFIRM, b"\x01"),
            (CMD_HEARTBEAT_RESPONSE, b"\x01"), (CMD_AC_STATUS_ACK, b"\x00"),
            (CMD_CHARGE_STATUS_ACK, b"\x00"), (CMD_MODE, MODE_QUERY),
        ) and not (
            command in (CMD_MANUAL_CHARGING_RECORD_ACK, CMD_SCHEDULED_CHARGING_RECORD_ACK)
            and len(data) == 18 and data[-1] == 1
        ):
            raise BleakError("Command blocked in OCPP companion mode")
        if self._client is None or not self._client.is_connected or self._serial is None:
            raise BleakError("Charger is not connected")
        packet = build_packet(self._serial, self.pin, command, data)
        async with self._write_lock:
            if manual and (
                self._mode_session is None or self._mode_session is not self._client
                or not self.state.authenticated or not self.state.connected
                or self._stop.is_set() or self._protocol_failed.is_set()
            ):
                raise BleakError("Bluetooth session changed before manual request")
            if self.companion and not manual and command in (CMD_MODE, CMD_REQUEST_CHARGE_STATUS):
                if self._mode_busy or (command == CMD_REQUEST_CHARGE_STATUS and not self.offline_confirmed()):
                    return
                self._poll_pending[command & 0x7FFF] = time.monotonic() + MODE_REPLY_SECONDS
            if manual and command == CMD_REQUEST_CHARGE_STATUS and not self.offline_confirmed():
                raise BleakError("Lost Offline mode during status request")
            if manual and command == CMD_SET_GET_REPEATED_SCHEDULE:
                if not self.offline_confirmed():
                    raise BleakError("Lost Offline mode before schedule exchange")
                if self._mode_waiting == "schedule_write" and not self._schedule_safe():
                    raise BleakError("Unplug the vehicle and check Offline idle status")
            if self.companion and command == CMD_SET_TIME:
                if not manual or not self.offline_idle():
                    raise BleakError("Offline idle state changed before clock write")
            if self.companion and command == CMD_CHARGE_STOP:
                if not manual or not self.offline_charging():
                    raise BleakError("Offline charging no longer confirmed")
                self._check_control()
            if manual:
                # Ignore unrelated replies while queued behind a protocol ACK.
                self._mode_armed = True
            _LOGGER.debug("TX command=0x%04X payload_length=%d", command, len(data))
            response = True
            try:
                # One shared budget covers the original write and existing fallback.
                async with asyncio.timeout(BLE_WRITE_TIMEOUT_SECONDS):
                    try:
                        await self._client.write_gatt_char(
                            TX_CHARACTERISTIC_UUID, packet, response=True
                        )
                    except BleakError:
                        if manual:
                            # A failed transport acknowledgement may follow a successful write.
                            raise
                        response = False
                        await self._client.write_gatt_char(
                            TX_CHARACTERISTIC_UUID, packet, response=False
                        )
            except TimeoutError as err:
                # Log context only, never the authenticated packet/PIN or address.
                raise TimeoutError(
                    f"BLE write timed out (limit={BLE_WRITE_TIMEOUT_SECONDS:g}s): "
                    f"command=0x{command:04X}, response={response}"
                ) from err
            _LOGGER.debug("TX completed command=0x%04X response=%s", command, response)

    def _check_control(self) -> None:
        if not self.state.authenticated:
            raise BleakError("Charger is not authenticated")
        now = time.monotonic()
        if self._last_control is not None:
            remaining = CONTROL_COOLDOWN_SECONDS - (now - self._last_control)
            if remaining > 0:
                raise BleakError(f"Control cooldown active for {remaining:.0f} seconds")
        self._last_control = now

    def _current_for_start(self) -> int:
        current = self.state.configured_current
        if current is None or self.state.current_readback_pending:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="current_readback_pending"
            )
        if current < MIN_CURRENT:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="current_too_low_to_start",
                translation_placeholders={"minimum": str(MIN_CURRENT)},
            )
        return current

    async def set_charging(self, enabled: bool) -> None:
        current = self._current_for_start() if enabled else None
        self._check_control()
        if current is not None:
            await self._send(CMD_CHARGE_START, charge_start_payload(self.user_id, current, datetime.now().astimezone()))
            self.state.last_command_result = f"Sent start request at {current} A"
        else:
            await self._send(CMD_CHARGE_STOP, charge_stop_payload(self.user_id))
            self.state.last_command_result = "Sent stop request"
        self._notify()

    async def start_once_off_charging(self) -> None:
        """Start an immediate or delayed charger-stored once-off session."""
        current = self._current_for_start()
        self._check_control()
        self._start_response.clear()
        self._start_response_result = None
        await self._send(
            CMD_CHARGE_START,
            charge_start_payload(
                self.user_id,
                current,
                datetime.now().astimezone(),
                delay_minutes=self.state.once_delay_minutes,
                duration_minutes=self.state.once_duration_minutes,
                energy_kwh=self.state.once_energy_kwh,
            ),
        )
        self.state.last_command_result = (
            "Sent once-off request: "
            f"delay={self.state.once_delay_minutes} min, "
            f"duration={self.state.once_duration_minutes or 'unlimited'} min, "
            f"energy={self.state.once_energy_kwh or 'unlimited'} kWh, "
            f"current={current} A"
        )
        self._notify()
        try:
            await asyncio.wait_for(self._start_response.wait(), timeout=10)
        except TimeoutError as err:
            self.state.last_command_result = "Charger did not confirm the once-off request"
            self._notify()
            raise BleakError("Charger did not confirm the once-off request") from err
        result, error, _current = self._start_response_result or (0, -1, 0)
        if result != 1 or error != 0:
            message = (
                "Charger rejected the once-off request: "
                f"result={result}, error={error}"
            )
            self.state.last_command_result = message
            self._notify()
            raise BleakError(message)

    def set_once_off_value(self, key: str, value: float) -> None:
        if key == "once_delay_minutes":
            self.state.once_delay_minutes = round(value)
        elif key == "once_duration_minutes":
            self.state.once_duration_minutes = round(value)
        elif key == "once_energy_kwh":
            self.state.once_energy_kwh = round(value, 2)
        else:
            raise ValueError(f"Unsupported once-off setting: {key}")
        self._notify()

    async def set_current(self, amps: int) -> None:
        if not MIN_CURRENT <= amps <= MAX_CURRENT:
            raise ValueError(f"Current must be {MIN_CURRENT}–{MAX_CURRENT} A")
        self.state.current_readback_pending = True
        self.state.last_command_result = f"Requesting current limit {amps} A"
        self._notify()
        await self._send(CMD_SET_GET_OUTPUT_CURRENT, output_current_payload(amps))

    async def set_repeated_schedule(
        self,
        *,
        start_minute: int | None = None,
        duration_minutes: int | None = None,
        enabled_days: tuple[bool, ...] | None = None,
    ) -> None:
        """Write the complete schedule and wait for the charger's echo."""
        if not self.state.authenticated:
            raise BleakError("Charger is not authenticated")
        start = self.state.schedule_start_minute if start_minute is None else start_minute
        duration = self.state.schedule_duration_minutes if duration_minutes is None else duration_minutes
        days = self.state.schedule_enabled_days if enabled_days is None else enabled_days
        records = tuple(
            (days[day], start, duration) for day in range(7)
        )
        await self._write_schedule_records(records)

    async def _write_schedule_records(
        self, records: tuple[tuple[bool, int, int], ...]
    ) -> None:
        """Write all daily records and require an exact enabled-record echo."""
        async with self._schedule_lock:
            _LOGGER.debug(
                "Repeated schedule requested: %s",
                _format_schedule_records(records),
            )
            self._schedule_response.clear()
            self._schedule_expected = records
            try:
                await self._send(
                    CMD_SET_GET_REPEATED_SCHEDULE,
                    repeated_schedule_records_payload(records),
                )
                await asyncio.wait_for(self._schedule_response.wait(), timeout=10)
            except TimeoutError as err:
                self.state.last_command_result = "Charger did not confirm the repeated schedule"
                _LOGGER.debug("Repeated schedule confirmation timed out")
                self._notify()
                raise BleakError("Charger did not confirm the repeated schedule") from err
            finally:
                self._schedule_expected = None

    def _reset_schedule_draft(self) -> None:
        self.state.schedule_draft_enabled_days = self.state.schedule_enabled_days
        self.state.schedule_draft_start_minutes = self.state.schedule_start_minutes
        self.state.schedule_draft_duration_minutes = (
            self.state.schedule_duration_minutes_by_day
        )
        self.state.schedule_draft_dirty = False

    def stage_schedule_day_enabled(self, day: int, enabled: bool) -> None:
        days = list(self.state.schedule_draft_enabled_days)
        days[day] = enabled
        self.state.schedule_draft_enabled_days = tuple(days)
        self.state.schedule_draft_dirty = True
        self._notify()

    def stage_schedule_day_time(
        self, day: int, *, start_minute: int | None = None,
        stop_minute: int | None = None,
    ) -> None:
        starts = list(self.state.schedule_draft_start_minutes)
        durations = list(self.state.schedule_draft_duration_minutes)
        if start_minute is not None:
            stop = (starts[day] + durations[day]) % (24 * 60)
            starts[day] = start_minute
            durations[day] = (stop - start_minute) % (24 * 60) or 24 * 60
        if stop_minute is not None:
            durations[day] = (stop_minute - starts[day]) % (24 * 60) or 24 * 60
        self.state.schedule_draft_start_minutes = tuple(starts)
        self.state.schedule_draft_duration_minutes = tuple(durations)
        self.state.schedule_draft_dirty = True
        self._notify()

    def stage_schedule_all_days_time(
        self, *, start_minute: int | None = None,
        stop_minute: int | None = None,
    ) -> None:
        """Stage one start or stop time across every weekday record."""
        starts = list(self.state.schedule_draft_start_minutes)
        durations = list(self.state.schedule_draft_duration_minutes)
        for day in range(7):
            if start_minute is not None:
                stop = (starts[day] + durations[day]) % (24 * 60)
                starts[day] = start_minute
                durations[day] = (stop - start_minute) % (24 * 60) or 24 * 60
            if stop_minute is not None:
                durations[day] = (
                    (stop_minute - starts[day]) % (24 * 60) or 24 * 60
                )
        self.state.schedule_draft_start_minutes = tuple(starts)
        self.state.schedule_draft_duration_minutes = tuple(durations)
        self.state.schedule_draft_dirty = True
        self._notify()

    async def apply_schedule_draft(self) -> None:
        records = tuple(
            (
                self.state.schedule_draft_enabled_days[day],
                self.state.schedule_draft_start_minutes[day],
                self.state.schedule_draft_duration_minutes[day],
            )
            for day in range(7)
        )
        await self._write_schedule_records(records)

    def discard_schedule_draft(self) -> None:
        self._reset_schedule_draft()
        self.state.last_command_result = "Discarded un-applied schedule changes"
        self._notify()

    async def refresh_schedule(self) -> None:
        if not self.state.authenticated:
            raise BleakError("Charger is not authenticated")
        self.state.schedule_draft_dirty = False
        self._schedule_refresh_response.clear()
        await self._send(
            CMD_SET_GET_REPEATED_SCHEDULE, repeated_schedule_payload()
        )
        try:
            await asyncio.wait_for(self._schedule_refresh_response.wait(), timeout=10)
        except TimeoutError as err:
            raise BleakError("Charger did not return its repeated schedule") from err

    async def set_schedule_enabled(self, enabled: bool) -> None:
        days = self.state.schedule_enabled_days
        if enabled:
            days = days if any(days) else (True,) * 7
        else:
            days = (False,) * 7
        records = tuple(
            (
                days[day],
                self.state.schedule_start_minutes[day],
                self.state.schedule_duration_minutes_by_day[day],
            )
            for day in range(7)
        )
        await self._write_schedule_records(records)

    async def set_schedule_day(self, day: int, enabled: bool) -> None:
        records = tuple(
            (
                enabled if index == day else self.state.schedule_enabled_days[index],
                self.state.schedule_start_minutes[index],
                self.state.schedule_duration_minutes_by_day[index],
            )
            for index in range(7)
        )
        await self._write_schedule_records(records)

    def _request_clock_sync(self, reason: str) -> None:
        """Queue a clock sync without interrupting an active charge."""
        if self.companion:
            return
        if not self._clock_sync_pending:
            self._clock_sync_pending_reason = reason
        self._clock_sync_pending = True
        self.state.clock_sync_reason = self._clock_sync_pending_reason
        self.state.clock_sync_status = (
            "Deferred until charging stops"
            if self.state.raw_output_state == 1
            else "Pending"
        )
        self._notify()

    def _schedule_clock_sync_attempt(self) -> None:
        """Start one automatic sync task when the charger is known to be idle."""
        if (
            not self._clock_sync_pending
            or not self.state.authenticated
            or not self._fresh_output_state
            or self.state.raw_output_state != 2
            or time.monotonic() < self._clock_sync_retry_after
            or (
                self._clock_sync_task is not None
                and not self._clock_sync_task.done()
            )
        ):
            if self._clock_sync_pending and self.state.raw_output_state == 1:
                self.state.clock_sync_status = "Deferred until charging stops"
            return
        reason = self._clock_sync_pending_reason
        self._clock_sync_task = self.hass.async_create_background_task(
            self._automatic_clock_sync(reason),
            "ocular_evse_clock_sync",
        )

    async def _automatic_clock_sync(self, reason: str) -> None:
        """Run a queued clock sync and retain it for retry after transient errors."""
        try:
            await self._synchronize_time(reason)
        except asyncio.CancelledError:
            raise
        except Exception as err:
            self._clock_sync_retry_after = (
                time.monotonic() + CLOCK_SYNC_RETRY_SECONDS
            )
            self.state.clock_sync_status = f"Automatic synchronization failed: {err}"
            _LOGGER.debug("Automatic charger clock synchronization failed: %s", err)
            self._notify()

    async def synchronize_time(self) -> None:
        """Manually set the charger wall clock."""
        await self._synchronize_time("Manual synchronization")

    async def _synchronize_time(self, reason: str) -> None:
        """Set charger wall clock using the captured OCPP Set Tool command."""
        if not self.state.authenticated:
            raise BleakError("Charger is not authenticated")
        if not self._fresh_output_state or self.state.raw_output_state != 2:
            raise BleakError("Charger clock requires fresh AC status confirming idle output")
        async with self._clock_sync_lock:
            # State may have changed while waiting for another clock operation.
            if (not self.state.authenticated or not self._fresh_output_state
                    or self.state.raw_output_state != 2):
                raise BleakError("Charger clock requires fresh AC status confirming idle output")
            self._time_response.clear()
            self._time_response_success = None
            local_now = dt_util.now()
            await self._send(CMD_SET_TIME, set_time_payload(local_now))
            try:
                await asyncio.wait_for(self._time_response.wait(), timeout=10)
            except TimeoutError as err:
                self.state.last_command_result = (
                    "Charger did not confirm clock synchronization"
                )
                self._notify()
                raise BleakError(
                    "Charger did not confirm clock synchronization"
                ) from err
            if not self._time_response_success:
                self._notify()
                raise BleakError("Charger rejected clock synchronization")
            synced_at = datetime.now(timezone.utc)
            self.state.last_clock_sync = synced_at
            self.state.last_clock_sync_source = reason
            self.state.last_clock_check = synced_at
            self.state.charger_clock_difference = 0
            self.state.clock_difference_basis = "Clock-setting acknowledgement; not an independent measurement"
            self.state.clock_sync_status = "Synchronized"
            self.state.clock_sync_reason = reason
            self._clock_sync_pending = False
            self._clock_sync_pending_reason = "None"
            self._clock_sync_retry_after = 0.0
            self._save_diagnostics()
            self._notify()

    async def _disconnect(self) -> None:
        self._session_sync_done = False
        self._invalidate_mode()
        worker, self._packet_worker_task = self._packet_worker_task, None
        if worker:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker
        self.state.configured_current = None
        self.state.last_current_readback = None
        self.state.current_readback_pending = False
        self.state.active_charge_id = None
        client, self._client = self._client, None
        if client and client.is_connected:
            try:
                await client.disconnect()
            except Exception:
                pass
