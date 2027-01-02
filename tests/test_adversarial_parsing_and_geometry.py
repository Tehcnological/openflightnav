"""Adversarial & fuzzing test suite for OpenFlightNav parsers, geometry solvers, AIRAC, and DB validation.

Campaign: OpenFlightNav Navigation Geometry, Data Integrity & Reproducibility (Workstream E)
Covers:
  - CIFP ARINC 424-18 parser fuzzing (truncated/overlong/NUL/non-ASCII, invalid DMS, unknown terminators,
    malformed altitudes/courses/magvars, duplicate/decreasing seq_no, multiple MAPt, missing continuations, heliports)
  - Airspace parser & arc generator fuzzing (zero/negative radius, coincident endpoints, antimeridian arcs,
    malformed Shapefile & DBF bytes)
  - NASR & DOF malformed input resilience (invalid DMS, NaN/Inf/out-of-range coords, missing hemisphere)
  - Geometry solver adversarial inputs (RF r_diff>500m, start==end, center==start, NaN/Inf coords, unknown ZZ, etc.)
  - AIRAC calendar adversarial boundaries (leap years, 14-cycle years, 09:00:59Z vs 09:01:00Z, tzinfo)
  - Schema/DB adversarial validation (v3.0.0, corrupted metadata, R-Tree mismatch, tampered IGRF)
"""

from __future__ import annotations

import json
import random
import sqlite3
import struct
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from openflightnav import (
    CurrencyStatus,
    DisplayProfile,
    GeometryStatus,
    NavDatabase,
    ProcedureLegGeometry,
    approximate_conditional_leg_display,
    compile_airac,
    validate_database,
)
from openflightnav.airac import (
    assess_currency,
    cycle_for_date,
    cycle_from_id,
    cycles_in_year,
    next_cycle,
    prev_cycle,
)
from openflightnav.compiler.airspace import (
    _iter_shp_polygons,
    _read_dbf_records,
    _rings_to_geojson,
    ingest_class_airspace_shapefile_zip,
)
from openflightnav.compiler.cifp import (
    _airspace_ring,
    parse_arinc_alt,
    parse_arinc_course,
    parse_arinc_dist_or_time,
    parse_arinc_lat,
    parse_arinc_lat_hr,
    parse_arinc_lon,
    parse_arinc_lon_hr,
    parse_arinc_mag_var,
    parse_arinc_rnp,
    parse_arinc_vpa,
)
from openflightnav.compiler.dof import parse_dof_dms
from openflightnav.geo import METERS_PER_NM, geodesic_direct
from openflightnav.procedures.solvers import solve_transition_legs

SEED_FUZZ = 20260301


def _pad132(s: str) -> str:
    return (s + " " * 132)[:132] + "\n"


def _mk_leg(leg_id: int, seq_no: int, path_term: str, **overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": leg_id,
        "airport_id": "KTST",
        "proc_type": "IAP",
        "proc_id": "ADV",
        "route_type": "R",
        "transition_id": "",
        "seq_no": seq_no,
        "path_term": path_term,
        "fix_ident": f"F{seq_no}",
        "fix_lat_deg": None,
        "fix_lon_deg": None,
        "turn_dir": "",
        "turn_dir_valid": False,
        "course_deg": None,
        "course_is_true": True,
        "route_dist_nm": None,
        "hold_time_min": None,
        "arc_radius_nm": None,
        "theta_deg": None,
        "rho_nm": None,
        "rec_navaid": "",
        "rec_navaid_region": "K2",
        "rec_navaid_sec": "",
        "rec_navaid_lat_deg": None,
        "rec_navaid_lon_deg": None,
        "rec_navaid_dme_lat_deg": None,
        "rec_navaid_dme_lon_deg": None,
        "center_fix_lat_deg": None,
        "center_fix_lon_deg": None,
        "alt_desc": "",
        "alt1_ft": None,
        "alt1_ref": "",
        "alt2_ft": None,
        "alt2_ref": "",
        "trans_alt_ft": None,
        "speed_kt": None,
        "speed_desc": "",
        "vpa_deg": None,
        "rnp_nm": None,
        "los_flags": "",
        "is_missed_approach": False,
        "is_flyover": False,
        "fix_role": "",
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# 1. CIFP ARINC 424-18 Parser Fuzzing & Adversarial Inputs
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw_lat",
    [
        "N95000000",  # deg > 90
        "S90000001",  # > 90 deg south
        "N33600000",  # minutes == 60
        "N33990000",  # minutes == 99
        "N33006000",  # seconds == 60
        "N33009999",  # seconds == 99.99
        "N-1000000",  # embedded minus sign
        "N 1000000",  # embedded space
    ],
)
def test_cifp_lat_rejects_invalid_dms_and_out_of_range(raw_lat: str) -> None:
    """Invalid DMS (min>=60, sec>=60, |lat|>90, signed/spaced digits) MUST return None."""
    assert parse_arinc_lat(raw_lat) is None, f"Accepted invalid ARINC lat {raw_lat!r} -> {parse_arinc_lat(raw_lat)}"


@pytest.mark.parametrize(
    "raw_lon",
    [
        "E181000000",  # deg > 180
        "W180000001",  # > 180 deg west
        "W112600000",  # minutes == 60
        "E045006000",  # seconds == 60
        "W-12000000",  # embedded minus sign
    ],
)
def test_cifp_lon_rejects_invalid_dms_and_out_of_range(raw_lon: str) -> None:
    """Invalid DMS (min>=60, sec>=60, |lon|>180, signed digits) MUST return None."""
    assert parse_arinc_lon(raw_lon) is None, f"Accepted invalid ARINC lon {raw_lon!r} -> {parse_arinc_lon(raw_lon)}"


