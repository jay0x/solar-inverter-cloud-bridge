"""Durable fences, missing history and cancellation at the actual send boundary."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from custom_components.solar_inverter_bridge.core.storage import Storage, StorageError
import test_operations as operations


class RecoveryLedgerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "db"
        self.store = Storage(self.path)
        self.addCleanup(lambda: self.store.close())
        self.device = self.store.enroll("recovery", "Recovery", "modbus_protocol_4")

    def recover(self, recovery="recovery", **kwargs):
        return self.store.recover_intent(self.device, "old", "primary_charging_priority",
                                         kwargs.get("value", "oso"), recovery, "replacement")

    def test_absence_is_unknown_fenced_and_idempotent_across_restart(self):
        result = self.recover()
        self.assertFalse(result["replacement_allowed"])
        self.assertIsNone(result["write_attempts"])
        self.assertTrue(self.store.has_unresolved(self.device))
        self.assertFalse(self.store.claim_send("old"))
        with self.assertRaisesRegex(StorageError, "operation_recovery_fenced"):
            self.store.resolve_operation("old", "auto_accepted_current_value")
        self.store.close()
        self.store = Storage(self.path)
        self.assertEqual(self.recover(), result)
        with self.assertRaisesRegex(StorageError, "recovery_id_conflict"):
            self.recover(value="sor")
        with self.assertRaisesRegex(StorageError, "operation_correlation_conflict"):
            self.recover("another", value="sor")

    def test_unsent_cancel_blocks_claim_and_allows_opposite_new_goal(self):
        self.store.accept_operation(self.device, "old", {"key": "primary_charging_priority", "value": "oso"})
        result = self.recover()
        self.assertTrue(result["future_execution_excluded"])
        self.assertEqual(result["write_attempts"], 0)
        self.assertFalse(self.store.claim_send("old"))
        self.store.accept_operation(self.device, "new", {"key": "primary_charging_priority", "value": "sor"})
        self.assertTrue(self.store.claim_send("new"))
        self.assertFalse(self.store.claim_send("old"))

    def test_possible_send_stays_blocked_until_proven_terminal_new_request(self):
        self.store.accept_operation(self.device, "old", {"key": "primary_charging_priority", "value": "oso"})
        self.store.claim_send("old")
        unresolved = self.recover()
        self.assertFalse(unresolved["replacement_allowed"])
        self.store.finish_operation("old", state="completed", outcome="confirmed", unresolved=False, reason=None)
        self.assertTrue(self.store.has_unresolved(self.device))
        self.assertEqual(self.recover(), unresolved)
        resolved = self.recover("new-recovery")
        self.assertTrue(resolved["replacement_allowed"])
        self.assertFalse(self.store.has_unresolved(self.device))

    def test_readback_acceptance_does_not_prove_execution_quiescence(self):
        self.store.accept_operation(self.device, "old", {"key": "primary_charging_priority", "value": "oso"})
        self.store.claim_send("old")
        self.store.finish_operation("old", state="reconciling", outcome="uncertain", unresolved=True, reason="lost")
        self.store.resolve_operation("old", "auto_accepted_current_value")
        self.assertFalse(self.recover()["future_execution_excluded"])

    def test_storage_failure_is_not_missing_and_failed_commit_rolls_back_fence(self):
        import sqlite3
        with patch.object(self.store, "_save_record", side_effect=sqlite3.OperationalError("disk full")):
            with self.assertRaises(StorageError):
                self.recover()
        self.assertIsNone(self.store.operation("old"))
        self.assertFalse(self.store.has_unresolved(self.device))
        self.assertFalse(self.recover()["replacement_allowed"])

    def test_foreign_device_and_deleted_history_cannot_be_authorized(self):
        self.store.accept_operation(self.device, "old", {"key": "primary_charging_priority", "value": "oso"})
        other = self.store.enroll("other", "Other", "modbus_protocol_4")
        with self.assertRaisesRegex(StorageError, "operation_correlation_conflict"):
            self.store.recover_intent(other, "old", "primary_charging_priority", "oso", "r", "next")
        self.store.claim_send("old")
        self.store.call(lambda: (self.store.db.execute("DELETE FROM operations WHERE operation_id='old'"),
                                 self.store.db.commit()))
        self.assertEqual(self.recover()["reason"], "missing_history_execution_unknown")


class RecoveryExecutorTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = operations.OperationTests.asyncSetUp
    asyncTearDown = operations.OperationTests.asyncTearDown
    connect = operations.OperationTests.connect
    collector = operations.OperationTests.collector
    reconnect = operations.OperationTests.reconnect
    apply = operations.OperationTests.apply
    wait_write = operations.OperationTests.wait_write

    async def test_lost_reply_is_not_quiescence_even_when_target_is_observed(self):
        self.drop_ack = True
        with self.assertRaises(ConnectionError):
            await self.apply("lost")
        result = await self.service.recover_operation(
            self.device_id, "lost", "primary_output_priority", "sbu", "r", "replacement")
        self.assertFalse(result["replacement_allowed"])
        await self.reconnect()
        await self.service.reconcile(self.device_id)
        self.assertEqual(self.registers[601], 2)
        self.assertTrue(self.storage.has_unresolved(self.device_id))
        self.assertEqual(len(self.writes), 1)

    async def test_late_ack_cannot_override_recovery_receipt_or_replay(self):
        self.release_ack.clear()
        task = self.apply("late")
        await self.wait_write()
        result = await self.service.recover_operation(
            self.device_id, "late", "primary_output_priority", "sbu", "r", "replacement")
        self.assertFalse(result["replacement_allowed"])
        self.release_ack.set()
        await task
        self.assertTrue(self.storage.has_unresolved(self.device_id))
        self.assertEqual(await self.service.recover_operation(
            self.device_id, "late", "primary_output_priority", "sbu", "r", "replacement"), result)
        final = await self.service.recover_operation(
            self.device_id, "late", "primary_output_priority", "sbu", "r2", "replacement")
        self.assertTrue(final["replacement_allowed"])
        self.assertEqual((await self.apply("new", "suf"))["outcome"], "confirmed")
        await self.apply("late")
        self.assertEqual(self.writes, [(601, (2,)), (601, (3,))])

    async def test_cancel_between_acceptance_and_claim_never_sends_late(self):
        durable = self.service._durable
        recovered = []
        async def boundary(fn, *args, **kwargs):
            result = await durable(fn, *args, **kwargs)
            if fn == self.storage.accept_operation and args[1] == "old":
                recovered.append(await self.service.recover_operation(
                    self.device_id, "old", "primary_output_priority", "sbu", "recover", "new-intent"))
            return result
        with patch.object(self.service, "_durable", boundary):
            result = await self.apply("old")
        self.assertTrue(recovered[0]["future_execution_excluded"])
        self.assertEqual(result["outcome"], "not_sent")
        self.assertEqual(self.writes, [])
        self.assertEqual((await self.apply("new", "suf"))["outcome"], "confirmed")
        await self.apply("old")
        self.assertEqual(self.writes, [(601, (3,))])

    async def test_missing_queued_uuid_is_fenced_without_inventing_zero_sends(self):
        lock = self.service._command_lock(self.device_id)
        await lock.acquire()
        task = self.apply("missing")
        try:
            async with asyncio.timeout(2):
                while not self.service._operation_callers:
                    await asyncio.sleep(.001)
            view = await self.service.inspect_operation(
                self.device_id, "missing", "primary_output_priority", "sbu")
            self.assertEqual(view["journal"], "absent")
            self.assertEqual(view["callers"], ["queued"])
            result = await self.service.recover_operation(
                self.device_id, "missing", "primary_output_priority", "sbu", "recover", "replacement")
            self.assertFalse(result["replacement_allowed"])
        finally:
            lock.release()
        self.assertEqual((await task)["outcome"], "unknown")
        self.assertEqual(self.writes, [])
        await self.service.reconcile(self.device_id)
        self.assertTrue(self.storage.has_unresolved(self.device_id))
