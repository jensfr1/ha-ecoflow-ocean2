"""Protobuf-Decoder fuer EcoFlow-PowerOcean-MQTT-Nachrichten.

Topic: ``/app/device/property/{SN}``

Das Format ist nicht dokumentiert und wurde aus mitgeschnittenem Verkehr
rekonstruiert. Aufbau:

    HeaderMessage { repeated Header header = 1 }
    Header: 1=pdata, 6=enc_type (1 = XOR mit seq & 0xFF), 8=cmd_func,
            9=cmd_id, 14=seq

Nachrichtenklassen:
    cmdFunc 96  - aeltere Generation: 1=EMS-Heartbeat, 7=Batterie-Packs,
                  33=Energiefluss
    cmdFunc 254 - neue Generation (Ocean 2, SN ``RE11``/``RE17``, mutmasslich
                  auch ``RE41``/``RE43``): 39=Telemetrie, 46=Batterie-Modul

Bewusst ohne externe Protobuf-Bibliothek: Ein handgeschriebener Wire-Format-
Parser ist hier kleiner und robuster, weil es kein ``.proto``-Schema gibt.
"""

from __future__ import annotations

import base64
import re
import struct
from dataclasses import dataclass, field
from typing import Any

_PRINTABLE = re.compile(r"^[\x20-\x7e]+$")

# Wire-Typen
_VARINT = 0
_FIXED64 = 1
_LENGTH = 2
_FIXED32 = 5


def _read_varint(data: bytes, pos: int) -> tuple[int, int]:
    """Liest eine Varint ab ``pos``; gibt (Wert, neue Position) zurueck."""
    result = 0
    shift = 0
    while pos < len(data):
        byte = data[pos]
        pos += 1
        result += (byte & 0x7F) << shift
        if not byte & 0x80:
            break
        shift += 7
    return result, pos


def _decode_fields(data: bytes) -> dict[int, list[Any]]:
    """Zerlegt Protobuf-Bytes in ``{feldnummer: [werte]}``.

    Unbekannte Wire-Typen und abgeschnittene Daten beenden das Parsen
    stillschweigend - der Rest bleibt nutzbar.
    """
    fields: dict[int, list[Any]] = {}
    pos = 0
    size = len(data)

    while pos < size:
        tag, pos = _read_varint(data, pos)
        field_num = tag >> 3
        wire_type = tag & 0x07

        if wire_type == _VARINT:
            value, pos = _read_varint(data, pos)
        elif wire_type == _FIXED64:
            if pos + 8 > size:
                break
            value = struct.unpack_from("<d", data, pos)[0]
            pos += 8
        elif wire_type == _LENGTH:
            length, pos = _read_varint(data, pos)
            if pos + length > size:
                break
            value = data[pos : pos + length]
            pos += length
        elif wire_type == _FIXED32:
            if pos + 4 > size:
                break
            value = struct.unpack_from("<f", data, pos)[0]
            pos += 4
        else:
            break

        fields.setdefault(field_num, []).append(value)

    return fields


def _num(fields: dict[int, list[Any]], num: int, fallback: float = 0.0) -> float:
    """Erster Wert eines Feldes als Zahl."""
    values = fields.get(num)
    if not values:
        return fallback
    value = values[0]
    return float(value) if isinstance(value, (int, float)) else fallback


def _max_of(fields: dict[int, list[Any]], nums: tuple[int, ...]) -> float:
    """Groesster Wert aus mehreren gleichartigen Feldern.

    Fuer Sensorgruppen, bei denen nur der waermste Punkt interessiert. Nicht
    vorhandene Felder werden uebergangen statt als 0 zu zaehlen, sonst zoege ein
    fehlendes Feld das Maximum nach unten.
    """
    values = [_num(fields, n) for n in nums if n in fields]
    return max(values) if values else 0.0


def _bytes(fields: dict[int, list[Any]], num: int) -> bytes:
    """Erster Wert eines Feldes als Bytes."""
    values = fields.get(num)
    if not values:
        return b""
    value = values[0]
    return value if isinstance(value, bytes) else b""


def _xor_decrypt(pdata: bytes, seq: int) -> bytes:
    """Entschluesselt die Nutzdaten (XOR mit dem untersten Byte von ``seq``)."""
    key = seq & 0xFF
    if key == 0:
        return pdata
    return bytes(b ^ key for b in pdata)


def _decode_sn(raw: bytes) -> str:
    """Seriennummer lesen; manche Geraete liefern sie base64-kodiert."""
    text = raw.decode("utf-8", errors="ignore")
    try:
        decoded = base64.b64decode(text, validate=True).decode("utf-8")
    except Exception:  # noqa: BLE001 - Klartext ist der Normalfall
        return text
    if len(decoded) > 4 and _PRINTABLE.match(decoded):
        return decoded
    return text


# ── Datenstrukturen ──────────────────────────────────────────────────────────


