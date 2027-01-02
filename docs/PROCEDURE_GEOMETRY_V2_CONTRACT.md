# OpenFlightNav Instrument Procedure Geometry v2 — Architecture & Downstream Interface Contract

> **Scope & Certification Notice:** OpenFlightNav processes publicly available U.S. Government aeronautical data (`17 U.S.C. § 105`) and public scientific geomagnetic models (`IAGA IGRF-14`) under **Apache-2.0**. Neither OpenFlightNav nor geometric cross-verification constitutes FAA certification, RTCA DO-200B LOA assurance, obstacle clearance verification, or operational IFR navigation suitability.

---

## 1. Schema v2.1 (`2.1.0`) Additive Compatibility & Version Negotiation

OpenFlightNav Schema v2.1 (`SCHEMA_VERSION = "2.1.0"`) is **strictly additive** over Schema v1 (`1.0.0`) and Schema v2.0 (`2.0.0`):

- **Existing v1 & v2.0 tables & column positions preserved:** All 16 Schema v1 tables (`airports`, `runways`, `runway_ends`, `frequencies`, `airport_remarks`, `navaids`, `waypoints`, `airways`, `procedure_legs`, `fas_blocks`, `airspace_volumes`, `obstacles`, `magnetic_model`, `build_metadata`, `source_provenance`, `data_anomalies`), 6 v1 R-Trees, and all v2.0 tables (`localizers`, `procedure_leg_geometries`, `rtree_procedure_geoms`) remain in place with existing columns in identical order.
- **Additive columns on `navaids`:** v2.0 (`dme_lat_deg`, `dme_lon_deg`, `dme_elev_ft`, `station_decl_deg`, `dme_bias_nm`) + v2.1 trailing `nav_scope` (`ENROUTE` | `TERMINAL` | `ENROUTE_AND_TERMINAL`, supporting physical `DB`/`PN` NDB deduplication).
- **Additive columns on `procedure_legs`:** 36 v2.0 ARINC 424-18 columns + v2.1 trailing columns (`arinc_wp_desc_role` preserving `'FACF'` for col 43 `'I'` while keeping `fix_role` backward-compatible; `msa_center_fix`, `msa_center_fix_region`, `msa_center_fix_sec` separating non-RF MSA centers from RF `center_fix`; and `rec_navaid_dme_bias_nm`).
- **Additive column on `procedure_leg_geometries`:** v2.1 trailing `arinc_wp_desc_role`.
- **New tables & spatial index:**
  - `localizers` (`PI` records: localizer/glideslope antenna coordinates, bearing, width, glideslope angle, TCH, and localizer station declination).
  - `gbas_paths` (`PT` records in v2.1: GBAS/GLS reference path ident, channel, runway, bearing, station coordinates, glidepath angle, and magnetic variation).
  - `procedure_leg_geometries` + `rtree_procedure_geoms` (1:1 with `procedure_legs` via `leg_id` and deterministic `leg_uid`).
- **Schema version negotiation (`NavDatabase` & `validate_database`):**
  - `SUPPORTED_SCHEMA_MAJORS = (1, 2)`.
  - `NavDatabase` negotiates `build_metadata['schema_version']` on open: reads `1.0.0`, `2.0.0`, and `2.1.0` databases cleanly, exposes `db.schema_version`, `db.schema_major`, `db.schema_minor`, `db.has_localizers`, `db.has_gbas_paths`, `db.has_procedure_geometries`, and rejects unsupported future major versions (e.g. `3.0.0`) with `ValueError`.
  - All additive fields on `ProcedureLeg`, `ProcedureLegGeometry`, and `Navaid` dataclasses have trailing defaults so v1 and v2.0 keyword deserializers (`ProcedureLeg(**v1_dict)`, `Navaid(**v1_dict)`) remain 100% compatible.

---

## 2. Critical Erratum Fixed in v2: `is_missed_approach` Classification

In OpenFlightNav `v0.1.0`, `compiler/cifp.py` used `"M" in wp_desc[2:4]` per row without tracking sequence state. Per ARINC 424-18 §5.17, column 43 (`wp_desc[3] == 'M'`) marks the **Missed Approach Point (MAPt)** — the final leg of **Final Approach** — while column 42 (`wp_desc[2] == 'M'`) marks the **first leg of the Missed Approach**, after which all remaining legs in that transition are missed-approach legs.

| AIRAC Cycle | Procedures Affected | v0.1.0 False Positives (MAPt mislabeled) | v0.1.0 False Negatives (missed legs dropped) | v2 True Missed-Approach Legs |
|---|---:|---:|---:|---:|
| **2601** | `10,374` | `10,374` | `22,977` (`68.9%` dropped) | `33,351` (+ heliport) |
| **2613** | `10,165` | `10,165` | `22,569` (`68.9%` dropped) | `32,740` (incl. `6` heliport) |
| **SightLine 6-Airport Subset** (`KDVT/KFFZ/KPRC/KAVQ/KSDL/KBTP`) | `27` | `27` | `77` (`74.0%` dropped) | `104` |

