"""Bounded per-device connection timeline. Never store addresses or wire data."""
import asyncio
from collections import defaultdict, deque
from datetime import datetime, timezone
from time import monotonic

from .storage import StorageError

LIMIT = 256


class LinkHistory:
    def __init__(self, storage):
        self.storage = storage
        self.rows = defaultdict(lambda: deque(maxlen=LIMIT))
        self.pending = deque(maxlen=512)
        self.writer = None
        self.dropped = 0
        self.error = None
        self.retry_after = 0
        self.offline = {}

    async def load(self, devices):
        if not hasattr(self.storage, "link_history"):
            return
        for device in devices:
            key = device["device_id"]
            self.rows[key].extend(await asyncio.to_thread(self.storage.link_history, key))

    def record(self, device_id, event, holder=None, *, reason=None, port=None, retry=None,
               live_channels=None, ack_length=None, register_address=None):
        if not device_id:
            return
        row = {"at": datetime.now(timezone.utc).isoformat(), "event": event}
        if holder:
            row.update(transport=holder.get("dialect"), port=holder.get("listener_port"),
                       tid=getattr(holder.get("reader"), "_tid", None))
        if port is not None:
            row["port"] = port
        if reason:
            row["reason"] = reason
        if retry is not None:
            row["retry_seconds"] = retry
        if live_channels is not None:
            row["live_channels"] = live_channels
        if ack_length is not None:
            row.update(ack_length=ack_length, register_address=register_address)
        if event == "owner_lost":
            self.offline.setdefault(device_id, monotonic())
        if event == "settings_ready" and device_id in self.offline:
            row["recovery_seconds"] = round(monotonic() - self.offline.pop(device_id), 3)
        self.rows[device_id].append(row)
        if hasattr(self.storage, "save_link_events"):
            if len(self.pending) == self.pending.maxlen:
                self.dropped += 1
            self.pending.append((device_id, row))

    def tick(self):
        if self.pending and monotonic() >= self.retry_after and (self.writer is None or self.writer.done()):
            self.writer = asyncio.create_task(self._flush())

    async def _flush(self):
        batch = list(self.pending)
        self.pending.clear()
        try:
            await self.storage.save_link_events(batch)
            self.error = None
        except Exception as error:
            self.error = str(error) if isinstance(error, StorageError) else type(error).__name__
            self.retry_after = monotonic() + 5
            self.dropped += max(0, len(batch) + len(self.pending) - self.pending.maxlen)
            self.pending = deque([*batch, *self.pending], maxlen=self.pending.maxlen)

    async def close(self):
        if self.writer:
            await self.writer
        if self.pending:
            await self._flush()
