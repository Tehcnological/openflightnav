"""Deterministic OpenFlightNav AIRAC database compiler pipeline.

Refactored and upgraded from the Phase 2 open FAA reference pipeline to support:
  - Deterministic, byte-for-byte reproducible SQLite + R-Tree output
  - Complete record-level source provenance & SHA-256 manifest
  - NASR + CIFP + FAA Class Airspace Shapefiles + optional ADDS + DOF + IGRF-14
  - Cross-source NASR-vs-CIFP runway threshold conflict auditing (`data_anomalies`)
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
import zlib
from dataclasses import asdict, dataclass, field
from pathlib import Path

from openflightnav.airac import cycle_from_id
from openflightnav.compiler.airspace import (
    ingest_adds_airspace_json,
    ingest_class_airspace_shapefile_zip,
)
from openflightnav.compiler.cifp import CifpReferenceContext, ingest_cifp_zip
from openflightnav.compiler.dof import ingest_dof_zip
from openflightnav.compiler.effective_dates import (
    extract_airspace_shp_effective_date,
    extract_cifp_effective_info,
    extract_dof_currency_date,
    extract_nasr_effective_date,
    validate_archive_effective_date,
)
from openflightnav.compiler.nasr import ingest_nasr_zip
from openflightnav.geo import haversine_m
from openflightnav.magnetic import IGRFModel
from openflightnav.procedures.builder import build_procedure_geometries
from openflightnav.schema import SCHEMA_VERSION, build_indexes_and_rtrees, create_tables
from openflightnav.types import LicenseClass
from openflightnav.validation import validate_database


@dataclass(frozen=True)
class BuildReport:
    """Summary of a deterministic OpenFlightNav database compilation."""

    airac_cycle: str
    output_path: str
    sha256: str
    crc32_hex: str
    size_bytes: int
    total_rows: int
    table_counts: dict[str, int]
    timings_sec: dict[str, float]
    anomaly_count: int
    provenance_sources: list[str] = field(default_factory=list)
    dof_currency_date: str | None = None
    verified_effective_dates: dict[str, str] = field(default_factory=dict)


def _hash_file(path: Path) -> tuple[str, int]:
    h = hashlib.sha256()
    crc = 0
    with path.open("rb") as f:
        while True:
            chunk = f.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
            crc = zlib.crc32(chunk, crc)
    return h.hexdigest(), crc & 0xFFFFFFFF


def _record_provenance(
    conn: sqlite3.Connection,
    source_id: str,
    authority: str,
    dataset_name: str,
    airac_cycle: str,
    eff_start: str,
    eff_end: str,
    license_class: LicenseClass,
    license_notes: str,
    file_path: Path | None,
    record_count: int,
    source_url: str = "",
) -> None:
    if file_path is not None and file_path.is_file():
        digest, _ = _hash_file(file_path)
        fname = file_path.name
    else:
        digest = "bundled"
        fname = "igrf14coeffs.txt"
    conn.execute(
        """INSERT INTO source_provenance (
            source_id, authority, dataset_name, airac_cycle,
            effective_start_utc, effective_end_utc, license_class,
            license_notes, file_name, sha256, record_count, source_url
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            source_id, authority, dataset_name, airac_cycle,
            eff_start, eff_end, license_class.value,
            license_notes, fname, digest, record_count, source_url,
        ),
    )


def _ingest_igrf14(conn: sqlite3.Connection, source_id: str) -> int:
    model = IGRFModel()
    rows = []
    for n in range(1, model.max_n + 1):
        for m in range(0, n + 1):
            g25 = model.g.get((n, m), [0.0])[-1]
            h25 = model.h.get((n, m), [0.0])[-1]
            dg = model.dg.get((n, m), 0.0)
            dh = model.dh.get((n, m), 0.0)
            rows.append((n, m, g25, h25, dg, dh, source_id))
    conn.executemany(
        "INSERT INTO magnetic_model (n, m, g_2025, h_2025, dg_dt, dh_dt, source_id) VALUES (?,?,?,?,?,?,?)",
        rows,
    )
    conn.commit()
    return len(rows)