**Action required for downstream consumers with persistent caches (specifically SightLine):**
Live compatibility testing against SightLine's `test_ofn_adapter.py` proved that while both SightLine's `v0.1.0` wheel and OpenFlightNav `v2` SDK pass `12/12` tests cleanly on Schema v2 databases, SightLine's disk tile cache key (`ofn_tile_cache.v2|{airac_cycle}|...`) does **not** include `db.schema_version`. Before switching SightLine's catalog directory from Schema v1 to Schema v2, SightLine should either include `db.schema_version` in its cache key or clear cached tiles under `<consumer-cache-dir>/phase5/cache/ofn/v2/` so stale v0.1.0 `is_missed_approach` flags are not served alongside live v2 queries.

---

## 3. Epistemic Classification & Non-Fabrication Guarantee

Every row in `procedure_leg_geometries` carries an explicit `geom_status` (`GeometryStatus`):

| Status | `geometry_geojson` | Semantics | Path Terminators |
|---|---|---|---|
| `RESOLVED` | WGS84 GeoJSON (`Point` / `LineString` / `MultiLineString`) | Geodetically unique path defined by published fixes, courses, or radii | `IF`, `TF`, aligned deterministic `CF`, `RF`, anchored `AF`, `FC`, `FD`, `CD`, `CI`, `CR` |
| `RESOLVED_NOMINAL` | WGS84 GeoJSON (`LineString` / `MultiLineString`) | Nominal WGS84 reference path with explicit assumptions in `assumptions_json` (`is_nominal: true` in GeoJSON export) | Distance-coded `HM`/`HF` (`1.0 NM` turn radius), post-conditional/unanchored back-projected `CF`, misaligned (`10°–90°`) `CF` chords, post-conditional `BOUNDARY_RADIAL` `AF`, small aligned (`<= 45°`) anchored `DF` |
| `CONDITIONAL` | **`NULL` (strictly enforced by validator)** | Termination or lateral track depends on climb gradient, wind, airspeed, turn dynamics, or ATC vectors; full ray/target/pattern metadata preserved in `parameters_json` | `CA`, `VA`, `FA`, `FM`, `VM`, `VI`, `VD`, `VR`, `HA`, time-coded `HM`/`HF`, `PI`, unanchored `DF`/`TF`/`CF`/`RF`, large-turn (`> 45°`) or opposite-`turn_dir` anchored `DF` |
| `AMBIGUOUS` | **`NULL`** | Parallel/no-forward intercept or contradictory published geometry (`> 500 m` RF asymmetry, `> 90°` CF contradiction, `> 1 km` AF endpoint mismatch) | Edge cases audited in `data_anomalies` |
| `UNSUPPORTED` | **`NULL`** | Unrecognized path terminator (`0` across FAA AIRAC 2601 & 2613) | Out-of-scope codes |
| `MISSING_REQUIRED_DATA` | **`NULL`** | Genuine FAA source omission or direct dependent leg (`PREDECESSOR_MISSING_REQUIRED_DATA`; never fabricated; audited in `data_anomalies`) | e.g., `KAVL I17/L17 WEAKS` (2613), `KDAF R36 CMY` |

### Geometric Modeling Boundaries (Explicitly Documented)
- **Unfilleted Fly-By Centerline Vertices:** `RESOLVED` `TF`/`CF` sequences represent exact WGS84 fix-to-fix centerline geodesics without aircraft-speed-dependent fly-by turn-anticipation fillets or fly-over overshoot arcs.
- **Flat 3D Z Attachment (`include_3d_z=True`):** Optional GeoJSON 3D Z coordinates attach the leg's `alt1_ft` (converted to meters) uniformly across all vertices of that leg (`[lon, lat, alt_m]`); it is a constant per-leg reference altitude rather than a continuous vertical profile ramp.
- **DME Ground vs. Slant Range Approximation:** `AF`, `CD`, `FD`, and `VD` solve DME distances (adjusted by `dme_bias_nm` when non-zero) as WGS84 ellipsoidal ground distances around the DME antenna (`_dme_center`); slant-range-to-ground-range foreshortening as a function of aircraft altitude above DME elevation is not modeled in 2D planform geometry.

### Opt-In Visualization Helper (Never Mixed with Resolved Geometry)

UI renderers needing display geometry for conditional legs must explicitly call:

```python
from openflightnav import DisplayProfile, approximate_conditional_leg_display

approx = approximate_conditional_leg_display(
    leg_geom,
    DisplayProfile(climb_ft_per_nm=300.0, tas_kt=180.0, wind_dir_deg=270.0, wind_speed_kt=15.0),
)
assert approx.is_approximation is True
```

