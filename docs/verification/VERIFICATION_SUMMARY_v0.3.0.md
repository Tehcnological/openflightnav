# OpenFlightNav v0.3.0 Verification Summary (Schema `2.1.0` + Security Hardening)

> **Offline, Research-Only & Non-Operational Notice:** OpenFlightNav processes publicly available U.S. Government aeronautical data (`17 U.S.C. § 105`) and public scientific geomagnetic models (`IAGA IGRF-14`) under the **Apache License 2.0** strictly for **offline research, visualization, and software-engineering verification**. Neither OpenFlightNav nor this verification summary constitutes FAA certification, RTCA DO-200B Letter of Acceptance (LOA) assurance, obstacle-clearance verification, or operational IFR navigation suitability.
>
> **ArcGIS Aviation Schema Disclosure (`"is_official_ais_schema": false`):** Official Esri *ArcGIS Aviation Charting Product Files* (`AIS.gdb` template) are **not installed** in the verification environment (`"official_ais_product_files_found": false`). All ArcGIS Pro `3.8.4371` checks used native `arcpy` WGS84 `GEODESIC` geometry and a locally constructed minimal test geodatabase (`0` Esri credits consumed).

---

## 1. Release Scope & Verified Lineage

This verification summary covers the cumulative remediation, epistemic contract, and security hardening campaign from `v0.2.1` (Schema `2.0.0`) through `v0.3.0` (Schema `2.1.0`):

| Milestone | Version / Schema | Git Commit | Scope |
|---|---|---|---|
| **Baseline** | `v0.2.1` / `2.0.0` | `3c903086697c383b5145ccef52bfc19cdcc9c249` | Initial Schema `2.0.0` production baseline |
| **Wave 1 (Mechanical & Numerical Hardening)** | `v0.2.2` / `2.0.0` | `854d1c13f8073044d1f9469b394672005ae067a5` | `OFN-01, 02, 03, 09, 11, 12, 13, 14, 16, 20` — `PI` barb sign/rollout, antimeridian `PMDY` cleanup, `NaN`/`Inf` guards, WGS84 circular SUAs, blank VPA `NULL`, high-lat `TF` sagitta `<= 1.0 m`, parser bounds |
| **Wave 2 (Schema `2.1.0` & Epistemic Contract)** | `v0.3.0` / `2.1.0` | `4e55a49415d6035f1ac71de197d8f05a896187f8` | `OFN-04, 05, 06, 07, 08, 10, 15, 17, 18, 19, 21, 22` + `ADV-01..04` — additive Schema `2.1.0`, NDB `nav_scope` dedup, cross-transition `CI`/`PI` lookahead, `magvar.py` leg precedence & `>300 NM` guard, `AF` paired-DME & `dme_bias_nm`, `PT` GBAS/GLS schema/parser, `arinc_wp_desc_role`, `68°N` parallel-transport holds, `42` validator checks |
| **Security Hardening Integration** | `v0.3.0` / `2.1.0` | `c639d02991dcb14b8519564db3524155d050965c` | Integrates `b152beff75760cda8df304b85643760bb9ac2bcd` (`AVN-06..09`) — strict `https://` + `faa.gov` download/redirect allowlist & cache SHA-256 verification, fail-closed FAA effective-date & rolling daily DOF currency validation (`58/58` validator checks), fail-closed DBF/SHP bounds validation, hardened SHA-pinned GitHub Actions workflows |

This document complements existing repository documentation in [`docs/PROCEDURE_GEOMETRY_V2_CONTRACT.md`](../PROCEDURE_GEOMETRY_V2_CONTRACT.md), [`docs/DATA_PROVENANCE_AND_LICENSING.md`](../DATA_PROVENANCE_AND_LICENSING.md), [`docs/SCHEMA_V2_ROLLBACK_AND_CUTOVER.md`](../SCHEMA_V2_ROLLBACK_AND_CUTOVER.md), [`docs/RELEASE_READINESS.md`](../RELEASE_READINESS.md), and the standalone verification scripts under [`verification/`](../../verification/). The accompanying machine-readable CIforSci catalog is published at [`docs/verification/verification_catalog_v0.3.0.json`](verification_catalog_v0.3.0.json).

---

## 2. Automated Test, Lint, Determinism & Schema Validation Results

Executed offline on Windows (`Python 3.11.9`, `SQLite 3.45.1`, `pytest 9.2.0`):