@pytest.mark.parametrize(
    "raw_lat_hr,raw_lon_hr",
    [
        ("N9500000000", "E18500000000"),
        ("N3360000000", "W11260000000"),
        ("S3300600000", "E04500600000"),
    ],
)
def test_cifp_highres_lat_lon_rejects_invalid_dms(raw_lat_hr: str, raw_lon_hr: str) -> None:
    assert parse_arinc_lat_hr(raw_lat_hr) is None
    assert parse_arinc_lon_hr(raw_lon_hr) is None


def test_cifp_field_parsers_malformed_values() -> None:
    """Adversarial inputs on altitude, course, magvar, dist/time, RNP, and VPA parsers."""
    assert parse_arinc_alt("FL999") == (99900.0, "FL")
    assert parse_arinc_alt("00000") == (0.0, "MSL")
    assert parse_arinc_alt("XXXXX") == (None, "UNK")
    assert parse_arinc_alt("FLABC") == (None, "UNK")
    assert parse_arinc_alt("     ") == (None, "UNK")
    assert parse_arinc_alt("\x00\x00\x00\x00\x00") == (None, "UNK")

    assert parse_arinc_rnp("ABC") is None
    assert parse_arinc_rnp("03") is None
    assert parse_arinc_rnp("-10") is None
    assert parse_arinc_dist_or_time("TABC") == (None, None)
    assert parse_arinc_dist_or_time("XXXX") == (None, None)
    assert parse_arinc_vpa("ABCD") is None
    assert parse_arinc_course("ABCD") == (None, False)
    assert parse_arinc_course("ABCT") == (None, False)
    assert parse_arinc_mag_var("X0100") is None
    assert parse_arinc_mag_var("EABCD") is None


def test_cifp_course_and_magvar_reject_out_of_range() -> None:
    """Out-of-range ARINC course (> 360 deg) and magvar (> 180 deg) must be rejected."""
    crs_bad, _ = parse_arinc_course("9999")
    assert crs_bad is None or crs_bad <= 360.0, f"Accepted invalid course 999.9 deg: {crs_bad}"
    mv_bad = parse_arinc_mag_var("E9999")
    assert mv_bad is None or abs(mv_bad) <= 180.0, f"Accepted invalid magvar 999.9 deg: {mv_bad}"


def test_cifp_non_ascii_bytes_must_not_shift_fixed_width_columns(tmp_path: Path) -> None:
    """Non-ASCII garbage in an earlier column MUST NOT shift fixed-width lat/lon column offsets!"""
    # Place 2 non-ASCII bytes (0xC3 0xA9) inside the airport name or filler before lat/lon?
    # Better: place 2 non-ASCII bytes in unused col 26-28 of a PC waypoint record (before col 32 lat!)
    wp = bytearray(b" " * 132)
    wp[0:6] = b"SUSAP "
    wp[6:13] = b"KTSTK2C"
    wp[13:18] = b"SHIFT"
    wp[19:22] = b"K20"
    wp[26:28] = b"\xff\xfe"  # Two invalid non-UTF8 / non-ASCII bytes BEFORE lat at col 32!
    wp[32:41] = b"N33410000"
    wp[41:51] = b"W112100000"

    cifp_zip = tmp_path / "non_ascii_cifp.zip"
    hdr01 = _pad132("HDR01FAACIFP18         P0132       2613").encode("ascii")
    hdr02 = _pad132("HDR0224-DEC-2026 21-JAN-2027").encode("ascii")
    with zipfile.ZipFile(cifp_zip, "w") as zf:
        zf.writestr("FAACIFP18", hdr01 + hdr02 + bytes(wp) + b"\n")

    out_db = tmp_path / "non_ascii.sqlite"
    compile_airac("2613", out_db, cifp_zip=cifp_zip)
    with NavDatabase(out_db) as db:
        wps = db.nearby_waypoints(33.6833, -112.1667, radius_nm=5.0)
        assert len(wps) == 1, (
            "Non-ASCII bytes shifted fixed-width column offsets so waypoint SHIFT was dropped or misparsed!"
        )
        assert wps[0].ident == "SHIFT"
        assert abs(wps[0].lat_deg - (33.0 + 41.0 / 60.0)) < 1e-6


