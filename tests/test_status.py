"""Betriebszustand des Ocean 2 aus dem vollen Snapshot.

Die Aufzeichnung stammt von einer RE11 (13.12.2026), die Seriennummer ist
laengengleich durch X ersetzt.
"""

from __future__ import annotations

from pathlib import Path

from custom_components.ecoflow_ocean2.protobuf import (
    Po2Telemetry,
    decode_mqtt_payload,
    merge_po2_telemetry,
)
from custom_components.ecoflow_ocean2.snapshot import merge_snapshot

SN = "RE11XXXXXXXXXXXX"
SNAPSHOT = bytes.fromhex(
    (Path(__file__).parent / "fixtures" / "status-snapshot-2026-12-13.hex")
    .read_text()
    .strip()
)


def test_status_felder() -> None:
    t = decode_mqtt_payload(SNAPSHOT).po2_telemetry
    assert t is not None
    assert t.work_mode == "self_use"
    assert t.system_state == "running"
    assert t.control_mode == "none"
    assert t.backup_reserve_percent == 50
    assert t.soc_ceiling_percent == 100
    assert t.storm_guard is False
    assert t.power_saving_mode == "off"
    assert t.power_saving_entry_w == 450
    assert t.power_saving_exit_w == 900


def test_netzspannungen_und_frequenz() -> None:
    t = decode_mqtt_payload(SNAPSHOT).po2_telemetry
    assert t is not None
    assert set(t.grid_voltages) == {1, 2, 3}
    assert all(200 < v < 260 for v in t.grid_voltages.values())
    assert t.grid_frequency_hz is not None and abs(t.grid_frequency_hz - 50) < 0.5


def test_snapshot_behaelt_status_zwischen_vollen_berichten() -> None:
    first = merge_snapshot(SN, None, decode_mqtt_payload(SNAPSHOT), 1.0)
    assert first.grid_voltages.keys() == {"a", "b", "c"}
    delta = decode_mqtt_payload(SNAPSHOT)
    assert delta.po2_telemetry is not None
    delta.po2_telemetry.work_mode = None
    delta.po2_telemetry.storm_guard = None
    s = merge_snapshot(SN, first, delta, 2.0)
    assert s.work_mode == "self_use"
    assert s.storm_guard is False


def test_explizite_null_ist_ein_wert() -> None:
    first = merge_snapshot(SN, None, decode_mqtt_payload(SNAPSHOT), 1.0)
    update = decode_mqtt_payload(SNAPSHOT)
    assert update.po2_telemetry is not None
    update.po2_telemetry.backup_reserve_percent = 0
    update.po2_telemetry.storm_guard = True
    s = merge_snapshot(SN, first, update, 2.0)
    assert s.backup_reserve_percent == 0
    assert s.storm_guard is True


def test_mehrere_header_werden_zusammengefuehrt() -> None:
    a = Po2Telemetry(soc_percent=80, phases={1: {"vol": 230.0}}, work_mode="self_use")
    b = Po2Telemetry(grid_power_w=-100, phases={1: {"amp": 2.0}})
    m = merge_po2_telemetry(a, b)
    assert m.soc_percent == 80
    assert m.grid_power_w == -100
    assert m.work_mode == "self_use"
    assert m.phases[1] == {"vol": 230.0, "amp": 2.0}
