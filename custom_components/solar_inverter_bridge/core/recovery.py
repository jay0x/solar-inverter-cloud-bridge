"""Versioned operation fencing. No inverter I/O and no replacement writes."""
import asyncio


CONTRACT_VERSION = 1


class OperationRecoveryMixin:
    async def inspect_operation(self, device_id, operation_id, key, value):
        record = await asyncio.to_thread(self.storage.inspect_intent, device_id, operation_id, key, value)
        callers = [entry["phase"] for entry in self._operation_callers.values()
                   if entry["operation_id"] == operation_id]
        return {
            "contract_version": CONTRACT_VERSION, "runtime_id": self.runtime_id,
            "journal": "present" if record else "absent",
            "absence_reason": None if record else "no_retained_record_history_unknown",
            "record": record, "callers": callers,
            "caller_scope": "current_runtime_only",
            "historical_execution": "recorded" if record else "unknown",
            "future_execution_excluded": bool(record and (
                record.get("recovery_excludes_execution") or (
                    record["state"] == "completed" and not record["unresolved"]
                    and record.get("outcome") in ("confirmed", "rejected", "not_sent")))),
        }

    async def recover_operation(self, device_id, operation_id, key, value,
                                recovery_id, replacement_intent_id):
        """Atomically fence admission/claim; never cancel an in-flight wire write."""
        result = await self._durable(
            self.storage.recover_intent, device_id, operation_id, key, value,
            recovery_id, replacement_intent_id)
        self._notify()
        return result
