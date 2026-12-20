"""Polling coordinator for one powerline network (one host interface)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    CONF_INTERFACE,
    CONF_SCAN_INTERVAL,
    CONF_TIMEOUT,
    CONF_VLANS,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_TIMEOUT,
    DOMAIN,
    MAX_MISSES,
    REDISCOVER_EVERY,
)
from .protocol import AdapterState, DiscoveredAdapter, PowerlineClient, PowerlineError, parse_vlans

_LOGGER = logging.getLogger(__name__)

type PowerlineConfigEntry = ConfigEntry[PowerlineCoordinator]


@dataclass
class PowerlineData:
    """Coordinator data: last known state of every adapter ever seen."""

    adapters: dict[str, AdapterState] = field(default_factory=dict)
    online: set[str] = field(default_factory=set)

    def label(self, mac: str) -> str:
        """Friendly label for a MAC: the adapter's name if we know it."""
        state = self.adapters.get(mac)
        return (state.name if state and state.name else mac)


class PowerlineCoordinator(DataUpdateCoordinator[PowerlineData]):
    """Discovers and polls TP-Link powerline adapters over raw Ethernet."""

    config_entry: PowerlineConfigEntry

    def __init__(self, hass: HomeAssistant, entry: PowerlineConfigEntry) -> None:
        opts = {**entry.data, **entry.options}
        self.interface: str = entry.data[CONF_INTERFACE]
        self.client = PowerlineClient(
            self.interface,
            float(opts.get(CONF_TIMEOUT, DEFAULT_TIMEOUT)),
            parse_vlans(opts.get(CONF_VLANS, "")),
        )
        self._known: dict[str, DiscoveredAdapter] = {}
        self._misses: dict[str, int] = {}
        self._polls = 0
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_{self.interface}",
            update_interval=timedelta(seconds=int(opts.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))),
        )

    def _refresh(self) -> PowerlineData:
        prev = self.data or PowerlineData()
        if not self._known or self._polls % REDISCOVER_EVERY == 0 or prev.online != set(self._known):
            for mac, disc in self.client.discover().items():
                self._known[mac] = disc
        self._polls += 1

        states = self.client.poll(self._known)
        data = PowerlineData(adapters=dict(prev.adapters))
        for mac in self._known:
            if mac in states:
                self._misses[mac] = 0
                data.adapters[mac] = states[mac]
                data.online.add(mac)
            else:
                self._misses[mac] = self._misses.get(mac, 0) + 1
                if mac in prev.online and self._misses[mac] < MAX_MISSES:
                    data.online.add(mac)  # tolerate a dropped frame or two
        return data

    async def _async_update_data(self) -> PowerlineData:
        try:
            return await self.hass.async_add_executor_job(self._refresh)
        except PowerlineError as err:
            raise UpdateFailed(str(err)) from err

    async def async_restart(self, mac: str) -> None:
        state = self.data.adapters[mac]
        await self.hass.async_add_executor_job(self.client.restart, mac, state.chipset, state.vlan)

    async def async_set_name(self, mac: str, name: str) -> None:
        state = self.data.adapters[mac]
        await self.hass.async_add_executor_job(self.client.set_name, mac, name, state.vlan)
        state.name = name
        self.async_update_listeners()