@dataclass
class Phase:
    """Messwerte einer Wechselstromphase."""

    vol: float = 0.0
    amp: float = 0.0
    act_pwr: float = 0.0
    react_pwr: float = 0.0
    apparent_pwr: float = 0.0


@dataclass
class PvString:
    """Messwerte eines MPPT-Strings."""

    vol: float = 0.0
    amp: float = 0.0
    pwr: float = 0.0


@dataclass
class EmsHeartbeat:
    """Wechselrichter-Daten der aelteren Generation (cmdFunc 96 / cmdId 1)."""

    pcs_a_phase: Phase = field(default_factory=Phase)
    pcs_b_phase: Phase = field(default_factory=Phase)
    pcs_c_phase: Phase = field(default_factory=Phase)
    frequency_hz: float = 0.0
    pv_strings: list[PvString] = field(default_factory=list)
    ems_bp_power: float = 0.0
    bp_remain_wh: float = 0.0
    bp_alive_num: float = 0.0


@dataclass
class BatteryPack:
    """Batterie-Modul der aelteren Generation (cmdFunc 96 / cmdId 7)."""

    pack_index: int
    sn: str
    soc: float
    real_soc: float
    soh: float
    pwr: float
    vol: float
    amp: float
    remain_wh: float
    cycles: float
    temp_env: float
    temp_mos: float
    charging: bool


@dataclass
class EnergyStream:
    """Energiefluss der aelteren Generation (cmdFunc 96 / cmdId 33)."""

    sys_load_pwr: float
    sys_grid_pwr: float
    mppt_pwr: float
    bp_pwr: float
    bp_soc: float


@dataclass
class Po2Telemetry:
    """Telemetrie der neuen Generation (cmdFunc 254 / cmdId 39).

    ``None`` heisst: in dieser Nachricht nicht enthalten. Das ist wichtig -
    die Werte kommen verteilt ueber mehrere Nachrichten, und Phasen zusaetzlich
    delta-kodiert.
    """

    pv_power_w: float | None = None
    grid_power_w: float | None = None
    #: Hauslast, wie das Geraet sie selbst meldet (Feld 7.1/87.1).
    house_power_w: float | None = None
    battery_power_w: float | None = None
    soc_percent: float | None = None
    remaining_wh: float | None = None
    pcs_total_w: float | None = None
    #: Netzfrequenz aus dem Netz-Phasenblock 4.4 (Phase A).
    grid_frequency_hz: float | None = None
    # Phasenindex (1-3) -> nur die uebertragenen Felder
    phases: dict[int, dict[str, float]] = field(default_factory=dict)
    # String-Index -> Leistung in W
    pv_strings: dict[int, float] = field(default_factory=dict)
    pv_string_voltages: dict[int, float] = field(default_factory=dict)
    #: Netzspannung je Phase aus Block 4.4, Phasenindex (1-3) -> V.
    grid_voltages: dict[int, float] = field(default_factory=dict)
    # Betriebszustand. Kommt nur im vollen Snapshot (Antwort auf latestQuotas),
    # nie in den Teil-Updates - None heisst "nicht in diesem Rahmen", nie "aus".
    # Feldzuordnung nach shuette42/ecoflow-energy-ha, am 13.12.2026 an einer
    # RE11 gegengeprueft.
    #: 3.2: self_use | ai_schedule
    work_mode: str | None = None
    #: 3.3: running, idle, stop, maintain, init, startup_*
    system_state: str | None = None
    #: 3.10: was den Arbeitsmodus gerade uebersteuert, none = nichts
    control_mode: str | None = None
    #: Feld 10: Backup-Reserve in %
    backup_reserve_percent: float | None = None
    #: Feld 92: Obergrenze des Ladestands in %
    soc_ceiling_percent: float | None = None
    #: 21.1: Sturmwaechter an
    storm_guard: bool | None = None
    #: 67.1: deep | standard | off
    power_saving_mode: str | None = None
    #: 67.2 / 67.3: Ein- und Ausschaltschwelle in W
    power_saving_entry_w: float | None = None
    power_saving_exit_w: float | None = None


#: 3.2 - eigene Nummerierung des Ocean 2 (0 ist kein Modus und wird ausgelassen).
WORK_MODES: dict[int, str] = {1: "self_use", 2: "ai_schedule"}
#: 3.3 - dieselben Werte wie ems_work_state der PowerOcean.
SYSTEM_STATES: dict[int, str] = {
    0: "none",
    1: "init",
    2: "idle",
    3: "startup_ext_bp",
    4: "startup_inner_bp",
    5: "startup_pv",
    6: "startup_grid",
    7: "running",
    8: "stop",
    9: "maintain",
}
#: 3.10 - 0 ist ein echter Wert: keine Uebersteuerung aktiv.
CONTROL_MODES: dict[int, str] = {
    0: "none",
    1: "soc_calibration",
    2: "storm_guard",
    3: "eco",
    4: "task",
    5: "schedule",
    6: "ac_backup",
    7: "grid_operator",
    8: "remote",
    9: "standby",
    10: "frequency_response",
    11: "third_party",
}
#: 67.1 - 0 ist ein echter Modus.
POWER_SAVING_MODES: dict[int, str] = {0: "deep", 2: "standard", 3: "off"}