def test_cifp_adversarial_records_truncated_overlong_nul_seq_mapt_cont_heliport(tmp_path: Path) -> None:
    """Fuzz CIFP ingestion with truncated, overlong, NUL, unknown terminators, dup/dec seq, 2x MAPt, orphan cont, heliports."""
    lines: list[bytes] = [
        b"",  # empty
        b"SHORT",  # < 95 chars
        b"SUSAP KPHX" + b"\x00" * 125,  # NUL bytes
        b"S" + b"X" * 300,  # overlong > 200 chars
        # Valid airport + waypoint + heliport
        _pad132("SUSAP KTSTK2A        0     025NSN33260340W112004170E010001135         1800018000P    MNAR    TEST ARPT                     000012601").encode("ascii"),
        _pad132("SUSAP KTSTK2CFIXA  K20    C     N33262727W112083386                       E0097     NAR           FIXA                     878732605").encode("ascii"),
        _pad132("SUSAH H01 K2A        0     NARN N33300000W112000000E010000050         1800018000P    040040M TEST HELIPORT                 758802601").encode("ascii"),
        _pad132("SUSAH H01 K2CHFIX  K20    W     N33310000W112010000                       E0100     NAR           HFIX                     758882504").encode("ascii"),
        # Heliport HD (SID) & HF (IAP)
        _pad132("SUSAH H01 K2DHDEP1 1      010HFIX K2HC0E       IF                                             18000                  B PS   758902010").encode("ascii"),
        _pad132("SUSAH H01 K2FR180  A      010HFIX K2HC0E       IF                                             18000                  B PS   758912010").encode("ascii"),
        # Orphan continuation '2' records (PF cont '2' without primary, PP cont '2' without cont '1')
        _pad132("SUSAP KTSTK2FORPH  R      010FIXA K2PC2WALP        N          ALNAV                                                   JS   887002201").encode("ascii"),
        _pad132("SUSAP KTSTK2P R09   RW09  2                             87128                                                              887012201").encode("ascii"),
        # Unknown path terminators ('XX', '  ', '12'), duplicate seq 020, decreasing seq 015, multiple MAPt markers, inverted 'B' alt
        _pad132("SUSAP KTSTK2FADV1  R      020FIXA K2PC0E  M    XX                     0900        B 0200005000                     0 NS   887102201").encode("ascii"),
        _pad132("SUSAP KTSTK2FADV1  R      020FIXA K2PC0E  M    12                     0900                                           0 NS   887112201").encode("ascii"),
        _pad132("SUSAP KTSTK2FADV1  R      015FIXA K2PC0E       IF                                                                    0 NS   887122201").encode("ascii"),
        _pad132("SUSAP KTSTK2FADV1  R      030FIXA K2PC0E                                                                             0 NS   887132201").encode("ascii"),
    ]
    cifp_zip = tmp_path / "adv_cifp.zip"
    with zipfile.ZipFile(cifp_zip, "w") as zf:
        zf.writestr("FAACIFP18", b"\n".join(lines) + b"\n")

    out_db = tmp_path / "adv_cifp.sqlite"
    compile_airac("2613", out_db, cifp_zip=cifp_zip, require_effective_date=False)
    assert validate_database(out_db).passed is True

    with NavDatabase(out_db) as db:
        # Heliport SID + IAP ingested cleanly
        assert len(db.get_procedures("H01", proc_type="SID")) == 1
        assert len(db.get_procedures("H01", proc_type="IAP")) == 1

        # Unknown terminators MUST be UNSUPPORTED with NULL geometry_geojson; duplicate seq_no gets disambiguated leg_uid
        geoms = db.get_procedure_geometries("KTST", proc_type="IAP", proc_id="ADV1")
        assert len(geoms) == 4
        assert len({g.leg_uid for g in geoms}) == 4  # Unique leg_uids even on duplicate seq_no!
        for g in geoms:
            if g.path_term in ("XX", "12", ""):
                assert g.geom_status == GeometryStatus.UNSUPPORTED
                assert g.geometry_geojson is None
        # Seq 15 sorted first; first MAPt at seq 20 sets in_missed for second seq 20 and seq 30
        legs = db.get_procedures("KTST", proc_type="IAP", proc_id="ADV1")
        assert [lg.seq_no for lg in legs] == [15, 20, 20, 30]
        assert legs[0].is_missed_approach is False
        assert legs[1].is_missed_approach is False  # First MAPt itself is final approach
        assert legs[2].is_missed_approach is True   # Subsequent leg (even with second MAPt flag) is missed!
        assert legs[3].is_missed_approach is True


def test_cifp_seeded_random_mutation_fuzzing(tmp_path: Path) -> None:
    """Apply 100 seeded byte mutations to valid CIFP records; compiler must not crash and must pass validation."""
    rng = random.Random(SEED_FUZZ)
    seed_lines = [
        "SUSAP KPHXK2A        0     025NSN33260340W112004170E010001135         1800018000P    MNAR    PHOENIX SKY HARBOR INTL       000012601",
        "SUSAP KPHXK2CWAZUP K20    C     N33262727W112083386                       E0097     NAR           WAZUP                    878732605",
        "SUSAP KPHXK2FI08   I      010WAZUPK2PC0E  F    IF                                             18000                  0 NS   887292201",
        "SUSAP KPHXK2FI08   I      020WAZUPK2PC0E       CF ISYQK2      2581001907800058PI    01168             -300           0 NS   887302201",
    ]
    mutated: list[bytes] = []
    for _ in range(100):
        base = bytearray(_pad132(rng.choice(seed_lines)).encode("ascii"))
        # Mutate 1..5 random ASCII positions (avoiding NUL/newlines)
        for _ in range(rng.randint(1, 5)):
            pos = rng.randint(0, len(base) - 2)
            base[pos] = rng.randint(32, 126)
        mutated.append(bytes(base))

    cifp_zip = tmp_path / "fuzz_cifp.zip"
    with zipfile.ZipFile(cifp_zip, "w") as zf:
        zf.writestr("FAACIFP18", b"".join(mutated))

    out_db = tmp_path / "fuzz_cifp.sqlite"
    compile_airac("2613", out_db, cifp_zip=cifp_zip, require_effective_date=False)
    val = validate_database(out_db)
    assert val.passed is True, f"Fuzzed CIFP produced invalid DB: {val.errors}"


# ---------------------------------------------------------------------------
# 2. Airspace Parser & Arc Generator Fuzzing + NASR/DOF Adversarial Inputs
# ---------------------------------------------------------------------------


def _seg(via: str, lat=None, lon=None, arc_lat=None, arc_lon=None, dist=None, seq: int = 10) -> dict[str, Any]:
    return {"seq": seq, "bvia": via, "lat": lat, "lon": lon, "arc_lat": arc_lat, "arc_lon": arc_lon, "arc_dist_nm": dist}


