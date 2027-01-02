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
from openflightnav.geo import (
    METERS_PER_FT,
    METERS_PER_NM,
    geodesic_direct,
    geodesic_distance_m,
    geodesic_inverse,
    wrap_heading_deg,
)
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


def _build_der_lookup_with_heading(
    conn: sqlite3.Connection,
    ref_context: CifpReferenceContext,
    nasr_magvar: dict[str, float],
) -> tuple[
    dict[tuple[str, str], tuple[float, float]],
    dict[tuple[str, str], float],
]:
    """Resolve DER anchors `(airport_id, 'RWxx') -> (lat, lon)` and runway true headings.

    CIFP thresholds are landing thresholds, so the opposite one is moved out by its own
    displacement to reach the pavement end. Without an opposite end, projects along runway
    true alignment by the published length less this end's displacement.
    """
    der_by_rwy: dict[tuple[str, str], tuple[float, float]] = {}
    hdg_by_rwy: dict[tuple[str, str], float] = {}

    # 1. From CIFP PG runways
    for (arpt, rwy_id), info in ref_context.pg_runways.items():
        clean = info["rwy_end_clean"]
        recip = _reciprocal_rwy_end(clean)
        if recip and (arpt, f"RW{recip}") in ref_context.pg_runways:
            opp = ref_context.pg_runways[(arpt, f"RW{recip}")]
            end = (opp["thr_lat_deg"], opp["thr_lon_deg"])
            _, az1, az2 = geodesic_inverse(info["thr_lat_deg"], info["thr_lon_deg"], *end)
            if opp.get("displaced_ft"):
                end = geodesic_direct(*end, az2, opp["displaced_ft"] * METERS_PER_FT)[:2]
            der_by_rwy[(arpt, rwy_id)] = end
            hdg_by_rwy[(arpt, rwy_id)] = az2
            continue
        brg = info.get("bearing_deg")
        length_ft = info.get("length_ft")
        if brg is not None:
            if info.get("bearing_is_true"):
                true_brg = brg
            else:
                mv = ref_context.pa_airports.get(arpt, {}).get("mag_var_deg")
                if mv is None:
                    mv = nasr_magvar.get(arpt, 0.0)
                true_brg = wrap_heading_deg(brg + mv)
            hdg_by_rwy[(arpt, rwy_id)] = true_brg
            if length_ft and length_ft > 0:
                dla, dlo, end_az = geodesic_direct(
                    info["thr_lat_deg"], info["thr_lon_deg"], true_brg,
                    (length_ft - (info.get("displaced_ft") or 0)) * METERS_PER_FT,
                )
                der_by_rwy[(arpt, rwy_id)] = (dla, dlo)
                hdg_by_rwy[(arpt, rwy_id)] = end_az
            else:
                der_by_rwy[(arpt, rwy_id)] = (info["thr_lat_deg"], info["thr_lon_deg"])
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
            _, _, az2 = geodesic_inverse(lat, lon, opp[0], opp[1])
            hdg_by_rwy[rw_key] = az2
        elif hdg is not None and length_ft and length_ft > 0:
            dla, dlo, end_az = geodesic_direct(lat, lon, hdg, length_ft * METERS_PER_FT)
            der_by_rwy[rw_key] = (dla, dlo)
            hdg_by_rwy[rw_key] = end_az
        else:
            der_by_rwy[rw_key] = (lat, lon)
            if hdg is not None:
                hdg_by_rwy[rw_key] = float(hdg)

    return der_by_rwy, hdg_by_rwy


