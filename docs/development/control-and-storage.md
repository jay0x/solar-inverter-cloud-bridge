# Control policy, durable operations, and storage

## Full control and effective availability

Implemented writable settings are available by default under one full-control
policy. Effective availability is determined by the field, transport, current
readings and profile acceptance.

All manual command interfaces require an active HA administrator context. A missing
user context does not authorize an external system caller. Native entities, services
and WebSocket commands share the same executor rather than separate write paths.

Execution requires a supported field/transport, fresh
current-session evidence, no unresolved operation, and a valid baseline. Inferred
profiles additionally require explicit permission bound to their definition digest,
observed signature and route. Read-only diagnostic probes never grant that permission.

Unknown manufacturer limits do not make an otherwise known R/W field hardware R/O.
It remains editable with a warning, exact scale/step checks and known dependencies.
For example, a documented 0.1 A step encodes 12.5 A as 125 without rounding. Unsigned
register bounds describe the wire format, not a recommended operating range. The
reference map's registers 605 and 636 are hardware read-only; register 643's zero
sentinel means full recovery rather than a zero-volt target.

## Command lifecycle

```text
in-memory request -> durable accepted intent -> durable send claim
  -> write/ACK -> independent readback -> completed
                      |
                      +-> uncertain / unresolved -> read-only reconciliation
```

- A caller-owned operation ID binds the device and immutable request. Repeating it
  returns the stored outcome, even offline or after a permission change; it never
  means "send again." Reusing it for another request is a conflict.
- Fresh identity/profile/settings and the caller's observed baseline are checked
  before sending. Policy revisions catch permission changes, including round trips.
- A possible send followed by timeout/disconnect/cancellation remains unresolved.
  A late ACK cannot answer another transaction. New writes on that device are blocked.
- Reconciliation reads current values, retains the original outcome and records
  its resolution separately. Matching requested values resolve as `readback_matched`.
  Two consistent fresh observations at least five seconds apart on the same verified
  session automatically resolve a different actual value as `auto_accepted_current_value`.
  This accepts the observed state; it does not claim that the request succeeded or
  that nothing was sent. An administrator may also explicitly keep a fresh value.
- Reconnect/restart never replays accepted work. Unsent work becomes `not_sent`;
  possible-send work remains unresolved. No backup restores physical inverter state.
- Readback confirms the reported parameter, not a physical transfer, charging effect,
  sound, relay movement or other hardware outcome.
- Ordinary setting requests reserve their turn before waiting for SQLite. The
  30-second queue budget includes the initial policy lookup. A separate 60-second
  default decision deadline limits the start of a write, not the reply/readback.
  Queue expiry returns `command_queue_timeout` before
  this caller enters execution. If its UUID already has a durable record, the API
  returns that record instead; expiry never reclassifies another caller's send.

Ordinary setting requests retain a terminal `not_sent`, `write_attempts: 0`
receipt when this executor observes a transport/validation refusal or cancellation
before durable admission. This includes failed preflight reads, stale baselines,
queue exhaustion and queue expiry. The runtime still raises the original exception;
the WebSocket adapter returns the saved operation through its existing error
reconciliation path. A journal lookup provides the durable receipt and repeating that UUID never
sends it. A recalculated request needs a new UUID.

This evidence is recorded at the execution boundary, not inferred from an absent
UUID. An existing record is never rewritten by this path, and a queued duplicate
cannot classify another live executor of the same UUID. Storage failures and the
admission/send boundary retain conservative handling. Historical unknown records
and fences remain unchanged. Automatic clock maintenance and the separately
versioned bounded-permit preflight path retain their existing behavior.

A live executor that proves cancellation after claim but before transmission
finishes the operation atomically as `not_sent`, zero attempts, preserving
`send_claimed_at`. A crash with merely a durable claim remains uncertain.
The worker can withdraw an expired queued job only before execution. Once
started, its caller waits for actual commit or rollback. Backup hooks await
late acquisition and release on cancellation. Poll and expiry schedulers have
separate health records and restart after transient errors.

### Trusted in-process controller interface

