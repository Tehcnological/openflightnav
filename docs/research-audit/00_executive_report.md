# Independent Aviation Navigation Database Analysis — Executive Report

**Campaign Date:** December 26, 2026  
**Primary Cycle-Matched Baseline:** AIRAC Cycle `2601` (Effective `2026-01-22` – `2026-02-19`; Obstacle Cycle `26B1` / `2601` vs. FAA DOF `251221`)  
**Secondary Live-Cycle Verification:** AIRAC Cycle `2613` (Effective `2026-12-24` – `2027-01-20`; Dynon Obstacle Cycle `2607` vs. FAA DOF `261122`)

---

## 1. Core Empirical Finding

Neither vendor is a uniform "mere repackager," nor does either vendor encrypt its navigation/obstacle payloads. Instead, empirical byte-level and record-level comparisons on **exact cycle-matched AIRAC `2601` datasets** reveal a sharp architectural divide between **Dynon's free US FAA database** and **Garmin's aviation databases** (both Garmin-compiled and Jeppesen-compiled variants shipped inside the official free Garmin Aviation Trainers v4 suite):

| Dimension (US Coverage, AIRAC 2601) | FAA Published (`NASR` + `CIFP` + `DOF`) | Dynon Free US (`FAA_av2601_ob2601.duc`) | Garmin Nav DB (`ATATL-ADB2` / `ODB2` / `AOPA`) | Jeppesen Nav DB (`AWW-ADB2`, Garmin format) |
|---|---|---|---|---|
| **Encryption / Signatures** | Plain CSV / ARINC 424 / text | **Unencrypted** ZIP → `.dup` → `zlib` C-structs; 16-bit checksums; no payload signature | **Unencrypted** compiled binary (`ADB2`/`ODB2`) + ZIP XML (`AOPA`); inverted IEEE CRC-32 (`~crc32`); no embedded crypto signature | Same `ADB2` format (`~crc32`) |
| **US Airports** | 19,523 NASR / 19,159 CIFP (`13,472 PA` + `5,687 HA`) | **13,472** (**100.00%** exact match to FAA CIFP `PA` set; 0 added, 0 removed) | **6,996** FW (filters out small private strips/heliports) / **19,131** Heli; 99.99% match NASR (only `HOUM` outside NASR) | **7,646** FW / **19,133** Heli; **29** non-NASR US facilities (incl. `KXTA` Area 51, `KIKR`) |
| **US Airways** | 1,466 (`NASR` & `CIFP`) | **0** (not supported in free US DB) | **1,466 / 1,466 (100.0%)** | **1,466 / 1,466 (100.0%)** |
| **US Instrument Approaches (IAPs)** | 3,016 airports (`CIFP`) | **0** (ILS transmitters only: 1,629) | **3,829** airports (**+821** beyond FAA CIFP: 568 heliports, 131 military, 64 private, 26 public special; 100% of CONUS/AK/HI/PR/VI/GU CIFP) | **3,919** airports (**+911** beyond FAA CIFP; +90 more than Garmin) |
| **US SIDs / ODPs** | 542 airports (`CIFP`) | **0** | **1,286** airports (**+741** beyond FAA CIFP: 600 heliport ODPs, 69 public non-CIFP ODPs/SIDs, 48 military) | **1,307** airports (**+774** beyond FAA CIFP) |
| **US WAAS LPV / LP Airports** | 2,317 airports (`CIFP`) | **0** | **2,901** airports (**+584** beyond FAA CIFP; 5,615 FAS blocks) | **2,972** airports (**+655** beyond FAA CIFP; 5,670 FAS blocks) |
| **FAA `Not_In_CIFP` Omissions** | 760 procs / 10 exclusive airports omitted | 0 / 10 | **10 / 10 (100%)** exclusive airports covered | **10 / 10 (100%)** exclusive airports covered |
| **US Airspace Volumes** | 1,280 `UC` + 1,579 `UR` (`CIFP`); 5,608 Class (`SHP`) | **1,280** Class + **1,579** SUA (**100.00%** 1-to-1 with FAA CIFP) | **2,078** Controlled (**+798** vs CIFP: adds 100 TRSAs, 50 SFRAs/Special, extra shelves) + **1,701** SUA | **2,029** Controlled + **1,627** SUA |
| **US Obstacles & HOT Lines** | 190,318 `>=200 ft` (173,715 US) + 435,029 `<200 ft` (`DOF`); **0** power-line vectors | **190,327** (`>=200 ft` only; **100.00%** matched in FAA DOF; 0 non-FAA; **0** HOT lines) | FW: **172,058** FAA DOF (`99.05%` of US `>=200 ft`) + **296** core-US non-FAA + **2,522 HOT power lines**. Heli: **506,167** FAA DOF (down to 25 ft AGL) + **6,080** core-US non-FAA (down to 35 ft) + **3,538 HOT power lines** | Uses same Garmin `ODB2` |
| **Coordinate Precision (vs. FAA)** | 0.0001″ (`NASR`), 0.01″ (`CIFP`/`DOF`) | `float32`: **0.22 m** median (apts), **0.31 m** (obs); max 0.89 m / 2.04 m | `ADB2` 24/25-bit semicircles: **0.83 m** median (max 1.62 m); `ODB2` 32-bit semicircles: **0.0066 m (6.6 mm)** median | `ADB2`: **0.84 m** median, but **p99 = 66.3 m, max = 2,326 m** (independent surveys/sources); **131** elev diffs >1 ft |
| **Supplementary Metadata** | `APT_RMK` text remarks | **12,604** airports with FAA NASR remarks (94.6%); **0** commercial FBO data | **AOPA US Airport Directory** (5,159 XMLs: FBOs, fuel brands, line services, amenities, phone/hours); **IGRF** mag model; **CPDLC/FANS** logon tables (`T86`/`T96`); **SBAS** table (`T79`) | Same AOPA/IGRF/CPDLC ecosystem |