| Verification Gate | Result | Details |
|---|---|---|
| **Static Lint (`ruff check`)** | **PASS (`exit 0`)** | Zero lint errors across `src/`, `tests/`, and `verification/` |
| **Promoted Pytest Suite (`pytest -v tests/`)** | **`127 passed, 6 skipped, 0 failed, 0 xfailed`** | Includes `59` seeded property, metamorphic, and adversarial tests (`5,000+` deterministic trials), Wave 1/Wave 2 remediation tests, and `10/10` security hardening regression tests (`tests/test_security_psec2_remediation.py`). The `6` skipped tests require local FAA SQLite environment variables. |
| **Real FAA AIRAC `2613` Regression** | **`2 passed, 4 skipped, 0 failed`** | Verified backward-compatible Schema `1.0.0` + `2.1.0` negotiation (`SUPPORTED_SCHEMA_MAJORS = (1, 2)`, `3.0.0` rejected). |
| **Fail-Closed Compilation & Byte-for-Byte Determinism** | **PASS (Exact SHA-256 Match)** | Authentic FAA AIRAC `2613` raw archives pass default `require_effective_date=True` (`nasr_csv: 2026-12-24`, `cifp: 2026-12-24`, `dof_currency_date: 2027-01-01`, `dof_source_cadence: DAILY_ROLLING`). Rebuilt twice from scratch with identical SHA-256 `b561a173f66cf56275281f2296ffb61035702915a7b70e5eaaaede60e11798fa` (`666,284,032` bytes). |
| **`validate_database()` Integrity Gate** | **`58 / 58` checks PASSED (`0` errors)** | Combines `42` Wave 2 structural, R-Tree value-parity, and GeoJSON-bbox parity checks with `16` `AVN-07` temporal/DOF provenance checks. |
| **Pre- vs Post-Security-Merge Table Parity** | **`0` geometry / epistemic diffs** | `23 / 24` non-metadata tables bit-exact vs pre-hardening `v0.3.0` (`dd0e63fa...`); `obstacles` `665,781 / 665,781` rows bit-exact excluding `source_id` (`FAA_DOF_2613` → `FAA_DOF_20270101`). |

---

## 3. Independent Numerical Oracle Tolerances

All geometric and geomagnetic tolerances below were independently verified against external commercial engineering oracles (`0` row differences between pre-hardening `v0.3.0` and combined `v0.3.0` across `procedure_legs`, `procedure_leg_geometries`, `airspace_volumes`, `navaids`, `waypoints`, `localizers`, `magnetic_model`, and all `7` R-Trees):

### 3.1 MATLAB R2026b Differential Verification (`15 / 15` Gates Passed)

Engine: MATLAB `26.2.0.3491903 (R2026b) Update 4` (`wgs84Ellipsoid('meter')`, `distance`, `reckon`, `fsolve`, `fzero`, `igrfmagm(..., 14)`).

| Domain | Sample Scope | Measured Tolerance | Outcome |
|---|---|---|---:|
| **Extreme WGS84 Geodesics** | `67` inverse (poles, antimeridian, oblique antipodals) + `17` direct | Inverse closure via MATLAB `reckon()` `<= 8.99e-5 m` (`0.09 mm`); direct `<= 8.15e-5 m`; `24/24` `NaN`/`Inf` guards raise `ValueError` | **PASS** |
| **IGRF-14 Core Geomagnetic Field** | `192` global points (`-89.5°..+89.5°`, `0–50 km`, `2020–2030`) | `max |dX,dY,dZ,dF| <= 5.92e-9 nT`; `max |dDecl| = 7.65e-12°`; `max |dIncl| = 3.72e-12°` | **PASS** |
| **Real AIRAC `2613` Procedure Legs** | `1,239` real legs + synthetic `FD`/`CR` | `KDDC` `CI` `fsolve` `38.6 µm`; `KBFI I32L/L32L` `CD` `330.2°T` (`28 nm` `fzero`); `PASN` `6/6` `SPY` `AF` `0.0 m` center / `<= 7.25 mm` radius dev; `PADQ` split-VOR `AF` `7.07e-9 m`; `KSNS L31` `AF` `40,744.04 m` (`0.81 mm` stored-vs-drawn diff) | **PASS** |
| **High-Latitude (`>= 60°N`) Holds & `TF` Legs** | All `397` `>= 60°N` `HM`/`HF` holds; all `1,381` `>= 60°N` `TF` legs | Hold asymmetry reduced `5.26 m → 0.0178 m` (`0.0 m` closure, `<= 12.1 mm` turn radius dev); `TF` sagitta `0 > 1.00 m` (`max 0.9268 m`, down from `1.0529 m`) | **PASS** |

