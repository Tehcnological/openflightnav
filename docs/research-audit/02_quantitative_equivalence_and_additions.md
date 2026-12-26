# Quantitative Record-Equivalence, Vendor Additions, and Independent Verification

All primary vendor comparisons below use **exact AIRAC Cycle `2601` (`2026-01-22`)** datasets to eliminate AIRAC cycle drift, and restrict all non-US worldwide databases (`Garmin Transatlantic`, `Jeppesen Worldwide`, `Garmin/Jeppesen Helicopter Americas`, `Garmin ODB2`) strictly to **US FAA jurisdiction** (`K1–K7`, `PA`, `PH`, `PG`, `TI`, `TJ`, or strict interior US coordinates) to eliminate geographic-coverage bias. Dynon is additionally verified on the live **Cycle `2613` (`2026-12-24`)** release.

---

## 1. Airports & Runways

| Metric (US Facilities, Cycle 2601) | FAA NASR | FAA CIFP | Dynon (`2601`) | Garmin FW (`ATATL`) | Jeppesen FW (`AWW`) | Garmin Heli (`AAMR-H`) | Jeppesen Heli (`AAMRH`) |
|---|---:|---:|---:|---:|---:|---:|---:|
| **Total US Facilities** | 19,523 | 19,159 | **13,472** | **6,996** | **7,646** | **19,131** | **19,133** |
| Public-Use Airports (`A`, `PU`) | 4,746 | 4,730 (`PA`) | 4,730 | 4,726 | 4,716 | 4,730 | 4,727 |
| Private-Use Airports (`A`, `PR`) | 8,344 | 8,003 (`PA`) | 8,003 | 1,382 | 806 | 8,004 | 8,003 |
| Public Seaplane Bases (`C`, `PU`) | 225 | 225 (`PA`) | 225 | 225 | 12 | 225 | 225 |
| Private Heliports (`H`, `PR`) | 5,647 | 5,687 (`HA`) | **0** | **637** | **2,056** | **5,638** | **5,639** |
| Public Heliports (`H`, `PU`) | 58 | *(in HA)* | **0** | 4 | 16 | 57 | 57 |
| Matched in FAA NASR | — | — | 13,447 (99.81%) | **6,995 (99.99%)** | 7,617 (99.62%) | 19,129 (99.99%) | 19,104 (99.85%) |
| **Non-NASR US Facilities** | 0 | 0 | 25 *(CIFP Pac/Can)* | **1** (`HOUM`) | **29** *(incl. `KXTA`, `KIKR`)* | 2 | 29 |
| **Matched FAA CIFP `PA`/`HA`** | — | 19,159 | **13,472 / 13,472 `PA` (100.00%)** | 6,994 | 7,593 | 19,129 | 19,104 |
| Elev Diff `>1 ft` vs. NASR | 0 | 0 | **0 / 13,447** | **0 / 6,995** | **131 / 6,423** *(max 444 ft)* | **0** | **131** |

### Substantive Findings — Airports & Runways
1. **Dynon (`2601` & `2613`) = 100.00% FAA CIFP `PA` set:** Every single airport in Dynon `2601` (`13,472`) and `2613` (`13,319`) matches FAA CIFP `PA` (`0` added, `0` dropped). The 25 "unmatched in NASR" records (`03N`, `1Q9`, `CYQG`, `CYXX`, `CZBB`, Pacific islands) are FAA-included CIFP border/Pacific airports. Dynon excludes all `5,687`/`5,711` CIFP `HA` heliports.
2. **Product-capability filtering (not missing data):** Garmin FW (`6,996`) retains `99.6%` of US public-use airports (`4,726 / 4,746`) and `100%` of public seaplane bases (`225`), while deliberately filtering out `6,962` small private landing strips and `5,010` private heliports lacking instrument procedures — whereas **Garmin Helicopter Americas (`19,131`)** includes virtually the entire FAA CIFP `PA+HA` universe (`8,004` private airports + `5,638` private heliports).
3. **Garmin FW vs. Jeppesen FW divergence (`5,824` shared, `1,172` Garmin-only, `1,822` Jeppesen-only):**
   - Garmin FW includes `+883` more private airports and `+213` more public seaplane bases than Jeppesen FW (`225` vs. `12`).
   - Jeppesen FW includes **`+1,460` more private heliports** (`2,056` vs. `637`) and **`29` non-NASR US facilities** (including restricted military airfields such as `KXTA` Groom Lake/Area 51 at `37.2330, -115.7925`, `KIKR` Kirtland military ICAO, `FORT`, `HOUM`, `LZ93`, `MSP6`).
