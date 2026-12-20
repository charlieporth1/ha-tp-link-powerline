"""Restart button for TP-Link powerline adapters."""

from __future__ import annotations

from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import PowerlineConfigEntry, PowerlineCoordinator
from .entity import PowerlineEntity, add_dynamic_entities
from .protocol import PowerlineError


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PowerlineConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    def factory(coord, mac, state, done):
        if "restart" in done:
            return []
        done.add("restart")
        return [PowerlineRestartButton(coord, mac)]

    add_dynamic_entities(entry, async_add_entities, factory)


class PowerlineRestartButton(PowerlineEntity, ButtonEntity):
    _attr_device_class = ButtonDeviceClass.RESTART
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coord: PowerlineCoordinator, mac: str) -> None:
        super().__init__(coord, mac, "restart")

    async def async_press(self) -> None:
        try:
            await self.coordinator.async_restart(self.mac)
        except PowerlineError as err:
            raise HomeAssistantError(f"Restart failed: {err}") from err
