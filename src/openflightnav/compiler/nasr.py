"""FAA NASR 28-Day Subscription CSV ingester (17 U.S.C. § 105 public domain).

Ingests APT_BASE, APT_RWY, APT_RWY_END (including runway surface polygons,
pattern chirality, parallel-runway grouping, and intersecting runway detection),
FRQ, AWOS, ATC_ATIS, and APT_RMK.
"""

from __future__ import annotations

import csv
import io
import json
import math
import sqlite3
import zipfile
from collections import defaultdict
from pathlib import Path

from openflightnav.geo import build_runway_polygon, haversine_m, initial_bearing_deg
from openflightnav.types import DataQuality


def _sfloat(val: str | None) -> float | None:
    if not val:
        return None
    s = val.strip()
    if not s:
        return None
    try:
        v = float(s)
        return v if math.isfinite(v) else None
    except ValueError:
        return None


def _sint(val: str | None) -> int | None:
    if not val:
        return None
    s = val.strip()
    if not s:
        return None
    try:
        v = float(s)
        return int(v) if math.isfinite(v) else None
    except ValueError:
        return None


def _parse_mag_var(mag_varn: str | None, mag_hemis: str | None) -> float | None:
    v = _sfloat(mag_varn)
    if v is None:
        return None
    h = (mag_hemis or "").strip().upper()
    return -abs(v) if h == "W" else abs(v)


def _segments_intersect(
    a1: tuple[float, float],
    a2: tuple[float, float],
    b1: tuple[float, float],
    b2: tuple[float, float],
) -> bool:
    """2D planar segment intersection check on small-area (lon, lat) runway centerlines."""
    def ccw(p: tuple[float, float], q: tuple[float, float], r: tuple[float, float]) -> float:
        return (r[1] - p[1]) * (q[0] - p[0]) - (q[1] - p[1]) * (r[0] - p[0])

    d1 = ccw(a1, a2, b1)
    d2 = ccw(a1, a2, b2)
    d3 = ccw(b1, b2, a1)
    d4 = ccw(b1, b2, a2)
    return ((d1 > 0 and d2 < 0) or (d1 < 0 and d2 > 0)) and (
        (d3 > 0 and d4 < 0) or (d3 < 0 and d4 > 0)
    )


