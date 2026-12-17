# Verification and qualification

Software checks, installation acceptance and physical-device evidence are separate.
The commands below do not establish support for every inverter or firmware.
See the [testing guide](../development/testing.md) for reproducible checks.

## Version 1.3.3

- Fingerprint: `3c844ef691e55d4fdf986afb89b663671ef6ae0ded4dca3928640b3b048514c5`.
  Panel 0.31.1; operation schema 5.
- The HA regression reproduced age-only `state_changed` events on 1.3.2
  for number, select and time controls. It checks advancing and resetting
  observation age, a real value change, TTL expiry and live status ages.
  All 48 HA tests and 12 adapter and freshness tests passed locally.
- In a 24-hour reference observation, 48 controls produced 1,437 history
  transitions, including three value changes. An earlier 24-hour SQL count
  for those controls was 1,120,941 rows. The comparison is installation-specific
  and does not measure database file size. Output power history still contained
  samples in all 288 five-minute intervals.

## Version 1.3.2

- Fingerprint: `1f18b96fbcf6c86f0fbb8ed3a206e63d87d6b48b405c8886b17dc0f44d72dfb1`.
  Panel 0.31.1; operation schema 5.
- The browser regression reproduced a collapsed silent collector bootstrap
  editor on panel 0.31.0. On 0.31.1 it forces a status redraw after selection,
  verifies that the editor stays open with its draft intact, checks exactly one
  request on Save and confirms that a manually collapsed editor stays closed.
  Both browser suites and all 47 HA integration tests passed locally.

## Withdrawn release 1.3.1

- Fingerprint: `c66bddcc7ac2acbeb4713ab4726e8d561b731b4128f84da9d62c46357293b8a8`.
  Panel 0.31.0; operation schema 5.
- Loopback checks filled four passive slots, admitted an enrolled callback,
  rejected additional duplicates and read fresh settings with one owner.
  A short binary acknowledgment produced one write, an uncertain outcome
  and retained diagnostic evidence. Adapter checks distinguished empty,
  incomplete, extended, bad-CRC, negative and valid responses.
- Offline: 354 passed, one skipped and one loopback setup timeout. All eight
  pre-admission tests passed on rerun, including the affected case.
  HA integration: **47 passed**. Panel and router suites passed on a local copy.
  Reference installation verified the runtime fingerprint, retained outcomes,
  configuration and a single Binary callback owner with fresh settings.
  Prior capacity counters alone cannot identify the cause of an individual
  reconnect delay, and earlier malformed acknowledgments cannot be reconstructed
  without the original bytes.

## Previous source baseline 1.3.0

- Fingerprint: `5298b1998a467c67438214edcdd09b9c18be9fa56b867136fbd2ff74144fde45`.
  Panel 0.31.0; operation schema 5.
- Non-packaging offline suite on a verified local copy: **353 passed, 1 skipped**
  (354 tests, 258.823 seconds). HA integration: **47 passed**. Panel and router
  suites passed, including transport selection and connection history.
- Simulated recovery checks cover bounded callback retries, a lost fallback
  during probing, TID exhaustion and retained history, busy and unresolved
  commands, model mismatch, and handover to both Binary and AT. Loopback
  results do not establish device response times or continuous availability.
- Reference installation: verified changed file hashes, served panel, retained
  settings and registry, historical unknown result and single Binary callback
  owner. The first full settings read followed the callback request by 6.81 s.
  This startup observation does not qualify long-term reliability.

## Previous source baseline 1.2.0

- Fingerprint: `342065be1208faebf466c4c6d013bc6e7ca4e3642c9d5e0c8d2c96001c4ec56e`.
  Panel 0.30.0; operation schema 5.
- Non-packaging offline suite on a verified local copy: **347 passed, 1 skipped**
  (348 tests, 258.613 seconds). HA integration: **47 passed**. Panel and router
  suites passed, including the display of a superseded unknown result.
- Synthetic regressions cover order across delayed lookups and cancellation,
  queue admission, revoked and expired decisions, native sample identity, channel
  revocation, queued vs. executing storage jobs, scheduler recovery, backup
  cancellation, cross-runtime result retrieval and terminal recovery idempotence.
  External-adapter checks confirmed zero writes on two preflight refusals and
  cancellation immediately after a committed claim.
