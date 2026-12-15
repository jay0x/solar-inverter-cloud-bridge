# Operation recovery contract v1

The administrator-only WebSocket API exposes `solar_inverter_bridge/inspect_operation`
and `solar_inverter_bridge/recover_operation`. Runtime clients can call the identically
named async service methods. Neither method sends inverter writes, resets or reads.

## Inspection

Input: `device_id`, `operation_id` (UUID), `key`, `value`.

The result includes `contract_version: 1`, `runtime_id`, `journal` (`present` or
`absent`), `record`, `absence_reason`, `historical_execution`, `callers` (current
runtime `queued`/`executing` observations) and `future_execution_excluded`.
This is a diagnostic snapshot, not an authorization to write. Caller tracking
does not survive restart and is explicitly scoped to `current_runtime_only`.
An absent record means `no_retained_record_history_unknown`, not zero sends.
Unavailable storage raises `recovery_error`; it never returns `journal: absent`.
Foreign device/key/value correlation also raises an error.

## Recovery

Input: inspection fields plus distinct UUIDs `recovery_id` and
`replacement_intent_id`. The latter links the recovery to the caller's next
planning intent; it is not a replacement hardware command or a reserved value.

The transaction stores an immutable receipt and fences the original operation:

- Durable `accepted` with zero send attempts: atomically cancel before send claim.
- Completed `confirmed`, `rejected` or `not_sent`: use the terminal execution result.
- Missing/deleted history: create an `unknown` tombstone, with unknown attempt count.
- Possible send, including a prior acceptance based only on observed state:
  return unresolved because execution quiescence has not been established.

The receipt contains `status` (`resolved`/`unresolved`), `reason`,
`future_execution_excluded`, `replacement_allowed`, `historical_outcome`,
`write_attempts`, `recorded_at`, correlation fields and `state_achievement: not_checked`.
`replacement_allowed` concerns this old intent only: the ordinary device, profile,
freshness, other-unresolved-operation and baseline checks still apply to every write.

An identical recovery UUID returns the identical receipt, even if execution has
since finished. Changed arguments produce `recovery_id_conflict`. A new recovery UUID
can assess new terminal evidence. A failed storage transaction authorizes nothing.
Request counts are bounded by the ledger's operation capacity; receipts are not
silently purged to make room.

The fence is checked by the send claim and duplicate apply path. Unknown fences
also retain the device-wide unresolved barrier; ordinary automatic reconciliation
and explicit keep-current cannot silently clear them. Late completion updates the
original execution evidence, but keeps this barrier until a new recovery assessment.
The history is retained, not relabeled as a successful replacement or zero-send.
Ordinary terminal results now have `completed_at`; older records are not backfilled
with fabricated completion times.

## Caller sequence

1. Inspect the correlated UUID. Do not equate transport/storage failure with absence.
2. Request recovery with a persisted recovery UUID and next-intent UUID.
3. If unresolved, continue processing events and reading observations while retaining
   the conflicting-write barrier. No timeout or current-value match grants permission.
4. If resolved, read fresh parameters, replan the latest goal, then create a new command
   UUID. Never automatically copy the old requested value into a replacement command.

This contract intentionally cannot clear an unknown historic send merely because
its UUID is absent. There is no protocol-specific device execution fence proving
that a previously buffered command cannot arrive later. Matching state is independent
of historical execution and is not checked by these APIs.

## Persistence

Ledger schema **5** adds `operation_recoveries` and durable operation fences. Migration
preserves existing operations. Schema-4 runtimes refuse schema 5: downgrading requires
a consistent pre-upgrade backup and explicit review of recovery fences. Do not drop
the new table or manually remove tombstones to force a downgrade.