def test_airspace_arc_generator_valid_and_zero_radius_cases() -> None:
    """Verify _airspace_ring rejects zero radius & center-coincident arcs, handles 360° CW/CCW & antimeridian."""
    ring_zero, why_zero = _airspace_ring([_seg("CE", arc_lat=40.0, arc_lon=-100.0, dist=0.0)])
    assert ring_zero == [] and why_zero

    c = (40.0, -100.0)
    p = geodesic_direct(*c, 0.0, 10.0 * METERS_PER_NM)[:2]
    ring_360_cw, why_cw = _airspace_ring([_seg("RE", *p, *c, 10.0)])
    assert not why_cw and len(ring_360_cw) >= 70 and ring_360_cw[0] == ring_360_cw[-1]

    ring_360_ccw, why_ccw = _airspace_ring([_seg("LE", *p, *c, 10.0)])
    assert not why_ccw and len(ring_360_ccw) >= 70 and ring_360_ccw[0] == ring_360_ccw[-1]

    ring_ctr, why_ctr = _airspace_ring([_seg("R ", *c, *c, 10.0), _seg("GE", *p)])
    assert ring_ctr == [] and why_ctr

    ac = (52.0, 179.9)
    p_nw = geodesic_direct(*ac, 315.0, 15.0 * METERS_PER_NM)[:2]
    p_ne = geodesic_direct(*ac, 45.0, 15.0 * METERS_PER_NM)[:2]
    ring_anti, why_anti = _airspace_ring([_seg("R ", *p_nw, *ac, 15.0), _seg("GE", *p_ne)])
    assert not why_anti and len(ring_anti) >= 4
    assert all(-180.0 <= lo <= 180.0 and -90.0 <= la <= 90.0 for lo, la in ring_anti)


def test_airspace_ring_rejects_negative_circle_radius() -> None:
    """Negative circle radius MUST be rejected, not silently clamped to a 100 m circle."""
    ring_neg, why_neg = _airspace_ring([_seg("CE", arc_lat=40.0, arc_lon=-100.0, dist=-5.0)])
    assert ring_neg == [] and why_neg, f"Negative circle radius produced ring of len {len(ring_neg)}"


def test_airspace_ring_handles_empty_segment_list() -> None:
    """Empty segment list should return ([], reason) cleanly rather than raising IndexError."""
    ring_empty, why_empty = _airspace_ring([])
    assert ring_empty == [] and why_empty


def test_malformed_shapefile_and_dbf_bytes_basic(tmp_path: Path) -> None:
    """Verify malformed Shapefile/DBF basic cases fail closed (AVN-08)."""
    assert _rings_to_geojson([]) == {"type": "Polygon", "coordinates": []}
    with pytest.raises(ValueError):
        _read_dbf_records(b"\x03\x00")
    with pytest.raises(ValueError):
        _iter_shp_polygons(b"\x00" * 50)
    hdr = b"\x00" * 100
    bad_rec = struct.pack(">II", 1, 500) + b"\x00" * 10
    with pytest.raises(ValueError):
        _iter_shp_polygons(hdr + bad_rec)

    bad_shp_zip = tmp_path / "empty_shp.zip"
    with zipfile.ZipFile(bad_shp_zip, "w") as zf:
        zf.writestr("README.txt", "no shapefile here")
    conn = sqlite3.connect(":memory:")
    with pytest.raises(ValueError, match="Missing .shp or .dbf"):
        ingest_class_airspace_shapefile_zip(conn, bad_shp_zip, "TEST")
    conn.close()


def test_shp_zero_content_words_record_bounds_check() -> None:
    """Zero-word SHP record must fail closed with ValueError (AVN-08)."""
    hdr = b"\x00" * 100
    zero_rec = struct.pack(">II", 1, 0)
    with pytest.raises(ValueError):
        _iter_shp_polygons(hdr + zero_rec)


def test_dof_dms_rejects_invalid_ranges() -> None:
    """DOF DMS parser must reject lat > 90, lon > 180, min >= 60, sec >= 60."""
    assert parse_dof_dms("95 00 00.00N") is None, "DOF accepted lat > 90"
    assert parse_dof_dms("33 60 00.00N") is None, "DOF accepted min == 60"
    assert parse_dof_dms("33 00 60.00N") is None, "DOF accepted sec == 60"
    assert parse_dof_dms("185 00 00.00W") is None, "DOF accepted lon > 180"


def test_nasr_rejects_out_of_range_and_nan_coordinates(tmp_path: Path) -> None:
    """NASR ingester must reject out-of-range (lat=95, lon=-200) and NaN coordinates cleanly."""
    nasr_zip = tmp_path / "bad_nasr.zip"
    with zipfile.ZipFile(nasr_zip, "w") as zf:
        zf.writestr(
            "APT_BASE.csv",
            "EFF_DATE,SITE_NO,SITE_TYPE_CODE,ARPT_ID,ICAO_ID,ARPT_NAME,CITY,STATE_CODE,COUNTRY_CODE,"
            "OWNERSHIP_TYPE_CODE,FACILITY_USE_CODE,LAT_DECIMAL,LONG_DECIMAL,ELEV,MAG_VARN,"
            "MAG_HEMIS,TPA,TWR_TYPE_CODE,CTAF_FREQ,UNICOM_FREQ,FSS_NAME,CHART_NAME,FUEL_TYPES,"
            "BCN_LENS_COLOR,ARPT_STATUS\n"
            "2026/12/24,10001.,A,OK1,KOK1,GOOD FIELD,CITY,AZ,US,PU,PU,33.5,-112.0,1000,10,E,1000,NON-ATCT,,,,,,,O\n"
            "2026/12/24,10002.,A,OOB,KOOB,OUT OF BOUNDS,CITY,AZ,US,PU,PU,95.0,-200.0,1000,10,E,1000,NON-ATCT,,,,,,,O\n"
            "2026/12/24,10003.,A,NAN,KNAN,NAN COORD,CITY,AZ,US,PU,PU,nan,-112.0,1000,10,E,1000,NON-ATCT,,,,,,,O\n",
        )
        zf.writestr("APT_RWY.csv", "SITE_NO,SITE_TYPE_CODE,ARPT_ID,RWY_ID,RWY_LEN,RWY_WIDTH,SURFACE_TYPE_CODE,COND,TREATMENT_CODE,RWY_LGT_CODE\n")
        zf.writestr("APT_RWY_END.csv", "SITE_NO,SITE_TYPE_CODE,ARPT_ID,RWY_ID,RWY_END_ID,LAT_DECIMAL,LONG_DECIMAL,DISPLACED_THR_LAT_DECIMAL,DISPLACED_THR_LONG_DECIMAL,DISPLACED_THR_LEN,RWY_END_ELEV,TRUE_ALIGNMENT,RIGHT_HAND_TRAFFIC_PAT_FLAG,VISUAL_GLIDE_PATH_ANGLE,ILS_TYPE\n")

    out_db = tmp_path / "bad_nasr.sqlite"
    compile_airac("2613", out_db, nasr_zip=nasr_zip)
    val = validate_database(out_db)
    assert val.passed is True, f"NASR ingested out-of-range/NaN airport into DB: {val.errors}"


