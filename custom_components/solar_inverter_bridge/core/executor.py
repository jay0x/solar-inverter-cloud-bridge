"""Runtime-owned work, admission limits and non-renewable decision budgets."""
import asyncio
from contextlib import asynccontextmanager
from functools import wraps
from math import isfinite
from time import monotonic


class CommandQueueTimeout(ValueError):
    """This caller never acquired the executor."""


async def settle(awaitable):
    """Delay cancellation (including repeated cancellation) until cleanup settles."""
    task = asyncio.ensure_future(awaitable)
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
    result = task.result()
    if cancelled:
        raise asyncio.CancelledError
    return result


def managed(method):
    @wraps(method)
    async def run(self, device_id, *args, **kwargs):
        return await self._owned(device_id, method, self, device_id, *args, **kwargs)
    return run


class ExecutorMixin:
    def _check_admission(self, device_id):
        if self._closing or self._unloading:
            raise ConnectionError("bridge_closing")
        if self._queued.get(device_id, 0) >= 16 or len(self._commands) >= 64:
            raise ValueError("command_queue_full")

    async def _owned(self, device_id, method, *args, **kwargs):
        self._check_admission(device_id)
        task = asyncio.create_task(method(*args, **kwargs))
        self._queued[device_id] = self._queued.get(device_id, 0) + 1
        self._commands.add(task)
        try:
            try:
                return await task
            except asyncio.CancelledError:
                if self._closing and not asyncio.current_task().cancelling():
                    # The runtime, not the external controller, was stopped.
                    raise ConnectionError("bridge_closing") from None
                raise
        finally:
            self._commands.discard(task)
            self._queued[device_id] -= 1
            if not self._queued[device_id]:
                self._queued.pop(device_id)
                self._turns.pop(device_id, None)

    @asynccontextmanager
    async def _command_slot(self, device_id, seconds=30):
        lock = self._command_lock(device_id)
        try:
            async with asyncio.timeout(seconds):
                await lock.acquire()
        except TimeoutError as error:
            raise CommandQueueTimeout("command_queue_timeout") from error
        try:
            if self._closing or self._unloading:
                raise ConnectionError("bridge_closing")
            yield
        finally:
            lock.release()

    def _check_decision(self, decision):
        if self._closing or self._unloading:
            raise ConnectionError("bridge_closing")
        if getattr(self.storage, "integrity_failed", False):
            from .storage import StorageError
            raise StorageError("storage_corrupt")
        if decision is None:
            return
        deadline, guard = decision
        if not isfinite(deadline) or monotonic() >= deadline:
            raise ValueError("decision_expired")
        if guard is not None and guard() is not True:
            raise ValueError("decision_revoked")

    async def apply_decision(self, device_id, key, value, operation_id, *, expected_value,
                             deadline, guard, actor_name=None):
        """In-process controller v1. The guard must be synchronous and side-effect free."""
        if expected_value is None or not callable(guard) or not isfinite(deadline):
            raise ValueError("invalid_decision")
        return await self.apply(device_id, key, value, operation_id, expected_value=expected_value,
                                actor_name=actor_name, decision=(deadline, guard))