4. **Runway Equivalence:**
   - **Dynon `2601` vs. FAA NASR `2601`:** `13,070 / 13,471` airports (`97.02%`) have identical sorted runway-length arrays (`16,192` runways); the 3% delta consists of helipads (`H1`) or closed/auxiliary pads omitted from fixed-wing runway lists.
   - **Garmin FW `2601` vs. FAA NASR `2601`:** Excluding `641` heliports (which store `0` in the fixed-wing runway length field), **`6,308 / 6,354` (`99.28%`)** of US airports match FAA NASR runway length within `±5 ft`.

---

## 2. Instrument Procedures (SIDs, STARs, IAPs, WAAS LPV) — Largest Substantive Vendor Addition

Using the verified sequential walk of Garmin `ADB2` Table 10 (verified exact to the final byte across all 4 files: `Garmin_FW` 13,177/13,177, `Jepp_FW` 16,378/16,378, `Garmin_Heli` 22,233/22,233, `Jepp_Heli` 15,221/15,221):

| US Procedure Metric (AIRAC 2601) | FAA CIFP `2601` | Dynon `2601` | Garmin FW | Jeppesen FW | Garmin Heli | Jeppesen Heli |
|---|---:|---:|---:|---:|---:|---:|
| **Airports with IAPs** | 3,016 | 0 | **3,829** *(+821)* | **3,919** *(+911)* | **3,829** *(+821)* | **3,914** *(+910)* |
| CIFP IAP Airports Missing (in US region) | 0 | 3,016 | **0** *(8 are Far Pacific `NSTU`/`PKMJ`/`PT*` outside `ATATL`)* | **0** *(same 8 region codes)* | **0** | 4 |
| **Airports with SIDs / ODPs** | 542 | 0 | **1,286** *(+741)* | **1,307** *(+774)* | **1,286** *(+741)* | **1,307** *(+774)* |
| **Airports with STARs** | 480 | 0 | **478** *(+1)* | **477** *(+1)* | **478** *(+1)* | **477** *(+1)* |
| **Airports with WAAS LPV / LP FAS** | 2,317 | 0 | **2,901** *(+584; 5,615 blocks)* | **2,972** *(+655; 5,670 blocks)* | **2,901** *(5,615 blocks)* | **2,972** *(5,670 blocks)* |
| **FAA `Not_In_CIFP_2601.xlsx` Exclusive Airports Covered** | 0 / 10 | 0 / 10 | **10 / 10 (100%)** | **10 / 10 (100%)** | **10 / 10 (100%)** | **10 / 10 (100%)** |

### Independent Source Attribution of the `+821` Extra IAPs and `+741` Extra SIDs (Garmin FW)
- **Extra IAP Airports (`+821` in Garmin FW; `+911` in Jeppesen FW):**
  - **568 Private/EMS Hospital Heliports** (`540` `H/PR/PR` + `28` `H/PU/PR`; `646` in Jeppesen): Special Point-in-Space (PinS) Copter RNAV/LPV approaches operated by hospital/EMS/private sponsors, not published in public FAA CIFP.
  - **131 US Military Airfields** (`63` Army `MA`, `36` Navy `MN`, `32` Air Force `MR`): Sourced from **DoD / NGA FLIP / DAFIF**, which FAA explicitly excludes from public CIFP.
  - **64 Private Airports + 26 Public Airports**: FAA **Special / Private** instrument approaches and **public procedures omitted from CIFP**.
- **Extra SID Airports (`+741` in Garmin FW; `+774` in Jeppesen FW):**
  - **600 Heliports** (`570` `H/PR/PR` + `30` `H/PU/PR`): Copter Obstacle Departure Procedures (ODPs).
  - **69 Public-Use Airports** (`43B`, `6S8`, `KACY`, `KALW`, `KAST`, `KAVL`, `KBED`, `KBGR`, `KBIL`, etc.): Non-RNAV / textual ODPs and conventional SIDs omitted by FAA — independently verified against FAA's own `Not In CIFP_2601.xlsx` (`760` omitted procedures across `495` airports; e.g., `43B DEB2` and `6S8 BIL5` appear explicitly in `Not In CIFP_2601.xlsx` and are present in both Garmin and Jeppesen!).
  - **48 US Military Airfields** (`KADW`, `KBAB`, `KDOV`, `KHIF`, `KDMA`, etc.): DoD military SIDs.

---

## 3. NAVAIDs, Waypoints, Airways, and Frequencies

