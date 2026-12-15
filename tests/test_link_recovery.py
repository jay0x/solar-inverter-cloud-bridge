"""Connection timing, handover and the bounded connection journal."""
import asyncio
import hashlib
import json
import unittest
from unittest.mock import AsyncMock, patch

import test_binary as binary
from custom_components.solar_inverter_bridge.core import callback
from custom_components.solar_inverter_bridge.core.link_history import LinkHistory, LIMIT


class LinkTests(unittest.IsolatedAsyncioTestCase):
    asyncTearDown = binary.BinarySessionTests.asyncTearDown
    collector = binary.BinarySessionTests.collector

    async def asyncSetUp(self):
        await binary.BinarySessionTests.asyncSetUp(self)
        self.service.auxiliary_ports.clear()
        self.key = hashlib.sha256(b"SYNTHETIC-BINARY-PN").hexdigest()
        self.did = self.storage.enroll(self.key, "Unit", "modbus_protocol_4")
        self.device = self.storage.device(self.did)
        self.service._next_poll[self.did] = float("inf")
        self.cb = self.service.callback
        self.cb.identities[self.key] = self.did
        self.config = callback.options("callback", "127.0.0.1", "127.0.0.1")

    async def test_full_passive_pool_allows_one_verified_callback_only(self):
        import socket
        import uuid
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        self.config["callback_port"] = port
        self.cb.configure({self.did: self.config})
        with patch.object(callback, "send_callback", new_callable=AsyncMock):
            await self.cb.connect(str(uuid.uuid4()), self.config, expected_identity=self.key, device_id=self.did)
        for _ in range(4):
            self.collector()
        await binary.wait_until(lambda: len(self.service._channels.get(self.key, [])) == 4)
        self.assertNotIn(self.key, self.service.connections)
        self.collector()
        await binary.wait_until(lambda: self.service.reject_reasons["channel_capacity"] == 1)
        self.port = port
        self.collector()
        await binary.wait_until(lambda: self.key in self.service.connections)
        owner = self.service.connections[self.key]
        self.assertEqual(owner["listener_port"], port)
        self.collector()
        await binary.wait_until(lambda: self.service.reject_reasons["channel_capacity"] == 2)
        await self.service.poll_once(self.did)
        self.assertIs(self.service.connections[self.key], owner)
        self.assertEqual(len(self.service._channels[self.key]), 5)
        self.assertTrue(self.service.settings_freshness(self.device)["available"])
        self.assertIn("callback_reserve", [e.get("reason") for e in self.service.links.rows[self.did]])

    async def test_saved_callback_retries_before_grace_then_backs_off(self):
        self.cb.configure({self.did: self.config})
        with patch.object(callback, "monotonic", return_value=1000) as clock, \
                patch.object(callback, "send_callback", new_callable=AsyncMock) as send, \
                patch.object(self.cb, "ensure_listener", new_callable=AsyncMock):
            for count, offset in enumerate((0, 10, 40, 100, 220, 340), 1):
                clock.return_value = 999.9 + offset
                if offset:
                    await self.cb.reconnect(self.device)
                    self.assertEqual(send.await_count, count - 1)
                clock.return_value = 1000 + offset
                await self.cb.reconnect(self.device)
                self.assertEqual(send.await_count, count)
                self.assertEqual(len(self.cb.requests), 1)
            self.cb.ports.add(8899)
            self.assertTrue(self.cb.admit("127.0.0.1", 8899, self.key))
            self.cb.remember_owner({"identity_sha256": self.key, "listener_port": 8899})
            self.assertNotIn(self.did, self.cb.failures)

    async def test_rotation_retains_tid_and_reason_across_storage_reload(self):
        self.collector()
        await binary.wait_until(lambda: self.key in self.service.connections)
        self.service.connections[self.key]["reader"]._tid = 65535
        await self.service._poll_device(self.did)
        await self.service.links.close()
        history = LinkHistory(self.storage)
        await history.load([self.device])
        lost = [r for r in history.rows[self.did] if r["event"] == "owner_lost"]
        self.assertEqual(len(lost), 1)
        self.assertEqual(lost[0]["reason"], "planned_tid_rotation")
        self.assertEqual(lost[0]["tid"], 65535)
        self.assertEqual(self.service.poll_errors[self.did], 0)
        self.assertNotIn(self.key, json.dumps(lost))
        for i in range(LIMIT + 2):
            history.record(self.did, "callback_requested", retry=i)
        await history.close()
        rows = self.storage.link_history(self.did)
        self.assertEqual(len(rows), LIMIT)
        self.assertEqual(rows[0]["retry_seconds"], 2)

    async def fallback(self, model=32771):
        _, writer = await asyncio.open_connection("127.0.0.1", self.port)
        self.addAsyncCleanup(writer.wait_closed)
        self.addCleanup(writer.close)
        writer.write(b"AT+DTUPN:SYNTHETIC-BINARY-PN\r\n")
        await writer.drain()
        await binary.wait_until(lambda: self.key in self.service.connections)
        owner = self.service.connections[self.key]
        self.assertEqual(owner["dialect"], "at")
        owner.update(settings_ready=True, owner_since=owner["owner_since"] - 31)
        self.service.native_identity[self.did] = {"model_code": 32771}
        self.cb.configure({self.did: callback.options("auto", "127.0.0.1", "127.0.0.1",
                                                      preferred_transport="binary")})
        self.collector(model=model)
        await binary.wait_until(lambda: len(self.service._channels[self.key]) == 2)
        return owner

    async def test_return_only_when_idle_and_after_confirmation(self):
        owner = await self.fallback()
        async with owner["lock"]:
            await self.cb.prefer(self.device)
            self.assertIs(self.service.connections[self.key], owner)
        self.storage.accept_operation(self.did, "busy", {"key":"primary_output_priority", "value":"sbu"})
        self.storage.claim_send("busy")
        await self.cb.prefer(self.device)
        self.assertIs(self.service.connections[self.key], owner)
        self.storage.finish_operation("busy", state="completed", outcome="confirmed", unresolved=False, reason=None)
        await self.cb.prefer(self.device)
        self.assertEqual(self.service.connections[self.key]["dialect"], "binary")
        self.assertTrue(self.cb.live(owner))
        self.assertFalse(self.service.settings_freshness(self.device)["available"])
        await self.service.poll_once(self.did)
        self.assertTrue(self.service.settings_freshness(self.device)["available"])
        self.assertFalse(any(fc == 4 and data[1] != 3 for fc, data in self.seen))

    async def test_changed_native_model_never_replaces_owner(self):
        owner = await self.fallback(model=32768)
        await self.cb.prefer(self.device)
        self.assertIs(self.service.connections[self.key], owner)
        self.assertTrue(self.cb.live(owner))
        self.assertIn("return_failed", [e["event"] for e in self.service.links.rows[self.did]])

    async def test_probe_for_preferred_callback_while_retaining_fallback(self):
        owner = await self.fallback()
        self.clients[0].cancel()
        await binary.wait_until(lambda: len(self.service._channels[self.key]) == 1)
        with patch.object(callback, "monotonic", return_value=callback.monotonic()) as clock, \
                patch.object(callback, "send_callback", new_callable=AsyncMock) as send, \
                patch.object(self.cb, "ensure_listener", new_callable=AsyncMock):
            await self.cb.prefer(self.device)
            clock.return_value += 11
            await self.cb.prefer(self.device)
            send.assert_awaited_once()
            self.assertIs(self.service.connections[self.key], owner)
            self.service._disconnect(owner)
            await self.cb.reconnect(self.device)
            self.assertEqual(send.await_count, 2)

    async def test_return_to_incoming_at_needs_no_bootstrap(self):
        from test_operations import OperationTests
        self.key = hashlib.sha256(b"OPERATIONS").hexdigest()
        self.did = self.storage.enroll(self.key, "Unit AT", "modbus_protocol_4")
        self.device = self.storage.device(self.did)
        self.service._next_poll[self.did] = float("inf")
        self.cb.identities[self.key] = self.did
        self.cb.configure({self.did: callback.options("auto", preferred_transport="at")})
        self.collector(pn=b"OPERATIONS")
        await binary.wait_until(lambda: self.key in self.service.connections)
        await self.service.poll_once(self.did)
        self.device = self.storage.device(self.did)  # First poll bound the native route.
        owner = self.service.connections[self.key]
        self.reads, self.writes, self.readback_exception = [], [], None
        self.registers = {171: 32771, 184: 4}
        self.clients.append(asyncio.create_task(OperationTests.collector(self)))
        await binary.wait_until(lambda: len(self.service._channels[self.key]) == 2)
        await self.cb.prefer(self.device)
        self.assertIs(self.service.connections[self.key], owner)
        owner["owner_since"] -= 31
        await self.cb.prefer(self.device)
        self.assertEqual(self.service.connections[self.key]["dialect"], "at")
        self.assertTrue(self.reads)
        self.assertFalse(self.writes)
        self.assertFalse(self.cb.requests)
