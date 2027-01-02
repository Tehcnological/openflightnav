"""Unit tests for WP3 CIFP ARINC 424-18 parser corrections.

Covers:
  - Critical stateful `is_missed_approach` fix (MAPt=False, first missed=True, subsequent missed=True)
  - Split VOR/DME antennas (`D `) and station declination
  - Terminal NDB (`PN`) and Localizer/Glideslope (`PI`) parsing
  - Heliport (`HA`/`HC`/`HF`) parsing
  - Full ARINC 424-18 leg parameter preservation (`rnp_nm`, `arc_radius_nm`, `theta_deg`,
    `rho_nm`, `course_deg`, `course_is_true`, `route_dist_nm`, `hold_time_min`, `vpa_deg`,
    `speed_desc`, `center_fix`, `rec_navaid`, `is_flyover`, `fix_role`, cont-2 `W` LOS)
  - Blank `rec_navaid_sec` resolution (PGSN Q07-Z SN) & strict non-fabrication of missing fixes
"""

from __future__ import annotations

import sqlite3
import zipfile
from pathlib import Path

from openflightnav import NavDatabase, compile_airac
from openflightnav.compiler.cifp import (
    CifpReferenceContext,
    _airspace_ring,
    parse_arinc_course,
    parse_arinc_dist_or_time,
    parse_arinc_rnp,
    parse_arinc_vpa,
)
from openflightnav.geo import METERS_PER_FT, METERS_PER_NM, geodesic_direct, geodesic_distance_m
from openflightnav.procedures.builder import _build_der_lookup
from openflightnav.schema import create_tables


def _pad132(s: str) -> str:
    return (s + " " * 132)[:132] + "\n"


def test_arinc_field_parsers() -> None:
    assert parse_arinc_course("0781") == (78.1, False)
    assert parse_arinc_course("078T") == (78.0, True)
    assert parse_arinc_course("    ") == (None, False)
    assert parse_arinc_rnp("010") == 1.0
    assert parse_arinc_rnp("031") == 0.3
    assert parse_arinc_rnp("151") == 1.5
    assert parse_arinc_dist_or_time("0075") == (7.5, None)
    assert parse_arinc_dist_or_time("T010") == (None, 1.0)
    assert parse_arinc_vpa("-300") == -3.0
    assert parse_arinc_vpa(" 000") is None
    assert parse_arinc_vpa("0000") is None
    assert parse_arinc_vpa("    ") is None


def _seg(via: str, lat=None, lon=None, arc_lat=None, arc_lon=None, dist=None) -> dict:
    return {"seq": 10, "bvia": via, "lat": lat, "lon": lon, "arc_lat": arc_lat, "arc_lon": arc_lon, "arc_dist_nm": dist}


