# Follow-Up Investigation: Dynon Alaska `CAN` Field Anomaly

**Date:** December 26, 2026  
**Subject:** Independent verification of the previously reported claim that all 717 Alaska airports in Dynon's US aviation database are mis-tagged with `ctry='CAN'` (`state='AK'`, `reg='PA'`).  
**Verdict:** **NOT a Dynon database defect.** The finding was caused by **(1) a semantic misinterpretation in our initial reverse-engineered parser** (which mislabeled the ARINC 424 Geographic Area Code field as a political country code `ctry`) combined with **(2) exact 1-to-1 verbatim inheritance from authoritative FAA CIFP (`FAACIFP18`) source records**, where ARINC 424 Section 5.3 explicitly defines Area Code `CAN` as **"Canada and Alaska"**.  
**Dynon Bug Report Action:** **Not warranted / not drafted.** No Dynon defect was confirmed, and no external report has been submitted.

---

## 1. Executive Summary of Verified Findings

1. **Semantic Meaning of Offset `+0x03` (`area_code`, NOT `ctry`):**
   - In Dynon `av_database.db` (`Type 0` Airports), the 3-character NUL-terminated ASCII string at byte offset `+0x03..+0x06` is **not** an ISO-3166 country code.
   - It is the **ARINC 424 Section 5.3 Customer/Area Code (`CUST/AREA`, ARINC 424 Columns 2–4)** — a standard aviation navigation-data *geographic area* key paired with the 2-character ARINC 424 ICAO Region Code at `+0x07..+0x09` (Columns 11–12).
   - Across `av_database.db`, its distinct values are **`USA`, `CAN`, `PAC`, `LAM`, `SPA`, and `EEU`** (in Waypoints). `PAC` (Pacific), `LAM` (Latin America), `SPA` (South Pacific), and `EEU` (Eastern Europe) are regional areas rather than sovereign countries. Under ARINC 424 Section 5.3:
     - `USA` = Contiguous United States (48 states + DC; ICAO regions `K1`–`K7`)
     - `CAN` = **Canada and Alaska** (Alaska `PA`, `PF`, `PO`, `PP` + Canada `CY`)
     - `PAC` = Pacific (Hawaii `PH`, Guam/CNMI `PG`, Midway/Palmyra `PM`, Wake `PW`, Marshall Islands `PK`, Micronesia/Palau `PT`)
     - `LAM` = Latin America / Caribbean (Puerto Rico `TJ`, US Virgin Islands `TI`)
     - `SPA` = South Pacific (American Samoa `NS`)
     - `EEU` = Eastern Europe (12 Russian Far East FIR boundary fixes `UH`/`UL` in Waypoints)
   - There is **no separate ISO country-code field** anywhere in Dynon's `Type 0` Airport struct. By contrast, in Dynon's obstacle database (`ob_database.db`, `Type 6`), which is compiled from FAA DOF (a source that *does* publish 2-letter ISO country codes `US`/`CA`/`MX`), Alaska obstacles are tagged **`'US'`** (`221` US vs. `50` Canadian border obstacles in `lat > 52°, lon < -130°`).

2. **100.0000% Exact Verbatim Match to Authoritative FAA CIFP (`FAACIFP18`):**
   - Across **all five** binary sections in `av_database.db` containing this 3-byte field (Airports `Type 0`, VORs `Type 3`, NDBs `Type 4`, Waypoints `Type 5`, and VFR Waypoints `Type 16`), every single record matches FAA `FAACIFP18` Columns 2–4 with **zero mismatches**:
     - **AIRAC Cycle `2601`:** **84,848 / 84,848 (100.0000%)** exact match, **0 mismatches**.
     - **AIRAC Cycle `2613`:** **85,838 / 85,838 (100.0000%)** exact match, **0 mismatches**.
   - Simultaneously, FAA NASR `APT_BASE.csv` records `COUNTRY_CODE='US'`, `STATE_CODE='AK'`, and `REGION_CODE='AAL'` for every Alaska airport. Dynon faithfully preserves the ARINC 424 primary key `(area_code, icao_region, ident)` from FAA CIFP while merging NASR `STATE_CODE='AK'`, city/state (`'ANCHORAGE AK'`), airport name, remarks, and ARTCC (`'ANCHORAGE'`).

3. **Secondary Factual Correction (`reg='PA'`):**
   - Our earlier report also imprecisely stated that all 717 Alaska airports have `reg='PA'`. Verified breakdown of `state='AK'` airports:
     - **Cycle `2601` (`718` total):** `687 PA`, `22 PF`, `5 PO`, `4 PP` (all `area='CAN'`).
     - **Cycle `2613` (`717` total):** `684 PA`, `22 PF`, `6 PO`, `5 PP` (all `area='CAN'`).
   - All four ICAO prefixes (`PA`, `PF`, `PO`, `PP`) match FAA `FAACIFP18` Columns 11–12 and NASR `ICAO_ID` 1-to-1.