# ---------------------------------------------------------------------------
# 3. Geometry Solver Adversarial Inputs
# ---------------------------------------------------------------------------


def test_solver_adversarial_rf_af_ci_cr_cd_fd_hm_hf_zz() -> None:
    """Test degenerate and contradictory geometry inputs across all solver families."""
    c_lat, c_lon = 39.90, -104.65
    p_5nm = geodesic_direct(c_lat, c_lon, 0.0, 5.0 * METERS_PER_NM)[:2]
    p_7nm = geodesic_direct(c_lat, c_lon, 90.0, 7.0 * METERS_PER_NM)[:2]

    # (A) RF with r_diff > 500 m (5 NM vs 7 NM -> ~3704 m diff) -> AMBIGUOUS, geometry=None
    res_rf_asym = solve_transition_legs([
        _mk_leg(1, 10, "IF", fix_lat_deg=p_5nm[0], fix_lon_deg=p_5nm[1]),
        _mk_leg(2, 20, "RF", fix_lat_deg=p_7nm[0], fix_lon_deg=p_7nm[1],
                turn_dir="R", arc_radius_nm=5.0, center_fix_lat_deg=c_lat, center_fix_lon_deg=c_lon),
    ], airac_cycle="2613")
    assert res_rf_asym[1].geom_status == GeometryStatus.AMBIGUOUS
    assert res_rf_asym[1].geometry_geojson is None
    assert any(a[1] == "RF_RADIUS_ASYMMETRY" for a in res_rf_asym[1].anomalies)

    # (B) RF with center == start (r_start == 0 < 10 m) -> AMBIGUOUS, geometry=None
    res_rf_ctr = solve_transition_legs([
        _mk_leg(3, 10, "IF", fix_lat_deg=c_lat, fix_lon_deg=c_lon),
        _mk_leg(4, 20, "RF", fix_lat_deg=p_5nm[0], fix_lon_deg=p_5nm[1],
                turn_dir="R", arc_radius_nm=5.0, center_fix_lat_deg=c_lat, center_fix_lon_deg=c_lon),
    ], airac_cycle="2613")
    assert res_rf_ctr[1].geom_status == GeometryStatus.AMBIGUOUS
    assert res_rf_ctr[1].geometry_geojson is None

    # (C) RF with start == end (coincident endpoints on 5 NM circle -> full 360° circle sweep, valid & finite)
    res_rf_same = solve_transition_legs([
        _mk_leg(5, 10, "IF", fix_lat_deg=p_5nm[0], fix_lon_deg=p_5nm[1]),
        _mk_leg(6, 20, "RF", fix_lat_deg=p_5nm[0], fix_lon_deg=p_5nm[1],
                turn_dir="R", arc_radius_nm=5.0, center_fix_lat_deg=c_lat, center_fix_lon_deg=c_lon),
    ], airac_cycle="2613")
    assert res_rf_same[1].geom_status == GeometryStatus.RESOLVED
    assert res_rf_same[1].arc_sweep_deg == 360.0

    # (D) RF with missing/invalid turn_dir -> MISSING_REQUIRED_DATA, geometry=None
    for bad_td in ("", "X", "B"):
        r_td = solve_transition_legs([
            _mk_leg(7, 10, "IF", fix_lat_deg=p_5nm[0], fix_lon_deg=p_5nm[1]),
            _mk_leg(8, 20, "RF", fix_lat_deg=p_5nm[0], fix_lon_deg=p_5nm[1],
                    turn_dir=bad_td, arc_radius_nm=5.0, center_fix_lat_deg=c_lat, center_fix_lon_deg=c_lon),
        ], airac_cycle="2613")
        assert r_td[1].geom_status == GeometryStatus.MISSING_REQUIRED_DATA
        assert r_td[1].geometry_geojson is None

    # (E) AF with rho_nm <= 0 or missing rec_navaid -> MISSING_REQUIRED_DATA, geometry=None
    for rho_bad in (0.0, -5.0, None):
        r_af = solve_transition_legs([
            _mk_leg(9, 10, "AF", fix_lat_deg=p_5nm[0], fix_lon_deg=p_5nm[1],
                    turn_dir="R", rho_nm=rho_bad, rec_navaid="DEN", rec_navaid_lat_deg=c_lat, rec_navaid_lon_deg=c_lon),
        ], airac_cycle="2613")
        assert r_af[0].geom_status == GeometryStatus.MISSING_REQUIRED_DATA
        assert r_af[0].geometry_geojson is None
    r_af_nonav = solve_transition_legs([
        _mk_leg(10, 10, "AF", fix_lat_deg=p_5nm[0], fix_lon_deg=p_5nm[1], turn_dir="R", rho_nm=5.0),
    ], airac_cycle="2613")
    assert r_af_nonav[0].geom_status == GeometryStatus.MISSING_REQUIRED_DATA
    assert r_af_nonav[0].geometry_geojson is None

    # (F) CI & CR with parallel / diverging rays -> AMBIGUOUS, geometry=None
    r_ci_par = solve_transition_legs([
        _mk_leg(11, 10, "IF", fix_lat_deg=39.80, fix_lon_deg=-104.80),
        _mk_leg(12, 20, "CI", course_deg=90.0),
        _mk_leg(13, 30, "CF", fix_lat_deg=39.95, fix_lon_deg=-104.50, course_deg=90.0, route_dist_nm=5.0),
    ], airac_cycle="2613")
    assert r_ci_par[1].geom_status == GeometryStatus.AMBIGUOUS
    assert r_ci_par[1].geometry_geojson is None

    r_cr_div = solve_transition_legs([
        _mk_leg(14, 10, "IF", fix_lat_deg=39.80, fix_lon_deg=-104.80),
        _mk_leg(15, 20, "CR", course_deg=270.0, theta_deg=90.0,
                rec_navaid="DEN", rec_navaid_sec="D ", rec_navaid_lat_deg=c_lat, rec_navaid_lon_deg=c_lon),
    ], airac_cycle="2613", navaid_station_decl={("D ", "K2", "DEN"): 0.0})
    assert r_cr_div[1].geom_status == GeometryStatus.AMBIGUOUS
    assert r_cr_div[1].geometry_geojson is None

    # (G) CD / FD with negative/zero distance -> MISSING_REQUIRED_DATA, geometry=None
    for pt in ("CD", "FD"):
        for d_bad in (0.0, -3.0, None):
            r_d = solve_transition_legs([
                _mk_leg(16, 10, "IF", fix_lat_deg=c_lat, fix_lon_deg=c_lon),
                _mk_leg(17, 20, pt, fix_lat_deg=c_lat, fix_lon_deg=c_lon, course_deg=90.0, route_dist_nm=d_bad,
                        rec_navaid="DEN", rec_navaid_sec="D ", rec_navaid_lat_deg=c_lat, rec_navaid_lon_deg=c_lon),
            ], airac_cycle="2613")
            assert r_d[1].geom_status == GeometryStatus.MISSING_REQUIRED_DATA
            assert r_d[1].geometry_geojson is None

    # (H) Unknown path terminator 'ZZ' -> UNSUPPORTED, geometry=None
    r_zz = solve_transition_legs([_mk_leg(18, 10, "ZZ", course_deg=90.0)], airac_cycle="2613")
    assert r_zz[0].geom_status == GeometryStatus.UNSUPPORTED
    assert r_zz[0].geometry_geojson is None


