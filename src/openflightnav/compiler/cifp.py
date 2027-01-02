"""FAA CIFP (ARINC 424-18) ingester (17 U.S.C. § 105 public domain).

Schema v2 parser preserving authoritative ARINC 424-18 parameters & provenance:
  - D  / DB / PN : VHF (with split VOR/DME antennas & station decl), Enroute & Terminal NDBs
  - PA / PG / PI : Airport ARP/magvar, Runway thresholds/bearings, Localizers & Glideslopes
  - EA / PC      : Enroute & Terminal Waypoints
  - HA / HC      : Heliport Reference Points & Heliport Terminal Waypoints
  - ER           : Enroute Airways
  - PD/PE/PF     : SID, STAR, and IAP Procedure Legs (+ cont '2' 'W' LOS metadata)
  - HD / HF      : Heliport SID & IAP Procedure Legs
  - PP           : WAAS SBAS Final Approach Segment (FAS) Path Point blocks
  - UC / UR      : Controlled & Restrictive/Special-Use Airspace polygons

Critical v2 corrections over v0.1.0:
  - Fixes stateful `is_missed_approach` tracking per (airport, proc_type, proc_id,
    route_type, transition_id): MAPt (`wp_desc[3]=='M'`) is the final leg of Final
    Approach (`is_missed_approach=0`); missed approach starts at the first leg after
    MAPt (`wp_desc[2]=='M'` or subsequent legs) and stays `1` through the missed segment.
  - Preserves all geometry-critical ARINC 424-18 leg fields, split VOR/DME coordinates,
    `PN` terminal NDBs, `PI` localizers/station declination, and `PA`/`PG` anchors.
  - Never fabricates coordinates for genuinely missing FAA CIFP references; logs them
    explicitly to `data_anomalies`.
"""

from __future__ import annotations

import json
import math
import sqlite3
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from openflightnav.geo import (
    METERS_PER_NM,
    geodesic_arc_points,
    geodesic_distance_m,
    geodesic_interpolate,
    geodesic_inverse,
)
from openflightnav.types import DataQuality


@dataclass
class CifpReferenceContext:
    """Authoritative CIFP reference metadata passed to the procedure geometry builder."""

    pa_airports: dict[str, dict[str, Any]] = field(default_factory=dict)
    pg_runways: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    navaid_station_decl: dict[tuple[str, str, str], float] = field(default_factory=dict)
    paired_dme_station_decl: dict[tuple[str, str, str], float] = field(default_factory=dict)
    navaid_dme_bias: dict[tuple[str, str, str], float] = field(default_factory=dict)
    navaid_nav_class: dict[tuple[str, str, str], str] = field(default_factory=dict)
    localizers: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    gbas_paths: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)


def _is_ascii_digits(s: str) -> bool:
    return bool(s) and s.isascii() and s.isdigit()


def parse_arinc_lat(s: str) -> float | None:
    s = s.strip()
    if len(s) < 9 or s[0] not in ("N", "S") or not _is_ascii_digits(s[1:9]):
        return None
    deg = int(s[1:3])
    mn = int(s[3:5])
    sec_whole = int(s[5:7])
    sec_frac = int(s[7:9])
    if mn >= 60 or sec_whole >= 60:
        return None
    val = deg + mn / 60.0 + (sec_whole + sec_frac / 100.0) / 3600.0
    if val > 90.0:
        return None
    return -val if s[0] == "S" else val


def parse_arinc_lon(s: str) -> float | None:
    s = s.strip()
    if len(s) < 10 or s[0] not in ("E", "W") or not _is_ascii_digits(s[1:10]):
        return None
    deg = int(s[1:4])
    mn = int(s[4:6])
    sec_whole = int(s[6:8])
    sec_frac = int(s[8:10])
    if mn >= 60 or sec_whole >= 60:
        return None
    val = deg + mn / 60.0 + (sec_whole + sec_frac / 100.0) / 3600.0
    if val > 180.0:
        return None
    return -val if s[0] == "W" else val


def parse_arinc_lat_hr(s: str) -> float | None:
    """Parse 11-char ARINC 424 high-res latitude (0.0001 arcsec, e.g. 'N3950274020')."""
    t = s.strip()
    if len(t) == 9:
        return parse_arinc_lat(t)
    if len(t) < 11 or t[0] not in ("N", "S") or not _is_ascii_digits(t[1:11]):
        return None
    deg = int(t[1:3])
    mn = int(t[3:5])
    sec_whole = int(t[5:7])
    sec_frac = int(t[7:11])
    if mn >= 60 or sec_whole >= 60:
        return None
    val = deg + mn / 60.0 + (sec_whole + sec_frac / 10000.0) / 3600.0
    if val > 90.0:
        return None
    return -val if t[0] == "S" else val


def parse_arinc_lon_hr(s: str) -> float | None:
    """Parse 12-char ARINC 424 high-res longitude (0.0001 arcsec, e.g. 'W10443359630')."""
    t = s.strip()
    if len(t) == 10:
        return parse_arinc_lon(t)
    if len(t) < 12 or t[0] not in ("E", "W") or not _is_ascii_digits(t[1:12]):
        return None
    deg = int(t[1:4])
    mn = int(t[4:6])
    sec_whole = int(t[6:8])
    sec_frac = int(t[8:12])
    if mn >= 60 or sec_whole >= 60:
        return None
    val = deg + mn / 60.0 + (sec_whole + sec_frac / 10000.0) / 3600.0
    if val > 180.0:
        return None
    return -val if t[0] == "W" else val


def parse_arinc_alt(raw: str) -> tuple[float | None, str]:
    """Parse ARINC 424 5-char altitude field -> (feet, ref_code)."""
    s = raw.strip().upper()
    if not s:
        return None, "UNK"
    if s in ("GND", "SFC", "MSL"):
        return 0.0, "SFC"
    if s in ("UNLTD", "UNL"):
        return None, "UNL"
    if s.startswith("FL"):
        try:
            return float(int(s[2:]) * 100), "FL"
        except ValueError:
            return None, "UNK"
    if s.endswith("A") and s[:-1].isdigit():
        return float(int(s[:-1])), "AGL"
    if s.endswith("M") and s[:-1].isdigit():
        return float(int(s[:-1])), "MSL"
    if s.isdigit():
        return float(int(s)), "MSL"
    return None, "UNK"


def parse_arinc_mag_var(raw: str) -> float | None:
    s = raw.strip().upper()
    if len(s) < 5 or s[0] not in ("E", "W", "T"):
        return None
    if s[0] == "T":
        return 0.0
    if not _is_ascii_digits(s[1:5]):
        return None
    val = int(s[1:5]) / 10.0
    if val > 180.0:
        return None
    return -val if s[0] == "W" else val


def parse_arinc_course(raw: str) -> tuple[float | None, bool]:
    """Parse 4-char ARINC 424 magnetic/true course (e.g., '0781' -> (78.1, False), '078T' -> (78.0, True))."""
    s = raw.strip().upper()
    if not s:
        return None, False
    if s.endswith("T") and _is_ascii_digits(s[:-1]):
        val = float(int(s[:-1]))
        return (val, True) if 0.0 <= val <= 360.0 else (None, False)
    if _is_ascii_digits(s):
        val = int(s) / 10.0
        return (val, False) if 0.0 <= val <= 360.0 else (None, False)
    return None, False


def parse_arinc_rnp(raw: str) -> float | None:
    """Parse 3-char ARINC 424-18 §5.211 RNP (2-digit mantissa + 1-digit negative exponent)."""
    s = raw.strip()
    if len(s) != 3 or not s.isdigit():
        return None
    mantissa = int(s[0:2])
    exponent = int(s[2])
    return round(mantissa * (10.0 ** (-exponent)), 4)


