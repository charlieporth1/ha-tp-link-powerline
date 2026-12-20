"""Config flow for TP-Link Powerline."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .const import (
    CONF_FORCE,
    CONF_INTERFACE,
    CONF_SCAN_INTERVAL,
    CONF_TIMEOUT,
    CONF_VLANS,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_TIMEOUT,
    DOMAIN,
    VLANS_AUTO,
)
from .coordinator import PowerlineConfigEntry
from .protocol import (
    ALL_VLANS,
    PowerlineClient,
    PowerlineError,
    format_vlans,
    list_interfaces,
    parse_vlans,
)


def _is_auto(text: str) -> bool:
    return text.strip().lower() == VLANS_AUTO


def _discover(interface: str, timeout: float, vlans: str) -> tuple[bool, str]:
    """Run discovery; return (adapters found, VLAN list to store). Blocking.

    "auto" scans the whole trunk once and stores only the VLANs that answered.
    """
    auto = _is_auto(vlans)
    vids = ALL_VLANS if auto else parse_vlans(vlans)
    found = PowerlineClient(interface, timeout, vids).discover()
    if auto:
        vids = tuple({adapter.vlan for adapter in found.values()})
    return bool(found), format_vlans(vids)


def _common_schema(defaults: dict[str, Any]) -> dict:
    return {
        # suggested_value, not default: a cleared field must stay empty (untagged).
        vol.Optional(
            CONF_VLANS, description={"suggested_value": defaults.get(CONF_VLANS, "")}
        ): str,
        vol.Required(
            CONF_SCAN_INTERVAL, default=defaults.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        ): NumberSelector(NumberSelectorConfig(min=10, max=3600, step=5, unit_of_measurement="s", mode=NumberSelectorMode.BOX)),
        vol.Required(
            CONF_TIMEOUT, default=defaults.get(CONF_TIMEOUT, DEFAULT_TIMEOUT)
        ): NumberSelector(NumberSelectorConfig(min=0.2, max=5, step=0.1, unit_of_measurement="s", mode=NumberSelectorMode.BOX)),
    }


class PowerlineConfigFlow(ConfigFlow, domain=DOMAIN):
    """Pick the host network interface the adapters are reachable on."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        placeholders = {"count": "0", "adapters": "-"}
        if user_input is not None:
            iface = user_input[CONF_INTERFACE].strip()
            await self.async_set_unique_id(iface)
            self._abort_if_unique_id_configured()
            vlans = user_input.get(CONF_VLANS, "")
            try:
                found, stored_vlans = await self.hass.async_add_executor_job(
                    _discover, iface, float(user_input[CONF_TIMEOUT]), vlans
                )
            except ValueError:
                errors[CONF_VLANS] = "invalid_vlans"
            except PowerlineError as err:
                errors["base"] = "permission" if "permission" in str(err) else "cannot_open"
                placeholders["error"] = str(err)
            else:
                # A scan that found nothing leaves no VLAN to poll, so force cannot apply.
                if found or (user_input.get(CONF_FORCE) and not _is_auto(vlans)):
                    data = {
                        CONF_INTERFACE: iface,
                        CONF_VLANS: stored_vlans,
                        CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL]),
                        CONF_TIMEOUT: float(user_input[CONF_TIMEOUT]),
                    }
                    return self.async_create_entry(title=f"Powerline ({iface})", data=data)
                errors["base"] = "no_adapters_trunk" if _is_auto(vlans) else "no_adapters"

        interfaces = await self.hass.async_add_executor_job(list_interfaces)
        defaults = user_input or {}
        schema = vol.Schema(
            {
                vol.Required(CONF_INTERFACE, default=defaults.get(CONF_INTERFACE, interfaces[0] if interfaces else "eth0")): SelectSelector(
                    SelectSelectorConfig(options=interfaces, custom_value=True, mode=SelectSelectorMode.DROPDOWN)
                ),
                **_common_schema(defaults),
                vol.Optional(CONF_FORCE, default=False): bool,
            }
        )
        placeholders.setdefault("error", "")
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors, description_placeholders=placeholders)

    @staticmethod
    @callback
    def async_get_options_flow(entry: PowerlineConfigEntry) -> OptionsFlow:
        return PowerlineOptionsFlow()


class PowerlineOptionsFlow(OptionsFlow):
    """Change VLANs, polling interval and reply timeout."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        placeholders = {"error": ""}
        if user_input is not None:
            vlans = user_input.get(CONF_VLANS, "")
            timeout = float(user_input[CONF_TIMEOUT])
            try:
                if _is_auto(vlans):
                    found, vlans = await self.hass.async_add_executor_job(
                        _discover, self.config_entry.data[CONF_INTERFACE], timeout, vlans
                    )
                    if not found:
                        errors["base"] = "no_adapters_trunk"
                else:
                    vlans = format_vlans(parse_vlans(vlans))
            except ValueError:
                errors[CONF_VLANS] = "invalid_vlans"
            except PowerlineError as err:
                errors["base"] = "cannot_open"
                placeholders["error"] = str(err)
            if not errors:
                return self.async_create_entry(
                    data={
                        CONF_VLANS: vlans,
                        CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL]),
                        CONF_TIMEOUT: timeout,
                    }
                )
        current = {**self.config_entry.data, **self.config_entry.options, **(user_input or {})}
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(_common_schema(current)),
            errors=errors,
            description_placeholders=placeholders,
        )
