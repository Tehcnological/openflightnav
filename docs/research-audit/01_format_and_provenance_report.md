# Database Format, Integrity, and Provenance Report

## 1. Dataset Acquisition & Cryptographic Provenance

All 19 primary datasets were obtained directly from official, publicly accessible FAA, Dynon Avionics, and Garmin CDN endpoints without purchases, paid subscriptions, or authentication bypasses. Complete cryptographic hashes and cycle metadata are summarized below.

| Vendor | Dataset | Cycle / Version | Effective – Expires | Size (Bytes) | SHA-256 (first 16 hex) |
|---|---|---|---|---:|---|
| **Dynon** | US Aviation/Obstacle (Experimental) `FAA_av2613_ob2607.duc` | `2613` / `OB 2607` | 2026-12-24 – 2027-01-20 / 02-17 | 9,224,416 | `d6103f6c86d46ab3` |
| **Dynon** | US Aviation/Obstacle (STC Certified) `FAA_av2613_ob2607.duc` | `2613` / `OB 2607` | 2026-12-24 – 2027-01-20 / 02-17 | 9,224,416 | `d6103f6c86d46ab3` *(identical)* |
| **Dynon** | US Aviation/Obstacle (Historical Match) `FAA_av2601_ob2601.duc` | `2601` / `OB 2601` | 2026-01-22 – 2026-02-18 / 03-18 | 9,099,286 | `1866e7b9eb0af5a7` |
| **Garmin** | Aviation Trainers Launcher v4 (`GarminTrainerLauncherSetup.exe`) | v4 (Nov 13, 2026) | Built 2026-11-12 | 165,782,760 | `8f94317c06e6f197` |
| **Garmin** | Navigation DB, Transatlantic (`ADB2`, `006-D5159-43`) | `2601` | 2026-01-22 – 2026-02-19 | 16,973,825 | `7511060aa22afc74` *(feed-verified)* |
| **Garmin/Jeppesen** | Jeppesen Worldwide Navigation (`ADB2`, `006-D5159-00`) | `2601` | 2026-01-22 – 2026-02-19 | 27,309,746 | `9576f816b8b20125` *(feed-verified)* |
| **Garmin** | Navigation DB, Helicopter Americas (`ADB2`, `006-D5307-34`) | `2601` | 2026-01-22 – 2026-02-19 | 12,264,772 | `fa7ef2c78e2607b8` *(feed-verified)* |
| **Garmin/Jeppesen** | Jeppesen Helicopter Americas (`ADB2`, `006-D5307-01`) | `2601` | 2026-01-22 – 2026-02-19 | 11,932,203 | `101127e91eae070f` *(feed-verified)* |
| **Garmin** | Obstacle/HOT Lines, Fixed-Wing WW (`ODB2`, `006-D4731-15`) | `26B1` | 2026-01-22 – 2026-03-19 | 18,585,685 | `f37611d150a167ef` *(feed-verified)* |
| **Garmin** | Obstacle/HOT Lines, Helicopter WW Basic (`ODB2`, `006-D4731-35`) | `26B1` | 2026-01-22 – 2026-03-19 | 95,110,405 | `f77def8e26a355bd` *(feed-verified)* |
| **Garmin/AOPA** | Airport Directory, AOPA US (`AIRPORT_DIRECTORY1`, `006-D1430-15`) | `26D1` | 2026-01-22 – 2026-03-19 | 11,090,063 | `04e0c7bc52bd60f5` *(feed-verified)* |
| **FAA** | NASR 28-Day Subscription CSV (`22_Jan_2026_CSV.zip`) | `2601` | 2026-01-22 – 2026-02-19 | 21,949,766 | `7fcd8d8137f82457` |
| **FAA** | CIFP ARINC 424-18 (`CIFP_260122.zip`) | `2601` | 2026-01-22 – 2026-02-19 | 9,122,756 | `f7ef35c66f3e7870` |
| **FAA** | NASR Class Airspace Shapefiles (`2026-01-22`) | `2601` | 2026-01-22 – 2026-02-19 | 142,787,556 | `9ce77b5a82c3be3d` |
| **FAA** | Digital Obstacle File (`DOF_251221.zip`) | 56-day (`2601`) | 2025-12-21 – 2026-02-15 | 29,620,887 | `34b0b06c3f7d1bfc` |
| **FAA** | NASR 28-Day Subscription CSV (`24_Dec_2026_CSV.zip`) | `2613` | 2026-12-24 – 2027-01-21 | 22,619,514 | `9acfd0b70ccf8759` |
| **FAA** | CIFP ARINC 424-18 (`CIFP_261224.zip`) | `2613` | 2026-12-24 – 2027-01-21 | 9,071,392 | `e1cddcee5fdcc0ae` |
| **FAA** | NASR Class Airspace Shapefiles (`2026-12-24`) | `2613` | 2026-12-24 – 2027-01-21 | 150,804,131 | `f1853fe928bb25df` |
| **FAA** | Digital Obstacle File (`DOF_261122.zip`) | 56-day (`2607`) | 2026-11-22 – 2027-01-17 | 31,776,743 | `fd02bd9da77d9eda` |

