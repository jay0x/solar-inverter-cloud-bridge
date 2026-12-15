"""Versioned in-process access for a trusted controller. No additional poller."""
import asyncio
from copy import deepcopy
from time import monotonic

from .bounded_recovery import KEYS
from .storage import StorageError


class Controller:
    version = 1

    def __init__(self, service):
        self._service = service

    async def snapshot(self, device_id):
        """Return native evidence, never refresh a sample by reading it."""
        service = self._service
        storage = service.storage
        result = {"contract_version": self.version, "runtime_id": service.runtime_id,
                  "device_id": device_id, "admission_ready": False, "available": False,
                  "values": {}, "parameters": {"available": False, "values": {}}}
        if service._closing or service._unloading:
            return dict(result, blocked_reason="bridge_closing")
        if storage.backup_active:
            return dict(result, blocked_reason="storage_backup_in_progress")
        try:
            device, summary = await storage.async_call(
                lambda: (storage.device(device_id), storage.storage_summary()))
        except StorageError as error:
            return dict(result, blocked_reason=str(error))
        if not device:
            return dict(result, blocked_reason="device_missing")
        holder = service.connections.get(device["collector_sha256"])
        session, started, sequence = service._samples.get(device_id, (None, None, 0))
        sample = service.observations.get(device_id)
        now = monotonic()
        current = bool(session and service._connected(holder) and session == holder.get("session_ref"))
        ttl = service.telemetry_ttl_for(device_id)
        ready = bool(device["enabled"] and current and holder.get("profile_verified")
                     and not holder.get("profile_change_required"))
        params = service.settings_freshness(device, now=now)
        reason = None
        if service._closing or service._unloading:
            reason = "bridge_closing"
        elif storage.integrity_failed:
            reason = "storage_corrupt"
        elif storage.backup_active:
            reason = "storage_backup_in_progress"
        elif not summary["remaining_operations"]:
            reason = "operation_capacity_reached"
        elif not ready or not params["available"]:
            reason = params.get("blocked_reason") or "telemetry_session_changed"
        elif not sample or not sample.available(now, ttl):
            reason = "telemetry_unavailable"
        result.update(
            admission_ready=not reason, blocked_reason=reason, profile_id=device["profile_id"],
            remaining_operations=summary["remaining_operations"],
            connection_generation=session, current_session=current, sequence=sequence,
            started_at=started, observed_at=sample.observed_utc if sample else None,
            age_seconds=sample.age(now) if sample else None, stale_after_seconds=ttl,
            available=bool(ready and sample and sample.available(now, ttl)),
            values=deepcopy(sample.values) if sample else {},
            parameters={**params, "observed_at": service.settings_observed_at.get(device_id),
                        "values": dict(service.settings.get(device_id, {})),
                        "readbacks": deepcopy(service.parameter_readbacks.get(device_id, {})),
                        "freshness": {k: service.settings_freshness(device, k, now=now)
                                      for k in service.settings.get(device_id, {})}})
        return result

    async def operation(self, device_id, operation_id):
        record = await asyncio.to_thread(self._service.storage.operation, operation_id)
        if record and record["device_id"] != device_id:
            raise StorageError("operation_id_conflict")
        return record

    async def apply(self, device_id, key, value, operation_id, **options):
        if key not in KEYS:
            raise ValueError("controller_key_not_allowed")
        return await self._service.apply_decision(device_id, key, value, operation_id, **options)

    async def recovery(self, method, device_id, *args, **kwargs):
        if method not in ("inspect_operation", "recover_operation", "observe_bounded_recovery",
                          "apply_bounded_recovery", "retire_unused_bounded", "complete_bounded_recovery",
                          "reconcile"):
            raise ValueError("controller_method_not_allowed")
        return await getattr(self._service, method)(device_id, *args, **kwargs)
