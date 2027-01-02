"""Database-level procedure geometry assembly and persistence builder.

Links runway DER anchors, approach/enroute/runway transitions, common routes,
and missed approaches across all `procedure_legs` in a compiled OpenFlightNav
SQLite connection, writing deterministic `procedure_leg_geometries` rows.
"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime
from typing import Any

from openflightnav.compiler.cifp import CifpReferenceContext
from openflightnav.geo import METERS_PER_FT, geodesic_direct, geodesic_inverse, wrap_heading_deg
from openflightnav.magnetic import IGRFModel
from openflightnav.procedures.solvers import solve_transition_legs


def _normalize_rwy_transition(trans: str) -> str:
    """Normalize single-digit SID runway transitions ('RW7' -> 'RW07', 'RW7L' -> 'RW07L')."""
    s = trans.strip().upper()
    if not s.startswith("RW"):
        return s
    rest = s[2:]
    if len(rest) >= 1 and rest[0].isdigit() and (len(rest) == 1 or not rest[1].isdigit()):
        return f"RW0{rest}"
    return s


def _reciprocal_rwy_end(rwy_end: str) -> str | None:
    """Compute reciprocal runway identifier: '07L' -> '25R', '36' -> '18', '17C' -> '35C'."""
    s = rwy_end.strip().upper()
    if s.startswith("RW"):
        s = s[2:]
    if len(s) < 2 or not s[:2].isdigit():
        return None
    num = int(s[:2])
    if not (1 <= num <= 36):
        return None
    rec = ((num + 17) % 36) + 1
    suf = s[2:]
    flip = {"L": "R", "R": "L", "C": "C", "": ""}.get(suf)
    if flip is None:
        return None
    return f"{rec:02d}{flip}"


def _build_der_lookup(
    conn: sqlite3.Connection,
    ref_context: CifpReferenceContext,
    nasr_magvar: dict[str, float],
) -> dict[tuple[str, str], tuple[float, float]]:
    """Resolve Departure End of Runway (DER) anchors `(airport_id, 'RWxx') -> (lat, lon)`.

    CIFP thresholds are landing thresholds, so the opposite one is moved out by its own
    displacement to reach the pavement end. Without an opposite end, projects along runway
    true alignment by the published length less this end's displacement.
    """
    der_by_rwy: dict[tuple[str, str], tuple[float, float]] = {}

    # 1. From CIFP PG runways
    for (arpt, rwy_id), info in ref_context.pg_runways.items():
        clean = info["rwy_end_clean"]
        recip = _reciprocal_rwy_end(clean)
        if recip and (arpt, f"RW{recip}") in ref_context.pg_runways:
            opp = ref_context.pg_runways[(arpt, f"RW{recip}")]
            end = (opp["thr_lat_deg"], opp["thr_lon_deg"])
            if opp.get("displaced_ft"):
                _, _, az = geodesic_inverse(info["thr_lat_deg"], info["thr_lon_deg"], *end)
                end = geodesic_direct(*end, az, opp["displaced_ft"] * METERS_PER_FT)[:2]
            der_by_rwy[(arpt, rwy_id)] = end
            continue
        brg = info.get("bearing_deg")
        length_ft = info.get("length_ft")
        if brg is not None and length_ft and length_ft > 0:
            if info.get("bearing_is_true"):
                true_brg = brg
            else:
                mv = (ref_context.pa_airports.get(arpt, {}).get("mag_var_deg"))
                if mv is None:
                    mv = nasr_magvar.get(arpt, 0.0)
                true_brg = wrap_heading_deg(brg + mv)
            dla, dlo, _ = geodesic_direct(
                info["thr_lat_deg"], info["thr_lon_deg"], true_brg,
                (length_ft - (info.get("displaced_ft") or 0)) * METERS_PER_FT,
            )
            der_by_rwy[(arpt, rwy_id)] = (dla, dlo)
        else:
            der_by_rwy[(arpt, rwy_id)] = (info["thr_lat_deg"], info["thr_lon_deg"])

    # 2. Supplement from NASR runway_ends (for any runway missing in CIFP PG)
    nasr_ends: dict[tuple[str, str], tuple[float, float, float | None, int | None]] = {}
    for row in conn.execute(
        "SELECT icao_id, arpt_id, rwy_end_id, thr_lat_deg, thr_lon_deg, true_hdg_deg, len_ft "
        "FROM runway_ends WHERE thr_lat_deg IS NOT NULL AND thr_lon_deg IS NOT NULL"
    ).fetchall():
        icao, lid, end_id, lat, lon, hdg, length_ft = row
        for aid in (icao, lid):
            if aid:
                nasr_ends[(aid, end_id)] = (lat, lon, hdg, length_ft)

    for (aid, end_id), (lat, lon, hdg, length_ft) in nasr_ends.items():
        rw_key = (aid, _normalize_rwy_transition(f"RW{end_id}"))
        if rw_key in der_by_rwy:
            continue
        recip = _reciprocal_rwy_end(end_id)
        if recip and (aid, recip) in nasr_ends:
            opp = nasr_ends[(aid, recip)]
            der_by_rwy[rw_key] = (opp[0], opp[1])
        elif hdg is not None and length_ft and length_ft > 0:
            dla, dlo, _ = geodesic_direct(lat, lon, hdg, length_ft * METERS_PER_FT)
            der_by_rwy[rw_key] = (dla, dlo)
        else:
            der_by_rwy[rw_key] = (lat, lon)

    return der_by_rwy


def build_procedure_geometries(
    conn: sqlite3.Connection,
    *,
    airac_cycle: str,
    source_id: str,
    ref_context: CifpReferenceContext | None = None,
    airac_epoch_utc: datetime | None = None,
) -> dict[str, Any]:
    """Reconstruct WGS84 geometry for all `procedure_legs` in `conn` into `procedure_leg_geometries`.

    Returns summary statistics dict (total legs, status counts, path_term counts).
    """
    ctx = ref_context if ref_context is not None else CifpReferenceContext()

    # Load NASR airport magnetic variation & coordinates as secondary reference
    nasr_magvar: dict[str, float] = {}
    for ident, icao, arpt_id, mv in conn.execute(
        "SELECT ident, icao_id, arpt_id, mag_var_deg FROM airports WHERE mag_var_deg IS NOT NULL"
    ).fetchall():
        for k in (ident, icao, arpt_id):
            if k:
                nasr_magvar[k] = float(mv)

    # Supplement navaid station declinations & localizers from DB if ref_context was empty
    if not ctx.navaid_station_decl:
        for nav_kind, reg, ident, decl in conn.execute(
            "SELECT nav_kind, icao_region, ident, station_decl_deg FROM navaids WHERE station_decl_deg IS NOT NULL"
        ).fetchall():
            sec2 = "D " if nav_kind == "VHF" else "DB"
            ctx.navaid_station_decl[(sec2, reg, ident)] = float(decl)
    if not ctx.localizers:
        for arpt, reg, loc_id, rwy, lla, llo, lbrg, ltrue, decl in conn.execute(
            "SELECT airport_id, icao_region, loc_ident, runway_id, loc_lat_deg, loc_lon_deg, "
            "loc_bearing_deg, loc_bearing_is_true, station_decl_deg FROM localizers"
        ).fetchall():
            ctx.localizers[(arpt, loc_id)] = {
                "airport_id": arpt, "region": reg, "loc_ident": loc_id, "runway_id": rwy,
                "loc_lat_deg": lla, "loc_lon_deg": llo, "loc_bearing_deg": lbrg,
                "loc_bearing_is_true": bool(ltrue), "station_decl_deg": decl,
            }
            if decl is not None:
                ctx.navaid_station_decl[("PI", reg, loc_id)] = float(decl)

    der_lookup = _build_der_lookup(conn, ctx, nasr_magvar)
    igrf_model = IGRFModel()
    igrf_cache: dict[str, float] = {}

    # Stream all procedure legs in deterministic order
    conn.row_factory = sqlite3.Row
    cur = conn.execute(
        """SELECT * FROM procedure_legs
           ORDER BY airport_id, proc_type, proc_id, route_type, transition_id, seq_no, id"""
    )

    # Group by (airport_id, proc_type, proc_id, route_type, transition_id)
    groups: dict[tuple[str, str, str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in cur.fetchall():
        d = dict(row)
        gkey = (d["airport_id"], d["proc_type"], d["proc_id"], d["route_type"], d["transition_id"])
        groups[gkey].append(d)

    # Build a lookup of terminal endpoints of runway transitions / common routes so
    # subsequent common / enroute transitions that omit an IF anchor can still check continuity
    # (only when the preceding segment has a unique unambiguous shared fix).
    geom_rows: list[tuple] = []
    anomaly_rows: list[tuple] = []
    status_counts: Counter[str] = Counter()

    # Order groups deterministically: process runway transitions ('1','4') before common ('2','5') before enroute ('3','6')
    for gkey in sorted(groups.keys()):
        arpt, ptype, pid, rtype, trans = gkey
        legs = groups[gkey]

        # Seed runway DER anchor for SID runway transitions (RWxx, normalizing e.g. RW7 -> RW07)
        init_anchor: tuple[float, float] | None = None
        init_kind = "NONE"
        if ptype == "SID" and trans.startswith("RW"):
            norm_trans = _normalize_rwy_transition(trans)
            if (arpt, norm_trans) in der_lookup:
                init_anchor = der_lookup[(arpt, norm_trans)]
                init_kind = "RUNWAY_DER"
            elif norm_trans.endswith("B") and len(norm_trans) >= 4:
                # 'RW07B' (Both 07L and 07R) -> check if single runway exists; do NOT guess between L/R!
                init_anchor = None
                init_kind = "AMBIGUOUS_PARALLEL_RUNWAY_B"
        elif ptype == "SID" and not trans and (arpt, pid) not in der_lookup:
            # SID with no runway transition: check if airport has a single runway? Do not fabricate DER if multiple.
            pass

        solved = solve_transition_legs(
            legs,
            airac_cycle=airac_cycle,
            initial_anchor=init_anchor,
            initial_anchor_kind=init_kind,
            navaid_station_decl=ctx.navaid_station_decl,
            localizers=ctx.localizers,
            pa_airports=ctx.pa_airports,
            nasr_airport_magvar=nasr_magvar,
            igrf_model=igrf_model,
            airac_epoch_utc=airac_epoch_utc,
            igrf_cache=igrf_cache,
        )

        for s in solved:
            status_counts[s.geom_status.value] += 1
            geom_rows.append((
                s.leg_id, s.leg_uid, s.airport_id, s.proc_type, s.proc_id,
                s.route_type, s.transition_id, s.seq_no, s.path_term,
                s.geom_status.value, s.status_reason,
                1 if s.is_missed_approach else 0,
                1 if s.is_flyover else 0,
                s.fix_role,
                s.mag_var_used_deg, s.mag_var_source.value, s.true_course_deg,
                s.start_lat_deg, s.start_lon_deg, s.end_lat_deg, s.end_lon_deg,
                s.arc_center_lat_deg, s.arc_center_lon_deg, s.arc_radius_m, s.arc_sweep_deg,
                s.length_m, s.min_lat, s.max_lat, s.min_lon, s.max_lon,
                s.geometry_geojson,
                json.dumps(s.parameters, separators=(",", ":"), sort_keys=True),
                json.dumps(s.assumptions, separators=(",", ":"), sort_keys=True),
                source_id,
            ))
            for sev, cat, ekey, desc, mval in s.anomalies:
                anomaly_rows.append((sev, cat, ekey, source_id, "", desc, mval))

    geom_rows.sort(key=lambda r: (r[2], r[3], r[4], r[5], r[6], r[7], r[0]))
    if geom_rows:
        conn.executemany(
            """INSERT INTO procedure_leg_geometries (
                leg_id, leg_uid, airport_id, proc_type, proc_id,
                route_type, transition_id, seq_no, path_term,
                geom_status, status_reason,
                is_missed_approach, is_flyover, fix_role,
                mag_var_used_deg, mag_var_source, true_course_deg,
                start_lat_deg, start_lon_deg, end_lat_deg, end_lon_deg,
                arc_center_lat_deg, arc_center_lon_deg, arc_radius_m, arc_sweep_deg,
                length_m, min_lat, max_lat, min_lon, max_lon,
                geometry_geojson, parameters_json, assumptions_json, source_id
            ) VALUES (
                ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?
            )""",
            geom_rows,
        )
    if anomaly_rows:
        anomaly_rows.sort(key=lambda r: (r[1], r[2]))
        conn.executemany(
            """INSERT INTO data_anomalies (
                severity, category, entity_key, source_a, source_b, description, metric_value
            ) VALUES (?,?,?,?,?,?,?)""",
            anomaly_rows,
        )
    conn.commit()
    conn.row_factory = None

    return {
        "procedure_leg_geometries": len(geom_rows),
        "status_counts": dict(sorted(status_counts.items())),
    }