Calling `approximate_conditional_leg_display()` on a `RESOLVED` leg raises `ValueError`, ensuring approximate geometry can never be confused with resolved published geometry.

---

## 4. Downstream Integration Contracts (Coordinate Before Editing Downstream Repos)

### 4.1 SkyCake (`export_skycake_procedures` / `export_procedure_geojson`)
- **Contract ID:** `openflightnav.procedure_geometry.v2` (`metadata.contract_minor = 1`, `metadata.schema_version = "2.1.0"`)
- **Format:** Strictly RFC 7946 GeoJSON `FeatureCollection` (`[-180, 180]` longitudes; antimeridian-split `MultiLineString` geometries) with optional `[lon, lat, alt_m]` Z coordinates (`include_3d_z=True`).
- **Additive `v2.1` Metadata Fields:** `metadata.contract_minor` (`1`), `metadata.schema_version`, `metadata.airport_mag_var_deg`, `metadata.effective_start_utc`, `metadata.effective_end_utc`.
- **Strict Layer Separation:**
  - `properties.layer == "procedure_leg"` (`is_approximation: false`): authoritative `RESOLVED` (`is_nominal: false`) and `RESOLVED_NOMINAL` (`is_nominal: true`, `nominal_assumptions: {...}`) trajectories.
  - `properties.layer == "procedure_leg_conditional_metadata"` (`is_approximation: false`): anchor points + full structured `parameters` for `CONDITIONAL` legs.
  - `properties.layer == "procedure_display_approximation"` (`is_approximation: true`): emitted ONLY when `include_display_approximations=True`, carrying `approximation_kind`, `approximation_assumptions`, and `approximation_disclaimer`.
- **Metadata included per feature:** `leg_uid`, `proc_type`, `proc_id`, `route_type`, `transition_id`, `seq_no`, `path_term`, `fix_ident`, `fix_role` (backward-compatible `"IAF"|"IF"|"FAF"|"MAP"|"MAHP"|"RWY"|""`), `arinc_wp_desc_role` (exact ARINC 424 col 43 role preserving `"FACF"` and `"IAF_FACF"`), `is_missed_approach`, `is_flyover`, `geom_status`, `mag_var_used_deg`, `mag_var_source`, `true_course_deg`, `length_m`, `arc_radius_m`, `arc_sweep_deg`, `alt_desc`, `alt1_ft`, `alt2_ft`, `speed_kt`, `speed_desc`, `vpa_deg`, `rnp_nm`, `source_id`, `parameters`, `assumptions`, `approximation_assumptions`.

### 4.1b Regional Map Export (`NavDatabase.export_region_geojson`)
- **Contract ID:** `openflightnav.region_geojson.v1` (`metadata.schema_version`).
- Supports configurable `airspace_limit` (default `100`).

### 4.2 SightLine (`NavDatabase` + `SightLineAdapter`)
- **Backward Compatibility Verified:** `12/12` tests in `experiments/phase5/04-openflightnav-context/test_ofn_adapter.py` pass unchanged against Schema v2 databases under BOTH SightLine's existing `v0.1.0` wheel and the upgraded `v2` SDK.
- **New Procedure-Aware Context APIs:**
  - `db.get_procedure_geometries(airport_id, proc_type=..., proc_id=..., status=...) -> list[ProcedureLegGeometry]`
  - `db.nearby_procedure_geometries(lat_deg, lon_deg, radius_nm=15.0, proc_type=...) -> list[ProcedureLegGeometry]` (R-Tree indexed via `rtree_procedure_geoms`)
  - `db.get_localizers(airport_id) -> list[Localizer]` (exact localizer/glideslope antenna coords & station declination)
- **Coordination Action:** Include `db.schema_version` in SightLine's tile cache key before migrating `OPENFLIGHTNAV_CATALOG_DIR` to Schema v2 databases.

### 4.3 WebGlass (`export_webglass_procedures`)
- **Contract ID:** `openflightnav.webglass_procedures.v1`
- **Structure:** Airport procedure list grouped into `runways`, `common`, `transitions`, and `missed`, preserving all path terminators (including non-fix legs `CA`/`VA`/`VI`/`VM`/`VD` with `fix_ident: null` and structured `parameters`), `is_flyover`, `course_deg`/`true_course_deg`, `vpa_deg`, `rnp_nm`, `geom_status`, and exact WGS84 `geometry` (`null` for conditional legs).
- **Live Bridge Verified:** Tested directly against WebGlass's compiled `dist/procedures.js` (`ProcFlow`) and `dist/navdata.js` (`approachName`), bridging `123` `KPHX` + `KDEN` procedures with exact `MAP` vs `MISSED` role separation (`80/80` WebGlass baseline tests passing).
