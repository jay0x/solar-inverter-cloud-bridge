"""Zero-send receipts must not erase a live caller or possible transmission."""
import asyncio
import unittest
from unittest.mock import AsyncMock, patch

import test_operations as operations
from custom_components.solar_inverter_bridge.core.storage import Storage, StorageError


class PreAdmissionTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = operations.OperationTests.asyncSetUp
    asyncTearDown = operations.OperationTests.asyncTearDown
    connect = operations.OperationTests.connect
    collector = operations.OperationTests.collector
    reconnect = operations.OperationTests.reconnect

    async def command(self, operation="preflight", expected="sub"):
        return await self.service.apply(self.device_id, "primary_output_priority", "sbu",
                                        operation, expected_value=expected)

    def receipt(self, operation="preflight"):
        record = self.storage.operation(operation)
        self.assertEqual(record["outcome"], "not_sent")
        self.assertEqual(record["state"], "completed")
        self.assertEqual(record["write_attempts"], 0)
        self.assertFalse(record["unresolved"])
        self.assertNotIn("send_intent_at", record)
        self.assertIsNotNone(record["completed_at"])
        return record

    async def test_preflight_timeout_persists_and_duplicate_never_sends_after_reconnect(self):
        with patch("custom_components.solar_inverter_bridge.core.exchange.read_settings",
                   AsyncMock(side_effect=TimeoutError)):
            with self.assertRaises(TimeoutError):
                await self.command()
        saved = self.receipt()
        self.assertEqual(saved["reason"], "pre_admission_TimeoutError")
        await self.reconnect()
        self.assertEqual(await self.command(), saved)
        self.assertEqual(self.writes, [])
        self.assertEqual((await self.command("new-plan"))["outcome"], "confirmed")
        self.assertEqual(len(self.writes), 1)

    async def test_baseline_refusal_survives_storage_restart(self):
        with self.assertRaisesRegex(ValueError, "baseline_conflict"):
            await self.command(expected="suf")
        saved = self.receipt()
        await self.service.close()
        await asyncio.to_thread(self.storage.close)
        self.storage = Storage(self.path)
        self.assertEqual(self.storage.operation("preflight"), saved)
        self.assertEqual(self.writes, [])

    async def test_cancel_during_preflight_records_zero_writes(self):
        entered = asyncio.Event()

        async def hold(*args):
            entered.set()
            await asyncio.Event().wait()

        with patch("custom_components.solar_inverter_bridge.core.exchange.read_settings", hold):
            task = asyncio.create_task(self.command())
            self.commands.append(task)
            await asyncio.wait_for(entered.wait(), 2)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.receipt()
        self.assertEqual(self.writes, [])

    async def test_queued_duplicate_cannot_close_active_preflight(self):
        from custom_components.solar_inverter_bridge.core import exchange
        from custom_components.solar_inverter_bridge.core.session import CommandQueueTimeout
        original = exchange.read_settings
        entered, release = asyncio.Event(), asyncio.Event()

        async def hold(*args):
            entered.set()
            await release.wait()
            return await original(*args)

        with patch.object(exchange, "read_settings", hold):
            task = asyncio.create_task(self.command())
            self.commands.append(task)
            await asyncio.wait_for(entered.wait(), 2)
            with patch("custom_components.solar_inverter_bridge.core.session.COMMAND_QUEUE_SECONDS", .01):
                with self.assertRaises(CommandQueueTimeout):
                    await self.command()
            self.assertIsNone(self.storage.operation("preflight"))
            release.set()
            self.assertEqual((await task)["outcome"], "confirmed")
        self.assertEqual(len(self.writes), 1)

    async def test_possible_send_and_foreign_uuid_are_never_reclassified(self):
        self.drop_ack = True
        with self.assertRaises(ConnectionError):
            await self.command()
        saved = self.storage.operation("preflight")
        self.assertEqual(saved["outcome"], "uncertain")
        self.assertEqual(saved["write_attempts"], 1)
        result = self.storage.reject_before_admission(
            self.device_id, "preflight", saved["request"], "pre_admission_TimeoutError")
        self.assertEqual(result, saved)
        with self.assertRaisesRegex(StorageError, "operation_id_conflict"):
            self.storage.reject_before_admission(
                self.device_id, "preflight", {**saved["request"], "value": "sub"}, "pre_admission_TimeoutError")
        self.assertEqual(self.storage.operation("preflight"), saved)

    async def test_receipt_write_failure_never_creates_false_success(self):
        await asyncio.to_thread(self.storage.call, lambda: self.storage.db.execute("PRAGMA query_only=ON"))
        with self.assertRaisesRegex(StorageError, "storage_unavailable"):
            await self.command(expected="suf")
        self.assertIsNone(self.storage.operation("preflight"))
        self.assertEqual(self.writes, [])

    async def test_historical_unknown_fence_is_not_rewritten(self):
        await self.service.recover_operation(
            self.device_id, "historical", "primary_output_priority", "sbu", "recovery", "intent")
        saved = self.storage.operation("historical")
        self.assertEqual(saved["outcome"], "unknown")
        result = self.storage.reject_before_admission(
            self.device_id, "historical", saved["request"], "pre_admission_TimeoutError")
        self.assertEqual(result, saved)
        self.assertTrue(self.storage.has_unresolved(self.device_id))
        self.assertEqual(self.writes, [])

    async def test_full_queue_refusal_is_durable_without_disturbing_queue(self):
        self.service._queued[self.device_id] = 16
        try:
            with self.assertRaisesRegex(ValueError, "command_queue_full"):
                await self.command()
            self.receipt()
            self.assertEqual(self.service._queued[self.device_id], 16)
        finally:
            self.service._queued[self.device_id] = 0
        self.assertEqual(self.writes, [])