### 3.2 ArcGIS Pro 3.8 Native `GEODESIC` Verification (`14 / 14` Gates Passed, Scope-Limited)

Engine: ArcGIS Pro `3.8.4371` (`Aeronautical: Available`, `0` Esri credits, **`"is_official_ais_schema": false`**).

| Domain | Sample Scope | Measured Tolerance | Outcome |
|---|---|---|---:|
| **3-Way Extreme WGS84 Geodesics** | `67` inverse + `17` direct | `0.000000 m` max difference vs ArcGIS Pro 3.8 native `GEODESIC` | **PASS** |
| **Real AIRAC `2613` Procedure Legs** | `688` real legs | Linear length diff `<= 0.49 mm`; `RF`/`AF` radius dev `<= 11.05 mm`; `HM`/`HF` closure `0.0 m`; `KDDC` `CI` `0.303 mm` / `0.0°`; `KBFI` `CD` `0.291 mm` / `0.0°`; `PMDY R06/R24 IDOCA:20` clean single-part `LineString`s (`partCount = 1`, `1.9974°`/`2.7739°` bbox lon span) | **PASS (Scope-Limited)** |
| **Circular CIFP SUAs & Long Edges** | All `103 / 103` circular CIFP SUAs + `W-291W` | Circular SUA max WGS84 radius error dropped `229.05 m → 0.100 m` (`DC SFRA 0.0658 m`, `R-7201A 0.0649 m`, `103/103` positive area); `W-291W` interpolated `5 → 102` verts (`max edge 20,323.35 m`) | **PASS** |

---

## 4. Nationwide FAA AIRAC `2613` Results (`201,518` Procedure Legs)

| Metric | `v0.2.1` / `v0.2.2` | `v0.3.0` (`Schema 2.1.0`) | Notes |
|---|---:|---:|---|
| **`RESOLVED`** | `156,257` | **`152,666`** | Deterministic WGS84 geometry from published constraints |
| **`RESOLVED_NOMINAL`** | `12,641` | **`16,160`** | `+3,519` explicit nominal downgrades (`3,132` post-conditional + `7` unanchored `CF`, `13` misaligned `CF`, `364` aligned anchored `DF`, `3` post-`VD` `BOUNDARY_RADIAL` `AF`); tagged `is_nominal: true` + `nominal_assumptions` |
| **`CONDITIONAL`** | `32,615` | **`32,686`** | Strict `geometry_geojson = NULL` (`+74` large/opposite/unoriented anchored `DF`, `-3` post-MRD `TF`) |
| **`AMBIGUOUS`** | `2` | **`0`** | Both `KDDC I14/L14 FLACK:50` `CI` legs resolved via cross-transition lookahead |
| **`MISSING_REQUIRED_DATA`** | `3` | **`6`** | `3` missing `IF` fixes + `3` dependent `TF` legs (`KAVL WEAKS`, `KDAF CMY`) |
| **`UNSUPPORTED`** | `0` | **`0`** | Explicit unsupported-state handling verified in unit/adversarial tests |
| **Silent Trajectory Fabrications** | `0` | **`0`** | `0` non-resolved legs carry non-NULL authoritative `geometry_geojson` |
| **Navaids / Exact Coord+Freq NDB Dups** | `2,630` / `157` | **`2,463` / `0`** | Additive `navaids.nav_scope` (`ENROUTE: 2,284`, `ENROUTE_AND_TERMINAL: 167`, `TERMINAL: 12`) |
| **Airways / Dups / `'UNKNN'`** | `19,318` / `21` / present | **`19,297` / `0` / `0`** | Deduplicated cleanly |
| **Blank `vpa_deg = 0.0` Placeholders** | `868` (`v0.2.1`) | **`0`** | Parsed as `NULL` |
| **Non-RF `center_fix` Overloading** | `8,821` | **`0`** | Separated into additive `msa_center_fix` (`8,821` rows) |
| **Spatial R-Tree & Continuity Parity** | `7/7`, `0.0 m` | **`7/7`, `0.0 m`** | `106,287` sequential pairs `0.0 m` max jump; `0 / 168,826` GeoJSON-bbox mismatches |
| **`PI` Bent-FAF Lookahead (`ADV-01`)** | `21` `> 10°` | **`0` cross-transition `> 10°`** | All `24/24` bent-FAF `PI` legs `<= 0.4°` (`21/24` exact `0.0°`) |
| **Downstream Contract Parity** | `0` errors | **`0` violations** | `metadata.airport_mag_var_deg` (`contract_minor: 1`) resolves `88.56%` (`6,246/7,053`) `TF→MAP` missing magnetic courses; `arinc_wp_desc_role` preserves `9,770` `FACF` + `30` `IAF_FACF` without breaking `fix_role` |

