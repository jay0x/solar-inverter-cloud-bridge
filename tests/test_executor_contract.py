"""Regression cases for command scheduling, native evidence and storage stalls."""
import asyncio
from pathlib import Path
import tempfile
import threading
from time import monotonic
import unittest
from unittest.mock import patch

import test_operations as operations
from custom_components.solar_inverter_bridge.core.controller import Controller
from custom_components.solar_inverter_bridge.core.session import CollectorService, CommandQueueTimeout
from custom_components.solar_inverter_bridge.core.storage import Storage, StorageError


class ExecutorContractTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = operations.OperationTests.asyncSetUp
    asyncTearDown = operations.OperationTests.asyncTearDown
    connect = operations.OperationTests.connect
    collector = operations.OperationTests.collector
    apply = operations.OperationTests.apply

    async def test_delayed_first_lookup_and_cancelled_middle_preserve_fifo(self):
        loop = asyncio.get_running_loop()
        entered, third = asyncio.Event(), asyncio.Event()
        release = threading.Event()
        original = self.storage.device
        indices = iter(range(100))

        def delayed(*args):
            i = next(indices)
            row = original(*args)
            if i == 0:
                loop.call_soon_threadsafe(entered.set)
                if not release.wait(5):
                    raise AssertionError("unreleased read")
            elif i == 2:
                loop.call_soon_threadsafe(third.set)
            return row

        with patch.object(self.storage, "device", delayed):
            first = self.apply("first")
            await asyncio.wait_for(entered.wait(), 2)
            try:
                middle = self.apply("middle", "sub")
                last = self.apply("last", "suf")
                await asyncio.wait_for(third.wait(), 2)
                middle.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await middle
                self.assertEqual(self.storage.operation("middle")["write_attempts"], 0)
                self.assertFalse(self.writes)
            finally:
                release.set()
            await asyncio.gather(first, last)
        self.assertEqual(self.writes, [(601, (2,)), (601, (3,))])
        self.assertFalse(self.service._queued)

    async def test_queue_budget_includes_initial_lookup(self):
        release = threading.Event()
        original = self.storage.device
        def hold(*args):
            row = original(*args)
            release.wait(3)
            return row
        try:
            with patch.object(self.storage, "device", hold), patch(
                    "custom_components.solar_inverter_bridge.core.session.COMMAND_QUEUE_SECONDS", .05):
                with self.assertRaises(CommandQueueTimeout):
                    await self.apply("expired")
        finally:
            release.set()
        self.assertEqual(self.storage.operation("expired")["outcome"], "not_sent")
        self.assertEqual(self.writes, [])

    async def test_revoked_during_turnaround_and_expired_decision_cannot_write(self):
        api = Controller(self.service)
        allowed = True
        wire = self.holder["reader"]
        send = wire.send
        async def revoke(data):
            nonlocal allowed
            if data[1] == 16:
                allowed = False
            await send(data)
        with patch.object(wire, "send", revoke):
            for name, deadline in (("expired", monotonic()-1), ("revoked", monotonic()+60)):
                with self.assertRaisesRegex(ValueError, "decision_" + name):
                    await api.apply(self.device_id, "primary_output_priority", "sbu", name,
                                    expected_value="sub", deadline=deadline, guard=lambda: allowed)
                record = await api.operation(self.device_id, name)
                self.assertEqual((record["outcome"], record["write_attempts"]), ("not_sent", 0))
        self.assertEqual(self.writes, [])

    async def test_native_snapshot_does_not_refresh_on_dispatch_or_reconnect(self):
        api = Controller(self.service)
        await self.service.poll_once(self.device_id, force_settings=True)
        first = await api.snapshot(self.device_id)
        self.assertTrue(first["available"] and first["admission_ready"])
        self.service.observations[self.device_id].observed_monotonic -= 50
        self.service._notify()
        second = await api.snapshot(self.device_id)
        self.assertEqual(first["observed_at"], second["observed_at"])
        self.assertEqual(first["sequence"], second["sequence"])
        self.assertGreaterEqual(second["age_seconds"], 50)
        self.service.configure_sources([])
        self.assertTrue(self.holder["closed"].is_set())
        self.assertFalse((await api.snapshot(self.device_id))["available"])
        await asyncio.to_thread(self.storage.begin_backup)
        try:
            frozen = await api.snapshot(self.device_id)
            self.assertFalse(frozen["admission_ready"])
            self.assertEqual(frozen["blocked_reason"], "storage_backup_in_progress")
        finally:
            await asyncio.to_thread(self.storage.end_backup)


class WorkerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.storage = Storage(Path(tmp.name) / "db")
        self.addAsyncCleanup(asyncio.to_thread, self.storage.close)

    async def test_timeout_removes_unstarted_job_but_waits_for_running_result(self):
        release, started, late = threading.Event(), threading.Event(), threading.Event()
        def work():
            started.set()
            release.wait(5)
            return "commit"
        task = asyncio.create_task(asyncio.to_thread(self.storage.call, work, .03))
        try:
            self.assertTrue(await asyncio.to_thread(started.wait, 2))
            with self.assertRaisesRegex(StorageError, "storage_timeout"):
                await asyncio.to_thread(self.storage.call, late.set, .08)
            self.assertFalse(task.done())
        finally:
            release.set()
        self.assertEqual(await task, "commit")
        await self.storage.async_call(lambda: None)
        self.assertFalse(late.is_set())

    async def test_schedulers_restart_on_transient_error_and_stop_on_close(self):
        service = CollectorService(["127.0.0.1"], self.storage)
        await service.start()
        original = self.storage.list_devices
        def fail_once():
            self.storage.list_devices = original
            raise StorageError("storage_timeout")
        self.storage.list_devices = fail_once
        expiry = service._expire_observations
        def fail_expiry():
            service._expire_observations = expiry
            raise ValueError("temporary")
        service._expire_observations = fail_expiry
        try:
            async with asyncio.timeout(8):
                while not all(h["failures"] and h["last_success"] and not h["last_error"]
                              for h in service.scheduler_health().values()):
                    await asyncio.sleep(.05)
            self.assertTrue(all(h["alive"] for h in service.scheduler_health().values()))
        finally:
            await asyncio.gather(service.close(), service.close())
        self.assertFalse(any(h["alive"] for h in service.scheduler_health().values()))
