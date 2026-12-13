"""Gemeinsame Basis der Entities."""

from __future__ import annotations

from dataclasses import fields, is_dataclass
from typing import Any

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER, MODEL
from .coordinator import EcoflowCoordinator

# Neuere Versionen fuehren DeviceInfo als Dataclass mit ``via_device_id``, aeltere
# als TypedDict ohne diesen Schluessel. Die Felder einer Dataclass liest man ueber
# fields(); ``__optional_keys__`` meldet HA dort als veraltet.
_KENNT_VIA_DEVICE_ID = is_dataclass(DeviceInfo) and "via_device_id" in {
    f.name for f in fields(DeviceInfo)
}


class EcoflowEntity(CoordinatorEntity[EcoflowCoordinator]):
    """Basis: Geraetezuordnung und ehrliche Verfuegbarkeit."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: EcoflowCoordinator, key: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.device_sn}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.device_sn)},
            name="PowerOcean",
            manufacturer=MANUFACTURER,
            model=MODEL,
            serial_number=coordinator.device_sn,
        )

    @property
    def available(self) -> bool:
        """Nicht verfuegbar, sobald der Datenstrom abreisst.

        Sonst wuerden veraltete Werte als aktuell erscheinen - gerade bei
        Leistungsdaten waere das irrefuehrend.
        """
        return super().available and self.coordinator.connected


class EcoflowModuleEntity(EcoflowEntity):
    """Entity eines einzelnen Batteriemoduls (eigenes Untergeraet)."""

    def __init__(self, coordinator: EcoflowCoordinator, key: str, index: int) -> None:
        super().__init__(coordinator, key)
        self._index = index
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{coordinator.device_sn}_module{index}")},
            name=f"Battery module {index}",
            manufacturer=MANUFACTURER,
            model=f"{MODEL} Battery",
            **_via_parent(coordinator),
        )


def _via_parent(coordinator: EcoflowCoordinator) -> dict[str, Any]:
    """Verweis vom Batteriemodul auf das PowerOcean-Hauptgeraet.

    Seit Home Assistant 2026.12 ist ``via_device`` (das Kennungs-Tupel) veraltet
    und faellt mit 2027.8 weg; erwartet wird ``via_device_id``, die Registry-ID
    des Hauptgeraets. Aeltere Versionen kennen diesen Schluessel nicht und
    wuerden beim Anlegen des Geraets scheitern - deshalb wird nachgesehen,
    welche Form die laufende Version versteht.
    """
    parent = (DOMAIN, coordinator.device_sn)
    if not _KENNT_VIA_DEVICE_ID:
        return {"via_device": parent}
    entry = coordinator.config_entry
    device = dr.async_get(coordinator.hass).async_get_device_by_identifier(
        parent, entry.entry_id
    )
    # Die Modul-Entities entstehen erst nach den Hauptsensoren, das Hauptgeraet
    # steht dann schon in der Registry. Fehlt es doch, haengt das Modul eben
    # ohne Verweis darunter - lieber das als ein Fehler beim Anlegen.
    return {"via_device_id": device.id} if device else {}
