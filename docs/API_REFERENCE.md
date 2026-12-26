# OpenFlightNav API & CLI Reference

> **Scope & Currency Notice:** OpenFlightNav processes publicly available aeronautical data. It is not FAA-certified or approved as a primary IFR navigation database. Users and integrating applications are responsible for determining its suitability for their intended use. All compiled databases carry `build_metadata.operational_disclaimer` and explicit `[effective_start_utc, effective_end_utc)` AIRAC validity windows; call `db.currency()` or use `AiracCatalog.for_timestamp()` to detect expired or out-of-window data.

## Python SDK

### Compilation & Validation

```python
from openflightnav import compile_airac, validate_database

report = compile_airac(
    "2613",
    "cache/out/openflightnav_2613.sqlite",
    nasr_zip="24_Dec_2026_CSV.zip",
    cifp_zip="CIFP_261224.zip",
    airspace_shp_zip="class_airspace_shape_files_2026-12-24.zip",
    dof_zip="DOF_261122.zip",
    validate=True,        # pre-swap validation gate (default True)
    write_manifest=True,  # writes .sha256 and .manifest.json sidecars
)
val = validate_database(report.output_path)
assert val.passed
```

### Offline Spatial Queries (`NavDatabase`)

```python
from datetime import datetime, timezone
from openflightnav import NavDatabase, SrtmHgtTerrainProvider

terrain = SrtmHgtTerrainProvider(None)  # or pass directory of .hgt SRTM/3DEP tiles
with NavDatabase("cache/out/openflightnav_2613.sqlite", terrain_provider=terrain) as db:
    currency = db.currency()
    provenance = db.provenance()
    anomalies = db.anomalies()

    apt = db.get_airport("KDVT")
    ends = db.get_runway_ends("KDVT")
    freqs = db.get_frequencies("KDVT")
    iaps = db.get_procedures("KDEN", proc_type="IAP")
    fas = db.get_fas_blocks("KDEN")
    airway = db.get_airway("V4")

    near_apts = db.nearby_airports(33.6883, -112.0826, radius_nm=25.0, public_only=True)
    asp = db.airspace_at_point(33.6883, -112.0826, alt_ft_msl=2500.0)
    obs = db.nearby_obstacles(33.6883, -112.0826, radius_nm=5.0, min_agl_ft=200)
    mag = db.magnetic_field(33.6883, -112.0826, when=datetime(2026, 12, 26, tzinfo=timezone.utc))
    elev = db.terrain_elevation(33.6883, -112.0826)  # DataQuality.MISSING if no tiles
    geojson = db.export_region_geojson(33.6883, -112.0826, radius_nm=25.0)
```

### Historical Multi-Cycle Queries (`AiracCatalog`)

```python
from datetime import datetime, timezone
from openflightnav import AiracCatalog

with AiracCatalog("cache/out") as catalog:
    # Exact active AIRAC cycle -> CurrencyStatus.CURRENT
    db, assessment = catalog.for_timestamp(datetime(2026, 2, 1, 18, 0, tzinfo=timezone.utc))

    # Out-of-window timestamp raises KeyError unless explicitly opted in:
    db_fb, stale = catalog.for_timestamp(
        datetime(2025, 7, 4, 12, 0, tzinfo=timezone.utc),
        allow_stale_fallback=True,
    )
```

### Units & Coordinate Conventions

- **Horizontal coordinates:** WGS84 decimal degrees (`lat_deg` in `[-90, 90]`, `lon_deg` in `[-180, 180]`); GeoJSON polygons use standard `[lon, lat]` order.
- **Distances & speeds:** Nautical miles (`NM`) for search radii (`1 NM = 1852 m`), feet (`ft`) for runway dimensions and altitudes (`1 ft = 0.3048 m`), knots (`kt`) for speeds.
- **Angles & magnetic variation:** True degrees `[0, 360)` for headings/bearings; magnetic variation/declination is **East positive** (`+deg` East, `-deg` West).
- **Antimeridian:** Spatial R-Tree queries automatically split bounding boxes crossing `±180°` longitude.

## Command-Line Interface (`ofn`)

| Command | Purpose |
|---|---|
| `ofn airac [--cycle 2613 \| --date 2026-12-26]` | Print AIRAC UTC effective window and official FAA download URLs. |
| `ofn fetch --cycle 2613 --cache-dir cache/raw` | Atomically download official FAA archives and write a SHA-256 manifest. |
| `ofn compile --cycle 2613 --nasr ... --cifp ... --airspace-shp ... --dof ... [--write-manifest] --output out.sqlite` | Atomically compile and pre-validate a deterministic SQLite + R-Tree database. |
| `ofn validate out.sqlite` | Run SQLite integrity, schema, R-Tree parity, coordinate, provenance, and IGRF-14 checks. |
| `ofn query out.sqlite --airport KDVT` | Inspect airport metadata, runway ends, frequencies, and WAAS FAS count. |
| `ofn query out.sqlite --near 33.6883 -112.0826 --radius-nm 15 [--alt-ft 2500]` | Spatial lookup of nearby airports, navaids, and containing airspace. |
| `ofn magvar 33.6883 -112.0826 --year 2026.0` | Offline IAGA IGRF-14 magnetic field evaluation. |
| `ofn export-geojson out.sqlite 33.6883 -112.0826 --radius-nm 25 --output phx.geojson` | Export a regional GeoJSON FeatureCollection. |
