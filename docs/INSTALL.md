# Install and operate Solar Inverter Cloud Bridge

This guide covers release **1.3.3** with
panel **0.31.1**. Starting in 1.3.3, templates using `settings_age_seconds` or
`observation_freshness.age_seconds` on number, select or time entities need to
migrate. Use `settings_available` or `observation_freshness.available` for
freshness decisions. For elapsed seconds, use the Bridge status API. Check the installed version
and tagged release notes before using newly documented features. The integration runs
inside Home Assistant Core. It does not require a Supervisor app, MQTT, or a separate
frontend plugin. The current target is Home Assistant Core 2026.10.4.

Read [Ports, collector protocols, and inverter profiles](PROTOCOLS_AND_PROFILES.md)
for the current support matrix. The reference binary and AT paths are maintained
in the integration's component directory in the GitHub source.

The [profile guide](PROFILE_EXPANSION.md) describes recognition and the implemented
settings. Installation is available through HACS or the
reviewed source tree. Collector communication runs locally without a vendor-cloud account.
The [named-model and family register](DEVICE_COMPATIBILITY.md) includes experimental
and unresolved devices with sources and transport qualifications. If the standard
read-only check fails, bounded recognition tries available families. Review the
proposal and preview before explicitly accepting it. Acceptance covers
readings and implemented writable settings together. There is no separate control
enable switch or mode selection. Acceptance itself sends no setting command.

## Install the local candidate

1. Keep a backup of an existing installation before replacing files.
2. Copy `custom_components/solar_inverter_bridge` from the reviewed source tree into
   your Home Assistant configuration directory. If using an explicitly published
   manual-install ZIP later, extract that same directory. Do not copy tests or private files.
3. Restart Home Assistant, then add **Solar Inverter Cloud Bridge** from
   **Settings → Devices & services → Add integration**.
4. The detected Home Assistant LAN subnet is prefilled as the allowed source.
   Review or narrow it to the collector's source IP or the router's source IP if it translates
   addresses. Comma-separated IPs and CIDR networks are supported. An empty list
   rejects new connections. If HA has no unambiguous LAN interface, no subnet is
   guessed. Network options can be edited later; saved choices are not overwritten.
5. Open **Inverters** in the sidebar and choose **Connect your first inverter**
   (or **Add inverter** when you already have one). Name the device. The configured
   allowed network is shown; expand the network option only to add a different source.
6. Continue to connection. If the collector is already listed, choose the highlighted
   **Use this connection** button. Otherwise, open Router setup. Configure local DNS and, if necessary,
   route its outgoing TCP ports **502, 18899 and 38899** to this Home Assistant. Select
   its new connection. Choosing **Use this connection** starts the read-only check
   automatically. Unknown profiles are presented for explicit review and acceptance.
7. Review the name and profile, then choose **Add inverter**. It starts in
   full control of implemented writable settings, with clock sync off. Router help and diagnostic tools remain
   available in expandable sections without interrupting the main setup sequence.

The bridge receives the collector's connection; it does not discover or reconfigure
your router. An inbound Internet port forward is not the local redirect required here.
Only one bridge may poll a physical collector. All three listeners recognize AT
and binary independently of the port. AT port 38899 keeps heartbeats but remains
passive for inverter reads/writes. Closing the secondary connection can cause
some collectors to reconnect both channels.

The Home Assistant server must expose the collector's listener port. All three
ports have bound on the test HAOS VM; partial failures are shown separately. Other container/network layouts still need
their own verification.

### Local callback and connection selection

The Connect step offers **Automatic**, **Local connection (UDP callback)** and
**Redirected cloud connection**. An IP is optional in Automatic: with an IP it
requests a local callback; without one it waits for an incoming redirected connection.
Callback requires the Wi-Fi collector's private IPv4 address. Existing installations
are not automatically switched to callback.

The default bootstrap sends `set>server=<HA IPv4>:8899;` to collector UDP 58899.
The collector then connects to HA over TCP. The callback does not subscribe to UDP
telemetry. Both reads and supported writes use the negotiated AT/binary TCP session.
Entering an IP does not by itself enable or disable settings.

The HA callback address must be a local HA interface address. TCP and UDP ports can
be overridden in Callback network settings. The source allowlist still applies,
and the observed TCP source must match the collector IP. Address-translating NAT
callback paths are not qualified by this implementation. Use redirected connection
setup for those paths.

A setup request has a 120-second connection window. Repeating a retained attempt ID does
not resend; a visible Retry connection action creates a new attempt. Attempt IDs
are bounded runtime state, unlike the durable IDs used for inverter writes.
Manual IDs are retained for ten minutes after creation or the first successful
admission. Later reconnects do not renew that retention window. For an enrolled
device with collection enabled, Bridge can replace its own pending callback on the
same route. When disconnected, it requests a callback as soon as eligible and
retries after 10, 30, 60 and then 120 seconds between attempts. A successful full
settings read over callback resets the backoff. These requests only ask the
collector to connect; they never repeat inverter commands.
A full-identity mismatch blocks automatic attempts for
that runtime. Review the collector identity rather than accepting a different device.
The connection preference is saved with the HA config entry after enrollment.