---

## 2. What Each Vendor Demonstrably Adds Beyond Government-Published Data

### A. Dynon Avionics (Free US Aviation & Obstacle Database)
**Demonstrated result:** Dynon's free US database is **pure compilation, merging, and re-indexing of freely published FAA datasets (`CIFP` + `NASR` + `DOF`) with zero demonstrable non-FAA aeronautical content.**
1. **Verified 1-to-1 FAA equivalence:**
   - **Airports:** Exactly `13,472` (Cycle `2601`) and `13,319` (Cycle `2613`) — **zero added, zero removed** relative to FAA CIFP `PA` airport records.
   - **Airspace:** Exactly `1,280` Class + `1,579` SUA (`2601`) and `1,281` Class + `1,588` SUA (`2613`) — **100.00% identical** to FAA CIFP `UC` and `UR` volumes.
   - **Obstacles:** `190,327` (`2601`) and `201,465` (`2607`), **100.00% matched** in FAA DOF (`>= 200 ft AGL`), with zero non-FAA structures and zero power lines.
   - **Frequencies & Runways:** `99.99%` (`16,110 / 16,111`) of Dynon airport frequencies match FAA NASR; `97.02%` of airports have identical runway length arrays to FAA NASR.
   - **Experimental vs. STC-Certified parity:** Dynon's Experimental (`dynonavionics.com`) and STC-Certified (`dynoncertified.com`) downloads for Cycle `2613`/`2607` are **bit-for-bit identical** (identical SHA-256 `d6103f6c86d46ab3...`).
2. **Genuine engineering value Dynon provides (for free):** Cross-joining FAA CIFP with FAA NASR `APT_RMK` (preserving Airport/Facility Directory remarks for 94.6% of airports), adding NASR VFR waypoints (`654`/`680`), pre-computing 177,559 polygon vertices + cumulative arc-length caches (`Type 18`) + ARINC arc segments (`Type 38`) for embedded EFIS rendering, and adding CIFP ILS-DME records in Cycle `2613` (`+927` Type 3 NAVAIDs vs. Cycle `2601`).
3. **Omissions (product scope):** Omits all airways (`0`), all instrument procedures (`0`), all heliports (`5,687`), and all obstacles `< 200 ft AGL`. *(Erratum — Verified Dec 26, 2026: An earlier draft mischaracterized `+0x03='CAN'` on Alaska airports as a Dynon country-tagging bug; independent clean-room verification proved `+0x03` is the ARINC 424 Section 5.3 Geographic Area Code copied verbatim from FAA `FAACIFP18` with 0 mismatches across 85,838 records, where `CAN` = "Canada and Alaska". See [03_dynon_alaska_area_code_investigation.md](03_dynon_alaska_area_code_investigation.md).)*

