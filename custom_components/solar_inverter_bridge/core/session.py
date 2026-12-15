"""Collector TCP admission. Native polling starts only for an explicit saved device."""

import asyncio
import logging
from collections import Counter, deque
from datetime import datetime, timezone
import re
from time import monotonic
import uuid
import hashlib

from .identity import at_query, parse_at_identity, peer_allowed
from .drivers import fields_for
from .recovery import OperationRecoveryMixin
from .bounded_recovery import BoundedRecoveryMixin
from .executor import CommandQueueTimeout, ExecutorMixin, managed, settle

UNSPECIFIED = object()
CONTROL_RECOVERY_SECONDS = 30
COMMAND_QUEUE_SECONDS = 30
RECOVERY_SAMPLE_SECONDS = 5
RECOVERY_ACTIVE_SECONDS = 60
RECOVERY_TICK_SECONDS = 5


class CollectorService(ExecutorMixin, BoundedRecoveryMixin, OperationRecoveryMixin):
    def __init__(self, sources, storage, now=None, heartbeat_interval=None, bootstrap_preference="auto"):
        self.sources = tuple(sources)
        self.storage = storage
        self.runtime_id = str(uuid.uuid4())
        self.now = now or (lambda: datetime.now().replace(microsecond=0))
        self.servers = []
        self.candidates = {}
        self.connections = {}
        self.observation = None
        self.observations = {}
        self.frequency_stability = {}
        self._frequency_states = {}
        self.settings = {}
        self.settings_registers = {}
        self.parameter_readbacks = {}
        self.last_error = None
        self.last_error_at = None
        self.started_at = datetime.now(timezone.utc).isoformat()
        self.issues = deque(maxlen=32)
        self.reject_reasons = Counter()
        self.poll_cycles = Counter()
        self.poll_errors = Counter()
        self._planned_reconnect = {}
        self.poll_duration_ms = {}
        self.on_update = None
        self.transmitted = 0
        self.rejected = 0
        self.tasks = set()
        self._polled = {}
        self._poll_intervals = {}
        self._failures = {}
        self._healthy = {}
        self._next_poll = {}
        self._command_locks = {}
        self._turns = {}
        self._unloading = False
        self._shutdown = None
        self._loop_health = {}
        self._loop_tasks = {}
        self._samples = {}
        self._active_reconciles = {}
        self._commands = set()
        self._operation_callers = {}
        self._bounded_observations = {}
        self._bounded_sessions = {}
        self._bounded_deadlines = {}
        self._closing = False
        self._availability = {}
        self._queued = {}
        self.collection_enabled = {}
        self._polling = {}
        self._settings_observed = {}
        self._settings_sessions = {}
        self._parameter_observations = {}
        self._settings_availability = {}
        self._control_samples = {}
        self._control_recovery = {}
        self._control_refresh = {}
        self.active_writes = set()
        self._reconcile_tasks = {}
        self._reconcile_samples = {}
        self.operation_recovery = {}
        self._control_availability = {}
        self.settings_refresh_interval = 30
        self.settings_observed_at = {}
        self.native_identity = {}
        self._channels = {}
        self.auxiliary_ports = {38899}
        self.listeners = []
        self.bootstrap_preference = bootstrap_preference
        self._bootstrap_attempts = {}
        from .compatibility import CompatibilityCapture
        self.compatibility = CompatibilityCapture()
        from .incidents import IncidentRecorder
        self.incidents = IncidentRecorder(storage, on_update=self._notify)
        self._incident_devices = {}
        self._incident_last_context = {}
        self._source_salt = uuid.uuid4().bytes
        self._compatibility_tasks = set()
        self.profile_searches = {}
        self.profile_acceptances = {}
        self._profile_jobs = {}
        self.heartbeat_interval = 37 if heartbeat_interval is None else heartbeat_interval
        self.binary_heartbeat_interval = 60 if heartbeat_interval is None else heartbeat_interval
        self.module_info = {}
        self._started_monotonic = monotonic()
        self._reset_not_before = {}
        self._enrolled_monotonic = {}
        from .callback import CallbackConnections
        from .link_history import LinkHistory
        self.links = LinkHistory(storage)
        self.callback = CallbackConnections(self)
        self._listen_host = "0.0.0.0"

    def _command_lock(self, device_id):
        return self._command_locks.setdefault(device_id, asyncio.Lock())

    def configure_sources(self, sources):
        self.sources = tuple(sources)
        for channels in list(self._channels.values()):
            for holder in list(channels):
                if not peer_allowed(holder["source"], self.sources):
                    self._disconnect(holder, "source_revoked")
        self._notify()

    async def _bind_holder_route(self, device_id, holder):
        binary = holder.get("dialect") == "binary"
        adapter = holder["reader"]
        slave = getattr(adapter,"slave",1)
        route = {"transport": "binary" if binary else "at", "inner_slave": slave if type(slave) is int else 1,
                 "outer_code": adapter.route[0] if binary else None,
                 "outer_address": adapter.route[1] if binary else None}
        await self._durable(self.storage.bind_route, device_id, route)

    def set_bootstrap_preference(self, value):
        if value not in ("auto", "at", "binary"):
            raise ValueError("invalid_bootstrap_preference")
        if value != self.bootstrap_preference:
            self._bootstrap_attempts.clear()
        self.bootstrap_preference = value

    def restore_issues(self, records):
        self.issues.extend(records[-32:])
        if self.issues:
            self.last_error = self.issues[-1]["code"]
            self.last_error_at = self.issues[-1]["occurred_at"]

    def _incident_context(self, device_id=None, holder=None):
        context = dict(self._incident_last_context.get(device_id, {}))
        device = self._incident_devices.get(device_id, {})
        if holder is None and device:
            holder = self.connections.get(device["collector_sha256"])
        context.update(device_id=device_id, profile_id=device.get("profile_id", context.get("profile_id", "unknown")))
        if holder is not None:
            context.update(transport=holder.get("dialect", "unknown"), session=holder.get("session_ref"))
            module = self.module_info.get(holder.get("identity_sha256")) or {}
            context.update(firmware=module.get("firmware_version"), collector_model=module.get("module_type"))
        if device_id in self.native_identity:
            context["model_code"] = self.native_identity[device_id].get("model_code")
        return context

    async def record_issue(self, error, device_id=None, stage="runtime", parameter=None):
        if device_id is not None and stage in ("poll", "settings_read"):
            self.poll_errors[device_id] += 1
        from .storage import StorageError
        detail = str(error)
        code = detail if re.fullmatch(r"[a-z][a-z0-9_]{0,80}", detail) else type(error).__name__
        record = {"occurred_at": datetime.now(timezone.utc).isoformat(), "runtime_id": self.runtime_id,
                  "device_id": device_id, "stage": stage, "code": code}
        if parameter is not None:
            record["parameter"] = parameter
        for key in ("register_address", "register_count", "function", "exception_code", "protocol_number", "model_code", "elapsed_ms", "received_bytes",
                    "ack_length", "ack_expected_length", "ack_tid"):
            value = getattr(error, key, None)
            if isinstance(value, int):
                record[key] = value
        payload_hex = getattr(error, "payload_hex", None)
        if isinstance(payload_hex, str) and re.fullmatch(r"[0-9a-f]{2,64}", payload_hex):
            record["payload_hex"] = payload_hex
        if code not in ("clock_correction_not_required", "automatic_collector_reset_attempted", "storage_backup_in_progress"):
            self.incidents.record_issue(record, self._incident_context(device_id))
        persisted = record
        if self.storage is not None:
            try:
                persisted = await asyncio.to_thread(self.storage.record_diagnostic, record)
            except StorageError:
                # The in-memory event survives even when the original fault is disk I/O.
                persisted = record
        if persisted is None:
            return
        if (self.issues and persisted.get("repeat_count")
                and self.issues[-1].get("occurred_at") == persisted.get("occurred_at")
                and self.issues[-1].get("code") == persisted.get("code")):
            self.issues[-1] = persisted
        else:
            self.issues.append(persisted)
        self.last_error, self.last_error_at = persisted["code"], persisted.get("last_seen_at") or persisted["occurred_at"]

    def _connected(self, holder):
        return (holder is not None and not self._closing
                and not holder["closed"].is_set() and not holder["writer"].is_closing()
                and not holder["reader"].at_eof()
                and self.connections.get(holder["identity_sha256"]) is holder)

    @staticmethod
    def _binary_frame_aligned(holder, error):
        """A complete binary envelope was consumed; the TCP stream is still aligned."""
        return (holder is not None and holder.get("dialect") == "binary"
                and isinstance(error, ValueError) and not holder["writer"].is_closing()
                and str(error) in ("binary_empty_inverter_reply", "incomplete_or_extra_inner_frame",
                                   "unexpected_slave_or_transport", "unexpected_function_or_transport",
                                   "unexpected_byte_count", "crc_mismatch", "extra_inner_exception_bytes"))

    def _link_lost(self, holder, reason=None):
        if not holder.pop("was_owner", False):
            return
        adapter = holder["reader"]
        failure = getattr(adapter, "_failed", None)
        if getattr(adapter, "_closing_reason", None) == "planned_tid_rotation":
            reason = "planned_tid_rotation"
        elif self._closing:
            reason = "runtime_stopping"
        elif failure and not isinstance(failure, asyncio.CancelledError):
            reason = "binary_reader_" + type(failure).__name__
        device_id = self.callback.identities.get(holder["identity_sha256"])
        self.links.record(device_id, "owner_lost", holder, reason=reason or "peer_closed")

    def _select_owner(self, holder, reason):
        key = holder["identity_sha256"]
        old = self.connections.get(key)
        if old is not None and old is not holder:
            self._link_lost(old, "owner_changed")
        self.connections[key] = self.candidates[key] = holder
        holder.update(was_owner=True, owner_since=monotonic(), settings_ready=False)
        self.links.record(self.callback.identities.get(key), "owner_selected", holder, reason=reason)

    def _disconnect(self, holder, reason="owner_disconnected"):
        self._link_lost(holder, reason)
        self._begin_control_recovery(holder)
        holder["closed"].set()
        adapter = holder["reader"]
        if hasattr(adapter, "_closing_reason"):
            adapter._closing_reason = adapter._closing_reason or "owner_disconnected"
        holder["writer"].close()

    async def _send_heartbeat(self, holder):
        wire = getattr(holder["reader"], "wire", holder["reader"])
        wire.origin = "heartbeat"
        if holder.get("dialect") == "binary":
            try:
                await holder["reader"].heartbeat()
            except (ValueError, ConnectionError, TimeoutError):
                holder["reader"].counters["heartbeat_failures"] += 1
                holder["emit"]("heartbeat_failed")
                raise
            holder["heartbeat_at"] = datetime.now(timezone.utc).isoformat()
            return
        from .exchange import exchange_at
        from .identity import HEARTBEAT_QUERY, parse_at_response
        reply = await exchange_at(holder["reader"], holder["writer"], HEARTBEAT_QUERY)
        if parse_at_response(reply, "HTBT") is None:
            raise ConnectionError("heartbeat_rejected")
        holder["heartbeat_at"] = datetime.now(timezone.utc).isoformat()

    async def _at_values(self, holder, queries):
        from .exchange import exchange_at
        from .identity import parse_at_response
        values = {}
        for key, query in queries:
            name = query.split(b"?", 1)[0].decode().removeprefix("AT+")
            reply = await exchange_at(holder["reader"], holder["writer"], query)
            value = parse_at_response(reply, name)
            if value is None:
                raise ConnectionError("collector_at_rejected")
            values[key] = value
        return values

    @managed
    async def read_module_info(self, device_id):
        """Read collector identity fields. This never writes module configuration."""
        from .identity import MODULE_QUERIES
        device = await asyncio.to_thread(self.storage.device, device_id)
        if device is None:
            raise ValueError("device_missing")
        holder = self.connections.get(device["collector_sha256"])
        if not self._connected(holder):
            raise ConnectionError("collector_not_connected")
        async with self._command_slot(device_id):
            async with holder["lock"]:
                if not self._connected(holder):
                    raise ConnectionError("collector_not_connected")
                wire = getattr(holder["reader"], "wire", holder["reader"])
                wire.origin = "manual_metadata_read"
                try:
                    if holder.get("dialect") == "binary":
                        values = {}
                        for parameter, name in ((5, "firmware_version"), (6, "hardware_version")):
                            data = await holder["reader"].query(parameter)
                            values[name] = data.rstrip(b"\x00").decode("ascii", errors="replace")[:80]
                    else:
                        values = await self._at_values(holder, MODULE_QUERIES)
                except BaseException:
                    self._disconnect(holder)
                    raise
        values["read_at"] = datetime.now(timezone.utc).isoformat()
        self.module_info[device["collector_sha256"]] = values
        self._notify()
        return values

    def _reset_due(self, device):
        holder = self.connections.get(device["collector_sha256"])
        if holder is not None and not holder.get("capabilities", {}).get("module_reset", True):
            return False
        if not device.get("auto_reset") or not device["enabled"]:
            return False
        if monotonic() < self._reset_not_before.get(device["collector_sha256"], 0):
            return False
        observed = self.observations.get(device["device_id"])
        last_data = observed.observed_monotonic if observed is not None else self._started_monotonic
        baseline = max(last_data, self._started_monotonic, self._enrolled_monotonic.get(device["device_id"], 0))
        return monotonic() - baseline >= max(300, 3 * device["poll_interval"])

    @managed
    async def reset_collector(self, device_id, *, automatic=False):
        """Reboot the Wi-Fi module. This does not write inverter registers."""
        from .exchange import exchange_at
        from .identity import RESET_COMMAND, parse_at_response
        device = await asyncio.to_thread(self.storage.device, device_id)
        if device is None:
            raise ValueError("device_missing")
        if await asyncio.to_thread(self.storage.has_unresolved, device_id):
            raise ValueError("device_busy_or_unresolved")
        holder = self.connections.get(device["collector_sha256"])
        if not self._connected(holder):
            raise ConnectionError("collector_not_connected")
        if not holder.get("capabilities", {}).get("module_reset", True):
            raise ValueError("transport_reset_unsupported")
        async with self._command_slot(device_id):
            async with holder["lock"]:
                if not self._connected(holder):
                    raise ConnectionError("collector_not_connected")
                current = await asyncio.to_thread(self.storage.device, device_id)
                if automatic and (current is None or not self._reset_due(current)):
                    return {"reset": "skipped"}
                if not await self._durable(self.storage.reserve_collector_reset, device_id, automatic=automatic):
                    return {"reset": "skipped"}
                if not self._connected(holder) or self._unloading:
                    raise ConnectionError("collector_session_changed")
                self._reset_not_before[device["collector_sha256"]] = monotonic() + 3600
                wire = getattr(holder["reader"], "wire", holder["reader"])
                wire.origin = "automatic_maintenance" if automatic else "manual_command"
                try:
                    reply = await exchange_at(holder["reader"], holder["writer"], RESET_COMMAND, timeout=3)
                except (asyncio.TimeoutError, asyncio.IncompleteReadError, ConnectionError):
                    reply = b""
                finally:
                    # A late AT response must not enter a later Modbus exchange.
                    self._disconnect(holder)
                accepted = reply == b"" or parse_at_response(reply, "RESET") is not None
                if automatic:
                    await self.record_issue("automatic_collector_reset_attempted", device_id, "recovery")
        self._disconnect(holder)
        self._notify()
        if not accepted:
            raise ConnectionError("collector_reset_rejected")
        return {"reset": "accepted" if reply else "uncertain"}

    async def _durable(self, function, *args, **kwargs):
        """Wait for a cancelled DB call to settle before releasing its owner lock."""
        return await settle(asyncio.to_thread(function, *args, **kwargs))

    async def start(self, host="127.0.0.1", ports=(0,)):
        self._listen_host = host
        if self.storage is not None:
            devices = await asyncio.to_thread(self.storage.list_devices)
            self.callback.identities = {d["collector_sha256"]: d["device_id"] for d in devices}
            self._incident_devices = {d["device_id"]: d for d in devices}
            await self.links.load(devices)
        await self.incidents.start()
        try:
            for port in ports:
                state = {"requested_port": port, "bound": False}
                self.listeners.append(state)
                try:
                    server = await asyncio.start_server(self._accept, host, port, limit=8192)
                except OSError as error:
                    state.update(error=type(error).__name__, errno=error.errno)
                    self.compatibility.emit("listener_failed", **state)
                    continue
                self.servers.append(server)
                state.update(bound=True, port=server.sockets[0].getsockname()[1])
                self.compatibility.emit("listener_bound", **state)
            if not self.servers:
                raise OSError("all_collector_ports_unavailable")
        except BaseException:
            await self.close()
            raise
        for name, run in (("poll", self._poll_loop), ("expiry", self._expiry_loop)):
            self._loop_health[name] = {"failures": 0, "last_error": None, "last_success": None}
            task = asyncio.create_task(self._supervise(name, run), name=f"bridge-{name}")
            self._loop_tasks[name] = task
            self.tasks.add(task)
        if self.storage is not None:
            for device in devices:
                if device["enabled"] and await asyncio.to_thread(self.storage.has_unresolved, device["device_id"]):
                    self._schedule_reconciliation(device["device_id"])
        return tuple(server.sockets[0].getsockname() for server in self.servers)

    async def close(self):
        self._closing = True
        if self._shutdown is None:
            self._shutdown = asyncio.create_task(self._close())
        await settle(self._shutdown)

    async def _close(self):
        async with self.callback.lock:
            for server in self.servers:
                server.close()
        # Finish possible-send bookkeeping while the storage worker still exists.
        commands = list(self._commands)
        for task in commands:
            task.cancel()
        if commands:
            await asyncio.gather(*commands, return_exceptions=True)
        for holder in list(self.connections.values()):
            holder["closed"].set()
        for task in list(self.tasks):
            task.cancel()
        if self.tasks:
            await asyncio.gather(*self.tasks, return_exceptions=True)
        for server in self.servers:
            server.close()
        for server in self.servers:
            await server.wait_closed()
        self.servers.clear()
        await self.links.close()
        try:
            await self.incidents.close()
        except Exception as error:
            # Diagnostics must not prevent network/storage shutdown.
            import logging
            logging.getLogger(__name__).warning("Incident flush during shutdown failed: %s", type(error).__name__)

    async def _accept(self, reader, writer):
        if self._closing or len(self.tasks) >= 80:
            self.rejected += 1
            self.reject_reasons["capacity"] += 1
            writer.close()
            await writer.wait_closed()
            return
        peer = writer.get_extra_info("peername")
        address = peer[0] if peer else ""
        session_ref = str(uuid.uuid4())
        port = writer.get_extra_info("sockname")[1]
        source_ref = "source_" + hashlib.sha256(self._source_salt + address.encode()).hexdigest()[:12]
        incident_identity = None
        incident_dialect = "unknown"

        def emit(kind, **fields):
            if kind == "wire" and fields.get("direction") == "tx":
                self.transmitted += len(fields.get("data", b""))
            self.compatibility.emit(kind, session=session_ref, listener_port=port, source_ref=source_ref, **fields)
            device_id = self.callback.identities.get(incident_identity)
            context = self._incident_context(device_id)
            context.update(session=session_ref, transport=incident_dialect)
            if device_id:
                self._incident_last_context[device_id] = context
            self.incidents.observe(kind, session=session_ref, device_id=device_id, listener_port=port, source_ref=source_ref, **fields)
            if kind in ("empty_inverter_reply", "wrong_route", "unexpected_function", "inner_payload_rejected"):
                record = {"code": kind, "stage": "transport", **{k: v for k, v in fields.items()
                          if k in ("function", "register_address", "register_count", "exception_code", "payload_length", "payload_kind")}}
                self.incidents.record_issue(record, context)
            elif kind in ("admission_failed", "binary_reader_failed"):
                self.incidents.record_issue({"code": fields.get("code", kind), "stage": "admission"}, context)

        emit("tcp_received")
        try:
            if not peer_allowed(address, self.sources):
                self.rejected += 1
                self.reject_reasons["source_not_allowed"] += 1
                emit("source_rejected")
                writer.close()
                await writer.wait_closed()
                return
        except ValueError:
            self.rejected += 1
            self.reject_reasons["invalid_network_options"] += 1
            writer.close()
            await writer.wait_closed()
            return
        task = asyncio.current_task()
        self.tasks.add(task)
        try:
            from .transport import ATTransport, BinaryTransport, detect, CALLBACK_HEARTBEAT_INTERVAL
            wire = ATTransport(reader, writer, emit)
            attempt_key = (address, port)
            attempts, since = self._bootstrap_attempts.get(attempt_key, (set(), monotonic()))
            if monotonic() - since > 600:
                attempts, since = set(), monotonic()
            hint = "binary" if port == 502 or port in self.callback.ports else "at"
            if hint in attempts:
                hint = "at" if hint == "binary" else "binary"
            async with asyncio.timeout(15):
                dialect, basis = await detect(wire, self.bootstrap_preference, hint)
                incident_dialect = dialect
                if basis == "silent_bootstrap_hint":
                    if len(attempts) >= 2:
                        emit("bootstrap_exhausted", shared_source_ambiguity=True)
                        raise ValueError("bootstrap_exhausted")
                    attempts.add(dialect)
                    if len(self._bootstrap_attempts) >= 256:
                        self._bootstrap_attempts.pop(next(iter(self._bootstrap_attempts)))
                    self._bootstrap_attempts[attempt_key] = (attempts, since)
                emit("dialect_selected", dialect=dialect, basis=basis)
                transport = BinaryTransport(wire, callback_connection=port in self.callback.ports) if dialect == "binary" else wire
                identity = await transport.identify()
                if not peer_allowed(address, self.sources) or self._closing:
                    raise ValueError("source_not_allowed")
                incident_identity = identity["identity_sha256"]
                emit("identity_confirmed", identity_method=identity["identity_method"], identity_length=identity["identity_length"],
                     collector_ref="collector_" + hashlib.sha256(self._source_salt + identity["identity_sha256"].encode()).hexdigest()[:12])
            self._bootstrap_attempts.pop(attempt_key, None)
            reader = transport
            holder = {
                "reader": reader, "writer": writer, "source": address, "native_reads": 0,
                "snapshots": 0, "ready": False, "lock": asyncio.Lock(), "closed": asyncio.Event(),
                "primary": dialect == "binary" or port not in self.auxiliary_ports,
                "listener_port": port, "dialect": dialect, "capabilities": dict(transport.capabilities),
                "session_ref": session_ref, "emit": emit,
                **identity,
            }
            key = identity["identity_sha256"]
            if not self.callback.admit(address, port, key):
                raise ValueError("callback_identity_mismatch")
            channels = self._channels.setdefault(key, [])
            live = [h for h in channels if self.callback.live(h)]
            device_id = self.callback.identities.get(key)
            # Never close a passive channel to make room: some collectors reset
            # both paths. One extra slot is reserved for a verified callback.
            if len(live) >= 4 and not self.callback.recovery_slot(holder, live):
                self.rejected += 1
                self.reject_reasons["channel_capacity"] += 1
                self.links.record(device_id, "channel_rejected", holder, reason="channel_capacity",
                                  live_channels=len(live))
                return
            if len(channels) >= 4:
                self.links.record(device_id, "channel_admitted", holder,
                                  reason="callback_reserve" if len(live) >= 4 else "closing_channels",
                                  live_channels=len(live))
            channels.append(holder)
            # The collector maintains a second channel on 38899. Closing that
            # channel can cause it to reset both sockets. Keep it passive; native
            # reads/writes use the primary listener only (18899 in production).
            interval = self.binary_heartbeat_interval if dialect == "binary" else self.heartbeat_interval
            if port in self.callback.ports:
                # The reference local-callback socket expires after about 35s
                # without traffic. Keep it alive even before inverter enrollment.
                interval = min(interval, CALLBACK_HEARTBEAT_INTERVAL)
            next_heartbeat = monotonic() + interval
            while not self._closing and not holder["closed"].is_set() and not writer.is_closing() and not reader.at_eof():
                if holder["primary"] and self.callback.owner_allowed(holder) and not self._connected(self.connections.get(key)):
                    self._select_owner(holder, "eligible_channel")
                    state = self.profile_searches.get(key)
                    if state and state["state"] == "waiting_for_reconnect" and monotonic() < state["expires"]:
                        self.schedule_profile_search(key)
                capture_state = self.compatibility.view()
                if (holder["primary"] and capture_state["active"]
                        and holder.get("capture_probe") != capture_state["report_id"]):
                    holder["capture_probe"] = capture_state["report_id"]
                    self.schedule_compatibility_probe()
                if monotonic() >= next_heartbeat and not holder["lock"].locked():
                    try:
                        async with holder["lock"]:
                            if holder["closed"].is_set() or writer.is_closing() or reader.at_eof():
                                break
                            await self._send_heartbeat(holder)
                        next_heartbeat = monotonic() + interval
                    except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError, ConnectionError, ValueError) as error:
                        self._disconnect(holder, "heartbeat_" + type(error).__name__)
                        break
                await asyncio.sleep(0.05 if self.heartbeat_interval < 1 else 0.2)
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError, ConnectionError, ValueError) as error:
            self.rejected += 1
            self.reject_reasons["admission_connection_error"] += 1
            emit("admission_failed", code=str(error) if isinstance(error, ValueError) else type(error).__name__)
            return
        finally:
            self.tasks.discard(task)
            if "holder" in locals():
                self._link_lost(holder)
            if "transport" in locals():
                await transport.close()
            if "holder" in locals():
                self._begin_control_recovery(holder)
                key = holder["identity_sha256"]
                if self.connections.get(key) is holder:
                    self.connections.pop(key, None)
                if self.candidates.get(key) is holder:
                    self.candidates.pop(key, None)
                channels = self._channels.get(key, [])
                if holder in channels:
                    channels.remove(holder)
                if not channels:
                    self._channels.pop(key, None)
            writer.close()
            try:
                await writer.wait_closed()
            except ConnectionError:
                pass

    async def verify(self, collector_sha256, *, discover=False):
        holder = self.connections.get(collector_sha256)
        if holder is None or holder["writer"].is_closing():
            raise ConnectionError("collector_not_connected")
        from time import monotonic
        from .exchange import read_snapshot
        from .observations import Observation
        async with holder["lock"]:
            if not self._connected(holder) or not self.callback.owner_allowed(holder):
                raise ConnectionError("collector_session_changed")
            wire = getattr(holder["reader"], "wire", holder["reader"])
            wire.origin = "diagnostic_probe"
            holder.update(ready=False, snapshots=0)
            if not holder.get("acceptance"):
                holder["reader"].profile_id=None
                holder["reader"].slave=1
                if holder.get("dialect")=="binary":
                    holder["reader"].route_qualified=False
            try:
                async with asyncio.timeout(90):
                    if (holder.get("dialect") == "binary" and not holder.get("acceptance")
                            and not holder["reader"].route_qualified):
                        await holder["reader"].qualify()
                    first = await read_snapshot(holder["reader"], holder["writer"])
                    holder["snapshots"] = 1
                    second = await read_snapshot(holder["reader"], holder["writer"])
                    if (first["profile_id"], first["model_code"]) != (second["profile_id"], second["model_code"]):
                        raise ValueError("identity_changed_during_verification")
            except BaseException as error:
                if not hasattr(error,"protocol_number"):
                    self._disconnect(holder)
                if isinstance(error, Exception):
                    if hasattr(error, "protocol_number"):
                        holder["emit"]("native_signature_rejected", protocol_number=error.protocol_number, model_code=error.model_code)
                    else:
                        holder["emit"]("verification_failed", code=str(error) if isinstance(error, ValueError) else type(error).__name__,
                                       **{key: getattr(error, key) for key in ("register_address", "register_count", "function", "exception_code") if isinstance(getattr(error, key, None), int)})
                    await self.record_issue(error, stage="verification")
                if discover:
                    from .discovery import new_search
                    state=new_search(holder["dialect"])
                    self.profile_searches[collector_sha256]=state
                    if holder["writer"].is_closing():
                        state["state"]="waiting_for_reconnect"
                    else:
                        self.schedule_profile_search(collector_sha256)
                raise
            holder["native_reads"] += 2
            holder["snapshots"] = 2
            holder["ready"] = True
            holder["proof"] = second
            holder["verified_at"] = monotonic()
            self.observation = Observation(second["values"], holder["verified_at"])
            holder["emit"]("snapshot_complete", profile_id=second["profile_id"], model_code=second["model_code"],
                           snapshots=2, values=second["values"])
        return self.candidate_view(holder)

    async def discover_profiles(self, collector_sha256, *, resume=False):
        from .discovery import new_search,search
        holder = self.connections.get(collector_sha256)
        if not self._connected(holder):
            raise ConnectionError("collector_not_connected")
        state = self.profile_searches.get(collector_sha256)
        if self.storage:
            enrolled=next((d for d in await asyncio.to_thread(self.storage.list_devices) if d["collector_sha256"]==collector_sha256),None)
            if enrolled and (not state or state.get("device_id")!=enrolled["device_id"]):
                raise ValueError("profile_search_requires_unenrolled_collector")
            if enrolled and (not resume or monotonic()>=state["expires"]):
                raise ValueError("profile_search_expired")
            if enrolled and await asyncio.to_thread(self.storage.has_unresolved,enrolled["device_id"]):
                raise ValueError("device_busy_or_unresolved")
        if holder["lock"].locked():
            raise ValueError("device_busy_or_unresolved")
        if not resume or state is None or monotonic() >= state["expires"]:
            if len(self.profile_searches) >= 16:
                self.profile_searches.pop(next(iter(self.profile_searches)))
            state = new_search(holder["dialect"])
            self.profile_searches[collector_sha256] = state
        async with holder["lock"]:
            state["state"]="searching"
            holder.pop("acceptance",None)
            holder.pop("proof",None)
            holder.update(ready=False,profile_verified=False)
            holder["reader"].write_authorized=False
            try:
                await search(holder,state)
            except asyncio.CancelledError:
                self._disconnect(holder)
                state["state"]="cancelled"
                raise
            finally:
                self._notify()
        return self.search_view(collector_sha256)

    def schedule_profile_search(self,key,resume=True):
        if key in self._profile_jobs and not self._profile_jobs[key].done():
            raise ValueError("profile_search_busy")
        if not self.compatibility.view()["report_id"]:
            self.compatibility.start({"symptom":"Profile recognition requested; compare inferred measurements with the device display."})
        async def run():
            from .storage import StorageError
            try:
                await self.discover_profiles(key,resume=resume)
            except (ValueError,ConnectionError,TimeoutError,StorageError) as error:
                if key in self.profile_searches:
                    self.profile_searches[key]["state"]="failed"
                await self.record_issue(error,stage="profile_discovery")
        task=asyncio.create_task(run())
        self._profile_jobs[key]=task
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        task.add_done_callback(lambda done:self._profile_jobs.pop(key,None) if self._profile_jobs.get(key) is done else None)

    async def cancel_profile_search(self,key):
        state=self.profile_searches.get(key)
        if state:
            state["state"]="cancelled"
        task=self._profile_jobs.get(key)
        if task:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)
        self._notify()

    @managed
    async def recheck_profile(self,device_id,variant_id=None):
        """Offer a fresh binding for the same profile without replacing HA IDs."""
        from .discovery import new_search
        async with self._command_slot(device_id):
            device=await asyncio.to_thread(self.storage.device,device_id)
            if not device or not await asyncio.to_thread(self.storage.profile_acceptance,device_id):
                raise ValueError("profile_acceptance_required")
            if await asyncio.to_thread(self.storage.has_unresolved,device_id):
                raise ValueError("device_busy_or_unresolved")
            target=variant_id or device["profile_id"]
            if target!=device["profile_id"] and {target,device["profile_id"]}!={"pi30","pi30_max"}:
                raise ValueError("unsupported_profile_variant")
            key=device["collector_sha256"]
            holder=self.connections.get(key)
            if not self._connected(holder) or holder["lock"].locked() or key in self._profile_jobs:
                raise ValueError("collector_missing_or_busy")
            state=new_search(holder["dialect"],profile_id=target)
            state["plans"]=[plan for plan in state["plans"] if plan[0]==target]
            state["device_id"]=device_id
            self.profile_searches[key]=state
            holder.update(profile_verified=False,ready=False)
            self._settings_sessions.pop(device_id, None)
            self._settings_observed.pop(device_id, None)
            self.schedule_profile_search(key)
        return {"started":True}

    def search_view(self, key):
        state = self.profile_searches.get(key)
        if not state:
            return None
        return {"collector_sha256":key,"state":"expired" if monotonic()>state["expires"] else state["state"],
                "device_id":state.get("device_id"),
                "tested":state["index"],"total":len(state["plans"]),"candidates":state["candidates"],
                "attempts":state["attempts"][-64:]}

    async def select_profile(self, collector_sha256, fingerprint, acknowledged, allow_control=True):
        state=self.profile_searches.get(collector_sha256) or {}
        async with self._command_slot(state.get("device_id") or collector_sha256):
            return await self._select_profile(collector_sha256,fingerprint,acknowledged,allow_control)

    async def _select_profile(self, collector_sha256, fingerprint, acknowledged, allow_control):
        from .discovery import confirm
        if acknowledged is not True:
            raise ValueError("profile_warning_acknowledgement_required")
        state = self.profile_searches.get(collector_sha256)
        if not state or monotonic() > state["expires"]:
            raise ValueError("profile_search_expired")
        candidate = next((item for item in state["candidates"] if item["fingerprint"]==fingerprint),None)
        if candidate is None:
            raise ValueError("profile_not_suggested")
        device_id=state.get("device_id")
        if device_id:
            device=await asyncio.to_thread(self.storage.device,device_id)
            if not device or (device["profile_id"]!=candidate["profile_id"] and {device["profile_id"],candidate["profile_id"]}!={"pi30","pi30_max"}) or device["collector_sha256"]!=collector_sha256:
                raise ValueError("profile_acceptance_mismatch")
            if await asyncio.to_thread(self.storage.has_unresolved,device_id):
                raise ValueError("device_busy_or_unresolved")
        holder = self.connections.get(collector_sha256)
        if not self._connected(holder):
            raise ConnectionError("collector_not_connected")
        if holder["lock"].locked():
            raise ValueError("profile_search_busy")
        async with holder["lock"]:
            try:
                result = await confirm(holder,candidate)
                holder.update(ready=True,snapshots=2,proof=result,verified_at=monotonic(),
                              acceptance={"profile_id":candidate["profile_id"],"fingerprint":fingerprint,"binding":candidate["binding"],
                                           "allow_control":True,"warning_version":2,"basis":candidate["basis"]})
                holder["profile_verified"]=True
                holder.pop("profile_change_required",None)
                if device_id:
                    await self._durable(self.storage.accept_profile,device_id,holder["acceptance"],device["profile_id"])
                    self.profile_acceptances[device_id]=holder["acceptance"]
                    self._settings_sessions.pop(device_id, None)
                    self._settings_observed.pop(device_id, None)
                    await self._bind_holder_route(device_id,holder)
                    self._next_poll[device_id]=0
                holder["emit"]("experimental_profile_selected",profile_id=candidate["profile_id"],fingerprint=fingerprint,
                                allow_control=True,binding=candidate["binding"],warning_version=2)
                state["state"]="selected"
            except BaseException:
                self._disconnect(holder)
                raise
        self._notify()
        if device_id:
            self.profile_searches.pop(collector_sha256,None)
        return {**self.candidate_view(holder),"device_id":device_id}

    async def _configure_profile(self, device, holder):
        record = await asyncio.to_thread(self.storage.profile_acceptance,device["device_id"])
        if record:
            self.profile_acceptances[device["device_id"]]=record
            adapter=holder["reader"]
            if record["binding"].get("transport") != holder.get("dialect"):
                raise ValueError("accepted_profile_transport_changed")
            from .drivers import definition_hash
            saved_definition=record["binding"].get("definition_sha256")
            if saved_definition is not None and saved_definition!=definition_hash(record["profile_id"],record["binding"].get("effective_profile_id")):
                raise ValueError("accepted_profile_fingerprint_changed")
            adapter.profile_id=record["profile_id"]
            adapter.accepted_fingerprint=record["fingerprint"]
            adapter.slave=record["binding"]["slave"]
            if holder.get("dialect")=="binary":
                adapter.route=tuple(record["binding"]["route"])
            # Consent is necessary, but each write still rechecks the fingerprint
            # and current settings through the durable executor.
            adapter.write_authorized=True
        elif device["profile_id"] != "modbus_protocol_4":
            raise ValueError("profile_acceptance_required")
        elif holder.get("dialect") == "binary":
            # The retained reference ID uses the same Protocol 4 write executor.
            # Qualification is session-local; every write still re-reads identity.
            holder["reader"].write_authorized = bool(holder.get("profile_verified") and holder["reader"].route_qualified)

    @managed
    async def set_experimental_control(self,device_id,enabled,fingerprint,acknowledged=False):
        if enabled and acknowledged is not True:
            raise ValueError("profile_warning_acknowledgement_required")
        async with self._command_slot(device_id):
            record=await self._durable(self.storage.set_experimental_control,device_id,enabled,fingerprint)
            self.profile_acceptances[device_id]=record
            self.compatibility.emit("experimental_control_preference",profile_id=record["profile_id"],enabled=bool(enabled),fingerprint=fingerprint)
        self._notify()
        return record

    def _notify(self):
        if self.on_update is not None:
            self.on_update()

    def telemetry_ttl_for(self, device_id):
        from .observations import telemetry_ttl
        return telemetry_ttl(self._poll_intervals.get(device_id))

    @staticmethod
    def settings_ttl(poll_interval):
        return max(90, 5 * poll_interval)

    def _settings_sample(self, holder, stamp, ttl, now):
        current = holder is not None and self._connected(holder)
        age = None if stamp is None else now - stamp
        fresh = bool(current and holder.get("profile_verified") and not holder.get("profile_change_required")
                     and age is not None and 0 <= age <= ttl)
        return current, fresh, age

    def settings_freshness(self, device, key=None, *, now=None):
        """Cached evidence only: full groups and individual readbacks keep separate ages."""
        device_id = device["device_id"]
        now = monotonic() if now is None else now
        ttl = self.settings_ttl(device["poll_interval"])
        holder = self._settings_sessions.get(device_id)
        stamp = self._settings_observed.get(device_id)
        source = "settings_group"
        if key is not None and key in self._parameter_observations.get(device_id, {}):
            holder, stamp = self._parameter_observations[device_id][key]
            source = "parameter_readback"
        current, fresh, age = self._settings_sample(holder, stamp, ttl, now)
        active = self.connections.get(device["collector_sha256"])
        current = current and holder is active
        if not device["enabled"]:
            reason = "device_disabled"
        elif not self._connected(active):
            reason = "collector_not_connected"
        elif active.get("profile_change_required") or not active.get("profile_verified"):
            reason = "profile_not_verified"
        elif stamp is None:
            reason = "settings_not_observed"
        elif not current:
            reason = "settings_session_changed"
        elif not fresh:
            reason = "settings_stale"
        elif key is not None and self.settings.get(device_id, {}).get(key) is None:
            reason = "parameter_not_observed"
        else:
            reason = None
        return {"available": reason is None, "current_session": current,
                "age_seconds": None if age is None else round(max(0, age), 1),
                "ttl_seconds": ttl, "source": source, "blocked_reason": reason}

    def _remember_controls(self, device, holder, settings):
        """Presentation cache only; never current-session evidence for execution."""
        identifier = device["device_id"]
        self._control_samples[identifier] = {
            "device": dict(device), "holder": holder, "values": dict(settings),
            "observed": self._settings_observed[identifier],
            "write_supported": self.transport_capabilities(device).get("inverter_write", False),
        }
        self._control_recovery.pop(identifier, None)
        self._control_refresh.pop(identifier, None)
        self.callback.remember_owner(holder)
        if holder.get("was_owner") and not holder.get("settings_ready"):
            holder["settings_ready"] = True
            self.links.record(identifier, "settings_ready", holder)

    def _remember_settings(self, device, holder, registers):
        """Publish a complete successful read, including command preflight reads."""
        from .parameters import decode_observed
        identifier = device["device_id"]
        settings = decode_observed(registers, fields_for(device["profile_id"]))
        self.settings[identifier] = settings
        self.settings_registers[identifier] = dict(registers)
        self.parameter_readbacks.pop(identifier, None)
        self._parameter_observations.pop(identifier, None)
        self._settings_observed[identifier] = monotonic()
        self._settings_sessions[identifier] = holder
        self.settings_observed_at[identifier] = datetime.now(timezone.utc).isoformat()
        self._remember_controls(device, holder, settings)
        return settings

    def _begin_control_recovery(self, holder):
        self.callback.owner_lost(holder)
        for identifier, sample in self._control_samples.items():
            if sample["holder"] is holder:
                # Repeated connection failures must not renew this deadline.
                self._control_recovery.setdefault(identifier, monotonic())

    def control_availability(self, device, key=None, *, now=None):
        """Keep bounded cached controls visible while a short reconnection settles."""
        now = monotonic() if now is None else now
        fresh = self.settings_freshness(device, key, now=now)
        reason = fresh["blocked_reason"]
        capabilities = self.transport_capabilities(device)
        if fresh["available"]:
            available = bool(capabilities.get("inverter_write"))
            return {"available": available, "recovering": False, "refreshing": False, "remaining_seconds": 0,
                    "blocked_reason": None if available else "transport_write_unsupported"}
        identifier = device["device_id"]
        sample = self._control_samples.get(identifier)
        began = self._control_recovery.get(identifier)
        holder = self.connections.get(device["collector_sha256"])
        refreshing = began is None and identifier in self._control_refresh
        if refreshing:
            began = self._control_refresh[identifier]
        recovering = (
            reason in ("collector_not_connected", "profile_not_verified",
                       "settings_session_changed", "settings_not_observed")
            and sample is not None and began is not None and not self._closing
            and sample["write_supported"]
            and 0 <= now - began < CONTROL_RECOVERY_SECONDS
            and 0 <= now - sample["observed"] <= self.settings_ttl(device["poll_interval"])
            and device["enabled"]
            and device["profile_id"] == sample["device"]["profile_id"]
            and device["policy_revision"] == sample["device"]["policy_revision"]
            and not sample["holder"].get("profile_change_required")
            and not (holder or {}).get("profile_change_required")
            and (holder is None or holder.get("dialect") == sample["holder"].get("dialect"))
            and identifier not in self.callback.switching
            and device["collector_sha256"] not in self.profile_searches
            and (key is None or (sample["values"].get(key) is not None
                 and self.settings.get(identifier, {}).get(key) == sample["values"][key]))
        )
        return {"available": bool(recovering), "recovering": bool(recovering and not refreshing),
                "refreshing": bool(recovering and refreshing),
                "remaining_seconds": round(max(0, CONTROL_RECOVERY_SECONDS - (now - began)), 1) if recovering else 0,
                "blocked_reason": None if recovering else reason}

    def _expire_observations(self):
        now = monotonic()
        availability = {key: observation.available(now, self.telemetry_ttl_for(key)) for key, observation in self.observations.items()}
        settings_availability = {}
        for device_id in self._settings_observed.keys() | self._parameter_observations.keys():
            ttl = self.settings_ttl(self._poll_intervals.get(device_id, 10))
            samples = {None: (self._settings_sessions.get(device_id), self._settings_observed.get(device_id)),
                       **self._parameter_observations.get(device_id, {})}
            for key, (holder, stamp) in samples.items():
                settings_availability[(device_id, key)] = self._settings_sample(holder, stamp, ttl, now)[:2]
        controls = {}
        for identifier, sample in self._control_samples.items():
            if not self._connected(sample["holder"]):
                self._begin_control_recovery(sample["holder"])
            view = self.control_availability(sample["device"], now=now)
            controls[identifier] = (view["available"], view["recovering"], view["refreshing"])
        frequency = {key: tracker.view(now)["state"] for key, tracker in self.frequency_stability.items()}
        if (availability != self._availability or settings_availability != self._settings_availability
                or controls != self._control_availability or frequency != self._frequency_states):
            self._availability = availability
            self._settings_availability = settings_availability
            self._control_availability = controls
            self._frequency_states = frequency
            self._notify()

    def scheduler_health(self):
        return {name: {**health, "alive": not self._loop_tasks[name].done()}
                for name, health in self._loop_health.items()}

    def _healthy_tick(self, name):
        if name in self._loop_health:
            self._loop_health[name].update(last_error=None, last_success=datetime.now(timezone.utc).isoformat())

    async def _supervise(self, name, run):
        while not self._closing:
            try:
                await run()
                if self._closing:
                    return
                raise RuntimeError("scheduler_stopped")
            except Exception as error:
                health = self._loop_health[name]
                health["failures"] += 1
                health["last_error"] = type(error).__name__
                logging.getLogger(__name__).warning("Bridge %s scheduler interrupted: %s", name, type(error).__name__)
                await asyncio.sleep(min(30, 2 ** min(health["failures"] - 1, 5)))

    async def _expiry_loop(self):
        # Expiry must be published even while a different device is timing out.
        while True:
            await asyncio.sleep(1)
            self._expire_observations()
            self.incidents.tick()
            self.links.tick()
            self._expire_bounded()
            if not self.compatibility.view()["active"]:
                for task in list(self._compatibility_tasks):
                    task.cancel()
            self._healthy_tick("expiry")

    async def _poll_loop(self):
        from .storage import StorageError

        while True:
            await asyncio.sleep(1)
            if self.storage is None:
                continue
            try:
                devices = await asyncio.to_thread(self.storage.list_devices)
            except StorageError as error:
                if str(error) != "storage_backup_in_progress":
                    raise
                # A backup freezes reads as well as writes. Keep the scheduler
                # alive and resume from fresh enrollment data after the freeze.
                continue
            for device in devices:
                self._incident_devices[device["device_id"]] = device
                self.collection_enabled[device["device_id"]] = device["enabled"]
                self._poll_intervals[device["device_id"]] = device["poll_interval"]
                if not device["enabled"]:
                    continue
                if device["device_id"] in self.callback.switching:
                    continue
                if device["device_id"] in self._polling:
                    continue
                holder = self.connections.get(device["collector_sha256"])
                if holder is None or holder["closed"].is_set():
                    await self.callback.reconnect(device)
                    continue
                search=self.profile_searches.get(device["collector_sha256"])
                if holder.get("profile_change_required") or (search and search.get("device_id") and monotonic()<search["expires"]
                    and search["state"] not in ("cancelled","complete","expired","failed")):
                    continue
                if monotonic() < self._next_poll.get(device["device_id"], 0):
                    continue
                elapsed = monotonic() - self._polled.get(device["device_id"], 0)
                if device["device_id"] in self._polled and elapsed < device["poll_interval"]:
                    continue
                device_id = device["device_id"]
                task = asyncio.create_task(self._poll_device(device_id))
                self._polling[device_id] = task
                self.tasks.add(task)
                task.add_done_callback(lambda finished, key=device_id: self._poll_finished(key, finished))
            self._healthy_tick("poll")

    def _poll_finished(self, device_id, task):
        self.tasks.discard(task)
        if self._polling.get(device_id) is task:
            self._polling.pop(device_id, None)

    async def _poll_device(self, device_id):
        try:
            device = await asyncio.to_thread(self.storage.device, device_id)
            if device and self._reset_due(device) and not await asyncio.to_thread(self.storage.has_unresolved, device_id):
                result = await self.reset_collector(device_id, automatic=True)
                if result["reset"] != "skipped":
                    return
            if device:
                await self.callback.prefer(device)
            await self.poll_once(device_id)
            if self._planned_reconnect.pop(device_id, False):
                self._next_poll[device_id] = monotonic()
            elif device_id in self._settings_observed:
                self._note_success(device_id)
            else:
                # A valid telemetry snapshot does not make a failed settings
                # exchange a healthy cycle or reset its failure backoff.
                self._note_failure(device_id)
        except Exception as err:
            if str(err) == "planned_tid_rotation":
                self._next_poll[device_id] = monotonic()
                return
            await self.record_issue(err, device_id, "poll")
            self._note_failure(device_id)

    async def poll_once(self, device_id, *, force_settings=False):
        self._planned_reconnect.pop(device_id, None)
        device = await asyncio.to_thread(self.storage.device, device_id)
        holder = None if device is None else self.connections.get(device["collector_sha256"])
        if device is None or holder is None or holder["writer"].is_closing():
            raise ConnectionError("collector_not_connected")
        from .exchange import read_settings, read_snapshot
        from .observations import Observation
        from .parameters import decode_observed
        started = monotonic()
        settings_refreshed = False
        try:
            async with holder["lock"]:
                if not self._connected(holder):
                    raise ConnectionError("collector_not_connected")
                await self._configure_profile(device,holder)
                wire = getattr(holder["reader"], "wire", holder["reader"])
                wire.origin = "normal_poll"
                sample_started = datetime.now(timezone.utc).isoformat()
                if (holder.get("dialect") == "binary" and device["profile_id"] == "modbus_protocol_4"
                        and not holder["reader"].route_qualified):
                    await holder["reader"].qualify()
                snapshot = await read_snapshot(holder["reader"], holder["writer"])
                holder["profile_verified"]=True
                observed_at = monotonic()
                observed_utc = datetime.now(timezone.utc).isoformat()
                settings = dict(self.settings.get(device_id, {}))
                settings_due = (force_settings or self._settings_sessions.get(device_id) is not holder
                    or monotonic() - self._settings_observed.get(device_id, float("-inf")) >= self.settings_refresh_interval)
                if settings_due:
                    try:
                        registers = await read_settings(holder["reader"], holder["writer"])
                        settings = decode_observed(registers,fields_for(device["profile_id"]))
                        settings_refreshed = True
                        holder["emit"]("settings_complete", values=settings)
                    except (ValueError, ConnectionError, TimeoutError) as error:
                        self._begin_control_recovery(holder)
                        self._settings_observed.pop(device_id, None)
                        self._settings_sessions.pop(device_id, None)
                        if str(error) == "planned_tid_rotation":
                            self._planned_reconnect[device_id] = True
                        else:
                            await self.record_issue(error, device_id, "settings_read")
                        if not self._binary_frame_aligned(holder, error):
                            self._disconnect(holder, "settings_" + type(error).__name__)
                await self._bind_holder_route(device_id, holder)
                if settings_refreshed:
                    current_device = await asyncio.to_thread(self.storage.device, device_id)
                    settings = self._remember_settings(current_device, holder, registers)
        except BaseException as error:
            if str(error) in ("accepted_profile_fingerprint_changed","profile_native_protocol_mismatch","profile_identity_anchor_mismatch","accepted_profile_transport_changed"):
                holder.update(profile_verified=False,profile_change_required=True)
                self._settings_observed.pop(device_id,None)
                self.observations.pop(device_id,None)
                self._notify()
            elif not self._binary_frame_aligned(holder, error):
                self._disconnect(holder, "poll_" + type(error).__name__)
            raise
        self.observations[device_id] = Observation(snapshot["values"], observed_at, observed_utc)
        from .frequency import FrequencyStability
        self.frequency_stability.setdefault(device_id, FrequencyStability()).observe(snapshot["values"], observed_at)
        self.native_identity[device_id] = {key: snapshot[key] for key in ("profile_id", "protocol_number", "model_code")}
        self.poll_cycles[device_id] += 1
        self._samples[device_id] = (holder.get("session_ref"), sample_started, self.poll_cycles[device_id])
        holder["emit"]("snapshot_complete", profile_id=snapshot["profile_id"], model_code=snapshot["model_code"], values=snapshot["values"])
        self.poll_duration_ms[device_id] = round((monotonic() - started) * 1000, 1)
        self.settings[device_id] = settings
        self._polled[device_id] = monotonic()
        self._notify()
        try:
            await self.reconcile(device_id)
            if settings_refreshed:
                await self._maybe_clock(device, settings.get("inverter_datetime"))
        except Exception as err:
            await self.record_issue(err, device_id, "reconcile_or_clock")
            if isinstance(err, (ConnectionError, TimeoutError)):
                self._disconnect(holder)
        return self.observations[device_id]

    def _note_failure(self, device_id):
        count = self._failures.get(device_id, 0) + 1
        self._failures[device_id] = count
        self._healthy[device_id] = 0
        now = monotonic()
        delay = (3, 10, 30)[min(count, 3) - 1]
        began = self._control_recovery.get(device_id)
        if began is not None and 0 <= now - began < CONTROL_RECOVERY_SECONDS:
            # A recently working collector gets prompt read-only recovery instead
            # of spending the whole UI grace period in exponential backoff.
            delay = min(delay, 3)
        self._next_poll[device_id] = now + delay

    def _remember_parameter(self, device_id, field, words, *, holder):
        from .parameters import decode_observed
        registers = {field.address + offset: word for offset, word in enumerate(words)}
        actual = decode_observed(registers,(field,)).get(field.key)
        self.settings.setdefault(device_id, {})[field.key] = actual
        self.settings_registers.setdefault(device_id, {}).update(registers)
        self.parameter_readbacks.setdefault(device_id, {})[field.key] = {
            "value": actual, "observed_at": datetime.now(timezone.utc).isoformat(),
        }
        self._parameter_observations.setdefault(device_id, {})[field.key] = (holder, monotonic())
        # A single-field readback never refreshes the complete settings group TTL.
        return actual

    def _note_success(self, device_id):
        self.incidents.recovered(device_id)
        healthy = self._healthy.get(device_id, 0) + 1
        self._healthy[device_id] = healthy
        if healthy >= 3:
            self._failures[device_id] = 0

    async def reconcile(self, device_id):
        pending = self._active_reconciles.get(device_id)
        if pending and not pending.done():
            return await asyncio.shield(pending)
        return await self._owned(device_id, self._reconcile_owned, device_id)

    async def _reconcile_owned(self, device_id):
        pending = self._active_reconciles.get(device_id)
        if pending and not pending.done():
            return await asyncio.shield(pending)
        self._active_reconciles[device_id] = asyncio.current_task()
        try:
            async with self._command_slot(device_id):
                return await self._reconcile(device_id)
        finally:
            self._active_reconciles.pop(device_id, None)

    def _schedule_reconciliation(self, device_id):
        """Bounded read-only recovery, independent of the telemetry poll pause."""
        if self._closing or device_id in self._reconcile_tasks:
            return
        task = asyncio.create_task(self._recover_operations(device_id))
        self._reconcile_tasks[device_id] = task
        self.operation_recovery[device_id] = "checking"
        self.tasks.add(task)

        def finished(done):
            self.tasks.discard(done)
            if self._reconcile_tasks.get(device_id) is done:
                self._reconcile_tasks.pop(device_id, None)

        task.add_done_callback(finished)
        self._notify()

    async def _recover_operations(self, device_id):
        from .storage import StorageError
        deadline = monotonic() + RECOVERY_ACTIVE_SECONDS
        try:
            while not self._closing and monotonic() < deadline:
                await asyncio.sleep(RECOVERY_TICK_SECONDS)
                try:
                    device = await asyncio.to_thread(self.storage.device, device_id)
                    if device is None or not device["enabled"]:
                        return
                    records = await asyncio.to_thread(self.storage.unresolved, device_id)
                    if not any(not record["request"].get("collector_action") for record in records):
                        self.operation_recovery.pop(device_id, None)
                        return
                    # Do not let a queued recovery waiter outlive this active round.
                    async with asyncio.timeout(max(.001, deadline - monotonic())):
                        await self.reconcile(device_id)
                except (ValueError, ConnectionError, TimeoutError, StorageError):
                    # No write retries. Normal connection recovery/polling also
                    # continues, and any interrupted read invalidates its evidence.
                    continue
        finally:
            if self.operation_recovery.get(device_id) == "checking":
                self.operation_recovery[device_id] = "waiting_for_readback"
            self._notify()

    async def _reconcile(self, device_id):
        records = await asyncio.to_thread(self.storage.unresolved, device_id)
        if not records:
            self.operation_recovery.pop(device_id, None)
            return []
        device = await asyncio.to_thread(self.storage.device, device_id)
        if device is None or not device["enabled"]:
            return []
        holder = None if device is None else self.connections.get(device["collector_sha256"])
        if not self._connected(holder):
            return []
        from .exchange import read_words, read_identity
        from .parameters import FIELDS, decode_observed, encode_value, readback_matches
        confirmed = []
        for record in records:
            if record.get("recovery_fence"):
                continue
            if record["request"].get("collector_action"):
                # Collector management is reconciled explicitly through its own
                # identity/readback API, never interpreted as inverter registers.
                continue
            self._schedule_reconciliation(device_id)
            field = next(item for item in fields_for(device["profile_id"]) if item.key == record["request"]["key"])
            words = tuple(record["planned_words"]) if "planned_words" in record else encode_value(field, record.get("send_value", record["request"]["value"]))
            async with holder["lock"]:
                if not self._connected(holder):
                    return confirmed
                try:
                    await self._configure_profile(device,holder)
                    if (holder.get("dialect") == "binary" and device["profile_id"] == "modbus_protocol_4"
                            and not holder["reader"].route_qualified):
                        await holder["reader"].qualify()
                    profile, _, _ = await read_identity(holder["reader"], holder["writer"])
                    if profile.profile_id != device["profile_id"]:
                        raise ValueError("profile_changed")
                    observed, _, _ = await read_words(holder["reader"], holder["writer"], field.address, len(words))
                    # Preserve the exact companion evidence from this locked read.
                    # A telemetry cycle can replace latest_ascii_settings as soon
                    # as we release the stream lock and await durable storage.
                    latest = dict(getattr(holder["reader"], "latest_ascii_settings", {}))
                except BaseException:
                    self._reconcile_samples.pop(record["operation_id"], None)
                    self._disconnect(holder)
                    raise
            actual = self._remember_parameter(device_id, field, observed, holder=holder)
            plan_matches=True
            if record.get("write_plan"):
                from .ascii_settings import readback_matches as plan_readback_matches
                plan_matches=plan_readback_matches(record["write_plan"],latest)
            if not plan_matches or not readback_matches(field, words, observed, record, device["poll_interval"]):
                await self._durable(self.storage.observe_operation, record["operation_id"], actual)
                # The caller authorized accepting the actual setting after
                # ambiguity. Two independent consistent reads, separated in time
                # on one verified session, are required. Never infer "not sent".
                companion = {}
                if record.get("write_plan"):
                    companion = {address: latest.get(int(address)) for address in record["write_plan"]["expected"]}
                valid = actual is not None and all(value is not None for value in companion.values())
                stamp = monotonic()
                previous = self._reconcile_samples.get(record["operation_id"])
                same_context = (previous is not None and previous["holder"] is holder
                                and previous["revision"] == device["policy_revision"]
                                and previous["profile"] == device["profile_id"])
                consistent = same_context and previous["words"] == tuple(observed) and previous["companion"] == companion
                if same_context and field.kind == "datetime":
                    consistent = readback_matches(field, previous["words"], observed,
                                                  {"send_intent_at": previous["utc"]})
                if valid and consistent and RECOVERY_SAMPLE_SECONDS <= stamp - previous["stamp"] <= RECOVERY_ACTIVE_SECONDS:
                    await self._durable(self.storage.resolve_operation, record["operation_id"], "auto_accepted_current_value")
                    self._reconcile_samples.pop(record["operation_id"], None)
                    confirmed.append(record["operation_id"])
                    continue
                if valid and (not consistent or stamp - previous["stamp"] > RECOVERY_ACTIVE_SECONDS):
                    self._reconcile_samples[record["operation_id"]] = {
                        "holder": holder, "revision": device["policy_revision"], "profile": device["profile_id"],
                        "stamp": stamp, "utc": datetime.now(timezone.utc).isoformat(),
                        "words": tuple(observed), "companion": companion}
                if not valid:
                    self._reconcile_samples.pop(record["operation_id"], None)
                continue
            await self._durable(self.storage.resolve_operation, record["operation_id"])
            self._reconcile_samples.pop(record["operation_id"], None)
            confirmed.append(record["operation_id"])
        if confirmed:
            if not await asyncio.to_thread(self.storage.has_unresolved, device_id):
                self.operation_recovery.pop(device_id, None)
            self._notify()
        return confirmed

    @managed
    async def accept_current_value(self, device_id, operation_id, expected_value, actor_id, expected_observed_at=None):
        """Explicit admin resolution: re-read and keep the current value, never write."""
        from .exchange import read_identity, read_words
        from .parameters import FIELDS, decode_observed, encode_value, readback_matches
        async with self._command_slot(device_id):
            record = await asyncio.to_thread(self.storage.operation, operation_id)
            if record is None or record["device_id"] != device_id:
                raise ValueError("operation_not_found")
            if not record["unresolved"]:
                return record
            if record["request"].get("collector_action"):
                raise ValueError("collector_operation_requires_endpoint_check")
            device = await asyncio.to_thread(self.storage.device,device_id)
            field = next(item for item in fields_for(device["profile_id"]) if item.key == record["request"]["key"])
            if field.kind == "datetime" and (expected_value != record.get("last_observed_value") or expected_observed_at != record.get("last_observed_at")):
                raise ValueError("observed_value_changed")
            device = await asyncio.to_thread(self.storage.device, device_id)
            holder = self.connections.get(device["collector_sha256"])
            if not self._connected(holder):
                raise ConnectionError("collector_not_connected")
            async with holder["lock"]:
                try:
                    await self._configure_profile(device,holder)
                    if (holder.get("dialect") == "binary" and device["profile_id"] == "modbus_protocol_4"
                            and not holder["reader"].route_qualified):
                        await holder["reader"].qualify()
                    profile, _, _ = await read_identity(holder["reader"], holder["writer"])
                    if profile.profile_id != device["profile_id"]:
                        raise ValueError("profile_changed")
                    words, _, _ = await read_words(holder["reader"], holder["writer"], field.address, 6 if field.kind == "datetime" else 1)
                except BaseException:
                    self._disconnect(holder)
                    raise
                actual = decode_observed({field.address + i: word for i, word in enumerate(words)},(field,)).get(field.key)
                matches = actual == expected_value
                if field.kind == "datetime":
                    matches = readback_matches(field, encode_value(field, expected_value), words,
                                               {"send_intent_at": expected_observed_at}, poll_interval=1)
                if actual is None or not matches:
                    raise ValueError("observed_value_changed")
                await self._durable(self.storage.observe_operation, operation_id, actual)
                result = await self._durable(self.storage.resolve_operation, operation_id, "accepted_current_value", actor_id)
                self._reconcile_samples.pop(operation_id, None)
                self.operation_recovery.pop(device_id, None)
                self._remember_parameter(device_id, field, words, holder=holder)
            self._notify()
            return result

    async def _maybe_clock(self, device, observed):
        if not self.transport_capabilities(device).get("clock_write", False):
            return None
        from .policy import clock_write_allowed
        if not observed or not clock_write_allowed(device["clock_sync"]):
            return None
        if await asyncio.to_thread(self.storage.has_unresolved, device["device_id"]):
            return None
        from .policy import MIN_CLOCK_CORRECTION_SECONDS, clock_drift_seconds
        target = self.now().replace(microsecond=0)
        drift = clock_drift_seconds(observed, target.isoformat())
        # Ignore only delays comparable to a settings read. Any larger difference,
        # including hours, is corrected. There is no upper refusal limit.
        if drift < MIN_CLOCK_CORRECTION_SECONDS:
            return None
        return await self.apply(device["device_id"], "inverter_datetime", target.isoformat(), str(uuid.uuid4()), clock_sync=True, actor_name="Automatic clock sync")

    async def _record_pre_admission_refusal(self, device_id, key, value, operation_id,
                                           expected_value, actor_name, error):
        # Invalid device/field references are API validation errors, not commands.
        if isinstance(error, ValueError) and str(error) == "device_or_parameter_missing":
            return
        # A queued duplicate cannot speak for another live executor of this UUID.
        current = asyncio.current_task()
        if any(task is not current and row["operation_id"] == operation_id
               for task, row in self._operation_callers.items()):
            return
        request = {"key": key, "value": value, "clock_sync": False}
        if expected_value is not UNSPECIFIED:
            request["expected_value"] = expected_value
        detail = str(error)
        code = detail if re.fullmatch(r"[a-z][a-z0-9_]{0,80}", detail) else type(error).__name__
        await self._durable(self.storage.reject_before_admission, device_id, operation_id,
                            request, "pre_admission_" + code, actor_name)
        self._notify()

    async def apply(self, device_id, key, value, operation_id, *, clock_sync=False, expected_value=UNSPECIFIED,
                    actor_name=None, decision=None):
        try:
            self._check_admission(device_id)
        except ValueError:
            if not clock_sync:
                await self._record_pre_admission_refusal(device_id, key, value, operation_id,
                    expected_value, actor_name, ValueError("command_queue_full"))
            raise
        entered = monotonic()
        if decision is None:
            decision = (entered + 60, None)
        return await self._owned(device_id, self._queued_apply, device_id, key, value, operation_id,
                                 clock_sync, expected_value, actor_name, decision, entered)

    async def _queued_apply(self, device_id, key, value, operation_id, clock_sync, expected_value,
                            actor_name, decision, entered):
        task = asyncio.current_task()
        self._operation_callers[task] = {"operation_id": operation_id, "phase": "queued"}
        # Reserve FIFO position before waiting for a worker. Start the policy
        # read immediately, not when earlier commands have finished.
        turn = self._turns.setdefault(device_id, asyncio.Lock())
        snapshot = asyncio.create_task(asyncio.to_thread(self.storage.device, device_id))
        phase = {"before_admission": True}
        try:
            lock = self._command_lock(device_id)
            try:
                async with asyncio.timeout(max(0, COMMAND_QUEUE_SECONDS - (monotonic() - entered))):
                    async with turn:
                        admission = await snapshot
                        revision = admission["policy_revision"] if admission is not None else None
                        await lock.acquire()
            except TimeoutError as error:
                raise CommandQueueTimeout("command_queue_timeout") from error
            try:
                self._operation_callers[task]["phase"] = "executing"
                return await self._apply(device_id, key, value, operation_id, clock_sync=clock_sync,
                                         revision=revision, expected_value=expected_value, actor_name=actor_name,
                                         execution_phase=phase, decision=decision)
            finally:
                lock.release()
        except (ValueError, ConnectionError, TimeoutError, asyncio.CancelledError) as error:
            # The executor, not an absent journal lookup, proves this call never
            # entered durable admission. Storage/admission failures stay conservative.
            if phase["before_admission"] and not clock_sync:
                await self._record_pre_admission_refusal(device_id, key, value, operation_id,
                    expected_value, actor_name, error)
            raise
        finally:
            self._operation_callers.pop(task, None)
            if not snapshot.done():
                snapshot.cancel()
            elif not snapshot.cancelled():
                snapshot.exception()

    @staticmethod
    def _check_permission(device, field, clock_sync):
        from .parameters import execution_ready
        from .policy import clock_write_allowed
        if device is None or field is None:
            raise ValueError("device_or_parameter_missing")
        if not device["enabled"]:
            raise ValueError("device_disabled")
        if clock_sync:
            if field.key != "inverter_datetime" or not clock_write_allowed(device["clock_sync"]):
                raise ValueError("clock_write_not_allowed")
        elif not execution_ready(field):
            raise ValueError("editing_not_allowed")

    async def _apply(self, device_id, key, value, operation_id, *, clock_sync, revision, expected_value, actor_name=None, bounded_permit=None, execution_phase=None, decision=None):
        from .exchange import read_identity, read_settings, read_words, write_words
        from .parameters import FIELDS, decode_observed, encode_value, validate_change, readback_matches
        from .storage import StorageError

        request = {"key": key, "value": value, "clock_sync": clock_sync}
        if bounded_permit is not None:
            request["bounded_permit"] = bounded_permit
        if expected_value is not UNSPECIFIED:
            request["expected_value"] = expected_value
        saved = await asyncio.to_thread(self.storage.operation, operation_id)
        if saved is not None:
            if saved.get("recovery_fence"):
                self.storage._correlate_intent(saved, device_id, key, value)
                return saved
            if saved["device_id"] != device_id or saved["request"] != request:
                raise StorageError("operation_id_conflict")
            # A duplicate is a status query, including after restart/disconnection.
            return saved
        self._check_decision(decision)
        device = await asyncio.to_thread(self.storage.device, device_id)
        field = next((item for item in fields_for(device["profile_id"] if device else "") if item.key == key), None)
        if device_id in self.callback.switching:
            raise ValueError("connection_change_in_progress")
        self._check_permission(device, field, clock_sync)
        words = encode_value(field, value)
        if await asyncio.to_thread(self.storage.blocks_operation, device_id, bounded_permit):
            raise StorageError("device_busy_or_unresolved")
        # Waiting is only before admission/send, on the ordinary bounded command
        # path. Polling owns recovery; no extra physical poll or write replay.
        wait_deadline = monotonic() + CONTROL_RECOVERY_SECONDS
        waiting = False
        while not clock_sync and self.control_availability(device, key)["recovering"]:
            self._check_decision(decision)
            holder = self.connections.get(device["collector_sha256"])
            if self._connected(holder) and self.transport_capabilities(device).get("inverter_write"):
                break  # The executor below obtains its own fresh identity/baseline.
            if monotonic() >= wait_deadline:
                raise ConnectionError("collector_recovery_expired")
            waiting = True
            if await asyncio.to_thread(self.storage.blocks_operation, device_id, bounded_permit):
                raise StorageError("device_busy_or_unresolved")
            if device["policy_revision"] != revision:
                raise ValueError("permissions_changed")
            await asyncio.sleep(.2)
            device = await asyncio.to_thread(self.storage.device, device_id)
            self._check_permission(device, field, clock_sync)
        if device["policy_revision"] != revision:
            raise ValueError("permissions_changed")
        if device_id in self.callback.switching:
            raise ValueError("connection_change_in_progress")
        if waiting and not self.control_availability(device, key)["available"]:
            raise ConnectionError("collector_recovery_expired")
        holder = self.connections.get(device["collector_sha256"])
        if not self._connected(holder):
            raise ConnectionError("collector_not_connected")
        async with holder["lock"]:
            self._check_decision(decision)
            if not self._connected(holder):
                raise ConnectionError("collector_session_changed")
            await self._configure_profile(device,holder)
            if not self.transport_capabilities(device).get("inverter_write",False):
                raise ValueError("transport_write_unsupported")
            if clock_sync and not self.transport_capabilities(device).get("clock_write",False):
                raise ValueError("transport_clock_unsupported")
            wire = getattr(holder["reader"], "wire", holder["reader"])
            wire.origin = "automatic_maintenance" if clock_sync else "manual_command"
            current = await asyncio.to_thread(self.storage.device, device_id)
            self._check_permission(current, field, clock_sync)
            if current["policy_revision"] != revision:
                raise ValueError("permissions_changed")
            if await asyncio.to_thread(self.storage.blocks_operation, device_id, bounded_permit):
                raise StorageError("device_busy_or_unresolved")
            # Never authorize a write from a cached snapshot or a collector ID alone.
            try:
                profile, _, _ = await read_identity(holder["reader"], holder["writer"])
                if profile.profile_id != current["profile_id"]:
                    raise ValueError("profile_changed")
                await self._bind_holder_route(device_id, holder)
                if (await asyncio.to_thread(self.storage.device, device_id))["policy_revision"] != revision:
                    raise ValueError("permissions_changed")
                baseline_registers = await read_settings(holder["reader"], holder["writer"])
                baseline = self._remember_settings(current, holder, baseline_registers)
                self._notify()
            except BaseException as error:
                self._disconnect(holder, "preflight_" + type(error).__name__)
                raise
            validate_change(field, value, baseline)
            if expected_value is not UNSPECIFIED and baseline.get(key) != expected_value:
                raise ValueError("baseline_conflict")
            if field.mask is not None:
                from .parameters import merge_masked_value
                words=merge_masked_value(field,words,baseline_registers.get(field.address))
            write_plan=None
            if device["profile_id"] in ("pi30","pi30_max","pi18","g_ascii"):
                from .ascii_settings import prepare
                write_plan=prepare(device["profile_id"],field.address,words,baseline_registers,getattr(holder["reader"],"setting_choices",None))
            send_value = None
            target_created = None
            if clock_sync:
                from .policy import MIN_CLOCK_CORRECTION_SECONDS, clock_drift_seconds
                observed_clock = baseline.get("inverter_datetime")
                # Preflight may take time: persist a freshly computed clock target,
                # separately from the caller's immutable request, before claiming send.
                send_value = self.now().replace(microsecond=0).isoformat()
                target_created = monotonic()
                if not observed_clock or clock_drift_seconds(observed_clock, send_value) < MIN_CLOCK_CORRECTION_SECONDS:
                    raise ValueError("clock_correction_not_required")
                words = encode_value(field, send_value)
            sent = False
            admission_started = False
            claim_started = False
            needs_reconciliation = False
            self.active_writes.add(device_id)
            try:
                self._check_decision(decision)
                if bounded_permit is not None:
                    self._assert_bounded_context(bounded_permit["permit_id"], holder)
                if execution_phase is not None:
                    execution_phase["before_admission"] = False
                admission_started = True
                send_options = {"send_value": send_value} if clock_sync else {}
                if field.mask is not None:
                    send_options["planned_words"]=words
                if write_plan is not None:
                    send_options["planned_words"]=words
                    send_options["write_plan"]=write_plan
                await self._durable(self.storage.accept_operation, device_id, operation_id, request, actor_name=actor_name, **send_options)
                claim_started = True
                if not await self._durable(self.storage.claim_send, operation_id):
                    return await asyncio.to_thread(self.storage.operation, operation_id)
                claimed = await asyncio.to_thread(self.storage.operation, operation_id)
                current = await asyncio.to_thread(self.storage.device, device_id)
                self._check_permission(current, field, clock_sync)
                if current["policy_revision"] != revision:
                    raise ValueError("permissions_changed")
                if not self._connected(holder):
                    raise ConnectionError("collector_session_changed")
                if bounded_permit is not None:
                    self._assert_bounded_context(bounded_permit["permit_id"], holder)
                if target_created is not None and monotonic() - target_created > 2:
                    raise ValueError("clock_target_expired")
                self._check_decision(decision)
                def before_wire():
                    nonlocal sent
                    try:
                        if not self._connected(holder):
                            raise ConnectionError("collector_session_changed")
                        if bounded_permit is not None:
                            self._assert_bounded_context(bounded_permit["permit_id"], holder)
                        self._check_decision(decision)
                    except BaseException:
                        # The gate runs exactly once immediately before writer.write.
                        sent = False
                        raise

                self._settings_sessions.pop(device_id, None)
                self._control_refresh[device_id] = monotonic()
                if write_plan is not None:
                    holder["reader"].pending_ascii_write=write_plan
                from .framing import WriteRejected
                try:
                    wire.write_gate = (asyncio.current_task(), before_wire)
                    sent = True
                    try:
                        await write_words(holder["reader"], holder["writer"], field.address, words)
                    finally:
                        wire.write_gate = None
                except WriteRejected as error:
                    result = await self._durable(self.storage.finish_operation, operation_id,
                        state="completed", outcome="rejected", unresolved=False,
                        reason=f"inverter_rejected_modbus_{error.exception_code}")
                    await self.record_issue(error, device_id, "command", key)
                    self._notify()
                    return result
                observed, _, _ = await read_words(holder["reader"], holder["writer"], field.address, len(words))
                actual = self._remember_parameter(device_id, field, observed, holder=holder)
                sample = self._control_samples.get(device_id)
                if sample is not None and sample["holder"] is holder:
                    sample["values"][key] = actual
                plan_matches=True
                if write_plan is not None:
                    from .ascii_settings import readback_matches as plan_readback_matches
                    plan_matches=plan_readback_matches(write_plan,getattr(holder["reader"],"latest_ascii_settings",{}))
                if not plan_matches or not readback_matches(field, words, observed, claimed, current["poll_interval"]):
                    needs_reconciliation = True
                    await self._durable(self.storage.observe_operation, operation_id, actual)
                    result = await self._durable(self.storage.finish_operation, operation_id, state="reconciling", outcome="readback_mismatch", unresolved=True, reason="readback_mismatch")
                    # A valid ACK with a mismatching readback is a failure too.
                    # Diagnostic capture must never rewrite the durable outcome.
                    try:
                        self.incidents.record_issue({"code": "readback_mismatch", "stage": "command",
                            "register_address": field.address, "register_count": len(words)}, self._incident_context(device_id, holder))
                    except Exception as error:
                        import logging
                        logging.getLogger(__name__).warning("Incident capture failed: %s", type(error).__name__)
                    self._notify()
                    return result
                result = await self._durable(self.storage.finish_operation, operation_id, state="completed", outcome="confirmed", unresolved=False, reason=None)
                self._notify()
                return result
            except BaseException as error:
                if sent:
                    needs_reconciliation = True
                    # A late ACK must not become another transaction's response.
                    if hasattr(error, "ack_length"):
                        self.links.record(device_id, "binary_ack_invalid", holder,
                                          reason=str(error), ack_length=error.ack_length,
                                          register_address=error.register_address)
                    self._disconnect(holder, "command_" + type(error).__name__)
                    await self._durable(self.storage.finish_operation, operation_id, state="reconciling", outcome="uncertain", unresolved=True, reason="send_uncertain")
                elif claim_started:
                    await self._durable(self.storage.finish_before_send, operation_id, device_id, request)
                elif admission_started:
                    await self._durable(self.storage.cancel_unsent, operation_id, device_id, request)
                if isinstance(error, Exception):
                    await self.record_issue(error, device_id, "command", key)
                raise
            finally:
                self.active_writes.discard(device_id)
                if needs_reconciliation:
                    self._schedule_reconciliation(device_id)
                self._notify()

    async def enroll(self, collector_sha256, name):
        holder=self.candidates.get(collector_sha256)
        if not self._connected(holder):
            raise ValueError("verification_required")
        if holder["lock"].locked():
            raise ValueError("profile_search_busy")
        async with holder["lock"]:
            return await self._enroll(collector_sha256,name)

    async def _enroll(self, collector_sha256, name):
        holder = self.candidates.get(collector_sha256)
        if not self._connected(holder) or not holder.get("ready") or monotonic() - holder.get("verified_at", float("-inf")) > 90:
            raise ValueError("verification_required")
        profile_id = holder["proof"]["profile_id"]
        device_id = await asyncio.to_thread(self.storage.enroll, collector_sha256, name, profile_id)
        if holder.get("acceptance"):
            await self._durable(self.storage.accept_profile,device_id,holder["acceptance"])
            self.profile_acceptances[device_id]=holder["acceptance"]
        self.profile_searches.pop(collector_sha256,None)
        await self._bind_holder_route(device_id, holder)
        self._enrolled_monotonic[device_id] = monotonic()
        holder["device_id"] = device_id
        self.callback.identities[collector_sha256] = device_id
        self._incident_devices[device_id] = await asyncio.to_thread(self.storage.device, device_id)
        self._notify()
        return device_id

    async def remove_device(self, device_id):
        if self._queued.get(device_id, 0):
            raise ValueError("device_busy_or_unresolved")
        async with self._command_slot(device_id):
            device = await asyncio.to_thread(self.storage.device, device_id)
            if device is None:
                return
            polling = self._polling.get(device_id)
            if polling is not None:
                polling.cancel()
                await asyncio.gather(polling, return_exceptions=True)
            try:
                await self._durable(self.storage.remove_device, device_id)
            finally:
                # A cancelled waiter may still have committed deletion. Publish the
                # actual result; HA cleanup also runs at the next setup if interrupted.
                if await asyncio.to_thread(self.storage.device, device_id) is None:
                    self.callback.preferred.pop(device["collector_sha256"], None)
                    self.links.rows.pop(device_id, None)
                    self.links.offline.pop(device_id, None)
                    for cache in (self._samples, self._enrolled_monotonic, self.observations, self.settings, self.settings_registers, self.parameter_readbacks, self._parameter_observations, self._settings_observed, self._settings_sessions, self._polled,
                                  self._failures, self._healthy, self._next_poll, self._availability, self.collection_enabled,
                                  self._incident_devices, self._incident_last_context, self._control_samples,
                                   self._control_recovery, self._control_refresh, self._control_availability,
                                   self.frequency_stability, self._frequency_states, self.operation_recovery,
                                  self.native_identity, self.settings_observed_at, self.poll_cycles, self.poll_errors, self._planned_reconnect, self.poll_duration_ms):
                        cache.pop(device_id, None)
                    holder = self.connections.get(device["collector_sha256"])
                    if holder is not None:
                        holder.update(ready=False, snapshots=0)
                        holder.pop("proof", None)
                        holder.pop("verified_at", None)
                    self._notify()

    def candidate_view(self, holder):
        from .catalogue import MAPS
        from .profile_layers import describe_profile
        from .profile_catalog import profile_name
        profile_id=(holder.get("proof") or {}).get("profile_id")
        acceptance = holder.get("acceptance") or {}
        ready = holder.get("ready", False) and 0 <= monotonic() - holder.get("verified_at", float("-inf")) <= 90
        return {
            "identity_ref": holder["identity_ref"],
            "identity_sha256": holder["identity_sha256"],
            "source": holder["source"],
            "snapshots": holder.get("snapshots", 0),
            "ready": ready,
            "profile_id": (holder.get("proof") or {}).get("profile_id"),
            "model_code": (holder.get("proof") or {}).get("model_code"),
            "transport": holder.get("dialect", "at"), "listener_port": holder["listener_port"],
            "capabilities": holder.get("capabilities"),
            "profile_name": profile_name(profile_id),
            "experimental": bool(holder.get("acceptance")),
            "profile_layers": describe_profile(profile_id, identity=holder.get("proof"), binding=acceptance.get("binding"),
                                               basis=acceptance.get("basis"), evidence="checked" if ready else "saved"),
        }

    def transport_capabilities(self, device):
        from .transport import AT_CAPABILITIES
        holder = self.connections.get(device["collector_sha256"])
        caps = dict(holder.get("capabilities", AT_CAPABILITIES)) if holder else {key: False for key in AT_CAPABILITIES}
        if device.get("profile_id") == "modbus_protocol_4" and holder and holder.get("dialect") == "binary":
            qualified = bool(holder.get("profile_verified") and getattr(holder["reader"],"route_qualified",False))
            caps["inverter_write"] = qualified
            # Clock uses the same session-checked inverter write path.
            # Binary collector reset is not implemented.
            caps["clock_write"] = qualified
        if device.get("profile_id") != "modbus_protocol_4":
            accepted=self.profile_acceptances.get(device["device_id"],{})
            caps["inverter_write"]=bool(holder and holder.get("profile_verified") and accepted and fields_for(device.get("profile_id",""))
                                       and accepted.get("binding",{}).get("transport")==holder.get("dialect"))
            caps["clock_write"]=bool(device.get("profile_id")=="smg_4" and caps["inverter_write"])
            caps["settings_read"]=bool(fields_for(device.get("profile_id","")))
        return caps

    def schedule_compatibility_probe(self):
        task = asyncio.create_task(self.compatibility_probe())
        self.tasks.add(task)
        self._compatibility_tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        task.add_done_callback(self._compatibility_tasks.discard)

    async def compatibility_probe(self):
        """Reuse current owners and polls; unidentified sockets are never reopened."""
        from .storage import StorageError
        try:
            devices = await asyncio.to_thread(self.storage.list_devices) if self.storage else []
        except StorageError as error:
            self.compatibility.emit("probe_busy", reason=str(error))
            return
        enrolled = {device["collector_sha256"] for device in devices}
        for key, holder in list(self.candidates.items()):
            capture_state = self.compatibility.view()
            if not capture_state["active"]:
                return
            if holder.get("probe_run") == capture_state["report_id"]:
                continue
            holder["probe_run"] = capture_state["report_id"]
            if key in self.profile_searches:
                holder["emit"]("profile_evidence_reused")
                continue
            if key in enrolled:
                holder["emit"]("poll_evidence_reused")
                continue
            if holder["lock"].locked():
                holder["emit"]("probe_busy")
                continue
            try:
                async with asyncio.timeout(90):
                    await self.verify(key)
                    async with holder["lock"]:
                        if not self._connected(holder):
                            continue
                        from .exchange import read_settings
                        from .parameters import decode_observed
                        wire = getattr(holder["reader"], "wire", holder["reader"])
                        wire.origin = "diagnostic_probe"
                        values = decode_observed(await read_settings(holder["reader"], holder["writer"]),fields_for(getattr(holder["reader"],"profile_id",None) or "modbus_protocol_4"))
                        holder["emit"]("settings_complete", values=values)
            except asyncio.CancelledError:
                self._disconnect(holder)
                raise
            except (ValueError, ConnectionError, TimeoutError) as error:
                holder["emit"]("probe_failed", code=str(error) if isinstance(error, ValueError) else type(error).__name__,
                               **{key: getattr(error, key) for key in ("register_address", "register_count", "function", "exception_code") if isinstance(getattr(error, key, None), int)})
                self._disconnect(holder)
                pass

    async def status(self):
        from .catalogue import MAPS
        from .profile_layers import describe_profile
        from .profile_catalog import catalogue_view
        devices, journal = await asyncio.to_thread(self.storage.inventory, status=True) if self.storage else ([], {})
        observation = None
        if self.observation is not None:
            observation = {
                "available": self.observation.available(monotonic()),
                "age_seconds": round(self.observation.age(monotonic()), 1),
                "values": self.observation.values,
            }
        enrolled = {device["collector_sha256"] for device in devices}
        pending = [
            self.candidate_view(item)
            for item in self.candidates.values()
            if item["identity_sha256"] not in enrolled
        ]
        stages = {}
        for event in self.compatibility.recent:
            if event["kind"] not in ("tcp_received", "source_rejected", "dialect_selected", "identity_confirmed",
                                      "route_qualified", "native_signature_rejected", "verification_failed", "admission_failed", "bootstrap_exhausted"):
                continue
            session = event.get("session")
            if session is None or monotonic() - event["monotonic"] > 120:
                continue
            stages[session] = {"session_ref": session, "stage": event["kind"], "time": event["time"],
                               **{key: event[key] for key in ("listener_port", "dialect", "code", "protocol_number", "model_code") if key in event}}
        for device in devices:
            accepted=device["profile_acceptance"]
            if accepted:
                self.profile_acceptances[device["device_id"]]=accepted
            device["profile_acceptance"]=accepted
            device["profile_change_required"]=bool(self.connections.get(device["collector_sha256"],{}).get("profile_change_required"))
            device["connected"] = self._connected(self.connections.get(device["collector_sha256"]))
            holder = self.connections.get(device["collector_sha256"])
            device["transport"] = holder.get("dialect", "at") if holder else None
            device["listener_port"] = holder.get("listener_port") if holder else None
            device["capabilities"] = self.transport_capabilities(device)
            device["capability_reason"] = None
            if accepted:
                device["capability_reason"]="Experimental profile: device compatibility is inferred. Implemented writable settings are available after fresh read checks."
                if not fields_for(device["profile_id"]):
                    device["capability_reason"]="Monitoring is available; no source-defined setting controls are implemented for this profile yet."
                if device["profile_change_required"]:
                    device["capability_reason"]="The accepted profile evidence changed. Recheck this profile and review the new proposal before control resumes."
            device["route"] = {"outer": list(holder["reader"].route), "inner_slave": holder["reader"].slave} if holder and holder.get("dialect") == "binary" else None
            device["transport_counters"] = dict(holder["reader"].counters) if holder and holder.get("dialect") == "binary" else {}
            device["last_tid"] = getattr(holder.get("reader"), "_tid", None) if holder else None
            device["link_history"] = list(self.links.rows[device["device_id"]])[-12:]
            device["collector_channels"] = len(self._channels.get(device["collector_sha256"], []))
            observed = self.observations.get(device["device_id"])
            self._poll_intervals[device["device_id"]] = device["poll_interval"]
            device["telemetry_ttl_seconds"] = self.telemetry_ttl_for(device["device_id"])
            device["stale"] = observed is None or not observed.available(monotonic(), device["telemetry_ttl_seconds"])
            device["profile_layers"] = describe_profile(device["profile_id"], identity=self.native_identity.get(device["device_id"]),
                binding=(accepted or {}).get("binding"), basis=(accepted or {}).get("basis"),
                evidence="recheck_required" if device["profile_change_required"] else "saved" if device["stale"] or not device["connected"] or not device["enabled"] else "observed")
            device["age_seconds"] = None if observed is None else round(observed.age(monotonic()), 1)
            device["observed_at"] = None if observed is None else observed.observed_utc
            device["last_issue"] = next((event for event in reversed(self.issues) if event.get("device_id") == device["device_id"]), None)
            device["telemetry"] = None if device["stale"] or not device["enabled"] else observed.values
            device["settings"] = self.settings.get(device["device_id"], {})
            freshness = self.settings_freshness(device)
            device.update({"settings_" + key: freshness[key] for key in
                           ("available", "current_session", "age_seconds", "ttl_seconds", "blocked_reason")})
            device["parameter_freshness"] = {key: self.settings_freshness(device, key) for key in device["settings"]}
            device["control_availability"] = self.control_availability(device)
            device["parameter_availability"] = {key: self.control_availability(device, key) for key in device["settings"]}
            device["settings_refresh_interval"] = max(self.settings_refresh_interval, device["poll_interval"])
            device["operation_recovery"] = self.operation_recovery.get(device["device_id"])
            device["poll_backoff_seconds"] = max(0, round(self._next_poll.get(device["device_id"], 0) - monotonic(), 1))
            device["module"] = self.module_info.get(device["collector_sha256"])
            device["poll_error_count"] = self.poll_errors[device["device_id"]]
            device["connection_options"] = self.callback.saved.get(device["device_id"], {"method": "redirect", "collector_ip": ""})
            device["connection_error"] = "callback_identity_mismatch" if device["device_id"] in self.callback.blocked else None
            device["incidents"] = self.incidents.view(device["device_id"])
            device["setting_choices"] = getattr(holder["reader"],"setting_choices",{}) if holder and "reader" in holder else {}
        return {
            "runtime_id": self.runtime_id,
            "journal": {k: journal[k] for k in ("remaining_operations", "capacity_warning") if k in journal},
            "connection_requests": [self.callback.view(r) for r in self.callback.requests.values()],
            "started_at": self.started_at,
            "last_error_at": self.last_error_at,
            "listening": bool(self.servers),
            "listeners": self.listeners, "degraded": (any(not item["bound"] for item in self.listeners)
                or any(not item["alive"] or item["last_error"] for item in self.scheduler_health().values())
                or bool(getattr(self.storage, "integrity_failed", False))),
            "bootstrap_preference": self.bootstrap_preference,
            "compatibility": self.compatibility.view(),
            "incidents": self.incidents.view(),
            "discovery": list(stages.values())[-8:],
            "profile_searches":[self.search_view(key) for key in self.profile_searches],
            "profile_catalogue":catalogue_view(),
            "rejected": self.rejected,
            "candidates": pending,
            "pending": pending,
            "devices": devices,
            "observation": observation,
        }