#: Felder des Betriebszustands - fuer Snapshot und Zusammenfuehren.
STATUS_FIELDS: tuple[str, ...] = (
    "work_mode",
    "system_state",
    "control_mode",
    "backup_reserve_percent",
    "soc_ceiling_percent",
    "storm_guard",
    "power_saving_mode",
    "power_saving_entry_w",
    "power_saving_exit_w",
)


def _state_name(table: dict[int, str], value: float) -> str:
    """Unbekannte Werte bleiben sichtbar statt zu verschwinden."""
    return table.get(int(value), f"unknown_{int(value)}")


@dataclass
class Po2BatteryPack:
    """Batterie-Modul der neuen Generation (cmdFunc 254 / cmdId 46)."""

    pack_index: int
    sn: str
    soc_percent: float
    real_soc: float
    #: Verbleibende Energie in Wh (Feld 54) - nicht die Kapazitaet
    remaining_wh: float
    #: Mittlere Zelltemperatur in Grad C (Feld 21)
    temp_c: float
    #: Hoechste Zellspannung in V (Feld 6)
    cell_voltage_v: float
    #: Niedrigste Zelltemperatur in Grad C (Feld 31)
    temp_min_cell_c: float = 0.0
    #: Hoechste Zelltemperatur in Grad C (Feld 30)
    temp_max_cell_c: float = 0.0
    #: Waermster Punkt der Leistungselektronik in Grad C (Felder 23/24/32/33)
    temp_mos_c: float = 0.0
    #: Packspannung in V (Feld 9)
    voltage_v: float = 0.0
    #: Modulstrom in A: positiv = laden, negativ = entladen (Feld 10)
    current_a: float = 0.0
    #: Modul-Leistung in W: positiv = laden, negativ = entladen
    power_w: float = 0.0
    #: Alterungszustand in %
    soh_percent: float = 0.0
    #: Bisherige Vollzyklen
    cycles: int = 0


@dataclass
class DecodedMessage:
    """Ergebnis einer dekodierten MQTT-Nachricht."""

    energy_stream: EnergyStream | None = None
    ems_heartbeat: EmsHeartbeat | None = None
    battery_packs: list[BatteryPack] = field(default_factory=list)
    po2_telemetry: Po2Telemetry | None = None
    po2_battery_packs: list[Po2BatteryPack] = field(default_factory=list)

    def has_payload(self) -> bool:
        """True, wenn die Nachricht verwertbare Daten enthielt."""
        return bool(
            self.energy_stream
            or self.ems_heartbeat
            or self.po2_telemetry
            or self.battery_packs
            or self.po2_battery_packs
        )


# ── Nachrichtentypen ─────────────────────────────────────────────────────────


def _decode_phase(raw: bytes) -> Phase:
    f = _decode_fields(raw)
    return Phase(
        vol=_num(f, 1),
        amp=_num(f, 2),
        act_pwr=_num(f, 3),
        react_pwr=_num(f, 4),
        apparent_pwr=_num(f, 5),
    )


def _decode_ems_heartbeat(pdata: bytes) -> EmsHeartbeat:
    f = _decode_fields(pdata)

    pv_strings: list[PvString] = []
    for entry_raw in f.get(31, []):
        if not isinstance(entry_raw, bytes):
            continue
        entry = _decode_fields(entry_raw)
        for pv_raw in entry.get(1, []):
            if not isinstance(pv_raw, bytes):
                continue
            pv = _decode_fields(pv_raw)
            pv_strings.append(PvString(vol=_num(pv, 1), amp=_num(pv, 2), pwr=_num(pv, 3)))

    frequency_hz = 0.0
    load_info = _bytes(f, 15)
    if load_info:
        frequency_hz = _num(_decode_fields(load_info), 3)

    return EmsHeartbeat(
        pcs_a_phase=_decode_phase(_bytes(f, 12)) if 12 in f else Phase(),
        pcs_b_phase=_decode_phase(_bytes(f, 13)) if 13 in f else Phase(),
        pcs_c_phase=_decode_phase(_bytes(f, 14)) if 14 in f else Phase(),
        frequency_hz=frequency_hz,
        pv_strings=pv_strings,
        ems_bp_power=_num(f, 59),
        bp_remain_wh=_num(f, 1),
        bp_alive_num=_num(f, 58),
    )


