"""WebGlass integration demo: export compact GeoJSON region bundle."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from openflightnav import NavDatabase


def main() -> None:
    db_path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("cache/out/openflightnav_2601.sqlite")
    out_path = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("cache/out/phoenix_25nm.geojson")
    with NavDatabase(db_path) as db:
        bundle = db.export_region_geojson(33.6883, -112.0826, radius_nm=25.0)
    out_path.write_text(json.dumps(bundle, separators=(",", ":")), encoding="utf-8")
    print(f"Exported {len(bundle['features'])} features ({out_path.stat().st_size:,} bytes) -> {out_path}")


if __name__ == "__main__":
    main()
