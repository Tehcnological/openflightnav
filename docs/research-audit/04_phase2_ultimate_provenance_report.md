# Phase 2 Report: Garmin Aviation Database Ultimate Provenance, Value-Added Decomposition, Economics & Open-Source Alternatives

**Research Scope:** Empirical ultimate-provenance audit of Garmin Cycle `2601` (`ADB2`, `ODB2`, `AIRPORT_DIRECTORY1`) supplementary aviation content beyond standard FAA CIFP, compared against FAA (`NASR`, `CIFP`, `d-TPP`, `Not In CIFP`, `AIXM`, `ADDS`, `DOF`), IAGA `IGRF-14`, ICAO/EUROCONTROL registries, USGS `USWTDB`, US Gov `HIFLD`, OpenStreetMap, Jeppesen (`ADB2`), and Dynon (`.duc`/`.dup`).  
**Date:** December 26, 2026  
**Independent Scientific Review:** Completed (`6/6` raw binary re-verification checks **PASSED**; all 6 peer-review classification refinements integrated below).  
**Constraints Respected:** Zero paid subscriptions, legitimately accessible free/public data only, offline read-only analysis, zero operational avionics modifications, zero replacement Garmin database generation.

---

## 1. Executive Answer to the Primary Research Question

> **Primary Question:** *Of the aviation information Garmin supplies beyond the standard FAA CIFP database, how much did Garmin actually originate, and how much already exists elsewhere?*

**Empirical Answer:** Across all six categories of Garmin's apparent additions beyond FAA CIFP inside the United States, **virtually none of the underlying aeronautical facts (`~0.0%` of procedures, airspace, magnetic coefficients, and US point obstacles) were originated by Garmin.** Instead, Garmin's database value rests on **four distinct, empirically quantifiable pillars**:

1. **Restricted-Access External Procedure Aggregation & ARINC 424 Coding (`P4` + `P6`):**  
   Of **944 deduplicated extra US procedure airports** beyond FAA CIFP (eliminating 2.27× overlap across the 821 IAP, 741 SID, 584 LPV, and 1 STAR counts), **0 (`0.0%`)** were designed by Garmin. Specifically: **738 (`78.2%`)** are FAA Order 8260.60 restricted-access Special Procedures (626 hospital/EMS PinS heliports, 77 private airports, 32 special procedures at public airports, 3 USCG/Army), **146 (`15.5%`)** are DoD/NGA military airfields (free charts in FAA d-TPP, restricted digital DAFIF since Oct 2006), **59 (`6.3%`)** are public FAA civil d-TPP airports omitted from CIFP (`Not In CIFP_2601.xlsx` + radar-vector DPs), and **1 (`0.1%`, `3A2`)** is unresolved. Cryptographic 40-byte RTCA DO-229 FAS block verification proved **601 / 725 (`82.9%`)** of Garmin's extra WAAS FAS blocks are **bit-for-bit identical across all 40 bytes** to Jeppesen — establishing shared ingestion of external FAA Form 8260-10 and DoD/NGA packages rather than Garmin procedure creation.
2. **Commercially Licensed FBO/Directory Content & Aggregated Fuel Prices (`P4`):**  
   Inside the `5,159`-airport US AOPA Airport Directory (`AIRPORT_DIRECTORY1`), **66.35%** of refined XML leaf nodes (**49.97%** of bytes) duplicate free FAA NASR/CIFP facts (`100%` airport match, `≤7.4 mm` coordinates, `100%` exact elevation/runways/AWOS phones, `99.99%` VHF frequencies), while **33.62%** of leaf nodes (**48.63%** of bytes, or **46.22%** net of uniform copyright strings) deliver genuine commercial non-FAA value: **7,709 FBO/business listings** across **3,165 airports** (fuel brands, maintenance, hangar/tiedown fees, amenities, courtesy/rental cars, dining, attractions) plus **6,975 fuel price lines** across **2,827 airports** stamped `"Fuel prices by Garmin as of 09-JAN-26"`.
3. **High-Obstacle Transmission (HOT) Power-Line Vertical Profiling & Hazard Selection (`P6` / `P7`):**  
   While **100.00%** of Garmin's US `G-` point obstacles (`1,202 / 1,202` Fixed-Wing and `12,931 / 12,931` Helicopter) proved to be **FAA DOF `251221` records** re-IDed by Garmin's compiler (`≤1.22 cm` match, `0` Garmin-originated field surveys), Garmin's **2,392 FW / 2,857 Heli US HOT power-line polylines** provide genuine **per-vertex terrain-draped wire-clearance profiles** anchored `99.58%–99.75%` to FAA DOF catenary/tower hazards (where HIFLD carries no wire heights and FAA DOF covers only `28.5%` of individual vertices). Crucially, full-population spatial matching showed **99.71% FW / 99.54% Heli** of the *horizontal* corridors already exist in public US Gov **HIFLD** (`96.1%–96.3%`) + **OpenStreetMap** (`3.4%`), though strict causal upstream procurement remains `P7_UNRESOLVED` from binary inspection alone.
