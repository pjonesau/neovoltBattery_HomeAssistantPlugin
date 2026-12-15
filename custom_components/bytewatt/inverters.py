"""One device per inverter, carrying its cloud Status and Problem entities.

The data comes from ``coordinator.data["battery"][INVERTER_STATUS]``
(see ``inverter_status.py`` and ``NeovoltClient.async_get_inverter_status``).
Entities are added as inverters first appear in that data, so a failed first
read only delays them. They are never removed automatically; a device whose
inverter the account no longer lists can be deleted by hand
(``async_remove_config_entry_device`` in ``__init__.py``).

Per-inverter battery and power readings are deliberately absent: on a
parallel system a Follower's getLastPowerData reports 0% and zeroed power,
and the Host's reports the whole bank. The per-stack sensors cover those.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Any, Callable, Dict, Iterable, Optional

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity, EntityCategory
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN, INVERTER_STATUS
from .inverter_status import firmware_string
from .stacks import ROLE_FOLLOWER, ROLE_HOST

# A status read older than this makes the entities unavailable rather than
# showing an old "Normal". Six status polls (INVERTER_STATUS_POLL_INTERVAL).
STATUS_MAX_AGE = timedelta(minutes=30)


def inverter_device_prefix(entry_id: str) -> str:
    """Return the device identifier prefix for this entry's inverters."""
    return f"{entry_id}_inverter_"


def inverter_statuses(coordinator: Any) -> Dict[str, Dict[str, Any]]:
    """Return sysSn -> status data from the coordinator, or {} before the first read."""
    battery = (getattr(coordinator, "data", None) or {}).get("battery") or {}
    return battery.get(INVERTER_STATUS) or {}


def inverter_device_name(sys_sn: str, role: Optional[str]) -> str:
    """Name the device after its role, matching the per-stack sensors' labels."""
    if role == ROLE_HOST:
        return "Byte-Watt Host Inverter"
    if role == ROLE_FOLLOWER:
        return f"Byte-Watt Follower Inverter {sys_sn}"
    return f"Byte-Watt Inverter {sys_sn}"


class ByteWattInverterEntity(CoordinatorEntity):
    """Base for one inverter's entities, on that inverter's own device."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: Any, entry: ConfigEntry, sys_sn: str, key: str) -> None:
        super().__init__(coordinator)
        self._sys_sn = sys_sn
        self._device_identifier = (DOMAIN, inverter_device_prefix(entry.entry_id) + sys_sn)
        self._attr_unique_id = f"{entry.entry_id}_inverter_{sys_sn}_{key}"
        inverter = self.inverter
        self._sw_version = firmware_string(inverter)
        self._attr_device_info = DeviceInfo(
            identifiers={self._device_identifier},
            name=inverter_device_name(sys_sn, inverter.get("role")),
            manufacturer="Byte-Watt",
            model=inverter.get("model") or "Inverter",
            serial_number=sys_sn,
            sw_version=self._sw_version,
            via_device=(DOMAIN, entry.entry_id),
        )

    @property
    def inverter(self) -> Dict[str, Any]:
        return inverter_statuses(self.coordinator).get(self._sys_sn) or {}

    @property
    def available(self) -> bool:
        checked = self.inverter.get("checked")
        return (
            super().available
            and checked is not None
            and dt_util.utcnow() - checked <= STATUS_MAX_AGE
        )

    @callback
    def _handle_coordinator_update(self) -> None:
        """Keep the device page's firmware current after an update."""
        sw_version = firmware_string(self.inverter)
        if sw_version and sw_version != self._sw_version:
            registry = dr.async_get(self.hass)
            device = registry.async_get_device(identifiers={self._device_identifier})
            if device is not None:
                registry.async_update_device(device.id, sw_version=sw_version)
            self._sw_version = sw_version
        super()._handle_coordinator_update()


def async_add_inverter_entities(
    coordinator: Any,
    entry: ConfigEntry,
    async_add_entities: Callable[[Iterable[Entity]], None],
    factory: Callable[[str], Iterable[Entity]],
) -> None:
    """Add ``factory(sys_sn)`` for each inverter now, and for any that appear later."""
    known: set[str] = set()

    @callback
    def _add_new() -> None:
        new = [sys_sn for sys_sn in inverter_statuses(coordinator) if sys_sn not in known]
        if new:
            known.update(new)
            async_add_entities([entity for sys_sn in new for entity in factory(sys_sn)])

    _add_new()
    entry.async_on_unload(coordinator.async_add_listener(_add_new))