| Category (US, Cycle 2601) | FAA NASR | FAA CIFP | Dynon (`2601` → `2613`) | Garmin FW | Jeppesen FW |
|---|---:|---:|---:|---:|---:|
| **VOR / DME / TACAN (+ILS-DME)** | 1,143 *(ex ILS-DME)* | 2,087 | 1,011 → **1,929** *(added 927 ILS-DMEs in 2613)* | **2,079 / 2,087** (99.62%, **0** freq diffs) | **2,078 / 2,087** (99.57%, **0** freq diffs) |
| **NDBs** | 417 | 409 | **409 / 409** (473 total w/ border/NDB-DME) | 398 / 409 (97.3%) | 387 / 409 (94.6%) |
| **Enroute Waypoints (`EA`)** | 69,896 *(all fixes)* | 32,142 | 31,482 / 32,142 (97.9%) | **32,033 / 32,142 (99.66%)** | **28,377 / 32,142 (88.29%)** |
| **VFR Waypoints (`VP...`)** | 654 | 0 | **654 / 654 (100.0%)** (`680` in `2613`) | Included in `T15` | Partial |
| **US Airways** | 1,466 | 1,466 | **0** | **1,466 / 1,466 (100.00%)** | **1,466 / 1,466 (100.00%)** |
| **Airport Frequencies** | `FRQ`+`AWOS`+`APT` | `PV` | **16,110 / 16,111 (99.99%)** match NASR | `T10` bit 1 (`10 kHz`/`5 kHz` VHF coding) | Same `ADB2` format |

- **Verified root cause of Jeppesen's `-3,694` CIFP Enroute Waypoints:** Independent breakdown by ARINC 424 `Waypoint Type` proved **`3,014 / 3,694 (81.6%)`** are `W  ` (Uncharted / Computer Navigation Fixes / CNFs, predominantly Alaska `PA` and US charting CNFs) and `580` are `R  ` (blank-usage RNAV fixes) that Jeppesen filters out when unused on active routes, whereas Garmin retains `99.66%` of FAA CIFP enroute waypoints.

---

## 4. Airspace Boundaries

| Airspace Metric | FAA CIFP (`2601` / `2613`) | FAA NASR SHP / ADDS | Dynon (`2601` / `2613`) | Garmin FW (`2601`, US) | Jeppesen FW (`2601`, US) |
|---|---:|---:|---:|---:|---:|
| **Controlled Airspace** | **1,280** / **1,281** (`UC`) | 5,608 / 5,625 *(incl. Class E)* | **1,280** / **1,281** *(100.0% 1-to-1 with CIFP)* | **2,078** *(+798 vs CIFP)* | **2,029** *(+749 vs CIFP)* |
| **Special Use Airspace (SUA)** | **1,579** / **1,588** (`UR`) | 1,547 *(ADDS live)* | **1,579** / **1,588** *(100.0% 1-to-1 with CIFP)* | **1,701** *(+122 vs CIFP)* | **1,627** *(+48 vs CIFP)* |

- **What Garmin adds to US Airspace:** Decoding `T39` type enums (`T60`) revealed Garmin's `+798` US Controlled Airspace volumes include **843 Class D**, **520 Class C**, **460 Class B**, **100 TRSAs**, **50 Special/SFRA volumes**, **37 Class E**, and **65 CTA/TMA/CTR/Class A** volumes — incorporating TRSAs, SFRAs, and extra shelf subdivisions absent from FAA CIFP `UC`. Dynon matches FAA CIFP `UC` (`1,280`/`1,281`) and `UR` (`1,579`/`1,588`) to the exact single volume.

---

## 5. Obstacles & Power / HOT Lines

| Obstacle Metric (Cycle `2601` / `26B1`) | FAA DOF `251221` (deduped) | Dynon OB `2601` | Garmin `ODB2` Fixed-Wing | Garmin `ODB2` Helicopter |
|---|---:|---:|---:|---:|
| **Total Worldwide Point Obstacles** | 625,347 *(US/CA/MX/Carib)* | 190,327 | **445,296** (`440,630` recs + groups) | **2,281,807** (`2,275,434` recs + groups) |
| **FAA DOF `>= 200 ft AGL` (US `ctry=US`)** | 173,715 *(190,318 w/ CA/MX/Carib)* | **190,327** *(100.00% match DOF)* | **172,058** (`99.05%` of US `>=200 ft`; 100.00% AGL exact) | **171,958** (`98.99%` of US `>=200 ft`) |
| **FAA DOF `< 200 ft AGL`** | 435,029 | **0** | **0** *(strict 200 ft AGL cutoff)* | **334,209** *(down to 25 ft AGL; 506,167 total FAA)* |
| **Core-US Non-FAA Point Obstacles (`32.5°–41.5°N`, zero border overlap)** | 0 | **0** | **296** (`227` `G-` towers/turbines/bldgs `>=200 ft`) | **6,080** (`5,926` `G-`; **5,727** `<200 ft` down to 35 ft) |
| **Power / HOT Line Vectors (`P...`, N. America)** | **0** | **0** | **2,522** polylines | **3,538** polylines |
| **Median Coord Error vs. FAA DOF** | 0.0 m | **0.305 m** (`float32`) | **0.0066 m (6.6 mm)** (`int32` semicircles) | **0.0066 m (6.6 mm)** (`int32` semicircles) |