4. **Certified Engineering, Compilation, Global Consolidation & DO-200B Compliance (`P6` + Regulatory Assurance):**  
   Garmin merges disparate US and foreign government sources (including **100.00% bit-for-bit IAGA IGRF-14** coefficients, public FAA TRSAs/Part 93 SFRAs, and public ICAO/EUROCONTROL/FAA CPDLC & FANS-1/A directories), synthesizes spatial indexes, precomputed declination grids, `"OUTER AREA"` airspace wrappers, and Huffman string pools, and operates under **FAA AC 20-153B / RTCA DO-200B Type 2 LOA** quality assurance for TSO-certified IFR avionics.

### Major Self-Corrections from Phase 1 (Transparent Audit Trail)
Empirically testing Phase 1 hypotheses against deeper authoritative datasets overturned **five** preliminary Phase 1 interpretations:
1. **Dynon Alaska `'CAN'` Field (Follow-Up Audit):** Not a Dynon bug; `+0x03` is the **ARINC 424 Section 5.3 Area Code** (`CAN` = "Canada and Alaska") copied 1-to-1 (`0` mismatches across `85,838` Cycle `2613` records) from FAA `FAACIFP18` ([03_dynon_alaska_area_code_investigation.md](03_dynon_alaska_area_code_investigation.md)).
2. **Garmin US `G-` Point Obstacles:** Not Garmin-originated non-FAA observations; **100.00%** (`1,202/1,202` FW, `12,931/12,931` Heli) match FAA DOF `251221` within **`1.18–1.22 cm`** (`median 6.4–6.6 mm`) and represent compiler-clustered co-located DOF hazards (`94.1%` Heli) or cross-border deduplications (`62.2%` FW). Phase 1's `32.5°–41.5°N` box also inadvertently included Mexican border points near Tijuana/Mexicali.
3. **Garmin `+798` Controlled Airspace & `+122` SUA:** **44.5%** (`355`) of the Controlled delta and `176` SUAs were cross-border Canada/Mexico/Bahamas/Bermuda volumes inside Phase 1's naive US bounding box; another `348` Controlled and `35` SUA were compiler `"OUTER AREA"` silhouettes and multi-sector re-segmentations; all remaining `123` Controlled (`76` TRSAs, `46` Part 93 SFRAs, `1` NASR Class D `KLSF`) and `5` SUA records are **100% free FAA publications** (`P4 = 0`, `P7 = 0`).
4. **Procedure Double-Counting:** Summing `+821 IAP + 741 SID + 584 LPV + 1 STAR = 2,147` double-counted by **2.27×**; the exact deduplicated union is **944 unique airports**, and **81.1%** of the `+741` extra SIDs are hospital/EMS PinS heliport departures rather than civil textual ODPs.
5. **Embedded IGRF:** Not custom magnetic modeling — **100.00% bit-for-bit IEEE-754 float32 match** to official public-domain **IAGA IGRF-14** (`2025.0 + 2025–2030 SV`), with `T76`/`T44` computationally derived from it.

---

## 2. Ultimate-Provenance Master Matrix (Post-Peer-Review Rev 2.1)

**Seven Provenance Buckets (Refined per Independent Review `CRIT-3` & `CRIT-4`):**
- `P1` = Freely available US government data (`P1_US_GOV_FREE`)
- `P2` = International government / institutional authority (`P2_INTL_GOV_INST_AUTHORITY`: free global standards like IGRF/ICAO + foreign state ANSPs whose commercial bulk fees vary)
- `P3` = Freely accessible non-governmental data (`P3_PUBLIC_NONGOV_FREE`)
- `P4` = Commercially licensed or restricted-access third-party data (`P4_COMMERCIAL_OR_RESTRICTED_ACCESS`)
- `P5` = Original information demonstrably originated by Garmin (`P5_GARMIN_ORIGINAL`)
- `P6` = Computationally derived / compiled representation (`P6_DERIVED_COMPUTED`)
- `P7` = Unresolved provenance (`P7_UNRESOLVED`)

Full machine-readable table: [p2_ultimate_provenance_master_matrix.csv](p2_ultimate_provenance_master_matrix.csv) (`26` validated rows).