Resolve `entry.runtime_data["controller_v1"]` again after reload. `snapshot(device_id)`
returns cached native samples with `runtime_id`, `connection_generation`, `sequence`,
`observed_at`, `age_seconds`, per-field values and separate `parameters` freshness.
`admission_ready` is a preliminary check, never authority to bypass preflight.
Use `operation(device_id, operation_id)` to look up evidence. `apply(device_id,
key, value, operation_id, expected_value=..., deadline=..., guard=..., actor_name=...)`
requires an explicit baseline, an absolute `time.monotonic()` deadline and a
synchronous side-effect-free guard. It is restricted to the ten absolute setting
keys listed in [bounded recovery](bounded-recovery.md). This is a trusted internal
API, not a way to authorize a manual HA action. `recovery(method, device_id, ...)`
dispatches only the supported inspection, reconciliation and recovery methods.

Source-defined FC06/FC16 and PI30, PI30 MAX, PI18 and G-ASCII writes use these same boundaries.
There is no arbitrary register/ASCII command API. See the
[profile matrix](../PROFILE_EXPANSION.md) for implemented controls and opt-in behavior.

Masked writes durably retain the full read-modify-write word, including unrelated
bits. PI18 paired-voltage commands retain the exact command and both expected
readbacks; the nominal battery voltage is also checked when observed. Reconciliation
uses that saved plan rather than rebuilding a command from new settings. A target
match with a companion mismatch is not confirmation. Automatic acceptance of actual
values requires consistent observations of the relevant companion registers too;
the original mismatch outcome remains in the ledger. ACK alone is never success.
Device-queried current choices and documented voltage choices are checked after
fresh preflight; UI and native attributes show engineering units, not raw words.

PI30/PI30 MAX dialect replacement requires an explicit proposal and renewed
acceptance. Shared control IDs are retained, options refresh in place, and extra
measurement entities are added. No case-based write retry or automatic dialect
fallback is performed. Accepted-profile digests include the setting/telemetry grammars.

## Storage ownership and limits

| Owner | Data |
| --- | --- |
| Config-entry options | Allowed network sources and bootstrap preference |
| HA registries | Display names, areas, labels and entity overrides |
| Recorder | Measurement history and statistics |
| Bridge SQLite | Enrollment, policy revision, polling/maintenance preferences, operations, qualified routes, profile acceptance, removal markers and bounded issues |
| Memory | Current observations, generations, TIDs, futures, locks and bounded capture jobs |

The database is `solar_inverter_bridge/bridge.sqlite3` under the HA configuration
directory. A single worker owns its connection, with WAL and `synchronous=FULL`.

Config-entry options also store per-device connection preferences in
`collector_connections`. They contain private collector/callback addresses, not
write permissions. Callback reconnects are pinned to the ledger's collector identity.
Network bootstrap never replays an inverter setting command.
The administrator-only `set_connection` WebSocket command edits an existing device
under its command/stream ownership guards. Preferences persist through HA's
config-entry API; no direct `.storage` write or enrollment replacement is involved.
Connection attempt UUIDs are bounded runtime deduplication, not durable inverter
operation IDs. Collection pause uses the existing `enabled` field; the retained
`poll_interval` field now accepts whole seconds 1–300 and denotes a post-cycle pause.

Periodic settings reads are separated from telemetry: at least 30 seconds between
complete settings reads on the same session. Reconnect, profile renewal and writes
invalidate reuse. The settings observation timestamp is not advanced by telemetry
alone. Every command retains its own fresh identity/settings preflight and readback.
Panel status and native controls share `settings_freshness()`: only the current
verified session's full group or a fresh individual readback authorizes its observed
baseline. Individual readbacks do not renew the full group's clock/settings timestamp.
Settings expiry signals are independent of telemetry expiry. Native entities keep
unresolved checks in the executor and cache the barrier for presentation through
async synchronization, never blocking entity properties with SQLite I/O.

### Short collector recovery

After an observed working session, native controls and Configuration retain their
last confirmed values and editability for up to **30 seconds** during reconnection.
The settings cache must also remain within its existing age limit. The grace period
does not restart on repeated failed connections. Pausing, a policy/profile change,
changed transport, unresolved operations, and missing values retain their barriers.
Startup without an observed session does not get a grace period. A successful full
preflight updates the observed settings even when validation or a caller-baseline
check later refuses the request. Such refusals do not invalidate the observation.

