"""Approved 60/1/60 policy on a synthetic native collector."""
import asyncio
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone

import test_operations as operations
from custom_components.solar_inverter_bridge.core.storage import StorageError


class BoundedRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await operations.OperationTests.asyncSetUp(self)
        self.service.configure_bounded_recovery([self.device_id], [
            "primary_output_priority", "primary_charging_priority"])
    asyncTearDown = operations.OperationTests.asyncTearDown
    connect = operations.OperationTests.connect
    collector = operations.OperationTests.collector
    reconnect = operations.OperationTests.reconnect
    apply = operations.OperationTests.apply
    wait_write = operations.OperationTests.wait_write

    async def observe(self, recovery="permit"):
        return await self.service.observe_bounded_recovery(
            self.device_id, "missing", "primary_output_priority", "sbu", recovery, "intent")

    async def grant(self):
        first = await self.observe()
        self.assertEqual(first["status"], "observing")
        self.service._bounded_observations["permit"]["started"] -= 61
        grant = await self.observe()
        self.assertEqual(grant["status"], "risk_authorized")
        self.assertFalse(grant["future_execution_excluded"])
        self.assertEqual(grant["historical_outcome"], "unknown")
        return grant

    async def replacement(self, operation="new", key="primary_output_priority", value="suf", baseline="sub"):
        return await self.service.apply_bounded_recovery(
            self.device_id, "permit", "intent", key, value, operation, baseline)

    async def test_native_samples_window_single_use_and_explicit_completion(self):
        await self.grant()
        self.assertEqual(self.writes, [])
        with self.assertRaisesRegex(StorageError, "device_busy_or_unresolved"):
            await self.apply("ordinary", "suf")
        result = await self.replacement()
        self.assertEqual(result["outcome"], "confirmed")
        self.assertEqual(await self.replacement(), result)
        with self.assertRaises(StorageError):
            await self.replacement("second")
        self.assertTrue(self.storage.has_unresolved(self.device_id))
        done = await self.service.complete_bounded_recovery(self.device_id, "permit", "new")
        self.assertEqual(done["status"], "completed_under_risk")
        self.assertFalse(self.storage.has_unresolved(self.device_id))
        old = self.storage.operation("missing")
        self.assertEqual(old["outcome"], "unknown")
        self.assertEqual(old["resolution"], "superseded_under_bounded_risk")
        await self.apply("missing")
        self.assertEqual(self.writes, [(601, (3,))])

    async def test_finished_recovery_survives_new_strict_id_and_runtime(self):
        await self.grant()
        command = await self.replacement()
        first = await self.service.complete_bounded_recovery(self.device_id, "permit", "new")
        self.service.runtime_id = "next-runtime"
        self.assertEqual(await self.replacement(), command)
        old = self.storage.operation("missing")
        strict = await self.service.recover_operation(
            self.device_id, "missing", "primary_output_priority", "sbu", "another", "another-intent")
        self.assertFalse(strict["future_execution_excluded"])
        self.assertFalse(strict["replacement_allowed"])
        self.assertEqual(self.storage.operation("missing"), old)
        self.assertFalse(self.storage.has_unresolved(self.device_id))
        self.assertEqual((await self.apply("ordinary-after", "sub"))["outcome"], "confirmed")
        self.service._disconnect(self.holder)
        self.assertEqual(await self.service.complete_bounded_recovery(self.device_id, "permit", "new"), first)
        self.assertEqual(len(self.writes), 2)

    async def test_retire_unused_permit_prevents_delayed_command(self):
        await self.grant()
        receipt = await self.service.retire_unused_bounded(self.device_id, "permit", "intent", "new")
        self.assertIsNone(receipt["consumed_by"])
        self.assertEqual(receipt["remaining_attempts"], 0)
        with self.assertRaises((StorageError, ValueError)):
            await self.replacement()
        self.assertTrue(self.storage.has_unresolved(self.device_id))
        self.assertEqual(self.writes, [])

    async def test_consumed_permit_cannot_be_retired(self):
        await self.grant()
        await self.replacement()
        with self.assertRaisesRegex(StorageError, "requires_reconciliation"):
            await self.service.retire_unused_bounded(self.device_id, "permit", "intent", "other")
        self.assertEqual(len(self.writes), 1)

    async def test_reconnect_resets_observation_and_invalidates_grant(self):
        await self.observe()
        self.service._bounded_observations["permit"]["started"] -= 61
        self.service._disconnect(self.holder)
        await self.reconnect()
        self.assertEqual((await self.observe())["status"], "observing")
        self.service._bounded_observations["permit"]["started"] -= 61
        await self.observe()
        self.service._disconnect(self.holder)
        await self.reconnect()
        with self.assertRaisesRegex(ValueError, "bounded_session_changed"):
            await self.replacement()
        self.assertEqual(self.writes, [])

    async def test_scope_and_expiry_do_not_open_ordinary_writes(self):
        await self.grant()
        with self.assertRaisesRegex(ValueError, "out_of_scope"):
            await self.replacement(key="op1_protection_soc_offgrid", value=25, baseline=24)
        self.service._bounded_deadlines["permit"] -= 61
        with self.assertRaisesRegex(ValueError, "deadline"):
            await self.replacement()
        self.assertTrue(self.storage.has_unresolved(self.device_id))
        self.assertEqual(self.writes, [])

    async def test_unknown_replacement_cannot_renew_or_clear_fence(self):
        await self.grant()
        self.drop_ack = True
        with self.assertRaises(ConnectionError):
            await self.replacement()
        await self.reconnect()
        await self.service.reconcile(self.device_id)
        with self.assertRaisesRegex(StorageError, "bounded_confirmation_required"):
            await self.service.complete_bounded_recovery(self.device_id, "permit", "new")
        await self.observe("again")
        self.service._bounded_observations["again"]["started"] -= 61
        with self.assertRaisesRegex(StorageError, "already_consumed"):
            await self.observe("again")
        self.assertEqual(len(self.writes), 1)

    async def test_baseline_conflict_does_not_consume_and_restart_runtime_cannot_use(self):
        await self.grant()
        with self.assertRaisesRegex(ValueError, "baseline_conflict"):
            await self.replacement(baseline="sbu")
        self.service.runtime_id = "another-runtime"
        with self.assertRaisesRegex(StorageError, "bounded_permit_invalid"):
            await self.replacement()
        self.assertEqual(self.writes, [])

    async def test_consumption_is_atomic_and_wrong_intent_cannot_use_permit(self):
        await self.grant()
        request = {"key": "primary_output_priority", "value": "suf", "clock_sync": False,
                   "expected_value": "sub", "bounded_permit": {
                       "permit_id": "permit", "intent_id": "wrong", "runtime_id": self.service.runtime_id}}
        with self.assertRaisesRegex(StorageError, "bounded_permit_invalid"):
            self.storage.accept_operation(self.device_id, "wrong", request)
        # Admission fails after the tentative consumption UPDATE. The whole
        # transaction must roll back, leaving this same permit usable.
        original = self.storage._bounded_admission
        def fail_after_consumption(*args):
            original(*args)
            raise StorageError("simulated_commit_failure")
        request["bounded_permit"]["intent_id"] = "intent"
        with patch.object(self.storage, "_bounded_admission", fail_after_consumption):
            with self.assertRaisesRegex(StorageError, "simulated_commit_failure"):
                self.storage.accept_operation(self.device_id, "failed", request)
        self.assertIsNone(self.storage.operation("failed"))
        self.assertEqual((await self.replacement())["outcome"], "confirmed")
        self.assertEqual(len(self.writes), 1)

    async def test_cancel_after_send_and_late_ack_do_not_allow_second_attempt(self):
        await self.grant()
        self.release_ack.clear()
        task = asyncio.create_task(self.replacement())
        await self.wait_write()
        inspected = await self.service.inspect_operation(
            self.device_id, "new", "primary_output_priority", "suf")
        self.assertEqual(inspected["callers"], ["executing"])
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.release_ack.set()
        await self.reconnect()
        saved = await self.replacement()
        self.assertEqual(saved["outcome"], "uncertain")
        with self.assertRaises((StorageError, ValueError)):
            await self.replacement("second")
        self.assertEqual(len(self.writes), 1)

    async def test_grant_replay_never_extends_expiry_and_unused_can_be_reassessed(self):
        import json
        first = await self.grant()
        self.assertEqual(await self.observe(), first)
        def expire():
            row = self.storage.db.execute("SELECT record FROM bounded_permits WHERE permit_id='permit'").fetchone()
            grant = json.loads(row[0])
            grant["expires_at"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
            self.storage.db.execute("UPDATE bounded_permits SET record=? WHERE permit_id='permit'", (json.dumps(grant),))
            self.storage.db.commit()
        self.storage.call(expire)
        with self.assertRaisesRegex(StorageError, "bounded_permit_invalid"):
            await self.replacement()
        self.assertEqual((await self.observe("reevaluated"))["status"], "observing")
        self.service._bounded_observations["reevaluated"]["started"] -= 61
        self.assertEqual((await self.observe("reevaluated"))["status"], "risk_authorized")
        with self.assertRaisesRegex(StorageError, "bounded_permit_invalid"):
            await self.replacement()

    async def test_post_confirmation_mismatch_keeps_fence(self):
        await self.grant()
        await self.replacement()
        self.registers[601] = 2  # A late old command/foreign edit is possible.
        with self.assertRaisesRegex(StorageError, "bounded_confirmation_required"):
            await self.service.complete_bounded_recovery(self.device_id, "permit", "new")
        self.assertTrue(self.storage.has_unresolved(self.device_id))
        self.assertEqual(len(self.writes), 1)

    async def test_restart_requires_new_window_and_retains_unused_grant(self):
        from custom_components.solar_inverter_bridge.core.storage import Storage
        from custom_components.solar_inverter_bridge.core.session import CollectorService
        first = await self.grant()
        await self.service.close()
        await asyncio.to_thread(self.storage.close)
        self.storage = Storage(self.path)
        self.service = CollectorService(["127.0.0.1"], self.storage)
        with self.assertRaisesRegex(ValueError, "out_of_scope"):
            await self.observe("disabled-after-restart")
        self.service.configure_bounded_recovery([self.device_id], ["primary_output_priority"])
        self.service.auxiliary_ports.clear()
        self.port = (await self.service.start())[0][1]
        from time import monotonic
        self.service._polled[self.device_id] = monotonic() + 3600
        await self.connect()
        with self.assertRaisesRegex(ValueError, "bounded_session_changed"):
            await self.replacement()
        self.assertEqual((await self.observe("after-restart"))["status"], "observing")
        self.service._bounded_observations["after-restart"]["started"] -= 61
        new = await self.observe("after-restart")
        self.assertNotEqual(first["runtime_id"], new["runtime_id"])
        self.assertEqual(new["remaining_attempts"], 1)
        self.assertEqual(self.writes, [])

    async def test_policy_change_restarts_window_and_pause_refuses_observation(self):
        await self.observe()
        self.service._bounded_observations["permit"]["started"] -= 61
        self.storage.set_clock_sync(self.device_id, True)
        result = await self.observe()
        self.assertEqual(result["status"], "observing")
        self.assertEqual(result["native_samples"], 1)
        self.storage.set_collection(self.device_id, False, 1)
        with self.assertRaises(ConnectionError):
            await self.observe()
        self.assertNotIn("permit", self.service._bounded_observations)

    async def test_replacement_failure_cannot_become_new_recovery_chain(self):
        await self.grant()
        self.drop_ack = True
        with self.assertRaises(ConnectionError):
            await self.replacement()
        await self.service.recover_operation(
            self.device_id, "new", "primary_output_priority", "suf", "chain", "intent2")
        device = self.storage.device(self.device_id)
        with self.assertRaisesRegex(StorageError, "chain_forbidden"):
            self.storage.issue_bounded_permit(self.device_id, "new", "chain", "intent2",
                                              self.service.runtime_id, device["policy_revision"],
                                              ["primary_output_priority"])

    async def test_disabled_scope_never_creates_fence(self):
        self.service.configure_bounded_recovery()
        with self.assertRaisesRegex(ValueError, "out_of_scope"):
            await self.observe()
        self.assertIsNone(self.storage.operation("missing"))
        self.assertEqual(self.writes, [])

    async def test_explicit_scope_and_policy_round_trip_revoke_permit(self):
        grant = await self.grant()
        self.assertEqual(grant["allowed_keys"], ["primary_charging_priority", "primary_output_priority"])
        self.service.configure_bounded_recovery()
        self.service.configure_bounded_recovery([self.device_id], grant["allowed_keys"])
        with self.assertRaisesRegex(ValueError, "session_changed"):
            await self.replacement()
        with self.assertRaisesRegex(ValueError, "policy_changed"):
            await self.observe()
        self.assertEqual((await self.observe("fresh-policy"))["status"], "observing")
        self.assertTrue(self.storage.has_unresolved(self.device_id))
        self.assertEqual(self.writes, [])

    async def test_revocation_after_admission_prevents_send(self):
        await self.grant()
        durable = self.service._durable

        async def revoke(method, *args, **kwargs):
            result = await durable(method, *args, **kwargs)
            if method == self.storage.accept_operation:
                self.service.configure_bounded_recovery()
            return result

        with patch.object(self.service, "_durable", revoke):
            with self.assertRaisesRegex(ValueError, "bounded_session_or_deadline_changed"):
                await self.replacement()
        self.assertEqual(self.writes, [])
        self.assertTrue(self.storage.has_unresolved(self.device_id))

    async def test_revocation_preserves_saved_result_and_read_only_completion(self):
        await self.grant()
        result = await self.replacement()
        self.service.configure_bounded_recovery()
        self.assertEqual(await self.replacement(), result)
        done = await self.service.complete_bounded_recovery(self.device_id, "permit", "new")
        self.assertEqual(done["status"], "completed_under_risk")
        self.assertEqual(len(self.writes), 1)