def _decode_battery_packs(pdata: bytes) -> list[BatteryPack]:
    outer = _decode_fields(pdata)
    packs: list[BatteryPack] = []
    for pack_raw in outer.get(1, []):
        if not isinstance(pack_raw, bytes):
            continue
        f = _decode_fields(pack_raw)
        pack_index = int(_num(f, 15))
        if pack_index < 1:
            continue
        packs.append(
            BatteryPack(
                pack_index=pack_index,
                sn=_decode_sn(_bytes(f, 16)),
                soc=_num(f, 2),
                real_soc=_num(f, 38),
                soh=_num(f, 3),
                pwr=_num(f, 1),
                vol=_num(f, 9),
                amp=_num(f, 10),
                remain_wh=_num(f, 54),
                cycles=_num(f, 17),
                temp_env=_num(f, 25),
                temp_mos=_num(f, 19),
                charging=_num(f, 50) == 1,
            )
        )
    return packs


def _decode_energy_stream(pdata: bytes) -> EnergyStream | None:
    """Energiefluss der aelteren Generation - oder None, wenn der Rahmen keiner ist.

    Das Ocean 2 Plus (``RE42``) sendet unter derselben Kennung 96/33 etwas ganz
    anderes: zwei Seriennummern als Text in Feld 1 und 4, kleine Ganzzahlen in
    Feld 2 und 5. Als Energiefluss gelesen setzte das etwa alle vier Sekunden die
    Hauslast und die Batterie auf 0 W, das Netz auf 0 bis 3 W und den Ladestand
    auf genau 1 % (#4). Ein echter Energiefluss traegt seine Leistungen als
    Float; ein Rahmen, dessen Leistungsfelder etwas anderes enthalten, ist
    keiner und wird verworfen.
    """
    f = _decode_fields(pdata)
    powers = [values[0] for n in (1, 2, 3, 4) if (values := f.get(n))]
    if not powers or not all(isinstance(value, float) for value in powers):
        return None
    return EnergyStream(
        sys_load_pwr=_num(f, 1),
        sys_grid_pwr=_num(f, 2),
        mppt_pwr=_num(f, 3),
        bp_pwr=_num(f, 4),
        bp_soc=_num(f, 5),
    )


def _grid_voltages(blocks: list[Any]) -> dict[int, float]:
    """Netzspannung je Phase aus dem Netz-Phasenblock 4.4 (Feld 1, Index in 5).

    Die Datensaetze kommen delta-kodiert: ein Eintrag ohne Feld 1 laesst die
    letzte Spannung stehen. Strom (2) und Leistung (4) werden nicht gelesen -
    sie folgen laut ecoflow-energy-ha nicht dem Netzzaehler.
    """
    volts: dict[int, float] = {}
    for block in blocks:
        if not isinstance(block, bytes):
            continue
        for record_raw in _decode_fields(block).get(1, []):
            if not isinstance(record_raw, bytes):
                continue
            r = _decode_fields(record_raw)
            index = r.get(5, [None])[0]
            if isinstance(index, int) and 1 <= index <= 3 and 1 in r:
                volts[index] = _num(r, 1)
    return volts


def _decode_status(f: dict[int, list[Any]], result: Po2Telemetry) -> None:
    """Betriebszustand aus dem vollen Snapshot - nur, was der Rahmen traegt."""
    if 10 in f:
        result.backup_reserve_percent = _num(f, 10)
    if 92 in f:
        result.soc_ceiling_percent = _num(f, 92)
    ems = f.get(3, [None])[0]
    if isinstance(ems, bytes):
        e = _decode_fields(ems)
        if 2 in e and _num(e, 2) != 0:
            result.work_mode = _state_name(WORK_MODES, _num(e, 2))
        if 3 in e:
            result.system_state = _state_name(SYSTEM_STATES, _num(e, 3))
        if 10 in e:
            result.control_mode = _state_name(CONTROL_MODES, _num(e, 10))
    storm = f.get(21, [None])[0]
    if isinstance(storm, bytes):
        # Nur 21.1 ist der Schalter aus der App; 21.2/21.3 sind ungeklaert.
        s = _decode_fields(storm)
        if 1 in s:
            result.storm_guard = _num(s, 1) == 1
    saving = f.get(67, [None])[0]
    if isinstance(saving, bytes):
        s = _decode_fields(saving)
        if 1 in s:
            result.power_saving_mode = _state_name(POWER_SAVING_MODES, _num(s, 1))
        if 2 in s:
            result.power_saving_entry_w = _num(s, 2)
        if 3 in s:
            result.power_saving_exit_w = _num(s, 3)


def merge_po2_telemetry(old: Po2Telemetry, new: Po2Telemetry) -> Po2Telemetry:
    """Legt einen spaeteren 254/39-Header ueber einen frueheren.

    Ein voller Snapshot buendelt mehrere solche Header in einem Rahmen; ohne
    Zusammenfuehren gewaenne nur der letzte. Nur Vorhandenes ueberschreibt.
    """
    merged = Po2Telemetry()
    for name in Po2Telemetry.__dataclass_fields__:
        value = getattr(new, name)
        if isinstance(value, dict):
            continue
        setattr(merged, name, value if value is not None else getattr(old, name))
    merged.phases = {i: dict(p) for i, p in old.phases.items()}
    for index, phase in new.phases.items():
        merged.phases[index] = {**merged.phases.get(index, {}), **phase}
    merged.pv_strings = {**old.pv_strings, **new.pv_strings}
    merged.pv_string_voltages = {**old.pv_string_voltages, **new.pv_string_voltages}
    merged.grid_voltages = {**old.grid_voltages, **new.grid_voltages}
    return merged