### B. Garmin Navigation, Obstacle, and Directory Databases (Cycle `2601`)
**Demonstrated result:** For core public-use US civil infrastructure (airport/runway/navaid coordinates, elevations, frequencies, airways, and core FAA DOF obstacles), **Garmin matches FAA NASR/CIFP/DOF to quantization limits (`0.83 m` in `ADB2`, `6.6 mm` in `ODB2`, `0` elevation diffs >1 ft, `0` VOR frequency diffs, `100%` of 1,466 US airways)**. However, Garmin **demonstrably adds six substantial categories of non-FAA / non-public-CIFP aeronautical data**:
1. **+821 US airports/heliports with Instrument Approach Procedures beyond FAA CIFP (`3,829` vs. `3,016`)** — verified to consist of **568 private/EMS hospital heliports** (Special PinS Copter GPS/LPV approaches), **131 US military airfields** (DoD NGA DAFIF/FLIP procedures excluded from public FAA CIFP), **64 private airports**, and **26 public airports** with FAA Special procedures — plus **10/10 (100%)** of the airports FAA explicitly omits in `Not In CIFP_2601.xlsx`.
2. **+741 US airports with SIDs/ODPs beyond FAA CIFP (`1,286` vs. `542`)** — including **600 heliport ODPs**, **69 public-use airports** with textual/non-RNAV ODPs/SIDs omitted from CIFP (e.g., `43B`, `6S8`, `KACY`, `KAVL`, `KBGR`), and **48 military airfields** (`KADW`, `KDOV`, `KHIF`, etc.).
3. **+584 US airports with WAAS LPV/LP FAS blocks beyond FAA CIFP (`2,901` vs. `2,317`)**.
4. **+798 US Controlled Airspace volumes beyond FAA CIFP (`2,078` vs. `1,280`)** — explicitly adding **100 TRSAs**, **50 Special/SFRA volumes**, and additional controlled-airspace shelves, plus **+122 SUA volumes** (`1,701` vs. `1,579`).
5. **Substantive non-FAA obstacle & power-line hazard data (`ODB2`):** **2,522** (Fixed-Wing) and **3,538** (Helicopter) North American multi-vertex **Power/HOT Line hazard vectors (`P...`)** completely absent from FAA DOF; plus **296** (FW) and **6,080** (Heli, 94% `< 200 ft AGL`, down to 35 ft around major airports like `KPHX`) Garmin-sourced (`G-`) non-FAA point obstacles inside a conservative interior CONUS band (`32.5°–41.5°N`) with zero Canadian/Mexican border overlap; plus worldwide coverage (`445,296` FW / `2,281,807` Heli obstacles).
6. **Supplementary commercial & operational metadata:** **AOPA US Airport Directory** (`5,159` airports with commercial FBO names, phone/fax, fuel brands, line services, amenities, courtesy/rental cars — none of which exist in FAA NASR/CIFP), embedded **IGRF magnetic model parameters**, **CPDLC/FANS data-link logon tables (`T86`/`T96`)**, and multi-constellation **SBAS provider tables (`T79`: WAAS/EGNOS/MSAS/GAGAN)**.

