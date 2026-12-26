"""Reproducible performance & storage benchmark suite for OpenFlightNav."""

from __future__ import annotations

import json
import os
import platform
import statistics
import sys
import time
import zlib
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

import psutil

from openflightnav import NavDatabase, SightLineAdapter, compile_airac, validate_database


def run_benchmark(
    cycle_id: str,
    out_db: Path,
    *,
    nasr_zip: Path,
    cifp_zip: Path,
    airspace_shp_zip: Path,
    dof_zip: Path,
    adds_boundary_json: Path | None = None,
) -> dict:
    proc = psutil.Process(os.getpid())
    rss_before = proc.memory_info().rss

    # 1. Deterministic compilation benchmark (run twice to verify byte-for-byte SHA-256)
    rep1 = compile_airac(
        cycle_id,
        out_db,
        nasr_zip=nasr_zip,
        cifp_zip=cifp_zip,
        airspace_shp_zip=airspace_shp_zip,
        adds_boundary_json=adds_boundary_json,
        dof_zip=dof_zip,
    )
    rss_after = proc.memory_info().rss

    out_db_verify = out_db.with_suffix(".verify.sqlite")
    rep2 = compile_airac(
        cycle_id,
        out_db_verify,
        nasr_zip=nasr_zip,
        cifp_zip=cifp_zip,
        airspace_shp_zip=airspace_shp_zip,
        adds_boundary_json=adds_boundary_json,
        dof_zip=dof_zip,
    )
    deterministic_sha_match = rep1.sha256 == rep2.sha256
    out_db_verify.unlink(missing_ok=True)

    # 2. Compression benchmark (zlib level 6)
    t_z0 = time.perf_counter()
    raw_bytes = out_db.read_bytes()
    comp_bytes = zlib.compress(raw_bytes, level=6)
    t_zlib = round(time.perf_counter() - t_z0, 4)

    # 3. Validation benchmark
    t_v0 = time.perf_counter()
    val = validate_database(out_db)
    t_val = round(time.perf_counter() - t_v0, 4)

    # 4. Spatial & SightLine ML context query latency benchmark (50 iterations each)
    pts = [
        ("KDVT_PHX", 33.6883, -112.0826, 2500.0, 268.0),
        ("KDEN_DEN", 39.8617, -104.6732, 7000.0, 170.0),
        ("KSEA_SEA", 47.4490, -122.3093, 3000.0, 340.0),
        ("KJFK_NYC", 40.6399, -73.7787, 2000.0, 220.0),
        ("PANC_ANC", 61.1741, -149.9981, 1800.0, 330.0),
    ]
    q_latencies_ms: dict[str, list[float]] = {
        "nearby_airports_25nm": [],
        "nearby_runway_ends_10nm": [],
        "airspace_at_point": [],
        "nearby_obstacles_5nm": [],
        "igrf14_evaluate": [],
        "sightline_context_and_graph": [],
    }
    ts = datetime(2026, 2, 1, 18, 0, tzinfo=timezone.utc)
    with NavDatabase(out_db) as db:
        adapter = SightLineAdapter(db)
        # Warmup
        db.nearby_airports(33.6883, -112.0826, 25.0)
        for _ in range(10):
            for _, lat, lon, alt, trk in pts:
                t0 = time.perf_counter()
                db.nearby_airports(lat, lon, 25.0)
                q_latencies_ms["nearby_airports_25nm"].append((time.perf_counter() - t0) * 1000.0)

                t0 = time.perf_counter()
                db.nearby_runway_ends(lat, lon, 10.0)
                q_latencies_ms["nearby_runway_ends_10nm"].append((time.perf_counter() - t0) * 1000.0)

                t0 = time.perf_counter()
                db.airspace_at_point(lat, lon, alt_ft_msl=alt)
                q_latencies_ms["airspace_at_point"].append((time.perf_counter() - t0) * 1000.0)

                t0 = time.perf_counter()
                db.nearby_obstacles(lat, lon, 5.0, min_agl_ft=100)
                q_latencies_ms["nearby_obstacles_5nm"].append((time.perf_counter() - t0) * 1000.0)

                t0 = time.perf_counter()
                db.magnetic_field(lat, lon, when=ts)
                q_latencies_ms["igrf14_evaluate"].append((time.perf_counter() - t0) * 1000.0)

                t0 = time.perf_counter()
                ctx = adapter.query_track_context(
                    lat, lon, alt, trk, 105.0, ts,
                    wind_dir_deg=250.0, wind_speed_kt=10.0, allow_stale_fallback=True,
                )
                adapter.build_context_graph(ctx)
                q_latencies_ms["sightline_context_and_graph"].append((time.perf_counter() - t0) * 1000.0)

    latency_summary = {}
    for k, vals in q_latencies_ms.items():
        sv = sorted(vals)
        latency_summary[k] = {
            "n": len(sv),
            "median_ms": round(statistics.median(sv), 3),
            "p95_ms": round(sv[int(0.95 * (len(sv) - 1))], 3),
            "max_ms": round(sv[-1], 3),
        }

    return {
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "cpu_count": os.cpu_count(),
        },
        "build_report": asdict(rep1),
        "deterministic_sha256_verified": deterministic_sha_match,
        "storage": {
            "sqlite_bytes": len(raw_bytes),
            "sqlite_mb": round(len(raw_bytes) / (1024 * 1024), 2),
            "zlib6_bytes": len(comp_bytes),
            "zlib6_mb": round(len(comp_bytes) / (1024 * 1024), 2),
            "compression_ratio": round(len(raw_bytes) / len(comp_bytes), 2),
            "zlib6_time_sec": t_zlib,
            "rss_delta_mb": round(max(0, rss_after - rss_before) / (1024 * 1024), 2),
            "rss_after_mb": round(rss_after / (1024 * 1024), 2),
        },
        "validation": {
            "passed": val.passed,
            "checks_passed": val.checks_passed,
            "checks_failed": val.checks_failed,
            "warnings": val.warnings,
            "time_sec": t_val,
        },
        "query_latency_ms": latency_summary,
    }


def main() -> None:
    if len(sys.argv) < 7:
        print(
            "Usage: run_benchmarks.py <cycle> <out_db> <nasr_zip> <cifp_zip> <airspace_shp_zip> <dof_zip> [adds_json] [out_json]"
        )
        sys.exit(2)
    cycle = sys.argv[1]
    out_db = Path(sys.argv[2])
    nasr = Path(sys.argv[3])
    cifp = Path(sys.argv[4])
    shp = Path(sys.argv[5])
    dof = Path(sys.argv[6])
    adds = Path(sys.argv[7]) if len(sys.argv) > 7 and sys.argv[7] != "-" else None
    out_json = Path(sys.argv[8]) if len(sys.argv) > 8 else None

    res = run_benchmark(
        cycle, out_db, nasr_zip=nasr, cifp_zip=cifp, airspace_shp_zip=shp, dof_zip=dof, adds_boundary_json=adds
    )
    txt = json.dumps(res, indent=2)
    if out_json:
        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(txt, encoding="utf-8")
    print(txt)


if __name__ == "__main__":
    main()
