"""Zero-current suspension regressions using real number/client/protocol paths."""

import unittest
from unittest.mock import AsyncMock, Mock

import test_startup_energy as harness

CLIENT, SENSOR, PROTOCOL, NUMBER = harness.load_integration(include_number=True)


class CurrentLimitTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = CLIENT.OcularEvseClient(Mock(), "00:00:00:00:00:00", "000000", "Test")
        self.client._client = Mock(is_connected=True, write_gatt_char=AsyncMock())
        self.client._serial = b"TESTSER1"
        self.client.state.connected = self.client.state.authenticated = True
        self.client.state.configured_current = 16
        self.client.state.raw_protocol_state = 14
        self.number = NUMBER.OcularCurrentNumber(self.client)

    def test_number_allows_zero_and_preserves_identity_and_upper_bound(self):
        self.assertEqual(self.number._attr_native_min_value, 0)
        self.assertEqual(self.number._attr_native_max_value, 32)
        self.assertEqual(self.number._attr_native_step, 1)
        self.assertEqual(self.number._attr_unique_id, "00:00:00:00:00:00_start_current")

    async def test_zero_then_positive_uses_only_native_current_writes(self):
        published = []
        self.client.add_listener(lambda: published.append(self.number.native_value))
        await self.number.async_set_native_value(0)
        self.assertEqual(self.number.native_value, 0)
        self.assertEqual(published, [0])
        await self.number.async_set_native_value(16)
        self.assertEqual(self.number.native_value, 16)
        self.assertEqual(published, [0, 16])
        calls = self.client._client.write_gatt_char.await_args_list
        self.assertEqual(len(calls), 2)
        for call, payload in zip(calls, (b"\x01\x00\x0b", b"\x01\x10\x0b")):
            self.assertTrue(PROTOCOL.validate_packet(call.args[1]))
            _, command, data = PROTOCOL.packet_parts(call.args[1])
            self.assertEqual(command, PROTOCOL.CMD_SET_GET_OUTPUT_CURRENT)
            self.assertEqual(data, payload)
            self.assertEqual(call.kwargs, {"response": True})
        # Current writes do not synthesize stop/start commands or session state.
        self.assertEqual(self.client.state.raw_protocol_state, 14)
        self.assertEqual(self.client._last_control, 0)

    async def test_zero_readback_replaces_previous_current_and_can_resume(self):
        for amps in (0, 6, 32):
            with self.subTest(amps=amps):
                await self.client._process_packet(PROTOCOL.build_packet(
                    b"TESTSER1", "000000", PROTOCOL.CMD_OUTPUT_CURRENT_RESPONSE,
                    bytes((2, amps, 0x0B))))
                self.assertEqual(self.number.native_value, amps)
        self.client._client.write_gatt_char.assert_not_awaited()

    async def test_current_range_including_zero_retains_maximum(self):
        for amps in (0, 1, 5, 6, 16, 32):
            with self.subTest(amps=amps):
                await self.client.set_current(amps)
                self.assertEqual(self.number.native_value, amps)
        for amps in (-1, 33):
            with self.subTest(amps=amps):
                self.client._client.write_gatt_char.reset_mock()
                with self.assertRaisesRegex(ValueError, "0–32"):
                    await self.client.set_current(amps)
                self.client._client.write_gatt_char.assert_not_awaited()
                self.assertEqual(self.number.native_value, 32)

    async def test_invalid_readback_does_not_replace_limit(self):
        await self.client._process_packet(PROTOCOL.build_packet(
            b"TESTSER1", "000000", PROTOCOL.CMD_OUTPUT_CURRENT_RESPONSE,
            bytes((2, 33, 0x0B))))
        self.assertEqual(self.number.native_value, 16)

    async def test_failed_zero_write_preserves_previous_limit(self):
        self.client._client.write_gatt_char.side_effect = TimeoutError("test timeout")
        with self.assertRaises(TimeoutError):
            await self.number.async_set_native_value(0)
        self.assertEqual(self.number.native_value, 16)


if __name__ == "__main__":
    unittest.main()
