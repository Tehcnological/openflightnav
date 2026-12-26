# Data Source Provenance, Licensing & International Expansion Audit

Every data source ingested by OpenFlightNav is audited for **ingestion rights**, **redistribution rights**, **commercial-use permissions**, and **scope limitations** before inclusion.

---

## 1. Audited Core Sources (Enabled in Default US Builds)

| Source | Authority | License / Legal Basis | Ingestion | Redistribution | Commercial Use | Update Cadence | Notes & Caveats |
|---|---|---|---|---|---|---|---|
| **FAA NASR 28-Day Subscription** (`APT_*`, `FRQ`, `AWOS`, `ATC_*`, `CLS_ARSP`, etc.) | Federal Aviation Administration (AIS) | **U.S. Government Public Domain** (`17 U.S.C. § 105`) | Permitted (free) | Permitted | Permitted | 28-day AIRAC | Non-operational research/planning; includes 134 border/Pacific non-US facilities published by FAA. |
| **FAA CIFP (ARINC 424-18)** (`FAACIFP18`) | Federal Aviation Administration (AIS) | **U.S. Government Public Domain** (`17 U.S.C. § 105`) | Permitted (free) | Permitted | Permitted | 28-day AIRAC | Underlying FAA data is public domain; AEEC ARINC 424 specification document itself is copyrighted (OpenFlightNav implements an independent open parser, does not redistribute the AEEC spec). Excludes DoD DAFIF and FAA Order 8260.60 restricted Special Procedures. |
| **FAA Class Airspace Shapefiles** (`Class_Airspace.shp/.dbf`) | Federal Aviation Administration (AIS) | **U.S. Government Public Domain** (`17 U.S.C. § 105`) | Permitted (free) | Permitted | Permitted | 28-day AIRAC | Complete Class B/C/D/E 3D polygonal boundaries. |
| **FAA ADDS Boundary & SUA Layers** | FAA Aeronautical Data Delivery Service | **U.S. Government Public Domain** (`17 U.S.C. § 105`) | Permitted (free) | Permitted | Permitted | 28-day AIRAC | Supplies TRSAs, 14 CFR Part 93 SFRAs/SATRs, and NSAs omitted from CIFP `UC`. |
| **FAA Digital Obstacle File (DOF)** (`DOF.DAT`) | Federal Aviation Administration (AIS) | **U.S. Government Public Domain** (`17 U.S.C. § 105`) | Permitted (free) | Permitted | Permitted | 56-day (plus daily update) | Covers `~625,000+` all-altitude US obstacles (including `<200 ft` airport/OE/AAA structures); includes ~3.7k Canadian/Mexican border structures published by FAA. |
| **IAGA IGRF-14 Coefficients** (`igrf14coeffs.txt`, bundled) | IAGA Working Group V-MOD / NOAA NCEI | **Open Scientific Public Model** | Permitted (free) | Permitted (with attribution) | Permitted | 5-year epoch (`2025.0–2030.0`) | Official international scientific standard for Earth's large-scale core field; does not model local crustal anomalies or aircraft compass deviation. |
| **USGS 3DEP / NASA SRTM `.hgt` Terrain Tiles** (optional offline) | USGS / NASA | **U.S. Government Public Domain** (`17 U.S.C. § 105`) | Permitted (free) | Permitted | Permitted | Static / periodic | Loaded offline from user-supplied directory; returns explicit `DataQuality.MISSING` when absent. |

---

## 2. Evaluated Non-Default / Quarantined Sources (Excluded from Default Core)

| Source | License / Restriction | Status in OpenFlightNav | Reason |
|---|---|---|---|
| **OpenStreetMap** (`aeroway=*`, `power=line`) | **ODbL 1.0** (Share-Alike) | **Not bundled; strictly opt-in if added** | Mixing ODbL features into public-domain SQLite tables could impose share-alike obligations on derivative databases; must remain isolated if ever queried. |
| **OpenAIP** | **CC BY-NC-SA** (Non-Commercial) | **Excluded from core** | Non-commercial restriction conflicts with Apache-2.0 / permissive research-to-commercial reuse. |
| **AOPA Airport Directory** | Proprietary / Commercial License | **Excluded** | Free for human browsing at `aopa.org/destinations`, but Terms of Use prohibit scraping and avionics/SDK redistribution. |
| **FAA Order 8260.60 Special Procedures & DoD DAFIF** | Sponsor-Restricted / NGA Restricted | **Excluded** | Not publicly distributable in digital form without FAA/sponsor/NGA authorization. |
| **Garmin / Jeppesen / Dynon Vendor Databases** | Proprietary / EULA-Restricted | **Strictly Excluded & Gitignored** | OpenFlightNav NEVER ingests, redistributes, or targets proprietary avionics database formats. |

---

## 3. International Public Data Expansion Roadmap (Future Optional Modules)

OpenFlightNav deliberately focuses v0.1 on **production-grade US FAA coverage** without compromising schema rigor for premature global breadth. Future modular regional compilers can target authoritative public international sources where redistribution terms are verified:

1. **United Kingdom (NATS UK AIP / eAIP):** Free public web eAIP + UK CAA Open Data; verify Crown Copyright / Open Government Licence (OGL v3.0) applicability to specific datasets before automated redistribution.
2. **European Union / EUROCONTROL EAD & National Open AIPs:** Several EU member states (e.g., France SIA, Germany DFS open portals, Netherlands LVNL, Switzerland Skyguide, Norway Avinor) publish AIXM 5.1 / open airspace under national open-data licenses, while EUROCONTROL EAD Basic requires registration and restricts commercial redistribution—per-country license audit required.
3. **Australia (Airservices Australia) & New Zealand (Airways NZ):** Publish free eAIPs; check specific Crown/commercial redistribution clauses before bulk bundling.
4. **Canada (NAV CANADA):** Publishes web eAIP and CFS/CAP for personal viewing, while bulk digital aeronautical data redistribution is commercially licensed (`NAV CANADA` data license)—must **not** be scraped or assumed public domain.
5. **Global Airport Baseline (`OurAirports`):** Public Domain (`Unlicense` / CC0) community airport & runway catalog suitable as a clearly tagged `PERMISSIVE_OPEN` non-authoritative fallback outside the US.
