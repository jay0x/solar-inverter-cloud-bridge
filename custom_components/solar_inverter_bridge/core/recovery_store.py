"""Durable recovery request deduplication and original-UUID tombstones."""
from datetime import datetime, timezone
import json


class RecoveryStoreMixin:
    @staticmethod
    def _correlate_intent(record, device_id, key, value):
        from .storage import StorageError
        if record and (record["device_id"] != device_id
                       or record["request"].get("collector_action")
                       or record["request"].get("key") != key
                       or record["request"].get("value") != value):
            raise StorageError("operation_correlation_conflict")

    def inspect_intent(self, device_id, operation_id, key, value):
        from .storage import StorageError
        def read():
            if not self.db.execute("SELECT 1 FROM devices WHERE device_id=?", (device_id,)).fetchone():
                raise StorageError("device_missing")
            row = self.db.execute("SELECT record FROM operations WHERE operation_id=?", (operation_id,)).fetchone()
            record = json.loads(row[0]) if row else None
            self._correlate_intent(record, device_id, key, value)
            return record
        return self.call(read)

    def recover_intent(self, device_id, operation_id, key, value, recovery_id, replacement_intent_id):
        from .storage import StorageError
        request = dict(device_id=device_id, operation_id=operation_id, key=key, value=value,
                       replacement_intent_id=replacement_intent_id)
        def write():
            saved = self.db.execute("SELECT request, result FROM operation_recoveries WHERE recovery_id=?",
                                    (recovery_id,)).fetchone()
            if saved:
                if json.loads(saved[0]) != request:
                    raise StorageError("recovery_id_conflict")
                return json.loads(saved[1])
            if replacement_intent_id in (operation_id, recovery_id) or operation_id == recovery_id:
                raise StorageError("recovery_id_conflict")
            if not self.db.execute("SELECT 1 FROM devices WHERE device_id=?", (device_id,)).fetchone():
                raise StorageError("device_missing")
            if self.db.execute("SELECT COUNT(*) FROM operation_recoveries").fetchone()[0] >= self.max_operations:
                raise StorageError("recovery_capacity")
            row = self.db.execute("SELECT record FROM operations WHERE operation_id=?", (operation_id,)).fetchone()
            record = json.loads(row[0]) if row else None
            self._correlate_intent(record, device_id, key, value)
            now = datetime.now(timezone.utc).isoformat()
            excluded = False
            if record and record["state"] == "completed" and not record["unresolved"] and record.get(
                    "resolution") in ("superseded_under_bounded_risk", "accepted_current_value",
                                       "auto_accepted_current_value", "readback_matched"):
                # Final readback or a completed replacement is not proof of
                # quiescence. It must not recreate a device-wide barrier either.
                if record["resolution"] == "superseded_under_bounded_risk":
                    grants = self.db.execute(
                        "SELECT record FROM bounded_permits WHERE old_operation_id=?", (operation_id,))
                    if not any(g["status"] == "completed_under_risk" and g["device_id"] == device_id
                               and g["consumed_by"] == record.get("bounded_replacement")
                               for g in (json.loads(row[0]) for row in grants)):
                        raise StorageError("bounded_completion_inconsistent")
                result = dict(contract_version=1, recovery_id=recovery_id, **request,
                              status="resolved", reason=record["resolution"],
                              future_execution_excluded=False, historical_outcome=record["outcome"],
                              write_attempts=record["write_attempts"], recorded_at=now,
                              replacement_allowed=False, state_achievement="not_checked")
                self.db.execute("INSERT INTO operation_recoveries VALUES (?,?,?)",
                                (recovery_id, json.dumps(request), json.dumps(result)))
                self.db.commit()
                return result
            if record is None:
                if self.db.execute("SELECT COUNT(*) FROM operations").fetchone()[0] >= self.max_operations:
                    raise StorageError("operation_capacity")
                # Absence never establishes zero sends. Persist a tombstone so
                # even a delayed apply with this UUID cannot become a new write.
                record = dict(operation_id=operation_id, device_id=device_id,
                              request={"key": key, "value": value}, state="completed",
                              outcome="unknown", unresolved=True, write_attempts=None,
                              created_at=now, reason="missing_history_execution_unknown")
                self.db.execute("INSERT INTO operations VALUES (?,?,?,?,?)",
                                (operation_id, device_id, "completed", 1, json.dumps(record)))
                reason = "missing_history_execution_unknown"
            elif record["state"] == "accepted" and record.get("write_attempts") == 0:
                record.update(state="completed", outcome="not_sent", unresolved=False,
                              reason="recovery_cancelled_before_send", completed_at=now,
                              resolution="cancelled_before_send")
                excluded, reason = True, "durable_unsent_claim_cancelled"
            elif (record["state"] == "completed" and (not record["unresolved"] or record.get("recovery_fence"))
                  and record.get("outcome") in ("confirmed", "rejected", "not_sent")):
                excluded, reason = True, "terminal_execution_result"
                record["unresolved"] = False
            elif record.get("recovery_excludes_execution"):
                excluded, reason = True, "durable_unsent_claim_cancelled"
            else:
                reason = "possible_send_execution_quiescence_unproven"
                record["unresolved"] = True
            # Keep original outcome and resolution; this field fences automatic
            # acceptance as well as future send claims for the original UUID.
            record["recovery_fence"] = True
            record["recovery_excludes_execution"] = excluded
            record["recovery_last_request"] = recovery_id
            self._save_record(record)
            result = dict(contract_version=1, recovery_id=recovery_id, **request,
                          status="resolved" if excluded else "unresolved", reason=reason,
                          future_execution_excluded=excluded, historical_outcome=record.get("outcome"),
                          write_attempts=record.get("write_attempts"), recorded_at=now,
                          replacement_allowed=excluded, state_achievement="not_checked")
            self.db.execute("INSERT INTO operation_recoveries VALUES (?,?,?)",
                            (recovery_id, json.dumps(request), json.dumps(result)))
            self.db.commit()
            return result
        return self.call(write)
