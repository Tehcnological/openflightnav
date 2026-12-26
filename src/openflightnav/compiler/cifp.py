"""FAA CIFP (ARINC 424-18) ingester (17 U.S.C. § 105 public domain).

Parses:
  - D  / DB : VHF & NDB Navaids
  - EA / PC : Enroute & Terminal Waypoints
  - ER      : Enroute Airways
  - PD/PE/PF: SID, STAR, and IAP Procedure Legs (resolving fix coordinates & missed-approach flag)
  - PP      : WAAS SBAS Final Approach Segment (FAS) Path Point blocks
  - UC / UR : Controlled & Restrictive/Special-Use Airspace polygons
  - PG      : Runway thresholds (returned for NASR-vs-CIFP cross-validation!)
"""

from __future__ import annotations

import json
import sqlite3
import zipfile
from collections import defaultdict
from pathlib import Path

from openflightnav.geo import destination_point
from openflightnav.types import DataQuality


def parse_arinc_lat(s: str) -> float | None:
    s = s.strip()
    if len(s) < 9 or s[0] not in ("N", "S"):
        return None
    try:
        deg = int(s[1:3])
        mn = int(s[3:5])
        sec = int(s[5:7]) + int(s[7:9]) / 100.0
        val = deg + mn / 60.0 + sec / 3600.0
        return -val if s[0] == "S" else val
    except ValueError:
        return None


def parse_arinc_lon(s: str) -> float | None:
    s = s.strip()
    if len(s) < 10 or s[0] not in ("E", "W"):
        return None
    try:
        deg = int(s[1:4])
        mn = int(s[4:6])
        sec = int(s[6:8]) + int(s[8:10]) / 100.0
        val = deg + mn / 60.0 + sec / 3600.0
        return -val if s[0] == "W" else val
    except ValueError:
        return None


def parse_arinc_lat_hr(s: str) -> float | None:
    """Parse 11-char ARINC 424 high-res latitude (0.0001 arcsec, e.g. 'N3950274020')."""
    t = s.strip()
    if len(t) == 9:
        return parse_arinc_lat(t)
    if len(t) < 11 or t[0] not in ("N", "S"):
        return None
    try:
        deg = int(t[1:3])
        mn = int(t[3:5])
        sec = int(t[5:7]) + int(t[7:11]) / 10000.0
        val = deg + mn / 60.0 + sec / 3600.0
        return -val if t[0] == "S" else val
    except ValueError:
        return None


def parse_arinc_lon_hr(s: str) -> float | None:
    """Parse 12-char ARINC 424 high-res longitude (0.0001 arcsec, e.g. 'W10443359630')."""
    t = s.strip()
    if len(t) == 10:
        return parse_arinc_lon(t)
    if len(t) < 12 or t[0] not in ("E", "W"):
        return None
    try:
        deg = int(t[1:4])
        mn = int(t[4:6])
        sec = int(t[6:8]) + int(t[8:12]) / 10000.0
        val = deg + mn / 60.0 + sec / 3600.0
        return -val if t[0] == "W" else val
    except ValueError:
        return None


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
    try:
        val = int(s[1:5]) / 10.0
        return -val if s[0] == "W" else val
    except ValueError:
        return None


def _parse_proc_alt_ft(raw: str) -> int | None:
    ft, _ = parse_arinc_alt(raw)
    return int(round(ft)) if ft is not None else None


def _parse_int(raw: str) -> int | None:
    s = raw.strip()
    if not s or not s.lstrip("+-").isdigit():
        return None
    return int(s)


def _circle_ring(lat: float, lon: float, radius_nm: float, steps: int = 36) -> list[list[float]]:
    dist_m = max(100.0, radius_nm * 1852.0)
    pts = []
    for k in range(steps):
        brg = (360.0 * k) / steps
        plat, plon = destination_point(lat, lon, brg, dist_m)
        pts.append([round(plon, 6), round(plat, 6)])
    pts.append(pts[0])
    return pts


