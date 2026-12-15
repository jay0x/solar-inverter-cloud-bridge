"""Targeted EyeBond callback bootstrap; telemetry/control still use one TCP owner.

Wire fact: set>server=<IPv4>:<TCP port>; sent to UDP 58899. References:
ha-dessmonitor local/scanner.py and ha-eybond-local collector/discovery.py.
Only the canonical command is sent; no broadcast or guessed firmware variants.
"""

import asyncio
from contextlib import AsyncExitStack
from ipaddress import IPv4Address, IPv4Network
import socket
from time import monotonic
import uuid

from .identity import peer_allowed

NETWORKS = tuple(IPv4Network(s) for s in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8"))
AUTO_RECOVERY_SECONDS = 20
CALLBACK_RETRY = (10, 30, 60, 120)
FALLBACK_HOLD = 30
RETURN_COOLDOWN = 120


def local_ip(value):
    try:
        address = IPv4Address(value)
    except (ValueError, TypeError) as error:
        raise ValueError("invalid_callback_address") from error
    if not any(address in network for network in NETWORKS) or str(address).endswith((".0", ".255")):
        raise ValueError("invalid_callback_address")
    return str(address)


def options(method="auto", collector_ip="", callback_host="", callback_port=8899, udp_port=58899,
            preferred_transport="last"):
    if method not in ("auto", "callback", "redirect"):
        raise ValueError("invalid_connection_method")
    if preferred_transport not in ("last", "binary", "at") or (method != "auto" and preferred_transport != "last"):
        raise ValueError("invalid_preferred_transport")
    preference = {"preferred_transport": preferred_transport} if preferred_transport != "last" else {}
    ip = local_ip(collector_ip) if collector_ip else ""
    if not ip:
        if method == "callback":
            raise ValueError("invalid_callback_address")
        return {"method": method, "collector_ip": "", **preference}
    if type(callback_port) is not int or not 1024 <= callback_port <= 65535 or callback_port in (18899, 38899):
        raise ValueError("invalid_callback_port")
    if type(udp_port) is not int or not 1 <= udp_port <= 65535:
        raise ValueError("invalid_callback_udp_port")
    saved = {"method": method, "collector_ip": ip, "callback_port": callback_port, "udp_port": udp_port, **preference}
    if callback_host:
        saved["callback_host"] = local_ip(callback_host)
    elif method != "redirect":
        raise ValueError("invalid_callback_address")
    return saved


def payload(config):
    return f"set>server={config['callback_host']}:{config['callback_port']};".encode("ascii")


async def send_callback(config):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setblocking(False)
        sock.bind((config["callback_host"], 0))
        await asyncio.get_running_loop().sock_sendto(sock, payload(config), (config["collector_ip"], config["udp_port"]))


class CallbackConnections:
    def __init__(self, service):
        self.service = service
        self.saved = {}
        self.requests = {}
        self.next_attempt = {}
        self.failures = {}
        self.next_return = {}
        self.ports = set()
        self.blocked = set()
        self.lock = asyncio.Lock()
        self.change_lock = asyncio.Lock()
        self.switching = set()
        self.identities = {}
        self.preferred = {}

    def configure(self, records):
        updated = {key: options(**record) for key, record in records.items()}
        for identity, device_id in self.identities.items():
            if self.saved.get(device_id) != updated.get(device_id):
                self.preferred.pop(identity, None)
                self.failures.pop(device_id, None)
                self.next_return.pop(device_id, None)
                self.next_attempt.pop(device_id, None)
        self.blocked = {key for key in self.blocked if self.saved.get(key) == updated.get(key) and key in updated}
        self.saved = updated

    def owner_allowed(self, holder):
        device_id = self.identities.get(holder["identity_sha256"])
        if device_id in self.switching:
            return False
        config = self.saved.get(device_id)
        if config and config["method"] != "auto":
            return self._route_matches(holder, config)
        if config and config.get("preferred_transport") and config["preferred_transport"] == holder.get("dialect"):
            return True
        previous = self.preferred.get(holder["identity_sha256"])
        if previous is None:
            return True
        if self._path(holder) == previous["path"]:
            return True
        if self.service._connected(previous["holder"]):
            return False
        self.owner_lost(previous["holder"])
        return monotonic() - previous["lost_at"] >= AUTO_RECOVERY_SECONDS

    @staticmethod
    def _path(holder):
        return (holder.get("dialect"), holder.get("listener_port"))

    def remember_owner(self, holder):
        """Only a successful full settings read renews the preferred path."""
        self.preferred[holder["identity_sha256"]] = {
            "holder": holder, "path": self._path(holder), "lost_at": None}
        if holder.get("listener_port") in self.ports:
            device_id = self.identities.get(holder["identity_sha256"])
            self.failures.pop(device_id, None)
            if device_id in self.next_attempt:
                # Don't carry the last outage's long backoff into a new loss.
                self.next_attempt[device_id] = min(self.next_attempt[device_id], monotonic() + CALLBACK_RETRY[0])

    def owner_lost(self, holder):
        previous = self.preferred.get(holder["identity_sha256"])
        if previous and previous["holder"] is holder and previous["lost_at"] is None:
            previous["lost_at"] = monotonic()

    def _route_matches(self, holder, config):
        if config["method"] == "auto":
            return True
        if config["method"] == "redirect":
            return holder["listener_port"] not in self.ports
        return holder["listener_port"] == config["callback_port"] and holder["source"] == config["collector_ip"]

    def _prune_requests(self):
        now = monotonic()
        self.requests = {key: record for key, record in self.requests.items()
                         if now < record.get("retain_until", record["expires"])}

    def live(self, holder):
        return (not self.service._closing and not holder["closed"].is_set()
                and not holder["writer"].is_closing() and not holder["reader"].at_eof())

    def recovery_slot(self, holder, live):
        """Called only after source, full identity and callback request admission."""
        identity = holder["identity_sha256"]
        did = self.identities.get(identity)
        config = self.saved.get(did, {})
        port = holder["listener_port"]
        return (len(live) == 4 and port in self.ports and port == config.get("callback_port")
                and config.get("method") in ("callback", "auto")
                and holder["source"] == config.get("collector_ip")
                and did not in self.blocked and did not in self.switching
                and self.owner_allowed(holder)
                and not any(h["listener_port"] == port and h["source"] == holder["source"]
                            and h["dialect"] == holder["dialect"] for h in live)
                and (not self.service._connected(self.service.connections.get(identity))
                     or config.get("preferred_transport") == holder["dialect"]))

    async def ensure_listener(self, config):
        port = config["callback_port"]
        if port in self.ports:
            return
        if len(self.ports) >= 4:
            raise ValueError("callback_listener_capacity")
        server = await asyncio.start_server(self.service._accept, self.service._listen_host, port, limit=8192)
        if self.service._closing:
            server.close()
            await server.wait_closed()
            raise ConnectionError("bridge_stopping")
        self.service.servers.append(server)
        self.service.listeners.append({"requested_port": port, "bound": True, "port": port, "purpose": "callback"})
        self.ports.add(port)

    async def change(self, request_id, device_id, config, persist):
        return await self.service._owned(device_id, self._change, request_id, device_id, config, persist)

    async def _change(self, request_id, device_id, config, persist):
        """Save an existing enrollment's route without overlapping inverter I/O.

        persist is a synchronous HA config-entry update. A failed callback remains
        a saved preference with an explicit attempt result, never a confirmed link.
        """
        from .storage import StorageError
        uuid.UUID(request_id)
        config = options(**config)
        service = self.service
        async with self.change_lock:
            device = await asyncio.to_thread(service.storage.device, device_id)
            if device is None:
                raise ValueError("device_not_found")
            identity = device["collector_sha256"]
            self.identities[identity] = device_id
            self._prune_requests()
            previous = self.requests.get(request_id)
            if previous:
                if (previous["config"] != config or previous["device_id"] != device_id
                        or self.saved.get(device_id) != config):
                    raise ValueError("connection_request_conflict")
                return self.view(previous)
            if config["method"] != "redirect":
                if config["collector_ip"] and not peer_allowed(config["collector_ip"], service.sources):
                    raise ValueError("callback_source_not_allowed")
                if any(self.live(h) and h["source"] == config["collector_ip"] and key != identity
                       for key, channels in service._channels.items() for h in channels):
                    raise ValueError("callback_identity_mismatch")
            if len(self.requests) >= 32:
                raise ValueError("connection_request_capacity")
            job = service._profile_jobs.get(identity)
            if job and not job.done():
                raise ValueError("collector_missing_or_busy")
            self.switching.add(device_id)
            try:
                # Let an existing cycle (including reconciliation) finish before
                # taking the command lock. Never cancel a possible write.
                poll = service._polling.get(device_id)
                if poll:
                    async with asyncio.timeout(90):
                        await asyncio.shield(poll)
                async with service._command_slot(device_id):
                    if service._closing:
                        raise ConnectionError("bridge_stopping")
                    if await asyncio.to_thread(service.storage.has_unresolved, device_id):
                        raise StorageError("device_busy_or_unresolved")
                    device = await asyncio.to_thread(service.storage.device, device_id)
                    if device is None:
                        raise ValueError("device_not_found")
                    async with AsyncExitStack() as stack:
                        old = service.connections.get(identity)
                        if old is not None:
                            await stack.enter_async_context(old["lock"])
                        await stack.enter_async_context(self.lock)
                        if config["collector_ip"] and config["method"] != "redirect":
                            await self.ensure_listener(config)
                        # No await between saving the preference and releasing
                        # the old owner. Old sockets stay heartbeat-only.
                        persist(config)
                        self.saved[device_id] = config
                        self.preferred.pop(identity, None)
                        self.identities[identity] = device_id
                        self.blocked.discard(device_id)
                        for record in self.requests.values():
                            if record["device_id"] == device_id:
                                record.update(state="superseded", expires=monotonic())
                        old = service.connections.pop(identity, None)
                        if old:
                            service._link_lost(old, "connection_preference_changed")
                        service.candidates.pop(identity, None)
                        for cache in (service.observations, service._settings_observed, service._settings_sessions):
                            cache.pop(device_id, None)
                        self.switching.discard(device_id)
                        channels = list(service._channels.get(identity, []))
                        if old in channels:
                            channels.remove(old)
                            channels.insert(0, old)
                        for holder in channels:
                            if holder["primary"] and self.live(holder) and self.owner_allowed(holder):
                                service._select_owner(holder, "connection_preference_changed")
                                break
                        self.next_return.pop(device_id, None)
                        self.failures.pop(device_id, None)
                        self.next_attempt.pop(device_id, None)
                    if not device["enabled"]:
                        self.next_attempt.pop(device_id, None)
                        record = {"request_id": request_id, "config": config, "expected_identity": identity,
                                  "request_identity": identity, "device_id": device_id, "state": "saved_paused",
                                  "sent": False, "expires": monotonic() + 600, "retain_until": monotonic() + 600}
                        self.requests[request_id] = record
                        return self.view(record)
                    try:
                        return await self.connect(request_id, config, expected_identity=identity, device_id=device_id)
                    except OSError as error:
                        await service.record_issue(error, device_id, "callback")
                        record = self.requests.get(request_id)
                        if record:
                            return self.view(record)
                        raise
            finally:
                self.switching.discard(device_id)
                service._notify()

    def view(self, record):
        state = record["state"]
        identity = record.get("collector_sha256") or record.get("expected_identity")
        owner = self.service.connections.get(identity)
        if state == "waiting_for_connection" and self.service._connected(owner):
            state = "connected"
        holders = ([owner] if owner else []) if record["device_id"] else self.service._channels.get(identity, [])
        if state != "waiting_for_connection" and monotonic() >= record["expires"]:
            state = "timed_out"
        elif state == "connected" and not any(self.service._connected(h) and
                self._route_matches(h, record["config"])
                for h in holders):
            state = "disconnected"
        return {"request_id": record["request_id"], "state": state,
                "connection_method": record["config"]["method"], "collector_ip": record["config"]["collector_ip"],
                "collector_sha256": record.get("collector_sha256"), "reason": record.get("reason"),
                 "callback_port": record["config"].get("callback_port"), "device_id": record["device_id"], "sent": record["sent"]}

    async def connect(self, request_id, config, *, expected_identity=None, device_id=None, _automatic=False,
                      _prefer_binary=False):
        uuid.UUID(request_id)
        config = options(**config)
        async with self.lock:
            if self.service._closing:
                raise ConnectionError("bridge_stopping")
            self._prune_requests()
            if request_id in self.requests:
                record = self.requests[request_id]
                if record["config"] != config or record["request_identity"] != expected_identity:
                    raise ValueError("connection_request_conflict")
                return self.view(record)
            if _automatic:
                # The old request remains valid until a replacement is due.
                # Only supersede a wait for this exact enrollment and route.
                for old in self.requests.values():
                    if (old["device_id"] == device_id and old["expected_identity"] == expected_identity
                            and old["config"] == config and old["state"] == "waiting"
                            and monotonic() >= old.get("retry_at", old["expires"])):
                        old.update(state="timed_out", expires=monotonic())
                # Retain manual IDs for idempotent request lookup.
                self.requests = {key: record for key, record in self.requests.items()
                                 if not (record.get("automatic") and record["device_id"] == device_id
                                         and record["request_identity"] == expected_identity
                                         and (record["state"] != "waiting" or monotonic() >= record["expires"]))}
            if len(self.requests) >= 32:
                raise ValueError("connection_request_capacity")
            ip = config["collector_ip"]
            if config["method"] != "redirect" and ip and not peer_allowed(ip, self.service.sources):
                raise ValueError("callback_source_not_allowed")
            record = {"request_id": request_id, "config": config, "expected_identity": expected_identity, "request_identity": expected_identity,
                      "device_id": device_id, "state": "waiting", "sent": False, "expires": monotonic() + 120,
                      "retain_until": monotonic() + 600, "automatic": _automatic}
            if config["method"] == "redirect" or not ip:
                holder = self.service.connections.get(expected_identity)
                record["state"] = "connected" if self.service._connected(holder) else "waiting_for_connection"
                if record["state"] == "connected":
                    record["collector_sha256"] = expected_identity
                self.requests[request_id] = record
                return self.view(record)
            existing = [h for h in self.service.connections.values() if h["source"] == ip and self.service._connected(h)]
            if existing:
                if len(existing) != 1 or (expected_identity and existing[0]["identity_sha256"] != expected_identity):
                    raise ValueError("callback_identity_mismatch")
                holder = existing[0]
                if config["method"] == "callback" and holder["listener_port"] != config["callback_port"]:
                    raise ValueError("collector_already_connected")
                if not _prefer_binary or holder.get("dialect") == "binary":
                    record.update(state="connected", collector_sha256=holder["identity_sha256"], expires=monotonic() + 600)
                    self.requests[request_id] = record
                    return self.view(record)
            if any(r["config"]["collector_ip"] == ip and r["state"] == "waiting" and monotonic() < r["expires"]
                   for r in self.requests.values()):
                raise ValueError("callback_already_pending")
            port = config["callback_port"]
            await self.ensure_listener(config)
            self.requests[request_id] = record
            # Sent means a send was attempted, never that the collector accepted it.
            record["sent"] = True
            if device_id:
                index = self.failures.get(device_id, 0)
                # Probing alongside a fallback must not impose its two-minute
                # throttle on recovery if that working owner subsequently fails.
                delay = CALLBACK_RETRY[0] if _prefer_binary else CALLBACK_RETRY[index]
                self.next_attempt[device_id] = monotonic() + delay
                if _prefer_binary:
                    record["probe_until"] = monotonic() + RETURN_COOLDOWN
                else:
                    self.failures[device_id] = min(index + 1, len(CALLBACK_RETRY) - 1)
                record["retry_at"] = self.next_attempt[device_id]
                self.service.links.record(device_id, "callback_requested", port=port,
                                          reason="preferred_transport" if _prefer_binary else None,
                                          retry=RETURN_COOLDOWN if _prefer_binary else delay)
            try:
                await send_callback(config)
            except (OSError, asyncio.CancelledError):
                record.update(state="failed", reason="callback_send_unconfirmed")
                self.service.links.record(device_id, "callback_send_unconfirmed", port=port)
                raise
            self.service.compatibility.emit("callback_requested", request_id=request_id, listener_port=port)
            return self.view(record)

    def admit(self, source, port, identity):
        if port not in self.ports:
            return True
        matching = [r for r in self.requests.values() if r["config"]["collector_ip"] == source
                    and r["config"]["method"] != "redirect"
                    and r["config"].get("callback_port") == port and monotonic() < r["expires"]
                    and r["state"] in ("waiting", "connected")]
        if not matching:
            self.service.links.record(self.identities.get(identity), "callback_rejected",
                                      port=port, reason="no_matching_request")
            return False
        valid = False
        for record in matching:
            if record["expected_identity"] and record["expected_identity"] != identity:
                record.update(state="failed", reason="callback_identity_mismatch")
                if record["device_id"]:
                    self.blocked.add(record["device_id"])
                    self.service.links.record(record["device_id"], "callback_rejected",
                                              port=port, reason="identity_mismatch")
            else:
                if record["state"] == "waiting":
                    record.update(expires=monotonic() + 600, retain_until=monotonic() + 600)
                record.update(state="connected", collector_sha256=identity)
                valid = True
        if valid:
            self.service.links.record(self.identities.get(identity), "callback_identified", port=port)
        return valid

    def enrollment_options(self, request_id, identity):
        record = self.requests.get(request_id)
        if record is None:
            raise ValueError("connection_request_expired")
        # Redirect IPs are saved hints. The selected TCP candidate's full PN and
        # native verification are checked by service.enroll(), as without an IP.
        if record["config"]["method"] != "redirect" and record["config"]["collector_ip"]:
            if monotonic() >= record["expires"]:
                raise ValueError("connection_request_expired")
            if record.get("collector_sha256") != identity or record["state"] != "connected":
                raise ValueError("callback_identity_mismatch")
        return dict(record["config"])

    def bind(self, request_id, device_id, identity):
        config = self.enrollment_options(request_id, identity)
        self.requests[request_id].update(expected_identity=identity, device_id=device_id)
        self.identities[identity] = device_id
        return config

    async def reconnect(self, device):
        config = self.saved.get(device["device_id"])
        if not config or not config.get("collector_ip") or config["method"] == "redirect":
            return
        previous = self.preferred.get(device["collector_sha256"])
        if (config["method"] == "auto" and config.get("preferred_transport") != "binary" and previous
                and previous["path"][1] not in self.ports):
            self.owner_lost(previous["holder"])
            if monotonic() - previous["lost_at"] < AUTO_RECOVERY_SECONDS:
                # Let the previous redirected path return before requesting a
                # different callback path. Existing passive channels keep heartbeats.
                return
        if monotonic() < self.next_attempt.get(device["device_id"], 0):
            return
        if device["device_id"] in self.blocked:
            return
        self.next_attempt[device["device_id"]] = monotonic() + CALLBACK_RETRY[0]
        try:
            await self.connect(str(uuid.uuid4()), config, expected_identity=device["collector_sha256"],
                               device_id=device["device_id"], _automatic=True)
        except (ValueError, OSError) as error:
            await self.service.record_issue(error, device["device_id"], "callback")

    async def prefer(self, device):
        """Opt-in return only between polls. Never interrupt a command or take two readers."""
        svc = self.service
        did, identity = device["device_id"], device["collector_sha256"]
        config = self.saved.get(did, {})
        wanted = config.get("preferred_transport")
        if config.get("method") != "auto" or not wanted or not device["enabled"]:
            return
        owner = svc.connections.get(identity)
        now = monotonic()
        if (not svc._connected(owner) or owner["dialect"] == wanted or not owner.get("settings_ready")
                or now - owner["owner_since"] < FALLBACK_HOLD or now < self.next_return.get(did, 0)
                or did in self.blocked or did in self.switching or svc._queued.get(did)
                or svc._command_lock(did).locked() or owner["lock"].locked()
                or identity in svc._profile_jobs or svc._unloading
                or device["profile_id"] != "modbus_protocol_4" or svc.profile_acceptances.get(did)):
            return
        candidate = next((h for h in svc._channels.get(identity, []) if h["primary"]
                          and h["dialect"] == wanted and self.live(h)), None)
        if not candidate and (wanted != "binary" or not config.get("collector_ip")
                              or now < self.next_attempt.get(did, 0)
                              or any(r["device_id"] == did and now < r.get("probe_until", 0)
                                     for r in self.requests.values())):
            return
        if candidate and candidate["lock"].locked():
            return
        async with svc._command_slot(did):
            if (await asyncio.to_thread(svc.storage.has_unresolved, did)
                    or await asyncio.to_thread(svc.storage.profile_acceptance, did)):
                return
            current = await asyncio.to_thread(svc.storage.device, did)
            if (not current or not current["enabled"] or current["policy_revision"] != device["policy_revision"]
                    or did in self.switching or not svc._connected(owner) or self.saved.get(did) != config
                    or svc._queued.get(did) or svc._unloading):
                return
            if not candidate:
                try:
                    await self.connect(str(uuid.uuid4()), config, expected_identity=identity,
                                       device_id=did, _automatic=True, _prefer_binary=True)
                except (ValueError, OSError) as error:
                    await svc.record_issue(error, did, "callback")
                return
            # Keep the fallback owner while checking identity under both stream
            # locks. The normal poll performs fresh telemetry and settings reads.
            async with owner["lock"], candidate["lock"]:
                if not self.live(candidate) or not svc._connected(owner):
                    return
                from .exchange import read_identity
                reader = candidate["reader"]
                self.next_return[did] = monotonic() + RETURN_COOLDOWN
                try:
                    async with asyncio.timeout(15):
                        await svc._configure_profile(device, candidate)
                        if wanted == "binary":
                            profile, _, model = await reader.qualify()
                        else:
                            profile, _, model = await read_identity(reader, candidate["writer"])
                        if (profile.profile_id != device["profile_id"]
                                or model != svc.native_identity.get(did, {}).get("model_code")):
                            raise ValueError("preferred_identity_changed")
                except (ValueError, OSError, asyncio.IncompleteReadError, asyncio.CancelledError) as error:
                    reason = "preferred_identity_changed" if str(error) == "preferred_identity_changed" else type(error).__name__
                    svc.links.record(did, "return_failed", candidate, reason=reason)
                    svc._disconnect(candidate)
                    if isinstance(error, asyncio.CancelledError):
                        raise
                    return
                if await asyncio.to_thread(svc.storage.has_unresolved, did):
                    return
                current = await asyncio.to_thread(svc.storage.device, did)
                if (not current or not current["enabled"] or current["policy_revision"] != device["policy_revision"]
                        or not self.live(candidate) or not svc._connected(owner) or did in self.switching
                        or self.saved.get(did) != config or svc._queued.get(did) or svc._unloading):
                    return
                svc._settings_sessions.pop(did, None)
                svc.observations.pop(did, None)
                svc._select_owner(candidate, "preferred_transport")
                svc._notify()