def _cross_validate_nasr_vs_cifp_runways(
    conn: sqlite3.Connection,
    cifp_rwy_thr: dict[tuple[str, str], tuple[float, float]],
    nasr_source_id: str,
    cifp_source_id: str,
    threshold_warn_m: float = 5.0,
) -> int:
    """Compare NASR landing threshold (displaced if present, else physical end) vs CIFP PG."""
    if not cifp_rwy_thr:
        return 0
    cur = conn.execute(
        "SELECT icao_id, arpt_id, rwy_end_id, "
        "COALESCE(disp_thr_lat_deg, thr_lat_deg), COALESCE(disp_thr_lon_deg, thr_lon_deg) "
        "FROM runway_ends "
        "WHERE COALESCE(disp_thr_lat_deg, thr_lat_deg) IS NOT NULL "
        "  AND COALESCE(disp_thr_lon_deg, thr_lon_deg) IS NOT NULL"
    )
    anomalies: list[tuple] = []
    for icao_id, arpt_id, rwy_end_id, nlat, nlon in cur.fetchall():
        pt = cifp_rwy_thr.get((icao_id, rwy_end_id)) or cifp_rwy_thr.get((arpt_id, rwy_end_id))
        if not pt:
            continue
        dist_m = haversine_m(nlat, nlon, pt[0], pt[1])
        if dist_m > threshold_warn_m:
            anomalies.append((
                "CONFLICT",
                "RUNWAY_THRESHOLD_DISCREPANCY",
                f"{icao_id or arpt_id}:{rwy_end_id}",
                nasr_source_id,
                cifp_source_id,
                f"NASR vs CIFP runway threshold differs by {dist_m:.2f} m.",
                round(dist_m, 3),
            ))
    anomalies.sort(key=lambda x: (x[2], x[6] or 0.0))
    if anomalies:
        conn.executemany(
            """INSERT INTO data_anomalies (
                severity, category, entity_key, source_a, source_b, description, metric_value
            ) VALUES (?,?,?,?,?,?,?)""",
            anomalies,
        )
        conn.commit()
    return len(anomalies)