- **Independent verification of Garmin's `18,260` "missing" DOF `>=200 ft` records:** Checking the DOF country field proved **`13,485`** are Canada (`CA`, replaced by Garmin with `EC`/`G-`), **`1,191`** are Mexico (`MX`, replaced with `AMX-`), and **`1,927`** are Caribbean/Pacific (`PR`, `CU`, `DO`, etc., replaced with `AP-`/`AD-`/`AB-`). Only **`1,657` (`0.95%`)** of actual `ctry=='US'` `>=200 ft` FAA DOF structures were absent/merged as grouped records.
- **Independent verification of Dynon `2607` vs. FAA DOF `261122`:** `201,465 / 201,465 (100.00%)` matched in FAA DOF `261122` (`201,451` unique ORS `>= 200 ft` + `14` cross-state duplicate entries), median error `0.306 m`.

---

## 6. Coordinate Precision & Quantization Analysis

| Dataset / Format | Coordinate Representation | Theoretical Resolution | Empirical Median Error vs. FAA | Empirical Max Error vs. FAA |
|---|---|---|---:|---:|
| **FAA NASR / CIFP / DOF** | Decimal / `0.0001″` (`NASR`), `0.01″` (`CIFP`/`DOF`) | `0.003 m` (`NASR`) / `0.31 m` (`CIFP`/`DOF`) | Reference (`0 m`) | Reference (`0 m`) |
| **Dynon `av_database.db`** | IEEE-754 `float32` degrees | `~0.4–0.9 m` at US lat/lon | **0.220 m** (apts) | **0.875 m** *(pure rounding)* |
| **Dynon `ob_database.db`** | IEEE-754 `float32` degrees | `~0.4–0.9 m` at US lat/lon | **0.305 m** (obs) | **2.040 m** *(pure rounding)* |
| **Garmin `ADB2` (`Garmin_FW`)** | 24-bit lat (`90/2^23`), 25-bit lon (`180/2^24`) | `1.19 m` (half-step `0.60 m`) | **0.825 m** (apts), **0.845 m** (VORs) | **1.618 m** *(pure quantization)* |
| **Jeppesen `ADB2` (`Jepp_FW`)** | Same 24/25-bit `ADB2` semicircles | `1.19 m` | **0.843 m** (apts) | **2,325.8 m** (`p99 = 66.3 m` — *non-FAA coordinates!*) |
| **Garmin `ODB2` (FW & Heli)** | 32-bit signed semicircles (`180/2^31`) | `0.0093 m` (`9.3 mm`) | **0.0066 m (6.6 mm)** | **0.0125 m (12.5 mm)** *(pure quantization)* |

---

## 7. Supplementary Commercial & Operational Metadata

1. **Garmin AOPA US Airport Directory (`AIRPORT_DIRECTORY1`, Cycle `26D1`, `5,159` XMLs):**
   - Covers `5,159` US airports (`5,071` frequency lists, `5,039` airport contact/phone lists) and embeds rich commercial non-FAA FBO directory content (`<fbo_list>`: FBO business names, phone/fax, ARINC frequencies, operating hours, fuel brands such as `AvFuel`, credit cards, line services like deicing/GPU/hangar/customs, amenities like Wi-Fi/cafe/conference rooms/pilot supplies, and courtesy/rental car agencies). None of this commercial business metadata exists in FAA NASR or CIFP.
2. **Dynon FAA NASR Remarks (`Type 12` String Pool):**
   - Embeds FAA NASR `APT_RMK` / Airport Facility Directory remarks for **`12,604 / 13,319` (`94.6%`)** of US airports (`2613`), including clearance delivery phone numbers, noise abatement, bird hazards, and runway notes — all sourced directly from FAA NASR.
3. **Garmin `ADB2` Avionics Infrastructure Tables:**
   - Embedded **IGRF magnetic model parameters** (`T75` `006-D0159-05`, `T100` `006-D2658-03`) + `2°×2°` MagVar grid (`T76`).
   - **CPDLC / FANS 1/A Data-Link Logon Tables** (`T86`: 100 entries; `T96`: 82 entries) for oceanic/continental ATC data link.
   - **SBAS Provider Table** (`T79`: `WAAS`, `EGNOS`, `MSAS`, `GAGAN`) and **Data Source Provenance Enum** (`T83`: `JEPPESEN`, `FAA`, `NAVBOX`, `ARNVDATA`).