- Reference installation: verified changed files and runtime fingerprint,
  backup, configuration check, preserved entity IDs/options and historical
  unknown result, both HTTP asset encodings and restored polling. No hardware
  test writes were requested. This is not a long-duration stability test.

## Previous source baseline 1.1.1

- Fingerprint: `b0805510dbf6104e7edad7e86be5907a789fe6ab520327da6e5689b713c23f57`.
- Ordinary pre-admission refusals now retain zero-send receipts. Tests cover
  preflight timeouts, baseline conflicts, cancellation, restart, duplicate callers,
  queue limits, storage failures and preservation of historical unknown fences.
- HA integration suite: **46 passed**. Panel and router browser suites passed.
- Targeted pre-admission, control recovery and admission/claim cancellation suite:
  **22 passed**. Two simulated external-controller scenarios passed.
- Full offline suite: **338 passed, 1 skipped** (339 tests, 238.191 seconds).
  This run used a byte-identical copy of the runtime, tests and tools on a local
  filesystem, with unchanged timeouts and ResourceWarnings treated as errors.
  Earlier shared-filesystem runs encountered timer delays and timeouts; the
  underlying cause of those delays was not conclusively established.
- Reference-installation deployment verified the runtime fingerprint, schema 5,
  preserved entity IDs/options and restored native readings. No hardware test
  commands were sent; zero-send refusal behavior was verified in simulation.

## Previous source baseline 1.1.0

- Fingerprint: `0b3786727937ff2eccb06faae83b75d8a615b484ae2dc253490603cd7b84ff38`.
- Explicit config-entry device/setting scope replaces installation-specific code.
  Bounded recovery is disabled by default; the supported policy remains 60/1/60.
- Sixteen focused bounded-recovery tests passed, including disabled scope,
  revocation before send, disable/re-enable invalidation, retained result lookup
  and read-only completion after revocation.
- HA integration suite: **46 passed**, including option validation, persistence
  across reload, selected device/setting scope and live runtime revocation.
- Full non-packaging offline suite: **331 cases, 330 passed, one TCP502 skip**.
  Documentation and whitespace checks passed.
- Installation verification: runtime fingerprint and schema 5 matched; seven
  changed source files, a consistent stopped-Core data backup and prior code were
  verified. Explicit device/setting scope was saved and read back through the
  options flow. All entity IDs, maintenance preferences and inverter settings
  were preserved. The external controller returned to converged operation.
  No recovery grants or physical test commands were requested during installation.

## Previous source baseline 1.0.1

### Bounded recovery extension

- Candidate fingerprint:
  `7cd1dea254ab017456157c3833116f0f2fb749d42c84403c0d3140916ae3c6b0`.
- Offline: **327 cases, 326 passed, one TCP502 skip**. HA: **45 passed**.
- Twelve bounded-recovery tests cover native observation windows, session/policy
  changes, pause, expiration without renewal, single-use atomic admission, failed
  transactions, duplicate requests, lost replies, cancellation/late ACK, restart,
  forbidden retry chains, outside-scope parameters and confirmation before lifting
  the device-wide fence. Active bounded commands are visible in UUID diagnostics.
- WebSocket tests check argument binding, error responses and non-admin refusal.
  Documentation and whitespace checks passed.
- The candidate was installed with a consistent stopped-Core schema-4 data backup.
  Runtime fingerprint, schema 5, eight source-file hashes, all entity IDs and
  maintenance preferences were verified. Settings remained unchanged and fresh.
  UUID inspection returned the expected absent/unknown result. Mutating endpoint
  registration was checked through rejection of incomplete requests before handler
  execution. No live bounded recovery or physical test writes were performed.

### Strict recovery baseline

