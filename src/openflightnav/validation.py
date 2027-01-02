"""Strict schema, referential integrity, spatial R-Tree, and IGRF validation suite."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from openflightnav.airac import cycle_from_id
from openflightnav.geo import geojson_bbox
from openflightnav.magnetic import IGRFModel
from openflightnav.schema import SUPPORTED_SCHEMA_MAJORS, parse_schema_version
from openflightnav.types import GeometryStatus

REQUIRED_TABLES_V1 = {
    "build_metadata",
    "source_provenance",
    "data_anomalies",
    "airports",
    "runways",
    "runway_ends",
    "frequencies",
    "airport_remarks",
    "navaids",
    "waypoints",
    "airways",
    "procedure_legs",
    "fas_blocks",
    "airspace_volumes",
    "obstacles",
    "magnetic_model",
    "rtree_airports",
    "rtree_runway_ends",
    "rtree_navaids",
    "rtree_waypoints",
    "rtree_airspace",
    "rtree_obstacles",
}

REQUIRED_TABLES_V2 = REQUIRED_TABLES_V1 | {
    "localizers",
    "procedure_leg_geometries",
    "rtree_procedure_geoms",
}

REQUIRED_TABLES_V2_1 = REQUIRED_TABLES_V2 | {
    "gbas_paths",
}

REQUIRED_TABLES = REQUIRED_TABLES_V2_1

_VALID_GEOM_STATUSES = {s.value for s in GeometryStatus}
_NON_FINITE_STATUSES = (
    GeometryStatus.CONDITIONAL.value,
    GeometryStatus.AMBIGUOUS.value,
    GeometryStatus.UNSUPPORTED.value,
    GeometryStatus.MISSING_REQUIRED_DATA.value,
)


@dataclass(frozen=True)
class ValidationResult:
    """Outcome of strict OpenFlightNav database validation."""

    passed: bool
    checks_passed: int
    checks_failed: int
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    summary: dict[str, int] = field(default_factory=dict)


def validate_database(db_path: str | Path) -> ValidationResult:
    """Run automated schema, coordinate, R-Tree parity, provenance, and IGRF checks.

    Negotiates Schema v1 (`1.0.0`) and Schema v2 (`2.0.0`):
      - Schema v2 enforces all v2 tables, `rtree_procedure_geoms` parity,
        `localizers` bounds, valid `GeometryStatus` tags, and strictly NULL
        `geometry_geojson` on conditional/underdetermined legs.
      - Schema v1 validates v1 tables and records an explicit deprecation/erratum warning.
    """
    p = Path(db_path)
    errors: list[str] = []
    warnings: list[str] = []
    summary: dict[str, int] = {}
    passed = 0
    failed = 0

    def check(cond: bool, msg: str) -> None:
        nonlocal passed, failed
        if cond:
            passed += 1
        else:
            failed += 1
            errors.append(msg)

    if not p.is_file():
        return ValidationResult(False, 0, 1, [f"Database file missing: {p}"])

    conn = sqlite3.connect(f"file:{p}?mode=ro", uri=True)

    # 1. SQLite integrity check
    ic = conn.execute("PRAGMA quick_check;").fetchone()[0]
    check(ic == "ok", f"SQLite quick_check failed: {ic}")

    # 2. Build metadata & schema version negotiation
    tables = {
        r[0]
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    check("build_metadata" in tables, "Missing build_metadata table")
    meta: dict[str, str] = {}
    if "build_metadata" in tables:
        meta = dict(conn.execute("SELECT key, value FROM build_metadata").fetchall())

    ver_str = meta.get("schema_version", "")
    schema_major = 0
    schema_minor = 0
    try:
        parsed_ver = parse_schema_version(ver_str)
        schema_major = parsed_ver[0]
        schema_minor = parsed_ver[1]
        check(
            schema_major in SUPPORTED_SCHEMA_MAJORS,
            f"Unsupported schema_version: {ver_str!r} (supported majors: {SUPPORTED_SCHEMA_MAJORS})",
        )
    except ValueError as exc:
        check(False, str(exc))

    if schema_major == 1:
        warnings.append(
            "Database uses legacy Schema v1 (1.0.0); upgrade to Schema v2.1 (2.1.0) for "
            "corrected is_missed_approach classification and reconstructed procedure geometries."
        )

    # 3. Required tables & R-Trees present for negotiated schema version
    if schema_major >= 2 and schema_minor >= 1:
        req_tables = REQUIRED_TABLES_V2_1
    elif schema_major >= 2:
        req_tables = REQUIRED_TABLES_V2
    else:
        req_tables = REQUIRED_TABLES_V1
    missing = sorted(req_tables - tables)
    check(not missing, f"Missing required tables for schema v{schema_major}.{schema_minor}: {missing}")

    airac_id = meta.get("airac_cycle", "")
    check(bool(airac_id), "Missing build_metadata.airac_cycle")
    expected_cyc = None
    if airac_id:
        try:
            expected_cyc = cycle_from_id(airac_id)
            eff_start_meta = meta.get("effective_start_utc", "")
            eff_end_meta = meta.get("effective_end_utc", "")
            if eff_start_meta:
                check(
                    eff_start_meta == expected_cyc.effective_start_utc.isoformat(),
                    f"build_metadata.effective_start_utc ({eff_start_meta!r}) does not match "
                    f"AIRAC {expected_cyc.cycle_id} ({expected_cyc.effective_start_utc.isoformat()!r})",
                )
            if eff_end_meta:
                check(
                    eff_end_meta == expected_cyc.effective_end_utc.isoformat(),
                    f"build_metadata.effective_end_utc ({eff_end_meta!r}) does not match "
                    f"AIRAC {expected_cyc.cycle_id} ({expected_cyc.effective_end_utc.isoformat()!r})",
                )
        except ValueError as exc:
            check(False, f"Invalid build_metadata.airac_cycle: {exc}")

    if expected_cyc is not None and "embedded_effective_dates" in meta:
        try:
            emb_dates = json.loads(meta["embedded_effective_dates"])
            check(
                isinstance(emb_dates, dict),
                "build_metadata.embedded_effective_dates must be a JSON object",
            )
            if isinstance(emb_dates, dict):
                for ds_key, ds_date in emb_dates.items():
                    check(
                        ds_date == expected_cyc.effective_date.isoformat(),
                        f"build_metadata.embedded_effective_dates[{ds_key!r}] ({ds_date!r}) "
                        f"does not match AIRAC {expected_cyc.cycle_id} effective date "
                        f"{expected_cyc.effective_date.isoformat()!r}",
                    )
        except Exception as exc:
            check(False, f"Malformed build_metadata.embedded_effective_dates: {exc}")

    check(
        "not FAA-certified" in meta.get("operational_disclaimer", ""),
        "Missing scope/certification notice in build_metadata.operational_disclaimer",
    )

    if missing:
        conn.close()
        return ValidationResult(False, passed, failed, errors, warnings, summary)

    # 4. Source provenance non-empty, license-clean, and temporally consistent
    prov_rows = conn.execute(
        "SELECT source_id, airac_cycle, effective_start_utc, effective_end_utc, license_class, sha256 "
        "FROM source_provenance"
    ).fetchall()
    check(len(prov_rows) >= 1, "source_provenance table is empty")
    dof_meta_date = meta.get("dof_currency_date")
    for sid, prov_cyc, prov_start, prov_end, lic, sha in prov_rows:
        check(bool(sha), f"Missing SHA-256 on provenance source {sid}")
        if lic in ("SHARE_ALIKE_ODBL", "NON_COMMERCIAL_RESTRICTED"):
            warnings.append(f"Non-public-domain optional source present: {sid} ({lic})")
        if expected_cyc is not None and sid.startswith(
            ("FAA_NASR_", "FAA_CIFP_", "FAA_ADDS_BOUNDARY_")
        ):
            check(
                prov_cyc == expected_cyc.cycle_id,
                f"source_provenance {sid} airac_cycle {prov_cyc!r} != {expected_cyc.cycle_id!r}",
            )
            check(
                prov_start == expected_cyc.effective_start_utc.isoformat(),
                f"source_provenance {sid} effective_start_utc {prov_start!r} != "
                f"{expected_cyc.effective_start_utc.isoformat()!r}",
            )
            check(
                prov_end == expected_cyc.effective_end_utc.isoformat(),
                f"source_provenance {sid} effective_end_utc {prov_end!r} != "
                f"{expected_cyc.effective_end_utc.isoformat()!r}",
            )
        if sid.startswith("FAA_DOF_"):
            if dof_meta_date is not None:
                if dof_meta_date == "UNKNOWN":
                    warnings.append(f"DOF source {sid} compiled without embedded CURRENCY DATE.")
                else:
                    try:
                        parsed_dof = date.fromisoformat(dof_meta_date)
                    except ValueError:
                        check(False, f"Invalid build_metadata.dof_currency_date: {dof_meta_date!r}")
                        parsed_dof = None
                    if parsed_dof is not None:
                        check(
                            prov_start.startswith(parsed_dof.isoformat()),
                            f"DOF provenance {sid} effective_start_utc ({prov_start!r}) "
                            f"does not match build_metadata.dof_currency_date ({dof_meta_date!r})",
                        )
                        check(
                            prov_end == "ROLLING_DAILY",
                            f"DOF provenance {sid} effective_end_utc ({prov_end!r}) must be "
                            f"'ROLLING_DAILY' rather than a 28-day AIRAC expiration",
                        )
            else:
                warnings.append(
                    f"Legacy DOF provenance {sid} lacks build_metadata.dof_currency_date tracking."
                )

    # 5. Coordinate bounds across all spatial tables
    spatial_checks = [
        ("airports", "lat_deg", "lon_deg"),
        ("navaids", "lat_deg", "lon_deg"),
        ("waypoints", "lat_deg", "lon_deg"),
        ("obstacles", "lat_deg", "lon_deg"),
    ]
    if schema_major >= 2:
        spatial_checks.append(("localizers", "loc_lat_deg", "loc_lon_deg"))
        if "gbas_paths" in tables:
            spatial_checks.append(("gbas_paths", "station_lat_deg", "station_lon_deg"))
    for tbl, lat_col, lon_col in spatial_checks:
        cnt = conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
        summary[tbl] = cnt
        bad = conn.execute(
            f"SELECT COUNT(*) FROM {tbl} WHERE {lat_col} < -90 OR {lat_col} > 90 OR {lon_col} < -180 OR {lon_col} > 180"
        ).fetchone()[0]
        check(bad == 0, f"{tbl} has {bad} out-of-range WGS84 coordinates")

    # 6. R-Tree row-count AND value parity (OFN-22)
    rtree_checks = [
        ("airports", "rtree_airports", "1=1", "lat_deg", "lat_deg", "lon_deg", "lon_deg"),
        (
            "runway_ends", "rtree_runway_ends",
            "thr_lat_deg IS NOT NULL AND thr_lon_deg IS NOT NULL",
            "thr_lat_deg", "thr_lat_deg", "thr_lon_deg", "thr_lon_deg",
        ),
        ("navaids", "rtree_navaids", "1=1", "lat_deg", "lat_deg", "lon_deg", "lon_deg"),
        ("waypoints", "rtree_waypoints", "1=1", "lat_deg", "lat_deg", "lon_deg", "lon_deg"),
        ("airspace_volumes", "rtree_airspace", "1=1", "min_lat", "max_lat", "min_lon", "max_lon"),
        ("obstacles", "rtree_obstacles", "1=1", "lat_deg", "lat_deg", "lon_deg", "lon_deg"),
    ]
    if schema_major >= 2:
        rtree_checks.append((
            "procedure_leg_geometries",
            "rtree_procedure_geoms",
            "min_lat IS NOT NULL AND max_lat IS NOT NULL AND min_lon IS NOT NULL AND max_lon IS NOT NULL",
            "min_lat", "max_lat", "min_lon", "max_lon",
        ))
    for tbl, rtree, cond, c_min_la, c_max_la, c_min_lo, c_max_lo in rtree_checks:
        c_tbl = conn.execute(f"SELECT COUNT(*) FROM {tbl} WHERE {cond}").fetchone()[0]
        c_rt = conn.execute(f"SELECT COUNT(*) FROM {rtree}").fetchone()[0]
        summary[rtree] = c_rt
        check(c_tbl == c_rt, f"R-Tree parity mismatch: {tbl} ({c_tbl}) != {rtree} ({c_rt})")
        val_mismatch = conn.execute(
            f"""SELECT COUNT(*) FROM {tbl} t
                JOIN {rtree} r ON t.id = r.id
                WHERE ABS(r.min_lat - t.{c_min_la}) > 1e-4
                   OR ABS(r.max_lat - t.{c_max_la}) > 1e-4
                   OR ABS(r.min_lon - t.{c_min_lo}) > 1e-4
                   OR ABS(r.max_lon - t.{c_max_lo}) > 1e-4"""
        ).fetchone()[0]
        check(val_mismatch == 0, f"R-Tree value parity mismatch on {rtree}: {val_mismatch} rows differ > 1e-4 deg")

    # 6b. Airspace stored bbox vs GeoJSON parity check (OFN-22)
    asp_bbox_bad = 0
    for min_la, max_la, min_lo, max_lo, gj_str in conn.execute(
        "SELECT min_lat, max_lat, min_lon, max_lon, polygon_geojson FROM airspace_volumes"
    ):
        bbox = geojson_bbox(json.loads(gj_str))
        if (
            bbox is None
            or abs(bbox[0] - min_la) > 1e-4
            or abs(bbox[1] - max_la) > 1e-4
            or abs(bbox[2] - min_lo) > 1e-4
            or abs(bbox[3] - max_lo) > 1e-4
        ):
            asp_bbox_bad += 1
    check(asp_bbox_bad == 0, f"airspace_volumes has {asp_bbox_bad} GeoJSON-vs-bbox mismatches")

    # 7. Schema v2 procedure geometry epistemic & coordinate invariants
    if schema_major >= 2:
        n_legs = conn.execute("SELECT COUNT(*) FROM procedure_legs").fetchone()[0]
        n_geoms = conn.execute("SELECT COUNT(*) FROM procedure_leg_geometries").fetchone()[0]
        summary["procedure_legs"] = n_legs
        summary["procedure_leg_geometries"] = n_geoms
        check(
            n_legs == n_geoms,
            f"Procedure geometry coverage mismatch: procedure_legs ({n_legs}) != procedure_leg_geometries ({n_geoms})",
        )
        bad_statuses = [
            r[0]
            for r in conn.execute("SELECT DISTINCT geom_status FROM procedure_leg_geometries").fetchall()
            if r[0] not in _VALID_GEOM_STATUSES
        ]
        check(not bad_statuses, f"Invalid geom_status values in procedure_leg_geometries: {bad_statuses}")

        # Non-fabrication invariant: conditional/ambiguous/unsupported/missing legs MUST NOT store geometry_geojson
        placeholders = ",".join("?" for _ in _NON_FINITE_STATUSES)
        fabricated = conn.execute(
            f"SELECT COUNT(*) FROM procedure_leg_geometries "
            f"WHERE geom_status IN ({placeholders}) AND geometry_geojson IS NOT NULL",
            _NON_FINITE_STATUSES,
        ).fetchone()[0]
        check(
            fabricated == 0,
            f"Non-fabrication violation: {fabricated} conditional/non-finite legs contain geometry_geojson",
        )

        # Resolved legs MUST have geometry_geojson
        missing_resolved = conn.execute(
            "SELECT COUNT(*) FROM procedure_leg_geometries "
            "WHERE geom_status IN ('RESOLVED', 'RESOLVED_NOMINAL') AND geometry_geojson IS NULL"
        ).fetchone()[0]
        check(
            missing_resolved == 0,
            f"{missing_resolved} RESOLVED/RESOLVED_NOMINAL legs are missing geometry_geojson",
        )

        # Bounding box sanity & GeoJSON-vs-bbox parity on procedure_leg_geometries (OFN-22)
        bad_bbox = conn.execute(
            "SELECT COUNT(*) FROM procedure_leg_geometries "
            "WHERE (min_lat IS NOT NULL AND (min_lat < -90 OR max_lat > 90 OR min_lat > max_lat)) "
            "   OR (min_lon IS NOT NULL AND (min_lon < -180 OR max_lon > 180 OR min_lon > max_lon))"
        ).fetchone()[0]
        check(bad_bbox == 0, f"procedure_leg_geometries has {bad_bbox} invalid bounding boxes")

        geom_bbox_bad = 0
        for min_la, max_la, min_lo, max_lo, gj_str in conn.execute(
            "SELECT min_lat, max_lat, min_lon, max_lon, geometry_geojson "
            "FROM procedure_leg_geometries WHERE geometry_geojson IS NOT NULL"
        ):
            bbox = geojson_bbox(json.loads(gj_str))
            if (
                bbox is None
                or min_la is None
                or max_la is None
                or min_lo is None
                or max_lo is None
                or abs(bbox[0] - min_la) > 1e-4
                or abs(bbox[1] - max_la) > 1e-4
                or abs(bbox[2] - min_lo) > 1e-4
                or abs(bbox[3] - max_lo) > 1e-4
            ):
                geom_bbox_bad += 1
        check(
            geom_bbox_bad == 0,
            f"procedure_leg_geometries has {geom_bbox_bad} GeoJSON-vs-bbox mismatches",
        )

    # 8. Runway chirality valid (+1 or -1)
    bad_ch = conn.execute(
        "SELECT COUNT(*) FROM runway_ends WHERE pattern_chirality NOT IN (-1, 1)"
    ).fetchone()[0]
    check(bad_ch == 0, f"Invalid pattern_chirality on {bad_ch} runway_ends")

    # 9. Embedded IGRF-14 coefficient table matches bundled official model
    n_mag = conn.execute("SELECT COUNT(*) FROM magnetic_model").fetchone()[0]
    summary["magnetic_model"] = n_mag
    check(n_mag == 104, f"Expected 104 (n,m) IGRF-14 pairs (N=13), got {n_mag}")
    if n_mag == 104:
        ref = IGRFModel()
        row_g10 = conn.execute("SELECT g_2025, dg_dt FROM magnetic_model WHERE n=1 AND m=0").fetchone()
        check(
            row_g10 is not None and abs(row_g10[0] - ref.g[(1, 0)][-1]) < 1e-6,
            "IGRF-14 g(1,0) coefficient mismatch against bundled reference",
        )

    # 10. Record anomaly count as warning info (conflicts are expected to be surfaced, not hidden)
    n_anom = conn.execute("SELECT COUNT(*) FROM data_anomalies").fetchone()[0]
    summary["data_anomalies"] = n_anom
    if n_anom > 0:
        warnings.append(f"{n_anom} explicit cross-source/missing-field data anomalies recorded in data_anomalies.")

    conn.close()
    return ValidationResult(
        passed=(failed == 0),
        checks_passed=passed,
        checks_failed=failed,
        errors=errors,
        warnings=warnings,
        summary=summary,
    )
