"""Short display grace, strict observations, and pre-send-only recovery waiting."""

import asyncio
from time import monotonic
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from custom_components.solar_inverter_bridge.core.session import CollectorService
import test_operations as operations


class ControlRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.service = CollectorService([], None)
        self.device = {"device_id": "d", "collector_sha256": "c", "enabled": True,
                       "profile_id": "modbus_protocol_4", "policy_revision": 1, "poll_interval": 1}
        self.holder = {"identity_sha256": "c", "closed": asyncio.Event(), "profile_verified": True,
                       "dialect": "at", "writer": SimpleNamespace(is_closing=lambda: False, close=lambda: None),
                       "reader": SimpleNamespace(at_eof=lambda: False)}
        self.service.connections["c"] = self.holder
        self.service.settings["d"] = {"primary_output_priority": "sub"}
        self.service._settings_sessions["d"] = self.holder
        self.service._settings_observed["d"] = 1000
        self.service._remember_controls(self.device, self.holder, self.service.settings["d"])

    def disconnect(self):
        with patch("custom_components.solar_inverter_bridge.core.session.monotonic", return_value=1010):
            self.service._disconnect(self.holder)

    def test_grace_is_presentation_only_and_expires_without_extending_observation(self):
        self.disconnect()
        self.assertFalse(self.service.settings_freshness(self.device, now=1011)["available"])
        view = self.service.control_availability(self.device, "primary_output_priority", now=1011)
        self.assertTrue(view["available"])
        self.assertTrue(view["recovering"])
        self.assertEqual(view["remaining_seconds"], 29)
        self.assertFalse(self.service.control_availability(self.device, now=1040)["available"])
        self.assertEqual(self.service._settings_observed["d"], 1000)
        self.assertFalse(self.service.control_availability(self.device, "missing", now=1011)["available"])

    def test_repeated_reconnects_do_not_renew_grace_or_hide_profile_changes(self):
        self.disconnect()
        replacement = {**self.holder, "closed": asyncio.Event(), "profile_verified": False}
        self.service.connections["c"] = replacement
        self.assertTrue(self.service.control_availability(self.device, now=1011)["recovering"])
        with patch("custom_components.solar_inverter_bridge.core.session.monotonic", return_value=1025):
            self.service._disconnect(replacement)
            self.service._disconnect(self.holder)
        self.assertFalse(self.service.control_availability(self.device, now=1040)["available"])
        replacement["profile_change_required"] = True
        self.assertFalse(self.service.control_availability(self.device, now=1012)["available"])
        replacement.pop("profile_change_required")
        replacement["dialect"] = "binary"
        self.assertFalse(self.service.control_availability(self.device, now=1012)["available"])

    def test_pause_policy_expiry_and_never_observed_controls_have_no_grace(self):
        self.disconnect()
        for changes in ({"enabled": False}, {"policy_revision": 2}, {"profile_id": "smg_4"}):
            self.assertFalse(self.service.control_availability({**self.device, **changes}, now=1011)["available"])
        self.service._control_samples["d"]["observed"] = 900
        self.assertFalse(self.service.control_availability(self.device, now=1011)["available"])
        self.service._control_samples.clear()
        self.assertFalse(self.service.control_availability(self.device, now=1011)["available"])

    def test_fast_read_recovery_is_bounded_and_restores_normal_backoff(self):
        self.disconnect()
        with patch("custom_components.solar_inverter_bridge.core.session.monotonic", return_value=1011) as clock:
            for attempt in range(5):
                self.service._note_failure("d")
                self.assertEqual(self.service._next_poll["d"], clock.return_value + 3)
                clock.return_value += 4
            clock.return_value = 1040
            self.service._note_failure("d")
            self.assertEqual(self.service._next_poll["d"], 1070)
            self.assertEqual(self.service._failures["d"], 6)
            self.service._control_recovery.clear()
            self.service._failures.clear()
            for delay in (3, 10, 30):
                self.service._note_failure("d")
                self.assertEqual(self.service._next_poll["d"], 1040 + delay)

    def test_expiry_notifies_even_without_new_reads_and_preserves_failed_read_cache(self):
        self.disconnect()
        self.service._settings_observed.pop("d")
        self.service._settings_sessions.pop("d")
        self.service.on_update = Mock()
        with patch("custom_components.solar_inverter_bridge.core.session.monotonic", return_value=1011) as clock:
            self.service._expire_observations()
            self.assertTrue(self.service.control_availability(self.device)["available"])
            self.service.on_update.reset_mock()
            clock.return_value = 1040
            self.service._expire_observations()
            self.service.on_update.assert_called_once()
            self.assertFalse(self.service.control_availability(self.device)["available"])
            clock.return_value = 1050
            self.service._expire_observations()
            self.service.on_update.assert_called_once()


class RecoveryExecutionTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = operations.OperationTests.asyncSetUp
    asyncTearDown = operations.OperationTests.asyncTearDown
    connect = operations.OperationTests.connect
    collector = operations.OperationTests.collector
    reconnect = operations.OperationTests.reconnect

    def assert_unsent(self, operation_id):
        record = self.storage.operation(operation_id)
        self.assertEqual(record["outcome"], "not_sent")
        self.assertEqual(record["write_attempts"], 0)
        self.assertFalse(record["unresolved"])
        self.assertIsNotNone(record["completed_at"])

    async def test_pre_send_refusals_publish_baseline_and_keep_controls(self):
        await self.service.poll_once(self.device_id)
        self.registers[601] = 3
        with self.assertRaisesRegex(ValueError, "baseline_conflict"):
            await self.service.apply(self.device_id, "primary_output_priority", "sbu",
                                     "conflict", expected_value="sub")
        device = self.storage.device(self.device_id)
        self.assertEqual(self.service.settings[self.device_id]["primary_output_priority"], "suf")
        self.assertTrue(self.service.control_availability(device)["available"])
        self.assertTrue(self.service.settings_freshness(device)["available"])
        self.registers[700] = 0
        self.registers[699] = 12
        self.storage.set_clock_sync(self.device_id, True)
        with self.assertRaisesRegex(ValueError, "clock_correction_not_required"):
            await self.service.apply(self.device_id, "inverter_datetime", "2026-11-02T12:00:00",
                                     "clock-not-needed", clock_sync=True)
        self.assertTrue(self.service.settings_freshness(self.storage.device(self.device_id))["available"])
        self.assertEqual(self.writes, [])
        self.assert_unsent("conflict")
        self.assertIsNone(self.storage.operation("clock-not-needed"))

    async def test_confirmed_write_keeps_other_controls_and_postwrite_recovery(self):
        await self.service.poll_once(self.device_id)
        result = await self.service.apply(self.device_id, "primary_output_priority", "sbu", "write")
        self.assertEqual(result["outcome"], "confirmed")
        device = self.storage.device(self.device_id)
        self.assertFalse(self.service.settings_freshness(device)["available"])
        view = self.service.control_availability(device, "primary_charging_priority")
        self.assertTrue(view["available"])
        self.assertTrue(view["refreshing"])
        self.assertFalse(view["recovering"])
        self.service._disconnect(self.holder)
        view = self.service.control_availability(device, "primary_output_priority")
        self.assertTrue(view["available"])
        self.assertTrue(view["recovering"])
        await self.reconnect()
        await self.service.poll_once(self.device_id)
        self.assertTrue(self.service.settings_freshness(device)["available"])
        self.assertFalse(self.service.control_availability(device)["refreshing"])
        self.assertEqual(self.writes, [(601, (2,))])

    async def test_queue_timeout_is_no_send_and_does_not_cancel_owner(self):
        from custom_components.solar_inverter_bridge.core.session import CommandQueueTimeout
        self.release_ack.clear()
        owner = asyncio.create_task(self.service.apply(
            self.device_id, "primary_output_priority", "sbu", "owner"))
        self.commands.append(owner)
        await asyncio.wait_for(self.write_seen.wait(), 2)
        with patch("custom_components.solar_inverter_bridge.core.session.COMMAND_QUEUE_SECONDS", .02):
            with self.assertRaisesRegex(CommandQueueTimeout, "command_queue_timeout"):
                await self.service.apply(self.device_id, "primary_output_priority", "sub", "queued")
        self.assertFalse(owner.done())
        self.assert_unsent("queued")
        self.assertEqual(len(self.writes), 1)
        self.release_ack.set()
        self.assertEqual((await owner)["outcome"], "confirmed")
        self.assertEqual(self.service._queued.get(self.device_id, 0), 0)
        self.assertNotIn(self.device_id, self.service.active_writes)

    async def test_cancel_after_send_removes_busy_exemption_but_keeps_uncertainty(self):
        self.release_ack.clear()
        task = asyncio.create_task(self.service.apply(
            self.device_id, "primary_output_priority", "sbu", "cancel-write"))
        self.commands.append(task)
        await asyncio.wait_for(self.write_seen.wait(), 2)
        self.assertIn(self.device_id, self.service.active_writes)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertNotIn(self.device_id, self.service.active_writes)
        self.assertTrue(self.storage.operation("cancel-write")["unresolved"])
        self.assertEqual(len(self.writes), 1)

    async def begin_wait(self, operation_id):
        await self.service.poll_once(self.device_id)
        self.service._disconnect(self.holder)
        task = asyncio.create_task(self.service.apply(
            self.device_id, "primary_output_priority", "sbu", operation_id, expected_value="sub"))
        self.commands.append(task)
        async with asyncio.timeout(2):
            while not self.service._command_lock(self.device_id).locked():
                await asyncio.sleep(0)
        await asyncio.sleep(.03)
        self.assertFalse(task.done())
        self.assertIsNone(self.storage.operation(operation_id))
        self.assertEqual(self.writes, [])
        return task

    async def test_wait_then_reconnect_uses_fresh_preflight_and_sends_once(self):
        task = await self.begin_wait("wait")
        self.reads.clear()
        await self.reconnect()
        result = await asyncio.wait_for(task, 3)
        self.assertEqual(result["outcome"], "confirmed")
        self.assertEqual(self.writes, [(601, (2,))])
        self.assertIn((600, 12), self.reads)
        duplicate = await self.service.apply(self.device_id, "primary_output_priority", "sbu", "wait", expected_value="sub")
        self.assertEqual(duplicate, result)
        self.assertEqual(len(self.writes), 1)

    async def test_foreign_change_during_recovery_rejects_old_baseline(self):
        task = await self.begin_wait("conflict")
        self.registers[601] = 3
        await self.reconnect()
        with self.assertRaisesRegex(ValueError, "baseline_conflict"):
            await task
        self.assertEqual(self.writes, [])
        self.assert_unsent("conflict")

    async def test_timeout_cancel_and_pause_while_waiting_send_nothing(self):
        task = await self.begin_wait("expired")
        self.service._control_recovery[self.device_id] = monotonic() - 31
        with self.assertRaisesRegex(ConnectionError, "collector_recovery_expired"):
            await task
        self.assert_unsent("expired")
        await self.reconnect()
        task = await self.begin_wait("cancelled")
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assert_unsent("cancelled")
        await self.reconnect()
        task = await self.begin_wait("paused")
        await asyncio.to_thread(self.storage.set_collection, self.device_id, False, 1)
        with self.assertRaisesRegex(ValueError, "device_disabled"):
            await task
        self.assert_unsent("paused")
        self.assertEqual(self.writes, [])