def _grid_frequency(blocks: list[Any]) -> float | None:
    """Netzfrequenz aus dem Netz-Phasenblock 4.4 - Frequenz der Phase A.

    Der Block traegt je Phase einen Datensatz: Spannung in Feld 1, Frequenz in
    Feld 3, Phasenindex in Feld 5. Ein einphasiges Geraet (``RE42``) fuellt die
    Frequenz nur bei Phase A und sendet bei B, C und einem Datensatz ohne Index
    0.0 - wer den letzten Datensatz nimmt, liest 0 Hz. Deshalb zaehlt Phase A,
    so wie gesendet, 0.0 eingeschlossen: ein Netzausfall zeigt 0 Hz neben 0 V.
    Nur wenn Phase A keine Frequenz traegt, springt die erste andere Phase mit
    einem Wert ueber 0 ein. Teil-Datensaetze ohne Feld 3 kommen vor; dann bleibt
    es bei None und der letzte Wert stehen. Regel nach shuette42/ecoflow-energy-ha.
    """
    phase_a: float | None = None
    fallback: float | None = None
    for block in blocks:
        if not isinstance(block, bytes):
            continue
        for record_raw in _decode_fields(block).get(1, []):
            if not isinstance(record_raw, bytes):
                continue
            r = _decode_fields(record_raw)
            freq = r.get(3, [None])[0]
            index = r.get(5, [None])[0]
            if not isinstance(freq, float) or not isinstance(index, int):
                continue
            if index == 1:
                if phase_a is None:
                    phase_a = freq
            elif 2 <= index <= 3 and fallback is None and freq > 0:
                fallback = freq
    return phase_a if phase_a is not None else fallback


def _encode_varint(value: int) -> bytes:
    out = bytearray()
    while value > 0x7F:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def _encode_field_varint(num: int, value: int) -> bytes:
    return _encode_varint(num << 3) + _encode_varint(value)


def _encode_field_bytes(num: int, value: bytes) -> bytes:
    return _encode_varint((num << 3) | 2) + _encode_varint(len(value)) + value


def build_full_state_request(seq: int) -> bytes:
    """Anfrage nach dem kompletten Geraetezustand (Antwort auf ``get_reply``).

    Ein Header ohne pdata, cmdFunc und cmdId: src=32 und dest=32 (App),
    seq, from="app" - so fragt auch die EcoFlow-App. Reine Leseanfrage.

    Wozu: Den System-Ladestand (65.17) sendet das Geraet sonst nur, wenn er
    sich aendert. Ruht die Batterie an der Notstromreserve, kommt er stundenlang
    nicht. Die Antwort auf diese Anfrage enthaelt ihn sofort (gemessen an einer
    RE11 am 14.12.2026: ohne Anfrage 40 s lang nichts, mit Anfrage sofort 49 %).
    """
    header = (
        _encode_field_varint(2, 32)
        + _encode_field_varint(3, 32)
        + _encode_field_varint(14, seq & 0x7FFFFFFF)
        + _encode_field_bytes(23, b"app")
    )
    return _encode_field_bytes(1, header)


def is_energy_stream(pdata: bytes) -> bool:
    """True, wenn ein 96/33-Rahmen wirklich ein Energiefluss ist."""
    return _decode_energy_stream(pdata) is not None


