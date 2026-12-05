"""Current readback regressions using real number/client/protocol paths."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import test_startup_energy as harness

CLIENT, SENSOR, PROTOCOL, NUMBER = harness.load_integration(include_number=True)


class CurrentLimitTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = CLIENT.OcularEvseClient(Mock(), "00:00:00:00:00:00", "000000", "Test")
        self.client._client = Mock(is_connected=True, write_gatt_char=AsyncMock(), disconnect=AsyncMock())
        self.client._serial = b"TESTSER1"
        self.client.state.connected = self.client.state.authenticated = True
        self.client.state.configured_current = 16
        self.client.state.raw_protocol_state = 14
        self.number = NUMBER.OcularCurrentNumber(self.client)

    def test_number_restores_six_amp_minimum_and_preserves_identity(self):
        self.assertEqual(self.number._attr_native_min_value, 6)
        self.assertEqual(self.number._attr_native_max_value, 32)
        self.assertEqual(self.number._attr_native_step, 1)
        self.assertEqual(self.number._attr_unique_id, "00:00:00:00:00:00_start_current")

    async def test_current_requests_wait_for_charger_readback_without_starting(self):
        published = []
        self.client.add_listener(lambda: published.append(self.number.native_value))
        await self.number.async_set_native_value(32)
        self.assertEqual(self.number.native_value, 16)
        self.assertEqual(published, [16])
        self.assertTrue(self.number.extra_state_attributes["readback_pending"])
        self.assertIsNone(self.number.extra_state_attributes["last_readback"])
        await self.readback(6, action=0)
        self.assertEqual(self.number.native_value, 6)
        self.assertFalse(self.number.extra_state_attributes["readback_pending"])
        self.assertIsNotNone(self.number.extra_state_attributes["last_readback"])
        await self.number.async_set_native_value(16)
        self.assertEqual(self.number.native_value, 6)
        await self.readback(16, action=1)
        self.assertEqual(published, [16, 6, 6, 16])
        calls = self.client._client.write_gatt_char.await_args_list
        self.assertEqual(len(calls), 2)
        for call, payload in zip(calls, (b"\x01\x20\x0b", b"\x01\x10\x0b")):
            self.assertTrue(PROTOCOL.validate_packet(call.args[1]))
            _, command, data = PROTOCOL.packet_parts(call.args[1])
            self.assertEqual(command, PROTOCOL.CMD_SET_GET_OUTPUT_CURRENT)
            self.assertEqual(data, payload)
            self.assertEqual(call.kwargs, {"response": True})
        # Current writes do not synthesize stop/start commands or session state.
        self.assertEqual(self.client.state.raw_protocol_state, 14)
        self.assertIsNone(self.client._last_control)

    async def readback(self, amps, *, action=2):
        await self.client._process_packet(PROTOCOL.build_packet(
            b"TESTSER1", "000000", PROTOCOL.CMD_OUTPUT_CURRENT_RESPONSE,
            bytes((action, amps))))

    async def test_low_readback_replaces_previous_value_and_blocks_start(self):
        for amps in (0, 6, 32):
            with self.subTest(amps=amps):
                await self.client._process_packet(PROTOCOL.build_packet(
                    b"TESTSER1", "000000", PROTOCOL.CMD_OUTPUT_CURRENT_RESPONSE,
                    bytes((2, amps, 0x0B))))
                self.assertEqual(self.number.native_value, amps)
                if amps < 6:
                    with self.assertRaisesRegex(CLIENT.ServiceValidationError, "too_low_to_start"):
                        await self.client.set_charging(True)
        self.client._client.write_gatt_char.assert_not_awaited()

    async def test_current_range_rejects_zero_and_values_outside_six_to_32(self):
        for amps in (6, 16, 32):
            with self.subTest(amps=amps):
                await self.client.set_current(amps)
                await self.readback(amps, action=1)
                self.assertEqual(self.number.native_value, amps)
        for amps in (-1, 0, 1, 5, 33):
            with self.subTest(amps=amps):
                self.client._client.write_gatt_char.reset_mock()
                with self.assertRaisesRegex(ValueError, "6–32"):
                    await self.number.async_set_native_value(amps)
                self.assertFalse(self.number.extra_state_attributes["readback_pending"])
                self.client._client.write_gatt_char.assert_not_awaited()
                self.assertEqual(self.number.native_value, 32)

    async def test_first_control_does_not_depend_on_host_uptime(self):
        clock = Mock(return_value=0.0)
        with patch.object(CLIENT, "time", SimpleNamespace(monotonic=clock)):
            await self.client.set_charging(False)
            clock.return_value = 29.0
            with self.assertRaisesRegex(RuntimeError, "cooldown"):
                await self.client.set_charging(False)
            self.client._client.write_gatt_char.assert_awaited_once()
            clock.return_value = 30.0
            await self.client.set_charging(False)
        self.assertEqual(self.client._client.write_gatt_char.await_count, 2)

    async def test_start_requires_a_reported_and_usable_limit(self):
        for value in (None, 0, 5):
            self.client.state.configured_current = value
            with self.assertRaisesRegex(CLIENT.ServiceValidationError, "readback_pending|too_low_to_start"):
                await self.client.set_charging(True)
            with self.assertRaisesRegex(CLIENT.ServiceValidationError, "readback_pending|too_low_to_start"):
                await self.client.start_once_off_charging()
        self.client._client.write_gatt_char.assert_not_awaited()
        self.assertIsNone(self.client._last_control)
        await self.readback(6)
        await self.client.set_charging(True)
        _, command, payload = PROTOCOL.packet_parts(
            self.client._client.write_gatt_char.await_args.args[1])
        self.assertEqual(command, PROTOCOL.CMD_CHARGE_START)
        self.assertEqual(payload[-1], 6)

    async def test_current_write_pending_blocks_start_but_allows_stop(self):
        await self.client.set_current(6)
        await self.readback(16, action=2)
        with self.assertRaisesRegex(CLIENT.ServiceValidationError, "current_readback_pending"):
            await self.client.set_charging(True)
        await self.client.set_charging(False)
        _, command, _ = PROTOCOL.packet_parts(
            self.client._client.write_gatt_char.await_args.args[1])
        self.assertEqual(command, PROTOCOL.CMD_CHARGE_STOP)

    async def test_disconnect_requires_a_new_current_readback(self):
        await self.readback(6)
        await self.client._disconnect()
        self.assertIsNone(self.number.native_value)
        self.assertIsNone(self.number.extra_state_attributes["last_readback"])

    async def test_invalid_readback_does_not_replace_limit(self):
        await self.client._process_packet(PROTOCOL.build_packet(
            b"TESTSER1", "000000", PROTOCOL.CMD_OUTPUT_CURRENT_RESPONSE,
            bytes((2, 33, 0x0B))))
        self.assertEqual(self.number.native_value, 16)

    async def test_failed_current_write_preserves_previous_limit(self):
        self.client._client.write_gatt_char.side_effect = TimeoutError("test timeout")
        with self.assertRaises(TimeoutError):
            await self.number.async_set_native_value(6)
        self.assertEqual(self.number.native_value, 16)


if __name__ == "__main__":
    unittest.main()
