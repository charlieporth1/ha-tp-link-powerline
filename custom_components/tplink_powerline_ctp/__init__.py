"""TP-Link Powerline integration for Home Assistant."""

from __future__ import annotations

from homeassistant.core import HomeAssistant

from .const import PLATFORMS
from .coordinator import PowerlineConfigEntry, PowerlineCoordinator


async def async_setup_entry(hass: HomeAssistant, entry: PowerlineConfigEntry) -> bool:
    """Set up a powerline network from a config entry."""
    coordinator = PowerlineCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: PowerlineConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_reload(hass: HomeAssistant, entry: PowerlineConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
