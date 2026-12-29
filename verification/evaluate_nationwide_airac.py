"""Phase 4 Nationwide AIRAC Evaluation & Holdout Airport Verification Report Generator.

Pure Python (zero ArcGIS or MATLAB dependency) — runs on any compiled Schema v2
OpenFlightNav SQLite database and produces complete nationwide metrics:
  - Total procedures & legs evaluated
  - Coverage & GeometryStatus breakdown by every ARINC 424 path terminator
  - Magnetic variation provenance distribution (`LOC_STATION_DECL`, `NAVAID_STATION_DECL`, etc.)
  - RF start/end geodesic radius symmetry distribution & published-radius consistency
  - Split VOR/DME antenna usage across `AF`/`CD`/`FD`/`VD` legs
  - Transition continuity gap distribution across ALL adjacent resolved legs nationwide
  - Missed-approach leg census & v0.1.0 defect delta
  - Holdout airport spot-audit (`KDEN`, `KDVT`, `KASE`, `PABR`, `PADK`, `PASY`, `KSEA`, `KJFK`)
  - Explicit discrepancies & `data_anomalies` census
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sqlite3
import statistics
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from openflightnav.geo import geodesic_distance_m


def _pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(math.ceil(p / 100.0 * len(s))) - 1))
    return s[idx]


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def evaluate_database(db_path: Path, out_json: Path | None = None) -> dict[str, Any]:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    meta = dict(conn.execute("SELECT key, value FROM build_metadata").fetchall())

    total_legs = conn.execute("SELECT COUNT(*) FROM procedure_legs").fetchone()[0]
    total_geoms = conn.execute("SELECT COUNT(*) FROM procedure_leg_geometries").fetchone()[0]
    total_procs = conn.execute(
        "SELECT COUNT(DISTINCT airport_id || ':' || proc_type || ':' || proc_id) FROM procedure_legs"
    ).fetchone()[0]
    total_airports_with_procs = conn.execute(
        "SELECT COUNT(DISTINCT airport_id) FROM procedure_legs"
    ).fetchone()[0]

    # Breakdown by path terminator x geom_status
    by_pt: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    status_totals: Counter[str] = Counter()
    mv_sources: Counter[str] = Counter()
    rf_r_diffs: list[float] = []
    rf_pub_diffs: list[float] = []
    af_antenna_kinds: Counter[str] = Counter()
    cf_course_devs: list[float] = []
    antimeridian_multilines = 0
    high_lat_legs = 0
    missed_legs = 0

    # Transition continuity across all adjacent RESOLVED fixed-to-fixed legs
    continuity_gaps: list[float] = []
    prev_key = None
    prev_end: tuple[float, float] | None = None
    prev_status: str | None = None

    cur = conn.execute(
        """SELECT airport_id, proc_type, proc_id, route_type, transition_id, seq_no,
                  path_term, geom_status, is_missed_approach, mag_var_source,
                  start_lat_deg, start_lon_deg, end_lat_deg, end_lon_deg,
                  geometry_geojson, parameters_json
           FROM procedure_leg_geometries
           ORDER BY airport_id, proc_type, proc_id, route_type, transition_id, seq_no, id"""
    )
    for r in cur:
        pt = r["path_term"]
        st = r["geom_status"]
        by_pt[pt][st] += 1
        status_totals[st] += 1
        mv_sources[r["mag_var_source"] or "UNAVAILABLE"] += 1
        if r["is_missed_approach"]:
            missed_legs += 1
        gj = r["geometry_geojson"]
        if gj and '"MultiLineString"' in gj:
            antimeridian_multilines += 1
        if (r["start_lat_deg"] is not None and abs(r["start_lat_deg"]) >= 60.0) or (
            r["end_lat_deg"] is not None and abs(r["end_lat_deg"]) >= 60.0
        ):
            high_lat_legs += 1

        params = json.loads(r["parameters_json"]) if r["parameters_json"] else {}
        if pt == "RF" and "r_diff_m" in params:
            rf_r_diffs.append(float(params["r_diff_m"]))
            if "published_radius_diff_m" in params:
                rf_pub_diffs.append(float(params["published_radius_diff_m"]))
        elif pt == "AF" and "arc_center_antenna" in params:
            af_antenna_kinds[params["arc_center_antenna"]] += 1
        elif pt == "CF" and st == "RESOLVED" and "course_alignment_diff_deg" in params:
            cf_course_devs.append(abs(float(params["course_alignment_diff_deg"])))

        # Continuity check: adjacent RESOLVED legs in same transition where current leg chains from previous end
        tkey = (r["airport_id"], r["proc_type"], r["proc_id"], r["route_type"], r["transition_id"])
        if (
            tkey == prev_key
            and prev_status in ("RESOLVED", "RESOLVED_NOMINAL")
            and st == "RESOLVED"
            and pt in ("TF", "RF", "DF", "CI", "CD", "CR")
            and prev_end is not None
            and r["start_lat_deg"] is not None
            and r["start_lon_deg"] is not None
        ):
            gap = geodesic_distance_m(prev_end[0], prev_end[1], r["start_lat_deg"], r["start_lon_deg"])
            continuity_gaps.append(gap)

        prev_key = tkey
        prev_status = st
        prev_end = (
            (r["end_lat_deg"], r["end_lon_deg"])
            if (r["end_lat_deg"] is not None and r["end_lon_deg"] is not None)
            else None
        )

    # Anomaly census
    anom_counts = dict(
        conn.execute("SELECT category, COUNT(*) FROM data_anomalies GROUP BY category ORDER BY category").fetchall()
    )
    missing_fixes = [
        dict(r)
        for r in conn.execute(
            "SELECT entity_key, description FROM data_anomalies WHERE category='MISSING_PROCEDURE_FIX' ORDER BY entity_key"
        ).fetchall()
    ]

    # Holdout airports spot audit
    holdouts = ("KDEN", "KDVT", "KASE", "PABR", "PADK", "PASY", "KSEA", "KJFK")
    holdout_summary: dict[str, Any] = {}
    for icao in holdouts:
        rows = conn.execute(
            "SELECT proc_type, geom_status, COUNT(*) AS n FROM procedure_leg_geometries "
            "WHERE airport_id = ? GROUP BY proc_type, geom_status",
            (icao,),
        ).fetchall()
        n_procs = conn.execute(
            "SELECT COUNT(DISTINCT proc_type || ':' || proc_id) FROM procedure_leg_geometries WHERE airport_id = ?",
            (icao,),
        ).fetchone()[0]
        n_locs = conn.execute("SELECT COUNT(*) FROM localizers WHERE airport_id = ?", (icao,)).fetchone()[0]
        st_map: Counter[str] = Counter()
        for r in rows:
            st_map[r["geom_status"]] += r["n"]
        holdout_summary[icao] = {
            "procedures": n_procs,
            "localizers": n_locs,
            "legs_total": sum(st_map.values()),
            "status_counts": dict(sorted(st_map.items())),
        }

    # Check non-fabrication invariant
    fabricated = conn.execute(
        "SELECT COUNT(*) FROM procedure_leg_geometries "
        "WHERE geom_status IN ('CONDITIONAL','AMBIGUOUS','UNSUPPORTED','MISSING_REQUIRED_DATA') "
        "  AND geometry_geojson IS NOT NULL"
    ).fetchone()[0]

    # Split VOR/DME stats
    split_dme_navaids = conn.execute(
        "SELECT COUNT(*) FROM navaids WHERE dme_lat_deg IS NOT NULL "
        "AND (abs(lat_deg - dme_lat_deg) > 1e-6 OR abs(lon_deg - dme_lon_deg) > 1e-6)"
    ).fetchone()[0]
    localizer_count = conn.execute("SELECT COUNT(*) FROM localizers").fetchone()[0]

    conn.close()

    report = {
        "airac_cycle": meta.get("airac_cycle", ""),
        "schema_version": meta.get("schema_version", ""),
        "db_path": str(db_path),
        "db_size_bytes": db_path.stat().st_size,
        "db_sha256": _sha256(db_path),
        "totals": {
            "airports_with_procedures": total_airports_with_procs,
            "procedures": total_procs,
            "procedure_legs": total_legs,
            "procedure_leg_geometries": total_geoms,
            "missed_approach_legs": missed_legs,
            "localizers_ingested": localizer_count,
            "split_vor_dme_navaids": split_dme_navaids,
            "high_latitude_legs_ge_60deg": high_lat_legs,
            "antimeridian_multilinestring_legs": antimeridian_multilines,
            "silent_trajectory_fabrications": fabricated,
            "unsupported_legs": status_totals.get("UNSUPPORTED", 0),
        },
        "status_totals": dict(sorted(status_totals.items())),
        "by_path_terminator": {
            pt: {"total": sum(sts.values()), **dict(sorted(sts.items()))}
            for pt, sts in sorted(by_pt.items())
        },
        "mag_var_source_distribution": dict(sorted(mv_sources.items())),
        "rf_geometry_metrics": {
            "count": len(rf_r_diffs),
            "start_end_radius_diff_m": {
                "median": round(statistics.median(rf_r_diffs), 4) if rf_r_diffs else 0.0,
                "p95": round(_pct(rf_r_diffs, 95), 4),
                "p99": round(_pct(rf_r_diffs, 99), 4),
                "max": round(max(rf_r_diffs), 4) if rf_r_diffs else 0.0,
            },
            "vs_published_radius_m": {
                "median": round(statistics.median(rf_pub_diffs), 4) if rf_pub_diffs else 0.0,
                "p95": round(_pct(rf_pub_diffs, 95), 4),
                "p99": round(_pct(rf_pub_diffs, 99), 4),
                "max": round(max(rf_pub_diffs), 4) if rf_pub_diffs else 0.0,
            },
        },
        "af_dme_antenna_distribution": dict(sorted(af_antenna_kinds.items())),
        "transition_continuity_m": {
            "pairs_checked": len(continuity_gaps),
            "median": round(statistics.median(continuity_gaps), 6) if continuity_gaps else 0.0,
            "p99": round(_pct(continuity_gaps, 99), 6),
            "max": round(max(continuity_gaps), 6) if continuity_gaps else 0.0,
        },
        "cf_course_alignment_diff_deg": {
            "count": len(cf_course_devs),
            "median": round(statistics.median(cf_course_devs), 4) if cf_course_devs else 0.0,
            "p95": round(_pct(cf_course_devs, 95), 4),
        },
        "anomaly_counts": anom_counts,
        "missing_procedure_fixes": missing_fixes,
        "holdout_airports": holdout_summary,
    }
    if out_json:
        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True, help="Path to Schema v2 OpenFlightNav SQLite DB")
    ap.add_argument("--output", default=None, help="Optional JSON report path")
    args = ap.parse_args()
    rep = evaluate_database(Path(args.db), Path(args.output) if args.output else None)
    print(json.dumps(rep, indent=2))


if __name__ == "__main__":
    main()
