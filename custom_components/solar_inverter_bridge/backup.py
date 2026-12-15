"""Keep the bridge database consistent while Home Assistant copies config."""

import logging
import asyncio

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN
from .core.executor import settle

_LOGGER = logging.getLogger(__name__)


def _storages(hass: HomeAssistant):
    return [
        entry.runtime_data["storage"]
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.runtime_data and entry.runtime_data.get("storage") is not None
    ]


async def async_pre_backup(hass: HomeAssistant) -> None:
    """Checkpoint and freeze writes before HA copies the database files."""
    locked = []
    async def freeze(storage):
        await hass.async_add_executor_job(storage.begin_backup)
        locked.append(storage)

    async def release():
        for storage in reversed(locked):
            try:
                await hass.async_add_executor_job(storage.end_backup)
            except Exception:
                _LOGGER.exception("Could not release a bridge database freeze")

    try:
        for storage in _storages(hass):
            await settle(freeze(storage))
    except asyncio.CancelledError:
        await settle(release())
        raise
    except Exception as err:
        _LOGGER.error("Bridge database could not be frozen for backup")
        await settle(release())
        raise HomeAssistantError("Bridge database could not be frozen for backup") from err


async def async_post_backup(hass: HomeAssistant) -> None:
    """Release the write freeze after HA finishes copying."""
    await settle(_release_all(hass))


async def _release_all(hass):
    errors = 0
    for storage in _storages(hass):
        try:
            await hass.async_add_executor_job(storage.end_backup)
        except Exception:
            errors += 1
            _LOGGER.exception("Could not release a bridge database freeze")
    if errors:
        raise HomeAssistantError("Bridge database freeze could not be released")