| Category | Dataset / Attribution Lens | Total | `P1` US Gov | `P2` Intl Auth | `P3` Non-Gov | `P4` Comm / Restr | `P5` Garmin Orig | `P6` Computed | `P7` Unres | Evidence Quality |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| **Procedures** | Extra US Airports beyond CIFP *(Public Chart Basis: DoD=P1)* | 944 | 205 (21.7%) | 0 | 0 | **738 (78.2%)** | 0 | 0* | 1 (0.1%) | HIGH (88.7% Jepp overlap) |
| **Procedures** | Extra US Airports beyond CIFP *(Strict Digital Feed: DoD=P4)* | 944 | 59 (6.3%) | 0 | 0 | **884 (93.6%)** | 0 | 0* | 1 (0.1%) | HIGH |
| **Procedures** | All US WAAS FAS Blocks *(Strict Digital Feed)* | 5,615 | **4,890 (87.1%)** | 0 | 0 | 725 (12.9%) | 0 | 0 | 0 | VERY HIGH (40-B CRC32) |
| **Procedures** | Extra US WAAS FAS Blocks *(Strict Digital Feed)* | 725 | 0 *(107 chart)* | 0 | 0 | **725 (100.0%)** | 0 | 0 | 0 | VERY HIGH (82.9% Jepp 40-B) |
| **Airspace** | Controlled `T39` *(Phase-1 US BBox)* | 2,078 | **1,375 (66.2%)** | 355 (17.1%) | 0 | 0 | 0 | 348 (16.7%) | 0 | VERY HIGH (0 errors) |
| **Airspace** | Controlled `T39` *(True US Sovereign)* | 1,743 | **1,389 (79.7%)** | 3 (0.2%) | 0 | 0 | 0 | 351 (20.1%) | 0 | VERY HIGH |
| **Airspace** | SUA `T40` *(Garmin_FW Phase-1 US BBox)* | 1,701 | **1,490 (87.6%)** | 176 (10.3%) | 0 | 0 | 0 | 35 (2.1%) | 0 | VERY HIGH |
| **Mag Model** | IGRF Coeffs (`T75` N=10 + `T100` N=13) | 676 | 0 | **676 (100.0%)** | 0 | 0 | 0 | 0 | 0 | VERY HIGH (bit-for-bit f32) |
| **Mag Model** | Declination Grids (`T76` 2° + `T44` 6°) | 18,240 | 0 | 0 | 0 | 0 | 0 | **18,240 (100%)** | 0 | VERY HIGH (<0.4 LSB err) |
| **Comms/SBAS** | SBAS Providers (`T79`) | 4 | 1 (25.0%) | 3 (75.0%) | 0 | 0 | 0 | 0 | 0 | VERY HIGH |
| **Comms/SBAS** | ATN B1 CPDLC Logons (`T86`) | 100 | 0 | **95 (95.0%)** | 4 (4.0%) | 0 | 1 (1.0%) | 0 | 0 | VERY HIGH |
| **Comms/SBAS** | FANS-1/A ACARS Logons (`T96`) | 82 | 10 (12.2%) | **60 (73.2%)** | 11 (13.4%) | 0 | 1 (1.2%) | 0 | 0 | VERY HIGH |
| **Comms/SBAS** | Compiler / Receiver Metadata (`T83`,`T91–99`,`T101`) | 124 | 0 | 0 | 0 | 0 | **97 (78.2%)** | 27 (21.8%) | 0 | MODERATE-HIGH |
| **Obstacles** | US Point Obstacles — FW (`ODB2`, Raw Origin) | 174,246 | **173,864 (99.8%)** | 382 (0.2%) | 0 | 0 | 0 | 0 *(1,202 G-)* | 0 | VERY HIGH (≤1.18 cm) |
| **Obstacles** | US Point Obstacles — Heli (`ODB2`, Raw Origin) | 520,986 | **520,606 (99.9%)** | 380 (0.1%) | 0 | 0 | 0 | 0 *(12,931 G-)* | 0 | VERY HIGH (≤1.22 cm) |
| **HOT Lines** | US Horizontal Corridors — FW *(Strict Causal Provenance)* | 2,392 | 0 | 0 | 0 | 0 | 0 | 0 | **2,392 (100%)** | UNRESOLVED (contract hidden) |
| **HOT Lines** | US Horizontal Corridors — FW *(Public Reproducibility)* | 2,392 | **2,304 (96.3%)** | 0 | 81 (3.4%) | 0 | 0 | 0 | 7 (0.3%) | HIGH (full pop., med 6.1 m) |
| **HOT Lines** | US Horizontal Corridors — Heli *(Strict Causal Provenance)* | 2,857 | 0 | 0 | 0 | 0 | 0 | 0 | **2,857 (100%)** | UNRESOLVED (contract hidden) |
| **HOT Lines** | US Horizontal Corridors — Heli *(Public Reproducibility)* | 2,857 | **2,746 (96.1%)** | 0 | 98 (3.4%) | 0 | 0 | 0 | 13 (0.5%) | HIGH (full pop., med 5.9 m) |
| **HOT Lines** | US Vertical Clearance Profiles — FW / Heli | 2,392 / 2,857 | 0 | 0 | 0 | 0† | 0 | **99.8% / 99.6%** | 0.3% / 0.4% | MOD-HIGH (†LiDAR not excl.) |
| **HOT Lines** | Non-US N. America HOT Lines (Canada / Offshore) | 681 | 0 | 0 | 0 | 0 | 0 | 0 | **681 (100%)** | UNRESOLVED (not queried) |
| **Directory** | AOPA US Directory — Refined Leaf Nodes (`5,159` XMLs) | 326,133 | **216,374 (66.4%)** | 0 | 0 | **109,639 (33.6%)**‡ | 0 | 0 | 120 (0.04%) | VERY HIGH (100% NASR match) |
| **Directory** | AOPA US Directory — Section Bytes (`29.27 MB`) | 29.27 MB | **49.97%** | 0 | 0 | **48.63%**‡ | 0 | 0.46% | 0.93% | VERY HIGH |

*\*Procedures: `P6` represents an orthogonal coding/digitization layer performed by Garmin's subsidiary AeroNavData (Type-1 LOA) on top of external authority procedures (`59` FAA civil d-TPP + `146` DoD + `738` FAA Order 8260.60 Specials), rather than procedure design origination.*  
*‡AOPA Directory `P4` includes `102,664` AOPA/FBO leaf nodes (`97,505` substantive + `5,159` copyright boilerplate = `41.60%` + `2.41%` of bytes) plus `6,975` Garmin-aggregated FBO fuel price lines (`2.14%` of nodes / `4.62%` of bytes, stamped `"Fuel prices by Garmin as of 09-JAN-26"`, whose exact upstream wholesale feed is unobservable from XML alone).*

