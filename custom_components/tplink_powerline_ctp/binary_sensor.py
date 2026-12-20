"""Binary sensors for TP-Link powerline adapters."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import PowerlineConfigEntry, PowerlineCoordinator
from .entity import PowerlineEntity, add_dynamic_entities


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PowerlineConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    def factory(coord, mac, state, done):
        if "connected" in done:
            return []
        done.add("connected")
        return [PowerlineConnected(coord, mac)]

    add_dynamic_entities(entry, async_add_entities, factory)


class PowerlineConnected(PowerlineEntity, BinarySensorEntity):
    """On when the adapter answers and is joined to a network with peers."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_translation_key = "connected"

    def __init__(self, coord: PowerlineCoordinator, mac: str) -> None:
        super().__init__(coord, mac, "connected")

    @property
    def available(self) -> bool:
        # Stay available so "disconnected" is reported instead of "unavailable".
        return self.coordinator.last_update_success

    @property
    def is_on(self) -> bool:
        state = self.adapter
        if self.mac not in self.coordinator.data.online:
            return False
        joined = state.network is None or state.network.status == "joined"
        return joined and state.peer_count > 0

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        state = self.adapter
        return {
            "mac": state.mac,
            "chipset": state.chipset,
            "vlan": state.vlan or "untagged",
            "homeplug_version": state.homeplug_version,
            "hardware_version": state.hardware_version,
            "peers": {
                self.coordinator.data.label(m): {"tx_mbps": p.tx_mbps, "rx_mbps": p.rx_mbps}
                for m, p in state.peers.items()
            },
        }
