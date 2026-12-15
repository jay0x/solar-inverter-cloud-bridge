"""Explicit 60/1/60 risk authorization; never a proof of historical execution."""
import asyncio
from time import monotonic
from .executor import managed

KEYS = frozenset((
    "battery_protection_soc_ac", "battery_recovery_soc_ac",
    "primary_output_priority", "secondary_output_priority",
    "primary_charging_priority", "secondary_charging_priority",
    "secondary_output_start", "secondary_output_stop",
    "secondary_charging_start", "secondary_charging_stop",
))
OBSERVATION_SECONDS = 60
PERMIT_SECONDS = 60


class BoundedRecoveryMixin:
    def _drop_bounded(self, permit_id):
        self._bounded_sessions.pop(permit_id, None)
        self._bounded_deadlines.pop(permit_id, None)
        self._bounded_observations.pop(permit_id, None)

    def _expire_bounded(self):
        now = monotonic()
        for rid, deadline in list(self._bounded_deadlines.items()):
            if now >= deadline or not self._connected(self._bounded_sessions.get(rid)):
                self._drop_bounded(rid)
                self._bounded_invalidated.add(rid)
        for rid, sample in list(self._bounded_observations.items()):
            if now - sample["started"] > 600 or not self._connected(sample["holder"]):
                self._bounded_observations.pop(rid, None)

    @managed
    async def retire_unused_bounded(self, device_id, permit_id, replacement_intent_id, operation_id):
        async with self._command_slot(device_id):
            receipt = await self._durable(self.storage.retire_unused_permit, device_id, permit_id,
                                          replacement_intent_id, operation_id)
            self._drop_bounded(permit_id)
            self._bounded_invalidated.add(permit_id)
            return receipt

    def configure_bounded_recovery(self, devices=(), keys=()):
        """Explicit installation policy. Empty scope disables new risk grants."""
        selected = frozenset(keys)
        if not selected <= KEYS:
            raise ValueError("bounded_recovery_out_of_scope")
        policy = {device: selected for device in devices if selected}
        if policy == getattr(self, "_bounded_policy", {}):
            return
        self._bounded_policy = policy
        self._bounded_policy_generation = getattr(self, "_bounded_policy_generation", 0) + 1
        invalid = getattr(self, "_bounded_invalidated", set())
        invalid.update(self._bounded_observations)
        invalid.update(self._bounded_sessions)
        self._bounded_invalidated = invalid
        self._bounded_observations.clear()
        self._bounded_sessions.clear()
        self._bounded_deadlines.clear()

    def _bounded_scope(self, device_id, key):
        keys = getattr(self, "_bounded_policy", {}).get(device_id, frozenset())
        if key not in keys:
            raise ValueError("bounded_recovery_out_of_scope")
        return keys

    @managed
    async def observe_bounded_recovery(self, device_id, operation_id, key, value,
                                       recovery_id, replacement_intent_id):
        """One independent native sample per call; never wait holding a stream."""
        from .exchange import read_identity, read_settings
        keys = self._bounded_scope(device_id, key)
        generation = self._bounded_policy_generation
        if recovery_id in getattr(self, "_bounded_invalidated", set()):
            raise ValueError("bounded_policy_changed_use_new_recovery_id")
        # Explicit mutation: fence the old UUID before beginning observation.
        strict = await self.recover_operation(device_id, operation_id, key, value,
                                              recovery_id, replacement_intent_id)
        if strict["status"] == "resolved":
            return {"contract_version": 2, "status": "already_resolved", "strict": strict,
                    "recovery_id": recovery_id, "remaining_attempts": 0}
        async with self._command_slot(device_id):
            if any(row["operation_id"] == operation_id for row in self._operation_callers.values()):
                raise ValueError("old_executor_not_finished")
            device = await asyncio.to_thread(self.storage.device, device_id)
            holder = self.connections.get(device["collector_sha256"])
            samples = self._bounded_observations
            previous = samples.get(recovery_id)
            if not self._connected(holder) or not device["enabled"]:
                samples.pop(recovery_id, None)
                raise ConnectionError("bounded_observation_unavailable")
            try:
                async with holder["lock"]:
                    await self._configure_profile(device, holder)
                    if (holder.get("dialect") == "binary" and device["profile_id"] == "modbus_protocol_4"
                            and not holder["reader"].route_qualified):
                        await holder["reader"].qualify()
                    profile, protocol, model = await read_identity(holder["reader"], holder["writer"])
                    if profile.profile_id != device["profile_id"]:
                        raise ValueError("profile_changed")
                    registers = await read_settings(holder["reader"], holder["writer"])
                    values = self._remember_settings(device, holder, registers)
                    if values.get(key) is None:
                        raise ValueError("bounded_native_value_unavailable")
            except BaseException:
                samples.pop(recovery_id, None)
                self._disconnect(holder)
                raise
            stamp = monotonic()
            if generation != self._bounded_policy_generation:
                raise ValueError("bounded_policy_changed")
            identity = (profile.profile_id, protocol, model, device["policy_revision"])
            if previous is None or previous["holder"] is not holder or previous["identity"] != identity:
                previous = {"holder": holder, "identity": identity, "started": stamp, "count": 0}
                samples[recovery_id] = previous
            previous["count"] += 1
            elapsed = stamp - previous["started"]
            if elapsed < OBSERVATION_SECONDS or previous["count"] < 2:
                return {"contract_version": 2, "status": "observing",
                        "remaining_seconds": max(0, OBSERVATION_SECONDS - elapsed),
                        "native_samples": previous["count"], "recovery_id": recovery_id}
            receipt = await self._durable(
                self.storage.issue_bounded_permit, device_id, operation_id, recovery_id,
                replacement_intent_id, self.runtime_id, device["policy_revision"], keys)
            if generation != self._bounded_policy_generation:
                self._bounded_invalidated.add(recovery_id)
                raise ValueError("bounded_policy_changed")
            if receipt["status"] != "risk_authorized" or receipt["runtime_id"] != self.runtime_id:
                self._drop_bounded(recovery_id)
                return receipt
            self._bounded_sessions.setdefault(recovery_id, holder)
            self._bounded_deadlines.setdefault(recovery_id, monotonic() + PERMIT_SECONDS)
            return receipt

    def _assert_bounded_context(self, permit_id, holder):
        if (holder is not self._bounded_sessions.get(permit_id) or not self._connected(holder)
                or monotonic() >= self._bounded_deadlines.get(permit_id, 0)):
            raise ValueError("bounded_session_or_deadline_changed")

    @managed
    async def apply_bounded_recovery(self, device_id, permit_id, replacement_intent_id,
                                     key, value, operation_id, expected_value, *, decision=None):
        task = asyncio.current_task()
        self._operation_callers[task] = {"operation_id": operation_id, "phase": "queued"}
        try:
            return await self._apply_bounded_recovery(
                device_id, permit_id, replacement_intent_id, key, value, operation_id, expected_value, decision)
        finally:
            self._operation_callers.pop(task, None)

    async def _apply_bounded_recovery(self, device_id, permit_id, replacement_intent_id,
                                      key, value, operation_id, expected_value, decision):
        permit = {"permit_id": permit_id, "intent_id": replacement_intent_id,
                  "runtime_id": self.runtime_id}
        # Bound queue admission without shortening the normal wire deadlines.
        async with self._command_slot(device_id):
            self._operation_callers[asyncio.current_task()]["phase"] = "executing"
            saved = await asyncio.to_thread(self.storage.operation, operation_id)
            if saved is not None:
                original_runtime = (saved["request"].get("bounded_permit") or {}).get("runtime_id")
                if (saved["device_id"] != device_id or saved["request"] != {
                        "key": key, "value": value, "clock_sync": False,
                        "expected_value": expected_value,
                        "bounded_permit": {**permit, "runtime_id": original_runtime}}):
                    raise ValueError("operation_id_conflict")
                return saved
            self._bounded_scope(device_id, key)
            device = await asyncio.to_thread(self.storage.device, device_id)
            holder = self.connections.get(device["collector_sha256"])
            if holder is not self._bounded_sessions.get(permit_id) or not self._connected(holder):
                raise ValueError("bounded_session_changed")
            return await self._apply(
                device_id, key, value, operation_id, clock_sync=False,
                revision=device["policy_revision"], expected_value=expected_value,
                actor_name="Bounded recovery", bounded_permit=permit, decision=decision)

    @managed
    async def complete_bounded_recovery(self, device_id, permit_id, operation_id):
        """A second independent read confirms the replacement before normal admission."""
        from .exchange import read_identity, read_words
        from .drivers import fields_for
        from .parameters import decode_observed
        async with self._command_slot(device_id):
            previous = await asyncio.to_thread(self.storage.bounded_receipt, device_id, permit_id, operation_id)
            if previous:
                return previous
            command = await asyncio.to_thread(self.storage.operation, operation_id)
            if (not command or command["device_id"] != device_id
                    or command["request"].get("bounded_permit", {}).get("permit_id") != permit_id):
                raise ValueError("permit_correlation_conflict")
            device = await asyncio.to_thread(self.storage.device, device_id)
            holder = self.connections.get(device["collector_sha256"])
            if not self._connected(holder) or not device["enabled"]:
                raise ConnectionError("bounded_observation_unavailable")
            field = next(f for f in fields_for(device["profile_id"]) if f.key == command["request"]["key"])
            async with holder["lock"]:
                try:
                    await self._configure_profile(device, holder)
                    if (holder.get("dialect") == "binary" and device["profile_id"] == "modbus_protocol_4"
                            and not holder["reader"].route_qualified):
                        await holder["reader"].qualify()
                    profile, _, _ = await read_identity(holder["reader"], holder["writer"])
                    if profile.profile_id != device["profile_id"]:
                        raise ValueError("profile_changed")
                    words, _, _ = await read_words(holder["reader"], holder["writer"], field.address, 1)
                except BaseException:
                    self._disconnect(holder)
                    raise
                actual = decode_observed({field.address: words[0]}, (field,)).get(field.key)
                result = await self._durable(self.storage.complete_bounded_permit,
                                             device_id, permit_id, operation_id, actual)
                self._drop_bounded(permit_id)
                self._remember_parameter(device_id, field, words, holder=holder)
            self._notify()
            return result