4. **Independent Clean-Room Reviewer Confirmation:**
   - An independent reviewer who did not author or inspect any prior parser scripts or reports unpacked the raw `.duc`/`.dup` archives and FAA CIFP/NASR archives from scratch (`scripts/independent_alaska_review.py`) and independently arrived at the identical verdict: **Refuted as a Dynon defect** (`0` mismatches across all 84,848 `2601` and 85,838 `2613` records).

---

## 2. Multi-Cycle & Experimental vs. STC-Certified Verification

We inspected **7 Dynon distributions spanning 4 AIRAC cycles (Nov 2025 – Dec 2026)** across both Experimental (`dynonavionics.com`) and STC-Certified (`dynoncertified.com`) portals:

| Cycle & Distribution | Inner `.dup` File | SHA-256 (`.duc`, prefix) | Airport Stride | Total Airports | Area Code Breakdown (`+0x03`) | Alaska (`PA`/`PF`/`PO`/`PP`) in `CAN` | Canadian Border (`CY`) |
|---|---|---|---:|---:|---|---|---|
| `2512` Exp | `av_data_FAA_2512.dup` | `090c3a97837d021d...` | 92 B | 13,473 | `USA`: 12,670; `CAN`: 719; `PAC`: 61; `LAM`: 20; `SPA`: 3 | 716 / 716 | `CYQG`, `CYXX`, `CZBB` |
| `2601` Exp | `av_data_FAA_2601.dup` | `1866e7b9eb0af5a7...` | 92 B | 13,472 | `USA`: 12,667; `CAN`: 721; `PAC`: 61; `LAM`: 20; `SPA`: 3 | 718 / 718 | `CYQG`, `CYXX`, `CZBB` |
| `2601` Cert | `av_data_FAA_2601.dup` | `1866e7b9eb0af5a7...` *(identical)* | 92 B | 13,472 | `USA`: 12,667; `CAN`: 721; `PAC`: 61; `LAM`: 20; `SPA`: 3 | 718 / 718 | `CYQG`, `CYXX`, `CZBB` |
| `2612` Exp | `av_data_FAA_2612.dup` | `effef4134acd7d03...` | 100 B | 13,328 | `USA`: 12,528; `CAN`: 720; `PAC`: 56; `LAM`: 21; `SPA`: 3 | 717 / 717 | `CYQG`, `CYXX`, `CZBB` |
| `2612` Cert | `av_data_FAA_2612.dup` | `effef4134acd7d03...` *(identical)* | 100 B | 13,328 | `USA`: 12,528; `CAN`: 720; `PAC`: 56; `LAM`: 21; `SPA`: 3 | 717 / 717 | `CYQG`, `CYXX`, `CZBB` |
| `2613` Exp | `av_data_FAA_2613.dup` | `d6103f6c86d46ab3...` | 100 B | 13,319 | `USA`: 12,519; `CAN`: 720; `PAC`: 56; `LAM`: 21; `SPA`: 3 | 717 / 717 | `CYQG`, `CYXX`, `CZBB` |
| `2613` Cert | `av_data_FAA_2613.dup` | `d6103f6c86d46ab3...` *(identical)* | 100 B | 13,319 | `USA`: 12,519; `CAN`: 720; `PAC`: 56; `LAM`: 21; `SPA`: 3 | 717 / 717 | `CYQG`, `CYXX`, `CZBB` |

Experimental and STC-Certified `.duc` files are **byte-for-byte identical** across all three cycles (`2601`, `2612`, `2613`) where both portals were verified.

---

## 3. Verified Binary Layout (`Type 0` Airports & Cross-Section Audit)

### Verified `Type 0` Airport Struct Layout (`92 B` in `2512`/`2601`; `100 B` in `2612`/`2613`)