- UUID recovery candidate fingerprint:
  `9f07cfa1ea5e65edb8784437ea80c0b407c9a7f7dc68d3833fc98775a6f25e47`.
  Ledger schema 5; panel 0.29.0. Ten focused fencing tests and 44 HA integration
  tests passed. Full offline regression: 315 cases, 314 passed and one TCP502 skip.
  No live recovery was invoked.
  Coverage includes cancellation at the accept/claim boundary, missing queued IDs,
  lost replies, late ACKs, opposite replacement goals, restart/deduplication,
  foreign correlation, deleted history and transactional failure.

### Installed automatic-resolution baseline

- Integration **1.0.1**, panel **0.29.0**; ledger schema 4.
- Current component fingerprint:
  `dc80dfaa9db64a28100de5e87826bf5fa04bd7d5b284350d25d9a6854bd410aa`.
- Current offline suite: **305 cases, 304 passed, one TCP502 skip**; HA integration
  suite: **43 passed**. Endpoint coverage includes durable deduplication, timeout
  after effect, restart recovery, identity/route/baseline/DNS rejection, mismatched
  readback, owner replacement and the constrained binary management reply mapping.
- Recovery coverage checks bounded presentation grace without extending strict
  observation freshness, nonrenewing deadlines, policy/profile/transport barriers,
  expiry notifications, pre-send cancellation, fresh baseline conflicts, one-send
  deduplication and bounded three-second read backoff. HA tests verify native state
  and strict attributes; Chromium checks draft retention and expiry without replay.
- Command-cache coverage verifies that preflight refusals retain observed settings,
  confirmed writes retain other controls during refresh, and cancellation after send
  removes the live-command display exemption without clearing the unresolved barrier.
  Queue expiry is tested before execution, including a duplicate UUID with an existing
   durable record. Backup-time entity synchronization skips the frozen database.
- Automatic-resolution tests reproduce the OP1 24-to-69 refusal, validated Modbus
  negative acknowledgments on AT/binary paths, malformed/CRC replies and a readback
  exception after an acknowledged write. Only definitive write refusals close as
  `rejected`. Lost replies and mismatches accept consistent actual values without
  replay, including after restart and reconnection. Tests cover changing/invalid
  values, companion-register changes (including cache replacement during storage),
  five-second spacing and bounded recovery independent of a 300-second poll pause.
  HA verifies retained native values and restored admission; Chromium verifies
  retained drafts, focused-editor unlocking and honest failure/actual-value messages.
  These refusal and automatic-acceptance scenarios are simulated, not hardware
  fault-injection qualification.
- The automatic-resolution candidate was installed and read back on the reference
  installation. Runtime fingerprint and served JS/CSS hashes matched; all 86 existing
  entity IDs and maintenance preferences were retained. Settings were fresh, native
  controls available and unresolved count zero. No hardware writes or induced
  communication failures were used for this deployment check.
- Frequency classification tests cover inclusive 49.7/50.3 Hz boundaries, exactly 20%,
  time weighting rather than sample counts, rolling recovery, unchanged readings,
  invalid data, missing input, observation gaps and HA expiry notifications.
- On the preceding panel 0.28.0 reference build, a deliberate baseline conflict retained fresh
  settings and controls. A backlight change and restoration were both independently
  confirmed with one send each: 37 observation samples contained no unavailable
  native control or control-availability result. The frequency sensor reached
  `stable` with a complete 60-second window and 0% outside range. Existing entity IDs
  and maintenance preferences were preserved; served panel hashes matched the
  candidate for both identity and browser-style compression requests.
  This short check is not a long-duration connection reliability result.
- Automatic owner selection is covered in both AT/binary directions and with two
  loopback TCP paths: a 20-second preferred-path wait, immediate same-path return,
  no deadline extension on failed reconnects, bounded fallback, no late preemption,
  explicit policy precedence and deferred callback bootstrap while awaiting redirect.
   The preceding panel 0.28.0 build was read back on the active reference installation, with
  fresh telemetry/settings and no unresolved operations. Natural-outage validation
  of the preferred-path delay remains pending.
- Connection uses one column with Method/Address/Review/Result steps,
  compact collection controls and collapsed maintenance. Recent changes moved to
  Overview; its old settings shortcut and standalone collector-operation card were
  removed. Device Diagnostics and the full command journal are in Activity.