def _decode_po2_telemetry(pdata: bytes) -> Po2Telemetry:
    f = _decode_fields(pdata)
    result = Po2Telemetry()
    #: Werte aus Block 65 bzw. 4 - nur gueltig, wenn der Flussblock schweigt.
    pv_rueckfall: float | None = None
    batterie_rueckfall: float | None = None
    netz_rueckfall: float | None = None

    # Feld 65 = Systemzusammenfassung.
    #   4  = PV-Leistung
    #   15 = verbleibende Akku-Energie in Wh
    #   17 = System-SoC
    #   20 = Batterieleistung, signiert - negativ = laden (siehe unten)
    # ACHTUNG: 65.6 ist NICHT der Netzzaehler, sondern der Wechselrichter-
    # Ausgang. Und 65.7 ist es ebenso wenig - siehe Feld 4.13 weiter unten.
    summary_raw = f.get(65, [None])[0]
    if isinstance(summary_raw, bytes):
        s = _decode_fields(summary_raw)
        # Nur als Rueckfallebene - der Flussblock unten gewinnt, siehe dort.
        pv_rueckfall = _num(s, 4) if 4 in s else None
        result.soc_percent = _num(s, 17) if 17 in s else None
        result.remaining_wh = _num(s, 15) if 15 in s else None
        # Feld 20 ist die Batterieleistung - vorzeichenbehaftet, mit umgekehrter
        # Konvention: negativ waehrend der Akku laedt.
        #
        # Frueher stand hier die Annahme, es sei ein Betrag, und der Wert wurde
        # nur bei exakt 0 uebernommen. Gemessen am 17.09.2026 ueber 17
        # aufeinanderfolgende Frames waehrend einer Ladung: -871, -862, -852 W
        # hier gegen +880, +830, +850 W in Feld 7.4/87.4. Die Betraege folgen
        # einander im ueblichen Versatz zwischen den Bloecken, das Vorzeichen
        # ist durchgehend gedreht. Dasselbe zeigen 13 Frames aus einer
        # fremden Anlage, wo 65.20 exakt dem negierten 7.4 entsprach.
        #
        # Das schliesst eine echte Luecke: In einer Nachricht, die nur Block 65
        # traegt, blieb die Leistung sonst auf dem letzten Wert aus dem
        # Flussblock stehen - ein mit 5 kW ladender Akku meldete weiter, was er
        # beim letzten Flussblock tat. Der Flussblock gewinnt trotzdem, wo
        # beide da sind: Er ist der Block, der mit den drei anderen Werten
        # desselben Augenblicks bilanziert.
        if 20 in s:
            # 0.0 - x statt -x: ein ruhender Akku (Rohwert 0) ergaebe sonst
            # -0.0, und Home Assistant zeigte "-0.0 W".
            batterie_rueckfall = 0.0 - _num(s, 20)

    # Feld 7 (bzw. 87) = Energiefluss-Zusammenfassung, so wie die App sie zeigt.
    #   1 = Hauslast
    #   2 = Netzleistung
    #   3 = PV-Leistung
    #   4 = Batterieleistung signiert (negativ = entladen, positiv = laden)
    #
    # Dieser Block ist in sich bilanziert: PV minus Batterie minus Netz ergibt
    # exakt die Hauslast, und alle vier Werte stammen aus demselben Moment. Das
    # unterscheidet ihn von Block 4, dessen Felder einzeln und zu verschiedenen
    # Zeitpunkten aktualisiert werden.
    #
    # Beide Bloecke koennen gleichzeitig auftreten und weichen dann leicht
    # voneinander ab - Block 7 hinkt offenbar einen Messzyklus hinterher, und
    # ihm fehlt haeufiger ein Feld. Deshalb feldweise zusammenfuehren, wobei 87
    # gewinnt: Im Log vom 28.07.2026 meldete Block 7 eine Hauslast von 550 W
    # und Block 87 gleichzeitig 560 W - die App zeigte 560 W.
    #
    # Der Flussblock gewinnt fuer alle vier Werte. Die Einzelfelder 65.4 (PV)
    # und 4.13 (Netz) sind feiner aufgeloest - Block 87 rundet auf 10 W -, aber
    # jedes von ihnen liest seinen eigenen Augenblick. Vier Werte aus einem
    # Augenblick, die zueinander bilanzieren, sind fuer eine Anzeige mehr wert
    # als 10 W Aufloesung: Sonst zeigt die Uebersicht eine Hauslast, die nicht
    # aufgeht, und genau daran ist die Bilanz hier im August aufgefallen.
    for block_nr in (7, 87):
        gen_raw = f.get(block_nr, [None])[0]
        if not isinstance(gen_raw, bytes):
            continue
        g = _decode_fields(gen_raw)
        # Nur setzen, wenn das Feld wirklich da ist - sonst wuerde ein fehlendes
        # Feld einen bereits gelesenen guten Wert mit 0 ueberschreiben.
        if 1 in g:
            result.house_power_w = _num(g, 1)
        if 2 in g:
            result.grid_power_w = _num(g, 2)
        if 3 in g:
            result.pv_power_w = _num(g, 3)
        if 4 in g:
            result.battery_power_w = _num(g, 4)

    # Feld 4 = Wechselrichter-Block.
    #   1    = AC-Gesamtleistung
    #   3.1  = Phasen (delta-kodiert, Index in Unterfeld 6)
    #   13   = Netzleistung
    #   14.1 = PV-Strings (Index in Unterfeld 1, Leistung in 4)
    pcs_raw = f.get(4, [None])[0]
    if isinstance(pcs_raw, bytes):
        p = _decode_fields(pcs_raw)
        if 1 in p:
            result.pcs_total_w = _num(p, 1)

        # 4.13 = Netzleistung, positiv = Bezug, negativ = Einspeisung.
        #
        # Nachgewiesen am 27.07.2026: Beim Laden der Batterie aus dem Netz
        # stand hier 1719 W, waehrend der Wechselrichter (4.1) mit -1530 W zog
        # und das Haus rund 190 W brauchte - die Summe geht auf. Mit dem Ende
        # der Ladung fiel der Wert binnen Sekunden auf 0.
        #
        # Frueher wurde Feld 65.7 verwendet. Das ist eine Einstellung, keine
        # Messung: An einer Anlage mit Nulleinspeisung steht es dauerhaft auf 0
        # (weshalb der Fehler lange unbemerkt blieb), an einer Anlage mit
        # 10-kW-Begrenzung meldete es konstant 10000.
        if 13 in p:
            netz_rueckfall = _num(p, 13)

        phase_block = p.get(3, [None])[0]
        if isinstance(phase_block, bytes):
            for entry_raw in _decode_fields(phase_block).get(1, []):
                if not isinstance(entry_raw, bytes):
                    continue
                e = _decode_fields(entry_raw)
                index = int(_num(e, 6))
                if not 1 <= index <= 3:
                    continue
                phase: dict[str, float] = {}
                if 1 in e:
                    phase["vol"] = _num(e, 1)
                if 2 in e:
                    phase["amp"] = _num(e, 2)
                if 3 in e:
                    phase["act_pwr"] = _num(e, 3)
                if 4 in e:
                    phase["react_pwr"] = _num(e, 4)
                if 5 in e:
                    phase["apparent_pwr"] = _num(e, 5)
                result.phases[index] = phase

        pv_block = p.get(14, [None])[0]
        if isinstance(pv_block, bytes):
            for entry_raw in _decode_fields(pv_block).get(1, []):
                if not isinstance(entry_raw, bytes):
                    continue
                e = _decode_fields(entry_raw)
                index = int(_num(e, 1))
                if index >= 1 and 2 in e:
                    result.pv_string_voltages[index] = _num(e, 2)
                if index >= 1 and 4 in e:
                    result.pv_strings[index] = _num(e, 4)

        result.grid_frequency_hz = _grid_frequency(p.get(4, []))
        result.grid_voltages = _grid_voltages(p.get(4, []))

    _decode_status(f, result)


    # Rueckfallebenen: Was der Flussblock nicht geliefert hat, kommt aus den
    # Einzelfeldern. Eine Nachricht ohne Block 7/87 traegt sonst gar nichts,
    # obwohl PV, Netz und Batterie in ihr stehen.
    if result.pv_power_w is None and pv_rueckfall is not None:
        result.pv_power_w = pv_rueckfall
    if result.grid_power_w is None and netz_rueckfall is not None:
        result.grid_power_w = netz_rueckfall
    if result.battery_power_w is None and batterie_rueckfall is not None:
        result.battery_power_w = batterie_rueckfall

    return result


