# OpenFlightNav

A free, vendor-neutral Python SDK and deterministic SQLite compiler for authoritative public aeronautical data.

> **Scope Notice:** OpenFlightNav processes publicly available aeronautical data. It is not FAA-certified or approved as a primary IFR navigation database. Users and integrating applications are responsible for determining its suitability for their intended use.

## What It Provides

OpenFlightNav compiles official U.S. FAA aeronautical archives into a single, deterministic, offline **SQLite 3 + R-Tree** database (`Schema v1`) with record-level provenance, explicit conflict logging, and sub-5 ms spatial queries—requiring **zero native GIS dependencies** (pure Python 3.10+ stdlib; optional `numpy` for tensor exports).

- **Airports & Runway Geometry:** Physical and displaced thresholds, true headings, Left/Right traffic-pattern chirality, parallel/intersecting runway topology, 4-corner WGS84 runway surface polygons, frequencies (`FRQ`, `AWOS`, `ATC_ATIS`, CTAF/UNICOM), and Chart Supplement remarks (FAA NASR).
- **Navigation Aids, Waypoints, Airways & Procedures:** VHF/NDB navaids, enroute/terminal fixes, Victor/Jet/RNAV airways, SID/STAR/IAP procedure legs with path terminators, altitude/speed constraints, missed-approach flags, resolved fix coordinates, and WAAS SBAS FAS blocks (FAA CIFP ARINC 424-18).
- **3D Airspace:** Pure-Python ESRI Shapefile (`Polygon` & `MultiPolygon`) Class B/C/D/E boundaries, CIFP Special-Use Airspace, and optional FAA ADDS TRSA/SFRA layers with exact point-in-polygon and MSL altitude queries.
- **Obstacles:** Deduplicated all-altitude U.S. obstacles (~625k+) with FAA OE/AAA study numbers (FAA DOF).
- **Magnetic Field Model:** Offline **IAGA IGRF-14** (`N=13`, 1900–2030) spherical harmonic evaluator. *(Models Earth's main core field; omits local crustal magnetic anomalies and compass deviation.)*
- **Offline Terrain:** Bilinear `.hgt` (NASA SRTM / USGS 3DEP) tile sampler that explicitly reports `DataQuality.MISSING` when local tiles are absent.
- **Versioned AIRAC Snapshots:** `AiracCatalog` resolves historical UTC timestamps to the exact active 28-day AIRAC cycle and flags stale or out-of-window queries explicitly.
- **Atomic Compilation:** Stages builds to temporary files, runs schema/R-Tree/bounds validation before swapping, and uses atomic `os.replace()` so a failed update never overwrites a valid database.

## Supported Data Sources

| Dataset | Authority | License / Legal Status | Cadence |
|---|---|---|---|
| FAA NASR 28-Day Subscription CSV | FAA AIS | U.S. Gov Public Domain (`17 U.S.C. § 105`) | 28-day AIRAC |
| FAA CIFP (ARINC 424-18) | FAA AIS | U.S. Gov Public Domain (`17 U.S.C. § 105`) | 28-day AIRAC |
| FAA Class Airspace Shapefiles & ADDS | FAA AIS / ADDS | U.S. Gov Public Domain (`17 U.S.C. § 105`) | 28-day AIRAC |
| FAA Digital Obstacle File (DOF) | FAA AIS | U.S. Gov Public Domain (`17 U.S.C. § 105`) | 56-day / Daily |
| IGRF-14 Coefficients *(bundled)* | IAGA V-MOD / NOAA NCEI | Open Scientific Public Model | 5-year epoch |
| SRTM / USGS 3DEP `.hgt` *(optional)* | NASA / USGS | U.S. Gov Public Domain (`17 U.S.C. § 105`) | Static |

See [`docs/DATA_PROVENANCE_AND_LICENSING.md`](docs/DATA_PROVENANCE_AND_LICENSING.md) for full redistribution rules, excluded commercial/restricted sources, and the optional international expansion roadmap.

## Installation

```bash
# Core SDK (pure Python stdlib, zero external dependencies)
pip install openflightnav-*.whl

# Editable install with ML tensor support (numpy) and dev tools
pip install -e ".[ml,dev]"
```

*(Precompiled, validated FAA AIRAC SQLite snapshots are also published as `.sqlite.gz` assets with SHA-256 checksums on [GitHub Releases](https://github.com/Tehcnological/openflightnav/releases).)*

## Quick Start

### Command Line (`ofn`)

```bash
# Resolve active AIRAC window and official FAA archive URLs
ofn airac --cycle 2613

# Download official FAA public archives with SHA-256 manifest
ofn fetch --cycle 2613 --cache-dir cache/raw

# Compile a deterministic, pre-validated SQLite + R-Tree database
ofn compile --cycle 2613 \
  --nasr cache/raw/2613_nasr_csv.zip \
  --cifp cache/raw/2613_cifp.zip \
  --airspace-shp cache/raw/2613_airspace_shp.zip \
  --dof cache/raw/2613_dof_current.zip \
  --write-manifest \
  --output cache/out/openflightnav_2613.sqlite

# Query offline or export a GeoJSON region bundle
ofn query cache/out/openflightnav_2613.sqlite --airport KDVT
ofn magvar 33.6883 -112.0826 --year 2026.0
ofn export-geojson cache/out/openflightnav_2613.sqlite 33.6883 -112.0826 --radius-nm 25 --output phx.geojson
```

### Python SDK

```python
from datetime import datetime, timezone
from openflightnav import AiracCatalog, NavDatabase

with NavDatabase("cache/out/openflightnav_2613.sqlite") as db:
    apt = db.get_airport("KDVT")
    runway_ends = db.get_runway_ends("KDVT")
    airspace = db.airspace_at_point(33.6883, -112.0826, alt_ft_msl=2500.0)
    obstacles = db.nearby_obstacles(33.6883, -112.0826, radius_nm=5.0, min_agl_ft=200)
    mag = db.magnetic_field(33.6883, -112.0826, when=datetime(2026, 12, 26, tzinfo=timezone.utc))

# Historically aligned multi-cycle queries (raises KeyError on missing cycle unless opted in)
with AiracCatalog("cache/out") as catalog:
    db_hist, currency = catalog.for_timestamp(datetime(2026, 2, 1, 18, 0, tzinfo=timezone.utc))
```

## Measured Performance (Full U.S. FAA AIRAC 2601)

Single-threaded Python 3.11 on Windows 11 ([`benchmarks/benchmark_2601.json`](benchmarks/benchmark_2601.json)):

| Metric | Result |
|---|---|
| **Compiled Records** | **1,148,961** (`19,667` airports, `40,463` runway ends, `201,795` procedure legs, `4,892` WAAS FAS blocks, `7,129` airspace volumes, `625,378` obstacles) |
| **Build Time & Determinism** | **57.7 s** end-to-end (including pre-swap validation) · Byte-for-byte identical `SHA-256` verified across repeat builds · `0` validation warnings |
| **Storage Footprint** | **438.6 MB** uncompressed SQLite → **127.4 MB** zlib-6 (`3.44×`) |
| **Median Offline Query Latency** | Airports (25 NM): **1.7 ms** · Runway Ends (10 NM): **0.8 ms** · Point-in-Airspace: **5.6 ms** · Obstacles (5 NM): **3.3 ms** · IGRF-14: **0.37 ms** |

## Documentation

- **Architecture & Schema v1:** [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)
- **Python API & CLI Reference:** [`docs/API_REFERENCE.md`](docs/API_REFERENCE.md)
- **Data Provenance & Licensing:** [`docs/DATA_PROVENANCE_AND_LICENSING.md`](docs/DATA_PROVENANCE_AND_LICENSING.md)
- **Downstream Integration Guides & Examples:** [`docs/integrations/sightline.md`](docs/integrations/sightline.md), [`examples/`](examples/)
- **Release Readiness & Validation Log:** [`docs/RELEASE_READINESS.md`](docs/RELEASE_READINESS.md)

## Research Archive

An independent empirical audit comparing public FAA datasets against commercial aviation databases is preserved separately in [`docs/research-audit/`](docs/research-audit/) (aggregate statistics and methodology only; no proprietary database files are included).

## License

Licensed under the **Apache License, Version 2.0** ([`LICENSE`](LICENSE)). Third-party scientific and public-domain data attributions are listed in [`NOTICE`](NOTICE).
