# OpenFlightNav Schema v2 (`2.0.0`) — Production Cutover & Rollback Runbook

> **Scope & Safety Notice:** OpenFlightNav compiles publicly available U.S. Government aeronautical datasets (`17 U.S.C. § 105`) and IAGA IGRF-14 geomagnetic coefficients under **Apache-2.0**, with **zero** Esri/ArcGIS, MATLAB/MathWorks, or proprietary runtime/build dependencies. Neither OpenFlightNav nor independent geometric cross-checks (MATLAB/ArcGIS/d-TPP) establish FAA certification, RTCA DO-200B LOA assurance, obstacle clearance, or operational IFR navigation suitability.

---

## 1. Pre-Cutover Mandatory Gates

Do **not** promote staged Schema v2 SQLite databases (`cache/out_v2/`) into production (`cache/out/`) or merge `feat/procedure-geometry-v2` into `main` until every gate below is green:

| # | Gate | Verification Command / Artifact | Required Result |
|---|---|---|---|
| 1 | **OpenFlightNav Core & Nationwide Regression** | `.venv\Scripts\pytest.exe -v` + `.venv\Scripts\ruff.exe check src/ tests/ verification/` | `100%` pass (`0` errors, `0` silent conditional fabrications, `0` unsupported terminators across AIRAC `2601` & `2613`) |
| 2 | **Deterministic Reproducibility** | Re-compile AIRAC `2613` twice; compare SHA-256 | Byte-for-byte identical SQLite SHA-256 (`414b9a3fbc17af7eff663fd4f41b6f0c4e64128cde9ef125e3e128bf88a698e1` for `2613`; `2241c508aa705005077099b4f0fce836d2b1379c524a3e71215296c533d6a194` for `2601`) |
| 3 | **Independent Mathematical & GIS Verification** | `verification/verify_matlab_pathway.py` + `verification/verify_arcgis_pathway.py` (full multi-leg AIS once Product Files installed) | All preregistered thresholds met; every discrepancy investigated against authoritative ARINC 424-18 / FAA CIFP source (never blindly tuned to ArcGIS) |
| 4 | **Backward Compatibility (v1 ↔ v2)** | `tests/test_schema_v2_negotiation.py` + `tests/test_real_faa_regression.py` | `NavDatabase` reads both Schema `1.0.0` (`cache/out/`) and Schema `2.0.0` (`cache/out_v2/`); rejects unsupported `3.0.0`; `ProcedureLeg(**v1_dict)` works unchanged |
| 5 | **SightLine Schema-Aware Cache Invalidation** | SightLine `feat/openflightnav-schema-v2` `test_ofn_adapter.py` | Schema `1.0.0` and Schema `2.0.0` DBs write to isolated cache keys/directories and never cross-contaminate `is_missed_approach` flags |
| 6 | **Active Session Safety** | Verify no active SightLine training/evaluation run is reading `cache/out/` or `B:\sightline-work\venv` | `SightLine Session 1` Stage C / Wave 5E idle/complete before swapping `cache/out/` or upgrading `B:\sightline-work\venv` |
| 7 | **SkyCake & WebGlass Adoption Gates** | SkyCake `npm run typecheck && npm test && npm run build && npm run verify`; WebGlass `npm test` | `100%` pass, preserving resolved RF/AF/hold/missed geometry, distinct conditional-leg styling/semantics, and legacy JSON backward compatibility |

---

## 2. Atomic Staged Cutover Procedure

All production AIRAC artifacts remain under `cache/out/`. Perform cutover atomically while no downstream job is actively writing to `cache/out/`:

### Step 2.1 — Snapshot & Checksum Existing Schema v1 Databases
```powershell
$root = 'C:\Users\Chris\.cmdeck\projects\openflightnav'
New-Item -ItemType Directory -Force "$root\cache\out_v1_backup" | Out-Null
Copy-Item "$root\cache\out\openflightnav_*.sqlite" "$root\cache\out_v1_backup\" -Force
Get-FileHash "$root\cache\out_v1_backup\openflightnav_*.sqlite" -Algorithm SHA256 |
    Format-Table -AutoSize | Out-File "$root\cache\out_v1_backup\SHA256SUMS.txt" -Encoding utf8
```

### Step 2.2 — Validate Staged Schema v2 Databases Before Swap
```powershell
$py = "$root\.venv\Scripts\python.exe"
& $py -m openflightnav.cli validate "$root\cache\out_v2\openflightnav_2601.sqlite"
& $py -m openflightnav.cli validate "$root\cache\out_v2\openflightnav_2613.sqlite"
Get-FileHash "$root\cache\out_v2\openflightnav_*.sqlite" -Algorithm SHA256 |
    Format-Table -AutoSize | Out-File "$root\cache\out_v2\SHA256SUMS.txt" -Encoding utf8
```

