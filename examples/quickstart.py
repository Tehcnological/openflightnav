"""Quickstart example: offline spatial queries, procedures, airspace, and IGRF-14."""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

from openflightnav import NavDatabase


def main() -> None:
    db_path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("cache/out/openflightnav_2601.sqlite")
    with NavDatabase(db_path) as db:
        print(f"Loaded AIRAC {db.airac_cycle} ({db.effective_start_utc} -> {db.effective_end_utc})")
        kdvt = db.get_airport("KDVT")
        if kdvt:
            print(f"Airport: {kdvt.ident} — {kdvt.name} ({kdvt.lat_deg:.5f}, {kdvt.lon_deg:.5f}, {kdvt.elev_ft_msl} ft)")
            print(f"  Runway ends: {[e.rwy_end_id for e in db.get_runway_ends('KDVT')]}")
            print(f"  Airspace @ 2500 ft MSL: {[v.name for v in db.airspace_at_point(kdvt.lat_deg, kdvt.lon_deg, 2500.0)]}")
            mag = db.magnetic_field(kdvt.lat_deg, kdvt.lon_deg, when=datetime(2026, 2, 1, tzinfo=timezone.utc))
            print(f"  IGRF-14 Declination: {mag.declination_deg:+.2f} deg ({mag.model_version})")


if __name__ == "__main__":
    main()
