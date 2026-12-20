"""Diagnostics for TP-Link Powerline."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.core import HomeAssistant

from .coordinator import PowerlineConfigEntry


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: PowerlineConfigEntry) -> dict[str, Any]:
    coordinator = entry.runtime_data
    return {
        "entry": {**entry.data, **entry.options},
        "online": sorted(coordinator.data.online),
        "adapters": {mac: asdict(state) for mac, state in coordinator.data.adapters.items()},
    }