For an existing inverter, open **Inverters → your inverter → Connection → Change
connection**. Follow **Method → Address → Review → Result**. Choose Local callback
or Direct to Home Assistant; Automatic remains under Advanced in the method step.
Supply the addresses, review, then select **Save connection**. A direct connection
can retain the existing collector server or explicitly change it using the separate
address-write checks below. Closing the review does not save or connect anything.
You do not need to remove or enroll the inverter again:
its identity, entities, names and history are retained.

Saving waits for the current polling exchange and serializes with commands. An
unresolved operation must be resolved first. The selected channel becomes the sole
inverter I/O owner; other connected channels can remain heartbeat-only. Local callback
selects the configured source IP and TCP port and checks the same full collector
identity. Redirected mode selects a non-callback channel and still requires DNS/router
routing to this HA. By default, Automatic retains a usable owner and requests callback
when disconnected and an IP is provided. A saved preference or sent UDP request is not
proof of a working connection; check the active port and fresh readings.
The collector IP is retained when switching to a redirected connection and is not
used for callback until Local connection or Automatic with that IP is selected again.
Implemented setting writes work on AT and Binary EyeBond. Clock sync is implemented
for Protocol 4 (`modbus_protocol_4` and accepted `smg_4`) on both transports; other
profiles do not currently implement a clock setter. Restart Wi-Fi module uses an AT
command. A binary reset command is not implemented; this is not proof that the
hardware cannot reset. The connection step and Configuration page explain the
limitations and offer compatibility report collection.

For **Automatic → Address → Preferred transport in Automatic**, the default is
**Keep the working connection**. **Prefer Binary** can request a callback with a
saved collector IP while AT is still working, at most once every two minutes.
**Prefer AT** waits for an incoming AT connection. For the native Protocol 4
profile, after at least 30 seconds on the fallback and a successful settings
read, Bridge can verify the alternative between polls. It checks the collector,
profile and model before switching, skips busy or unresolved commands, and
requires fresh readings on the new channel. Other profiles do not switch a
working owner automatically. Local callback selects a path, not a forced dialect.

Open **Activity → Connection health → Connection history** to see the last 12
events. Download diagnostics for up to 256 per inverter, including callback
requests, owner changes, last binary transaction ID (TID) and recovery time to
fresh settings. `planned_tid_rotation` retires a session before an ID can be
reused. A timeout describes the missing reply, not the physical cause.

With **Collect readings** unchecked, saving only stores the connection preference
and does not send a callback. Enable collection to resume polling and automatic
callback attempts. An expired or failed attempt has an explicit **Retry connection**
action; browser reload does not resend it.

### Edit Cloud assignment

Open **Connection → Change connection → Direct to Home Assistant**, continue to
Address, and enable **Change the collector's server address**. This changes
the collector's persistent server address, not an inverter electrical parameter.
The Add wizard offers **Review Cloud assignment after adding**; enrollment itself
never writes the address.

1. Use **Read current address** to read the identified collector. The original return
   address is retained in the server's operation journal before the first write.
2. Enter the server hostname/IP and TCP port. The default suggestion is
   `homeassistant.local:18899`; **Use HA LAN IP** inserts the discovered HA LAN IP.
   Use a stable address. This is a collector port, not HA's web port 8123.
3. Select **Check address and collector**. The collector must reply, and a new local
   destination must resolve exclusively to this HA's interfaces and an active primary
   Bridge listener. Editing either field invalidates the check; checks expire after
   one minute. Resolution from HA does not prove that a collector supports mDNS `.local`.
4. Select **Review changes**. Read the connection-risk and recovery information,
   then acknowledge it and select
   **Save and apply address**. The backend checks the baseline and destination again,
   records the old address and sends one write. Only confirmed readback can advance
   to the separately recorded Apply command.
5. In Result, use **Check change result** to read the collector and journal. If you were using
   callback, **Use direct connection** selects the primary channel without rewriting
   the address. New-connection proof is separate from command acceptance. The screen
   does not automatically restart the collector or claim power-loss persistence.

If a response is lost, reload does not resend. A verified write can be continued
with **Apply verified address**; an unrecorded request can be explicitly retried with
its original ID. An uncertain operation must be checked first. **Accept current
address without resending** is an explicit, freshly read resolution of uncertainty,
not proof that Apply or a restart happened.