def _build_der_lookup(
    conn: sqlite3.Connection,
    ref_context: CifpReferenceContext,
    nasr_magvar: dict[str, float],
) -> dict[tuple[str, str], tuple[float, float]]:
    """Backward-compatible wrapper returning DER coordinates `(airport_id, 'RWxx') -> (lat, lon)`."""
    der_by_rwy, _ = _build_der_lookup_with_heading(conn, ref_context, nasr_magvar)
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

    # Supplement navaid station declinations, nav_class, dme_bias, paired DB/DME declinations,
    # localizers & gbas_paths from DB if ref_context was empty (ADV-02 standalone parity)
    if (
        not ctx.navaid_station_decl
        or not ctx.navaid_nav_class
        or not ctx.navaid_dme_bias
        or not ctx.paired_dme_station_decl
    ):
        nav_cols = {r[1] for r in conn.execute("PRAGMA table_info(navaids)").fetchall()}
        scope_expr = "nav_scope" if "nav_scope" in nav_cols else "''"
        dme_capable_by_reg_ident: dict[
            tuple[str, str], list[tuple[float, float, float | None, str]]
        ] = defaultdict(list)
        db_ndbs: list[tuple[str, str, float, float]] = []
        for nav_kind, reg, ident, ncls, lat, lon, dme_lat, dme_lon, decl, bias, nscope in conn.execute(
            f"SELECT nav_kind, icao_region, ident, nav_class, lat_deg, lon_deg, "
            f"dme_lat_deg, dme_lon_deg, station_decl_deg, dme_bias_nm, {scope_expr} FROM navaids"
        ).fetchall():
            sec2 = "D " if nav_kind == "VHF" else "DB"
            ncls_s = str(ncls or "")
            if ncls_s and (sec2, reg, ident) not in ctx.navaid_nav_class:
                ctx.navaid_nav_class[(sec2, reg, ident)] = ncls_s
            if decl is not None and (sec2, reg, ident) not in ctx.navaid_station_decl:
                ctx.navaid_station_decl[(sec2, reg, ident)] = float(decl)
            if bias is not None and (sec2, reg, ident) not in ctx.navaid_dme_bias:
                ctx.navaid_dme_bias[(sec2, reg, ident)] = float(bias)
            if nav_kind == "VHF" and dme_lat is not None and dme_lon is not None:
                dme_capable_by_reg_ident[(reg, ident)].append(
                    (float(dme_lat), float(dme_lon), float(decl) if decl is not None else None, ncls_s)
                )
            elif nav_kind == "NDB" and nscope != "TERMINAL" and lat is not None and lon is not None:
                db_ndbs.append((reg, ident, float(lat), float(lon)))
        if not ctx.paired_dme_station_decl and db_ndbs and dme_capable_by_reg_ident:
            for reg, ident, nlat, nlon in db_ndbs:
                cands = dme_capable_by_reg_ident.get((reg, ident), [])
                best: tuple[float, float | None] | None = None
                for d_lat, d_lon, d_decl, d_cls in cands:
                    if "D" not in d_cls and "T" not in d_cls and "I" not in d_cls and "N" not in d_cls:
                        continue
                    dist_m = geodesic_distance_m(nlat, nlon, d_lat, d_lon)
                    if dist_m < METERS_PER_NM and (best is None or dist_m < best[0]):
                        best = (dist_m, d_decl)
                if best is not None and best[1] is not None:
                    ctx.paired_dme_station_decl[("DB", reg, ident)] = best[1]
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
    if not ctx.gbas_paths:
        tbls = {
            r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        if "gbas_paths" in tbls:
            for arpt, reg, gid, ch, rwy, brg, btrue, sla, slo, mv in conn.execute(
                "SELECT airport_id, icao_region, gls_ref_path_ident, gls_channel, runway_id, "
                "approach_bearing_deg, approach_bearing_is_true, station_lat_deg, station_lon_deg, "
                "mag_var_deg FROM gbas_paths"
            ).fetchall():
                ctx.gbas_paths[(arpt, gid)] = {
                    "airport_id": arpt, "region": reg, "gls_ref_path_ident": gid,
                    "gls_channel": ch, "runway_id": rwy,
                    "approach_bearing_deg": brg, "approach_bearing_is_true": bool(btrue),
                    "station_lat_deg": sla, "station_lon_deg": slo, "mag_var_deg": mv,
                }
                if mv is not None:
                    ctx.navaid_station_decl[("PT", reg, gid)] = float(mv)

    der_lookup, der_hdg_lookup = _build_der_lookup_with_heading(conn, ctx, nasr_magvar)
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

    # OFN-06: Build strictly read-only cross-transition lookahead index:
    #   1) IAP approach transitions (route_type='A') -> unique final approach route's course leg
    #   2) SID runway transitions (route_type in ('1','4')) -> unique common route's first course leg
    _LOOKAHEAD_COURSE_PTS = ("CF", "AF", "FC", "FA", "FM")
    iap_finals_by_proc: dict[tuple[str, str], list[list[dict[str, Any]]]] = defaultdict(list)
    sid_commons_by_proc: dict[tuple[str, str], list[list[dict[str, Any]]]] = defaultdict(list)
    for (arpt, ptype, pid, rtype, trans), glegs in groups.items():
        if ptype == "IAP" and rtype != "A":
            iap_finals_by_proc[(arpt, pid)].append(glegs)
        elif ptype == "SID" and rtype in ("2", "5") and trans in ("", "ALL"):
            sid_commons_by_proc[(arpt, pid)].append(glegs)

    iap_final_first_course: dict[tuple[str, str], dict[str, Any]] = {}
    iap_final_to_fix: dict[tuple[str, str, str], dict[str, Any]] = {}
    iap_final_after_fix: dict[tuple[str, str, str], dict[str, Any]] = {}
    for proc_key, final_lists in iap_finals_by_proc.items():
        if len(final_lists) != 1:
            continue
        flegs = final_lists[0]
        for lg in flegs:
            if lg["path_term"] in _LOOKAHEAD_COURSE_PTS and not lg["is_missed_approach"]:
                iap_final_first_course[proc_key] = lg
                break
        for lg in flegs:
            cur_fix = lg.get("fix_ident") or ""
            if cur_fix and lg["path_term"] == "CF" and not lg["is_missed_approach"]:
                iap_final_to_fix.setdefault((*proc_key, cur_fix), lg)
        for i in range(len(flegs) - 1):
            cur_fix = flegs[i].get("fix_ident") or ""
            nxt = flegs[i + 1]
            if cur_fix and nxt["path_term"] in _LOOKAHEAD_COURSE_PTS and not nxt["is_missed_approach"]:
                iap_final_after_fix.setdefault((*proc_key, cur_fix), nxt)

    sid_common_first_course: dict[tuple[str, str], dict[str, Any]] = {}
    for proc_key, common_lists in sid_commons_by_proc.items():
        if len(common_lists) != 1:
            continue
        clegs = common_lists[0]
        for lg in clegs:
            if lg["path_term"] in _LOOKAHEAD_COURSE_PTS:
                sid_common_first_course[proc_key] = lg
                break

    geom_rows: list[tuple] = []
    anomaly_rows: list[tuple] = []
    status_counts: Counter[str] = Counter()

    # Order groups deterministically: process runway transitions ('1','4') before common ('2','5') before enroute ('3','6')
    for gkey in sorted(groups.keys()):
        arpt, ptype, pid, rtype, trans = gkey
        legs = groups[gkey]

        # Seed runway DER anchor and runway true heading for SID runway transitions (RWxx)
        init_anchor: tuple[float, float] | None = None
        init_hdg: float | None = None
        init_kind = "NONE"
        if ptype == "SID" and trans.startswith("RW"):
            norm_trans = _normalize_rwy_transition(trans)
            if (arpt, norm_trans) in der_lookup:
                init_anchor = der_lookup[(arpt, norm_trans)]
                init_hdg = der_hdg_lookup.get((arpt, norm_trans))
                init_kind = "RUNWAY_DER"
            elif norm_trans.endswith("B") and len(norm_trans) >= 4:
                # 'RW07B' (Both 07L and 07R) -> do NOT guess between L/R!
                init_anchor = None
                init_kind = "AMBIGUOUS_PARALLEL_RUNWAY_B"

        # Read-only cross-transition lookahead leg (used strictly by terminal CI/VI/PI legs)
        continuation_leg: dict[str, Any] | None = None
        if legs and legs[-1]["path_term"] in ("CI", "VI", "PI"):
            if ptype == "IAP" and rtype == "A":
                last_fix = legs[-1].get("fix_ident") or ""
                if legs[-1]["path_term"] == "PI":
                    # ADV-01: Prefer inbound CF terminating at the PI anchor fix over a bent post-fix leg
                    continuation_leg = (
                        (
                            iap_final_to_fix.get((arpt, pid, last_fix))
                            or iap_final_after_fix.get((arpt, pid, last_fix))
                        )
                        if last_fix
                        else None
                    ) or iap_final_first_course.get((arpt, pid))
                else:
                    continuation_leg = (
                        iap_final_after_fix.get((arpt, pid, last_fix))
                        if last_fix
                        else None
                    ) or iap_final_first_course.get((arpt, pid))
            elif ptype == "SID" and rtype in ("1", "4") and legs[-1]["path_term"] in ("CI", "VI"):
                continuation_leg = sid_common_first_course.get((arpt, pid))

        solved = solve_transition_legs(
            legs,
            airac_cycle=airac_cycle,
            initial_anchor=init_anchor,
            initial_anchor_kind=init_kind,
            initial_anchor_heading_deg=init_hdg,
            continuation_leg=continuation_leg,
            navaid_station_decl=ctx.navaid_station_decl,
            paired_dme_station_decl=ctx.paired_dme_station_decl,
            navaid_dme_bias=ctx.navaid_dme_bias,
            navaid_nav_class=ctx.navaid_nav_class,
            localizers=ctx.localizers,
            gbas_paths=ctx.gbas_paths,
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
                s.arinc_wp_desc_role,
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
                geometry_geojson, parameters_json, assumptions_json, source_id,
                arinc_wp_desc_role
            ) VALUES (
                ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?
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
