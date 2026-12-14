"""Anfrage nach dem vollen Zustand und ihre Antwort.

Die Aufzeichnung stammt von einer RE11 (14.12.2026), aufgenommen direkt nach
der Anfrage auf ``thing/property/get_reply``. Alle Seriennummern sind
laengengleich durch X ersetzt.
"""

from __future__ import annotations

from pathlib import Path

from custom_components.ecoflow_ocean2.protobuf import (
    _decode_fields,
    build_full_state_request,
    decode_mqtt_payload,
)

REPLY = bytes.fromhex(
    (Path(__file__).parent / "fixtures" / "get-all-reply-2026-12-14.hex")
    .read_text()
    .strip()
)


def test_anfrage_ist_ein_header_ohne_befehl() -> None:
    raw = build_full_state_request(1_734_000_000_123)
    headers = _decode_fields(raw)[1]
    assert len(headers) == 1
    h = _decode_fields(headers[0])
    assert h[2] == [32]
    assert h[3] == [32]
    assert h[14] == [1_734_000_000_123 & 0x7FFFFFFF]
    assert h[23] == [b"app"]
    assert 1 not in h and 8 not in h and 9 not in h


def test_antwort_enthaelt_den_ladestand() -> None:
    t = decode_mqtt_payload(REPLY).po2_telemetry
    assert t is not None
    assert t.soc_percent == 49
    assert t.work_mode == "self_use"
    assert t.backup_reserve_percent == 50