def compile_airac(
    airac_cycle: str,
    output_path: str | Path,
    *,
    nasr_zip: str | Path | None = None,
    cifp_zip: str | Path | None = None,
    airspace_shp_zip: str | Path | None = None,
    adds_boundary_json: str | Path | None = None,
    dof_zip: str | Path | None = None,
    min_obstacle_agl_ft: int = 0,
    deterministic: bool = True,
    validate: bool = True,
    write_manifest: bool = False,
    require_effective_date: bool = True,
) -> BuildReport:
    """Compile public US aeronautical archives into a deterministic OpenFlightNav SQLite DB.

    Atomic replacement guarantee:
      Builds into a temporary staging file, runs `validate_database()` before swapping
      (when `validate=True`), and atomically replaces `output_path` via `os.replace()`.
      Any compilation or validation failure cleans up the staging file and leaves an
      existing valid database at `output_path` completely untouched.
    """
    from openflightnav import __version__  # the package imports this module

    t_total_0 = time.perf_counter()
    cyc = cycle_from_id(airac_cycle)
    eff_start = cyc.effective_start_utc.isoformat()
    eff_end = cyc.effective_end_utc.isoformat()

    # Fail-closed embedded FAA effective date cross-validation & DOF currency extraction (AVN-07)
    verified_dates: dict[str, str] = {}
    if nasr_zip is not None:
        nasr_eff = extract_nasr_effective_date(nasr_zip)
        validate_archive_effective_date(
            "FAA NASR", cyc, nasr_eff, require_date=require_effective_date
        )
        if nasr_eff is not None:
            verified_dates["nasr_csv"] = nasr_eff.isoformat()
    if cifp_zip is not None:
        cifp_cyc, cifp_eff = extract_cifp_effective_info(cifp_zip)
        validate_archive_effective_date(
            "FAA CIFP",
            cyc,
            cifp_eff,
            found_cycle_id=cifp_cyc,
            require_date=require_effective_date,
        )
        if cifp_eff is not None:
            verified_dates["cifp"] = cifp_eff.isoformat()
    if airspace_shp_zip is not None:
        shp_eff = extract_airspace_shp_effective_date(airspace_shp_zip)
        if shp_eff is not None:
            validate_archive_effective_date(
                "FAA Class Airspace Shapefile", cyc, shp_eff, require_date=False
            )
            verified_dates["airspace_shp"] = shp_eff.isoformat()

    dof_currency_date: str | None = None
    if dof_zip is not None:
        parsed_dof_date = extract_dof_currency_date(dof_zip)
        if parsed_dof_date is None:
            if require_effective_date:
                raise ValueError(
                    "FAA DOF archive is missing a parseable CURRENCY DATE header (fail-closed)"
                )
            dof_currency_date = "UNKNOWN"
        else:
            dof_currency_date = parsed_dof_date.isoformat()

    out_p = Path(output_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    tmp_p = out_p.with_name(f".{out_p.name}.tmp.{os.getpid()}")
    if tmp_p.exists():
        tmp_p.unlink()

    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(str(tmp_p))
        conn.execute("PRAGMA page_size = 4096;")
        conn.execute("PRAGMA journal_mode = OFF;")
        conn.execute("PRAGMA synchronous = OFF;")
        conn.execute("PRAGMA temp_store = MEMORY;")
        conn.execute("PRAGMA cache_size = -131072;")

        timings: dict[str, float] = {}
        counts: dict[str, int] = {}
        sources_used: list[str] = []

        create_tables(conn)

        # 1. FAA NASR
        nasr_sid = f"FAA_NASR_{cyc.cycle_id}"
        if nasr_zip is not None:
            t0 = time.perf_counter()
            nasr_counts = ingest_nasr_zip(conn, nasr_zip, nasr_sid)
            timings["ingest_nasr"] = round(time.perf_counter() - t0, 4)
            counts.update(nasr_counts)
            _record_provenance(
                conn, nasr_sid, "FAA Aeronautical Information Services",
                "FAA NASR 28-Day Subscription CSV", cyc.cycle_id, eff_start, eff_end,
                LicenseClass.US_GOV_PUBLIC_DOMAIN,
                "U.S. Government public domain (17 U.S.C. § 105); non-operational research/planning use.",
                Path(nasr_zip), sum(nasr_counts.values()),
                "https://www.faa.gov/air_traffic/flight_info/aeronav/aero_data/NASR_Subscription/",
            )
            sources_used.append(nasr_sid)

        # 2. FAA CIFP (ARINC 424-18)
        cifp_sid = f"FAA_CIFP_{cyc.cycle_id}"
        cifp_rwy_thr: dict[tuple[str, str], tuple[float, float]] = {}
        cifp_ref_ctx = CifpReferenceContext()
        if cifp_zip is not None:
            t0 = time.perf_counter()
            cifp_counts, cifp_rwy_thr = ingest_cifp_zip(
                conn,
                cifp_zip,
                cifp_sid,
                include_cifp_controlled_airspace=(airspace_shp_zip is None),
                ref_context=cifp_ref_ctx,
            )
            timings["ingest_cifp"] = round(time.perf_counter() - t0, 4)
            counts.update(cifp_counts)
            _record_provenance(
                conn, cifp_sid, "FAA Aeronautical Information Services",
                "FAA Coded Instrument Flight Procedures (CIFP ARINC 424-18)",
                cyc.cycle_id, eff_start, eff_end,
                LicenseClass.US_GOV_PUBLIC_DOMAIN,
                "U.S. Government public domain (17 U.S.C. § 105); open parser; non-operational.",
                Path(cifp_zip), sum(cifp_counts.values()),
                "https://www.faa.gov/air_traffic/flight_info/aeronav/digital_products/cifp/",
            )
            sources_used.append(cifp_sid)

            # 2b. Independent WGS84 Procedure Geometry Reconstruction (Schema v2)
            t0 = time.perf_counter()
            pg_summary = build_procedure_geometries(
                conn,
                airac_cycle=cyc.cycle_id,
                source_id=cifp_sid,
                ref_context=cifp_ref_ctx,
                airac_epoch_utc=cyc.effective_start_utc,
            )
            timings["build_procedure_geometries"] = round(time.perf_counter() - t0, 4)
            counts["procedure_leg_geometries"] = pg_summary["procedure_leg_geometries"]

        # 3. FAA Class Airspace Shapefiles
        if airspace_shp_zip is not None:
            t0 = time.perf_counter()
            n_shp = ingest_class_airspace_shapefile_zip(conn, airspace_shp_zip, f"FAA_NASR_SHP_{cyc.cycle_id}")
            timings["ingest_airspace_shp"] = round(time.perf_counter() - t0, 4)
            counts["shapefile_airspace_volumes"] = n_shp
            _record_provenance(
                conn, f"FAA_NASR_SHP_{cyc.cycle_id}", "FAA Aeronautical Information Services",
                "FAA NASR Class Airspace Shapefiles", cyc.cycle_id, eff_start, eff_end,
                LicenseClass.US_GOV_PUBLIC_DOMAIN,
                "U.S. Government public domain (17 U.S.C. § 105).",
                Path(airspace_shp_zip), n_shp,
                "https://www.faa.gov/air_traffic/flight_info/aeronav/aero_data/NASR_Subscription/",
            )
            sources_used.append(f"FAA_NASR_SHP_{cyc.cycle_id}")

        # 4. Optional FAA ADDS Boundary Airspace (TRSAs / Part 93 SFRAs)
        if adds_boundary_json is not None:
            t0 = time.perf_counter()
            n_adds = ingest_adds_airspace_json(conn, adds_boundary_json, f"FAA_ADDS_BOUNDARY_{cyc.cycle_id}")
            timings["ingest_adds_boundary"] = round(time.perf_counter() - t0, 4)
            counts["adds_airspace_volumes"] = n_adds
            _record_provenance(
                conn, f"FAA_ADDS_BOUNDARY_{cyc.cycle_id}", "FAA Aeronautical Data Delivery Service (ADDS)",
                "FAA ADDS Boundary Airspace (TRSA/SFRA)", cyc.cycle_id, eff_start, eff_end,
                LicenseClass.US_GOV_PUBLIC_DOMAIN,
                "U.S. Government public domain (17 U.S.C. § 105).",
                Path(adds_boundary_json), n_adds,
                "https://adds-faa.opendata.arcgis.com/",
            )
            sources_used.append(f"FAA_ADDS_BOUNDARY_{cyc.cycle_id}")

        # 5. FAA Digital Obstacle File (DOF — rolling daily snapshot, stamped independently of AIRAC)
        if dof_zip is not None:
            t0 = time.perf_counter()
            if dof_currency_date and dof_currency_date != "UNKNOWN":
                dof_sid = f"FAA_DOF_{dof_currency_date.replace('-', '')}"
                dof_airac_tag = f"DOF_{dof_currency_date}"
                dof_eff_start = f"{dof_currency_date}T00:00:00+00:00"
            else:
                dof_sid = f"FAA_DOF_{cyc.cycle_id}"
                dof_airac_tag = "ROLLING_DAILY"
                dof_eff_start = "UNKNOWN"
            n_obs = ingest_dof_zip(conn, dof_zip, dof_sid, min_agl_ft=min_obstacle_agl_ft)
            timings["ingest_dof"] = round(time.perf_counter() - t0, 4)
            counts["obstacles"] = n_obs
            _record_provenance(
                conn, dof_sid, "FAA Aeronautical Information Services",
                "FAA Digital Obstacle File (DOF)", dof_airac_tag, dof_eff_start, "ROLLING_DAILY",
                LicenseClass.US_GOV_PUBLIC_DOMAIN,
                "U.S. Government public domain (17 U.S.C. § 105); rolling daily FAA DOF snapshot "
                "(DAILY_DOF_DAT.ZIP), tracked independently of 28-day AIRAC.",
                Path(dof_zip), n_obs,
                "https://www.faa.gov/air_traffic/flight_info/aeronav/digital_products/dof/",
            )
            sources_used.append(dof_sid)

        # 6. Bundled IAGA IGRF-14 Magnetic Field Model
        t0 = time.perf_counter()
        n_mag = _ingest_igrf14(conn, "IAGA_IGRF14")
        timings["ingest_igrf14"] = round(time.perf_counter() - t0, 4)
        counts["magnetic_model"] = n_mag
        _record_provenance(
            conn, "IAGA_IGRF14", "IAGA Working Group V-MOD / NOAA NCEI",
            "International Geomagnetic Reference Field (IGRF-14, 1900-2030)",
            cyc.cycle_id, "2025-01-01T00:00:00+00:00", "2030-01-01T00:00:00+00:00",
            LicenseClass.OPEN_SCIENTIFIC_PUBLIC,
            "Publicly distributed international scientific standard with attribution to IAGA V-MOD.",
            None, n_mag,
            "https://www.ngdc.noaa.gov/IAGA/vmod/igrf.html",
        )
        sources_used.append("IAGA_IGRF14")

        # 7. Cross-source validation (NASR vs CIFP runway landing thresholds)
        t0 = time.perf_counter()
        if nasr_zip is not None and cifp_zip is not None:
            _cross_validate_nasr_vs_cifp_runways(conn, cifp_rwy_thr, nasr_sid, cifp_sid)
        timings["cross_validate"] = round(time.perf_counter() - t0, 4)

        # 8. Build B-Tree indexes and 6 SQLite R-Tree virtual tables
        t0 = time.perf_counter()
        build_indexes_and_rtrees(conn)
        timings["build_indexes_and_rtrees"] = round(time.perf_counter() - t0, 4)

        # 9. Write deterministic build metadata
        total_airspace = conn.execute("SELECT COUNT(*) FROM airspace_volumes").fetchone()[0]
        counts["airspace_volumes_total"] = total_airspace
        anomaly_count = conn.execute("SELECT COUNT(*) FROM data_anomalies").fetchone()[0]

        meta = {
            "schema_version": SCHEMA_VERSION,
            "generator": "openflightnav",
            "generator_version": __version__,
            "airac_cycle": cyc.cycle_id,
            "effective_start_utc": eff_start,
            "effective_end_utc": eff_end,
            "deterministic_build": "true" if deterministic else "false",
            "operational_disclaimer": (
                "OpenFlightNav processes publicly available aeronautical data. It is not "
                "FAA-certified or approved as a primary IFR navigation database. Users and "
                "integrating applications are responsible for determining its suitability for "
                "their intended use."
            ),
            "sources": json.dumps(sorted(sources_used)),
        }
        if verified_dates:
            meta["embedded_effective_dates"] = json.dumps(verified_dates, sort_keys=True)
        if dof_currency_date is not None:
            meta["dof_currency_date"] = dof_currency_date
            meta["dof_source_cadence"] = "DAILY_ROLLING"
        conn.executemany(
            "INSERT INTO build_metadata (key, value) VALUES (?, ?)",
            sorted(meta.items()),
        )
        conn.commit()
        conn.execute("ANALYZE;")
        conn.commit()
        conn.close()
        conn = None

        # Pre-swap validation gate: NEVER overwrite a valid DB with an invalid build!
        if validate:
            t0 = time.perf_counter()
            val = validate_database(tmp_p)
            timings["validate"] = round(time.perf_counter() - t0, 4)
            if not val.passed:
                raise ValueError(
                    f"Pre-swap database validation failed ({val.checks_failed} errors): {val.errors}"
                )

        # Atomic swap onto destination path
        os.replace(tmp_p, out_p)
    except Exception:
        if conn is not None:
            conn.close()
        if tmp_p.exists():
            tmp_p.unlink()
        raise

    digest, crc = _hash_file(out_p)
    timings["total"] = round(time.perf_counter() - t_total_0, 4)
    total_rows = sum(
        v for k, v in counts.items()
        if k not in ("cifp_airspace_volumes", "shapefile_airspace_volumes", "adds_airspace_volumes")
    )

    report = BuildReport(
        airac_cycle=cyc.cycle_id,
        output_path=str(out_p),
        sha256=digest,
        crc32_hex=f"0x{crc:08x}",
        size_bytes=out_p.stat().st_size,
        total_rows=total_rows,
        table_counts=counts,
        timings_sec=timings,
        anomaly_count=anomaly_count,
        provenance_sources=sorted(sources_used),
        dof_currency_date=dof_currency_date,
        verified_effective_dates=verified_dates,
    )

    if write_manifest:
        sha_path = out_p.with_name(f"{out_p.name}.sha256")
        sha_path.write_text(f"{digest}  {out_p.name}\n", encoding="utf-8")
        man_path = out_p.with_name(f"{out_p.stem}.manifest.json")
        man_path.write_text(json.dumps(asdict(report), indent=2), encoding="utf-8")

    return report