def ingest_cifp_zip(
    conn: sqlite3.Connection,
    cifp_zip_path: str | Path,
    source_id: str,
    include_cifp_controlled_airspace: bool = False,
) -> tuple[dict[str, int], dict[tuple[str, str], tuple[float, float]]]:
    """Ingest FAA CIFP ARINC 424-18 archive into Schema v1 tables.

    Returns (counts_dict, cifp_runway_thresholds_by_(icao, rwy_end_id)) for cross-validation.
    """
    nav_rows: list[tuple] = []
    wp_rows: list[tuple] = []
    awy_rows: list[tuple] = []
    proc_raw: list[tuple] = []
    fas_by_key: dict[tuple[str, str, str], dict] = {}
    fas_waas_ch: dict[tuple[str, str, str], int] = {}
    cifp_rwy_thr: dict[tuple[str, str], tuple[float, float]] = {}

    # Lookup tables for resolving procedure leg fix coordinates
    fix_coords: dict[tuple[str, str, str], tuple[float, float]] = {}
    fix_coords_fallback: dict[tuple[str, str], tuple[float, float]] = {}

    # Airspace segment accumulator keyed by volume identity
    asp_groups: dict[tuple, list[dict]] = defaultdict(list)

    with zipfile.ZipFile(cifp_zip_path) as zf:
        cifp_names = [n for n in zf.namelist() if "FAACIFP" in n.upper()]
        if not cifp_names:
            raise ValueError(f"No FAACIFP18 file found in {cifp_zip_path}")
        with zf.open(cifp_names[0]) as f:
            for raw_line in f:
                if not raw_line.startswith(b"S") or len(raw_line) < 95:
                    continue
                line = raw_line.decode("ascii", errors="ignore")
                area = line[1:4].strip()
                sec = line[4:5]
                sub = line[5:6]
                sub2 = line[12:13]

                # 1. VHF Navaids (D ) & NDBs (DB)
                if sec == "D" and sub in (" ", "B"):
                    if line[21:22] not in ("0", "1"):
                        continue
                    ident = line[13:17].strip()
                    region = line[19:21].strip()
                    freq = line[22:27].strip()
                    nclass = line[27:32].strip()
                    lat = parse_arinc_lat(line[32:41])
                    lon = parse_arinc_lon(line[41:51])
                    if lat is None and sub == " ":
                        lat = parse_arinc_lat(line[55:64])
                        lon = parse_arinc_lon(line[64:74])
                    if lat is None or lon is None:
                        continue
                    mag_var = parse_arinc_mag_var(line[74:79])
                    name = line[93:123].strip()
                    nav_rows.append((
                        area, "VHF" if sub == " " else "NDB", ident, region,
                        freq, nclass, lat, lon, mag_var, name, source_id,
                    ))
                    fix_coords[("", region, ident)] = (lat, lon)
                    fix_coords_fallback[(region, ident)] = (lat, lon)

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
                    fix_coords[("", region, ident)] = (lat, lon)
                    fix_coords_fallback[(region, ident)] = (lat, lon)

                # 3. Terminal Waypoints (PC)
                elif sec == "P" and sub2 == "C":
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
                    fix_coords[(arpt, region, ident)] = (lat, lon)
                    fix_coords_fallback[(region, ident)] = (lat, lon)

                # 4. Runways (PG) -> for NASR vs CIFP cross-validation & runway fix resolution
                elif sec == "P" and sub2 == "G":
                    if line[21:22] not in ("0", "1"):
                        continue
                    arpt = line[6:10].strip()
                    rwy_end = line[13:18].strip()  # e.g., RW07L
                    lat = parse_arinc_lat(line[32:41])
                    lon = parse_arinc_lon(line[41:51])
                    if lat is not None and lon is not None:
                        end_clean = rwy_end[2:] if rwy_end.startswith("RW") else rwy_end
                        cifp_rwy_thr[(arpt, end_clean)] = (lat, lon)
                        fix_coords[(arpt, line[10:12].strip(), rwy_end)] = (lat, lon)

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
                    awy_rows.append((
                        area, route_id, seq, fix_id, fix_reg, fix_sec,
                        rtype, min_alt, max_alt, source_id,
                    ))

                # 6. Procedures: SID (PD), STAR (PE), IAP (PF)
                elif sec == "P" and sub2 in ("D", "E", "F"):
                    if line[38:39] not in ("0", "1"):
                        continue
                    arpt = line[6:10].strip()
                    ptype = {"D": "SID", "E": "STAR", "F": "IAP"}[sub2]
                    pid = line[13:19].strip()
                    rtype = line[19:20].strip()
                    trans = line[20:25].strip()
                    seq = _parse_int(line[26:29]) or 0
                    fix_id = line[29:34].strip()
                    fix_reg = line[34:36].strip()
                    wp_desc = line[39:43]
                    turn_dir = line[43:44].strip()
                    path_term = line[47:49].strip()
                    alt_desc = line[82:83].strip()
                    alt1 = _parse_proc_alt_ft(line[84:89])
                    alt2 = _parse_proc_alt_ft(line[89:94])
                    speed = _parse_int(line[99:102])
                    # ARINC 424 col 42 (0-idx 41) == 'M' or col 40 == 'M' denotes missed approach / MAPt
                    is_ma = 1 if ("M" in wp_desc[2:4]) else 0
                    proc_raw.append((
                        area, arpt, ptype, pid, rtype, trans, seq,
                        fix_id, fix_reg, path_term, turn_dir,
                        alt_desc, alt1, alt2, speed, is_ma,
                    ))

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
                    arc_dist_nm = arc_dist_raw / 10.0 if arc_dist_raw else None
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

    # Resolve procedure leg fix coordinates
    proc_rows: list[tuple] = []
    for rec in proc_raw:
        (
            area, arpt, ptype, pid, rtype, trans, seq,
            fix_id, fix_reg, path_term, turn_dir,
            alt_desc, alt1, alt2, speed, is_ma,
        ) = rec
        pt = (
            fix_coords.get((arpt, fix_reg, fix_id))
            or fix_coords.get(("", fix_reg, fix_id))
            or fix_coords_fallback.get((fix_reg, fix_id))
        )
        flat, flon = pt if pt else (None, None)
        proc_rows.append((
            area, arpt, ptype, pid, rtype, trans, seq,
            fix_id, fix_reg, path_term, turn_dir,
            alt_desc, alt1, alt2, speed, is_ma, flat, flon, source_id,
        ))

    # Build airspace volume polygons from grouped CIFP UR/UC segments
    asp_rows: list[tuple] = []
    for key in sorted(asp_groups.keys()):
        kind, area, icao_reg, acls, desig, mult = key
        segs = sorted(asp_groups[key], key=lambda s: s["seq"])
        first = segs[0]
        name = next((s["name"] for s in segs if s["name"]), desig)
        ring: list[list[float]] = []
        if len(segs) == 1 and first["bvia"].startswith("C") and first["arc_lat"] is not None and first["arc_lon"] is not None:
            ring = _circle_ring(first["arc_lat"], first["arc_lon"], first["arc_dist_nm"] or 1.0)
        else:
            for s in segs:
                if s["lat"] is not None and s["lon"] is not None:
                    ring.append([round(s["lon"], 6), round(s["lat"], 6)])
            if len(ring) >= 3 and ring[0] != ring[-1]:
                ring.append(ring[0])
        if len(ring) < 4:
            continue
        lons = [p[0] for p in ring]
        lats = [p[1] for p in ring]
        vol_id = f"CIFP:{kind}:{icao_reg}:{acls}:{desig}:{mult or '0'}"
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

    # Deterministic sorting & bulk inserts
    nav_rows.sort(key=lambda x: (x[1], x[3], x[2], x[6], x[7]))
    wp_rows.sort(key=lambda x: (x[1], x[2], x[4], x[3], x[6], x[7]))
    awy_rows.sort(key=lambda x: (x[1], x[2], x[3]))
    proc_rows.sort(key=lambda x: (x[1], x[2], x[3], x[5], x[6]))
    fas_rows.sort(key=lambda x: (x[1], x[2], x[3], x[4] or 0))
    asp_rows.sort(key=lambda x: x[0])

    conn.executemany(
        """INSERT INTO navaids (
            area_code, nav_kind, ident, icao_region, freq_khz_or_10khz,
            nav_class, lat_deg, lon_deg, mag_var_deg, name, source_id
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        nav_rows,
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
            fix_lat_deg, fix_lon_deg, source_id
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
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
    conn.commit()

    return (
        {
            "navaids": len(nav_rows),
            "waypoints": len(wp_rows),
            "airways": len(awy_rows),
            "procedure_legs": len(proc_rows),
            "fas_blocks": len(fas_rows),
            "cifp_airspace_volumes": len(asp_rows),
        },
        cifp_rwy_thr,
    )
