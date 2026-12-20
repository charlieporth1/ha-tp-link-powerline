"""Editable adapter name (user HFID) for Broadcom-based adapters."""

from __future__ import annotations

from homeassistant.components.text import TextEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import PowerlineConfigEntry, PowerlineCoordinator
from .entity import PowerlineEntity, add_dynamic_entities
from .protocol import CHIPSET_BROADCOM, HFID_LEN, PowerlineError


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PowerlineConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    def factory(coord, mac, state, done):
        if "name" in done or state.chipset != CHIPSET_BROADCOM:
            return []
        done.add("name")
        return [PowerlineName(coord, mac)]

    add_dynamic_entities(entry, async_add_entities, factory)


class PowerlineName(PowerlineEntity, TextEntity):
    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "adapter_name"
    _attr_native_max = HFID_LEN
    _attr_pattern = r"^[\x20-\x7e]*$"

    def __init__(self, coord: PowerlineCoordinator, mac: str) -> None:
        super().__init__(coord, mac, "name")

    @property
    def native_value(self) -> str | None:
        return self.adapter.name

    async def async_set_value(self, value: str) -> None:
        try:
            await self.coordinator.async_set_name(self.mac, value)
        except PowerlineError as err:
            raise HomeAssistantError(f"Could not rename adapter: {err}") from err