### Applicable Usage Terms & Licensing
- **FAA NASR / CIFP / DOF:** US Government works (public domain in the United States, free distribution). FAA's `CIFP Disclaimer.pdf` and `NASR README.txt` specify that raw CIFP/NASR files are *not* directly flight-certified for operational navigation without DO-200 processing/validation by an approved data house or avionics provider.
- **Dynon Avionics:** Published free of charge on `dynonavionics.com` (Experimental/LSA) and `dynoncertified.com` (STC-approved) on the FAA 28-day cycle. Both URLs served **byte-for-byte identical** `FAA_av2613_ob2607.duc` packages (`SHA-256 = d6103f6c86d46ab3...`).
- **Garmin Aviation Trainers v4:** Free Windows training software distributed on `garmin.com` / `download.garmin.com`. The embedded MSI EULA restricts usage to offline training/familiarization ("not for navigation") and includes standard reverse-engineering clauses *"except to the extent the foregoing restriction is expressly prohibited by applicable law."* All databases downloaded from `https://download.garmin.com/avtrainer/db_man/v2/database_feed.json` (`published_datetime: 2026-11-05T11:12:20Z`) were verified against Garmin's published SHA-256 hashes and analyzed strictly read-only offline with no modification, redistribution, or operational avionics use.

---

## 2. Structural & Cryptographic Analysis (Compilation vs. Compression vs. Encryption vs. Integrity)

A central methodological requirement of this campaign was **not to infer encryption merely from high entropy or unreadable binary data**. Empirical testing refuted common public speculation that either vendor encrypts these databases:

| Format | Observed Entropy | Encryption? | Compression? | Integrity / Signatures? | Compilation / Encoding |
|---|---:|---|---|---|---|
| **Dynon `.duc`** | 7.98 bits/B *(due to inner zlib)* | **No** | Standard ZIP (`STORE`, method 0) wrapping two `.dup` files | Standard ZIP CRC-32 per entry | Plain ZIP container |
| **Dynon `.dup`** | 7.98 bits/B *(compressed stream)* | **No** *(full `zlib` decompresses with 0 trailing bytes)* | Single standard `zlib` (`0x78 0x9c`) deflate stream (`~2.4x` AV, `~2.6x` OB) | 16-bit header/table checksums (`+0xb1`, `+ft+0x6d`, `+data-2`). **No payload cryptographic signature** (verified: pre-table `0xb9..ft_off` block is byte-identical between `av_data` and `ob_data`!) | Linked-section C-struct binary (`av_database.db` v17, `ob_database.db` v16) with `float32` coords & length-prefixed string pool (`Type 12`) |
| **Garmin `ADB2`** (`nav_db2.bin`) | **6.67–6.77 bits/B** | **No** | **No whole-file compression**; bit-packed records + Huffman-coded string pool (`T2`/`T3`) | **Bitwise-inverted IEEE CRC-32** (`~zlib.crc32(data[:-4]) & 0xFFFFFFFF`) at EOF — **verified 4/4 exact match**. No embedded crypto signature | 102-table compiled relational/spatial binary (`0x208` directory of 9-byte descriptors), 24/25-bit semicircle coords, 6-bit prefix-bucketed idents |
| **Garmin `ODB2`** (`terrain.odb`) | **5.75–5.88 bits/B** | **No** | **No whole-file compression**; delta-coded polyline vertices on HOT lines | **Bitwise-inverted IEEE CRC-32** (`~zlib.crc32(data[:-4]) & 0xFFFFFFFF`) at EOF — **verified exact match**, plus 250-byte (`0xfa`) metadata trailer | Spatial quadtree (`root_off` @ `+0x0a`) over 37-byte point obstacles (`03`) and `39 + 8*N`-byte HOT power lines (`04`) with 32-bit semicircle coords |
| **Garmin `AIRPORT_DIRECTORY1`** (AOPA) | 7.97 bits/B *(ZIP deflate)* | **No** | **Standard ZIP (`DEFLATE`)** of 5,159 plain UTF-8/ISO-8859-1 XML files | **Bitwise-inverted IEEE CRC-32** (`~zlib.crc32(data[:-4]) & 0xFFFFFFFF`) at EOF — **verified exact match**, plus 250-byte Garmin trailer | Standard ZIP + Garmin XML schema `AirportDirectory/v3` |