def _decode_po2_battery_pack(pdata: bytes) -> Po2BatteryPack | None:
    f = _decode_fields(pdata)
    pack_raw = f.get(5, [None])[0]
    if not isinstance(pack_raw, bytes):
        return None
    p = _decode_fields(pack_raw)
    pack_index = int(_num(p, 15))
    if pack_index < 1:
        return None
    # Korrigiert am 31.07.2026 nach einem Hinweis von Sebastian
    # (ecoflow-energy-ha) und an der laufenden Anlage nachgemessen:
    #
    #   54  ist die Restenergie, NICHT die volle Kapazitaet. Gemessen 4114 Wh
    #       bei 81,5 % und 4137 Wh bei 82,0 % - macht rund 5046 Wh Vollkapazitaet.
    #       Als Kapazitaet gelesen sinkt der Wert beim Entladen; am Schreibtisch
    #       faellt das nicht auf, im Betrieb ist es dauerhaft irrefuehrend.
    #   39  ist der SoH, nicht der SoC: ueber die gesamte Messung konstant 100,0,
    #       waehrend 38 sich bewegte. Das Paar 38/39 spiegelt 2/3.
    #    6  ist eine Zellspannung (3329 mV), keine Packspannung - sie folgt der
    #       Last. Das Teilen durch 10 war schon ein Warnzeichen: Ein float
    #       braucht keine Skalierung.
    #
    # Nachtrag vom 31.07.2026: Die Packspannung gibt es doch - in Feld 9. Sie
    # war uebersehen worden, weil 16,5 V fuer einen Hausspeicher unplausibel
    # niedrig wirken. Die Module sind aber 5S aufgebaut: 16,46 V geteilt durch
    # 3,311 V je Zelle ergibt genau 5 Zellen in Reihe. Bestaetigt ueber die
    # Leistungsbilanz - Feld 9 mal Feld 10 trifft Feld 1 auf 1 % genau, bei
    # beiden Modulen unabhaengig.
    #
    # Die Temperaturfelder wurden am 01.08.2026 ueber einen Lastversuch getrennt
    # (45 min Wallbox, bis 3,6 kW je Modul). Entscheidend ist die Dynamik, nicht
    # der Absolutwert - bei einer sich insgesamt aufheizenden Anlage korreliert
    # jeder traege Sensor zufaellig mit der Last:
    #
    #   23/24/32/33  folgen der Last binnen einer Minute, 11-17 K Hub, bis
    #                7 K/min, und fallen ebenso schnell wieder ab. Das kann nur
    #                Leistungselektronik sein.
    #   31 <= 21 <= 30  gilt in beiden Modulen zu jedem Zeitpunkt beider
    #                Messreihen. Alle drei steigen ueber 45 min monoton um 4-6 K
    #                und ignorieren Lastwechsel - Zelltemperatur min/mittel/max.
    #   22/25        traege wie die Zellen, liegen aber bei 42-54 C. Vermutlich
    #                Kuehlkoerper oder Gehaeuse; nicht uebernommen.
    #   36           steht in beiden Modulen und ueber beide Messreihen konstant
    #                auf 33 - keine Temperatur, sondern ein fester Wert.
    return Po2BatteryPack(
        pack_index=pack_index,
        sn=_bytes(p, 16).decode("utf-8", errors="ignore"),
        soc_percent=_num(p, 38),
        real_soc=_num(p, 38),
        remaining_wh=_num(p, 54),
        temp_c=_num(p, 21),
        temp_min_cell_c=_num(p, 31),
        temp_max_cell_c=_num(p, 30),
        temp_mos_c=_max_of(p, (23, 24, 32, 33)),
        cell_voltage_v=_num(p, 6) / 1000,
        voltage_v=_num(p, 9),
        current_a=_num(p, 10),
        # 1/3/17 tragen dieselbe Bedeutung wie bei der aelteren Generation -
        # geprueft am 28.07.2026: 1122,59 W / 100 % / 4 Zyklen an einem vier
        # Wochen alten System.
        power_w=_num(p, 1),
        # Feld 39, nicht 3. Beide tragen auf einem gesunden Modul konstant
        # 100, die Werte koennen sie also nicht unterscheiden - der Wire-Typ
        # schon: 3 kommt als Varint, 39 als Float. Geprueft an Rohframes
        # dieser Anlage und bestaetigt an einem fremden Mitschnitt ueber
        # 98 Records. Das Paar 38/39 spiegelt 2/3 der aelteren Generation,
        # und 38 ist der Ladestand, der sich bewegt.
        soh_percent=_num(p, 39),
        cycles=int(_num(p, 17)),
    )