- Browser checks cover navigation/cancellation without writes, callback preferences,
  direct-address validation and consent, saved-address restoration, lost replies,
  reload without replay, explicit Apply continuation, escaping and responsive layouts.
  Check errors remain beside their action, survive refresh and clear on edit; mobile
  checks verify that the result is in view. Panel and router browser suites passed.
- Journal export was checked with 405 records over three pages. A live production
  export returned all 2,201 retained records over 12 pages. The export fixes its
  count from the first page and does not silently stop after the first 200 records.
- The preceding panel 0.26.0 build was installed on both reference installations.
  Backend deployment included preimages, ledger backups, source readback and Core
  validation/restart; later JS/CSS changes were applied without restarting the runtime.
  The test installation remained passive. Both installations matched the current
   preceding component fingerprint, including identity and compressed-request frontend responses.
- Live Chromium on both installations verified the one-column layout at
  360/390/768/1440 px and callback review without saving. On the active installation,
  a direct-address check read the collector and resolved a redirected hostname;
  Save remained gated by check and consent. Live browser validation sent no mutating
  commands. Production retained its address/preferences, fresh telemetry and zero
  unresolved operations. Physical endpoint-write qualification is listed separately below.
- Shareable diagnostics redact collector endpoint values. The administrator's
  maintenance journal intentionally retains the saved return address.

### Collector endpoint write and return

On the reference Wi-Fi.DTU firmware **8.50.12.3 / AT 1.11**:

The following hardware experiment used the preceding backend build
`d1b6e18d5b9605eab8a3c2f79ad26a317dd0af0d336184b75c35f6c59328feee`.
The editor build was subsequently checked with read-only live UI operations.

1. The original `dtu_ess.eybond.com,18899,TCP` endpoint was read through the primary
   AT channel and again through an identified binary callback on TCP8899.
2. A different EyeBond hostname, independently confirmed to resolve to the same
   local HA, was written through callback FC3 parameter 21 and read back through
   FC2. Apply parameter 29 was sent as a separate durable operation.
3. The alternate endpoint was read through a new primary AT session on TCP18899.
   After an accepted AT soft-restart command, another new primary session reported
   the same alternate endpoint, without another callback trigger.
4. The original endpoint was written/read back through the primary AT channel,
   applied, and checked on a new primary session after a second accepted soft restart.
5. Inverter collection was paused during endpoint mutation and restored afterward.
   A one-minute observation had an initial not-yet-refreshed sample followed by
   11 fresh samples, advancing telemetry timestamps and no unresolved operations.

The two endpoint writes and two apply commands each had one durable send attempt.
There were transient failed metadata reads around apply/reconnection; reads later
succeeded, without repeating the mutations. This is not evidence of uninterrupted
connectivity. The experiment establishes reported-address retention across the
tested software-restart sequence, not a complete collector power-loss test or a
guaranteed recovery path after an invalid destination. Both hostnames were locally
redirected: vendor-cloud availability and collector mDNS support were not tested.

### Overview and grouping qualification

- Previous Overview-only component fingerprint:
  `01304fc494b9c11264a1c9741fbea581fe2f5775a02bf6ac92fca01620550ead`.
- Offline suite: **264 cases, 263 passed, one TCP502 skip**. HA integration suite:
  **36 passed**. Panel/router browser suites and documentation/whitespace checks passed.
- Overview uses stable measurement keys to find real HA entity IDs, including renamed
  sensors. History/Details events work from readings, including existing unavailable
  states. Diagnostic-category sensors appear in At a glance; missing sensor states
  do not produce invented history targets. Home cards contain no nested buttons.
- Browser checks cover mouse and keyboard navigation, live-refresh focus retention,
  diagnostic readings and settings groups across low/high SMG, PI30/PI18, Deye and
  Hopewind. Text-to-action gaps and containment are measured at 360/390/768/1440 px
  in light/dark themes. The Overview Configuration action has a 16 px gap.
- All 24 catalog profiles and retained aliases were checked for grouping. Explicit
  groups are retained and semantic fallbacks replace address-range classification.
  Existing profile definition hashes were unchanged by this presentation-only change.