### Detailed Format Specifications (Verified)

#### A. Dynon `.duc` / `.dup` / `av_database.db` / `ob_database.db`
1. **Outer `.duc`:** Standard PKZIP archive (`PK\x03\x04`, uncompressed `STORE`) containing `av_data_FAA_<cycle>.dup` and `ob_data_FAA_<cycle>.dup`.
2. **`.dup` container:**
   - `+0x00`: Magic `0xd0d0dede` (LE), version `3`, sub-version `12`, type byte `+0x09` (`0x03` = AVDATA, `0x05` = OBDATA).
   - `+0x12`, `+0x16`: Unix timestamps for effective start (`2026-12-24T08:00:00Z`) and expiration (`2027-01-20T08:00:00Z`).
   - `+0x21`: `u32` offset `ft_off` to the file table (`0x8555` in Cycle `2601`, `0xa235` in Cycle `2613`).
   - `+0x31..0xb0`: ASCII description (`"AVDATA 2026-12-24 - 2027-01-20: FAA"`) and category (`"AVDATA"`).
   - `+0xb9..ft_off`: Static header block (`33,948` bytes / `34` entries in `2601`; `41,340` bytes / `40` entries in `2613`) that is **byte-for-byte identical** between `av_data` and `ob_data` of the same release — ruling out a per-payload digital signature.
   - `ft_off`: Magic `ad ad ab ab`, `+0x0d` (`u64`) payload offset (`0x9f9d` in `2601`, `0xbc7d` in `2613`), `+0x15` (`u64`) decompressed size, `+0x1d` (`u64`) compressed size, `+0x25` inner filename (`av_database.db` / `ob_database.db`).
   - `data_off..EOF`: Single standard `zlib` stream decompressing cleanly to `decomp_size` with `0` trailing bytes.
3. **Decompressed `av_database.db` (v17, 16.55 MB) & `ob_database.db` (v16, 5.90 MB):**
   - Header (`0x00..0x4d`): version (`17`/`16`), build Unix timestamp, cycle integer (`2613`/`2607`), exact file size (`u64`), bounding box (`4 × float32`), followed by a singly linked list of 20 typed sections (`start`, `length`, `next_section` pointers):
     - `Type 0` Airports (`92 B` in `2601`, expanded to `100 B` in `2613`), `Type 1` Runways (`224 B`), `Type 2` Frequencies (`24 B`), `Type 3` VOR/DME/TACAN (`64 B`), `Type 4` NDB (`40 B`), `Type 5` Waypoints (`36 B`), `Type 6` Obstacles (`28 B`, in `ob_database.db`), `Type 7` Class Airspace (`88 B`), `Type 8` SUA (`92 B`), `Type 9` empty (`0 B`), `Type 10` Polygon Vertices (`8 B`, `2 × float32`), `Type 12` String Pool (`u16` length-prefixed ASCII), `Type 16` VFR Waypoints (`32 B`), `Type 18` Cumulative Polygon Perimeter Cache (`4 B` float per vertex), `Type 19` Metadata (`20 B`), `Type 31/32` ARTCC (`24 B`), `Type 33/34` FSS (`20 B`), `Type 35` ILS (`60 B` in `2601`, `68 B` in `2613`), `Type 38` ARINC-style Airspace Arc/Line Segments (`32 B`).