def parse_arinc_dist_or_time(raw: str) -> tuple[float | None, float | None]:
    """Parse 4-char ARINC 424 Route Distance / Holding Time ('0075' -> (7.5, None), 'T010' -> (None, 1.0))."""
    s = raw.strip().upper()
    if not s:
        return None, None
    if s.startswith("T") and s[1:].isdigit():
        return None, int(s[1:]) / 10.0
    if s.isdigit():
        return int(s) / 10.0, None
    return None, None


def parse_arinc_vpa(raw: str) -> float | None:
    """Parse 4-char ARINC 424 Vertical Path Angle (hundredths of deg, e.g. '-300' -> -3.0).

    Blank/zero placeholders (' 000', '0000') indicate no published VPA and return None.
    """
    s = raw.strip()
    if not s:
        return None
    try:
        val = int(s)
    except ValueError:
        return None
    if val == 0:
        return None
    return val / 100.0


def _parse_proc_alt(raw: str) -> tuple[int | None, str]:
    ft, ref = parse_arinc_alt(raw)
    if ft is None:
        return None, "" if ref == "UNK" else ref
    return int(round(ft)), ref


def _parse_int(raw: str) -> int | None:
    s = raw.strip()
    if not s or not s.lstrip("+-").isdigit():
        return None
    return int(s)


def _parse_fix_role(wp_desc: str) -> str:
    """Map ARINC 424-18 §5.17 4-char Waypoint Description Code -> backward-compatible fix role."""
    if len(wp_desc) < 4:
        return ""
    c4 = wp_desc[3]
    if c4 in ("A", "C", "D"):
        return "IAF"
    if c4 in ("B", "I"):
        return "IF"
    if c4 == "F":
        return "FAF"
    if c4 == "M":
        return "MAP"
    if c4 == "H":
        return "MAHP"
    if wp_desc[0] == "G":
        return "RWY"
    return ""


def _parse_arinc_wp_desc_role(wp_desc: str) -> str:
    """Map ARINC 424-18 §5.17 col 43 Waypoint Description Code -> exact ARINC role (preserves FACF)."""
    if len(wp_desc) < 4:
        return ""
    c4 = wp_desc[3]
    if c4 in ("A", "C"):
        return "IAF"
    if c4 == "D":
        return "IAF_FACF"
    if c4 == "B":
        return "IF"
    if c4 == "I":
        return "FACF"
    if c4 == "F":
        return "FAF"
    if c4 == "M":
        return "MAP"
    if c4 == "H":
        return "MAHP"
    if wp_desc[0] == "G":
        return "RWY"
    return ""


def _circle_ring(lat: float, lon: float, radius_nm: float) -> list[list[float]]:
    if not (math.isfinite(lat) and math.isfinite(lon) and math.isfinite(radius_nm) and radius_nm > 0.0):
        raise ValueError(f"Circle airspace requires finite coordinates and positive radius_nm, got {radius_nm!r}")
    dist_m = radius_nm * METERS_PER_NM
    arc_pts, _ = geodesic_arc_points(
        lat, lon, dist_m, 0.0, 0.0, "R",
        max_step_deg=5.0, max_sagitta_m=10.0, full_circle_on_zero=True,
    )
    ring = [[round(plon, 6), round(plat, 6)] for plat, plon in arc_pts]
    if ring and ring[0] != ring[-1]:
        ring.append(ring[0])
    return ring


def _airspace_ring(segs: list[dict[str, Any]]) -> tuple[list[list[float]], str]:
    """Closed `[lon, lat]` ring of one airspace's boundary segments, or `([], why)`.

    Each segment runs from its own point to the next segment's; the last returns to the first.
    `L`/`R` arcs follow the published center on the WGS84 ellipsoid, and long straight `G`/`H`
    edges are WGS84-geodesic interpolated to `<= 10 m` chord sagitta.
    """
    if not segs:
        return [], "empty boundary segment list"
    first = segs[0]
    if len(segs) == 1 and first["bvia"].startswith("C"):
        if (
            first["arc_lat"] is None
            or first["arc_lon"] is None
            or first["arc_dist_nm"] is None
            or not (math.isfinite(first["arc_dist_nm"]) and first["arc_dist_nm"] > 0.0)
        ):
            return [], "circle without a center or positive radius"
        return _circle_ring(first["arc_lat"], first["arc_lon"], first["arc_dist_nm"]), ""
    if len(segs) < 3 and not any(s["bvia"][:1] in ("L", "R") for s in segs):
        return [], "fewer than three boundary points"
    ring: list[list[float]] = []
    for i, s in enumerate(segs):
        if s["lat"] is None or s["lon"] is None:
            return [], f"segment {s['seq']} without a start point"
        nxt = segs[(i + 1) % len(segs)]
        pts = [(s["lat"], s["lon"])]
        if s["bvia"][:1] in ("L", "R"):
            if s.get("arc_dist_nm") is not None and s["arc_dist_nm"] <= 0.0:
                return [], f"arc segment {s['seq']} has non-positive radius"
            if s["arc_lat"] is None or s["arc_lon"] is None or nxt["lat"] is None or nxt["lon"] is None:
                return [], f"arc segment {s['seq']} without a center or end point"
            ctr = (s["arc_lat"], s["arc_lon"])
            r0, az0, _ = geodesic_inverse(*ctr, *pts[0])
            r1, az1, _ = geodesic_inverse(*ctr, nxt["lat"], nxt["lon"])
            if min(r0, r1) <= 0.0:
                return [], f"arc segment {s['seq']} starts or ends at its own center"
            arc, _ = geodesic_arc_points(
                *ctr, r0, az0, az1, s["bvia"][0],
                max_step_deg=5.0, max_sagitta_m=10.0, start_point=pts[0], end_radius_m=r1,
                full_circle_on_zero=(len(segs) == 1),
            )
            pts = arc[:-1]
        elif nxt["lat"] is not None and nxt["lon"] is not None:
            edge_dist_m = geodesic_distance_m(s["lat"], s["lon"], nxt["lat"], nxt["lon"])
            if edge_dist_m > 20_000.0:
                interp = geodesic_interpolate(
                    s["lat"], s["lon"], nxt["lat"], nxt["lon"],
                    max_seg_m=50_000.0, max_sagitta_m=10.0,
                )
                pts = interp[:-1]
        ring += [[round(lon, 6), round(lat, 6)] for lat, lon in pts]
    if ring[0] != ring[-1]:
        ring.append(ring[0])
    return (ring, "") if len(ring) >= 4 else ([], "fewer than three boundary points")


