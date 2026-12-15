"""Coalesce concurrent platform refreshes without retaining a stale inventory."""
import asyncio


async def async_inventory(hass, runtime):
    task = runtime.get("inventory_read")
    if task is None or task.done():
        task = hass.async_add_executor_job(runtime["storage"].inventory)
        runtime["inventory_read"] = task
    return await asyncio.shield(task)
