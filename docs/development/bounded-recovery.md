# Bounded recovery extension v2

This extension implements an explicitly owner-approved **60-second observation,
one new attempt, 60-second grant** policy. It is not strict recovery v1 and does
not prove historical non-execution or exclude delayed device execution.

The extension is **disabled by default**, including upgrades without explicit options.
In Settings > Devices & services > Solar Inverter Cloud Bridge > Configure, select
enrolled Bridge device IDs and the settings authorized for those devices. Every
selected setting applies to every selected device. Clear both selections to disable.
The options are persisted through HA config entries (`bounded_recovery_devices`
and `bounded_recovery_keys`); there is no source-code device binding.

The supported policy is fixed at 60/1/60. The selectable absolute settings are:
`battery_protection_soc_ac`, `battery_recovery_soc_ac`,
`primary_output_priority`, `secondary_output_priority`, `primary_charging_priority`,
`secondary_charging_priority`, `secondary_output_start`, `secondary_output_stop`,
`secondary_charging_start`, `secondary_charging_stop`. Other devices, protection
settings, current limits, clock setters and collector/reset commands are excluded.
Selection only authorizes the recovery mechanism; normal profile and write checks
still apply. Changing either selection invalidates observation windows and unused
runtime grants, including disable/re-enable round trips. Use a new recovery UUID
and a full new observation window. Unchanged options do not reset observation.
Disabling does not erase fences, history or consumed grants. Saved command results
remain readable and read-only completion of a previously confirmed replacement
remains available. No software option cancels a command already sent to hardware.

## API

All three WebSocket endpoints require an administrator. The runtime service has
async methods with the same suffixes and argument names.

### `solar_inverter_bridge/observe_bounded_recovery`

Arguments: `device_id`, old `operation_id`, old `key`, old `value`, `recovery_id`,
`replacement_intent_id`. This is a **mutating recovery request** with native reads,
not an inspection endpoint. It first durably fences the old UUID. It waits for the
per-device command lock and refuses issuance while any tracked old caller remains.

Each call obtains a fresh native identity and complete settings read, not cached
evidence. Call again during observation. The response is `contract_version: 2`,
`status: observing`, `remaining_seconds`, `native_samples`, `recovery_id`.
At least two independent reads spanning 60 seconds on the same live verified
session/profile/identity/policy are required. Failed reads, disconnection observed
on the call, identity changes or session replacement restart the window.

After qualification, the durable response includes:

- `status: risk_authorized`, `permit_id` (equal to `recovery_id`);
- `device_id`, `old_operation_id`, `intent_id` (the replacement planning intent);
- `issued_at`, `expires_at`, `runtime_id`, `policy_revision`;
- `remaining_attempts: 1`, `allowed_keys`, `consumed_by: null`;
- `bounded_risk_accepted: true`, `future_execution_excluded: false`;
- original `historical_outcome`, `fence_state: held`.

Repeated calls never extend an existing permit. An unused permit may be superseded
only through a new recovery UUID and a new observation window. Once any permit for
the old operation is consumed, another cannot be issued. Recovering a replacement
command as a new bounded chain is also refused.

### `solar_inverter_bridge/apply_bounded_recovery`

Arguments: `device_id`, `permit_id`, `replacement_intent_id`, **new** `operation_id`,
current target `key`, `value`, and mandatory `expected_value`.

The external controller must re-evaluate its current goal, events and manual pause before calling.
This method does not restore the old target or change controller mode. If no change is
needed, send no command: let the unused grant expire. This does not lift the old fence;
a later required write needs a fresh grant/observation.

The executor uses normal identity, model, bounds/dependency, baseline and policy
checks. Only the matching old fence is excluded for this one command; unrelated
unresolved operations still block. Grant consumption and durable command admission
are one database transaction, before a possible send. Both wall-clock expiry and
a runtime monotonic deadline are checked; a changed session invalidates use.

Duplicate command UUIDs return their stored result without another send. Reusing the
grant for a different command UUID fails after consumption. A preflight refusal
before admission does not consume the grant. Cancellation/failure after admission
does consume it, even if a subsequent check proves no send.

Restart invalidates execution with an unused grant through its runtime binding.
After a new observation, a new recovery UUID may supersede an unused grant.
Consumed grants remain consumed across restart.

### `solar_inverter_bridge/complete_bounded_recovery`

Arguments: `device_id`, `permit_id`, replacement `operation_id`.

The replacement must be durably `confirmed` with no unresolved result. This method
performs an additional independent identity/value read. A mismatching value or
failed read retains the device-wide fence. The external controller should call only while that
replacement target remains the current appropriate goal.

On success the receipt is `completed_under_risk`, `fence_state: old_uuid_only`.
The original operation retains its historical outcome and permanent no-replay
fence, with `resolution: superseded_under_bounded_risk` and a link to the replacement.
Its device-wide unresolved barrier is lifted. Ordinary subsequent commands can then
pass normal checks. This is completion under the approved residual risk, **not**
`future_execution_excluded: true` or retrospective success of the missing UUID.
Repeated completion returns the stored receipt; there is never another write.
It works offline. A new strict recovery request cannot reopen the device-wide
barrier for a completed replacement. `already_resolved` from observation is
not a permit; return to normal journal reconciliation. A duplicate replacement
UUID can retrieve its committed record across a runtime change, but a new
execution cannot use another runtime's grant.

For in-process controllers only, `retire_unused_bounded(device_id, permit_id,
replacement_intent_id, operation_id)` atomically retires an unused grant when
the candidate has no record and consumption has not occurred. The response
must match the candidate and grant, `status=superseded_unused`, zero remaining
attempts and `consumed_by=null`. The old fence remains. Never reuse the retired
candidate ID. A new observation with a new recovery ID is required. Any consumed
permit or existing candidate requires journal reconciliation instead.

An uncertain/mismatching replacement cannot complete this path, even if ordinary
Bridge reconciliation later accepts its current value. The old fence remains.
No automatic second attempt is authorized. Event processing and reads must continue.

## Persistence and limitations

Schema 5 adds `bounded_permits` alongside strict recovery receipts. Issuance,
supersession, consumption and completion are retained. Use a consistent pre-migration
backup when upgrading from schema 4. Older code cannot open schema 5; a rollback
requires compatible code and data, with reconciliation of any intervening commands.

The 60-second window is a communication-health observation, not a firmware buffer
deadline. A delayed old command can still override the replacement after these
checks. The external controller must continue comparing fresh observations with its current goal;
this grant is neither an indefinite retry policy nor authorization for generator
relay actions, which belong to a separate executor.
