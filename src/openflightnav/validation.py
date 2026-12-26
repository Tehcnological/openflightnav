"""Strict schema, referential integrity, spatial R-Tree, and IGRF validation suite."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from openflightnav.magnetic import IGRFModel
from openflightnav.schema import SCHEMA_VERSION

REQUIRED_TABLES = {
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
    """Run automated schema, coordinate, R-Tree parity, provenance, and IGRF checks."""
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

    # 2. Required tables & R-Trees present
    tables = {
        r[0]
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    missing = sorted(REQUIRED_TABLES - tables)
    check(not missing, f"Missing required tables: {missing}")

    # 3. Build metadata & disclaimer present
    meta = dict(conn.execute("SELECT key, value FROM build_metadata").fetchall())
    check(meta.get("schema_version") == SCHEMA_VERSION, f"Unexpected schema_version: {meta.get('schema_version')}")
    check(bool(meta.get("airac_cycle")), "Missing build_metadata.airac_cycle")
    check(
        "not FAA-certified" in meta.get("operational_disclaimer", ""),
        "Missing scope/certification notice in build_metadata.operational_disclaimer",
    )

    # 4. Source provenance non-empty and license-clean
    prov_rows = conn.execute("SELECT source_id, license_class, sha256 FROM source_provenance").fetchall()
    check(len(prov_rows) >= 1, "source_provenance table is empty")
    for sid, lic, sha in prov_rows:
        check(bool(sha), f"Missing SHA-256 on provenance source {sid}")
        if lic in ("SHARE_ALIKE_ODBL", "NON_COMMERCIAL_RESTRICTED"):
            warnings.append(f"Non-public-domain optional source present: {sid} ({lic})")

    # 5. Coordinate bounds across all spatial tables
    for tbl, lat_col, lon_col in [
        ("airports", "lat_deg", "lon_deg"),
        ("navaids", "lat_deg", "lon_deg"),
        ("waypoints", "lat_deg", "lon_deg"),
        ("obstacles", "lat_deg", "lon_deg"),
    ]:
        cnt = conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
        summary[tbl] = cnt
        bad = conn.execute(
            f"SELECT COUNT(*) FROM {tbl} WHERE {lat_col} < -90 OR {lat_col} > 90 OR {lon_col} < -180 OR {lon_col} > 180"
        ).fetchone()[0]
        check(bad == 0, f"{tbl} has {bad} out-of-range WGS84 coordinates")

    # 6. R-Tree row-count parity
    rtree_checks = [
        ("airports", "rtree_airports", "1=1"),
        ("runway_ends", "rtree_runway_ends", "thr_lat_deg IS NOT NULL AND thr_lon_deg IS NOT NULL"),
        ("navaids", "rtree_navaids", "1=1"),
        ("waypoints", "rtree_waypoints", "1=1"),
        ("airspace_volumes", "rtree_airspace", "1=1"),
        ("obstacles", "rtree_obstacles", "1=1"),
    ]
    for tbl, rtree, cond in rtree_checks:
        c_tbl = conn.execute(f"SELECT COUNT(*) FROM {tbl} WHERE {cond}").fetchone()[0]
        c_rt = conn.execute(f"SELECT COUNT(*) FROM {rtree}").fetchone()[0]
        summary[rtree] = c_rt
        check(c_tbl == c_rt, f"R-Tree parity mismatch: {tbl} ({c_tbl}) != {rtree} ({c_rt})")

    # 7. Runway chirality valid (+1 or -1)
    bad_ch = conn.execute(
        "SELECT COUNT(*) FROM runway_ends WHERE pattern_chirality NOT IN (-1, 1)"
    ).fetchone()[0]
    check(bad_ch == 0, f"Invalid pattern_chirality on {bad_ch} runway_ends")

    # 8. Embedded IGRF-14 coefficient table matches bundled official model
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

    # 9. Record anomaly count as warning info (conflicts are expected to be surfaced, not hidden)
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