- Source deployment on the test HA **2026.11.2** retained all **85 registry entries**,
  preferences and profile acceptance. Core validation and compressed/uncompressed
  asset readback passed. Live Chromium opened actual HA history dialogs for PV power
  and temperature, rendered all three reference diagnostic sensors and measured
  a 16 px Configuration gap at all four viewport widths. No inverter actions were
  sent; test collection remained disabled.
- The same candidate was deployed and hash-verified on the production HA 2026.10.4
  instance, preserving its selected callback connection and all 85 registry entries,
  overrides and preferences. A roughly 90-second observation had 19/19 healthy
  sampled states, 22 new snapshots and no new polling errors. The active transport
  was binary TCP8899. Identity/gzip frontend responses matched the candidate.

## Release 1.0.0

- Integration **1.0.0**, panel **0.24.0**, ledger schema **4**, incident schema **1**.
- Test environment: Python **3.14.4**, Home Assistant fixtures **2026.10.4**.
- Component fingerprint:
  `c15bedcb59e4a6dfa71ee6bf1dfcddbf0cc10507d3680db5f37d546a938be867`.

| Check | Result / scope |
| --- | --- |
| Offline suite | 260 cases: 259 passed, one local TCP502 skip |
| HA integration suite | 36 passed |
| Browser suites | Panel and router-guide journeys, including incident recording/export and responsive layouts |
| Documentation | Local and planned-package links, language placement, license integrity and whitespace |