#### B. Garmin `ADB2` (`nav_db2.bin`)
- **Header (`0x000..0x207`):** 128-byte character map (`0x00..0x7f`), cycle `u16` (`2601` @ `0x81`), effective/expiration/build dates (`0x83..0x92`), region string (`ATATL-ADB2`, `AWW-ADB2`, `AAMR-H-ADB2`, `AAMRH-ADB2`), copyright (`Garmin Ltd.` vs. `Jeppesen`), support contact (`avnotes@garmin.pagerduty.com`).
- **Master Table Directory (`0x208..0x59d`):** `102` entries × `9 bytes` (`offset: u32`, `rec_size: u16`, `rec_count: u24`).
- **Core Relational/Spatial Tables:**
  - `T7` Airports (`36 B`), `T10` Variable-Length Airport Detail Blob (`7.73 MB` in `Garmin_FW`; bitmask-prefixed sub-sections: bit 0 Runways, bit 1 Frequencies, bit 2 MSA/Helipads, bit 4 ILS `22 B`, bit 6 Approaches, bit 7 STARs, bit 8 SIDs, bit 9 WAAS/LPV FAS `43 B` — sequential walk verified 100% exact to last byte across all 4 files; `byte 12 bit 7` distinguishes detail-blob vs. inline-pad records).
  - `T15` Waypoints (`21 B`), `T19` NDBs (`22 B`), `T25` VOR/DME/TACANs (`33 B`), each prefix-indexed by a `164`-bucket (`41 × 4`) table (`T4`, `T12`, `T16`, `T22`) storing `(c0, c1_hi2)` while the record stores the remaining 6-bit characters — decoded with **0 errors** across all 13,973 airports, 139,339 waypoints, 1,283 NDBs, and 4,924 VORs.
  - `T39` Controlled Airspace (`35 B`), `T40` SUA (`32 B`), `T41` Airspace Geometry (`1.01 MB`).
  - `T45` Airways (`9 B`, 5-char 6-bit ASCII-32 ident — **0 errors** across 7,533 airways) + `T46` Airway Legs (`6 B`).
  - `T75`/`T100` IGRF Magnetic Model Parameters (`006-D0159-05`, `006-D2658-03`), `T76` 2°×2° MagVar Grid, `T79` SBAS Providers (`WAAS`, `EGNOS`, `MSAS`, `GAGAN`), `T83` Data Source Enum (`JEPPESEN`, `FAA`, `NAVBOX`, `ARNVDATA`), `T86`/`T96` CPDLC/FANS Data-Link Logon Tables.
  - `T2` (`268 × 9 B`) + `T3` (`592 KB` in `Garmin_FW`): Bit-aligned Huffman-compressed string pool.
- **Coordinate Encoding:** 24-bit signed Latitude (`lat_raw * 90 / 2^23`) and 25-bit signed Longitude (`lon_raw * 180 / 2^24`), yielding uniform `0.0000107°` (`~1.19 m` quantization step, `~0.83 m` median error).

#### C. Garmin `ODB2` (`terrain.odb`)
- **Header (`0x00..0x117`):** Root quadtree offset at `+0x0a`, followed by 6 lookup tables (`ODB_T[0..5]`: 31 obstacle types, 5 power-line types, 7 markings, 11 lighting types, 4 source tags, 6 generic categories).
- **Spatial Quadtree:** Internal nodes (`tag=0x01`, 4 child pointers + subtree point/line counts) and Leaf nodes (`tag=0x02`, pointing to `u32` offset lists of point obstacles and HOT lines). Quadtree traversal verified `0` unknown tags across `4,831` FW leaves and `26,230` Helicopter leaves.
- **Point Obstacles (`tag=0x03`, `37 bytes`):** 14-byte ASCII ID (`A01-..` for FAA DOF, `EC..` Canada, `G-..` Garmin, `L..` international), 32-bit signed Garmin semicircles (`val * 180 / 2^31`, `~0.0066 m` median error), `u16` base ground elevation (`MSL - AGL`, verified 99.96% exact), `u16` AGL height (verified 100.00% exact), type/marking/lighting enums. Grouped/co-located clusters prepend a 1-byte group count (`>=2`).
- **Power / HOT Lines (`tag=0x04`, `39 + 8*N bytes`):** 14-byte `P...` ID, `u8` vertex count `N`, bounding box, and `N` delta-encoded 8-byte vertices.

---

## 3. Survey of Existing Public Documentation, Tools, & Read-Only Inspection Methods

1. **Existing public tools:** Open-source parsers are abundant for FAA formats (`PyARINC424`, `SwiftNASR`, `processFaaData`, `navdatareader`), while open tools for Garmin/Dynon avionics files (`jdmtool`, `airmate-navdata-sync`) focus on card transfer/sync rather than binary record parsing. Prior public commentary frequently mischaracterized both Dynon `.dup` and Garmin `ADB2`/`ODB2` as encrypted; our empirical inspection demonstrates both are unencrypted compiled formats.
2. **Lawful read-only inspection methods evaluated:**
   - **Method 1 — Official Trainer UI / `NavController` (exposed navigation information):** Garmin's official free V4 Launcher (`Launcher_v4`) exposes database feeds (`database_feed.json`), metadata (`Domain.AviationDatabases.dll`), and interactive navigator simulation (GTN Xi / TXi / GPS 175) suitable for spot-checking individual airports, procedures, and obstacles, though manual UI inspection cannot scale to 19,500+ airports and 500,000+ obstacles.
   - **Method 2 — Offline Read-Only Binary Structural Analysis (selected for full-population comparison):** Reading publicly distributed unencrypted binary tables directly (strictly offline, read-only, zero modification) enables exhaustive 100%-population quantitative comparison across every airport, runway, navaid, waypoint, airway, airspace, procedure, and obstacle record with mathematical reproducibility.