### C. Jeppesen Worldwide Navigation DB (Bundled in Garmin V4 Trainer, Cycle `2601`)
Jeppesen uses Garmin's identical `ADB2` compiled container, but exhibits **distinct upstream sourcing** relative to Garmin's own US NavData:
- Adds **+90 more US IAP airports** (`3,919` vs. Garmin's `3,829`) and **+71 more WAAS LPV airports** (`2,972` vs. `2,901`), primarily private/EMS heliports (`2,056` private heliports in Jeppesen FW vs. `637` in Garmin FW).
- Includes **29 non-FAA-NASR US facilities** (including restricted military fields such as `KXTA` Groom Lake/Area 51 and `KIKR` Kirtland military ICAO), whereas Garmin FW includes only `1` (`HOUM`).
- Shows **independent coordinate and elevation sourcing** on a subset of US airports (`p99 = 66.3 m`, `max = 2,325.8 m`, and `131` airports differing by `>1 ft` up to `444 ft` from FAA NASR — vs. `0` in Garmin and Dynon).
- Conversely, Jeppesen omits **3,694** FAA CIFP Enroute waypoints (`88.3%` match vs. Garmin's `99.7%`), `81.6%` of which are ARINC 424 `W  ` uncharted/Computer Navigation Fixes (CNFs).

---

## 3. What Remains Unknowable From External File Inspection

While offline binary inspection establishes **what data is present, modified, or added**, several real-world factors that influence aviation database engineering and commercial pricing **cannot be determined** from external inspection of static trainer/update files alone:
1. **RTCA DO-200B / FAA Type 2 Letter of Acceptance (LOA) assurance costs:** Data validation pipelines, automated and manual anomaly reconciliation, cycle-to-cycle change verification, audit trails, and aviation liability/insurance overhead leave no visible footprint inside the final `.bin` or `.dup` records.
2. **Commercial data-licensing royalties:** Exact licensing fees paid to DoD/NGA, AOPA, power-line/utility GIS providers (for HOT lines), international civil aviation authorities (NAV CANADA, EUROCONTROL, etc.), and private/EMS special-procedure sponsors are contractual and unobservable.
3. **Production vs. trainer database parity:** Although Garmin's V4 Trainer feed references production-style part numbers (`006-D5159-43`, `006-D4731-15`, `006-D1430-15`) and exact Cycle `2601` build timestamps (`2026-01-08`), confirming whether paid `flyGarmin` production avionics cards differ in any subtle fields (beyond external hardware-bound `feat_unlk.dat` unlock files and current AIRAC freshness) would require inspecting paid subscription cards, which is outside this study's no-purchase scope.
4. **Full procedure-leg semantic diffing:** This study verified procedure presence/counts across all 3,829/3,919 US airports, LPV FAS block counts, and `Not_In_CIFP` coverage; a full path-terminator-by-path-terminator (`IF`/`TF`/`CF`/`RF`/`VI`/`HM`) leg-level diff across all ~17,000 US procedures was not completed in full (requiring decoding every variable-length leg bit-flag in `T10` bits `6–8`) and remains a natural Phase 2 extension.
5. **Garmin `ADB2` Table 2/3 Huffman string dictionary:** Exact string decompression of `T3` (`592 KB` compressed airport/city/airspace name pool) was characterized structurally (bit-aligned Huffman stream with `268 × 9` lookup table `T2`) without full text reconstruction; all quantitative record comparisons used exact decoded identifiers, coordinates, elevations, frequencies, runway dimensions, airspace types, and procedure/FAS blocks instead.

---

## 4. Index of Study Deliverables

- **Provenance & Format Report:** [01_format_and_provenance_report.md](01_format_and_provenance_report.md)
- **Quantitative Equivalence, Additions & Verification Report:** [02_quantitative_equivalence_and_additions.md](02_quantitative_equivalence_and_additions.md)
- **Follow-Up Dynon Alaska Area-Code Verification:** [03_dynon_alaska_area_code_investigation.md](03_dynon_alaska_area_code_investigation.md)
- **Phase 2 Ultimate Provenance, Economics & Open-Source Report:** [04_phase2_ultimate_provenance_report.md](04_phase2_ultimate_provenance_report.md)
- **Publication-Ready Summary:** [05_publication_summary.md](05_publication_summary.md)
- **Master Comparison Summary Table (CSV):** [master_comparison_summary.csv](master_comparison_summary.csv)
- **Phase 2 Ultimate-Provenance Master Matrix (CSV):** [p2_ultimate_provenance_master_matrix.csv](p2_ultimate_provenance_master_matrix.csv)
- **Independent Scientific Review (JSON):** [p2_independent_scientific_review.json](p2_independent_scientific_review.json)
