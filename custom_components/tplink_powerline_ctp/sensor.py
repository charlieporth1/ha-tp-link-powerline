"""Sensors for TP-Link powerline adapters."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfDataRate
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .coordinator import PowerlineConfigEntry, PowerlineCoordinator
from .entity import PowerlineEntity, add_dynamic_entities
from .protocol import AdapterState


@dataclass(frozen=True, kw_only=True)
class PowerlineSensorDescription(SensorEntityDescription):
    value_fn: Callable[[AdapterState], object]
    exists_fn: Callable[[AdapterState], bool] = lambda s: True


ROLES = ["cco", "sta", "backup_cco", "pco", "unassociated_sta", "unassociated_cco"]

SENSORS: tuple[PowerlineSensorDescription, ...] = (
    PowerlineSensorDescription(
        key="tx_rate",
        translation_key="tx_rate",
        device_class=SensorDeviceClass.DATA_RATE,
        native_unit_of_measurement=UnitOfDataRate.MEGABITS_PER_SECOND,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.avg_tx,
    ),
    PowerlineSensorDescription(
        key="rx_rate",
        translation_key="rx_rate",
        device_class=SensorDeviceClass.DATA_RATE,
        native_unit_of_measurement=UnitOfDataRate.MEGABITS_PER_SECOND,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.avg_rx,
    ),
    PowerlineSensorDescription(
        key="peers",
        translation_key="peers",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.peer_count,
    ),
    PowerlineSensorDescription(
        key="role",
        translation_key="role",
        device_class=SensorDeviceClass.ENUM,
        options=ROLES,
        value_fn=lambda s: s.network.role if s.network and s.network.role in ROLES else None,
    ),
    PowerlineSensorDescription(
        key="last_restart",
        translation_key="last_restart",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: None,  # computed in the entity so it does not jitter
        exists_fn=lambda s: s.uptime is not None,
    ),
    PowerlineSensorDescription(
        key="max_phy_rate",
        translation_key="max_phy_rate",
        device_class=SensorDeviceClass.DATA_RATE,
        native_unit_of_measurement=UnitOfDataRate.MEGABITS_PER_SECOND,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.max_bit_rate,
        exists_fn=lambda s: s.max_bit_rate is not None,
    ),
    PowerlineSensorDescription(
        key="network_id",
        translation_key="network_id",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda s: s.network.nid if s.network else None,
    ),
    PowerlineSensorDescription(
        key="tei",
        translation_key="tei",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda s: s.network.tei if s.network else None,
    ),
    PowerlineSensorDescription(
        key="cco",
        translation_key="cco",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.network.cco_mac if s.network else None,
    ),
    PowerlineSensorDescription(
        key="link",
        translation_key="link",
        device_class=SensorDeviceClass.ENUM,
        options=["ethernet", "powerline", "sdr", "unknown"],
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.interface,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PowerlineConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    def factory(coord: PowerlineCoordinator, mac: str, state: AdapterState, done: set[str]):
        new = []
        for desc in SENSORS:
            if desc.key not in done and desc.exists_fn(state):
                done.add(desc.key)
                cls = PowerlineRestartSensor if desc.key == "last_restart" else PowerlineSensor
                new.append(cls(coord, mac, desc))
        for peer in state.peers:
            for direction in ("tx", "rx"):
                key = f"{peer}_{direction}"
                if key not in done:
                    done.add(key)
                    new.append(PowerlinePeerSensor(coord, mac, peer, direction))
        return new

    add_dynamic_entities(entry, async_add_entities, factory)


class PowerlineSensor(PowerlineEntity, SensorEntity):
    entity_description: PowerlineSensorDescription

    def __init__(self, coord: PowerlineCoordinator, mac: str, desc: PowerlineSensorDescription) -> None:
        super().__init__(coord, mac, desc.key)
        self.entity_description = desc

    @property
    def native_value(self):
        return self.entity_description.value_fn(self.adapter)


class PowerlineRestartSensor(PowerlineSensor):
    """Boot time derived from uptime, rounded to the minute to avoid jitter."""

    _boot: datetime | None = None

    @property
    def native_value(self) -> datetime | None:
        uptime = self.adapter.uptime
        if uptime is None:
            return None
        boot = (dt_util.utcnow() - timedelta(seconds=uptime)).replace(second=0, microsecond=0)
        if self._boot is None or abs((boot - self._boot).total_seconds()) > 90:
            self._boot = boot
        return self._boot


class PowerlinePeerSensor(PowerlineEntity, SensorEntity):
    """PHY rate between this adapter and one specific peer adapter."""

    _attr_device_class = SensorDeviceClass.DATA_RATE
    _attr_native_unit_of_measurement = UnitOfDataRate.MEGABITS_PER_SECOND
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coord: PowerlineCoordinator, mac: str, peer: str, direction: str) -> None:
        super().__init__(coord, mac, f"{peer}_{direction}")
        self.peer = peer
        self.direction = direction
        self._attr_translation_key = f"peer_{direction}"
        self._attr_translation_placeholders = {"peer": coord.data.label(peer)}

    @property
    def available(self) -> bool:
        return super().available and self.peer in self.adapter.peers

    @property
    def native_value(self) -> int | None:
        rate = self.adapter.peers.get(self.peer)
        if rate is None:
            return None
        return rate.tx_mbps if self.direction == "tx" else rate.rx_mbps

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        return {"peer_mac": self.peer}