def test_solver_hm_hf_nonpositive_dist_or_time_and_visualizer() -> None:
    """HM/HF with route_dist_nm <= 0 or hold_time_min <= 0 must not fabricate invalid/inverted racetracks."""
    for pt in ("HM", "HF"):
        # Negative route_dist_nm with hold_time_min=None
        res = solve_transition_legs([
            _mk_leg(1, 10, pt, fix_lat_deg=39.9, fix_lon_deg=-104.6, course_deg=90.0, turn_dir="R", route_dist_nm=-5.0),
        ], airac_cycle="2613")
        s = res[0]
        assert s.geometry_geojson is None
        # Visualizer MUST NOT build a negative-length racetrack from leg_dist_nm=-5.0!
        pg = ProcedureLegGeometry(
            id=s.leg_id,
            leg_id=s.leg_id, leg_uid=s.leg_uid, airport_id=s.airport_id, proc_type=s.proc_type,
            proc_id=s.proc_id, route_type=s.route_type, transition_id=s.transition_id, seq_no=s.seq_no,
            path_term=s.path_term, geom_status=s.geom_status, status_reason=s.status_reason,
            is_missed_approach=False, is_flyover=False, fix_role="",
            mag_var_used_deg=s.mag_var_used_deg, mag_var_source=s.mag_var_source, true_course_deg=s.true_course_deg,
            start_lat_deg=s.start_lat_deg, start_lon_deg=s.start_lon_deg, end_lat_deg=s.end_lat_deg, end_lon_deg=s.end_lon_deg,
            arc_center_lat_deg=None, arc_center_lon_deg=None, arc_radius_m=None, arc_sweep_deg=None, length_m=None,
            min_lat=s.min_lat, max_lat=s.max_lat, min_lon=s.min_lon, max_lon=s.max_lon,
            geometry_geojson=None, parameters_json=json.dumps(s.parameters), assumptions_json="{}", source_id="TEST",
        )
        approx = approximate_conditional_leg_display(pg, DisplayProfile(tas_kt=180.0))
        if approx.geometry_geojson is not None:
            assert approx.assumptions.get("leg_dist_nm", 1.0) > 0.0, (
                f"Visualizer built negative-leg-distance racetrack: {approx.assumptions}"
            )


