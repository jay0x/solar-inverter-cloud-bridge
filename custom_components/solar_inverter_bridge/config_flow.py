"""One local config entry. No endpoint or API key."""

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import DOMAIN, NAME
from .core.identity import normalize_sources
from .network_hints import async_network_hints


class SolarInverterBridgeConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Create the single local bridge."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return SolarInverterBridgeOptionsFlow()

    async def async_step_user(self, user_input=None):
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        errors = {}
        default = user_input.get("allowed_sources", "") if user_input is not None else (await async_network_hints(self.hass))["subnet"]
        if user_input is not None:
            try:
                sources = normalize_sources(user_input.get("allowed_sources", ""))
            except ValueError:
                errors["allowed_sources"] = "invalid_allowed_sources"
            else:
                await self.async_set_unique_id(DOMAIN)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title=NAME, data={}, options={"allowed_sources": sources})
        return self.async_show_form(step_id="user", data_schema=vol.Schema({vol.Optional("allowed_sources", default=default): str}), errors=errors)

    async def async_step_import(self, user_input=None):
        """Create the single entry from an explicit local bootstrap."""
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        options = self.hass.data.get(DOMAIN, {}).get("import_options", {})
        return self.async_create_entry(
            title=NAME,
            data={},
            options={"allowed_sources": normalize_sources(options.get("allowed_sources") or [])},
        )


class SolarInverterBridgeOptionsFlow(config_entries.OptionsFlow):
    async def async_step_init(self, user_input=None):
        from .core.bounded_recovery import KEYS
        errors = {}
        runtime = self.config_entry.runtime_data
        devices = await self.hass.async_add_executor_job(runtime["storage"].list_devices) if runtime else []
        choices = [d["device_id"] for d in devices]
        if user_input is not None:
            try:
                sources = normalize_sources(user_input.get("allowed_sources", ""))
            except ValueError:
                errors["allowed_sources"] = "invalid_allowed_sources"
            else:
                selected = user_input.get("bounded_recovery_devices", [])
                keys = user_input.get("bounded_recovery_keys", [])
                if (not set(selected) <= set(choices) or not set(keys) <= KEYS
                        or (bool(selected) != bool(keys))):
                    errors["base"] = "invalid_bounded_recovery"
                else:
                    return self.async_create_entry(title="", data={**self.config_entry.options, "allowed_sources": sources,
                        "bootstrap_preference": user_input.get("bootstrap_preference", "auto"),
                        "bounded_recovery_devices": selected, "bounded_recovery_keys": keys})
        default = ", ".join(self.config_entry.options.get("allowed_sources", []))
        return self.async_show_form(step_id="init", data_schema=vol.Schema({
            vol.Optional("allowed_sources", default=default): str,
            vol.Optional("bootstrap_preference", default=self.config_entry.options.get("bootstrap_preference", "auto")): vol.In(["auto", "at", "binary"]),
            vol.Optional("bounded_recovery_devices", default=self.config_entry.options.get("bounded_recovery_devices", [])):
                selector.SelectSelector(selector.SelectSelectorConfig(options=choices, multiple=True)),
            vol.Optional("bounded_recovery_keys", default=self.config_entry.options.get("bounded_recovery_keys", [])):
                selector.SelectSelector(selector.SelectSelectorConfig(options=sorted(KEYS), multiple=True)),
        }), errors=errors)
