"""Single-use bounded permits, committed together with replacement admission."""
from datetime import datetime, timedelta, timezone
import json


class BoundedStoreMixin:
    def bounded_receipt(self, device_id, permit_id, operation_id):
        """Return a committed completion without contacting the inverter."""
        from .storage import StorageError
        def read():
            row = self.db.execute("SELECT record FROM bounded_permits WHERE permit_id=?", (permit_id,)).fetchone()
            grant = json.loads(row[0]) if row else None
            if not grant or grant["device_id"] != device_id or grant["consumed_by"] != operation_id:
                raise StorageError("permit_correlation_conflict")
            return grant if grant["status"] == "completed_under_risk" else None
        return self.call(read)

    def retire_unused_permit(self, device_id, permit_id, intent_id, candidate_id):
        """Serialize with consumption; do not infer non-delivery from a missing row."""
        from .storage import StorageError
        def write():
            row = self.db.execute("SELECT record FROM bounded_permits WHERE permit_id=?", (permit_id,)).fetchone()
            grant = json.loads(row[0]) if row else None
            if (not grant or (grant["device_id"], grant["intent_id"]) != (device_id, intent_id)
                    or candidate_id in (permit_id, intent_id, grant["old_operation_id"])):
                raise StorageError("permit_correlation_conflict")
            if grant["consumed_by"] or self.db.execute(
                    "SELECT 1 FROM operations WHERE operation_id=?", (candidate_id,)).fetchone():
                raise StorageError("bounded_candidate_requires_reconciliation")
            if grant.get("retired_candidate") not in (None, candidate_id):
                raise StorageError("permit_correlation_conflict")
            grant.update(status="superseded_unused", retired_candidate=candidate_id, remaining_attempts=0)
            self.db.execute("UPDATE bounded_permits SET record=? WHERE permit_id=?", (json.dumps(grant), permit_id))
            self.db.commit()
            return grant
        return self.call(write)

    def issue_bounded_permit(self, device_id, old_id, permit_id, intent_id, runtime_id, revision, allowed_keys):
        from .storage import StorageError
        from .bounded_recovery import KEYS, PERMIT_SECONDS
        if not allowed_keys or not set(allowed_keys) <= KEYS:
            raise ValueError("bounded_recovery_out_of_scope")
        def write():
            saved = self.db.execute("SELECT record FROM bounded_permits WHERE permit_id=?", (permit_id,)).fetchone()
            if saved:
                record = json.loads(saved[0])
                if (record["device_id"], record["old_operation_id"], record["intent_id"]) != (device_id, old_id, intent_id):
                    raise StorageError("permit_correlation_conflict")
                return record  # Never renew a consumed/expired grant by repeating observation.
            earlier = self.db.execute("SELECT permit_id, record FROM bounded_permits WHERE old_operation_id=?", (old_id,)).fetchall()
            for _, raw in earlier:
                if json.loads(raw)["consumed_by"]:
                    raise StorageError("bounded_attempt_already_consumed")
            old = self.db.execute("SELECT record FROM operations WHERE operation_id=?", (old_id,)).fetchone()
            old = json.loads(old[0]) if old else None
            if not old or old["device_id"] != device_id or not old.get("recovery_fence") or not old["unresolved"]:
                raise StorageError("bounded_fence_required")
            if old["request"].get("bounded_permit"):
                raise StorageError("bounded_recovery_chain_forbidden")
            if self.db.execute("SELECT COUNT(*) FROM bounded_permits").fetchone()[0] >= self.max_operations:
                raise StorageError("permit_capacity")
            now = datetime.now(timezone.utc)
            for prior_id, raw in earlier:
                prior = json.loads(raw)
                prior["status"] = "superseded_unused"
                self.db.execute("UPDATE bounded_permits SET record=? WHERE permit_id=?", (json.dumps(prior), prior_id))
            record = dict(contract_version=2, status="risk_authorized", permit_id=permit_id,
                          device_id=device_id, old_operation_id=old_id, intent_id=intent_id,
                          runtime_id=runtime_id, policy_revision=revision, remaining_attempts=1,
                          allowed_keys=sorted(allowed_keys), historical_outcome=old.get("outcome"),
                          future_execution_excluded=False, bounded_risk_accepted=True,
                          issued_at=now.isoformat(), expires_at=(now + timedelta(seconds=PERMIT_SECONDS)).isoformat(),
                          consumed_by=None, fence_state="held")
            self.db.execute("INSERT INTO bounded_permits VALUES (?,?,?)", (permit_id, old_id, json.dumps(record)))
            self.db.commit()
            return record
        return self.call(write)

    def _checked_bounded_permit(self, device_id, permit, key=None):
        from .storage import StorageError
        row = self.db.execute("SELECT record FROM bounded_permits WHERE permit_id=?", (permit["permit_id"],)).fetchone()
        grant = json.loads(row[0]) if row else None
        if (not grant or grant["device_id"] != device_id or grant["intent_id"] != permit["intent_id"]
                or grant["runtime_id"] != permit["runtime_id"] or grant["consumed_by"]
                or grant["status"] != "risk_authorized"
                or datetime.now(timezone.utc) >= datetime.fromisoformat(grant["expires_at"])
                or (key is not None and key not in grant["allowed_keys"])):
            raise StorageError("bounded_permit_invalid")
        revision = self.db.execute("SELECT policy_revision FROM devices WHERE device_id=?", (device_id,)).fetchone()
        if not revision or revision[0] != grant["policy_revision"]:
            raise StorageError("bounded_policy_changed")
        return grant

    def blocks_operation(self, device_id, permit=None):
        def read():
            old_id = self._checked_bounded_permit(device_id, permit)["old_operation_id"] if permit else ""
            return self.db.execute(
                "SELECT 1 FROM operations WHERE device_id=? AND unresolved=1 AND operation_id!=?",
                (device_id, old_id)).fetchone() is not None
        return self.call(read)

    def _bounded_admission(self, device_id, operation_id, request):
        from .storage import StorageError
        permit = request.get("bounded_permit")
        if not permit:
            return ""
        grant = self._checked_bounded_permit(device_id, permit, request["key"])
        if operation_id in (grant["old_operation_id"], grant["permit_id"], grant["intent_id"]):
            raise StorageError("bounded_command_uuid_not_new")
        grant.update(consumed_by=operation_id, remaining_attempts=0,
                     status="consumed", consumed_at=datetime.now(timezone.utc).isoformat())
        self.db.execute("UPDATE bounded_permits SET record=? WHERE permit_id=?",
                        (json.dumps(grant), grant["permit_id"]))
        return grant["old_operation_id"]

    def complete_bounded_permit(self, device_id, permit_id, operation_id, observed):
        from .storage import StorageError
        def write():
            row = self.db.execute("SELECT record FROM bounded_permits WHERE permit_id=?", (permit_id,)).fetchone()
            grant = json.loads(row[0]) if row else None
            if not grant or grant["device_id"] != device_id or grant["consumed_by"] != operation_id:
                raise StorageError("permit_correlation_conflict")
            if grant["status"] == "completed_under_risk":
                return grant
            row = self.db.execute("SELECT record FROM operations WHERE operation_id=?", (operation_id,)).fetchone()
            command = json.loads(row[0]) if row else None
            if (not command or command["outcome"] != "confirmed" or command["unresolved"]
                    or command["request"]["value"] != observed):
                raise StorageError("bounded_confirmation_required")
            old = json.loads(self.db.execute("SELECT record FROM operations WHERE operation_id=?",
                                            (grant["old_operation_id"],)).fetchone()[0])
            # Keep the no-replay fence and historical outcome; lift only the
            # device-wide admission barrier under the explicitly approved risk.
            old.update(unresolved=False, state="completed",
                       resolution="superseded_under_bounded_risk",
                       bounded_replacement=operation_id,
                       resolved_at=datetime.now(timezone.utc).isoformat())
            self._save_record(old)
            grant.update(status="completed_under_risk", fence_state="old_uuid_only",
                         completed_at=old["resolved_at"], observed_value=observed)
            self.db.execute("UPDATE bounded_permits SET record=? WHERE permit_id=?", (json.dumps(grant), permit_id))
            self.db.commit()
            return grant
        return self.call(write)

    def _bounded_claim_exclusion(self, record):
        from .storage import StorageError
        permit = record["request"].get("bounded_permit")
        if not permit:
            return ""
        row = self.db.execute("SELECT record FROM bounded_permits WHERE permit_id=?", (permit["permit_id"],)).fetchone()
        grant = json.loads(row[0]) if row else None
        if not grant or grant["consumed_by"] != record["operation_id"]:
            raise StorageError("bounded_claim_invalid")
        if datetime.now(timezone.utc) >= datetime.fromisoformat(grant["expires_at"]):
            raise StorageError("bounded_permit_expired")
        return grant["old_operation_id"]