### Step 2.3 — Atomic Swap into `cache/out/`
```powershell
foreach ($cyc in @('2601', '2613')) {
    $src = "$root\cache\out_v2\openflightnav_$cyc.sqlite"
    $tmp = "$root\cache\out\openflightnav_$cyc.sqlite.new"
    $dst = "$root\cache\out\openflightnav_$cyc.sqlite"
    Copy-Item $src $tmp -Force
    Move-Item $tmp $dst -Force
}
```

### Step 2.4 — Merge & Upgrade Consumers in Order
1. **OpenFlightNav:** Merge `feat/procedure-geometry-v2` into `main` and tag `v0.2.0` (retaining `v0.1.0` commit `52143a6` for instant rollback).
2. **SightLine:** Merge `feat/openflightnav-schema-v2` into `master` (adds schema-aware cache invalidation first), then upgrade `openflightnav` in `B:\sightline-work\venv` (`pip install --no-deps --editable C:\Users\Chris\.cmdeck\projects\openflightnav`) and re-run `pytest experiments/phase5/04-openflightnav-context/test_ofn_adapter.py`.
3. **SkyCake:** Merge `feat/openflightnav-v2-procedures` into `designs`, verify `npm run typecheck`, `npm test`, `npm run build`, and `npm run verify`.
4. **WebGlass:** Merge `feat/openflightnav-v2-procedures` into `main`, verify `npm test`.

---

## 3. Documented Rollback Procedure

Schema v2 is strictly additive and SightLine's schema-aware cache partitions v1 and v2 disk tiles into separate namespaces (`v2/` for Schema `1.x` vs `v3/schema_2_0_0/` for Schema `2.0.0`). Rollback is therefore **lossless, reversible, and non-destructive**.

### Scenario A — Database-Only Rollback (Revert `cache/out/` to Schema v1)
Use if an unexpected data regression is discovered in compiled v2 SQLite files while keeping the v2 SDK (which supports `SUPPORTED_SCHEMA_MAJORS = (1, 2)`):

```powershell
$root = 'C:\Users\Chris\.cmdeck\projects\openflightnav'
foreach ($cyc in @('2601', '2613')) {
    $bak = "$root\cache\out_v1_backup\openflightnav_$cyc.sqlite"
    $tmp = "$root\cache\out\openflightnav_$cyc.sqlite.rollback"
    $dst = "$root\cache\out\openflightnav_$cyc.sqlite"
    Copy-Item $bak $tmp -Force
    Move-Item $tmp $dst -Force
}
# Verify hashes match pre-cutover snapshot
Get-FileHash "$root\cache\out\openflightnav_*.sqlite" -Algorithm SHA256
# Verify SDK reads restored v1 DB cleanly
& "$root\.venv\Scripts\python.exe" -m openflightnav.cli validate "$root\cache\out\openflightnav_2613.sqlite"
```

Because SightLine keys tiles by `(CACHE_SCHEMA_VERSION, db_schema_version, airac_cycle, ...)`, reverting `cache/out/` to Schema `1.0.0` automatically switches SightLine back to its untouched v1 tile namespace with **zero** manual cache deletion required. (If rolling back on an older SightLine checkout predating schema-aware caching, delete `B:\sightline-work\phase5\cache\ofn\v2\` before re-running.)

### Scenario B — Full Code + Database Rollback (Revert OpenFlightNav to `v0.1.0`)
1. Restore Schema v1 SQLite files via Scenario A.
2. In OpenFlightNav, revert the merge commit on `main` (or check out pre-v2 commit `52143a6`):
   ```powershell
   git -C C:\Users\Chris\.cmdeck\projects\openflightnav revert -m 1 <merge-commit-sha>
   ```
3. Reinstall `openflightnav` in `B:\sightline-work\venv` if it was upgraded.
4. In SkyCake / WebGlass / SightLine, each downstream adoption is strictly additive and backward-compatible with v1/legacy data; reverting any individual downstream merge commit cleanly restores pre-v2 behavior without affecting the other repositories.

### Post-Rollback Verification Checklist
- [ ] `Get-FileHash cache\out\openflightnav_*.sqlite` matches `cache\out_v1_backup\SHA256SUMS.txt`.
- [ ] `NavDatabase(...).schema_version == "1.0.0"` and `validate_database(...)` passes.
- [ ] SightLine `pytest experiments/phase5/04-openflightnav-context/test_ofn_adapter.py` passes `100%` with zero stale-cache parity mismatches.
- [ ] Future AIRAC build (`openflightnav build ...`) runs with zero proprietary dependencies.