---

## 3. Detailed Findings by Domain

### 3.1 Instrument Procedures & Departures (`p2_procedures_provenance.py`)
- **Deduplication (`944` unique airports):** `495` `IAP+SID+LPV`, `131` `IAP+SID`, `118` `IAP` only, `110` `SID` only, `76` `IAP+LPV`, `9` `LPV` only, `4` `SID+LPV`, `1` `IAP+SID+STAR` (`KDLF` Laughlin AFB). Garmin FW and Garmin Heli have **100.0% identical** US procedure sets.
- **Exact Taxonomy of the 944 Extra Airports:**
  - **626 (`66.3%`)** Private/EMS Hospital Heliport PinS Special Procedures (`H/PR/PR`, `H/PU/PR`, offshore `HOUM`; `538` shared with Jeppesen).
  - **146 (`15.5%`)** US DoD/NGA Military Airfields (`KADW`, `KDOV`, `KDLF`, `KHIF`, etc.; charts published free in FAA d-TPP `civil=N/H`, digital DAFIF restricted since Oct 2006; `145/146` shared with Jeppesen).
  - **77 (`8.2%`)** Private Airport/Ranch/Resort Special Procedures (`70` shared with Jeppesen).
  - **59 (`6.3%`)** FAA Public Civil d-TPP Airports omitted from CIFP (`42` SID + `11` IAP in `Not In CIFP_2601.xlsx` + `6` radar-vector DPs such as `KORD` O'Hare Nine, `KMDW` Midway Eight, `KGEG` Spokane Eight).
  - **32 (`3.4%`)** Restricted Special Procedures at Public Civil Airports (e.g., `KTEX`, `KSUN`, `KORS`, `PADU`, `PAJN`, `E24`, `2S1`).
  - **3 (`0.3%`)** USCG/Army Restricted Heliports (`KEBY` Neah Bay, etc.).
  - **1 (`0.1%`)** Unresolved (`3A2` New Tazewell Muni, TN — SID-only, present in both Garmin & Jeppesen).
- **Cryptographic Proof on WAAS FAS Blocks (`5,615` Garmin vs. `4,892` FAA CIFP vs. `5,670` Jeppesen):**
  - `4,890 / 4,892` (`99.96%`) of FAA CIFP FAS blocks are present (`4,709` exact 32-bit CRC32 + `181` same `(Airport, Channel)` LP `VAL=0` alternate encoding; only `KBKT` R22 and `KMMU` R23-X absent).
  - Of `725` extra FAS blocks (`505` PinS Heli, `107` DoD Military, `73` Private Special, `38` Public-Airport Special, `2` USCG), **601 / 725 (`82.9%`)** are **byte-for-byte identical across all 40 bytes** of the RTCA DO-229 FAS block to Jeppesen (`106/107 = 99.1%` on DoD; `495/618 = 80.1%` on Specials). The `107` Garmin-only extra airports mirror `133` Jeppesen-only extra airports (`107` hospital heliports), reflecting FAA Order 8260.60 sponsor submission to Garmin's Type-1 LOA subsidiary **AeroNavData** (`ARNVDATA` in `T83`) vs. Jeppesen.
- **AIRAC Qualification:** Because FAA removed `d-tpp/2601` (HTTP 404), d-TPP presence was cross-checked against both `2609` and `2613` (`943/944 = 99.89%` stable across 4 cycles; `KHGT` removed in `2613`), leaving an estimated `~0.1–0.5%` residual 8-cycle drift uncertainty.

### 3.2 Airspace, Magnetic Field Model & Comms/SBAS (`p2_airspace_igrf_comms_provenance.py`)
- **Huffman String Pool Decoded (`T3`, `592,464 B`):** 45-symbol canonical Huffman tree (`0010` terminator) decoded with **0 errors** across all `13,973` airports, `9,639` controlled airspaces, `15,457` SUAs, `100` ATN CPDLC records, and `82` FANS-1/A records.
- **Controlled Airspace (`T39`):** Exact **247/247 bijection** between `r[21]>>4 == 3` and `"OUTER"` in decoded names proves Garmin's compiler generates composite outer silhouettes (`P6`). Removing `352` foreign-airport cross-border volumes (`240` CA, `101` MX, `9` BS, `2` BM) + `3` Canadian border CTA/CTRs and adding `17` PR/VI/GU/MP volumes yields `1,743` true US-sovereign records: `1,389` `P1` (`1,264` CIFP `UC` + `78` TRSAs in FAA ADDS/JO 7400.11 + `46` Part 93 SFRAs in CIFP `UR`/ADDS + `1` `KLSF` in NASR `CLS_ARSP.csv`), `351` `P6` (`250` `"OUTER"` + `101` multi-sector splits on existing CIFP airports), `3` `P2`, **`0` commercial, `0` unresolved**.
- **Special Use Airspace (`T40`, `Garmin_FW`):** `1,485` CIFP `UR` (incl. `15` NSAs) + `5` FAA non-CIFP (`R-2204` Oliktok Point Hi/Lo, DC 30 NM VFR speed ring, Mayport Hi/Lo MOAs) + `176` cross-border CA/MX/BS (`P2`) + `35` FAA Order JO 7400.10 MOA exclusion cutouts (`P6`) = `1,701` (`0` commercial, `0` unresolved).
- **Magnetic Field Model (`T75`, `T100`, `T76`, `T44`):** Byte-identical across all 4 ADB2 binaries (`Garmin` & `Jeppesen`). `T75` (`N=10`, `260` float32s) and `T100` (`N=13`, `416` float32s) match official **IAGA/NOAA IGRF-14** (`2025.0 + 2025–2030 SV`) **bit-for-bit in IEEE-754 float32** (`max diff = 9.77e-5 nT ≤ 0.5 ULP`). `T76` (`91×180` 2°×2° grid) matches direct WGS84 spherical harmonic synthesis of IGRF-14 at epoch `2026.0` (`median error = 0.00217° < 0.4 LSB`); `T44` is an exact `1,860/1,860` 3×3 subsample.
- **Comms & SBAS (`T79`, `T86`, `T96`, `T83`):** `100%` semantically identical between Garmin and Jeppesen. `T79` (`WAAS`/`EGNOS`/`MSAS`/`GAGAN`), `T86` (`95` EUROCONTROL/ICAO Doc 028 ATN NSAPs + `4` ARINC CSP test + `1` `GRMNTEST`), `T96` (`10` FAA/DoD + `60` ICAO GOLD Doc 10037 foreign ANSPs + `11` DSP test + `1` `GRMN`). Only the `2` lab test addresses and `97` compiler/tiling metadata rows (`T83`, `T91–T95`, `T101`) are `P5_GARMIN_ORIGINAL`.

### 3.3 Obstacles & HOT Power Lines (`p2_obstacles_hotlines_provenance.py`)
- **Complete Resolution of US `G-` Point Obstacles:** Clipped cleanly to 56 US Census state/territory polygons + US offshore DOF records, **100.00%** of US `G-` points (`1,202/1,202` FW, `max 1.18 cm`; `12,931/12,931` Heli, `max 1.22 cm`) match raw FAA DOF `251221` at the 32-bit semicircle quantization floor, replacing absent `A..` ORS IDs via co-located cluster merging (`94.1%` Heli, `37.9%` FW; height equals cluster max on `91%` of records) and cross-border deduplication (`62.2%` FW). **0** USWTDB-only turbines exist (`28` FW / `36` Heli `G-` turbines are `100%` in FAA DOF). OSM Overpass ground-truthing across 53 sampled `<200 ft` `G-` points in Phoenix (`KPHX`), San Francisco (`KSFO`), and Miami (`KMIA`) confirmed `52/53` (`98.1%`) correspond to real airport buildings, Caltrain catenary masts, towers, and poles already filed in FAA OE/AAA (`77.6%–91.9%` carry explicit FAA OE/AAA ASNs inside `DOF.DAT`).
- **Full-Population US HOT Power-Line Analysis (`2,392` FW / `2,857` Heli, zero sampling error):**
  - *Public-Data Geometric Reproducibility:* `2,304/2,392` (`96.32%`) FW and `2,746/2,857` (`96.11%`) Heli match public US Gov **HIFLD** transmission lines (`78,352` lines; median vertex error `5.9–6.1 m`; `92.2% ≤50 m`; median `230 kV`). Testing **100%** of HIFLD-unmatched lines (`88` FW / `111` Heli) against **OpenStreetMap** matched `81/88` (`92.05%`) FW and `98/111` (`88.29%`) Heli — raising combined public horizontal corridor reproducibility to **`99.71%` FW (`2,385/2,392`)** and **`99.54%` Heli (`2,844/2,857`)**, with the final `7`/`13` anchored on FAA DOF power hazards.
  - *Strict Causal Honesty:* Because `P...` IDs do not match HIFLD IDs (`390/391` numeric hits were random collisions >50 km apart) and `T[4]` `src_id=1` stamps `'Garmin International'` on `100%` of records (including verbatim FAA DOF), **strict causal upstream procurement of HOT corridors is `P7_UNRESOLVED`**. What is demonstrably added beyond HIFLD/DOF is **per-vertex terrain-draped wire-clearance profiling** (`2,386/2,392` FW and `2,845/2,857` Heli anchored to FAA DOF power hazards `≤150 m`, though third-party commercial LiDAR/utility height feeds cannot be excluded). Non-US Canadian/offshore HOT lines (`130` FW / `681` Heli) are explicitly `P7_UNRESOLVED`.

### 3.4 AOPA Airport Directory (`p2_aopa_and_reference_bench.py`)
- All `5,159 / 5,159` XMLs (`134` of which are border/Pacific non-US facilities carried in FAA NASR) match `APT_BASE.csv` by exact `SITE_NO` (`median coord diff 4.05 mm`, `100%` exact elevation/FSS/runway dims/AWOS phone, `99.99%` VHF freqs).
- **Refined Leaf-Node Provenance (`326,133` nodes, post-CRIT-2):** `66.35%` (`216,374`) free FAA NASR/CIFP (`P1`); `31.48%` (`102,664`, or `29.90%` net of `5,159` copyright strings) commercial AOPA/FBO directory (`7,709` FBOs across `3,165` airports, fuel brands, maintenance, fees, courtesy/rental cars, dining, attractions, `3,023` diagram thumbnail refs); `2.14%` (`6,975` price lines across `2,827` airports) `"Fuel prices by Garmin as of 09-JAN-26"`; `0.04%` (`120`) partial-overlap noise remarks (`P7`).
- **Licensing Boundary:** AOPA's public website (`aopa.org/destinations`) is free for individual human browsing under Terms of Use prohibiting automated scraping or commercial redistribution; avionics integration requires a bilateral commercial license (`Copyright 2026 Aircraft Owners and Pilots Association` in all 5,159 XMLs + Garmin trailer `006-D1430-15US`). Raw embedded FAA facts remain US public domain (17 U.S.C. § 105).

---

## 4. Substantive Information Value vs. Engineering & Compliance Dimensions

| Value Dimension | Primary Classification | Empirical Evidence from This Audit |
|---|---|---|
| **1. Original Information Creation** | **`P5` — Minimal (<0.1% of aeronautical facts)** | `0` US procedures, `0` US airspaces, `0` magnetic coefficients, `0` US point obstacles originated by Garmin. Confirmed `P5` items: `2` lab CPDLC/FANS test entries (`GRMNTEST`/`GRMN`), `97` compiler/receiver metadata rows, and Garmin's fuel-price aggregation interface. |
| **2. Acquisition & Licensing of External Data** | **`P4` + `P2` — Major Substantive Pillar** | Restricted FAA Order 8260.60 Special Procedures (`738` airports / `618` FAS), DoD/NGA digital DAFIF (`146` airfields / `107` FAS), AOPA commercial FBO directory (`7,709` FBOs / `3,165` airports), commercial fuel price feeds (`2,827` airports), and non-US global ANSP AIPs (outside US focus). |
| **3. Normalization, Merging & ARINC 424 Coding** | **`P6` — Substantive Engineering** | AeroNavData coding of `59` FAA civil d-TPP airports omitted from CIFP + `738` Special + `146` DoD procedures; FAA DOF clustering/border dedup (`1,202` FW / `12,931` Heli `G-`); HOT line terrain-draped vertical clearance profiling (`2,386` FW / `2,845` Heli); NASR+CIFP+ADDS+AOPA cross-linking. |
| **4. Binary Compilation & Format Packaging** | **`P6` — Engineering** | Proprietary 102-table `ADB2`, quadtree `ODB2`, trailer-wrapped `AIRPORT_DIRECTORY1` tailored to constrained embedded avionics flash/RAM. |
| **5. Search & Spatial Indexing** | **`P6` — Engineering** | 164-bucket 6-bit prefix ident indexes (`T4/T12/T16/T22`), spatial quadtrees (`ODB2`), `"OUTER AREA"` airspace wrappers (`247` US), precomputed 2°/6° IGRF grids (`18,240` cells). |
| **6. Compression** | **`P6` — Engineering** | Custom 45-symbol Huffman string pool (`T3`), 24/25-bit semicircle packing (`ADB2`), delta-coded polyline vertices (`ODB2`), DEFLATE XML ZIP (`AIRPORT_DIRECTORY1`). |
| **7. Integrity Checking** | **`P6` — Engineering** | Bitwise-inverted IEEE CRC-32 across all 7 trainer DBs + embedded RTCA DO-229 32-bit FAS CRC32 verification. *(Production aircraft card-binding/crypto mechanisms cannot be assessed from trainer DBs alone.)* |
| **8. Avionics Compatibility** | **`P5`/`P6` — Product Ecosystem** | Multi-generation hardware targets (GNS/GTN/G3X/G1000/G3000/G5000), database capability flags (`T91–T95`, `T101`), TSO-C146e WAAS receiver compatibility. |
| **9. Quality Assurance & Regulatory Compliance** | **Regulatory / Operational (Not Observable in Binary)** | **FAA AC 20-153B** & **RTCA DO-200B** Type 1 LOA (AeroNavData/Jeppesen) & Type 2 LOA (Garmin Doc `190-01999-00`), DO-330 tool qualification, 13-cycle/yr anomaly triage, FAA ACO surveillance. |
| **10. Distribution & Customer Support** | **Operational (Not Observable in Binary)** | `fly.garmin.com` / Database Concierge / SD-card management, 28-day global release pipeline, pilot alert bulletins (`avnotes@garmin.pagerduty.com`), customer support. |

### Empirical Reference Processing Benchmark (`p2_open_reference_pipeline.py`)
To anchor the raw technical compilation dimension without conflating it with corporate overhead, we compiled **1,137,918 domain rows** from `60.69 MB` of free FAA Cycle `2601` ZIPs (`22_Jan_2026_CSV.zip`, `CIFP_260122.zip`, `DOF_251221.zip`) into a deterministic, R-tree-indexed SQLite research database (`open_faa_2601_research.sqlite`, single-threaded pure Python 3.11 stdlib):
- **Total wall-clock time:** **19.003 s** (`parse_nasr` 1.27 s, `parse_cifp` 1.78 s, `parse_dof` 5.13 s, `normalize+btree` 0.77 s, `spatial_rtree` 5.59 s, `sha256+crc32` 0.14 s, `zlib-6` 4.25 s).
- **Peak memory:** **261.16 MB** OS working set (`220.44 MB` Python heap).
- **Footprint:** **130.62 MB** uncompressed (`120.4 B/row`) → **43.50 MB** zlib-6 (`3.00×`, `40.1 B/row`); **25 NM R-tree query latency:** **0.078–0.226 ms**.
- **Scope Caveat (per `CRIT-6`):** This benchmarks raw ETL + relational/R-tree indexing only; it excludes ARINC 424 geometric leg synthesis, polygon construction, Huffman/flash packing, IGRF/HOT compilation, DO-200B QA, DO-330 tool qualification, and foreign/restricted data acquisition. It does **not** measure Garmin's internal operational costs.

---

## 5. Preliminary Economic Assessment (Publicly Documented Sources Only)

To avoid apples-to-oranges comparisons, offerings are grouped strictly by **certification & capability tier**:

| Product Tier & Scope | Vendor / Offering | Documented 2024–2026 Retail Pricing | IFR Certified (TSO / DO-200B LOA)? | Included Scope & Historical Context |
|---|---|---|---|---|
| **Certified IFR Navigator (US / Americas NavData)** | **Garmin** (`fly.garmin.com`*) | Standalone US NavData ~$299/yr (single ~$99); Americas ~$369/yr; G3X IFR bundle ~$149.95/yr; US OnePak ~$649–$669/yr (Std) to ~$799–$849+/yr (+FliteCharts); WW/Heli ~$1,199+/yr | **Yes** (Type 2 LOA; Type 1 via AeroNavData / Jeppesen) | *Live quotes sit behind tail-number authentication; ranges drawn from published Garmin/press guides. OnePak launched July 2016 (~$499–$799/yr) bundling aircraft-wide DBs + 1 portable + Garmin Pilot Premium. |
| **Certified IFR Navigator (Americas NavData)** | **Jeppesen** (`shop.jeppesen.com`) | Simplified Americas NavData **$349/yr** (down 29% from legacy $491 US-only); N. America Charts **$449/yr** (down 53% from $960); Avidyne standalone NA NavData ~$409/yr + Obstacles ~$171/yr | **Yes** (Type 1 LOA) | Major simplification cut >100 coverages to 14; charts include 4 mobile site keys. |
| **VFR / Experimental / STC EFIS Moving Map (US)** | **Dynon Avionics** | US Aviation + Obstacle DB (**$0 / FREE**); optional charts: Seattle Avionics **$119.99/yr**, EFISCharts **$39–$49/yr**, Airmate **~$49.90/yr** | **No** (VFR moving map; zero procedures/airways; byte-identical Exp & STC Cert) | Demonstrates low marginal cost of compiling/distributing free US FAA VFR+obstacle data without IFR procedure coding or DO-200B TSO navigator LOA. |
| **International EFIS / VFR+IFR Non-OEM** | **PocketFMS AeroData** | **€119/yr** (AeroData) / **€150/yr** (w/ charts) | **Yes** (EASA/FAA Type 1 LOA for AeroData) | Multi-country European/NA aeronautical data for Dynon & experimental/LSA platforms. |
| **EFB (Non-TSO Portable)** | **ForeFlight** | Starter **$130/yr**, Essential **$260/yr**, Premium **$390/yr** | **No** (EFB) | Charts, weather, flight planning, geo-referenced plates; Jeppesen plates add-on extra. |
| **Flight Simulation (Non-Aviation)** | **Navigraph** | Unlimited **€81.64/yr** (worldwide Jeppesen NavData + Charts) | **No** (strictly sim-only license) | Illustrates that aviation liability, DO-200B certification, and market-size differences — not raw bits alone — separate consumer sim pricing from certified avionics pricing. |

### Cost Taxonomy (Zero Profit-Margin Speculation)
- **Demonstrable:** US FAA NASR/CIFP/DOF/d-TPP/ADDS, IAGA IGRF-14, and US Gov HIFLD acquisition price = **$0**; raw single-cycle US FAA ETL compute = **~19 s** on commodity hardware; Dynon distributes US VFR+Obstacle data at **$0**; published retail subscription tiers above.
- **Reasonably Estimable (Order-of-Magnitude):** Ongoing 13-cycle/yr DO-200B anomaly review & manual procedure coding staff (`59` FAA civil d-TPP + `738` Special + `146` DoD + global AIPs), FAA ACO / DER audits & DO-330 tool qualification overhead, foreign ANSP bulk AIP fees (e.g., NAV CANADA, Eurocontrol/national CAAs), and modest CDN/portal bandwidth.
- **Unknowable from External Inspection:** Bilateral Garmin–Jeppesen, Garmin–AOPA, and commercial fuel/HOT-line licensing royalties; internal R&D amortization across avionics lines; aviation product-liability insurance allocation; subscriber base size per tier; and **profit margins** (explicitly not inferred).

---

## 6. Open-Source Public-Data Alternatives & SightLine / WebGlass Architecture

### What Can Be Assembled Today from 100% Free Public US Government Sources
An independent, vendor-neutral US aeronautical research database built purely from **FAA NASR + FAA CIFP + FAA d-TPP + FAA ADDS + FAA DOF + IAGA IGRF-14 + US Gov HIFLD** achieves:
- **100%** of US public/private airports (`19,667`), runways (`23,516`), frequencies (`43,330`), and remarks (`90,490`)
- **100%** of US public airways (`1,466`), enroute/terminal waypoints, navaids, and **99.96%** of public FAA CIFP IFR procedures & WAAS FAS blocks (`3,016` IAP, `542` SID, `480` STAR, `4,892` FAS)
- **100%** of US Controlled Airspace (Class B/C/D/E + TRSAs + Part 93 SFRAs) & Special Use Airspace (via CIFP + NASR + ADDS)
- **100%** of US point obstacles (`625,378` all-altitude FAA DOF, covering **100.00%** of Garmin's US `A..` AND `G-` points!)
- **100%** of the exact embedded magnetic model (`IGRF-14`, bit-for-bit identical) and operational US/ICAO CPDLC & FANS-1/A logon directories
- **96.1%–96.3%** of US HOT power-line *horizontal* corridors (via HIFLD alone; `99.5%–99.7%` adding ODbL OpenStreetMap)

### Remaining Irreducible Public-Data Coverage Gaps (US)
1. **FAA Order 8260.60 Restricted Special Procedures (`738` airports; `618` FAS blocks):** Cannot be obtained without sponsor/FAA authorization (primarily hospital/EMS PinS heliports and private strips).
2. **DoD/NGA Digital DAFIF (`146` military airfields; `107` FAS blocks):** Charts are free in FAA d-TPP, but machine-readable ARINC 424 legs and binary FAS blocks are restricted by NGA since Oct 2006.
3. **FAA `Not In CIFP` Civil d-TPP Procedures (`59` airports without CIFP coverage; `760` total procedures across `495` airports):** Charts/text are free in FAA d-TPP, requiring independent ARINC 424 coding if flyable legs are desired.
4. **Commercial FBO Directory & Live Fuel Prices (`3,165` / `2,827` airports):** AOPA prohibits scraping/redistribution; alternatives require direct FBO partnerships, crowdsourcing, or commercial licensing.
5. **Power-Line Wire Heights & Non-US HOT Corridors:** HIFLD lacks vertical wire clearance profiles (requiring DEM draping + FAA DOF catenary anchoring or utility agreements); Canadian/international corridors require foreign sources.
6. **Non-US Worldwide Navigation Data & DO-200B Certification:** Foreign ANSP AIPs have fragmented formats/licensing; certified IFR flight use requires FAA AC 20-153B / DO-200B LOA.

### Reusable Components & Licensing Hygiene for **SightLine** and **WebGlass**
- **Recommended Open-Source Building Blocks:** `cifparse` / `arinc424-rs` (ARINC 424 parsing), `aeroinfo` / `openNASR` (FAA NASR ingestion), `aeronav-dtpp` (d-TPP XML/chart indexing), `pyproj` + NOAA `IGRF-14`/`WMM2025` (magnetic declination), `OurAirports` (Public Domain/Unlicense supplementary global airports).
- **Licensing Isolation Rule:** Keep US federal public-domain datasets (**17 U.S.C. § 105** — FAA NASR/CIFP/DOF/d-TPP/ADDS, IGRF-14, HIFLD) cleanly separated from **ODbL** (OpenStreetMap share-alike) and **CC BY-NC** (OpenAIP — non-commercial only) layers, and never scrape AOPA.
- **SightLine (Desktop/Backend):** Reusable Python/Rust ETL compiling FAA NASR+CIFP+ADDS+DOF+IGRF-14+HIFLD into a deterministic, provenance-tagged **SQLite + R-Tree / GeoPackage** artifact (extending `scripts/p2_open_reference_pipeline.py`), plus automated 28-day AIRAC diffing.
- **WebGlass (Browser/Web):** Static **PMTiles / FlatGeobuf** airspace/HOT-line vector layers, **`wa-sqlite`** HTTP range-request queries against the static research SQLite DB (zero backend required), and **`arinc424-rs` compiled to WebAssembly** for client-side procedure leg visualization and IGRF-14 declination computation.

---

## 7. Independent Scientific Review Summary

An independent reviewer (`scripts/p2_independent_scientific_review.py`, `results/p2_independent_scientific_review.json`) audited all 4 workstreams directly from raw binaries and public files:
- **Raw Re-Verification Checks (`6 / 6` PASSED):** Independently reproduced IGRF-14 exact IEEE-754 bytes (`260/260`, `416/416`), `T44`/`T76` synthesis, US `G-` 100.00% FAA DOF match (`1,202/1,202` FW `≤1.18 cm`, `12,931/12,931` Heli `≤1.22 cm`), `601/601` 40-byte identical Garmin/Jeppesen extra FAS blocks, `5,159/5,159` AOPA-to-NASR match, `247/247` `T39` `"OUTER"` bijection, `GRMNTEST`/`GRMN`, and the `1,137,918`-row SQLite artifact.
- **Six Peer-Review Refinements Applied (`CRIT-1`–`CRIT-6`):** Separated HOT-line causal provenance (`P7_UNRESOLVED`) from public-data geometric reproducibility (`99.71%` FW / `99.54%` Heli); adjusted AOPA leaf-node accounting (`3,023` thumbnails, `5,159` copyright strings, `1,847` hybrid nodes, `6,975` Garmin fuel lines); added strict digital-availability view for the `725` extra FAS blocks (`100% P4`); refined `P2` and `P4` labels; corrected 2 minor text errata on the `32.5°–41.5°N` Mexican border edge; and tightened benchmark/pricing caveats.