An actual send invalidates strict group freshness, but retains confirmed controls
for up to 30 seconds while the next complete read refreshes the group. This is
`refreshing`, distinct from `recovering`. The target's independent readback updates
only that field; it does not refresh other fields or the group timestamp. Native
entities keep their observed values while a command is actively executing and expose
`command_active`; a second native admission is still blocked. During automatic
read-only recovery, observed native values and panel drafts remain visible.
`operation_recovery` is `checking` or `waiting_for_readback`; Apply is blocked only
until the operation is resolved. Ordinary read-only recovery never submits a
replacement write. The separately configured [bounded recovery extension](bounded-recovery.md)
can authorize one new externally planned command under explicitly accepted residual risk.

### Write rejection and automatic acceptance

A complete Modbus exception reply to the write itself, with validated slave,
function, CRC and framing, finishes as `rejected` for exception codes 1, 2 and 3.
Malformed replies, other exception codes and errors in the subsequent readback
remain uncertain. A readback exception must never reclassify an acknowledged write
as rejected. Duplicate operation IDs always return the durable record.

An uncertain/mismatching setting starts one read-only recovery worker per device.
It uses the same command and stream locks, attempts reads every five seconds,
and limits each active round to 60 seconds, independently of the telemetry pause.
Without valid readings it waits for normal polling/reconnection to resume recovery;
elapsed time alone never clears a barrier. Restarted unresolved settings resume
this process without replaying writes. New sessions, changed policy/profile,
invalid readings or changing values require a new observation pair. Running clocks
are compared with elapsed time; masked words and paired settings retain their
full-word/companion checks.

When automatically accepting actual state, the journal retains the requested value,
original outcome, observed value/time and separate resolution. The panel clearly
reports the unapplied/unconfirmed request and keeps its draft without resubmitting it.
Collector endpoint changes are excluded: their separate persistence/Apply protocol
still uses its explicit resolution mechanism.

`control_availability` and per-field `parameter_availability` describe this
presentation/admission grace (`available`, `recovering`, `refreshing`, `remaining_seconds`,
`blocked_reason`). `settings_freshness`, `settings_available`,
`settings_current_session` and `parameter_freshness` remain strict evidence;
they do not label a cached value as a current-session reading.
The panel shows **Reconnecting** and preserves drafts. Native states retain the
confirmed value and expose both control availability and strict observation attributes.

A manual Apply during recovery may wait before any durable send admission, within
the same bounded per-device command queue and recovery deadline. Normal connection
recovery continues; the waiting command does not create a second polling owner.
On a usable connection the executor independently checks current identity, policy,
unresolved work and the exact caller baseline before its one write. Expiry or
cancellation before admission sends nothing; a possible send is never retried.
Transport transaction deadlines, telemetry expiry and automatic maintenance are unchanged.
During this bounded recovery window, failed read cycles use a three-second backoff
instead of progressing to ten/thirty seconds. The failure counter is retained and
normal backoff resumes when the window expires. A timeout already closes its TCP
session immediately; recovery does not reset the collector or interrupt a write.

Default Automatic connection selection remembers the transport and listener of the last
successful full settings read. After losing that owner, a different path remains
passive for up to **20 seconds**, while the previous path may reconnect immediately.
Failed reconnects do not renew that deadline. After it expires an alternate path
may take ownership and must pass normal identity, route and settings checks.
A late return of the old path never preempts a connected owner. Explicit connection
changes clear this preference; explicit callback/redirect policies still take priority.
Startup without a successful reading has no preferred-path delay. While waiting
for a redirected path, automatic callback bootstrap is also deferred.

Automatic `preferred_transport` defaults to `last` (omitted in stored options).
An explicit `binary` or `at` channel can claim a vacant slot immediately.
With a working fallback, `prefer()` is limited to native `modbus_protocol_4`
without a profile acceptance. It requires a full settings read, a 30-second
minimum hold and an idle command slot. Both streams are locked during read-only
qualification. The service rechecks enrollment revision, owner, queue, unresolved
operations and connection policy before switching. It invalidates observations
and settings-session evidence. Qualification attempts have a 120-second cooldown.
The disconnected UDP backoff (10/30/60/120 seconds) is independent of the
120-second limit for probing alongside a working fallback.

Protocol 4 clock setters are implemented for `modbus_protocol_4` and accepted
`smg_4` on AT and binary. Clock readback permits three seconds of error after accounting
for elapsed time since send intent, independently of the 1–300-second polling pause.
The minimum correction threshold is a separate 60-second policy; no upper drift
limit prevents correcting a valid old clock. Binary collector reset is not implemented.
Failed integrity checks refuse startup. Do not edit HA-owned `.storage` files.

