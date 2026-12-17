"""PV voltage deltas must survive power-only updates."""
import struct

from custom_components.ecoflow_ocean2.protobuf import (
    DecodedMessage, Po2Telemetry, _decode_po2_telemetry,
    _encode_field_bytes, merge_po2_telemetry,
)
from custom_components.ecoflow_ocean2.snapshot import merge_snapshot


def test_voltage_only_records_and_explicit_zero():
    records = b''.join(
        _encode_field_bytes(1, bytes([8, index, 21]) + struct.pack('<f', voltage))
        for index, voltage in [(1, 268.414), (2, 0.0)]
    )
    telemetry = _decode_po2_telemetry(
        _encode_field_bytes(4, _encode_field_bytes(14, records))
    )
    assert abs(telemetry.pv_string_voltages[1] - 268.414) < 0.001
    assert telemetry.pv_string_voltages[2] == 0
    assert telemetry.pv_strings == {}
    later = Po2Telemetry(pv_strings={1: 20})
    merged = merge_po2_telemetry(telemetry, later)
    assert merged.pv_string_voltages == telemetry.pv_string_voltages
    first = merge_snapshot('RE11', None, DecodedMessage(po2_telemetry=telemetry), 1)
    second = merge_snapshot('RE11', first, DecodedMessage(po2_telemetry=later), 2)
    assert second.pv_string_voltages == first.pv_string_voltages
    assert second.pv_string_voltages is not first.pv_string_voltages