The release uses the same runtime and frontend implementation as the installed
component fingerprint `62b3e9e7ee073cf7e566d26cbb3f5f806357061a3820eb6933d5526fe921ae26`;
only the manifest version changes. Documentation is updated for normal release
installation. Hosted checks for the tagged commit are available in
[GitHub Actions](https://github.com/jay0x/solar-inverter-cloud-bridge/actions).

## Software coverage

- **Connection ownership:** callback admission checks source and full identity.
  Switching an existing enrollment preserves IDs and serializes with its I/O.
  A queued verification cannot send through a holder that lost ownership while
  waiting for its lock. Redirect with retained IP needs no callback listener.
- **Reconnect:** 100-cycle simulations keep automatic requests bounded. Old
  successful requests cannot extend each other's lifetime. Manual request IDs
  retain their bounded deduplication contract; waiting requests are not evicted.
- **Binary framing:** fixed callback management-route mapping, full-PN/native
  qualification, CRC/slave/TID/route checks, empty-read retries, idle heartbeat,
  unsolicited traffic and partial-frame boundaries. Writes are never replayed.
- **Durable controls:** current baseline and profile acceptance, one send claim,
  independent readback, possible-send uncertainty and reconciliation. All native
  controls and panel actions use the same executor and administrator checks.
- **Clock:** correction begins at 60 seconds with no upper drift limit. The
  readback tolerance is three seconds after elapsed-time adjustment, independent
  of polling pause. Synthetic FC16/ACK/FC03 cases exercise both Protocol 4 IDs,
  accepted nondefault routes, clock opt-in, stale bindings and unresolved barriers.
- **Freshness:** telemetry TTL is 60 seconds plus polling pause. Full settings and
  individual readbacks retain separate ages and current-session evidence. Settings
  expiry can update native entities even after telemetry has already expired.
- **Backup/lifecycle:** repeated real database freeze/unfreeze leaves polling alive;
  lifecycle tests cover unload/reload, cancellation and storage ownership.
- **Passive incidents:** prelude/tail capture, stable fingerprints, repeated-event
  counters, count/byte bounds, restart-safe watches, storage retry and cancelled
  initialization. Successful polling does not resolve uncertain commands.
- **Report integrity:** default exports omit wire bytes; explicit raw exports pass
  archive validation. Capture gaps isolate replay buffers and correlation, so
  disjoint fragments cannot fabricate a valid packet. Capture build is retained
  per sample independently of the exporting build.
- **UI:** focus/drafts survive refresh; save buttons highlight only changes; a
  saved recording preference is distinct from a checkbox draft. Tests cover disable,
  delete all incidents and re-enable, including empty lists. Raw opt-in resets,
  feedback remains user-reported, and GitHub links require a user action.

## Installation acceptance

The runtime and frontend were installed on HA 2026.10.4 test and production
instances before the manifest version was changed to 1.0.0. Source hashes, Core
configuration validation, retained IDs/preferences and compressed HTTP responses
were checked. Both retained **85 existing registry entries and overrides**.

With test collection disabled, a recording preference and one-hour watch survived
an integration reload. The watch was cancelled and the original preference restored.
A feedback archive passed validation. Live Chromium checked the incident tools,
raw-off default, saved/draft explanation and layouts at 360/390/1440 px without
inverter actions. An additional exact-candidate Marketplace installation check is
recorded in the GitHub release notes; source copying alone is not evidence of it.

A two-minute production AT observation produced 20 new snapshots and 25/25 healthy
sampled states, while two polling timeouts occurred between samples. The recorder
grouped them into one fingerprint with two occurrences, two retained samples and
two recovered occurrences. Sanitized and raw archives were downloaded, validated
and replayed. This demonstrates incident capture, not elimination of the timeout.

## Physical reference and scope

Reference: **ANENJI ANJ-11KW-48V-W-P**, native Protocol 4/model 32771, with
**Wi-Fi.DTU firmware 8.50.12.3 / AT 1.11**. Observed paths are redirected AT TCP18899
and binary callback TCP8899, bootstrapped by targeted UDP58899.

- Full collector identity, telemetry and settings were read on both paths.
- Reversible LCD backlight and return-home writes used operation IDs and independent
  readback. Original values were restored and checked using a fresh settings group.
- Passive redirected TCP plus active callback supported polling and a confirmed
  display-setting change/restoration. Passive means heartbeats with native collection
  disabled. The redirected endpoint was another Bridge, not a vendor cloud server.
- Simultaneous workflows on two independent controllers were unsuccessful: one
  timed out during preflight with zero native write frames while the other completed.
  Keep one active controller; locks are local to one runtime.
- A 20-second callback heartbeat schedule kept a passive connection alive through
  short comparison windows. This is not a 24-hour stability qualification.

### Original empty-FC4 capture — November 17, 2026

Build `87bd97d60df071459063c990d771bb065c08df30599c2adcf10b9f6018f57881`
retained 14,337 wire bytes and 2,880 events without drops during a two-minute
callback observation. One original request/reply/retry sequence was:

```text
TX  0060 0102 000a ff04 010300b80001042f
RX  0060 0102 0002 ff04
TX  0061 0102 000a ff04 010300b80001042f
RX  0061 0102 0009 ff04 0103020004b987
```

The eight-byte reply has matching TID 96, route 258/255 and function 4. Length 2
contains only address/function: there are no inverter bytes. After 202.4 ms, the
read of register 184 was retried with TID 97 on the same session. The reply arrived
after 183.5 ms, passed CRC/route/slave/function checks and returned protocol value 4.
The observation contained 27 complete binary snapshots and no binary session closure.

This confirms handling of that recorded empty response, not why the collector
returned it or the contents of earlier incidents known only from byte counters.

## Known limitations and open qualification

- Intermittent AT timeouts and occasional empty callback replies remain observed
  behavior. The physical causes and fixed-build long-term reliability need further
  investigation. Healthy sampled states can coexist with failures between samples.
- Additional profiles are source-derived and simulator-tested. Implemented controls
  are available after explicit profile acceptance; hardware qualification is narrower.
- Binary clock execution has synthetic coverage, not a dedicated physical clock-write
  acceptance result. Electrical/schedule effects were not tested by the display tests.
- Binary collector reset and clock setters outside Protocol 4 are not implemented.
  A permission switch cannot provide a missing wire command.
- Readback confirms a reported setting, not an independently measured physical effect.
- Backup freeze/copy/recovery tests do not establish a full Supervisor restore.
- Callback requires a local HA interface and preserved collector source IP.
  Address-translating NAT and arbitrary vendor-cloud concurrency remain unqualified.
- Router recipes have syntax/browser coverage, not comprehensive physical-router tests.

See the [compatibility register](../DEVICE_COMPATIBILITY.md) and
[profile matrix](../PROFILE_EXPANSION.md) for model-specific scope.
