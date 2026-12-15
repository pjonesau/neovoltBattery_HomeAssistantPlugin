"""Binary sensors for the Byte-Watt integration: one Problem sensor per inverter."""
from __future__ import annotations

from typing import Any, Dict, Optional

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .inverter_status import problem_reasons
from .inverters import ByteWattInverterEntity, async_add_inverter_entities


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up a Problem sensor for each inverter on the account."""
    coordinator = hass.data[DOMAIN][entry.entry_id]["coordinator"]
    async_add_inverter_entities(
        coordinator, entry, async_add_entities,
        lambda sys_sn: [ByteWattInverterProblemSensor(coordinator, entry, sys_sn, "problem")],
    )


class ByteWattInverterProblemSensor(ByteWattInverterEntity, BinarySensorEntity):
    """On when the portal reports anything but "Normal", or the inverter stopped uploading."""

    _attr_name = "Problem"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def _reasons(self) -> Optional[list[str]]:
        inverter = self.inverter
        return problem_reasons(
            inverter.get("status"), inverter.get("last_upload"), dt_util.utcnow()
        )

    @property
    def is_on(self) -> Optional[bool]:
        reasons = self._reasons()
        return None if reasons is None else bool(reasons)

    @property
    def extra_state_attributes(self) -> Dict[str, Any]:
        last_upload = self.inverter.get("last_upload")
        return {
            "reasons": self._reasons() or [],
            "cloud_status": self.inverter.get("status"),
            "last_upload": last_upload.isoformat() if last_upload else None,
        }