@pytest.mark.parametrize("bad_val", [float("nan"), float("inf"), float("-inf")])
def test_solver_tf_nan_inf_latitude_must_not_clamp_to_pole(bad_val: float) -> None:
    """NaN/Inf latitude on TF MUST NOT silently clamp to North/South Pole (+90/-90) and emit RESOLVED geometry!"""
    legs = [
        _mk_leg(1, 10, "IF", fix_lat_deg=39.9, fix_lon_deg=-104.6),
        _mk_leg(2, 20, "TF", fix_lat_deg=bad_val, fix_lon_deg=-104.5),
    ]
    solved = solve_transition_legs(legs, airac_cycle="2613")
    assert solved[1].geom_status != GeometryStatus.RESOLVED, (
        f"TF with lat={bad_val} silently resolved to {solved[1].end_lat_deg}, len={solved[1].length_m} m!"
    )
    assert solved[1].geometry_geojson is None


@pytest.mark.parametrize("bad_val", [float("nan"), float("inf"), float("-inf")])
def test_solver_cf_nan_inf_longitude_must_not_crash(bad_val: float) -> None:
    """NaN/Inf longitude on CF MUST fail closed (MISSING_REQUIRED_DATA, geometry=None), not crash with ValueError."""
    legs = [
        _mk_leg(1, 10, "IF", fix_lat_deg=39.9, fix_lon_deg=-104.6),
        _mk_leg(2, 20, "CF", fix_lat_deg=39.8, fix_lon_deg=bad_val, course_deg=90.0, route_dist_nm=5.0),
    ]
    solved = solve_transition_legs(legs, airac_cycle="2613")
    assert solved[1].geom_status != GeometryStatus.RESOLVED
    assert solved[1].geometry_geojson is None


# ---------------------------------------------------------------------------
# 4. AIRAC Calendar Adversarial Boundary Tests
# ---------------------------------------------------------------------------


def test_airac_calendar_leap_years_14_cycle_years_and_boundaries() -> None:
    """Exhaustively verify AIRAC 28-day continuity, leap years, 14-cycle years, and 09:01Z tz boundaries."""
    # Verify 1990..2050 contiguous non-overlapping 28-day coverage & presence of 14-cycle years (e.g. 2020, 2048)
    fourteen_cycle_years: list[int] = []
    all_cycles = []
    for yr in range(1990, 2051):
        cycs = cycles_in_year(yr)
        assert len(cycs) in (13, 14), f"Year {yr} had {len(cycs)} cycles"
        if len(cycs) == 14:
            fourteen_cycle_years.append(yr)
        all_cycles.extend(cycs)
        # Leap year check: Feb 29 must map to an exact cycle and stay within its 28-day window
        if yr % 4 == 0 and (yr % 100 != 0 or yr % 400 == 0):
            feb29 = date(yr, 2, 29)
            c_leap = cycle_for_date(feb29)
            assert c_leap.contains(feb29)

    assert 2020 in fourteen_cycle_years  # 2020-01-02 .. 2020-12-31 = 14 AIRAC cycles!
    assert len(cycles_in_year(2020)) == 14
    assert cycle_from_id("2014").effective_date == date(2020, 12, 31)

    # Contiguity & next/prev bijection across every cycle from 1990..2050
    for i in range(len(all_cycles) - 1):
        c_cur, c_nxt = all_cycles[i], all_cycles[i + 1]
        assert c_cur.expiration_date == c_nxt.effective_date
        assert (c_cur.expiration_date - c_cur.effective_date).days == 28
        assert next_cycle(c_cur) == c_nxt
        assert prev_cycle(c_nxt) == c_cur
        # Bare date on changeover day resolves to new cycle
        assert cycle_for_date(c_nxt.effective_date) == c_nxt

    # Sub-second 09:00:59.999999Z vs 09:01:00.000000Z boundary across multiple timezones
    c2601 = cycle_from_id("2601")
    c2602 = cycle_from_id("2602")
    just_before = datetime(2026, 2, 19, 9, 0, 59, 999999, tzinfo=timezone.utc)
    exact_at = datetime(2026, 2, 19, 9, 1, 0, 0, tzinfo=timezone.utc)
    for tz in (
        None,  # naive (treated as UTC)
        timezone.utc,
        timezone(timedelta(hours=-12)),
        timezone(timedelta(hours=-7)),
        timezone(timedelta(hours=5, minutes=30)),
        timezone(timedelta(hours=14)),
    ):
        tb = just_before.replace(tzinfo=None) if tz is None else just_before.astimezone(tz)
        ta = exact_at.replace(tzinfo=None) if tz is None else exact_at.astimezone(tz)
        assert cycle_for_date(tb) == c2601
        assert cycle_for_date(ta) == c2602
        assert c2601.contains(tb) and not c2601.contains(ta)
        assert not c2602.contains(tb) and c2602.contains(ta)
        assert assess_currency("2601", tb).status == CurrencyStatus.CURRENT
        assert assess_currency("2601", ta).status == CurrencyStatus.EXPIRED_STALE

    # Invalid cycle identifiers
    for bad_id in ("", "2600", "2614", "2026-14", "26", "abcd", "26010"):
        with pytest.raises(ValueError):
            cycle_from_id(bad_id)
        assert assess_currency(bad_id).status == CurrencyStatus.UNKNOWN


# ---------------------------------------------------------------------------
# 5. Schema / Database Adversarial Validation Tests
# ---------------------------------------------------------------------------