Current software bounds: 16 saved devices, 100,000 retained operation IDs, 16 queued/
active command callers per device, 64 overall and a 64-job database queue. UUIDs are
not automatically purged to bypass deduplication. Journal export is paginated.

The ledger uses schema 5. It stores qualified routes, definition-bound profile
acceptance and the full-control policy (`control_mode: full`). There is no public
mode-setting action or WebSocket command. Updates must preserve enrollment IDs,
maintenance preferences and unresolved operations. Database downgrades require a
compatible, consistent backup; unsupported schemas are rejected.
The optional incident recorder has additive schema-1 diagnostic tables on the same
worker. Its samples, recording preference and watches do not authorize writes or
alter operation outcomes. Counts are bounded independently of the command journal.
Changing a qualified route or permission increments policy revision. Same-profile
binding renewal is explicit and retains HA IDs; unresolved work blocks replacement.

## Backup and maintenance

### Collector endpoint maintenance API

The administrator-only `solar_inverter_bridge/collector_endpoint` WebSocket API
provides `state`, `read`, `prepare`, `prepare_restore`, `write`, `restore`, `apply`,
`check`, and `accept_current` actions. The Connection editor uses this same executor;
the Add wizard offers endpoint review after enrollment without an automatic write.

Only explicit `host,port,TCP` endpoint values are supported. Mutations require
`acknowledged: true`, an operation ID, the exact `expected_value`, and the observed
`expected_transport` / `expected_listener_port`. The target must resolve to local
HA IPv4 interfaces and its port must be a bound primary Bridge listener. Only the
exact original endpoint saved by the server's device-bound journal can use `restore`
with an external DNS destination; no browser-provided return address grants this
exception. `prepare_restore` applies the same provenance check. External reachability
is not claimed. Resolving a name from HA
does not establish that a collector supports the same DNS/mDNS resolution path.

Collector operations reuse the existing device/stream ownership locks, bounded
command admission, SQLite operation IDs, durable send claims and unresolved barrier.
`state` reads only the journal, including the first saved return address and latest
operation. `prepare` reads the collector and validates the destination without
creating an operation or sending a setter. The full collector identity is queried
again before accessing the endpoint. Each
`write` preserves the old endpoint and session context and requires independent
readback; it does not implicitly apply or restart. `apply` has a separate operation
ID and its successful result means command acceptance, not a new connection.
Neither action retries a possibly sent command. Paused inverter collection still
allows explicit collector maintenance through an existing management connection.

An uncertain endpoint write can be checked with `action: check` and its operation
ID. A matching fresh readback resolves that write while retaining its original
uncertain outcome. An uncertain apply is not cleared merely because the address
matches: applying, reconnecting, and persisting across restart are separate facts.
An explicitly acknowledged `accept_current` reads the current value again and records
the administrator's decision without rewriting the original uncertain outcome.
The ordinary inverter reconciliation and keep-current-value actions do not
interpret collector operations as inverter registers. Retain the management-capable
runtime while such operations remain unresolved; an old runtime cannot reconcile them.

AT uses `CLDSRVHOST1` and `INTPARA=29,1`; binary uses collector FC2/FC3 parameter
21 and a separate FC3 parameter 29 with value `1`. There is no arbitrary AT/FC3
write API, UART setter, or binary reset button. The existing AT restart action is
separate. See [hardware qualification](../verification/README.md#collector-endpoint-write-and-return).

### Database backup

The HA backup hook checkpoints WAL and freezes the bridge writer during copying.
The polling scheduler waits through the database freeze and resumes from fresh
enrollment data afterward; a temporary backup refusal must not terminate it.
New writes are refused during the freeze. Restore only a consistent ledger/sidecar
checkpoint; old code refuses a newer schema. The software freeze/copy/recovery
tests do not establish a completed Supervisor archive restore on hardware.

Optional clock sync and Wi-Fi recovery obey saved policy and transport capability.
Clock targets are recomputed after preflight and persisted before send. Automatic
recovery reserves an attempt durably before reset and retains its cooldown through
restart/re-enrollment. They are not part of diagnostic recognition and do not form
a user automation or energy-optimization engine. User-facing behavior is in
[installation and operation](../INSTALL.md).