**Connection → Advanced & maintenance → Restore saved address** opens a review
of the original server-recorded address. The address step also offers **Use saved
return address**. Check and
acknowledge it before saving. This exact saved destination may resolve outside HA;
restoring it can resume vendor-cloud reporting and disconnect the primary HA channel.
Its DNS resolution is checked, but the external server's reachability is not verified.

If no management connection remains, HA cannot send the restore command. A previously
working IP-based callback or a verified local Bluetooth/AP server-setting interface
may provide a return path; neither is universal. Keep the original address outside
HA as well. A normal restart is not an undo, and factory-reset recovery is not assumed.
See the [endpoint protocol and qualification limits](PROTOCOLS_AND_PROFILES.md#collector-server-endpoint).

Callback may affect an existing vendor-cloud session depending on firmware. The
software uses a single inverter owner and does not run a parallel callback poller.
That ownership lock is local to one runtime; it cannot coordinate another HA or a
vendor cloud. On the reference Wi-Fi.DTU 8.50.12.3 / AT 1.11 collector, binary callback
readings and reversible display-setting writes were verified without redirecting DNS
to the callback receiver. A passive redirected connection plus active callback also
worked. Here, passive means TCP/heartbeats with collection disabled, not native
inverter polling or writes. Simultaneous command workflows on both connections
produced a preflight timeout and are not supported as a two-controller setup.
These tests used another Bridge as the redirected endpoint, not the vendor server.

Callback heartbeat scheduling is capped at 20 seconds to keep an otherwise idle
connection alive. This does not change TCP transaction deadlines. There is no
automatic callback-over-cloud priority switch in Automatic mode; choose Local
connection explicitly to select the callback path.
See the source repository's
[verification guide](https://github.com/jay0x/solar-inverter-cloud-bridge/blob/main/docs/verification/README.md)
for the hardware scope and timings of its documented candidate.

### Polling cadence

**Pause between polls, seconds** accepts whole seconds from **1 to 300**. The pause
starts after a completed telemetry cycle. A 10-second cycle with a 1-second pause
starts the next cycle about 11 seconds later, with possible scheduler delay. Polls
for one inverter never overlap and missed starts do not accumulate in a queue.
Existing saved values are retained; the API/storage key remains `poll_interval`.
Choose a cadence that also meets the sampling needs of any frequency-based
automation. A long pause or delayed readings can leave frequency stability
unavailable. The scheduler retries transient storage failures with bounded
backoff. Diagnostics show scheduler health separately from listener status.

Settings refresh
on the first poll of each connection, then at least 30 seconds apart (or the telemetry
interval if longer), and after writes or profile renewal. A skipped settings read
does not refresh its timestamp. Commands always read fresh identity/settings before
writing and independently read back afterward. Clock synchronization uses only a
new clock reading, not a cached clock value. TCP transaction timeouts are unchanged.

**Collect readings** is a per-inverter pause switch. Unchecking it stops regular
polling, automatic callback attempts and new inverter-setting writes. An exchange
already in progress may finish. Existing sockets may retain heartbeats. This does
not stop the physical inverter, remove its entities or delete Recorder history;
current telemetry is presented as unavailable while collection is paused. Use it
for maintenance or when another controller is responsible for polling.

### HACS and Marketplace installation

Solar Inverter Cloud Bridge is included in the default HACS catalog.

1. Open HACS and search for **Solar Inverter Cloud Bridge**.
2. Select the normal release **v1.3.3** (beta versions are not required), download
   **Solar Inverter Cloud Bridge**, and restart Home Assistant.
3. Add the integration and configure the collector as described above.

If it is missing after refreshing the catalog, use **Custom repositories** as a
fallback: add `https://github.com/jay0x/solar-inverter-cloud-bridge` with category
**Integration**, then follow the same download and setup steps.

Home Assistant 2026.11 Marketplace uses the same catalog. New entries may take time
to appear until its local catalog refreshes. HACS 2.0.5 on HA 2026.10.4 was checked;
the exact v1.0.0 release commit was also installed through Marketplace on HA 2026.11.2.

HACS installs the component directory from the repository; a custom release ZIP
is not required.
Home Assistant Core 2026.10.4 remains the tested minimum.

### Updating an installation

Use HACS to update the `solar_inverter_bridge` integration, then restart Home
Assistant. Keep its data directory and config entry. Device/entity IDs, names,
maintenance preferences, the ledger and Recorder history should remain intact.
Check that the collector reconnects and produces fresh readings after the update.

## Use the interface

- **Overview:** live solar power, battery charge, output load, operating mode and Recent changes.
- **Sensors:** current HA sensor values and native Recorder history.
- **Configuration:** clock sync, recovery, documented parameters, search, and
  inline editors. Each row has a name and one value. Click the value to edit;
  Apply appears only for a valid change. A lock identifies hardware read-only fields;
  an empty fixed-width slot keeps editable values aligned. Fields with undocumented
  manufacturer limits use a warning in the same slot.
- **Connection:** status, guided connection changes, collection options and collapsed maintenance.
- **Activity:** command-journal download, unresolved operation results, connection health and Diagnostics.

The home-card Configuration button opens configuration directly. The same local brand mark
is shown in the panel and Home Assistant's integration card.

For the full operation journal, open **Activity → Command journal → Download full
journal**. The JSON includes all retained Bridge operation records across inverters,
including pages beyond the first 200. It is not a raw TCP packet log and can contain
private setting values or collector addresses. **Overview → Full journal** links to
the same section. Packet evidence is collected separately in **Activity → Diagnostics
→ Reports**, with explicit raw-data inclusion when needed.

The UI uses Home Assistant theme colors and supports narrow mobile screens.
Drafts and pending request IDs survive a browser reload. Background status updates
do not replace an active input or dropdown, including inside HA's Shadow DOM.

Implemented writable settings are available by default, without a mode selector.
Only hardware read-only fields are classified as read-only. Known R/W fields with
undocumented manufacturer limits are editable with a warning. Their
register format and step are validated; the wire range is not a manufacturer
operating range. Known documented bounds and dependencies remain enforced.
All 51 Protocol 4 fields remain
visible. Unknown native values are not replaced with invented values. Fresh readings,
supported commands, accepted profile evidence and unresolved-operation checks still apply.

Changing a parameter creates a durable operation ID and waits for native readback.
If the observed baseline changed while you edited, the draft is kept and the request
is rejected. A validated Modbus write refusal (codes 1, 2 or 3) finishes as rejected
and unlocks control instead of becoming an indefinitely pending request.

After an uncertain response or mismatching readback, Bridge automatically checks
the actual setting by reading it. A match resolves the requested target. Otherwise,
**two consistent readings at least five seconds apart** automatically keep the actual
value and unlock control. The journal preserves the original failure and requested
value, alongside `auto_accepted_current_value` and the observed value. This does
not report the requested change as successful.

Read-only recovery runs every five seconds for up to one minute, independently of
the telemetry polling pause. If valid readings are still unavailable, recovery waits
and resumes when normal reads return. A restart also resumes read-only recovery.
Observed values and editable drafts remain visible; Apply becomes available when
recovery resolves the operation. **Check result** requests an additional read-only
check, and **Keep current value** remains available for explicit acceptance.
The page never automatically replays a write after reload or recovery. A repeated
operation ID only retrieves its saved result. Collector address/Apply operations
retain their separate explicit resolution workflow.

Clock sync is off by default, requires its own enable switch, and uses HA's local time zone.
It corrects any difference of **one minute or more**, including differences of several hours.
A shorter difference is ignored because reading the clock itself takes several seconds.
There is no upper limit. A later readback may resolve an
uncertain clock operation by comparing its expected elapsed time; it does not erase
the original uncertainty.

The actual clock target is recomputed after preflight and durably saved before
transmission. If it becomes stale while waiting for storage, it is not sent.
Readback accounts for elapsed time since the durable send intent and uses a
three-second tolerance independent of the polling pause. A long pause never makes
an unchanged or incorrect clock count as a confirmed correction.

### Implemented functions and unverified hardware

| Function | Available implementation | Access and evidence |
| --- | --- | --- |
| Profile setting writes | AT and Binary EyeBond, where the profile defines a setter | Available after read verification and profile acceptance; untested model/firmware is not a separate lock |
| Protocol 4 clock sync | Reference profile and accepted `smg_4`, AT and binary | Enable Automatic clock sync; binary clock tests use synthetic FC16/FC03 exchanges, not a physical clock-write qualification |
| Other profile clock setters | Not implemented | Observing a clock does not establish a setter; collect a report and protocol reference |
| Collector reset | AT command | Manual action and optional recovery; binary reset needs a defined command and implementation |
| Monitoring-only profile controls | No setters in the current map | Fields are not relabeled hardware read-only merely because a setter is missing |

Configuration keeps implemented controls available on hardware-unverified profiles
under the same identity, encoding, baseline and readback checks. The existing profile
acceptance explains inferred compatibility. Use **Collect compatibility report** to
share the model, firmware, action, result and an independent display reading. Reports
are not automatically uploaded. Do not reapply a write while its result is unresolved.

## Local incident black box and manual support reports

Open **Activity → Local incident black box**, or **Diagnostics: local incidents and
manual reports** in the compatibility tools. This works for recognized inverters as
well as bridge/pre-enrollment failures. Recording is enabled locally by default;
**Enable local incident recording → Save incident recording** can turn it off.
The save button is on its own row below the checkbox, including when no incidents
remain. **Saved state** shows whether recording is actually enabled on the server;
changing the checkbox alone creates an **Unsaved change** until Save is pressed.

The recorder observes existing communication only. It never starts polling, changes
a connection, tries an unknown command, repeats a write or uploads a report.
It keeps a rolling **60-second** prelude, then retains **10 seconds** after a failure.
Samples, counters and watches survive a Home Assistant restart. The rolling buffer
itself is memory-only. An interrupted or truncated sample is marked incomplete.

Repeated failures share a fingerprint and counters instead of generating an archive
each time. Per device/problem, up to three samples retain the first failure, recovery
and a changed structure or explicitly watched failure. An explicit watch replaces
the auxiliary sample, not the original first/recovery evidence. Limits are **32
device/problem groups**, **16 MiB serialized samples**, and **512 KiB / 2048 events**
in the rolling buffer. Database/WAL overhead is separate. Eviction and dropped-event
counters are visible. A storage failure is shown without recursively logging itself.

### Catch a rare failure

1. Choose **Catch next failure** and a duration of **1–24 hours**.
2. Continue using the inverter normally. A watch does not enable Collect readings
   or send test commands. It can capture the next fault while normal recording is off.
3. Return to Activity after the fault. The watch shows captured, expired or cancelled.
4. Open the incident and prepare a manual export.

### Share useful evidence without duplicate issues

Each card shows its fingerprint, occurrences, recovery count, retained samples and
local known-symptom guidance. An empty reply followed by a successful full poll is
a known recovered event; it does not raise a push notification. Unknown responses
and unrecovered failures remain visible. A successful poll does not resolve an
uncertain setting operation.

**Search existing GitHub issues** opens a fingerprint/code search only when clicked.
The bundled catalogue distinguishes known handled behavior, known symptoms and
unclassified incidents; it does not claim that a root cause or released fix is known
when it is not. If a matching issue exists, use it instead of creating duplicates.
Different firmware or a different result can justify a new sample in that issue.

**Download incident ZIP** is sanitized by default. For byte-level analysis, explicitly
select **Include raw protocol exchange in the next incident export**. Original bytes
may contain hardware identities or network settings. The choice resets after export
or page reload. Review the optional description and archive before manually sharing.
Nothing is sent to GitHub or a support service automatically. **Delete local evidence**
removes the selected stored group; previously downloaded files remain independent.

### Report successful compatibility or missing support

Use **User compatibility feedback** for the model, firmware and a specific feature
such as `telemetry`, `clock_sync`, or `setting.lcd_backlight`. Choose **Working**,
**Not working**, or **Unknown**, add a comment, and download the report. These are
user-reported results, not automatic hardware qualification. An unverified model
alone never raises a fault or prompts repeated reports. A function with no implemented
wire command needs a protocol reference or an authorized capture of the vendor's
tool; the recorder cannot discover that command by sending guesses.

The existing two-minute **Start collection / Download compatibility ZIP** tool is
still available for a deliberate live capture. Its in-memory result expires after
15 minutes; saved incident samples use the persistent bounds above instead.

## Remove an inverter

Open **Connection → Remove inverter** and confirm its name. This removes the saved
enrollment and bridge-owned HA entities, not the inverter's electrical settings.
Pending/uncertain operations must be resolved first. The operation journal remains
retained; the integration does not run a Recorder purge. HA's retention settings
continue to govern history. Adding the collector again requires a new read-only
check and creates a new bridge device ID with implemented controls available.

## Diagnostics

**Compatibility and discovery → Collect compatibility report** works from the
main page and every setup/device view, even before enrollment. Enter any known
model, firmware, original endpoint, symptom and optional display/app readings.
Start collection, reconnect the collector to capture startup, and analyze before
downloading the ZIP. No diagnostic write/reset is sent. Established devices reuse
polling; an unidentified known-family candidate gets bounded read-only verification.
The analyzer separates network, session, identity, payload and map evidence and
shows missing startup or truncated data. Copy the issue description with the package.

**Include raw protocol exchange** is an explicit export choice. Original bytes may
contain hardware identifiers or network settings; review before public sharing.
Without original chunks, unknown framing/identity failures may not be reproducible.
Collection lasts at most two minutes (4096 events / 4 MiB wire budget), with a
15-minute completed-trace retention. Nothing is automatically uploaded.
Advanced Auto/AT/Binary bootstrap preference applies only to new connections on
all ports. Use it for silent collectors; it does not prove a model or merge devices
sharing a NAT address. Per-port bind status is visible without starting collection.

Download diagnostics from Activity or the native HA integration page. Reports
include cached telemetry, decoded parameters and their named raw register values,
HA sensor states, channel roles, storage/queue limits, recent operation results,
and the last 32 timestamped issues with protocol context. They do not initiate new
device reads. Credentials, names, source addresses, identities, and raw frames are
omitted. Activity displays error times in Home Assistant's configured time zone.

## External actions

All actions require an active HA administrator context. A missing user ID does not
authorize a system caller. External clients can use a normal administrator token;
the bridge does not issue separate control keys or implement an automation engine.

- `solar_inverter_bridge.set_clock_sync`: `device_id`, `enabled`.
- `solar_inverter_bridge.apply_parameter`: `device_id`, `key`, `value`,
  `operation_id`; optional `expected_value` for baseline conflict detection.
- `solar_inverter_bridge.get_operation`: `device_id`, `operation_id`; read-only response.

Here `device_id` is the bridge enrollment UUID returned by its status/enrollment
API, not the Home Assistant device-registry ID. Supply one stable operation ID per
intent. Reusing it for a different device or payload is a conflict. Retrying the
same ID returns its record even if the collector is offline or permissions changed.

Equivalent admin WebSocket commands are under `solar_inverter_bridge/`:
`status`, `verify`, `enroll`, `set_clock_sync`, `apply`, `get_operation`,
`configure_network`, `set_collection`, `remove_device`, `diagnostics`,
`check_operation`, `accept_current_value`, and `compatibility`. The latter accepts
`action: start|stop|status|download`, optional description `metadata` and explicit
`include_raw` (default false); download returns a ZIP as base64 with its filename.
`configure_network` also accepts `bootstrap_preference: auto|at|binary`.
`apply` requires a caller-owned ID.
`get_operation` reads the journal; `check_operation` can perform read-only native
reconciliation for an uncertain result.

## Optional bounded recovery for external controllers

Bounded recovery is disabled by default. In **Settings > Devices & services >
Solar Inverter Cloud Bridge > Configure**, select the enrolled Bridge device IDs
and supported settings to authorize. Each selected setting applies to every selected
device. Clear both selections to disable the feature.

This explicitly accepts a residual risk: a previously uncertain command could still
execute late. After at least 60 seconds of native observation, a cooperating external
controller can obtain permission for one new command, valid for 60 seconds. The
controller must recalculate its goal; Bridge never automatically resends the old command.
An independent additional read is required to complete the recovery. The old history
remains unknown where it was unknown; elapsed time does not prove cancellation.

Changing the selection invalidates unused grants and observation windows. It does
not erase the journal, lift existing fences or cancel an already sent command.
Read-only completion of a previously confirmed replacement remains available.
Normal manual controls do not require this option and do not bypass unresolved barriers.

## Data, backup, and update

Saved enrollment, maintenance preferences, and operations live in
`solar_inverter_bridge/bridge.sqlite3` under the HA config directory. That file is
the authority for durable command state and the operation journal. Sensor history
belongs to Recorder. Display names and areas belong to Home Assistant's device
registry; renaming a device there does not require editing the bridge database.
The config entry stores allowed collector sources, an optional bootstrap preference,
per-device connection preferences, and the explicit bounded-recovery scope. Do not edit HA's `.storage`
files. A database that fails `quick_check` is not opened.

The ledger uses schema 5. Profile acceptance binds the device to the map/control
definitions, observed signature, transport and route. Changed evidence requires
a new read check and explicit acceptance. Policy changes increment a revision;
they never replay commands. Keep a consistent backup before an update. Software
that does not support the saved schema cannot use that database; replacing code
alone is not a database downgrade.

Home Assistant's backup platform calls this integration before and after copying
config. The bridge checkpoints its SQLite WAL and freezes its own writer for that
copy, so `bridge.sqlite3` and any sidecars in the archive are one checkpoint.
New bridge writes are refused with `storage_backup_in_progress` while the freeze
is held. An accepted operation that has not claimed send is finished as `not_sent`
and is not sent later. A possible send stays unresolved and is never replayed.
A stopped Core can still be copied manually, including WAL sidecars. Restore only
a mutually consistent checkpoint. An older database cannot preserve deduplication
for operations it never contained, and no backup restores physical inverter settings.

The current software limits are 16 saved devices, 100,000 retained operation IDs,
16 waiting/active command callers per device, 64 overall, and a 64-job DB queue.
UUIDs are not automatically deleted: reaching capacity refuses new writes but keeps
existing results. An administrator can download the journal in pages. That export
does not purge IDs. The panel warns at 80% of capacity. Identical faults are
persisted at most once a minute.

Removing an allowed source also disconnects its existing collector channels.
Limit sources to the intended collectors on a trusted network. Already transmitted
commands cannot be recalled. Preserve the journal and reconcile their results.
Local incident samples can contain original traffic even when a downloaded report
omits it. Disabling collection does not delete retained incidents. Browser storage
keeps drafts and pending requests, which may contain local addresses. Use **Clear
saved drafts** in Activity to remove drafts on this browser; pending requests are
retained for reconciliation. Completed results are read from the server journal.

## Updating an existing installation

Copy or download the reviewed source over the existing component, then restart
Home Assistant Core so Python changes load. A config-entry reload alone does not
reload Python modules. Enrollment IDs, entity overrides, polling preferences and
the operation ledger are retained. Existing devices remain on redirected connection
until an administrator explicitly saves another method.

After a HACS or manual update, also remove or replace stale precompressed siblings
such as `frontend/panel.js.gz` when their decompressed content differs from the new
source. Home Assistant can serve that sibling to browsers requesting gzip even though
the uncompressed file and its hash are current. Compare both uncompressed and
gzip-negotiated responses, as described in the testing guide. A browser reload or
version query string does not correct a stale compressed asset.

The panel highlights a save button only while its own section differs from the saved
values. **Save connection** and **Save collection settings** are independent: changing
the polling pause does not save the connection method.

## Evidence and remaining validation

Protocol 4/model 32771 has redirected-path and local-callback read evidence on the
reference ANENJI installation. Reversible display-setting writes were also verified
on both paths; electrical and schedule writes were not part of that acceptance.
Other model signatures are not automatically admitted. The 16-device test is synthetic,
not a claim of hardware validation for 16 installations. Loss of reply, cancellation,
and restart boundaries are tested with simulators.
Additional Modbus/PI30/PI18/G-ASCII profiles are source-derived
and simulator-tested, without new local hardware qualification. The original exact
gate remains 4/32771. Other profiles are offered after read-based recognition and
require explicit acceptance. The profile warning/acceptance covers implemented
source-defined controls, including on binary FC4. Protocol 4 clock sync is implemented
on both transports; binary collector reset remains unimplemented.

See `docs/verification/README.md` in the source repository for the dated evidence summary.
A 24-hour run on an unchanged candidate and broader hardware qualification remain
separate qualification work. A release number does not establish hardware support
for every source-derived profile or eliminate the documented intermittent timeouts.
Configure DNS and any necessary TCP routing using the
[bundled router guide](../custom_components/solar_inverter_bridge/frontend/routers.html),
also linked from Add inverter. See [DNS and routing](PROTOCOLS_AND_PROFILES.md#3-dns-and-routing).

The router guide now starts with an address form and generates copyable commands.
In **Connect the collector**, a prominent **Router setup** button opens that form.
The highlighted **Collector domains** section shows the shared domain catalog
before the DNS-server reminder. The guide displays **`*.eybond.com`** as an explicit
unchecked wildcard with six indented exact names. Enabling it disables those exact
choices; disabling it restores their selections. See [the domain reference](PROTOCOLS_AND_PROFILES.md#collector-domains)
for sources and protocol differences. Both pages use the same bundled JSON list.
Known HA interface addresses, gateway, resolver, and actual network mask are suggested;
unknown values require input. Choose DNS-only first, or add source-scoped TCP/DNS
interception when needed. You can leave the individual collector IP unknown and
use shared subnet rules. Select collector domains individually or use Select all.
The integration does not execute the generated router commands.
All router recipes match the selected source IP or subnet directly, without
source address-list aliases or split CIDR ranges. If DNS interception targets an
external resolver, its own queries bypass that redirect.

Interface/zone inputs are optional under Advanced: MikroTik/Linux use IP-scoped
rules when empty; OpenWrt/pfSense/OPNsense use standard `lan` with a visible note.
Override them for VLANs or nonstandard zones. Ensure the collector actually queries
the DNS server where these records are added. Set that resolver through DHCP or the
collector's network settings and reconnect, or use DNS interception when necessary.

Switching requires a new TCP session. Restart the collector's Wi-Fi module through
its app if available, or reconnect Wi-Fi; router restart affects other devices.
Reserve the collector's DHCP lease for IP-specific rules. With DNS-only or shared
subnet rules, changed IPs are less significant: Bridge recognizes native identity,
but the new address must still pass its allowlist.

## Native Home Assistant controls and recovery

The inverter tabs are **Overview**, **Sensors**, **Configuration**,
**Connection**, and **Activity**.

**Sensors** lists the device's real HA sensor names, entity IDs, current values,
and units. Select **History** to open HA's native entity dialog and Recorder graph.
Recorded data follows your Recorder inclusion and retention configuration. Offline
sensors can still show previously recorded data. Disabled entities without a live
HA state are marked as disabled. If Recorder is not loaded, **Details** opens
the entity dialog and the panel explains that history requires Recorder.

Profiles exposing grid voltage and frequency also provide **Grid frequency stability**
(`grid_frequency_stability`). This sensor evaluates a **50 Hz** AC input:

- The inclusive normal range is **49.7–50.3 Hz**, over a rolling **60-second** window.
- **Unstable** means at least **20% of observed time** lies outside that range;
  otherwise it is **Stable**. Exactly 20% is unstable. The calculation weights time,
  not the number of samples, and uses successful telemetry polls even if unchanged.
- **Collecting** lasts until at least 30 seconds and six observations are available.
  Until a full minute is available, the percentage uses the observed duration.
- **No input** requires a fresh zero input-voltage reading. Zero/missing frequency
  with positive voltage is invalid data, not evidence that the AC input is absent.
- Missing/invalid telemetry or a gap longer than 20 seconds makes the sensor
  **Unavailable**. A new valid reading after a gap starts a new collection window.
  Slow polling intervals may therefore prevent a classification.

The window ends at the latest successful observation; no synthetic samples are
added while waiting for the next poll. Attributes include observed duration, sample
count, out-of-range time/percentage, minimum, maximum, mean and standard deviation.
History belongs to Recorder; the live window starts over after a restart. This is
frequency quality, not a generator detector or a complete power-quality measurement.
It is a fixed 50 Hz assessment, not an automatic 50/60 Hz nominal-frequency selector.

On **Overview**, select a reading in **Live power** or **At a glance** to open the
same native HA history/details dialog; no separate History button is needed there.
The links follow the entity registry, including renamed sensors. Missing or disabled
sensors without an HA state remain noninteractive; existing unavailable sensor states
can still open recorded history. **At a glance → Diagnostics** includes the device's
diagnostic-category sensors, such as its inverter, DC and PV temperatures.

Configuration sections apply to every profile with implemented settings. Explicit
profile groups take precedence; remaining parameters are grouped by their purpose,
not by a different protocol's register ranges. The actual sections vary: Output,
Battery, Charging, Grid, Protection, System, Schedules, Generator and others appear
only where the profile has corresponding fields. Monitoring-only profiles do not
show empty sections. This presentation does not change profile acceptance or commands.

Open an inverter in the Bridge panel and select **Home Assistant entities** in its
header. The link opens that inverter's native HA device page, where its sensors and
controls are available for dashboards and automations. It is present on every
inverter tab.

The device page exposes select, number, and time entities for executable settings,
plus switches for automatic clock sync and Wi-Fi recovery. They share the panel's
executor, administrator checks, baseline validation and command journal. Values are
read back, not optimistically set. Supported controls need no unlock step. Missing
readings, unsupported transport writes or changed profile evidence can still make
controls unavailable. Inferred profiles require explicit profile acceptance; only
their own fields/entities are created. Maintenance preferences stay configurable;
the panel distinguishes missing commands from a temporarily unqualified session. Use the Bridge
panel to inspect all parameter readings even when editing is blocked.
Settings used as current evidence must belong to the current verified session and
remain within their TTL. A fresh single-field readback makes only that field current.
For a short collector interruption, native controls and Configuration retain their
last confirmed values and remain editable for up to **30 seconds**, within the
existing settings age limit. The panel shows **Reconnecting**; drafts are retained.
Apply can wait for connection recovery, then independently checks current settings
and your original baseline before sending. A changed baseline is rejected.
Longer outages, expired readings, pause, profile/policy changes and unresolved
operations still block controls. The recovery period does not extend on repeated
failed connections, and no uncertain write is automatically repeated.
After a confirmed command, the other controls retain their confirmed values while
the complete settings group is refreshed, also for at most 30 seconds. This is shown
as **Refreshing settings**, not as a connection loss. A preflight refusal, including
a changed baseline, keeps its successfully read observations. Strict freshness is
still separate from display availability.
Concurrent requests execute individually in queue order; repeated values are not
coalesced. Waiting for the executor, including the initial policy lookup, is
limited to 30 seconds. Ordinary requests have a separate 60-second limit to
start sending. Neither limit shortens a transaction after it starts. For ordinary setting
requests, a queue timeout, preflight read failure or changed baseline can produce
a durable **not sent** result with zero write attempts. The panel retains the draft;
an external controller can read this receipt and recalculate its goal. The same
operation ID never retries the request. An active duplicate, storage failure or
possibly sent command is not reclassified merely because a caller timed out.
Within that short recovery window, failed reads retry after a three-second pause;
the normal increasing backoff resumes afterward. A timed-out TCP session is closed
immediately, without waiting for the grace period to expire or rebooting the module.
In default **Auto** connection mode, Bridge first gives the previously working transport
and listener up to **20 seconds** to reconnect before allowing another path to take
over. This avoids switching between redirected AT and binary callback on a brief
interruption. Failed reconnects do not extend the wait. The alternate path is still
independently verified; a late old connection does not displace a connected owner.
Undocumented numeric bounds represent wire format only. The number entity for full
recovery uses 0 for that special value.
Hardware read-only fields are not writable controls. Date/time correction stays
with the existing automatic clock-sync feature.

Automatic Wi-Fi recovery is off by default. It may reset the connected module after
no complete readings for at least 5 minutes and three polling intervals, at most
once per hour. The attempt is saved before sending, including timeouts; the cooldown
survives HA restarts and re-enrollment of the same collector. It is paused while
polling is disabled and while commands remain unresolved.
It cannot send a reset to a disconnected module or fix a missing DNS route.
