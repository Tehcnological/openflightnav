"""Command-line interface (`ofn`) for OpenFlightNav."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from openflightnav.airac import cycle_for_date, cycle_from_id
from openflightnav.compiler.downloader import FaaDownloader, faa_urls_for_cycle
from openflightnav.compiler.pipeline import compile_airac
from openflightnav.database import NavDatabase
from openflightnav.magnetic import IGRFModel
from openflightnav.procedures import export_procedure_geojson
from openflightnav.validation import validate_database


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="ofn",
        description="OpenFlightNav CLI — Open-source aeronautical data SDK and FAA SQLite compiler.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    # airac
    p_airac = sub.add_parser("airac", help="Inspect AIRAC cycle dates and official FAA URLs.")
    p_airac.add_argument("--cycle", help="4-digit AIRAC ID (e.g. 2601). Defaults to current UTC date.")
    p_airac.add_argument("--date", help="ISO date YYYY-MM-DD to resolve to its active AIRAC cycle.")

    # fetch
    p_fetch = sub.add_parser("fetch", help="Download official free FAA archives for an AIRAC cycle.")
    p_fetch.add_argument("--cycle", required=True, help="4-digit AIRAC cycle ID (e.g. 2613)")
    p_fetch.add_argument("--cache-dir", required=True, help="Directory to store downloaded ZIPs & manifest")
    p_fetch.add_argument("--force", action="store_true", help="Re-download even if cached")

    # compile
    p_comp = sub.add_parser("compile", help="Compile public FAA archives into a deterministic SQLite DB.")
    p_comp.add_argument("--cycle", required=True, help="4-digit AIRAC cycle ID (e.g. 2601)")
    p_comp.add_argument("--output", required=True, help="Output SQLite file path")
    p_comp.add_argument("--nasr", help="Path to FAA NASR CSV ZIP")
    p_comp.add_argument("--cifp", help="Path to FAA CIFP ZIP")
    p_comp.add_argument("--airspace-shp", help="Path to FAA Class Airspace Shapefiles ZIP")
    p_comp.add_argument("--adds-boundary", help="Optional path to FAA ADDS Boundary Airspace JSON")
    p_comp.add_argument("--dof", help="Path to FAA DOF ZIP")
    p_comp.add_argument("--min-agl", type=int, default=0, help="Optional minimum obstacle AGL ft filter")
    p_comp.add_argument(
        "--write-manifest",
        action="store_true",
        help="Write companion .sha256 and .manifest.json sidecar files atomically after validation",
    )
    p_comp.add_argument(
        "--allow-missing-effective-date",
        action="store_true",
        help="Allow synthetic/test archives lacking embedded FAA effective dates (disables fail-closed check)",
    )

    # validate
    p_val = sub.add_parser("validate", help="Run strict schema, R-Tree, coordinate, and IGRF validation.")
    p_val.add_argument("db", help="Path to compiled OpenFlightNav SQLite database")

    # query
    p_q = sub.add_parser("query", help="Query an offline OpenFlightNav database.")
    p_q.add_argument("db", help="Path to compiled SQLite database")
    p_q.add_argument("--airport", help="Lookup airport + runways + frequencies by ICAO/LID")
    p_q.add_argument("--near", nargs=2, type=float, metavar=("LAT", "LON"), help="Nearby spatial lookup")
    p_q.add_argument("--radius-nm", type=float, default=15.0)
    p_q.add_argument("--alt-ft", type=float, default=None, help="Optional MSL altitude for airspace check")

    # magvar
    p_mag = sub.add_parser("magvar", help="Compute offline IAGA IGRF-14 magnetic declination.")
    p_mag.add_argument("lat", type=float)
    p_mag.add_argument("lon", type=float)
    p_mag.add_argument("--alt-km", type=float, default=0.0)
    p_mag.add_argument("--year", type=float, default=2026.0)

    # export-geojson
    p_geo = sub.add_parser("export-geojson", help="Export a regional GeoJSON FeatureCollection.")
    p_geo.add_argument("db", help="Path to compiled SQLite database")
    p_geo.add_argument("lat", type=float)
    p_geo.add_argument("lon", type=float)
    p_geo.add_argument("--radius-nm", type=float, default=25.0)
    p_geo.add_argument("--output", required=True, help="Output .geojson path")

    # export-procedures
    p_proc = sub.add_parser("export-procedures", help="Export airport instrument procedure geometry GeoJSON.")
    p_proc.add_argument("db", help="Path to compiled SQLite database")
    p_proc.add_argument("--airport", required=True, help="ICAO/FAA airport identifier (e.g. KDEN)")
    p_proc.add_argument("--type", dest="proc_type", choices=["SID", "STAR", "IAP"], default=None)
    p_proc.add_argument("--proc-id", default=None, help="Optional specific procedure ID")
    p_proc.add_argument("--include-3d-z", action="store_true", help="Attach altitude Z coordinates (meters)")
    p_proc.add_argument(
        "--include-display-approximations",
        action="store_true",
        help="Opt-in separate display approximations layer for conditional legs",
    )
    p_proc.add_argument("--output", required=True, help="Output .geojson path")

    args = parser.parse_args(argv)

    if args.cmd == "airac":
        if args.cycle:
            cyc = cycle_from_id(args.cycle)
        elif args.date:
            cyc = cycle_for_date(datetime.fromisoformat(args.date).date())
        else:
            cyc = cycle_for_date(datetime.now(timezone.utc))
        out = {
            "cycle_id": cyc.cycle_id,
            "effective_start_utc": cyc.effective_start_utc.isoformat(),
            "effective_end_utc": cyc.effective_end_utc.isoformat(),
            "faa_urls": faa_urls_for_cycle(cyc),
        }
        print(json.dumps(out, indent=2))
        return 0

    if args.cmd == "fetch":
        dl = FaaDownloader(args.cache_dir)
        manifest = dl.fetch_cycle(args.cycle, force=args.force)
        print(json.dumps(manifest, indent=2))
        return 0

    if args.cmd == "compile":
        rep = compile_airac(
            args.cycle,
            args.output,
            nasr_zip=args.nasr,
            cifp_zip=args.cifp,
            airspace_shp_zip=args.airspace_shp,
            adds_boundary_json=args.adds_boundary,
            dof_zip=args.dof,
            min_obstacle_agl_ft=args.min_agl,
            write_manifest=args.write_manifest,
            require_effective_date=not args.allow_missing_effective_date,
        )
        print(json.dumps(asdict(rep), indent=2))
        return 0

    if args.cmd == "validate":
        res = validate_database(args.db)
        print(json.dumps(asdict(res), indent=2))
        return 0 if res.passed else 1

    if args.cmd == "query":
        with NavDatabase(args.db) as db:
            if args.airport:
                apt = db.get_airport(args.airport)
                if not apt:
                    print(json.dumps({"error": f"Airport {args.airport!r} not found"}))
                    return 1
                payload = {
                    "airport": asdict(apt),
                    "runway_ends": [asdict(e) for e in db.get_runway_ends(args.airport)],
                    "frequencies": [asdict(f) for f in db.get_frequencies(args.airport)[:20]],
                    "fas_block_count": len(db.get_fas_blocks(apt.ident)),
                }
                print(json.dumps(payload, indent=2, default=str))
                return 0
            if args.near:
                lat, lon = args.near
                payload = {
                    "airac_cycle": db.airac_cycle,
                    "airports": [asdict(a) for a in db.nearby_airports(lat, lon, args.radius_nm, limit=10)],
                    "airspace_at_point": [
                        {
                            "class": v.airspace_class,
                            "kind": v.airspace_kind,
                            "name": v.name,
                            "lower": f"{v.lower_ft} {v.lower_ref}",
                            "upper": f"{v.upper_ft} {v.upper_ref}",
                        }
                        for v in db.airspace_at_point(lat, lon, alt_ft_msl=args.alt_ft)
                    ],
                    "navaids": [asdict(n) for n in db.nearby_navaids(lat, lon, args.radius_nm, limit=10)],
                }
                print(json.dumps(payload, indent=2, default=str))
                return 0
        parser.error("Specify --airport or --near LAT LON")

    if args.cmd == "magvar":
        mf = IGRFModel().evaluate(args.lat, args.lon, alt_km=args.alt_km, when=args.year)
        print(json.dumps(asdict(mf), indent=2, default=str))
        return 0

    if args.cmd == "export-geojson":
        with NavDatabase(args.db) as db:
            gj = db.export_region_geojson(args.lat, args.lon, radius_nm=args.radius_nm)
        Path(args.output).write_text(json.dumps(gj, indent=2), encoding="utf-8")
        print(f"Exported {len(gj['features'])} GeoJSON features to {args.output}")
        return 0

    if args.cmd == "export-procedures":
        with NavDatabase(args.db) as db:
            gj = export_procedure_geojson(
                db,
                args.airport,
                proc_type=args.proc_type,
                proc_id=args.proc_id,
                include_3d_z=args.include_3d_z,
                include_display_approximations=args.include_display_approximations,
            )
        Path(args.output).write_text(json.dumps(gj, indent=2), encoding="utf-8")
        print(f"Exported {len(gj['features'])} procedure features to {args.output}")
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