def test_airspace_arcs_follow_their_center() -> None:
    c = (40.0, -100.0)
    n, e, s, w = (geodesic_direct(*c, az, 10 * METERS_PER_NM)[:2] for az in (0.0, 90.0, 180.0, 270.0))
    # Two half circles: every point on the circle, both directions, no chord across it
    for via, mid in (("R", e), ("L", w)):
        ring, why = _airspace_ring([_seg(f"{via} ", *n, *c, 10.0), _seg(f"{via}E", *s, *c, 10.0)])
        assert not why and ring[0] == ring[-1] and len(ring) > 70
        assert all(abs(geodesic_distance_m(*c, la, lo) - 10 * METERS_PER_NM) < 1.0 for lo, la in ring)
        # The first arc passes the side it turns through
        assert min(geodesic_distance_m(*mid, la, lo) for lo, la in ring[: len(ring) // 2]) < 1_000.0
    # An arc beside straight edges keeps its published corners
    ring, _ = _airspace_ring([_seg("R ", *n, *c, 10.0), _seg("G ", *e), _seg("GE", *c)])
    assert [round(e[1], 6), round(e[0], 6)] in ring and [-100.0, 40.0] in ring


def test_incomplete_airspace_is_reported_not_guessed() -> None:
    for segs in (
        [_seg("CE", arc_lat=40.0, arc_lon=-100.0)],
        [_seg("G ", 40.0, -100.0), _seg("GE", 41.0, -100.0)],
        [_seg("R ", 40.0, -100.0), _seg("G ", 41.0, -100.0), _seg("GE", 41.0, -99.0)],
    ):
        ring, why = _airspace_ring(segs)
        assert ring == [] and why


def test_departure_end_is_the_pavement_end() -> None:
    thr_a = (40.0, -100.0)
    pavement_b = geodesic_direct(*thr_a, 90.0, 10_000 * METERS_PER_FT)[:2]
    thr_b = geodesic_direct(*thr_a, 90.0, 8_500 * METERS_PER_FT)[:2]
    # 9: no displacement. 27: displaced 1,500 ft. 18: no opposite end, displaced 1,000 ft.
    ctx = CifpReferenceContext()
    for end, (la, lo), length, brg, disp in (
        ("09", thr_a, 10_000, 90.0, 0), ("27", thr_b, 10_000, 270.0, 1_500), ("18", thr_a, 5_000, 180.0, 1_000),
    ):
        ctx.pg_runways[("KTST", f"RW{end}")] = {
            "rwy_end_clean": end, "thr_lat_deg": la, "thr_lon_deg": lo, "length_ft": length,
            "bearing_deg": brg, "bearing_is_true": True, "displaced_ft": disp,
        }
    conn = sqlite3.connect(":memory:")
    create_tables(conn)
    der = _build_der_lookup(conn, ctx, {})
    conn.close()
    assert geodesic_distance_m(*der[("KTST", "RW09")], *pavement_b) < 1.0
    assert geodesic_distance_m(*der[("KTST", "RW27")], *thr_a) < 1.0
    end_18 = geodesic_direct(*thr_a, 180.0, 4_000 * METERS_PER_FT)[:2]
    assert geodesic_distance_m(*der[("KTST", "RW18")], *end_18) < 1.0


def test_cifp_missed_approach_split_dme_localizer_pn_and_missing_fix(tmp_path: Path) -> None:
    """Verify every WP3 CIFP parser correction end-to-end on spec-accurate ARINC 424-18 lines."""
    lines = [
        # 0. ARINC 424-18 cycle header records (AIRAC 2613 = 2026-12-24)
        "HDR01FAACIFP18         P0132       2613",
        "HDR0224-DEC-2026 21-JAN-2027",
        # 1. Split VOR/DME (D ): AKN with distinct VOR and DME coords + E016.0 station decl
        "SCAND        AKN   PA011280VTHW N58432897W156450845    N58432726W156450854E0160000952     NARKING SALMON                   002432512",
        # 2. Enroute NDB (DB): SN in PG (for blank rec_nav_sec test like PGSN Q07-Z)
        "SPACDB       SN    PG003120H  W N15064132E145423707                       E0020           NARSAIPAN                        190012512",
        # 3. Terminal NDB (PN at col 5-6)
        "SLAMPNTISXTI ST    TI002410HO W N17413108W064530509                       W0130           NARPESTE                         194982411",
        # 4. Localizer/Glideslope (PI): PABE IBET RW19R with E011.0 station decl, 3.00 deg GS, 52 ft TCH
        "SCANP PABEPAIIBET1   011150RW19RN60460657W1615047081925N60470649W1614945101306 08980510300E01105200106                     059311707",
        # 5. Airport PA + Runway PG + Waypoints PC/EA (KPHX ILS 08 exact lines + RF + missing fix)
        "SUSAP KPHXK2A        0     025NSN33260340W112004170E010001135         1800018000P    MNAR    PHOENIX SKY HARBOR INTL       000012601",
        "SUSAP KPHXK2GRW08    0114890780 N33262709W112013666         +0309301113089855150IISYQ1                                     889101612",
        "SUSAP KPHXK2IISYQ1   011130RW08 N33262712W1115900100780N33262100W1120105000400 03000450300E01005501120                     889112601",
        "SUSAEAENRT   AVENT K20    C   L N33413173W112020993                       E0097     NAR           AVENT                    281962605",
        "SUSAP KPHXK2CWAZUP K20    C     N33262727W112083386                       E0097     NAR           WAZUP                    878732605",
        "SUSAP KPHXK2CCENT1 K20    R     N33300000W112083386                       E0097     NAR           CENT1                    878742605",
        # 6. KPHX ILS 08 Final + Missed Approach (FAF -> MAPt -> CA first missed -> CF missed -> HM time hold missed)
        "SUSAP KPHXK2FI08   I      010WAZUPK2PC0E  F 031CF ISYQK2      2581007707800036PI  H 030000300018000210     CENT1 K2PC-NS   887292201",
        "SUSAP KPHXK2FI08   I      010WAZUPK2PC2WALP        N          ALNAV                                                   JS   887292201",
        "SUSAP KPHXK2FI08   I      020RW08 K2PG0GY M    CF ISYQK2      2581001907800058PI    01168             -300           0 NS   887302201",
        "SUSAP KPHXK2FI08   I      030         0  M     CA                     0781        + 03000                            0 NS   887312201",
        "SUSAP KPHXK2FI08   I      040AVENTK2EA0EY      CF AKN PA      3360015933600129D   + 05000                            0 NS   887332201",
        "SUSAP KPHXK2FI08   I      050AVENTK2EA0EE  R   HM                     0972T010    + 05000                            0 NS   887342201",
        # 7. RF leg with arc radius 3.610 NM and center fix CENT1 + True course test
        "SUSAP KPHXK2FR08   R      010WAZUPK2PC0E       IF                                             18000                  B PS   887402601",
        "SUSAP KPHXK2FR08   R      020AVENTK2EA0EE BL010RF       0036101332    015T0075    + 02800                 CENT1 K2PCA FS   887412601",
        # 8. Blank rec_navaid_sec (PGSN Q07-Z SN) + Genuine missing fix (WEAKS)
        "SPACP PGSNPGFQ07-Z Q      040SN   PGDB0  M     FA SN  PG              0700        + 01600                            0  S   210012601",
        "SUSAP KAVLK7FI17   AWEAKS 010WEAKSK7EA0E       IF                                             18000                  0 DS   280012601",
        # 9. Heliport HA/HC/HF record
        "SUSAH 87N K6A        0     NARN N40510000W072270000W013200050         1800018000P    040040M TEST HELIPORT                 758802601",
        "SUSAH 87N K6CCRANN K60    W     N40514240W072275511                       W0132     NAR           CRANN                    758882504",
        "SUSAH 87N K6FR190  ACRANN 010CRANNK6HC0E       IF                                             18000                  B PS   758912010",
    ]
    cifp_zip = tmp_path / "cifp_wp3.zip"
    with zipfile.ZipFile(cifp_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("FAACIFP18", "".join(_pad132(x) for x in lines))

    out_db = tmp_path / "wp3_test.sqlite"
    rep = compile_airac("2613", out_db, cifp_zip=cifp_zip)
    assert rep.table_counts["localizers"] == 2
    assert rep.table_counts["navaids"] == 3  # AKN (D ), SN (DB), ST (PN)

    with NavDatabase(out_db) as db:
        # 1. Split VOR/DME coordinates & station declination on AKN
        akn_list = db.nearby_navaids(58.72, -156.75, radius_nm=10.0)
        assert len(akn_list) == 1
        akn = akn_list[0]
        assert akn.ident == "AKN"
        assert akn.station_decl_deg == 16.0
        assert akn.dme_elev_ft == 95.0
        assert akn.dme_lat_deg is not None and akn.dme_lon_deg is not None
        assert abs(akn.lat_deg - akn.dme_lat_deg) > 1e-4  # Distinct VOR vs DME antenna!

        # 2. Localizer PI parsing
        pabe_locs = db.get_localizers("PABE")
        assert len(pabe_locs) == 1
        loc = pabe_locs[0]
        assert loc.loc_ident == "IBET"
        assert loc.runway_id == "RW19R"
        assert loc.loc_bearing_deg == 192.5 and loc.loc_bearing_is_true is False
        assert loc.loc_width_deg == 5.10
        assert loc.gs_angle_deg == 3.00
        assert loc.station_decl_deg == 11.0
        assert loc.tch_ft == 52.0
        assert loc.gs_elev_ft == 106.0

        # 3. CRITICAL: Missed-approach classification fix on KPHX I08!
        i08 = db.get_procedures("KPHX", proc_type="IAP", proc_id="I08")
        assert [leg.seq_no for leg in i08] == [10, 20, 30, 40, 50]
        # seq 10 (FAF) & seq 20 (MAPt!) are NOT missed approach!
        assert i08[0].fix_role == "FAF" and i08[0].is_missed_approach is False
        assert i08[0].rnp_nm == 0.3
        assert i08[0].speed_kt == 210 and i08[0].speed_desc == "-"
        assert "ALNAV" in i08[0].los_flags
        assert i08[1].fix_role == "MAP" and i08[1].is_missed_approach is False
        assert i08[1].is_flyover is True and i08[1].vpa_deg == -3.0
        # seq 30 (CA, wp_desc[2]=='M'), seq 40 (CF after CA), seq 50 (HM after CF) ARE ALL missed approach!
        assert i08[2].path_term == "CA" and i08[2].is_missed_approach is True
        assert i08[3].path_term == "CF" and i08[3].is_missed_approach is True
        assert i08[3].rec_navaid == "AKN"
        assert i08[3].rec_navaid_lat_deg is not None and i08[3].rec_navaid_dme_lat_deg is not None
        assert i08[4].path_term == "HM" and i08[4].is_missed_approach is True
        assert i08[4].hold_time_min == 1.0 and i08[4].route_dist_nm is None

        # 4. RF arc radius, true course, and center fix resolution
        r08 = db.get_procedures("KPHX", proc_type="IAP", proc_id="R08")
        rf = r08[1]
        assert rf.path_term == "RF"
        assert rf.arc_radius_nm == 3.61
        assert rf.course_deg == 15.0 and rf.course_is_true is True
        assert rf.route_dist_nm == 7.5
        assert rf.center_fix == "CENT1" and rf.center_fix_lat_deg is not None

        # 5. Blank rec_navaid_sec resolved cleanly on PGSN Q07-Z SN
        pgsn = db.get_procedures("PGSN", proc_type="IAP", proc_id="Q07-Z")
        assert len(pgsn) == 1
        assert pgsn[0].rec_navaid == "SN" and pgsn[0].rec_navaid_sec == "DB"
        assert pgsn[0].rec_navaid_lat_deg is not None

        # 6. Genuine missing fix WEAKS is NEVER fabricated, and logged to data_anomalies
        kavl = db.get_procedures("KAVL", proc_type="IAP", proc_id="I17")
        assert len(kavl) == 1
        assert kavl[0].fix_lat_deg is None and kavl[0].fix_lon_deg is None
        assert any(a.category == "MISSING_PROCEDURE_FIX" and "WEAKS" in a.entity_key for a in db.anomalies())

        # 7. Heliport HF procedure resolved cleanly via HC waypoint
        heli = db.get_procedures("87N", proc_type="IAP", proc_id="R190")
        assert len(heli) == 1 and heli[0].fix_lat_deg is not None
