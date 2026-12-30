# OpenFlightNav Architecture & Schema v1

## Design Principles

1. **Vendor-Neutral Storage:** Each AIRAC cycle compiles to a single offline **SQLite 3** file with built-in **R-Tree** spatial virtual tables. Any language with a SQLite driver—including browser WASM via `wa-sqlite`—can query the same file directly.
2. **Pure-Python Core:** The SDK uses Python 3.10+ stdlib only (`sqlite3`, `struct`, `csv`, `zipfile`, `zlib`, `json`, `math`, `hashlib`), including a pure-Python ESRI Shapefile (`.shp`/`.dbf`) Polygon/MultiPolygon parser and an **IAGA IGRF-14** degree-13 spherical harmonic evaluator. `numpy` is optional (`openflightnav[ml]`).
3. **Deterministic, Atomic Builds:** All rows are canonically sorted prior to bulk insert. `compile_airac()` writes to a temporary staging file, runs `validate_database()` prior to commit, and atomically swaps via `os.replace()`—a failed build never clobbers an existing valid database.
4. **Explicit Provenance, Currency & Uncertainty:** Every domain row joins to `source_provenance` via `source_id`. Cross-source discrepancies (such as NASR vs. CIFP landing threshold differences `> 5 m`) are logged in `data_anomalies`. Missing terrain tiles return `DataQuality.MISSING` instead of fabricating `0.0 ft`.
5. **Licensing Isolation:** Default builds ingest only U.S. Government public-domain sources (`17 U.S.C. § 105`) and public-domain IAGA IGRF-14. Non-federal datasets with share-alike (`ODbL`) or non-commercial (`CC BY-NC`) terms are excluded from core builds.

## Pipeline Dataflow

```mermaid
flowchart LR
    NASR["FAA NASR CSV"] --> COMP["openflightnav.compiler"]
    CIFP["FAA CIFP ARINC 424-18"] --> COMP
    SHP["FAA Airspace Shapefiles / ADDS"] --> COMP
    DOF["FAA DOF Obstacles"] --> COMP
    IGRF["IAGA IGRF-14 (Bundled)"] --> COMP

    COMP --> TMP["Staging .tmp SQLite"]
    TMP --> VAL["validate_database()"]
    VAL -->|Pass: os.replace| DB["openflightnav_<AIRAC>.sqlite"]
    DB --> SDK["NavDatabase / AiracCatalog / CLI"]
    SDK --> GEO["GeoJSON / SQLite Interop"]
    SDK --> ML["Optional ML Context Encoders"]
```

## SQLite Schema v1 (`SCHEMA_VERSION = "1.0.0"`)

| Table | Content | Spatial Index |
|---|---|---|
| `build_metadata` | `schema_version`, `generator_version` (0.2.1 on; caches of query results should key on it), `airac_cycle`, `effective_start_utc`, `effective_end_utc`, `operational_disclaimer` | — |
| `source_provenance` | Authority, AIRAC window, `license_class`, source file name, `sha256`, record count | — |
| `data_anomalies` | Explicit `INFO`/`WARNING`/`CONFLICT` entries (missing coords, cross-source discrepancies) | — |
| `airports` | NASR `APT_BASE` (ident, ICAO/LID, coords, elev, signed magvar, TPA, towered flag, CTAF/UNICOM) | `rtree_airports` |
| `runways` | NASR `APT_RWY` (length, width, surface, condition, lighting) | — |
| `runway_ends` | NASR `APT_RWY_END` physical & displaced thresholds, true heading, `pattern_chirality` (`+1` L / `-1` R), VGPA, ILS, `parallel_group_id`, `intersects_rwy_ids`, 4-corner WGS84 `surface_polygon_json` | `rtree_runway_ends` |
| `frequencies` | Unified `APT_BASE` CTAF/UNICOM, `FRQ`, `AWOS`, and `ATC_ATIS` records | — |
| `airport_remarks` | NASR `APT_RMK` Chart Supplement remarks | — |
| `navaids` | CIFP `D `/`DB` VHF and NDB navigation aids | `rtree_navaids` |
| `waypoints` | CIFP `EA` enroute and `PC` terminal waypoints | `rtree_waypoints` |
| `airways` | CIFP `ER` enroute airway segments ordered by `(route_id, seq_no)` | — |
| `procedure_legs` | CIFP `PD`/`PE`/`PF` SID/STAR/IAP legs (path terminators, altitudes, speeds, `is_missed_approach`, resolved fix coords) | — |
| `fas_blocks` | CIFP `PP` WAAS SBAS FAS blocks (0.0001" LTP coords, ellipsoidal height, GPA, TCH in ft, merged cont-2 `waas_channel`, CRC32) | — |
| `airspace_volumes` | FAA Class Airspace Shapefiles (`Polygon`/`MultiPolygon`), CIFP `UR` SUAs, and optional ADDS TRSAs/SFRAs | `rtree_airspace` |
| `obstacles` | FAA `DOF.DAT` deduplicated by OAS number, including OE/AAA ASN | `rtree_obstacles` |
| `magnetic_model` | IAGA IGRF-14 `N=13` main field (`2025.0`) + secular variation (`2025–2030`) | — |

## Magnetic Model Caveat

Exact numerical agreement (`< 1e-14°`) between `IGRFModel` and IAGA IGRF-14 reference tables verifies mathematical implementation fidelity only; it does not represent real-world local magnetic field accuracy. IGRF models Earth's large-scale core field and omits local crustal magnetic anomalies, geomagnetic storms, and aircraft compass deviation.

## Language-Independent Interoperability

- **Direct SQLite:** Any SQLite 3 client (Python, Rust, Go, C++, browser `wa-sqlite`) reads Schema v1 and `rtree_*` virtual tables directly.
- **GeoJSON Bundles:** `NavDatabase.export_region_geojson()` and `ofn export-geojson` emit self-contained GeoJSON `FeatureCollection` bundles containing airports, runway surface polygons, navaids, and airspace polygons.