@dataclass(frozen=True)
class Frame:
    """Ein entschluesselter Teilrahmen einer MQTT-Nachricht.

    Eine Nachricht buendelt mehrere davon, jeden mit eigenem Befehlspaar.
    """

    cmd_func: int
    cmd_id: int
    pdata: bytes


def iter_frames(raw: bytes) -> list[Frame]:
    """Zerlegt eine MQTT-Payload in ihre Teilrahmen.

    Bewusst ohne jede Kenntnis darueber, welche Befehlspaare diese Integration
    versteht: Der Mitschnitt in ``capture.py`` braucht gerade die, die sie
    nicht versteht, und der waere auf einen zweiten Zerleger angewiesen, wenn
    diese Funktion schon aussortieren wuerde.
    """
    frames: list[Frame] = []
    for header_raw in _decode_fields(raw).get(1, []):
        if not isinstance(header_raw, bytes):
            continue
        h = _decode_fields(header_raw)
        pdata = _bytes(h, 1)
        if not pdata:
            continue
        if int(_num(h, 6)) == 1:
            pdata = _xor_decrypt(pdata, int(_num(h, 14)))
        frames.append(
            Frame(cmd_func=int(_num(h, 8)), cmd_id=int(_num(h, 9)), pdata=pdata)
        )
    return frames


def decode_mqtt_payload(raw: bytes) -> DecodedMessage:
    """Dekodiert eine rohe MQTT-Payload.

    Wirft nicht: Unbekannte oder beschaedigte Nachrichten ergeben ein leeres
    Ergebnis (``has_payload() is False``).
    """
    result = DecodedMessage()

    for frame in iter_frames(raw):
        cmd_func = frame.cmd_func
        cmd_id = frame.cmd_id
        pdata = frame.pdata

        if cmd_func == 96:
            if cmd_id == 1:
                result.ems_heartbeat = _decode_ems_heartbeat(pdata)
            elif cmd_id == 7:
                result.battery_packs.extend(_decode_battery_packs(pdata))
            elif cmd_id == 33:
                result.energy_stream = _decode_energy_stream(pdata)
        elif cmd_func == 254:
            if cmd_id == 39:
                telemetry = _decode_po2_telemetry(pdata)
                result.po2_telemetry = (
                    merge_po2_telemetry(result.po2_telemetry, telemetry)
                    if result.po2_telemetry
                    else telemetry
                )
            elif cmd_id == 46:
                pack = _decode_po2_battery_pack(pdata)
                if pack:
                    result.po2_battery_packs.append(pack)

    return result