def ingest_cifp_zip(
    conn: sqlite3.Connection,
    cifp_zip_path: str | Path,
    source_id: str,
    include_cifp_controlled_airspace: bool = False,
    *,
    ref_context: CifpReferenceContext | None = None,
) -> tuple[dict[str, int], dict[tuple[str, str], tuple[float, float]]]:
    """Ingest FAA CIFP ARINC 424-18 archive into Schema v2 tables.

    Returns `(counts_dict, cifp_runway_thresholds_by_(icao, rwy_end_id))` for
    NASR-vs-CIFP cross-validation. If `ref_context` is provided, populates it
    with parsed CIFP `PA` airport magvars, `PG` runway geometry, `PI` localizers,
    and navaid station declinations for procedure geometry reconstruction.
    """
    ctx = ref_context if ref_context is not None else CifpReferenceContext()

    nav_rows: list[tuple] = []
    # Deduplicate physical DB/PN NDB records by (region, ident, freq, lat_u6, lon_u6)
    ndb_physical: dict[tuple[str, str, str, int, int], dict[str, Any]] = {}
    # DME-capable VHF records indexed by (region, ident) for NDB/DME (DB + D ) pairing
    dme_capable_by_reg_ident: dict[
        tuple[str, str], list[tuple[float, float, float | None, float | None, str]]
    ] = defaultdict(list)
    loc_rows: list[tuple] = []
    gbas_rows: list[tuple] = []
    wp_rows: list[tuple] = []
    awy_rows: list[tuple] = []
    proc_raw: list[dict[str, Any]] = []
    los_by_leg_key: dict[tuple[str, str, str, str, str, int], str] = {}
    fas_by_key: dict[tuple[str, str, str], dict] = {}
    fas_waas_ch: dict[tuple[str, str, str], int] = {}
    cifp_rwy_thr: dict[tuple[str, str], tuple[float, float]] = {}

    # Section-qualified coordinate lookup tables:
    #   fix_by_sec[(sec2, airport_or_empty, region, ident)] = (lat, lon)
    #   nav_dme_by_sec[(sec2, airport_or_empty, region, ident)] = (dme_lat, dme_lon)
    fix_by_sec: dict[tuple[str, str, str, str], tuple[float, float]] = {}
    fix_by_arpt_reg: dict[tuple[str, str, str], tuple[float, float]] = {}
    fix_by_reg: dict[tuple[str, str], tuple[float, float]] = {}
    nav_dme_by_sec: dict[tuple[str, str, str, str], tuple[float, float]] = {}
    nav_by_reg_fallback: dict[tuple[str, str], list[tuple[str, tuple[float, float], tuple[float, float] | None]]] = defaultdict(list)

    # Airspace segment accumulator keyed by volume identity
    asp_groups: dict[tuple, list[dict]] = defaultdict(list)
    anomalies: list[tuple] = []

    with zipfile.ZipFile(cifp_zip_path) as zf:
        cifp_names = [n for n in zf.namelist() if "FAACIFP" in n.upper()]
        if not cifp_names:
            raise ValueError(f"No FAACIFP18 file found in {cifp_zip_path}")
        with zf.open(cifp_names[0]) as f:
            for line_no, raw_line in enumerate(f, 1):
                if not raw_line.startswith(b"S") or len(raw_line) < 95:
                    continue
                line = raw_line.decode("ascii", errors="replace").rstrip("\r\n")
                if "\ufffd" in line:
                    anomalies.append((
                        "WARNING",
                        "NON_ASCII_CIFP_BYTES",
                        f"line:{line_no}",
                        source_id,
                        "",
                        f"Non-ASCII byte(s) replaced on CIFP line {line_no} to preserve 132-byte fixed-width columns.",
                        None,
                    ))
                if len(line) < 132:
                    line = line.ljust(132)
                area = line[1:4].strip()
                sec = line[4:5]
                sub = line[5:6]
                sub2 = line[12:13]

                # 1. VHF Navaids (D ) & Enroute NDBs (DB)
                if sec == "D" and sub in (" ", "B"):
                    if line[21:22] not in ("0", "1"):
                        continue
                    ident = line[13:17].strip()
                    region = line[19:21].strip()
                    freq = line[22:27].strip()
                    nclass = line[27:32].strip()
                    vor_lat = parse_arinc_lat(line[32:41])
                    vor_lon = parse_arinc_lon(line[41:51])
                    dme_lat = parse_arinc_lat(line[55:64]) if sub == " " else None
                    dme_lon = parse_arinc_lon(line[64:74]) if sub == " " else None
                    lat, lon = vor_lat, vor_lon
                    if lat is None and dme_lat is not None:
                        lat, lon = dme_lat, dme_lon
                    if lat is None or lon is None:
                        continue
                    mag_var = parse_arinc_mag_var(line[74:79])
                    dme_elev_ft = float(v) if (sub == " " and (v := _parse_int(line[79:84])) is not None) else None
                    dme_bias_raw = _parse_int(line[85:87]) if sub == " " else None
                    dme_bias_nm = (dme_bias_raw / 10.0) if dme_bias_raw is not None else None
                    # For VHF navaids, col 75-79 is station declination; for NDB it is magnetic variation
                    station_decl = mag_var if sub == " " else None
                    name = line[93:123].strip()
                    sec2 = "D " if sub == " " else "DB"
                    if sub == " ":
                        nav_rows.append((
                            area, "VHF", ident, region,
                            freq, nclass, lat, lon, mag_var, name, source_id,
                            dme_lat, dme_lon, dme_elev_ft, station_decl, dme_bias_nm,
                            "ENROUTE",
                        ))
                        ctx.navaid_nav_class[(sec2, region, ident)] = nclass
                        if dme_bias_nm is not None:
                            ctx.navaid_dme_bias[(sec2, region, ident)] = dme_bias_nm
                        if dme_lat is not None and dme_lon is not None:
                            dme_capable_by_reg_ident[(region, ident)].append(
                                (dme_lat, dme_lon, station_decl, dme_bias_nm, nclass)
                            )
                    else:
                        ndb_key = (region, ident, freq, round(lat * 1_000_000), round(lon * 1_000_000))
                        existing = ndb_physical.get(ndb_key)
                        if existing is None:
                            ndb_physical[ndb_key] = {
                                "area": area, "ident": ident, "region": region, "freq": freq,
                                "nclass": nclass, "lat": lat, "lon": lon, "mag_var": mag_var,
                                "name": name, "nav_scope": "ENROUTE",
                            }
                        else:
                            # Merge DB over existing PN record -> ENROUTE_AND_TERMINAL (prefer richer DB class)
                            existing["area"] = area
                            existing["nclass"] = nclass or existing["nclass"]
                            if mag_var is not None:
                                existing["mag_var"] = mag_var
                            if name:
                                existing["name"] = name
                            if existing["nav_scope"] == "TERMINAL":
                                existing["nav_scope"] = "ENROUTE_AND_TERMINAL"
                    fix_by_sec[(sec2, "", region, ident)] = (lat, lon)
                    fix_by_arpt_reg[("", region, ident)] = (lat, lon)
                    fix_by_reg[(region, ident)] = (lat, lon)
                    if dme_lat is not None and dme_lon is not None:
                        nav_dme_by_sec[(sec2, "", region, ident)] = (dme_lat, dme_lon)
                        dme_pt: tuple[float, float] | None = (dme_lat, dme_lon)
                    else:
                        dme_pt = None
                    nav_by_reg_fallback[(region, ident)].append((sec2, (lat, lon), dme_pt))
                    if station_decl is not None:
                        ctx.navaid_station_decl[(sec2, region, ident)] = station_decl

                # 1b. Terminal NDBs (PN at line[4:6] == 'PN')
                elif sec == "P" and sub == "N":
                    if line[21:22] not in ("0", "1"):
                        continue
                    arpt = line[6:10].strip()
                    ident = line[13:17].strip()
                    region = line[19:21].strip() or line[10:12].strip()
                    freq = line[22:27].strip()
                    nclass = line[27:32].strip()
                    lat = parse_arinc_lat(line[32:41])
                    lon = parse_arinc_lon(line[41:51])
                    if lat is None or lon is None:
                        continue
                    mag_var = parse_arinc_mag_var(line[74:79])
                    name = line[93:123].strip()
                    ndb_key = (region, ident, freq, round(lat * 1_000_000), round(lon * 1_000_000))
                    existing = ndb_physical.get(ndb_key)
                    if existing is None:
                        ndb_physical[ndb_key] = {
                            "area": area, "ident": ident, "region": region, "freq": freq,
                            "nclass": nclass, "lat": lat, "lon": lon, "mag_var": mag_var,
                            "name": name, "nav_scope": "TERMINAL",
                        }
                    else:
                        if existing["nav_scope"] == "ENROUTE":
                            existing["nav_scope"] = "ENROUTE_AND_TERMINAL"
                        if existing["mag_var"] is None and mag_var is not None:
                            existing["mag_var"] = mag_var
                        if not existing["name"] and name:
                            existing["name"] = name
                    fix_by_sec[("PN", arpt, region, ident)] = (lat, lon)
                    fix_by_sec[("PN", "", region, ident)] = (lat, lon)
                    fix_by_arpt_reg[(arpt, region, ident)] = (lat, lon)
                    fix_by_reg[(region, ident)] = (lat, lon)
                    nav_by_reg_fallback[(region, ident)].append(("PN", (lat, lon), None))

                # 2. Enroute Waypoints (EA)
                elif sec == "E" and sub == "A":
                    if line[21:22] not in ("0", "1"):
                        continue
                    ident = line[13:18].strip()
                    region = line[19:21].strip()
                    wtype = line[26:29].strip()
                    lat = parse_arinc_lat(line[32:41])
                    lon = parse_arinc_lon(line[41:51])
                    if lat is None or lon is None:
                        continue
                    name = line[98:123].strip()
                    wp_rows.append((
                        area, "ENROUTE", "", ident, region, wtype, lat, lon, name, source_id,
                    ))
                    fix_by_sec[("EA", "", region, ident)] = (lat, lon)
                    fix_by_arpt_reg[("", region, ident)] = (lat, lon)
                    fix_by_reg[(region, ident)] = (lat, lon)

                # 3. Terminal Waypoints (PC) & Heliport Terminal Waypoints (HC)
                elif sec in ("P", "H") and sub2 == "C":
                    if line[21:22] not in ("0", "1"):
                        continue
                    arpt = line[6:10].strip()
                    ident = line[13:18].strip()
                    region = line[19:21].strip()
                    wtype = line[26:29].strip()
                    lat = parse_arinc_lat(line[32:41])
                    lon = parse_arinc_lon(line[41:51])
                    if lat is None or lon is None:
                        continue
                    name = line[98:123].strip()
                    wp_rows.append((
                        area, "TERMINAL", arpt, ident, region, wtype, lat, lon, name, source_id,
                    ))
                    sec2 = f"{sec}C"
                    fix_by_sec[(sec2, arpt, region, ident)] = (lat, lon)
                    fix_by_arpt_reg[(arpt, region, ident)] = (lat, lon)
                    fix_by_reg[(region, ident)] = (lat, lon)

                # 4a. Airport (PA) & Heliport (HA) Reference Points + Magnetic Variation
                elif sec in ("P", "H") and sub2 == "A":
                    if line[21:22] not in ("0", "1"):
                        continue
                    arpt = line[6:10].strip()
                    region = line[10:12].strip()
                    lat = parse_arinc_lat(line[32:41])
                    lon = parse_arinc_lon(line[41:51])
                    mv = parse_arinc_mag_var(line[51:56])
                    elev = _parse_int(line[56:61])
                    trans_alt = _parse_int(line[70:75])
                    if lat is not None and lon is not None:
                        sec2 = f"{sec}A"
                        fix_by_sec[(sec2, arpt, region, arpt)] = (lat, lon)
                        fix_by_sec[(sec2, "", region, arpt)] = (lat, lon)
                        fix_by_arpt_reg[(arpt, region, arpt)] = (lat, lon)
                        ctx.pa_airports[arpt] = {
                            "airport_id": arpt,
                            "region": region,
                            "lat_deg": lat,
                            "lon_deg": lon,
                            "mag_var_deg": mv,
                            "elev_ft": float(elev) if elev is not None else None,
                            "trans_alt_ft": trans_alt,
                            "is_heliport": (sec == "H"),
                        }

                # 4b. Runways (PG) -> NASR-vs-CIFP cross-validation, runway fix resolution & SID DER
                elif sec == "P" and sub2 == "G":
                    if line[21:22] not in ("0", "1"):
                        continue
                    arpt = line[6:10].strip()
                    region = line[10:12].strip()
                    rwy_end = line[13:18].strip()  # e.g., RW07L
                    rwy_len = _parse_int(line[22:27])
                    rwy_brg, rwy_brg_true = parse_arinc_course(line[27:31])
                    lat = parse_arinc_lat(line[32:41])
                    lon = parse_arinc_lon(line[41:51])
                    elev = _parse_int(line[66:71])
                    if lat is not None and lon is not None:
                        end_clean = rwy_end[2:] if rwy_end.startswith("RW") else rwy_end
                        cifp_rwy_thr[(arpt, end_clean)] = (lat, lon)
                        fix_by_sec[("PG", arpt, region, rwy_end)] = (lat, lon)
                        fix_by_arpt_reg[(arpt, region, rwy_end)] = (lat, lon)
                        ctx.pg_runways[(arpt, rwy_end)] = {
                            "airport_id": arpt,
                            "region": region,
                            "rwy_id": rwy_end,
                            "rwy_end_clean": end_clean,
                            "thr_lat_deg": lat,
                            "thr_lon_deg": lon,
                            "length_ft": rwy_len,
                            "bearing_deg": rwy_brg,
                            "bearing_is_true": rwy_brg_true,
                            "elev_ft": float(elev) if elev is not None else None,
                            "displaced_ft": _parse_int(line[71:75]) or 0,
                        }

                # 4c. Localizers & Glideslopes (PI)
                elif sec == "P" and sub2 == "I":
                    if line[21:22] not in ("0", "1"):
                        continue
                    arpt = line[6:10].strip()
                    region = line[10:12].strip()
                    loc_ident = line[13:17].strip()
                    cat = line[17:18].strip()
                    freq = line[22:27].strip()
                    rwy_id = line[27:32].strip()
                    loc_lat = parse_arinc_lat(line[32:41])
                    loc_lon = parse_arinc_lon(line[41:51])
                    if loc_lat is None or loc_lon is None:
                        continue
                    loc_brg, loc_brg_true = parse_arinc_course(line[51:55])
                    gs_lat = parse_arinc_lat(line[55:64])
                    gs_lon = parse_arinc_lon(line[64:74])
                    loc_w_raw = _parse_int(line[83:87])
                    loc_width_deg = (loc_w_raw / 100.0) if loc_w_raw is not None else None
                    gs_ang_raw = _parse_int(line[87:90])
                    gs_angle_deg = (gs_ang_raw / 100.0) if gs_ang_raw is not None else None
                    station_decl = parse_arinc_mag_var(line[90:95])
                    tch_raw = _parse_int(line[95:97])
                    tch_ft = float(tch_raw) if tch_raw is not None else None
                    gs_el_raw = _parse_int(line[97:102])
                    gs_elev_ft = float(gs_el_raw) if gs_el_raw is not None else None
                    loc_rows.append((
                        area, arpt, region, loc_ident, cat, freq, rwy_id,
                        loc_lat, loc_lon, loc_brg, 1 if loc_brg_true else 0,
                        gs_lat, gs_lon, loc_width_deg, gs_angle_deg,
                        station_decl, gs_elev_ft, tch_ft, source_id,
                    ))
                    fix_by_sec[("PI", arpt, region, loc_ident)] = (loc_lat, loc_lon)
                    fix_by_sec[("PI", "", region, loc_ident)] = (loc_lat, loc_lon)
                    fix_by_arpt_reg[(arpt, region, loc_ident)] = (loc_lat, loc_lon)
                    nav_by_reg_fallback[(region, loc_ident)].append(("PI", (loc_lat, loc_lon), None))
                    ctx.localizers[(arpt, loc_ident)] = {
                        "airport_id": arpt,
                        "region": region,
                        "loc_ident": loc_ident,
                        "runway_id": rwy_id,
                        "loc_lat_deg": loc_lat,
                        "loc_lon_deg": loc_lon,
                        "loc_bearing_deg": loc_brg,
                        "loc_bearing_is_true": loc_brg_true,
                        "gs_lat_deg": gs_lat,
                        "gs_lon_deg": gs_lon,
                        "gs_angle_deg": gs_angle_deg,
                        "station_decl_deg": station_decl,
                        "tch_ft": tch_ft,
                    }
                    if station_decl is not None:
                        ctx.navaid_station_decl[("PI", region, loc_ident)] = station_decl

                # 4d. GBAS / GLS Reference Paths (PT, ARINC 424-18 §4.1.29)
                elif sec == "P" and sub2 == "T":
                    if line[21:22] not in ("0", "1"):
                        continue
                    arpt = line[6:10].strip()
                    region = line[10:12].strip()
                    gls_ident = line[13:17].strip()
                    cat = line[17:18].strip()
                    gls_channel = _parse_int(line[22:27])
                    rwy_id = line[27:32].strip()
                    app_brg, app_brg_true = parse_arinc_course(line[51:55])
                    st_lat = parse_arinc_lat(line[55:64])
                    st_lon = parse_arinc_lon(line[64:74])
                    if st_lat is None or st_lon is None or not gls_ident:
                        continue
                    st_ident = line[74:78].strip()
                    gpa_raw = _parse_int(line[87:90])
                    gpa_deg = (gpa_raw / 100.0) if gpa_raw is not None else None
                    mag_var = parse_arinc_mag_var(line[90:95])
                    st_elev_raw = _parse_int(line[97:102])
                    st_elev_ft = float(st_elev_raw) if st_elev_raw is not None else None
                    svr_nm = _parse_int(line[102:105])
                    gbas_rows.append((
                        area, arpt, region, gls_ident, cat, gls_channel, rwy_id,
                        app_brg, 1 if app_brg_true else 0,
                        st_lat, st_lon, st_ident, gpa_deg, mag_var, st_elev_ft, svr_nm,
                        source_id,
                    ))
                    fix_by_sec[("PT", arpt, region, gls_ident)] = (st_lat, st_lon)
                    fix_by_sec[("PT", "", region, gls_ident)] = (st_lat, st_lon)
                    fix_by_arpt_reg[(arpt, region, gls_ident)] = (st_lat, st_lon)
                    nav_by_reg_fallback[(region, gls_ident)].append(("PT", (st_lat, st_lon), None))
                    ctx.gbas_paths[(arpt, gls_ident)] = {
                        "airport_id": arpt,
                        "region": region,
                        "gls_ref_path_ident": gls_ident,
                        "gls_channel": gls_channel,
                        "runway_id": rwy_id,
                        "approach_bearing_deg": app_brg,
                        "approach_bearing_is_true": app_brg_true,
                        "station_lat_deg": st_lat,
                        "station_lon_deg": st_lon,
                        "station_ident": st_ident,
                        "glidepath_angle_deg": gpa_deg,
                        "mag_var_deg": mag_var,
                    }
                    if mag_var is not None:
                        ctx.navaid_station_decl[("PT", region, gls_ident)] = mag_var

                # 5. Enroute Airways (ER)
                elif sec == "E" and sub == "R":
                    if line[38:39] not in ("0", "1"):
                        continue
                    route_id = line[13:18].strip()
                    seq = _parse_int(line[25:29]) or 0
                    fix_id = line[29:34].strip()
                    fix_reg = line[34:36].strip()
                    fix_sec = line[36:38].strip()
                    rtype = line[43:44].strip()
                    min_alt = line[83:88].strip()
                    max_alt = line[93:98].strip()
                    if min_alt == "UNKNN":
                        min_alt = ""
                    if max_alt == "UNKNN":
                        max_alt = ""
                    awy_rows.append((
                        area, route_id, seq, fix_id, fix_reg, fix_sec,
                        rtype, min_alt, max_alt, source_id,
                    ))

                # 6. Procedures: Airport SID/STAR/IAP (PD/PE/PF) & Heliport SID/IAP (HD/HF)
                elif sec in ("P", "H") and sub2 in ("D", "E", "F"):
                    cont = line[38:39]
                    arpt = line[6:10].strip()
                    ptype = {"D": "SID", "E": "STAR", "F": "IAP"}[sub2]
                    pid = line[13:19].strip()
                    rtype = line[19:20].strip()
                    trans = line[20:25].strip()
                    seq = _parse_int(line[26:29]) or 0
                    if cont == "2" and line[39:40] == "W":
                        # Level-of-Service continuation record (LPV / LNAV-VNAV / LNAV / LP)
                        los_text = " ".join(line[40:106].split())
                        if los_text:
                            lkey = (arpt, ptype, pid, rtype, trans, seq)
                            prev_los = los_by_leg_key.get(lkey, "")
                            los_by_leg_key[lkey] = f"{prev_los}; {los_text}" if prev_los else los_text
                        continue
                    if cont not in ("0", "1"):
                        continue

                    fix_id = line[29:34].strip()
                    fix_reg = line[34:36].strip()
                    fix_sec = line[36:38]  # preserve trailing space for 'D '
                    fix_sec_norm = fix_sec if fix_sec == "D " else fix_sec.strip()
                    wp_desc = line[39:43]
                    turn_dir = line[43:44].strip()
                    rnp_nm = parse_arinc_rnp(line[44:47])
                    path_term = line[47:49].strip()
                    turn_dir_valid = 1 if line[49:50].strip().upper() == "Y" else 0

                    rec_nav = line[50:54].strip()
                    rec_nav_reg = line[54:56].strip()
                    rec_nav_sec_raw = line[78:80]
                    rec_nav_sec = rec_nav_sec_raw if rec_nav_sec_raw == "D " else rec_nav_sec_raw.strip()

                    arc_rad_raw = _parse_int(line[56:62])
                    arc_radius_nm = (arc_rad_raw / 1000.0) if (arc_rad_raw is not None and arc_rad_raw > 0) else None
                    theta_raw = _parse_int(line[62:66])
                    theta_deg = (theta_raw / 10.0) if theta_raw is not None else None
                    rho_raw = _parse_int(line[66:70])
                    rho_nm = (rho_raw / 10.0) if rho_raw is not None else None

                    course_deg, course_is_true = parse_arinc_course(line[70:74])
                    route_dist_nm, hold_time_min = parse_arinc_dist_or_time(line[74:78])

                    alt_desc = line[82:83].strip()
                    alt1_ft, alt1_ref = _parse_proc_alt(line[84:89])
                    alt2_ft, alt2_ref = _parse_proc_alt(line[89:94])
                    trans_alt_ft = _parse_int(line[94:99])
                    speed_kt = _parse_int(line[99:102])
                    vpa_deg = parse_arinc_vpa(line[102:106])

                    ctr_fix = line[106:111].strip()
                    ctr_reg = line[112:114].strip()
                    ctr_sec_raw = line[114:116]
                    ctr_sec = ctr_sec_raw if ctr_sec_raw == "D " else ctr_sec_raw.strip()

                    speed_desc = line[117:118].strip()
                    route_qual1 = line[118:119].strip()
                    route_qual2 = line[119:120].strip()
                    cifp_rec_no = _parse_int(line[123:128])
                    cifp_cyc_date = line[128:132].strip()

                    proc_raw.append({
                        "area": area,
                        "arpt": arpt,
                        "ptype": ptype,
                        "pid": pid,
                        "rtype": rtype,
                        "trans": trans,
                        "seq": seq,
                        "fix_id": fix_id,
                        "fix_reg": fix_reg,
                        "fix_sec": fix_sec_norm,
                        "wp_desc": wp_desc,
                        "is_flyover": 1 if (len(wp_desc) >= 2 and wp_desc[1] in ("Y", "B")) else 0,
                        "is_end_of_route": 1 if (len(wp_desc) >= 2 and wp_desc[1] in ("E", "B")) else 0,
                        "fix_role": _parse_fix_role(wp_desc),
                        "arinc_wp_desc_role": _parse_arinc_wp_desc_role(wp_desc),
                        "path_term": path_term,
                        "turn_dir": turn_dir,
                        "turn_dir_valid": turn_dir_valid,
                        "rnp_nm": rnp_nm,
                        "rec_nav": rec_nav,
                        "rec_nav_reg": rec_nav_reg,
                        "rec_nav_sec": rec_nav_sec,
                        "arc_radius_nm": arc_radius_nm,
                        "theta_deg": theta_deg,
                        "rho_nm": rho_nm,
                        "course_deg": course_deg,
                        "course_is_true": 1 if course_is_true else 0,
                        "route_dist_nm": route_dist_nm,
                        "hold_time_min": hold_time_min,
                        "alt_desc": alt_desc,
                        "alt1_ft": alt1_ft,
                        "alt1_ref": alt1_ref,
                        "alt2_ft": alt2_ft,
                        "alt2_ref": alt2_ref,
                        "trans_alt_ft": trans_alt_ft,
                        "speed_kt": speed_kt,
                        "speed_desc": speed_desc,
                        "vpa_deg": vpa_deg,
                        "ctr_fix": ctr_fix,
                        "ctr_reg": ctr_reg,
                        "ctr_sec": ctr_sec,
                        "route_qual1": route_qual1,
                        "route_qual2": route_qual2,
                        "cifp_rec_no": cifp_rec_no,
                        "cifp_cyc_date": cifp_cyc_date,
                    })

                # 7. WAAS SBAS Path Point / FAS Data Blocks (PP: cont '1' + cont '2' WAAS channel)
                elif sec == "P" and sub2 == "P":
                    arpt = line[6:10].strip()
                    app_id = line[13:19].strip()
                    rwy_id = line[19:24].strip()
                    cont = line[26:27]
                    pkey = (arpt, app_id, rwy_id)
                    if cont in ("0", "1"):
                        op_type = _parse_int(line[28:30])
                        ltp_lat = parse_arinc_lat_hr(line[37:48])
                        ltp_lon = parse_arinc_lon_hr(line[48:60])
                        eh_raw = _parse_int(line[60:66])
                        eh_m = eh_raw / 10.0 if eh_raw is not None else None
                        gpa_raw = _parse_int(line[66:70])
                        gpa_deg = gpa_raw / 100.0 if gpa_raw is not None else None
                        tch_raw = _parse_int(line[102:108])
                        tch_unit = line[108:109].strip().upper()
                        if tch_raw is not None:
                            tch_val = tch_raw / 10.0
                            tch_ft = round(tch_val / 0.3048, 2) if tch_unit == "M" else round(tch_val, 2)
                        else:
                            tch_ft = None
                        crc_hex = line[115:123].strip()
                        fas_by_key[pkey] = {
                            "area": area,
                            "arpt": arpt,
                            "app_id": app_id,
                            "rwy_id": rwy_id,
                            "op_type": op_type,
                            "ltp_lat": ltp_lat,
                            "ltp_lon": ltp_lon,
                            "eh_m": eh_m,
                            "gpa_deg": gpa_deg,
                            "tch_ft": tch_ft,
                            "crc_hex": crc_hex,
                        }
                    elif cont == "2":
                        wch = _parse_int(line[56:61])
                        if wch is not None:
                            fas_waas_ch[pkey] = wch

                # 8. Airspace: Restrictive/SUA (UR) and optionally Controlled (UC)
                elif sec == "U" and (sub == "R" or (include_cifp_controlled_airspace and sub == "C")):
                    if line[24:25] not in ("0", "1"):
                        continue
                    icao_reg = line[6:8].strip()
                    if sub == "R":
                        acls = line[8:9].strip() or "SUA"
                        desig = line[9:19].strip()
                        mult = line[19:20].strip()
                        kind = "SUA"
                    else:
                        acls = line[8:9].strip() or "E"
                        desig = line[9:14].strip()
                        mult = line[19:20].strip()
                        kind = "CONTROLLED"
                    seq = _parse_int(line[20:24]) or 0
                    bvia = line[30:32].strip()
                    lat = parse_arinc_lat(line[32:41])
                    lon = parse_arinc_lon(line[41:51])
                    arc_lat = parse_arinc_lat(line[51:60])
                    arc_lon = parse_arinc_lon(line[60:70])
                    arc_dist_raw = _parse_int(line[70:74])
                    arc_dist_nm = (arc_dist_raw / 10.0) if (arc_dist_raw is not None and arc_dist_raw > 0) else None
                    low_ft, low_ref = parse_arinc_alt(line[81:86])
                    up_ft, up_ref = parse_arinc_alt(line[87:92])
                    name = line[93:123].strip()
                    key = (kind, area, icao_reg, acls, desig, mult)
                    asp_groups[key].append({
                        "seq": seq,
                        "bvia": bvia,
                        "lat": lat,
                        "lon": lon,
                        "arc_lat": arc_lat,
                        "arc_lon": arc_lon,
                        "arc_dist_nm": arc_dist_nm,
                        "low_ft": low_ft,
                        "low_ref": low_ref,
                        "up_ft": up_ft,
                        "up_ref": up_ref,
                        "name": name,
                    })

    # Helper: strict section-qualified coordinate resolver (never fabricates coordinates!)
    def _resolve_point(arpt: str, sec2: str, region: str, ident: str) -> tuple[float, float] | None:
        if not ident:
            return None
        if sec2:
            # Prefer exact section + airport + region + ident, then section + global + region + ident
            pt = (
                fix_by_sec.get((sec2, arpt, region, ident))
                or fix_by_sec.get((sec2, "", region, ident))
            )
            if pt is not None:
                return pt
            # For section-qualified references (e.g. 'EA' WEAKS deleted in 2613 or 'DB' CMY decommissioned),
            # do NOT fall back across unrelated sections! Only allow airport-local PC/HC or PN/DB alias if empty.
            return None
        # Only when section code is genuinely blank in CIFP (e.g. legacy synthetic or PGSN Q07-Z SN)
        return (
            fix_by_arpt_reg.get((arpt, region, ident))
            or fix_by_arpt_reg.get(("", region, ident))
            or fix_by_reg.get((region, ident))
        )

    def _resolve_navaid(
        arpt: str, sec2: str, region: str, ident: str
    ) -> tuple[tuple[float, float] | None, tuple[float, float] | None, str, float | None]:
        """Resolve recommended navaid -> (vor_or_loc_pt, dme_pt_if_present, resolved_sec2, dme_bias_nm)."""
        if not ident:
            return None, None, sec2, None
        if sec2:
            pt = fix_by_sec.get((sec2, arpt, region, ident)) or fix_by_sec.get((sec2, "", region, ident))
            dme = nav_dme_by_sec.get((sec2, arpt, region, ident)) or nav_dme_by_sec.get((sec2, "", region, ident))
            dme_bias = ctx.navaid_dme_bias.get((sec2, region, ident))
            # OFN-10: Pair DB NDB references to collocated (< 1 NM) D  DME-capable navaids (e.g. PASN SPY NDB/DME)
            if sec2 == "DB" and pt is not None and dme is None:
                cands = dme_capable_by_reg_ident.get((region, ident), [])
                best: tuple[float, float, float, float | None, float | None] | None = None
                for d_lat, d_lon, d_decl, d_bias, d_cls in cands:
                    if "D" not in d_cls and "T" not in d_cls and "I" not in d_cls and "N" not in d_cls:
                        continue
                    dist_m = geodesic_distance_m(pt[0], pt[1], d_lat, d_lon)
                    if dist_m < METERS_PER_NM and (best is None or dist_m < best[0]):
                        best = (dist_m, d_lat, d_lon, d_decl, d_bias)
                if best is not None:
                    _, d_lat, d_lon, d_decl, d_bias = best
                    dme = (d_lat, d_lon)
                    if d_bias is not None:
                        dme_bias = d_bias
                    if d_decl is not None:
                        ctx.paired_dme_station_decl[("DB", region, ident)] = d_decl
            return pt, dme, sec2, dme_bias
        # Blank rec_navaid_sec (e.g., FAA CIFP PGSN Q07-Z FA leg referencing Saipan NDB 'SN' 'PG'):
        # Resolve only if unambiguous within (region, ident) across navaid/localizer records!
        cands = nav_by_reg_fallback.get((region, ident), [])
        if len(cands) == 1:
            r_sec, r_pt, r_dme = cands[0]
            return r_pt, r_dme, r_sec, ctx.navaid_dme_bias.get((r_sec, region, ident))
        return None, None, sec2, None

    # Emit deduplicated NDB rows with explicit nav_scope (OFN-04)
    for ndb in ndb_physical.values():
        nav_rows.append((
            ndb["area"], "NDB", ndb["ident"], ndb["region"],
            ndb["freq"], ndb["nclass"], ndb["lat"], ndb["lon"], ndb["mag_var"],
            ndb["name"], source_id,
            None, None, None, None, None,
            ndb["nav_scope"],
        ))

    # Group procedure legs by (airport, proc_type, proc_id, route_type, transition_id)
    # and sort by seq_no to compute stateful `is_missed_approach` per ARINC 424-18 §5.17!
    grouped_legs: dict[tuple[str, str, str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for rec in proc_raw:
        gkey = (rec["arpt"], rec["ptype"], rec["pid"], rec["rtype"], rec["trans"])
        grouped_legs[gkey].append(rec)

    proc_rows: list[tuple] = []

    for gkey in sorted(grouped_legs.keys()):
        legs = sorted(grouped_legs[gkey], key=lambda r: (r["seq"], r["cifp_rec_no"] or 0))
        in_missed = False
        for rec in legs:
            wp_desc = rec["wp_desc"]
            # ARINC 424-18 §5.17:
            #   col 42 (wp_desc[2]) == 'M' -> First Leg of Missed Approach (this leg IS missed approach)
            #   col 43 (wp_desc[3]) == 'M' -> Missed Approach Point / MAPt (final leg of Final Approach;
            #                                 subsequent legs are missed approach!)
            if rec["ptype"] == "IAP" and len(wp_desc) >= 3 and wp_desc[2] == "M":
                in_missed = True
            is_ma = 1 if (rec["ptype"] == "IAP" and in_missed) else 0
            if rec["ptype"] == "IAP" and len(wp_desc) >= 4 and wp_desc[3] == "M":
                in_missed = True

            arpt = rec["arpt"]
            fix_id = rec["fix_id"]
            fix_reg = rec["fix_reg"]
            fix_sec = rec["fix_sec"]
            fix_pt = _resolve_point(arpt, fix_sec, fix_reg, fix_id)
            if fix_id and fix_pt is None:
                anomalies.append((
                    "WARNING",
                    "MISSING_PROCEDURE_FIX",
                    f"{arpt}:{rec['ptype']}:{rec['pid']}:{rec['trans']}:{rec['seq']}:{fix_id}",
                    source_id,
                    "",
                    f"Procedure leg references unresolved fix {fix_id!r} (sec={fix_sec!r}, reg={fix_reg!r}); coordinates left NULL.",
                    None,
                ))

            rec_nav = rec["rec_nav"]
            rec_nav_reg = rec["rec_nav_reg"]
            rec_nav_sec = rec["rec_nav_sec"]
            nav_pt, nav_dme_pt, resolved_nav_sec, nav_dme_bias = _resolve_navaid(
                arpt, rec_nav_sec, rec_nav_reg, rec_nav
            )
            if rec_nav and nav_pt is None:
                anomalies.append((
                    "WARNING",
                    "MISSING_PROCEDURE_NAVAID",
                    f"{arpt}:{rec['ptype']}:{rec['pid']}:{rec['trans']}:{rec['seq']}:{rec_nav}",
                    source_id,
                    "",
                    f"Procedure leg references unresolved navaid {rec_nav!r} (sec={rec_nav_sec!r}, reg={rec_nav_reg!r}).",
                    None,
                ))

            # OFN-22: Separate RF arc center_fix from non-RF MSA center fix (ARINC 424 cols 107-111)
            raw_ctr_fix = rec["ctr_fix"]
            raw_ctr_reg = rec["ctr_reg"]
            raw_ctr_sec = rec["ctr_sec"]
            if rec["path_term"] == "RF":
                ctr_fix, ctr_reg, ctr_sec = raw_ctr_fix, raw_ctr_reg, raw_ctr_sec
                ctr_pt = _resolve_point(arpt, ctr_sec, ctr_reg, ctr_fix)
                msa_ctr_fix, msa_ctr_reg, msa_ctr_sec = "", "", ""
                if ctr_fix and ctr_pt is None:
                    anomalies.append((
                        "WARNING",
                        "MISSING_RF_CENTER_FIX",
                        f"{arpt}:{rec['ptype']}:{rec['pid']}:{rec['trans']}:{rec['seq']}:{ctr_fix}",
                        source_id,
                        "",
                        f"RF leg references unresolved arc center fix {ctr_fix!r} (sec={ctr_sec!r}, reg={ctr_reg!r}).",
                        None,
                    ))
            else:
                ctr_fix, ctr_reg, ctr_sec, ctr_pt = "", "", "", None
                msa_ctr_fix, msa_ctr_reg, msa_ctr_sec = raw_ctr_fix, raw_ctr_reg, raw_ctr_sec

            lkey = (arpt, rec["ptype"], rec["pid"], rec["rtype"], rec["trans"], rec["seq"])
            los_flags = los_by_leg_key.get(lkey, "")

            proc_rows.append((
                rec["area"], arpt, rec["ptype"], rec["pid"], rec["rtype"], rec["trans"],
                rec["seq"], fix_id, fix_reg, rec["path_term"], rec["turn_dir"],
                rec["alt_desc"], rec["alt1_ft"], rec["alt2_ft"], rec["speed_kt"],
                is_ma,
                fix_pt[0] if fix_pt else None,
                fix_pt[1] if fix_pt else None,
                source_id,
                # Schema v2 additive fields
                fix_sec, wp_desc, rec["is_flyover"], rec["is_end_of_route"], rec["fix_role"],
                rec["turn_dir_valid"], rec["rnp_nm"],
                rec_nav, rec_nav_reg, resolved_nav_sec,
                rec["arc_radius_nm"], rec["theta_deg"], rec["rho_nm"],
                rec["course_deg"], rec["course_is_true"],
                rec["route_dist_nm"], rec["hold_time_min"],
                rec["alt1_ref"], rec["alt2_ref"], rec["trans_alt_ft"],
                rec["speed_desc"], rec["vpa_deg"],
                ctr_fix, ctr_reg, ctr_sec,
                ctr_pt[0] if ctr_pt else None,
                ctr_pt[1] if ctr_pt else None,
                nav_pt[0] if nav_pt else None,
                nav_pt[1] if nav_pt else None,
                nav_dme_pt[0] if nav_dme_pt else None,
                nav_dme_pt[1] if nav_dme_pt else None,
                rec["route_qual1"], rec["route_qual2"], los_flags,
                rec["cifp_rec_no"], rec["cifp_cyc_date"],
                # Schema v2.1 strictly trailing additive fields
                rec["arinc_wp_desc_role"],
                msa_ctr_fix, msa_ctr_reg, msa_ctr_sec,
                nav_dme_bias,
            ))

    # Build airspace volume polygons from grouped CIFP UR/UC segments
    asp_rows: list[tuple] = []
    for key in sorted(asp_groups.keys()):
        kind, area, icao_reg, acls, desig, mult = key
        segs = sorted(asp_groups[key], key=lambda s: s["seq"])
        first = segs[0]
        name = next((s["name"] for s in segs if s["name"]), desig)
        vol_id = f"CIFP:{kind}:{icao_reg}:{acls}:{desig}:{mult or '0'}"
        ring, why = _airspace_ring(segs)
        if not ring:
            anomalies.append((
                "WARNING", "AIRSPACE_BOUNDARY_INCOMPLETE", vol_id, source_id, "",
                f"Airspace {name!r} left out: {why}.", None,
            ))
            continue
        lons = [p[0] for p in ring]
        lats = [p[1] for p in ring]
        geom_json = json.dumps({"type": "Polygon", "coordinates": [ring]}, separators=(",", ":"))
        asp_rows.append((
            vol_id, acls, kind, name, icao_reg,
            first["low_ft"], first["low_ref"], first["up_ft"], first["up_ref"],
            min(lats), max(lats), min(lons), max(lons),
            geom_json, source_id, DataQuality.EXACT.value,
        ))

    # Assemble merged PP cont '1' + cont '2' WAAS FAS rows
    fas_rows: list[tuple] = []
    for pkey in sorted(fas_by_key.keys()):
        d = fas_by_key[pkey]
        fas_rows.append((
            d["area"], d["arpt"], d["app_id"], d["rwy_id"],
            fas_waas_ch.get(pkey), d["op_type"],
            d["ltp_lat"], d["ltp_lon"], d["eh_m"],
            d["gpa_deg"], d["tch_ft"], d["crc_hex"], source_id,
        ))

    # Deduplicate cross-area_code airway boundary duplicates deterministically (OFN-22)
    awy_rows.sort(key=lambda x: (x[1], x[2], x[3], 0 if x[0] == "USA" else 1, x[0]))
    dedup_awy_rows: list[tuple] = []
    seen_awy_keys: set[tuple[str, int, str]] = set()
    for row in awy_rows:
        akey = (row[1], row[2], row[3])
        if akey not in seen_awy_keys:
            seen_awy_keys.add(akey)
            dedup_awy_rows.append(row)
    awy_rows = dedup_awy_rows

    # Deterministic sorting & bulk inserts
    nav_rows.sort(key=lambda x: (x[1], x[3], x[2], x[6], x[7]))
    loc_rows.sort(key=lambda x: (x[1], x[6], x[3], x[7], x[8]))
    gbas_rows.sort(key=lambda x: (x[1], x[6], x[3], x[9], x[10]))
    wp_rows.sort(key=lambda x: (x[1], x[2], x[4], x[3], x[6], x[7]))
    proc_rows.sort(key=lambda x: (x[1], x[2], x[3], x[4], x[5], x[6], x[53] or 0))
    fas_rows.sort(key=lambda x: (x[1], x[2], x[3], x[4] or 0))
    asp_rows.sort(key=lambda x: x[0])
    anomalies.sort(key=lambda x: (x[1], x[2]))

    conn.executemany(
        """INSERT INTO navaids (
            area_code, nav_kind, ident, icao_region, freq_khz_or_10khz,
            nav_class, lat_deg, lon_deg, mag_var_deg, name, source_id,
            dme_lat_deg, dme_lon_deg, dme_elev_ft, station_decl_deg, dme_bias_nm,
            nav_scope
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        nav_rows,
    )
    if loc_rows:
        conn.executemany(
            """INSERT INTO localizers (
                area_code, airport_id, icao_region, loc_ident, category, freq_10khz,
                runway_id, loc_lat_deg, loc_lon_deg, loc_bearing_deg, loc_bearing_is_true,
                gs_lat_deg, gs_lon_deg, loc_width_deg, gs_angle_deg,
                station_decl_deg, gs_elev_ft, tch_ft, source_id
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            loc_rows,
        )
    if gbas_rows:
        conn.executemany(
            """INSERT INTO gbas_paths (
                area_code, airport_id, icao_region, gls_ref_path_ident, category,
                gls_channel, runway_id, approach_bearing_deg, approach_bearing_is_true,
                station_lat_deg, station_lon_deg, station_ident, glidepath_angle_deg,
                mag_var_deg, station_elev_ft, service_volume_radius_nm, source_id
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            gbas_rows,
        )
    conn.executemany(
        """INSERT INTO waypoints (
            area_code, wp_scope, airport_id, ident, icao_region,
            wp_type, lat_deg, lon_deg, name, source_id
        ) VALUES (?,?,?,?,?,?,?,?,?,?)""",
        wp_rows,
    )
    conn.executemany(
        """INSERT INTO airways (
            area_code, route_id, seq_no, fix_ident, fix_region,
            fix_sec, route_type, min_alt, max_alt, source_id
        ) VALUES (?,?,?,?,?,?,?,?,?,?)""",
        awy_rows,
    )
    conn.executemany(
        """INSERT INTO procedure_legs (
            area_code, airport_id, proc_type, proc_id, route_type, transition_id,
            seq_no, fix_ident, fix_region, path_term, turn_dir,
            alt_desc, alt1_ft, alt2_ft, speed_kt, is_missed_approach,
            fix_lat_deg, fix_lon_deg, source_id,
            fix_sec, wp_desc, is_flyover, is_end_of_route, fix_role,
            turn_dir_valid, rnp_nm,
            rec_navaid, rec_navaid_region, rec_navaid_sec,
            arc_radius_nm, theta_deg, rho_nm,
            course_deg, course_is_true,
            route_dist_nm, hold_time_min,
            alt1_ref, alt2_ref, trans_alt_ft,
            speed_desc, vpa_deg,
            center_fix, center_fix_region, center_fix_sec,
            center_fix_lat_deg, center_fix_lon_deg,
            rec_navaid_lat_deg, rec_navaid_lon_deg,
            rec_navaid_dme_lat_deg, rec_navaid_dme_lon_deg,
            route_qual1, route_qual2, los_flags,
            cifp_record_no, cifp_cycle_date,
            arinc_wp_desc_role, msa_center_fix, msa_center_fix_region,
            msa_center_fix_sec, rec_navaid_dme_bias_nm
        ) VALUES (
            ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,
            ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,
            ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,
            ?,?,?,?,?
        )""",
        proc_rows,
    )
    conn.executemany(
        """INSERT INTO fas_blocks (
            area_code, airport_id, approach_id, runway_id, waas_channel,
            operation_type, ltp_lat_deg, ltp_lon_deg, ltp_ellipsoidal_height_m,
            glidepath_angle_deg, tch_ft, fas_crc32, source_id
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        fas_rows,
    )
    if asp_rows:
        conn.executemany(
            """INSERT INTO airspace_volumes (
                vol_id, airspace_class, airspace_kind, name, icao_region,
                lower_ft, lower_ref, upper_ft, upper_ref,
                min_lat, max_lat, min_lon, max_lon, polygon_geojson, source_id, quality
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            asp_rows,
        )
    if anomalies:
        conn.executemany(
            """INSERT INTO data_anomalies (
                severity, category, entity_key, source_a, source_b, description, metric_value
            ) VALUES (?,?,?,?,?,?,?)""",
            anomalies,
        )
    conn.commit()

    return (
        {
            "navaids": len(nav_rows),
            "localizers": len(loc_rows),
            "gbas_paths": len(gbas_rows),
            "waypoints": len(wp_rows),
            "airways": len(awy_rows),
            "procedure_legs": len(proc_rows),
            "fas_blocks": len(fas_rows),
            "cifp_airspace_volumes": len(asp_rows),
        },
        cifp_rwy_thr,
    )