| Offset | Type | Verified Meaning | Example (`PANC`, Cycle `2613`) |
|---|---|---|---|
| `+0x00..+0x01` | `u16` | Airport capability/facility flags | `0xebe4` |
| `+0x02` | `u8` | Sub-type / flag byte | `0x00` |
| `+0x03..+0x06` | `char[4]` | **ARINC 424 Customer/Area Code** (3 ASCII + NUL) | `'CAN\0'` *(from `FAACIFP18` cols 2–4)* |
| `+0x07..+0x09` | `char[3]` | **ARINC 424 ICAO Region Code** (2 ASCII + NUL) | `'PA\0'` *(from `FAACIFP18` cols 11–12)* |
| `+0x0a..+0x11` | `char[8]` | Airport identifier (7 space-padded ASCII + NUL) | `'PANC   \0'` |
| `+0x14..+0x2b` | `6 × f32` | `lat`, `lon`, and 4 bounding-box floats | `61.17409, -149.99814` |
| `+0x2c..+0x2f` | `i32` | Field elevation (ft MSL) | `151` |
| `+0x40` | `u32` | Section 12 string offset → Airport Name | `'TED STEVENS ANCHORAGE INTL'` |
| `+0x44` | `u32` | Section 12 string offset → City + State display | `'ANCHORAGE AK'` |
| `+0x48` | `u32` | Section 12 string offset → NASR `APT_RMK` remarks | `'BIRDS INVOF ARPT SPRING - FALL...'` |
| `+0x4e..+0x4f` | `char[2]` | **FAA NASR `STATE_CODE`** (`'  '` for non-US) | `'AK'` |
| `+0x54` | `u32` | Section 12 string offset → ARTCC / Control Facility | `'ANCHORAGE'` |
| `+0x5c..+0x63` | `8 B` | Cycle `2612`/`2613` extension (`ff ff ff ff 00 00 00 00` on 100% of records) | `ff ff ff ff 00 00 00 00` |

### Cross-Section Verification Against FAA `FAACIFP18` (Cycle `2613`)

| Section | Record Type | Stride | Area Offset | Reg Offset | Dynon Count | CIFP 1-to-1 Match | Mismatches | Distinct Area Codes |
|---|---|---:|---:|---:|---:|---:|---:|---|
| `Type 0` | Airports (`PA`) | 100 B | `+0x03` | `+0x07` | 13,319 | 13,319 | **0** | `USA`, `CAN`, `PAC`, `LAM`, `SPA` |
| `Type 3` | VOR / VHF Navaids (`D `) | 64 B | `+0x02` | `+0x06` | 1,929 | 1,929 | **0** | `USA`, `CAN`, `PAC`, `LAM`, `SPA` |
| `Type 4` | NDBs (`DB` + `PN`) | 40 B | `+0x02` | `+0x06` | 424 | 424 | **0** | `USA`, `CAN`, `PAC`, `LAM`, `SPA` |
| `Type 5` | Waypoints (`EA` + `PC`) | 36 B | `+0x03` | `+0x07` | 69,486 | 69,486 | **0** | `USA`, `CAN`, `PAC`, `LAM`, `SPA`, **`EEU`** (12) |
| `Type 16` | VFR Waypoints (`EA`/V) | 32 B | `+0x01` | `+0x05` | 680 | 680 | **0** | `USA`, `CAN`, `PAC` |
| **Total** | **All 5 types** | — | — | — | **85,838** | **85,838** | **0** | **100.0000% match to `FAACIFP18` cols 2–4** |

---

## 4. Regional Comparison: Alaska, CONUS, Hawaii, US Territories, and Canada (Cycle `2613`)

| Region / Jurisdiction | Representative Airport | Dynon `+0x03` (`area`) | Dynon `+0x07` (`reg`) | Dynon `+0x4e` (`state`) | Dynon City String (`+0x44`) | `FAACIFP18` Record Prefix | NASR `COUNTRY` / `STATE` | Count (`2613`) |
|---|---|---|---|---|---|---|---|---:|
| **CONUS** | `KDEN` (Denver) | `USA` | `K2` | `'CO'` | `'DENVER CO'` | `SUSAP KDENK2A` | `US` / `CO` | 12,519 |
| **Alaska (`PA`)** | `PANC` (Anchorage) | `CAN` | `PA` | `'AK'` | `'ANCHORAGE AK'` | `SCANP PANCPAA` | `US` / `AK` | 684 |
| **Alaska (`PF`/`PO`/`PP`)** | `PFAK`, `PODC`, `PPCT` | `CAN` | `PF`/`PO`/`PP` | `'AK'` | `'AKIACHAK AK'`, etc. | `SCANP PFAKPFA` | `US` / `AK` | 33 |
| **Canada (border)** | `CYQG`, `CYXX`, `CZBB` | `CAN` | `CY` | `'  '` | `'WINDSOR'` | `SCANP CYQGCYA` | `CA` / `''` | 3 |
| **Hawaii** | `PHNL` (Honolulu) | `PAC` | `PH` | `'HI'` | `'HONOLULU HI'` | `SPACP PHNLPHA` | `US` / `HI` | 25 |
| **Puerto Rico** | `TJSJ` (San Juan) | `LAM` | `TJ` | `'PR'` | `'SAN JUAN PR'` | `SLAMP TJSJTJA` | `US` / `PR` | 17 |
| **US Virgin Islands** | `TIST` (St. Thomas) | `LAM` | `TI` | `'VI'` | `'CHARLOTTE AMALIE VI'` | `SLAMP TISTTIA` | `US` / `VI` | 4 |
| **Guam & N. Marianas** | `PGUM`, `PGSN` | `PAC` | `PG` | `'GU'` / `'MP'` | `'TAMUNING GU'` | `SPACP PGUMPGA` | `US` / `GU`,`MP` | 6 |
| **Midway / Palmyra / Wake** | `PMDY`, `P16`, `PWAK` | `PAC` | `PM` / `PW` | `'QM'`/`'XL'`/`'QW'` | `'MIDWAY ATOLL QM'` | `SPACP PMDYPMA` | `US` / `QM`,`XL`,`QW` | 3 |
| **American Samoa** | `NSTU` (Pago Pago) | `SPA` | `NS` | `'AS'` | `'PAGO PAGO AS'` | `SSPAP NSTUNSA` | `US` / `AS` | 3 |
| **Marshall Is. / Micronesia / Palau** | `PKMJ`, `PTRO` | `PAC` | `PK` / `PT` | `'  '` | `'MAJURO'`, etc. | `SPACP PKMJPKA` | `MH`,`FM`,`PW` / `''` | 22 |

