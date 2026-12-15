"""Definitive rejection and bounded read-only acceptance of actual settings."""
import asyncio
from time import monotonic
import unittest
from unittest.mock import patch

from custom_components.solar_inverter_bridge.core.framing import FrameError, WriteRejected, crc16, parse_command_ack
import test_operations as operations
import test_clock_execution as binary


class ReplyClassificationTests(unittest.TestCase):
    def test_only_complete_matching_rejection_codes_are_definitive(self):
        for code in (1, 2, 3, 4, 5, 6, 11):
            payload = bytes((1, 0x90, code))
            frame = payload + crc16(payload).to_bytes(2, "little")
            with self.assertRaises(FrameError) as caught:
                parse_command_ack(frame, 649, 1)
            self.assertEqual(isinstance(caught.exception, WriteRejected), code in (1, 2, 3))
        for frame in (frame[:-1] + bytes((frame[-1] ^ 1,)), b"\x02" + frame[1:], frame + b"x"):
            with self.assertRaises(FrameError) as caught:
                parse_command_ack(frame, 649, 1)
            self.assertNotIsInstance(caught.exception, WriteRejected)


class AutomaticResolutionTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = operations.OperationTests.asyncSetUp
    asyncTearDown = operations.OperationTests.asyncTearDown
    connect = operations.OperationTests.connect
    collector = operations.OperationTests.collector
    reconnect = operations.OperationTests.reconnect
    apply = operations.OperationTests.apply
    wait_write = operations.OperationTests.wait_write

    def mature(self, operation_id):
        self.service._reconcile_samples[operation_id]["stamp"] -= 6

    async def test_op1_exception3_finishes_rejected_and_next_command_is_allowed(self):
        self.registers[649] = 24
        self.write_exception = 3
        result = await self.apply("op1-rejected", 69, "op1_protection_soc_offgrid")
        self.assertEqual(result["outcome"], "rejected")
        self.assertEqual(result["reason"], "inverter_rejected_modbus_3")
        self.assertFalse(result["unresolved"])
        self.assertEqual(result["write_attempts"], 1)
        self.assertEqual(self.registers[649], 24)
        self.assertTrue(self.service._connected(self.holder))
        self.assertEqual(await self.apply("op1-rejected", 69, "op1_protection_soc_offgrid"), result)
        self.write_exception = None
        self.assertEqual((await self.apply("next"))["outcome"], "confirmed")
        self.assertEqual(self.writes, [(649, (69,)), (601, (2,))])

    async def test_exception_on_readback_after_ack_is_not_write_rejection(self):
        self.readback_exception = 3
        with self.assertRaises(FrameError):
            await self.apply("readback-error")
        record = self.storage.operation("readback-error")
        self.assertEqual(record["outcome"], "uncertain")
        self.assertTrue(record["unresolved"])
        self.assertEqual(self.registers[601], 2)
        self.readback_exception = None
        await self.reconnect()
        self.assertEqual(await self.service.reconcile(self.device_id), ["readback-error"])
        self.assertEqual(self.storage.operation("readback-error")["resolution"], "readback_matched")
        self.assertEqual(len(self.writes), 1)

    async def test_bad_crc_negative_reply_stays_uncertain(self):
        self.write_exception = 3
        self.corrupt_write_exception = True
        with self.assertRaisesRegex(FrameError, "crc_mismatch"):
            await self.apply("bad-crc")
        self.assertEqual(self.storage.operation("bad-crc")["outcome"], "uncertain")
        self.assertTrue(self.storage.has_unresolved(self.device_id))

    async def test_lost_reply_different_actual_auto_closes_without_replay(self):
        self.drop_ack = True
        self.ignore_write = True
        with self.assertRaises(ConnectionError):
            await self.apply("lost")
        await self.reconnect()
        self.assertEqual(await self.service.reconcile(self.device_id), [])
        self.assertEqual(await self.service.reconcile(self.device_id), [], "Repeated fast reads are not a settling interval")
        self.mature("lost")
        self.assertEqual(await self.service.reconcile(self.device_id), ["lost"])
        record = self.storage.operation("lost")
        self.assertEqual((record["outcome"], record["resolution"]), ("uncertain", "auto_accepted_current_value"))
        self.assertEqual(record["last_observed_value"], "sub")
        self.assertEqual(record["request"]["value"], "sbu")
        self.assertFalse(record["unresolved"])
        self.assertEqual(await self.apply("lost"), record)
        self.assertEqual(len(self.writes), 1)
        page = self.storage.journal_page()["records"][0]
        self.assertEqual(page["last_observed_value"], "sub")
        self.drop_ack = self.ignore_write = False
        self.assertEqual((await self.apply("new-user-request", "suf"))["outcome"], "confirmed")

    async def test_mismatch_and_changed_value_require_new_consistent_evidence(self):
        self.ignore_write = True
        result = await self.apply("mismatch")
        self.assertEqual(result["outcome"], "readback_mismatch")
        await self.service.reconcile(self.device_id)
        self.mature("mismatch")
        self.registers[601] = 3
        self.assertEqual(await self.service.reconcile(self.device_id), [])
        self.mature("mismatch")
        self.assertEqual(await self.service.reconcile(self.device_id), ["mismatch"])
        record = self.storage.operation("mismatch")
        self.assertEqual(record["outcome"], "readback_mismatch")
        self.assertEqual(record["last_observed_value"], "suf")
        self.assertEqual(len(self.writes), 1)

    async def test_disconnect_and_invalid_values_cannot_clear_barrier(self):
        self.ignore_write = True
        await self.apply("unstable")
        await self.service.reconcile(self.device_id)
        self.mature("unstable")
        self.service._disconnect(self.holder)
        self.assertEqual(await self.service.reconcile(self.device_id), [])
        await self.reconnect()
        self.assertEqual(await self.service.reconcile(self.device_id), [], "A new session needs its own observations")
        self.registers[601] = 65535
        self.mature("unstable")
        self.assertEqual(await self.service.reconcile(self.device_id), [])
        self.assertTrue(self.storage.has_unresolved(self.device_id))
        self.assertNotIn("unstable", self.service._reconcile_samples)
        self.assertEqual(len(self.writes), 1)

    async def test_background_recovery_ignores_long_poll_pause_and_stops_cleanly(self):
        self.ignore_write = True
        self.storage.set_collection(self.device_id, True, 300)
        with patch("custom_components.solar_inverter_bridge.core.session.RECOVERY_TICK_SECONDS", .02), \
             patch("custom_components.solar_inverter_bridge.core.session.RECOVERY_SAMPLE_SECONDS", .03):
            await self.apply("background")
            async with asyncio.timeout(3):
                while self.storage.has_unresolved(self.device_id):
                    await asyncio.sleep(.02)
                while self.device_id in self.service.operation_recovery:
                    await asyncio.sleep(.02)
        self.assertEqual(self.storage.operation("background")["resolution"], "auto_accepted_current_value")
        self.assertEqual(len(self.writes), 1)
        self.assertNotIn(self.device_id, self.service.operation_recovery)

    async def test_bounded_round_waits_for_data_then_resumes_after_reconnect(self):
        self.drop_ack = self.ignore_write = True
        with patch("custom_components.solar_inverter_bridge.core.session.RECOVERY_TICK_SECONDS", .01), \
             patch("custom_components.solar_inverter_bridge.core.session.RECOVERY_ACTIVE_SECONDS", .05):
            with self.assertRaises(ConnectionError):
                await self.apply("offline")
            task = self.service._reconcile_tasks[self.device_id]
            await asyncio.wait_for(task, 1)
        self.assertTrue(self.storage.has_unresolved(self.device_id))
        self.assertEqual(self.service.operation_recovery[self.device_id], "waiting_for_readback")
        await self.reconnect()
        await self.service.reconcile(self.device_id)
        self.mature("offline")
        await self.service.reconcile(self.device_id)
        self.assertFalse(self.storage.has_unresolved(self.device_id))
        self.assertEqual(len(self.writes), 1)

    async def test_restart_recovers_saved_uncertainty_without_replaying(self):
        from custom_components.solar_inverter_bridge.core.session import CollectorService
        from custom_components.solar_inverter_bridge.core.storage import Storage
        self.ignore_write = True
        await self.apply("restart")
        await self.service.reconcile(self.device_id)
        await self.service.close()
        await asyncio.to_thread(self.storage.close)
        self.storage = Storage(self.path)
        self.service = CollectorService(["127.0.0.1"], self.storage)
        self.service.auxiliary_ports.clear()
        self.port = (await self.service.start())[0][1]
        self.service._polled[self.device_id] = monotonic() + 3600
        self.assertIn(self.device_id, self.service._reconcile_tasks)
        self.assertEqual(self.service._reconcile_samples, {})
        await self.connect()
        self.assertEqual(await self.service.reconcile(self.device_id), [])
        self.mature("restart")
        self.assertEqual(await self.service.reconcile(self.device_id), ["restart"])
        self.assertEqual(self.storage.operation("restart")["resolution"], "auto_accepted_current_value")
        self.assertEqual(len(self.writes), 1)


class BinaryRejectionTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = binary.BinaryClockExecutionTests.asyncSetUp

    async def test_binary_negative_ack_is_rejected_but_extra_payload_is_uncertain(self):
        self.peer.write_exception = 3
        result = await self.service.apply(self.device_id, "lcd_backlight", "always_on", "binary-reject")
        self.assertEqual((result["outcome"], result["unresolved"]), ("rejected", False))
        self.peer.extra_write_exception = True
        with self.assertRaisesRegex(FrameError, "extra_write_exception_bytes"):
            await self.service.apply(self.device_id, "lcd_backlight", "always_on", "extra-reply")
        record = self.storage.operation("extra-reply")
        self.assertEqual((record["outcome"], record["unresolved"]), ("uncertain", True))
        self.assertEqual(len(self.peer.writes), 2)
