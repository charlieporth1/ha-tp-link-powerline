"""Base entity for TP-Link Powerline adapters."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from homeassistant.core import callback
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER
from .coordinator import PowerlineConfigEntry, PowerlineCoordinator
from .protocol import AdapterState


class PowerlineEntity(CoordinatorEntity[PowerlineCoordinator]):
    """An entity that belongs to one powerline adapter."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: PowerlineCoordinator, mac: str, key: str) -> None:
        super().__init__(coordinator)
        self.mac = mac
        self._attr_unique_id = f"{mac}_{key}"
        state = self.adapter
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, mac)},
            connections={(CONNECTION_NETWORK_MAC, mac)},
            manufacturer=MANUFACTURER,
            model=state.model or f"Powerline adapter ({state.chipset.title()})",
            name=state.name or f"Powerline {mac[-8:].replace(':', '')}",
            sw_version=state.firmware,
            hw_version=state.chip,
        )

    @property
    def adapter(self) -> AdapterState:
        return self.coordinator.data.adapters[self.mac]

    @property
    def available(self) -> bool:
        return super().available and self.mac in self.coordinator.data.online


def add_dynamic_entities(
    entry: PowerlineConfigEntry,
    async_add_entities: Callable[[Iterable[Entity]], None],
    factory: Callable[[PowerlineCoordinator, str, AdapterState, set[str]], list[Entity]],
) -> None:
    """Create entities now and whenever a new adapter (or peer) shows up.

    ``factory`` receives the set of unique-id suffixes already created for the
    adapter and returns only new entities; it must add the suffixes it uses.
    """
    coordinator = entry.runtime_data
    created: dict[str, set[str]] = {}

    @callback
    def _check() -> None:
        new: list[Entity] = []
        for mac, state in coordinator.data.adapters.items():
            new.extend(factory(coordinator, mac, state, created.setdefault(mac, set())))
        if new:
            async_add_entities(new)

    _check()
    entry.async_on_unload(coordinator.async_add_listener(_check))