Notice that **no non-CONUS US state or territory carries `USA` in `+0x03`**: Hawaii (`PAC`), Puerto Rico (`LAM`), USVI (`LAM`), Guam/CNMI (`PAC`), Midway/Wake (`PAC`), American Samoa (`SPA`), and Alaska (`CAN`) all carry their standard ARINC 424 geographic area codes verbatim from FAA `FAACIFP18`, while every US state and territory simultaneously carries its accurate 2-letter FAA `STATE_CODE` at `+0x4e` (whereas the 3 Canadian border airports `CYQG`/`CYXX`/`CZBB` have blank `'  '` at `+0x4e`).

---

## 5. Documented SkyView Operational Impact (Observed vs. Unverified)

We audited the official **Dynon SkyView HDX Pilot's User Guide, Revision T** (`293` pages, `data/raw/dynon_docs/SkyView_HDX_Pilots_Users_Guide-Rev_T.pdf`):

### Verified from Official Documentation
- **No "Country" UI field or filter exists:** The word `"country"` appears **0 times** in the entire 293-page SkyView HDX Pilot's User Guide.
- **Airport Search & Direct-To (`INFO` / `Direct-To`, pp. `5-39`, `5-44`):** SkyView searches airports strictly by **Identifier**, **Facility Name**, or **City** (which for Alaska airports stores `'ANCHORAGE AK'`, `'JUNEAU AK'`, `'ANCHOR POINT AK'`, etc. from `+0x44`). There is no country search or country-code filter.
- **Nearest Airport Filtering (`NRST`, pp. `5-40`–`5-42`):** Filtering is strictly spatial (distance from aircraft or map pointer) plus **Runway Surface**, **Private Airports (Show/Hide)**, and **Minimum Runway Length**. No country or ARINC area filter exists.
- **Displayed Airport `INFO` Metadata (Figures 135 & 138, pp. `5-39`, `5-42`, `5-43`):** The Airport `INFO` window displays Identifier (`KPAE`, `KBFI`), Facility Type (`PUBLIC AIRPORT`), **Region** (`NORTHWEST`), Facility Name, and City + State (`EVERETT WA`, `SEATTLE WA`). Because `NORTHWEST` is the regional name for ICAO Region `K1` (and does not exist in `area_code='USA'` or in `av_database.db`'s string pool), the `Region` display label is mapped by SkyView software from the 2-character ICAO Region (`+0x07`), not from `+0x03`.

### What Remains Unverified Without Live Avionics Execution
- Without executing SkyView firmware on hardware (excluded by our read-only offline constraints), we cannot directly observe the exact string SkyView prints in the top-right `Region` corner of the `INFO` window for `PA`/`PF`/`PO`/`PP` (e.g., whether its internal ICAO-region lookup table prints `ALASKA` for all four prefixes) or whether any internal firmware routine references `+0x03` for non-display deduplication or ARINC 424 key matching.
- **Safety / operational assessment:** There is **no evidence of any operational defect or safety impact** arising from Dynon preserving the standard ARINC 424 `CAN` area code from FAA `FAACIFP18`.

---

## 6. Reproducible Verification Artifacts

- **Independent Clean-Room Reviewer Script:** `scripts/independent_alaska_review.py`
- **Primary Multi-Cycle & Source-Trace Scripts:**
  - `scripts/investigate_dynon_alaska_ctry.py`
  - `scripts/audit_dynon_struct_and_cycles.py`
  - `scripts/verify_dynon_fields_and_ui.py`
  - `scripts/check_dynon_extra_sections.py`
- **Primary Documentation Analyzed:** `data/raw/dynon_docs/SkyView_HDX_Pilots_Users_Guide-Rev_T.pdf`
