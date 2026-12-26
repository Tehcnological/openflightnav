# OpenFlightNav v0.1.0 Release-Readiness & Validation Log

**Repository:** `https://github.com/Tehcnological/openflightnav`  
**License:** Apache License 2.0 (`LICENSE` + `NOTICE`, approved by repository owner)  
**Date:** December 26, 2026

## Independent Pre-Release Audit Resolution Log

| ID | Severity | Finding | Resolution |
|---|---|---|---|
| **VAL-01** | BLOCKER | Unanchored `data/` in `.gitignore` excluded bundled `src/openflightnav/data/igrf14coeffs.txt` | Anchored to `/data/` + explicit `!src/openflightnav/data/*.txt`; verified packaged in wheel & sdist |
| **VAL-02** | BLOCKER | Missing root `README.md` referenced by `pyproject.toml` | Added concise standalone `README.md`; verified `python -m build` and fresh-venv wheel/sdist installs |
| **VAL-03** | HIGH | CIFP `PP` (WAAS FAS) parser produced `NULL` for `waas_channel`, `operation_type`, and `tch_ft` | Fixed cont-1 slices (0.0001" LTP lat/lon, `op_type`, F/M `tch_ft`) + merged cont-2 `waas_channel` |
| **VAL-04** | HIGH | NASR vs. CIFP runway cross-check used physical runway ends and wrong displaced-threshold CSV column names | Fixed `LAT_DISPLACED_THR_DECIMAL`/`LONG_DISPLACED_THR_DECIMAL` + `COALESCE`; `0` discrepancies `> 5 m` across all 40,463 (`2601`) and 39,869 (`2613`) US runway ends |
| **VAL-05** | HIGH | Absolute local paths in archived research summary and review JSON | Sanitized all local machine paths to portable relative/neutral references across git history |
| **VAL-06** | HIGH | Disjoint multi-part ESRI Shapefile Class E5 polygons encoded as single `Polygon` | Added ESRI signed-area outer/hole classifier emitting valid GeoJSON `MultiPolygon` |
| **VAL-07** | MEDIUM | ±180° antimeridian R-Tree query split missing for Aleutian airports | Implemented `bounding_boxes_deg()` antimeridian splitting; verified `PASY -> PADK` lookup |
| **VAL-08** | HIGH | `compile_airac()` deleted destination file prior to building | Implemented atomic staging `.tmp` build + pre-swap `validate_database()` gate + `os.replace()` + atomic `.part` downloads |

## Known Limitations (v0.1.0)

- **U.S. FAA Scope Only:** v0.1.0 covers U.S. FAA NASR, CIFP, Airspace Shapefiles/ADDS, and DOF. International public AIPs are left for future optional compilers.
- **Public-Domain Procedure Boundaries:** FAA CIFP excludes FAA Order 8260.60 sponsor-restricted Special Procedures (e.g., private/EMS PinS heliports), DoD/NGA digital DAFIF procedures, and ~59 FAA civil d-TPP airports listed in `Not In CIFP`.
- **Magnetic Field Model Scope:** Bundled IAGA IGRF-14 models Earth's large-scale core field only (2025.0–2030.0 epoch) and does not model local crustal magnetic anomalies or aircraft compass deviation.
- **Optional Terrain Tiles:** `.hgt` DEM tiles (SRTM / USGS 3DEP) are not bundled due to size; unconfigured queries return `DataQuality.MISSING`.
- **Certification Scope:** OpenFlightNav processes publicly available aeronautical data. It is not FAA-certified or approved as a primary IFR navigation database. Users and integrating applications are responsible for determining its suitability for their intended use.
