"""Device registration and BLE diagnostics regressions with HA/BLE stubs."""
import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import test_startup_energy as harness

CLIENT, SENSOR, PROTOCOL, SETUP = harness.load_integration(include_setup=True)


class DeviceLinkTests(unittest.IsolatedAsyncioTestCase):
    async def test_setup_registers_parent_before_related_entities(self):
        await self.check_setup(existing=False)

    async def test_setup_reuses_existing_parent_and_preserves_related_ids(self):
        await self.check_setup(existing=True)

    async def check_setup(self, existing):
        hass = Mock(data={})
        entry = SimpleNamespace(entry_id="test-entry", options={}, data={
            "address": "00:00:00:00:00:00", "pin": "000000"})
        client = CLIENT.OcularEvseClient(hass, entry.data["address"], "000000", "Test")
        client.load_charging_records = AsyncMock()
        client.start = AsyncMock()
        devices = {}
        if existing:
            devices[("test-entry", frozenset({("ocular_evse", client.address)}))] = SimpleNamespace(id="existing-main")
            for group in ("repeated", "once_off", "diagnostics"):
                devices[("test-entry", frozenset({("ocular_evse", client.address + ":" + group)}))] = SimpleNamespace(
                    id="existing-" + group, name_by_user="Preserved label")
        registry = Mock()

        def register(**info):
            self.assertNotIn("via_device", info)
            key = (info["config_entry_id"], frozenset(info["identifiers"]))
            if key not in devices:
                devices[key] = SimpleNamespace(id="new-main" if not devices else "new-child-" + str(len(devices)))
            return devices[key]

        registry.async_get_or_create.side_effect = register
        parent_id = "existing-main" if existing else "new-main"
        links = []

        async def forward(_entry, platforms):
            registry.async_get_or_create.assert_called_once()
            self.assertIs(_entry.runtime_data, client)
            self.assertEqual(client.main_device_id, parent_id)
            # Child entities can arrive before any main entity platform.
            for group in ("repeated", "once_off", "diagnostics"):
                entity = SENSOR.OcularEntity(client, "test_" + group, group)
                info = entity.device_info
                self.assertNotIn("via_device", info)
                self.assertEqual(info["via_device_id"], parent_id)
                self.assertEqual(info["identifiers"], {("ocular_evse", client.address + ":" + group)})
                self.assertEqual(entity._attr_unique_id, client.address + "_test_" + group)
                child = registry.async_get_or_create(config_entry_id=entry.entry_id, **info)
                if existing:
                    self.assertEqual(child.id, "existing-" + group)
                    self.assertEqual(child.name_by_user, "Preserved label")
                links.append(info["via_device_id"])
            main = SENSOR.OcularEntity(client, "power").device_info
            self.assertEqual(main["identifiers"], {("ocular_evse", client.address)})
            self.assertNotIn("via_device_id", main)

        hass.config_entries.async_forward_entry_setups = AsyncMock(side_effect=forward)
        with patch.object(SETUP, "OcularEvseClient", return_value=client), \
             patch.object(SETUP.dr, "async_get", return_value=registry):
            self.assertTrue(await SETUP.async_setup_entry(hass, entry))
        self.assertEqual(links, [parent_id] * 3)
        self.assertEqual(len(devices), 4)
        args = registry.async_get_or_create.call_args_list[0].kwargs
        self.assertEqual(args["config_entry_id"], "test-entry")
        self.assertEqual(args["connections"], {("bluetooth", client.address)})
        for key in ("manufacturer", "model", "name", "identifiers", "connections"):
            self.assertEqual(args[key], SENSOR.OcularEntity(client, "power").device_info[key])
        client.start.assert_awaited_once()


class WriteDiagnosticsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = CLIENT.OcularEvseClient(Mock(), "00:00:00:00:00:00", "000000", "Test")
        self.ble = Mock(is_connected=True, write_gatt_char=AsyncMock())
        self.client._client = self.ble
        self.client._serial = b"TESTSER1"

    async def hang(self, *_args, **_kwargs):
        await asyncio.Event().wait()

    async def test_primary_timeout_has_command_mode_and_chained_cause(self):
        self.ble.write_gatt_char.side_effect = self.hang
        with patch.object(CLIENT, "BLE_WRITE_TIMEOUT_SECONDS", 0.01):
            with self.assertRaises(TimeoutError) as caught:
                await self.client._send(0x8005, b"\x01")
        message = str(caught.exception)
        self.assertIn("0x8005", message)
        self.assertIn("response=True", message)
        self.assertIn("0.01", message)
        self.assertIsInstance(caught.exception.__cause__, TimeoutError)
        self.assertNotIn("000000", message)
        self.assertNotIn("TESTSER1", message)
        self.assertEqual(self.ble.write_gatt_char.await_count, 1)
        self.assertFalse(self.client._write_lock.locked())

    async def test_fallback_timeout_reports_mode_with_one_shared_timeout(self):
        calls = 0
        async def write(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise CLIENT.BleakError("write response unsupported")
            await self.hang()
        self.ble.write_gatt_char.side_effect = write
        original_timeout = asyncio.timeout
        with patch.object(CLIENT, "BLE_WRITE_TIMEOUT_SECONDS", 0.01), \
             patch.object(CLIENT.asyncio, "timeout", wraps=original_timeout) as timeout:
            with self.assertRaises(TimeoutError) as caught:
                await self.client._send(0x8005)
        self.assertIn("0x8005", str(caught.exception))
        self.assertIn("response=False", str(caught.exception))
        timeout.assert_called_once_with(0.01)
        self.assertEqual(self.ble.write_gatt_char.await_count, 2)
        self.assertFalse(self.client._write_lock.locked())

    async def test_success_and_bleak_fallback_keep_exact_payload(self):
        expected = PROTOCOL.build_packet(b"TESTSER1", "000000", 0x8005, b"\x01")
        await self.client._send(0x8005, b"\x01")
        self.ble.write_gatt_char.assert_awaited_once_with(
            CLIENT.TX_CHARACTERISTIC_UUID, expected, response=True)
        self.ble.write_gatt_char.reset_mock()
        self.ble.write_gatt_char.side_effect = [CLIENT.BleakError("unsupported"), None]
        await self.client._send(0x8005, b"\x01")
        self.assertEqual([call.kwargs["response"] for call in self.ble.write_gatt_char.await_args_list], [True, False])
        for call in self.ble.write_gatt_char.await_args_list:
            self.assertEqual(call.args, (CLIENT.TX_CHARACTERISTIC_UUID, expected))

    async def test_cancellation_releases_lock_without_retry(self):
        entered = asyncio.Event()
        async def write(*args, **kwargs):
            entered.set()
            await self.hang()
        self.ble.write_gatt_char.side_effect = write
        task = asyncio.create_task(self.client._send(0x8005))
        await asyncio.wait_for(entered.wait(), 1)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertFalse(self.client._write_lock.locked())
        self.assertEqual(self.ble.write_gatt_char.await_count, 1)

    async def test_writes_remain_serialised(self):
        first_entered, release_first = asyncio.Event(), asyncio.Event()
        calls = 0
        async def write(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                first_entered.set()
                await release_first.wait()
        self.ble.write_gatt_char.side_effect = write
        first = asyncio.create_task(self.client._send(0x8005))
        second = None
        try:
            await asyncio.wait_for(first_entered.wait(), 1)
            second = asyncio.create_task(self.client._send(0x8003))
            await asyncio.sleep(0)
            self.assertEqual(calls, 1)
            release_first.set()
            await asyncio.wait_for(asyncio.gather(first, second), 1)
            self.assertEqual(calls, 2)
        finally:
            release_first.set()
            for task in (first, second):
                if task and not task.done():task.cancel()
            await asyncio.gather(*(t for t in (first, second) if t), return_exceptions=True)

    async def test_packet_worker_retains_timeout_context_and_signals_recovery(self):
        self.client.state.authenticated = True
        self.ble.write_gatt_char.side_effect = self.hang
        packet = PROTOCOL.build_packet(b"TESTSER1", "000000", PROTOCOL.CMD_HEARTBEAT)
        self.client._packet_queue.put_nowait(packet)
        with patch.object(CLIENT, "BLE_WRITE_TIMEOUT_SECONDS", 0.01):
            await asyncio.wait_for(self.client._packet_worker(), 1)
        self.assertTrue(self.client._protocol_failed.is_set())
        self.assertIsInstance(self.client._protocol_error, TimeoutError)
        self.assertIn("0x8003", str(self.client._protocol_error))
        await asyncio.wait_for(self.client._packet_queue.join(), 1)

    async def test_connection_failure_retains_bare_exception_type(self):
        error = TimeoutError()
        def create_task(coro, _name):
            coro.close()
            self.client._protocol_error = error
            self.client._protocol_failed.set()
            return asyncio.create_task(asyncio.sleep(0))
        self.client.hass.async_create_background_task.side_effect = create_task
        self.client._request_clock_sync = Mock()
        self.ble.start_notify = AsyncMock()
        try:
            with patch.object(CLIENT, "establish_connection", AsyncMock(return_value=self.ble)):
                with self.assertRaises(CLIENT.BleakError) as caught:
                    await self.client._connect_and_watch()
            self.assertIn("Protocol worker failed: TimeoutError", str(caught.exception))
            self.assertIs(caught.exception.__cause__, error)
        finally:
            if self.client._packet_worker_task:
                await self.client._packet_worker_task