def _build_valid_minimal_db(tmp_path: Path) -> Path:
    nasr_zip = tmp_path / "min_nasr.zip"
    with zipfile.ZipFile(nasr_zip, "w") as zf:
        zf.writestr(
            "APT_BASE.csv",
            "EFF_DATE,SITE_NO,SITE_TYPE_CODE,ARPT_ID,ICAO_ID,ARPT_NAME,CITY,STATE_CODE,COUNTRY_CODE,"
            "OWNERSHIP_TYPE_CODE,FACILITY_USE_CODE,LAT_DECIMAL,LONG_DECIMAL,ELEV,MAG_VARN,"
            "MAG_HEMIS,TPA,TWR_TYPE_CODE,CTAF_FREQ,UNICOM_FREQ,FSS_NAME,CHART_NAME,FUEL_TYPES,"
            "BCN_LENS_COLOR,ARPT_STATUS\n"
            "2026/12/24,00001.,A,TST,KTST,TEST,CITY,AZ,US,PU,PU,33.5,-112.0,1000,10,E,1000,NON-ATCT,,,,,,,O\n",
        )
        zf.writestr("APT_RWY.csv", "SITE_NO,SITE_TYPE_CODE,ARPT_ID,RWY_ID,RWY_LEN,RWY_WIDTH,SURFACE_TYPE_CODE,COND,TREATMENT_CODE,RWY_LGT_CODE\n00001.,A,TST,09/27,5000,75,ASPH,GOOD,NONE,MIRL\n")
        zf.writestr("APT_RWY_END.csv", "SITE_NO,SITE_TYPE_CODE,ARPT_ID,RWY_ID,RWY_END_ID,LAT_DECIMAL,LONG_DECIMAL,DISPLACED_THR_LAT_DECIMAL,DISPLACED_THR_LONG_DECIMAL,DISPLACED_THR_LEN,RWY_END_ELEV,TRUE_ALIGNMENT,RIGHT_HAND_TRAFFIC_PAT_FLAG,VISUAL_GLIDE_PATH_ANGLE,ILS_TYPE\n00001.,A,TST,09/27,09,33.5,-112.01,,,0,1000,90.0,N,3.0,\n")
    cifp_zip = tmp_path / "min_cifp.zip"
    with zipfile.ZipFile(cifp_zip, "w") as zf:
        zf.writestr(
            "FAACIFP18",
            _pad132("HDR01FAACIFP18         P0132       2613")
            + _pad132("HDR0224-DEC-2026 21-JAN-2027")
            + _pad132("SUSAP KTSTK2CFIX1  K20    C     N33300000W112000000                       E0100     NAR           FIX1                     000012601")
            + _pad132("SUSAP KTSTK2FR09   R      010FIX1 K2PC0E       IF                                             18000                  0 NS   000022601"),
        )
    out = tmp_path / "valid_base.sqlite"
    compile_airac("2613", out, nasr_zip=nasr_zip, cifp_zip=cifp_zip)
    assert validate_database(out).passed is True
    return out


def test_database_adversarial_corruption_and_rtree_mismatch_detection(tmp_path: Path) -> None:
    """Verify validate_database catches future schemas, missing metadata, R-Tree mismatches, and tampered IGRF."""
    base_db = _build_valid_minimal_db(tmp_path)

    def _clone(name: str) -> Path:
        p = tmp_path / name
        p.write_bytes(base_db.read_bytes())
        return p

    # 1. Future schema 3.0.0 & malformed schema_version
    for bad_ver in ("3.0.0", "0.9.0", "not-a-semver", ""):
        p = _clone(f"ver_{bad_ver or 'empty'}.sqlite")
        with sqlite3.connect(str(p)) as c:
            c.execute("UPDATE build_metadata SET value = ? WHERE key = 'schema_version'", (bad_ver,))
        val = validate_database(p)
        assert val.passed is False, f"validate_database accepted schema_version={bad_ver!r}"
        with pytest.raises(ValueError):
            NavDatabase(p)

    # 2. Missing build_metadata table
    p_nometa = _clone("no_meta.sqlite")
    with sqlite3.connect(str(p_nometa)) as c:
        c.execute("DROP TABLE build_metadata")
    assert validate_database(p_nometa).passed is False

    # 3. Missing operational disclaimer
    p_nodisc = _clone("no_disc.sqlite")
    with sqlite3.connect(str(p_nodisc)) as c:
        c.execute("UPDATE build_metadata SET value = 'all good' WHERE key = 'operational_disclaimer'")
    val_nd = validate_database(p_nodisc)
    assert val_nd.passed is False
    assert any("operational_disclaimer" in e for e in val_nd.errors)

    # 4. R-Tree row mismatch on rtree_airports, rtree_runway_ends, rtree_waypoints, rtree_procedure_geoms
    for rtree in ("rtree_airports", "rtree_runway_ends", "rtree_waypoints", "rtree_procedure_geoms"):
        p_rt = _clone(f"bad_{rtree}.sqlite")
        with sqlite3.connect(str(p_rt)) as c:
            c.execute(f"DELETE FROM {rtree}")
        val_rt = validate_database(p_rt)
        assert val_rt.passed is False, f"Missed R-Tree mismatch on {rtree}"
        assert any("R-Tree parity mismatch" in e and rtree in e for e in val_rt.errors)

    # 5. Tampered IGRF-14 coefficient detected
    p_mag = _clone("bad_igrf.sqlite")
    with sqlite3.connect(str(p_mag)) as c:
        c.execute("UPDATE magnetic_model SET g_2025 = 0.0 WHERE n = 1 AND m = 0")
    val_mag = validate_database(p_mag)
    assert val_mag.passed is False
    assert any("IGRF-14" in e for e in val_mag.errors)

    # 6. RESOLVED leg with NULL geometry_geojson rejected
    p_null = _clone("bad_resolved_null.sqlite")
    with sqlite3.connect(str(p_null)) as c:
        c.execute("UPDATE procedure_leg_geometries SET geometry_geojson = NULL WHERE geom_status = 'RESOLVED'")
    val_null = validate_database(p_null)
    assert val_null.passed is False
    assert any("missing geometry_geojson" in e for e in val_null.errors)

    # 7. Non-existent DB path fails closed
    assert validate_database(tmp_path / "does_not_exist.sqlite").passed is False