def ingest_nasr_zip(
    conn: sqlite3.Connection,
    nasr_zip_path: str | Path,
    source_id: str,
) -> dict[str, int]:
    """Ingest FAA NASR 28-day CSV ZIP into Schema v1 tables deterministically."""
    counts: dict[str, int] = {}
    arpt_to_site: dict[str, str] = {}
    site_to_icao: dict[str, str] = {}
    anomalies: list[tuple] = []

    with zipfile.ZipFile(nasr_zip_path) as zf:
        names = set(zf.namelist())

        # 1. APT_BASE.csv
        apt_rows: list[tuple] = []
        ctaf_unicom_rows: list[tuple] = []
        with zf.open("APT_BASE.csv") as f:
            reader = csv.DictReader(io.TextIOWrapper(f, encoding="utf-8", errors="replace"))
            for r in reader:
                site_no = f"{r['SITE_NO'].strip()}*{(r.get('SITE_TYPE_CODE') or '').strip()}"
                arpt_id = r["ARPT_ID"].strip()
                icao_id = (r.get("ICAO_ID") or "").strip()
                ident = icao_id or arpt_id
                arpt_to_site[arpt_id] = site_no
                site_to_icao[site_no] = ident

                lat = _sfloat(r.get("LAT_DECIMAL"))
                lon = _sfloat(r.get("LONG_DECIMAL"))
                if lat is None or lon is None:
                    anomalies.append((
                        "WARNING", "MISSING_COORDINATE", ident, source_id, "",
                        "APT_BASE missing or non-finite LAT_DECIMAL/LONG_DECIMAL; record skipped.", None,
                    ))
                    continue
                if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
                    anomalies.append((
                        "WARNING", "INVALID_COORDINATE", ident, source_id, "",
                        f"APT_BASE out-of-range coordinate ({lat}, {lon}); record skipped.", None,
                    ))
                    continue

                elev = _sfloat(r.get("ELEV"))
                mag_var = _parse_mag_var(r.get("MAG_VARN"), r.get("MAG_HEMIS"))
                tpa = _sint(r.get("TPA"))
                twr_type = (r.get("TWR_TYPE_CODE") or "").strip()
                is_towered = 1 if (twr_type and twr_type.upper() not in ("NON-ATCT", "NONE")) else 0
                ctaf_raw = (r.get("CTAF_FREQ") or "").strip()
                unicom_raw = (r.get("UNICOM_FREQ") or "").strip()
                ctaf_mhz = _sfloat(ctaf_raw)
                unicom_mhz = _sfloat(unicom_raw)

                apt_rows.append((
                    site_no, arpt_id, icao_id, ident,
                    (r.get("SITE_TYPE_CODE") or "").strip(),
                    (r.get("ARPT_NAME") or "").strip(),
                    (r.get("CITY") or "").strip(),
                    (r.get("STATE_CODE") or "").strip(),
                    (r.get("COUNTRY_CODE") or "").strip(),
                    (r.get("OWNERSHIP_TYPE_CODE") or "").strip(),
                    (r.get("FACILITY_USE_CODE") or "").strip(),
                    lat, lon, elev, mag_var, tpa, is_towered, twr_type,
                    ctaf_mhz, unicom_mhz,
                    (r.get("FSS_NAME") or "").strip(),
                    (r.get("CHART_NAME") or "").strip(),
                    (r.get("FUEL_TYPES") or "").strip(),
                    (r.get("BCN_LENS_COLOR") or "").strip(),
                    (r.get("ARPT_STATUS") or "").strip(),
                    source_id, DataQuality.EXACT.value,
                ))
                if ctaf_raw:
                    ctaf_unicom_rows.append((
                        site_no, arpt_id, "APT_BASE", ctaf_mhz, ctaf_raw,
                        "CTAF", "APT", "", "", source_id,
                    ))
                if unicom_raw:
                    ctaf_unicom_rows.append((
                        site_no, arpt_id, "APT_BASE", unicom_mhz, unicom_raw,
                        "UNICOM", "APT", "", "", source_id,
                    ))

        apt_rows.sort(key=lambda x: (x[0], x[3]))
        conn.executemany(
            """INSERT INTO airports (
                site_no, arpt_id, icao_id, ident, site_type, name, city, state_code,
                country_code, ownership, facility_use, lat_deg, lon_deg, elev_ft_msl,
                mag_var_deg, tpa_agl_ft, is_towered, twr_type, ctaf_mhz, unicom_mhz,
                fss_name, chart_name, fuel_types, bcn_color, status, source_id, quality
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            apt_rows,
        )
        counts["airports"] = len(apt_rows)

        # 2. APT_RWY.csv
        rwy_dims: dict[tuple[str, str], tuple[int | None, int | None]] = {}
        rwy_rows: list[tuple] = []
        with zf.open("APT_RWY.csv") as f:
            reader = csv.DictReader(io.TextIOWrapper(f, encoding="utf-8", errors="replace"))
            for r in reader:
                site_no = f"{r['SITE_NO'].strip()}*{(r.get('SITE_TYPE_CODE') or '').strip()}"
                arpt_id = r["ARPT_ID"].strip()
                rwy_id = (r.get("RWY_ID") or "").strip()
                rlen = _sint(r.get("RWY_LEN"))
                rwid = _sint(r.get("RWY_WIDTH"))
                rwy_dims[(site_no, rwy_id)] = (rlen, rwid)
                rwy_rows.append((
                    site_no, arpt_id, rwy_id, rlen, rwid,
                    (r.get("SURFACE_TYPE_CODE") or "").strip(),
                    (r.get("COND") or "").strip(),
                    (r.get("TREATMENT_CODE") or "").strip(),
                    (r.get("RWY_LGT_CODE") or "").strip(),
                    source_id,
                ))
        rwy_rows.sort(key=lambda x: (x[0], x[2]))
        conn.executemany(
            """INSERT INTO runways (
                site_no, arpt_id, rwy_id, length_ft, width_ft,
                surface_code, condition, treatment_code, lighting_code, source_id
            ) VALUES (?,?,?,?,?,?,?,?,?,?)""",
            rwy_rows,
        )
        counts["runways"] = len(rwy_rows)

        # 3. APT_RWY_END.csv -> exact threshold geometry, chirality, surface polygon,
        #    parallel runway group, and intersecting runways
        raw_ends_by_rwy: dict[tuple[str, str], list[dict]] = defaultdict(list)
        raw_ends_by_site: dict[str, list[dict]] = defaultdict(list)
        if "APT_RWY_END.csv" in names:
            with zf.open("APT_RWY_END.csv") as f:
                reader = csv.DictReader(io.TextIOWrapper(f, encoding="utf-8", errors="replace"))
                for r in reader:
                    site_no = f"{r['SITE_NO'].strip()}*{(r.get('SITE_TYPE_CODE') or '').strip()}"
                    arpt_id = r["ARPT_ID"].strip()
                    rwy_id = (r.get("RWY_ID") or "").strip()
                    rwy_end_id = (r.get("RWY_END_ID") or "").strip()
                    lat = _sfloat(r.get("LAT_DECIMAL"))
                    lon = _sfloat(r.get("LONG_DECIMAL"))
                    if (lat is not None and not (-90.0 <= lat <= 90.0)) or (lon is not None and not (-180.0 <= lon <= 180.0)):
                        anomalies.append((
                            "WARNING", "INVALID_COORDINATE", f"{arpt_id}:{rwy_end_id}", source_id, "",
                            f"APT_RWY_END out-of-range threshold coordinate ({lat}, {lon}); set to NULL.", None,
                        ))
                        lat, lon = None, None
                    dlat = _sfloat(r.get("LAT_DISPLACED_THR_DECIMAL") or r.get("DISPLACED_THR_LAT_DECIMAL"))
                    dlon = _sfloat(r.get("LONG_DISPLACED_THR_DECIMAL") or r.get("DISPLACED_THR_LONG_DECIMAL"))
                    if (dlat is not None and not (-90.0 <= dlat <= 90.0)) or (dlon is not None and not (-180.0 <= dlon <= 180.0)):
                        dlat, dlon = None, None
                    disp_ft = _sint(r.get("DISPLACED_THR_LEN"))
                    elev = _sfloat(r.get("RWY_END_ELEV"))
                    true_hdg = _sfloat(r.get("TRUE_ALIGNMENT"))
                    rh = (r.get("RIGHT_HAND_TRAFFIC_PAT_FLAG") or "").strip().upper() == "Y"
                    vgpa = _sfloat(r.get("VISUAL_GLIDE_PATH_ANGLE"))
                    ils_type = (r.get("ILS_TYPE") or "").strip()
                    rec = {
                        "site_no": site_no,
                        "arpt_id": arpt_id,
                        "icao_id": site_to_icao.get(site_no, arpt_id),
                        "rwy_id": rwy_id,
                        "rwy_end_id": rwy_end_id,
                        "lat": lat,
                        "lon": lon,
                        "dlat": dlat,
                        "dlon": dlon,
                        "disp_ft": disp_ft,
                        "elev": elev,
                        "true_hdg": true_hdg,
                        "rh": rh,
                        "vgpa": vgpa,
                        "ils_type": ils_type,
                    }
                    raw_ends_by_rwy[(site_no, rwy_id)].append(rec)
                    raw_ends_by_site[site_no].append(rec)

        # Compute reciprocal endpoints, derived headings if missing, runway centerlines,
        # parallel groups, and intersecting runways
        rwy_segments_by_site: dict[str, dict[str, tuple[tuple[float, float], tuple[float, float]]]] = defaultdict(dict)
        rwy_poly_cache: dict[tuple[str, str], str] = {}
        for (site_no, rwy_id), ends in raw_ends_by_rwy.items():
            rlen, rwid = rwy_dims.get((site_no, rwy_id), (None, None))
            ends_with_coords = [e for e in ends if e["lat"] is not None and e["lon"] is not None]
            if len(ends_with_coords) == 2:
                e0, e1 = ends_with_coords[0], ends_with_coords[1]
                rwy_segments_by_site[site_no][rwy_id] = (
                    (e0["lon"], e0["lat"]),
                    (e1["lon"], e1["lat"]),
                )
                if e0["true_hdg"] is None and haversine_m(e0["lat"], e0["lon"], e1["lat"], e1["lon"]) > 30.0:
                    e0["true_hdg"] = round(initial_bearing_deg(e0["lat"], e0["lon"], e1["lat"], e1["lon"]), 2)
                    e0["quality"] = DataQuality.DERIVED.value
                if e1["true_hdg"] is None and haversine_m(e1["lat"], e1["lon"], e0["lat"], e0["lon"]) > 30.0:
                    e1["true_hdg"] = round(initial_bearing_deg(e1["lat"], e1["lon"], e0["lat"], e0["lon"]), 2)
                    e1["quality"] = DataQuality.DERIVED.value
                poly = build_runway_polygon(
                    e0["lat"], e0["lon"], e1["lat"], e1["lon"], e0["true_hdg"], rlen, rwid
                )
                rwy_poly_cache[(site_no, rwy_id)] = (
                    json.dumps({"type": "Polygon", "coordinates": [poly]}, separators=(",", ":"))
                    if poly
                    else ""
                )
            elif len(ends_with_coords) == 1:
                e0 = ends_with_coords[0]
                poly = build_runway_polygon(
                    e0["lat"], e0["lon"], None, None, e0["true_hdg"], rlen, rwid
                )
                rwy_poly_cache[(site_no, rwy_id)] = (
                    json.dumps({"type": "Polygon", "coordinates": [poly]}, separators=(",", ":"))
                    if poly
                    else ""
                )

        # Intersecting runways per site
        intersects_by_rwy: dict[tuple[str, str], list[str]] = defaultdict(list)
        for site_no, segs in rwy_segments_by_site.items():
            rids = sorted(segs.keys())
            for i in range(len(rids)):
                for j in range(i + 1, len(rids)):
                    r1, r2 = rids[i], rids[j]
                    if _segments_intersect(segs[r1][0], segs[r1][1], segs[r2][0], segs[r2][1]):
                        intersects_by_rwy[(site_no, r1)].append(r2)
                        intersects_by_rwy[(site_no, r2)].append(r1)

        # Parallel runway group ID (runways sharing the same base digits e.g. 07L / 07R -> P07)
        rwy_end_rows: list[tuple] = []
        for site_no, ends in raw_ends_by_site.items():
            base_num_counts: dict[str, int] = defaultdict(int)
            for e in ends:
                digits = "".join(ch for ch in e["rwy_end_id"] if ch.isdigit())
                if digits:
                    base_num_counts[digits] += 1
            for e in ends:
                rlen, rwid = rwy_dims.get((site_no, e["rwy_id"]), (None, None))
                digits = "".join(ch for ch in e["rwy_end_id"] if ch.isdigit())
                pgroup = f"P{digits}" if (digits and base_num_counts[digits] >= 2) else ""
                inter = ",".join(sorted(intersects_by_rwy.get((site_no, e["rwy_id"]), [])))
                qual = e.get("quality", DataQuality.EXACT.value)
                if e["lat"] is None or e["lon"] is None:
                    qual = DataQuality.MISSING.value
                elif e["true_hdg"] is None:
                    qual = DataQuality.UNCERTAIN.value
                rwy_end_rows.append((
                    site_no, e["arpt_id"], e["icao_id"], e["rwy_id"], e["rwy_end_id"],
                    e["lat"], e["lon"], e["dlat"], e["dlon"], e["disp_ft"],
                    e["elev"], e["true_hdg"], rlen, rwid,
                    -1 if e["rh"] else 1, 1 if e["rh"] else 0,
                    e["vgpa"], e["ils_type"], pgroup, inter,
                    rwy_poly_cache.get((site_no, e["rwy_id"]), ""),
                    source_id, qual,
                ))

        rwy_end_rows.sort(key=lambda x: (x[0], x[3], x[4]))
        conn.executemany(
            """INSERT INTO runway_ends (
                site_no, arpt_id, icao_id, rwy_id, rwy_end_id,
                thr_lat_deg, thr_lon_deg, disp_thr_lat_deg, disp_thr_lon_deg, disp_thr_ft,
                thr_elev_ft_msl, true_hdg_deg, len_ft, width_ft,
                pattern_chirality, right_hand_traffic, vgpa_deg, ils_type,
                parallel_group_id, intersects_rwy_ids, surface_polygon_json, source_id, quality
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            rwy_end_rows,
        )
        counts["runway_ends"] = len(rwy_end_rows)

        # 4. Frequencies: APT_BASE CTAF/UNICOM + FRQ.csv + AWOS.csv + ATC_ATIS.csv
        freq_rows = list(ctaf_unicom_rows)
        if "FRQ.csv" in names:
            with zf.open("FRQ.csv") as f:
                reader = csv.DictReader(io.TextIOWrapper(f, encoding="utf-8", errors="replace"))
                for r in reader:
                    aid = (r.get("SERVICED_FACILITY") or "").strip()
                    fq_raw = (r.get("FREQ") or "").strip()
                    fq_num = _sfloat(fq_raw.split()[0]) if fq_raw else None
                    freq_rows.append((
                        arpt_to_site.get(aid, ""), aid, "FRQ", fq_num, fq_raw,
                        (r.get("FREQ_USE") or "").strip(),
                        (r.get("FACILITY_TYPE") or "").strip(),
                        (r.get("TOWER_OR_COMM_CALL") or "").strip(),
                        "", source_id,
                    ))
        if "AWOS.csv" in names:
            with zf.open("AWOS.csv") as f:
                reader = csv.DictReader(io.TextIOWrapper(f, encoding="utf-8", errors="replace"))
                for r in reader:
                    aid = (r.get("ASOS_AWOS_ID") or "").strip()
                    raw_s = (r.get("SITE_NO") or "").strip()
                    st_c = (r.get("SITE_TYPE_CODE") or "").strip()
                    sno = f"{raw_s}*{st_c}" if (raw_s and st_c) else arpt_to_site.get(aid, "")
                    phone = (r.get("PHONE_NO") or "").strip()
                    awos_type = (r.get("ASOS_AWOS_TYPE") or "").strip()
                    fq_raw = (r.get("FREQ") or "").strip()
                    freq_rows.append((
                        sno, aid, "AWOS", _sfloat(fq_raw), fq_raw,
                        awos_type, "WX", "", phone, source_id,
                    ))
        if "ATC_ATIS.csv" in names:
            with zf.open("ATC_ATIS.csv") as f:
                reader = csv.DictReader(io.TextIOWrapper(f, encoding="utf-8", errors="replace"))
                for r in reader:
                    aid = (r.get("FACILITY_ID") or "").strip()
                    phone = (r.get("ATIS_PHONE") or "").strip()
                    hrs = (r.get("ATIS_HRS") or "").strip()
                    if aid and (phone or hrs):
                        freq_rows.append((
                            arpt_to_site.get(aid, ""), aid, "ATC_ATIS", None, hrs,
                            "ATIS_INFO", "ATIS", "", phone, source_id,
                        ))
        freq_rows.sort(key=lambda x: (x[1], x[2], x[4], x[5], x[8]))
        conn.executemany(
            """INSERT INTO frequencies (
                site_no, arpt_id, source_table, freq_mhz, freq_raw,
                freq_use, facility_type, callsign, phone, source_id
            ) VALUES (?,?,?,?,?,?,?,?,?,?)""",
            freq_rows,
        )
        counts["frequencies"] = len(freq_rows)

        # 5. APT_RMK.csv
        rmk_rows: list[tuple] = []
        if "APT_RMK.csv" in names:
            with zf.open("APT_RMK.csv") as f:
                reader = csv.DictReader(io.TextIOWrapper(f, encoding="utf-8", errors="replace"))
                for r in reader:
                    rmk_rows.append((
                        f"{r['SITE_NO'].strip()}*{(r.get('SITE_TYPE_CODE') or '').strip()}",
                        r["ARPT_ID"].strip(),
                        (r.get("ELEMENT") or "").strip(),
                        (r.get("REMARK") or "").strip(),
                        source_id,
                    ))
        rmk_rows.sort(key=lambda x: (x[0], x[2], x[3]))
        conn.executemany(
            "INSERT INTO airport_remarks (site_no, arpt_id, element, remark, source_id) VALUES (?,?,?,?,?)",
            rmk_rows,
        )
        counts["airport_remarks"] = len(rmk_rows)

    if anomalies:
        conn.executemany(
            """INSERT INTO data_anomalies (
                severity, category, entity_key, source_a, source_b, description, metric_value
            ) VALUES (?,?,?,?,?,?,?)""",
            anomalies,
        )
    conn.commit()
    return counts