---

## 5. Explicit Negative Results, Epistemic Boundaries & Known Limitations

1. **No Operational Certification:** Passing mathematical, metamorphic, adversarial, MATLAB R2026b, and ArcGIS Pro 3.8 checks establishes software and geodetic implementation properties under stated assumptions only. OpenFlightNav is **not FAA-certified**, holds **no RTCA DO-200B LOA**, and is **not approved for operational IFR navigation or obstacle clearance**.
2. **Official Esri `AIS.gdb` Product Files Unavailable (`"is_official_ais_schema": false`):** Official Esri *ArcGIS Aviation Charting Product Files* (`AIS.gdb`) were not available in the verification environment (`"official_ais_product_files_found": false`). In a locally constructed minimal test GDB, multi-leg terminators (`TF`, `DF`, `RF`, `HM`, `HF`, `PI`) do not emit GP geometry (`DEFERRED_PENDING_OFFICIAL_AIS_TEMPLATE`) and are instead independently verified via MATLAB R2026b, native `arcpy` WGS84 `GEODESIC`, and nationwide AIRAC empirical checks.
3. **Unanchored & Conditional Leg Epistemic Boundaries:** Authoritative `procedure_leg_geometries` never fabricates trajectories for aircraft-state-dependent legs (`CA`, `FA`, `FM`, `VA`, `VD`, `VI`, `VM`, `VR`, `HA`, `PI`, time-coded `HM`/`HF`, unanchored `DF`, or large/opposite/unoriented anchored `DF`). All `32,686` `CONDITIONAL` legs and `6` `MISSING_REQUIRED_DATA` legs store `geometry_geojson = NULL`. Optional display approximations are strictly opt-in (`include_display_approximations=True`), tagged as `procedure_display_approximation`, and carry explicit `approximation_assumptions`.
4. **Refuted Hypothesis & Genuine FAA Source Skew (`PAPB I11/L11`):** Skipping distant `rec_navaid` `MIB` (`2,451 NM`) via `DISTANT_REC_NAVAID_DECL_SKIPPED` falls back to `PAPB` airport `mag_var_deg` (`+7.0°`), which equals `MIB` (`+7.0°`), whereas `SPY → EQQUP` was surveyed on `SPY` (`+10.0°`). Accordingly, `PAPB I11/L11 SPY:20` retains its `+39.06°` FAA source skew and is honestly classified `RESOLVED_NOMINAL` with `CF_COURSE_MISALIGNED` rather than silently overridden.
5. **Genuine FAA Non-Standard Procedure Turn (`KGXY VOR-A`) & Omitted Final (`KOQU V34`):** `2613:KGXY:IAP:VOR-A:A:GLL:10` is the sole `PI` leg nationwide `> 10°` from a nominal `45°` barb (`12.3°`) because FAA publishes a genuine `57.3°` barb on same-transition `A:GLL:10 → A:GLL:20`; `2613:KOQU:IAP:V34:A:PVD:30` is the sole `PI` leg (`1/985`) without an inbound course because FAA CIFP omits the final/missed legs for `KOQU V34`.
6. **MATLAB R2026b `distance()` Oblique-Antipodal Convergence Failure:** On `18` oblique near-antipodal WGS84 inverse test cases, MATLAB R2026b's built-in `distance()` failed to converge by `25–100.3 km` (`max 100,307.82 m`), while OpenFlightNav and ArcGIS Pro 3.8 agreed to `0.000000 m` and MATLAB's own forward `reckon()` closed within `<= 8.99e-5 m`.
7. **GBAS/GLS `PT` Live Cycle Coverage:** FAA AIRAC `2613` contains `0` `PT` records (FAA omitted `KEWR` GLS in cycle `2613`), so `gbas_paths` ingestion and query APIs are verified via synthetic ARINC 424-18 §4.1.29 integration tests until FAA republishes `PT` records.
8. **Physical Modeling & Platform Scope:** IGRF-14 models the core geomagnetic field only (no crustal anomalies or aircraft compass deviation); `TF`/`CF` centerlines are unfilleted (no aircraft fly-by turn anticipation); DME arcs solve ellipsoidal ground range (adjusted for `dme_bias_nm`, not 3D slant-range geometry); `RESOLVED_NOMINAL` distance holds assume `1.0 NM` turn radius and zero wind; verification was executed on Windows 10/11 against U.S. FAA AIRAC `2601` and `2613` (IEEE-754 parity on Linux/macOS is expected and covered by CI).