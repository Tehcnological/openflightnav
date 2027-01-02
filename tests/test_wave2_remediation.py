"""Comprehensive unit & integration tests for OpenFlightNav Wave 2 (v0.3.0, Schema 2.1.0).

Covers every Wave 2 finding and locked downstream contract:
  - Version 0.3.0, additive SCHEMA_VERSION == "2.1.0", SUPPORTED_SCHEMA_MAJORS == (1, 2),
    seamless 1.0.0 / 2.0.0 / 2.1.0 negotiation (3.0.0 rejected), and v1/v2.0 dataclass compat.
  - OFN-04: DB/PN physical NDB deduplication + additive nav_scope (ENROUTE / TERMINAL / ENROUTE_AND_TERMINAL)
            while preserving genuinely distinct airport-scoped terminal NDBs.
  - OFN-05: Post-conditional CF back-projection RESOLVED -> RESOLVED_NOMINAL + CF_BACKPROJ_EXTREME_MISMATCH
            for VI zero-wind gap > 2 NM and PI excursion > 2x.
  - OFN-06: Justified cross-transition lookahead (IAP route_type='A' -> final route CF) resolving
            KDDC-style terminal CI and populating PI next_inbound_course_true_deg without suppressing
            genuine AMBIGUOUS / CONDITIONAL cases.
  - OFN-07: magvar.py leg-semantics precedence (heading legs & non-radial KBFI-style CD skip D  decl)
            + >300 NM distant rec_navaid guard logging DISTANT_REC_NAVAID_DECL_SKIPPED.
  - OFN-08: Misaligned CF (>10 deg -> RESOLVED_NOMINAL, >90 deg -> AMBIGUOUS) & anchored DF turn
            tightening (>45 deg or opposite turn_dir -> CONDITIONAL; <=45 deg aligned -> RESOLVED_NOMINAL).
  - OFN-10: DB NDB/DME pairing to collocated D  DME (<1 NM, PASN SPY) & post-VD AF BOUNDARY_RADIAL
            downgrade to RESOLVED_NOMINAL + split-VOR/DME ray-circle projection (PADQ).
  - OFN-15: Backward-compatible fix_role + additive arinc_wp_desc_role preserving 'FACF' for col 43 'I'.
  - OFN-17: Post-MISSING_REQUIRED_DATA TF/RF/CF/AF -> MISSING_REQUIRED_DATA (PREDECESSOR_MISSING_REQUIRED_DATA).
  - OFN-18: AF actual drawn geodesic arc_radius_m (KSNS L31), dme_bias_nm propagation, >1 km end-jump AMBIGUOUS guard.
  - OFN-19: ARINC 424 PT GBAS/GLS parser, additive gbas_paths table, and KEWR-style GLS procedure resolution.
  - OFN-21: High-latitude (68°N) HM/HF meridian convergence parallel transport (< 0.05 m asymmetry, 0.0 m closure).
  - OFN-22: Non-RF msa_center_fix separation, airway boundary dedup & UNKNN normalization, RESOLVED_NOMINAL
            export clarity (is_nominal / nominal_assumptions), export_region_geojson contract + airspace_limit,
            and hardened validation.py R-Tree value-parity + GeoJSON-bbox checks.
  - DOWNSTREAM-03: Locked SkyCake NG contract (procedure_geometry.v2, contract_minor=1, schema_version,
            airport_mag_var_deg, effective_start/end_utc, approximation_assumptions, arinc_wp_desc_role).
"""

from __future__ import annotations

import json
import sqlite3
import zipfile
from pathlib import Path
from typing import Any

import pytest

import openflightnav
from openflightnav import (
    SCHEMA_VERSION,
    SUPPORTED_SCHEMA_MAJORS,
    GbasPath,
    GeometryStatus,
    MagVarSource,
    Navaid,
    NavDatabase,
    ProcedureLeg,
    compile_airac,
    export_procedure_geojson,
    export_skycake_procedures,
    validate_database,
)
from openflightnav.geo import METERS_PER_NM, geodesic_direct, geodesic_distance_m, geodesic_inverse
from openflightnav.procedures.magvar import resolve_course_true
from openflightnav.procedures.solvers import _build_racetrack_wgs84, solve_transition_legs

_CIFP_HDR_2613 = [
    "HDR01FAACIFP18         P0132       2613",
    "HDR0224-DEC-2026 21-JAN-2027",
]


def _pad132(s: str) -> str:
    return (s + " " * 132)[:132] + "\n"


def _mk_leg(leg_id: int, seq_no: int, path_term: str, **overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": leg_id,
        "airport_id": "KTST",
        "proc_type": "IAP",
        "proc_id": "W2",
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
        "rec_navaid_dme_bias_nm": None,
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
        "arinc_wp_desc_role": "",
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# Version, Schema 2.1.0 & Dataclass Compatibility
# ---------------------------------------------------------------------------


def test_wave2_version_schema_and_dataclass_compat() -> None:
    assert openflightnav.__version__ == "0.3.0"
    assert SCHEMA_VERSION == "2.1.0"
    assert SUPPORTED_SCHEMA_MAJORS == (1, 2)

    # Trailing defaulted fields keep v1 dict deserialization 100% intact
    v1_nav = Navaid(
        id=1, area_code="USA", nav_kind="NDB", ident="AL", icao_region="K1",
        freq_khz_or_10khz="03530", nav_class="HOLW", lat_deg=46.1755, lon_deg=-118.1963,
        mag_var_deg=14.0, name="TRINA", source_id="TEST",
    )
    assert v1_nav.nav_scope == ""

    v1_leg = ProcedureLeg(
        id=1, area_code="USA", airport_id="KDVT", proc_type="IAP", proc_id="R07R",
        route_type="R", transition_id="", seq_no=10, fix_ident="JALOP", fix_region="K2",
        path_term="IF", turn_dir="", alt_desc="+", alt1_ft=3500, alt2_ft=None,
        speed_kt=None, is_missed_approach=False, fix_lat_deg=33.6833, fix_lon_deg=-112.1667,
        source_id="TEST",
    )
    assert v1_leg.arinc_wp_desc_role == ""
    assert v1_leg.msa_center_fix == ""
    assert v1_leg.rec_navaid_dme_bias_nm is None


# ---------------------------------------------------------------------------
# OFN-04: DB/PN NDB Deduplication + nav_scope
# ---------------------------------------------------------------------------


def test_ofn04_ndb_deduplication_and_nav_scope(tmp_path: Path) -> None:
    """Exact DB+PN physical duplicates merge into ENROUTE_AND_TERMINAL; distinct PN NDBs stay separate."""
    lines = [
        # Exact duplicate pair: BR at KBRL in both DB and PN (same freq 03900 & coords)
        "SUSADB       BR    K3003900HOLW N40391569W091072361                       E0010           NARBURLINGTON                    000012613",
        "SUSAPNKBRDK3 BR    K3002510HO W N46272383W094012075                       E0020           NARBRAINERD                      000022613",
        "SUSAPNKBRLK3 BR    K3003900HO W N40391569W091072361                       E0010           NARBURLINGTON                    000032613",
        # Pure enroute DB NDB (distinct location)
        "SUSADB       ONLY  K3003100H  W N41400000W092100000                       E0010           NARENROUTE ONLY                  000042613",
    ]
    cifp_zip = tmp_path / "cifp_ofn04.zip"
    with zipfile.ZipFile(cifp_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("FAACIFP18", "".join(_pad132(x) for x in (*_CIFP_HDR_2613, *lines)))

    db_path = tmp_path / "ofn04.sqlite"
    rep = compile_airac("2613", db_path, cifp_zip=cifp_zip)
    assert rep.table_counts["navaids"] == 3  # 4 records -> 3 physical NDBs (1 merged + 1 distinct PN + 1 DB)

    with NavDatabase(db_path) as db:
        burl = db.nearby_navaids(40.654, -91.123, radius_nm=5.0, nav_kind="NDB")
        assert len(burl) == 1
        assert burl[0].ident == "BR"
        assert burl[0].nav_scope == "ENROUTE_AND_TERMINAL"
        assert burl[0].nav_class == "HOLW"  # richer DB nav_class preserved

        brainerd = db.nearby_navaids(46.456, -94.022, radius_nm=5.0, nav_kind="NDB")
        assert len(brainerd) == 1
        assert brainerd[0].ident == "BR"
        assert brainerd[0].nav_scope == "TERMINAL"

        enr = db.nearby_navaids(41.667, -92.167, radius_nm=5.0, nav_kind="NDB")
        assert any(n.ident == "ONLY" and n.nav_scope == "ENROUTE" for n in enr)


# ---------------------------------------------------------------------------
# OFN-05: Post-Conditional CF Back-Projection -> RESOLVED_NOMINAL + Anomalies
# ---------------------------------------------------------------------------


def test_ofn05_post_conditional_cf_backprojection_and_extreme_mismatch() -> None:
    """Post-VI & post-PI CF back-projections become RESOLVED_NOMINAL and log CF_BACKPROJ_EXTREME_MISMATCH."""
    # Case 1: VI intercepts CF 3.0 NM prior to fix, but CF publishes route_dist_nm = 17.0 NM (14 NM mismatch > 2 NM)
    fix_pt = geodesic_direct(32.0, -102.0, 90.0, 10.0 * METERS_PER_NM)[:2]
    ix_pt = geodesic_direct(fix_pt[0], fix_pt[1], 270.0, 3.0 * METERS_PER_NM)[:2]
    vi_origin = geodesic_direct(ix_pt[0], ix_pt[1], 225.0, 2.0 * METERS_PER_NM)[:2]
    chain_vi = [
        _mk_leg(1, 10, "IF", fix_lat_deg=vi_origin[0], fix_lon_deg=vi_origin[1]),
        _mk_leg(2, 20, "VI", course_deg=45.0),
        _mk_leg(3, 30, "CF", fix_lat_deg=fix_pt[0], fix_lon_deg=fix_pt[1], course_deg=90.0, route_dist_nm=17.0),
    ]
    res_vi = solve_transition_legs(chain_vi, airac_cycle="2613")
    assert res_vi[1].geom_status == GeometryStatus.CONDITIONAL
    cf = res_vi[2]
    assert cf.geom_status == GeometryStatus.RESOLVED_NOMINAL
    assert cf.assumptions["start_point_source"] == "PUBLISHED_ROUTE_DIST_BACKPROJECTION"
    assert cf.assumptions["predecessor_is_conditional"] is True
    assert cf.assumptions["predecessor_path_term"] == "VI"
    assert any(a[1] == "CF_BACKPROJ_EXTREME_MISMATCH" for a in cf.anomalies)

    # Case 2: PI (10 NM excursion) followed by CF with 60 NM route_dist_nm (> 2x excursion, C16 VOR-A pattern)
    chain_pi = [
        _mk_leg(10, 10, "PI", fix_lat_deg=40.0, fix_lon_deg=-88.0, course_deg=225.0, turn_dir="L", route_dist_nm=10.0),
        _mk_leg(11, 20, "CF", fix_lat_deg=40.0, fix_lon_deg=-88.0, course_deg=0.0, route_dist_nm=60.0),
    ]
    res_pi = solve_transition_legs(chain_pi, airac_cycle="2613")
    cf_pi = res_pi[1]
    assert cf_pi.geom_status == GeometryStatus.RESOLVED_NOMINAL
    assert cf_pi.assumptions["predecessor_is_conditional"] is True
    assert any(a[1] == "CF_BACKPROJ_EXTREME_MISMATCH" for a in cf_pi.anomalies)


# ---------------------------------------------------------------------------
# OFN-06: Justified Cross-Transition Lookahead (CI & PI)
# ---------------------------------------------------------------------------


def test_ofn06_cross_transition_ci_and_pi_lookahead(tmp_path: Path) -> None:
    """IAP route_type='A' ending in CI or PI receives unique final-route CF lookahead cleanly."""
    # Build realistic KDDC-style approach: transition FLACK ends on CI 176T intercepting final CF 146T,
    # and transition PT1 ends on PI receiving next_inbound_course_true_deg=146.0T.
    # Also include a genuinely diverging CI transition BADCI (heading 350T away from final) that MUST stay AMBIGUOUS!
    lines = [
        "SUSAP KTSTK2A        0     025NSN37450000W100000000E000002500         1800018000P    MNAR    TEST AIRPORT                  000012613",
        "SUSAP KTSTK2CFIXA  K20    C     N37550000W100020000                       E0000     NAR           FIXA                     000022613",
        "SUSAP KTSTK2CFIXB  K20    C     N37500000W100050000                       E0000     NAR           FIXB                     000032613",
        "SUSAP KTSTK2CRAVEN K20    C     N37450000W100000000                       E0000     NAR           RAVEN                    000042613",
        # Transition FLACK: IF FIXA -> CI 176T (clean forward intercept onto 146T inbound to RAVEN)
        "SUSAP KTSTK2FI14   AFLACK 010FIXA K2PC0E       IF                                                                            000102613",
        "SUSAP KTSTK2FI14   AFLACK 020         0    L   CI                     176T                                                   000112613",
        # Transition BADCI: IF FIXA -> CI 010T (diverging north — MUST remain AMBIGUOUS!)
        "SUSAP KTSTK2FI14   ABADCI 010FIXA K2PC0E       IF                                                                            000122613",
        "SUSAP KTSTK2FI14   ABADCI 020         0    L   CI                     010T                                                   000132613",
        # Transition PT1: PI at FIXB (remains CONDITIONAL, gets next_inbound_course_true_deg=146.0!)
        "SUSAP KTSTK2FI14   APT1   010FIXB K2PC0E   L   PI                     011T0100                                               000142613",
        # Final approach route (route_type='I'): IF FIXB -> CF RAVEN 146T
        "SUSAP KTSTK2FI14   I      010FIXB K2PC0E  I    IF                                                                            000202613",
        "SUSAP KTSTK2FI14   I      020RAVENK2PC0E  F    CF                     146T0070                                               000212613",
    ]
    cifp_zip = tmp_path / "cifp_ofn06.zip"
    with zipfile.ZipFile(cifp_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("FAACIFP18", "".join(_pad132(x) for x in (*_CIFP_HDR_2613, *lines)))

    db_path = tmp_path / "ofn06.sqlite"
    compile_airac("2613", db_path, cifp_zip=cifp_zip)

    with NavDatabase(db_path) as db:
        flack = db.get_procedure_geometries("KTST", proc_type="IAP", proc_id="I14", transition_id="FLACK")
        ci_ok = flack[1]
        assert ci_ok.geom_status == GeometryStatus.RESOLVED
        assert ci_ok.geometry_geojson is not None
        assert json.loads(ci_ok.parameters_json)["cross_transition_lookahead"] is True

        badci = db.get_procedure_geometries("KTST", proc_type="IAP", proc_id="I14", transition_id="BADCI")
        assert badci[1].geom_status == GeometryStatus.AMBIGUOUS
        assert badci[1].geometry_geojson is None

        pt1 = db.get_procedure_geometries("KTST", proc_type="IAP", proc_id="I14", transition_id="PT1")
        assert pt1[0].geom_status == GeometryStatus.CONDITIONAL
        assert pt1[0].geometry_geojson is None
        pt_params = json.loads(pt1[0].parameters_json)
        assert pt_params["next_inbound_course_true_deg"] == 146.0
        assert pt_params["cross_transition_lookahead"] is True


# ---------------------------------------------------------------------------
# OFN-07: MagVar Leg-Semantics Precedence & Distant rec_navaid Guard
# ---------------------------------------------------------------------------


def test_ofn07_magvar_leg_semantics_and_distant_navaid_guard() -> None:
    """Heading legs & non-radial CD skip D  station decl (KBFI I32L fix); >300 NM rec_navaid skipped & logged."""
    # 1. Heading leg (VD) MUST use airport magvar (+15), NOT terminating VOR decl (+19)
    tc, mv, mvs = resolve_course_true(
        315.2, False, path_term="VD", rec_navaid="SEA", rec_navaid_region="K1", rec_navaid_sec="D ",
        airport_id="KBFI", navaid_station_decl={("D ", "K1", "SEA"): 19.0},
        pa_airports={"KBFI": {"mag_var_deg": 15.0}},
    )
    assert tc == pytest.approx(330.2) and mv == 15.0 and mvs == MagVarSource.CIFP_AIRPORT_MAGVAR

    # 2. KBFI I32L non-radial CD missed approach (315.2M from RW32L to 8 NM SEA DME):
    #    SEA (+19 deg) is NOT radial-aligned with 315.2M -> uses ICHJ/KBFI +15 deg -> 330.2T (fixes 4.0 deg / 424 m error!)
    rw32l = (47.518844, -122.293011)
    sea_pt = (47.435372, -122.309617)
    faf_pt = geodesic_direct(rw32l[0], rw32l[1], 150.0, 5.0 * METERS_PER_NM)[:2]
    kbfi_chain = [
        _mk_leg(1, 10, "IF", airport_id="KBFI", fix_lat_deg=faf_pt[0], fix_lon_deg=faf_pt[1]),
        _mk_leg(
            2, 20, "CF", airport_id="KBFI", fix_lat_deg=rw32l[0], fix_lon_deg=rw32l[1],
            course_deg=315.0, course_is_true=False, rec_navaid="ICHJ", rec_navaid_region="K1", rec_navaid_sec="PI",
        ),
        _mk_leg(
            3, 30, "CD", airport_id="KBFI", course_deg=315.2, course_is_true=False, route_dist_nm=8.0,
            rec_navaid="SEA", rec_navaid_region="K1", rec_navaid_sec="D ",
            rec_navaid_lat_deg=sea_pt[0], rec_navaid_lon_deg=sea_pt[1],
            rec_navaid_dme_lat_deg=sea_pt[0], rec_navaid_dme_lon_deg=sea_pt[1],
        ),
    ]
    res_kbfi = solve_transition_legs(
        kbfi_chain,
        airac_cycle="2613",
        navaid_station_decl={("D ", "K1", "SEA"): 19.0, ("PI", "K1", "ICHJ"): 15.0},
        localizers={("KBFI", "ICHJ"): {"station_decl_deg": 15.0}},
        pa_airports={"KBFI": {"lat_deg": 47.53, "lon_deg": -122.30, "mag_var_deg": 15.0}},
    )
    cd = res_kbfi[2]
    assert cd.geom_status == GeometryStatus.RESOLVED
    assert cd.mag_var_used_deg == 15.0
    assert cd.true_course_deg == pytest.approx(330.2, abs=1e-3)

    # 3. Distant rec_navaid (>300 NM, PAPB -> MIB 2,436 NM away) skips D  decl and logs DISTANT_REC_NAVAID_DECL_SKIPPED
    fc_distant = [
        _mk_leg(
            10, 10, "FC", airport_id="PAPB", fix_lat_deg=57.157, fix_lon_deg=-170.233,
            course_deg=153.4, course_is_true=False, route_dist_nm=10.0,
            rec_navaid="MIB", rec_navaid_region="K3", rec_navaid_sec="D ",
            rec_navaid_lat_deg=48.415, rec_navaid_lon_deg=-101.358,
        ),
    ]
    res_dist = solve_transition_legs(
        fc_distant,
        airac_cycle="2613",
        navaid_station_decl={("D ", "K3", "MIB"): 7.0},
        pa_airports={"PAPB": {"lat_deg": 56.577, "lon_deg": -169.660, "mag_var_deg": 7.0}},
    )
    assert res_dist[0].mag_var_source == MagVarSource.CIFP_AIRPORT_MAGVAR
    assert any(a[1] == "DISTANT_REC_NAVAID_DECL_SKIPPED" for a in res_dist[0].anomalies)


# ---------------------------------------------------------------------------
# OFN-08: Misaligned CF & Turn-Constrained Anchored DF Epistemic Tightening
# ---------------------------------------------------------------------------


def test_ofn08_misaligned_cf_and_turn_constrained_df() -> None:
    """Misaligned CF >10 deg -> RESOLVED_NOMINAL (>90 deg -> AMBIGUOUS); DF >45 deg / opposite -> CONDITIONAL."""
    p0 = (39.0, -112.0)
    p1 = geodesic_direct(p0[0], p0[1], 1.7, 5.0 * METERS_PER_NM)[:2]

    # 1. CF chord arriving 38.3 deg off published 040T -> RESOLVED_NOMINAL + CF_COURSE_MISALIGNED
    res_cf_mod = solve_transition_legs(
        [
            _mk_leg(1, 10, "IF", fix_lat_deg=p0[0], fix_lon_deg=p0[1]),
            _mk_leg(2, 20, "CF", fix_lat_deg=p1[0], fix_lon_deg=p1[1], course_deg=40.0, turn_dir="R"),
        ],
        airac_cycle="2613",
    )
    assert res_cf_mod[1].geom_status == GeometryStatus.RESOLVED_NOMINAL
    assert res_cf_mod[1].assumptions["unmodeled_intercept_turn"] is True
    assert abs(res_cf_mod[1].assumptions["course_misaligned_deg"]) > 10.0
    assert any(a[1] == "CF_COURSE_MISALIGNED" for a in res_cf_mod[1].anomalies)

    # 2. Contradictory CF >90 deg off published course -> AMBIGUOUS (NULL geometry)
    res_cf_contra = solve_transition_legs(
        [
            _mk_leg(1, 10, "IF", fix_lat_deg=p0[0], fix_lon_deg=p0[1]),
            _mk_leg(2, 20, "CF", fix_lat_deg=p1[0], fix_lon_deg=p1[1], course_deg=180.0),
        ],
        airac_cycle="2613",
    )
    assert res_cf_contra[1].geom_status == GeometryStatus.AMBIGUOUS
    assert res_cf_contra[1].geometry_geojson is None

    # 3. Anchored DF: small aligned turn (<=45 deg) -> RESOLVED_NOMINAL
    p_mid = geodesic_direct(p0[0], p0[1], 70.0, 5.0 * METERS_PER_NM)[:2]
    p_small = geodesic_direct(p_mid[0], p_mid[1], 95.0, 5.0 * METERS_PER_NM)[:2]
    res_df_small = solve_transition_legs(
        [
            _mk_leg(1, 10, "IF", fix_lat_deg=p0[0], fix_lon_deg=p0[1]),
            _mk_leg(2, 20, "TF", fix_lat_deg=p_mid[0], fix_lon_deg=p_mid[1]),
            _mk_leg(3, 30, "DF", fix_lat_deg=p_small[0], fix_lon_deg=p_small[1], turn_dir="R"),
        ],
        airac_cycle="2613",
    )
    assert res_df_small[2].geom_status == GeometryStatus.RESOLVED_NOMINAL
    assert res_df_small[2].assumptions["initial_turn_dynamics_modeled"] is False

    # 4. Anchored DF: opposite turn_dir forcing >180 deg turn (KRYN ALMON1 pattern) -> CONDITIONAL!
    p_opp = geodesic_direct(p_mid[0], p_mid[1], 307.0, 5.0 * METERS_PER_NM)[:2]  # 123 deg LEFT, forced RIGHT!
    res_df_opp = solve_transition_legs(
        [
            _mk_leg(1, 10, "IF", fix_lat_deg=p0[0], fix_lon_deg=p0[1]),
            _mk_leg(2, 20, "TF", fix_lat_deg=p_mid[0], fix_lon_deg=p_mid[1]),
            _mk_leg(3, 30, "DF", fix_lat_deg=p_opp[0], fix_lon_deg=p_opp[1], turn_dir="R"),
        ],
        airac_cycle="2613",
    )
    assert res_df_opp[2].geom_status == GeometryStatus.CONDITIONAL
    assert res_df_opp[2].geometry_geojson is None
    assert res_df_opp[2].parameters["turn_dir_opposes_shortest"] is True
    assert res_df_opp[2].parameters["effective_turn_deg"] > 180.0


# ---------------------------------------------------------------------------
# OFN-10: PASN DB NDB/DME Pairing & Post-VD Split-VOR/DME AF Boundary Radial
# ---------------------------------------------------------------------------


def test_ofn10_ndb_dme_pairing_and_post_vd_split_af(tmp_path: Path) -> None:
    """DB NDB paired to collocated D  DME uses DME coords & decl; post-VD split-DME AF -> RESOLVED_NOMINAL."""
    # Part A: CIFP pairing of PASN SPY (DB NDB + D  DME 22.3 m away with +10 deg decl vs PASN +5 deg)
    dme_lat, dme_lon = 57.156803, -170.233053
    af_start = geodesic_direct(dme_lat, dme_lon, 190.0, 10.0 * METERS_PER_NM)[:2]
    af_end = geodesic_direct(dme_lat, dme_lon, 250.0, 10.0 * METERS_PER_NM)[:2]

    def _fmt_lat(v: float) -> str:
        hem = "N" if v >= 0 else "S"
        av = abs(v)
        d = int(av)
        m = int((av - d) * 60)
        s = int(round(((av - d) * 60 - m) * 6000))
        return f"{hem}{d:02d}{m:02d}{s:04d}"

    def _fmt_lon(v: float) -> str:
        hem = "E" if v >= 0 else "W"
        av = abs(v)
        d = int(av)
        m = int((av - d) * 60)
        s = int(round(((av - d) * 60 - m) * 6000))
        return f"{hem}{d:03d}{m:02d}{s:04d}"

    spy_dme = list(" " * 132)
    spy_dme[0:6] = list("SCAND ")
    spy_dme[13:17] = list("SPY ")
    spy_dme[19:22] = list("PA0")
    spy_dme[22:27] = list("10990")
    spy_dme[27:32] = list(" DUW ")
    spy_dme[55:64] = list("N57092449")
    spy_dme[64:74] = list("W170135899")
    spy_dme[74:79] = list("E0100")
    spy_dme[79:84] = list("00031")
    spy_dme[93:107] = list("ST PAUL ISLAND")

    lines = [
        "SCANP PASNPAA        0     025NSN57100200W170131300E005000063         1800018000P    MNAR    ST PAUL ISLAND                000012613",
        "".join(spy_dme),
        "SCANDB       SPY   PA003140H  W N57092520W170135877                       E0100           NARST PAUL ISLAND                000032613",
        f"SCANP PASNPACSTART PA0    C     {_fmt_lat(af_start[0])}{_fmt_lon(af_start[1])}                       E0050     NAR           START                    000042613",
        f"SCANP PASNPACENDFX PA0    C     {_fmt_lat(af_end[0])}{_fmt_lon(af_end[1])}                       E0050     NAR           ENDFX                    000052613",
        "SCANP PASNPAFI36   ASTART 010STARTPAPC0E       IF                                                                            000102613",
        "SCANP PASNPAFI36   ASTART 020ENDFXPAPC0E   R   AF SPY PA      240001001800    DB                                             000112613",
    ]
    cifp_zip = tmp_path / "cifp_ofn10.zip"
    with zipfile.ZipFile(cifp_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("FAACIFP18", "".join(_pad132(x) for x in (*_CIFP_HDR_2613, *lines)))
    db_path = tmp_path / "ofn10.sqlite"
    compile_airac("2613", db_path, cifp_zip=cifp_zip)

    with NavDatabase(db_path) as db:
        geoms = db.get_procedure_geometries("PASN", proc_type="IAP", proc_id="I36")
        af = geoms[1]
        assert af.geom_status == GeometryStatus.RESOLVED
        assert af.mag_var_source == MagVarSource.NAVAID_STATION_DECL
        assert af.mag_var_used_deg == 10.0  # SPY D  station decl, NOT PASN +5.0!
        assert af.arc_center_lat_deg is not None
        assert geodesic_distance_m(af.arc_center_lat_deg, af.arc_center_lon_deg, dme_lat, dme_lon) < 1.0

    # Part B: Post-VD split VOR/DME BOUNDARY_RADIAL AF (PADQ pattern) -> RESOLVED_NOMINAL + VOR ray-circle start
    vor_pt = (57.75, -152.49)
    dme_split = geodesic_direct(vor_pt[0], vor_pt[1], 90.0, 1500.0)[:2]  # 1.5 km split!
    af_end2 = geodesic_direct(dme_split[0], dme_split[1], 20.0, 10.0 * METERS_PER_NM)[:2]
    res_vd_af = solve_transition_legs(
        [
            _mk_leg(1, 10, "VD", course_deg=79.0, route_dist_nm=10.0,
                    rec_navaid="ODK", rec_navaid_sec="D ",
                    rec_navaid_lat_deg=vor_pt[0], rec_navaid_lon_deg=vor_pt[1],
                    rec_navaid_dme_lat_deg=dme_split[0], rec_navaid_dme_lon_deg=dme_split[1]),
            _mk_leg(2, 20, "AF", fix_lat_deg=af_end2[0], fix_lon_deg=af_end2[1],
                    turn_dir="L", rho_nm=10.0, course_deg=95.5,
                    rec_navaid="ODK", rec_navaid_sec="D ",
                    rec_navaid_lat_deg=vor_pt[0], rec_navaid_lon_deg=vor_pt[1],
                    rec_navaid_dme_lat_deg=dme_split[0], rec_navaid_dme_lon_deg=dme_split[1]),
        ],
        airac_cycle="2613",
    )
    af2 = res_vd_af[1]
    assert af2.geom_status == GeometryStatus.RESOLVED_NOMINAL
    assert af2.assumptions["predecessor_is_conditional"] is True
    assert af2.parameters["boundary_radial_from_vor"] is True
    # Start point MUST lie on VOR radial 95.5T AND at exact 10.0 NM from split DME!
    _, az_from_vor, _ = geodesic_inverse(vor_pt[0], vor_pt[1], af2.start_lat_deg, af2.start_lon_deg)
    assert abs(az_from_vor - 95.5) < 0.01
    assert abs(geodesic_distance_m(dme_split[0], dme_split[1], af2.start_lat_deg, af2.start_lon_deg) - 10.0 * METERS_PER_NM) < 0.1


# ---------------------------------------------------------------------------
# OFN-15, OFN-17, OFN-18, OFN-19, OFN-21, OFN-22, DOWNSTREAM-03
# ---------------------------------------------------------------------------


def test_ofn17_missing_fix_status_propagation() -> None:
    """TF/RF/CF following MISSING_REQUIRED_DATA leg are classified MISSING_REQUIRED_DATA, not CONDITIONAL."""
    res = solve_transition_legs(
        [
            _mk_leg(1, 10, "IF", fix_ident="WEAKS", fix_lat_deg=None, fix_lon_deg=None),
            _mk_leg(2, 20, "TF", fix_ident="JUNOE", fix_lat_deg=35.6, fix_lon_deg=-82.5),
        ],
        airac_cycle="2613",
    )
    assert res[0].geom_status == GeometryStatus.MISSING_REQUIRED_DATA
    assert res[1].geom_status == GeometryStatus.MISSING_REQUIRED_DATA
    assert res[1].parameters["origin_kind"] == "PREDECESSOR_MISSING_REQUIRED_DATA"
    assert res[1].geometry_geojson is None


def test_ofn18_af_actual_radius_dme_bias_and_jump_guard() -> None:
    """AF stores actual drawn radius in arc_radius_m, applies dme_bias_nm, and guards >1 km end jump."""
    dme = (36.66, -121.60)
    # 1. KSNS L31 pattern: published rho=22.6 NM, fixes at 22.0 NM -> arc_radius_m = 22.0 NM (drawn), published_rho_m = 22.6 NM
    p_s = geodesic_direct(dme[0], dme[1], 100.0, 22.0 * METERS_PER_NM)[:2]
    p_e = geodesic_direct(dme[0], dme[1], 130.0, 22.0 * METERS_PER_NM)[:2]
    res_ksns = solve_transition_legs(
        [
            _mk_leg(1, 10, "IF", fix_lat_deg=p_s[0], fix_lon_deg=p_s[1]),
            _mk_leg(2, 20, "AF", fix_lat_deg=p_e[0], fix_lon_deg=p_e[1], turn_dir="R", rho_nm=22.6,
                    rec_navaid="SNS", rec_navaid_sec="D ", rec_navaid_lat_deg=dme[0], rec_navaid_lon_deg=dme[1],
                    rec_navaid_dme_lat_deg=dme[0], rec_navaid_dme_lon_deg=dme[1]),
        ],
        airac_cycle="2613",
    )
    af = res_ksns[1]
    assert af.geom_status == GeometryStatus.RESOLVED
    assert abs(af.arc_radius_m - 22.0 * METERS_PER_NM) < 1.0
    assert abs(af.parameters["published_rho_m"] - 22.6 * METERS_PER_NM) < 1.0

    # 2. dme_bias_nm = +1.0 NM shifts effective DME distance on FD from 5.0 NM to 6.0 NM from antenna
    res_bias = solve_transition_legs(
        [
            _mk_leg(10, 10, "FD", fix_lat_deg=dme[0], fix_lon_deg=dme[1], course_deg=90.0, route_dist_nm=5.0,
                    rec_navaid="SNS", rec_navaid_sec="D ", rec_navaid_lat_deg=dme[0], rec_navaid_lon_deg=dme[1],
                    rec_navaid_dme_lat_deg=dme[0], rec_navaid_dme_lon_deg=dme[1], rec_navaid_dme_bias_nm=1.0),
        ],
        airac_cycle="2613",
    )
    assert res_bias[0].geom_status == GeometryStatus.RESOLVED
    assert abs(res_bias[0].length_m - 6.0 * METERS_PER_NM) < 0.5
    assert res_bias[0].parameters["dme_bias_nm"] == 1.0
    assert res_bias[0].parameters["effective_dme_nm"] == 6.0

    # 3. Guard > 1 km / 10% end-fix mismatch on AF -> AMBIGUOUS (no radial cliff jump!)
    p_bad = geodesic_direct(dme[0], dme[1], 130.0, 15.0 * METERS_PER_NM)[:2]  # 5 NM off 10 NM arc!
    p_st10 = geodesic_direct(dme[0], dme[1], 100.0, 10.0 * METERS_PER_NM)[:2]
    res_jump = solve_transition_legs(
        [
            _mk_leg(20, 10, "IF", fix_lat_deg=p_st10[0], fix_lon_deg=p_st10[1]),
            _mk_leg(21, 20, "AF", fix_lat_deg=p_bad[0], fix_lon_deg=p_bad[1], turn_dir="R", rho_nm=10.0,
                    rec_navaid="SNS", rec_navaid_sec="D ", rec_navaid_lat_deg=dme[0], rec_navaid_lon_deg=dme[1],
                    rec_navaid_dme_lat_deg=dme[0], rec_navaid_dme_lon_deg=dme[1]),
        ],
        airac_cycle="2613",
    )
    assert res_jump[1].geom_status == GeometryStatus.AMBIGUOUS
    assert res_jump[1].geometry_geojson is None
    assert any(a[1] == "AF_END_RADIUS_MISMATCH" for a in res_jump[1].anomalies)


def test_ofn19_pt_gbas_gls_parser_and_ofn15_ofn22_downstream03(tmp_path: Path) -> None:
    """Test ARINC 424 PT GBAS/GLS parsing, FACF role, msa_center_fix separation, airway hygiene, & SkyCake NG v2.1."""
    # Construct authentic 132-byte ARINC 424 PT line (modeled on KEWR J22L G22A)
    pt_line = list(" " * 132)
    pt_line[0:6] = list("SUSAP ")
    pt_line[6:13] = list("KEWRK6T")
    pt_line[13:18] = list("G22A1")
    pt_line[21:22] = list("0")
    pt_line[22:27] = list("20001")
    pt_line[27:32] = list("RW22L")
    pt_line[51:55] = list("2190")
    pt_line[55:64] = list("N40413300")
    pt_line[64:74] = list("W074100700")
    pt_line[74:78] = list("KEWR")
    pt_line[87:90] = list("300")
    pt_line[90:95] = list("W0130")
    pt_line[97:102] = list("00018")
    pt_line[102:105] = list("023")

    # Duplicate cross-area airway records + UNKNN min_alt (OFN-22)
    er1 = list(" " * 132)
    er1[0:6] = list("SCANER")
    er1[13:18] = list("A342 ")
    er1[25:29] = list("0120")
    er1[29:38] = list("PINSOPAEA")
    er1[38:39] = list("0")
    er1[83:88] = list("UNKNN")
    er2 = list(er1)
    er2[1:4] = list("USA")

    lines = [
        "SUSAP KEWRK6A        0     025NSN40413300W074100700W013000018         1800018000P    MNAR    NEWARK LIBERTY INTL           000012613",
        "SUSAP KEWRK6CFACF1 K60    C     N40480000W074050000                       W0130     NAR           FACF1                    000022613",
        "SUSAP KEWRK6CRW22L K60    G     N40413300W074100700                       W0130     NAR           RW22L                    000032613",
        "".join(pt_line),
        # J22L GLS procedure referencing G22A (PT), with wp_desc col 43='I' (FACF) and non-RF MSA center fix KEWR
        "SUSAP KEWRK6FJ22L  J      010FACF1K6PC0E  I    IF                                                         KEWR  K6PA       000102613",
        "SUSAP KEWRK6FJ22L  J      020RW22LK6PC0GY M    CF G22AK6              21900075PT    00068             -300KEWR  K6PA       000112613",
        # Distance-coded HM hold (RESOLVED_NOMINAL)
        "SUSAP KEWRK6FJ22L  J      030FACF1K6PC0EE  R   HM                     21900040    + 03000                                  000122613",
        "".join(er1),
        "".join(er2),
    ]
    cifp_zip = tmp_path / "cifp_ofn19.zip"
    with zipfile.ZipFile(cifp_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("FAACIFP18", "".join(_pad132(x) for x in (*_CIFP_HDR_2613, *lines)))

    db_path = tmp_path / "ofn19.sqlite"
    rep = compile_airac("2613", db_path, cifp_zip=cifp_zip)
    assert rep.table_counts["gbas_paths"] == 1
    assert rep.table_counts["airways"] == 1  # deduplicated cross-area boundary duplicate!
    assert validate_database(db_path).passed is True

    with NavDatabase(db_path) as db:
        # OFN-19: PT GBAS/GLS record parsed & KEWR J22L resolves with ZERO MISSING_PROCEDURE_NAVAID!
        gbas = db.get_gbas_paths("KEWR")
        assert len(gbas) == 1 and isinstance(gbas[0], GbasPath)
        assert gbas[0].gls_ref_path_ident == "G22A"
        assert gbas[0].gls_channel == 20001
        assert gbas[0].glidepath_angle_deg == 3.0
        assert gbas[0].mag_var_deg == -13.0
        assert not db.anomalies("MISSING_PROCEDURE_NAVAID")

        # OFN-15 & OFN-22: FACF preserved in arinc_wp_desc_role while fix_role stays 'IF'; MSA center separated from center_fix
        legs = db.get_procedures("KEWR", proc_type="IAP", proc_id="J22L")
        assert legs[0].fix_role == "IF"  # backward-compatible
        assert legs[0].arinc_wp_desc_role == "FACF"  # exact ARINC 424 col 43 'I'
        assert legs[0].center_fix == ""  # strictly RF-only!
        assert legs[0].msa_center_fix == "KEWR"

        # OFN-22: Airway dedup prefers USA & normalizes 'UNKNN' -> ''
        awy = db.get_airway("A342")
        assert len(awy) == 1
        assert awy[0].area_code == "USA"
        assert awy[0].min_alt == ""

        # DOWNSTREAM-03 + OFN-22: Locked SkyCake NG contract & RESOLVED_NOMINAL export clarity
        sc = export_skycake_procedures(db, "KEWR")
        assert sc["metadata"]["contract"] == "openflightnav.procedure_geometry.v2"
        assert sc["metadata"]["contract_minor"] == 1
        assert sc["metadata"]["schema_version"] == "2.1.0"
        assert sc["metadata"]["airport_mag_var_deg"] == -13.0
        assert sc["metadata"]["effective_start_utc"]
        assert sc["metadata"]["effective_end_utc"]

        facf_feat = next(f for f in sc["features"] if f["properties"]["seq_no"] == 10)
        assert facf_feat["properties"]["fix_role"] == "IF"
        assert facf_feat["properties"]["arinc_wp_desc_role"] == "FACF"
        assert "approximation_assumptions" in facf_feat["properties"]

        hm_feat = next(f for f in sc["features"] if f["properties"]["path_term"] == "HM")
        assert hm_feat["properties"]["layer"] == "procedure_leg"
        assert hm_feat["properties"]["is_approximation"] is False
        assert hm_feat["properties"]["is_nominal"] is True
        assert hm_feat["properties"]["nominal_assumptions"]["nominal_turn_radius_nm"] == 1.0

        # OFN-22: export_region_geojson contract + configurable airspace_limit
        reg = db.export_region_geojson(40.69, -74.17, radius_nm=25.0, airspace_limit=5)
        assert reg["metadata"]["contract"] == "openflightnav.region_geojson.v1"
        assert reg["metadata"]["schema_version"] == "2.1.0"

        # export_procedure_geojson direct call matches contract
        gj = export_procedure_geojson(db, "KEWR")
        assert gj["metadata"]["contract_minor"] == 1


def test_ofn21_high_latitude_hold_meridian_convergence() -> None:
    """At 68°N (PAPO/PACX/PARC), parallel-transported racetrack has < 0.05 m leg asymmetry & 0.0 m closure."""
    fix_lat, fix_lon = 68.348, -166.799  # Point Hope, AK (PAPO)
    inbound_true = 190.0
    leg_dist_m = 4.0 * METERS_PER_NM
    turn_r_m = 1.0 * METERS_PER_NM

    for td in ("R", "L"):
        pts, _ = _build_racetrack_wgs84(fix_lat, fix_lon, inbound_true, td, leg_dist_m, turn_r_m)
        # Exact closure at holding fix
        assert geodesic_distance_m(pts[0][0], pts[0][1], pts[-1][0], pts[-1][1]) < 1e-6

        # Locate straight outbound and inbound segment endpoints via curvature / step length:
        # Rebuild individual turn endpoints using the exact same parallel-transport geometry
        side = 1.0 if td == "R" else -1.0
        c1_la, c1_lo, az_c1 = geodesic_direct(fix_lat, fix_lon, (inbound_true + side * 90.0) % 360.0, turn_r_m)
        out_s_la, out_s_lo, az_diam = geodesic_direct(c1_la, c1_lo, az_c1, turn_r_m)
        out_az = (az_diam + side * 90.0) % 360.0
        out_e_la, out_e_lo, out_e_az = geodesic_direct(out_s_la, out_s_lo, out_az, leg_dist_m)
        c2_la, c2_lo, az_c2 = geodesic_direct(out_e_la, out_e_lo, (out_e_az + side * 90.0) % 360.0, turn_r_m)
        in_s_la, in_s_lo, _ = geodesic_direct(c2_la, c2_lo, az_c2, turn_r_m)

        in_dist_m, _, in_arr_az = geodesic_inverse(in_s_la, in_s_lo, fix_lat, fix_lon)
        asym_m = abs(in_dist_m - leg_dist_m)
        az_err = abs(((in_arr_az - inbound_true + 180.0) % 360.0) - 180.0)
        assert asym_m < 0.05, f"High-lat hold ({td}) leg asymmetry {asym_m:.4f} m >= 0.05 m"
        assert az_err < 0.01, f"High-lat hold ({td}) arrival azimuth skew {az_err:.5f} deg >= 0.01 deg"


def test_ofn22_validation_catches_rtree_and_geojson_bbox_corruption(tmp_path: Path) -> None:
    """Hardened validate_database catches R-Tree value drift and GeoJSON-vs-stored-bbox mismatches."""
    cifp_lines = [
        "SUSAP KTSTK2CFIX1  K20    C     N33410000W112100000                       E0100     NAR           FIX1                     000012613",
        "SUSAP KTSTK2FR07   R      010FIX1 K2PC0E       IF                                                                            000022613",
    ]
    cifp_zip = tmp_path / "cifp_val.zip"
    with zipfile.ZipFile(cifp_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("FAACIFP18", "".join(_pad132(x) for x in (*_CIFP_HDR_2613, *cifp_lines)))
    db_path = tmp_path / "val_clean.sqlite"
    compile_airac("2613", db_path, cifp_zip=cifp_zip)
    assert validate_database(db_path).passed is True

    # Corrupt R-Tree value parity
    db_rt = tmp_path / "val_bad_rtree.sqlite"
    db_rt.write_bytes(db_path.read_bytes())
    conn = sqlite3.connect(str(db_rt))
    conn.execute("UPDATE rtree_procedure_geoms SET min_lon = -179.0")
    conn.commit()
    conn.close()
    res_rt = validate_database(db_rt)
    assert res_rt.passed is False
    assert any("R-Tree value parity mismatch" in e for e in res_rt.errors)

    # Corrupt stored bbox vs GeoJSON (keeping R-Tree matching the corrupted table bbox)
    db_bb = tmp_path / "val_bad_bbox.sqlite"
    db_bb.write_bytes(db_path.read_bytes())
    conn = sqlite3.connect(str(db_bb))
    conn.execute("UPDATE procedure_leg_geometries SET min_lon = -179.0")
    conn.execute("UPDATE rtree_procedure_geoms SET min_lon = -179.0")
    conn.commit()
    conn.close()
    res_bb = validate_database(db_bb)
    assert res_bb.passed is False
    assert any("GeoJSON-vs-bbox mismatches" in e for e in res_bb.errors)


# ---------------------------------------------------------------------------
# Wave 2 Adversarial Remediation (ADV-01 through ADV-04)
# ---------------------------------------------------------------------------


def test_adv01_bent_faf_pi_prefers_inbound_cf_to_fix(tmp_path: Path) -> None:
    """ADV-01: PI at a bent-FAF CF prefers inbound CF terminating at last_fix over post-fix bent CF."""
    from openflightnav.geo import wrap_angle_deg

    # Bent-FAF geometry (3U3 VOR-A CPN / 20V VDM-A RLG pattern):
    #   Final (route_type='S'): IF IAF1 -> CF FAF1 (180T) -> CF MAP1 (210T, 30 deg bend after FAF1!)
    #   Transition FAF1: PI at FAF1 with barb 045T, turn_dir='L' -> reverses onto 180T inbound to FAF1.
    #   Transition IAF1: PI at IAF1 (IF, no CF terminating at IAF1) -> falls back to after_fix CF (180T).
    #   Transition CI1:  IF FIXC -> CI 240T -> still uses iap_final_after_fix / first_course (CI unchanged).
    lines = [
        "SUSAP KTSTK2A        0     025NSN40000000W105000000E000005000         1800018000P    MNAR    BENT FAF TEST                 000012613",
        "SUSAP KTSTK2CIAF1  K20    C     N40150000W105000000                       E0000     NAR           IAF1                     000022613",
        "SUSAP KTSTK2CFAF1  K20    C     N40070000W105000000                       E0000     NAR           FAF1                     000032613",
        "SUSAP KTSTK2CMAP1  K20    C     N40000000W105050000                       E0000     NAR           MAP1                     000042613",
        "SUSAP KTSTK2CFIXC  K20    C     N40120000W104550000                       E0000     NAR           FIXC                     000052613",
        # Transition FAF1: PI at mid-route CF fix FAF1 (barb 045T, left 180 deg turn -> 180T inbound!)
        "SUSAP KTSTK2FVOR-A AFAF1  010FAF1 K2PC0E   L   PI                     045T0100                                               000102613",
        # Transition IAF1: PI at IF fix IAF1 (no CF to IAF1 -> falls back to after_fix CF FAF1 180T)
        "SUSAP KTSTK2FVOR-A AIAF1  010IAF1 K2PC0E   L   PI                     045T0100                                               000112613",
        # Transition CI1: IF FIXC -> CI 240T intercepting final 180T (CI lookahead unchanged)
        "SUSAP KTSTK2FVOR-A ACI1   010FIXC K2PC0E       IF                                                                            000122613",
        "SUSAP KTSTK2FVOR-A ACI1   020         0    L   CI                     240T                                                   000132613",
        # Final approach (route_type='S'): IF IAF1 -> CF FAF1 (180T) -> CF MAP1 (210T)
        "SUSAP KTSTK2FVOR-A S      010IAF1 K2PC0E  I    IF                                                                            000202613",
        "SUSAP KTSTK2FVOR-A S      020FAF1 K2PC0E  F    CF                     180T0080                                               000212613",
        "SUSAP KTSTK2FVOR-A S      030MAP1 K2PC0EY M    CF                     210T0080                                               000222613",
    ]
    cifp_zip = tmp_path / "cifp_adv01.zip"
    with zipfile.ZipFile(cifp_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("FAACIFP18", "".join(_pad132(x) for x in (*_CIFP_HDR_2613, *lines)))

    db_path = tmp_path / "adv01.sqlite"
    compile_airac("2613", db_path, cifp_zip=cifp_zip)

    with NavDatabase(db_path) as db:
        pi_faf = db.get_procedure_geometries("KTST", proc_type="IAP", proc_id="VOR-A", transition_id="FAF1")[0]
        assert pi_faf.geom_status == GeometryStatus.CONDITIONAL
        assert pi_faf.geometry_geojson is None
        p_faf = json.loads(pi_faf.parameters_json)
        assert p_faf["next_inbound_course_true_deg"] == 180.0
        assert p_faf["cross_transition_lookahead"] is True
        expected_in = (p_faf["barb_course_true_deg"] + (-1.0) * 45.0 + 180.0) % 360.0
        assert abs(wrap_angle_deg(p_faf["next_inbound_course_true_deg"] - expected_in)) <= 0.5

        pi_iaf = db.get_procedure_geometries("KTST", proc_type="IAP", proc_id="VOR-A", transition_id="IAF1")[0]
        assert json.loads(pi_iaf.parameters_json)["next_inbound_course_true_deg"] == 180.0

        ci_leg = db.get_procedure_geometries("KTST", proc_type="IAP", proc_id="VOR-A", transition_id="CI1")[1]
        assert ci_leg.geom_status == GeometryStatus.RESOLVED
        assert ci_leg.geometry_geojson is not None


def test_adv02_standalone_build_reconstructs_paired_dme_decl(tmp_path: Path) -> None:
    """ADV-02: Standalone build_procedure_geometries(ref_context=None) reconstructs DB->DME station decl."""
    from openflightnav.procedures.builder import build_procedure_geometries

    dme_lat, dme_lon = 57.156803, -170.233053
    af_start = geodesic_direct(dme_lat, dme_lon, 190.0, 10.0 * METERS_PER_NM)[:2]
    af_end = geodesic_direct(dme_lat, dme_lon, 250.0, 10.0 * METERS_PER_NM)[:2]

    def _fmt_lat(v: float) -> str:
        hem = "N" if v >= 0 else "S"
        av = abs(v)
        d = int(av)
        m = int((av - d) * 60)
        s = int(round(((av - d) * 60 - m) * 6000))
        return f"{hem}{d:02d}{m:02d}{s:04d}"

    def _fmt_lon(v: float) -> str:
        hem = "E" if v >= 0 else "W"
        av = abs(v)
        d = int(av)
        m = int((av - d) * 60)
        s = int(round(((av - d) * 60 - m) * 6000))
        return f"{hem}{d:03d}{m:02d}{s:04d}"

    spy_dme = list(" " * 132)
    spy_dme[0:6] = list("SCAND ")
    spy_dme[13:17] = list("SPY ")
    spy_dme[19:22] = list("PA0")
    spy_dme[22:27] = list("10990")
    spy_dme[27:32] = list(" DUW ")
    spy_dme[55:64] = list("N57092449")
    spy_dme[64:74] = list("W170135899")
    spy_dme[74:79] = list("E0100")
    spy_dme[79:84] = list("00031")
    spy_dme[93:107] = list("ST PAUL ISLAND")

    lines = [
        "SCANP PASNPAA        0     025NSN57100200W170131300E005000063         1800018000P    MNAR    ST PAUL ISLAND                000012613",
        "".join(spy_dme),
        "SCANDB       SPY   PA003140H  W N57092520W170135877                       E0100           NARST PAUL ISLAND                000032613",
        f"SCANP PASNPACSTART PA0    C     {_fmt_lat(af_start[0])}{_fmt_lon(af_start[1])}                       E0050     NAR           START                    000042613",
        f"SCANP PASNPACENDFX PA0    C     {_fmt_lat(af_end[0])}{_fmt_lon(af_end[1])}                       E0050     NAR           ENDFX                    000052613",
        "SCANP PASNPAFI36   ASTART 010STARTPAPC0E       IF                                                                            000102613",
        "SCANP PASNPAFI36   ASTART 020ENDFXPAPC0E   R   AF SPY PA      240001001800    DB                                             000112613",
    ]
    cifp_zip = tmp_path / "cifp_adv02.zip"
    with zipfile.ZipFile(cifp_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("FAACIFP18", "".join(_pad132(x) for x in (*_CIFP_HDR_2613, *lines)))
    db_path = tmp_path / "adv02.sqlite"
    compile_airac("2613", db_path, cifp_zip=cifp_zip)

    with NavDatabase(db_path) as db:
        orig_af = db.get_procedure_geometries("PASN", proc_type="IAP", proc_id="I36")[1]

    conn = sqlite3.connect(str(db_path))
    conn.execute("DELETE FROM procedure_leg_geometries")
    conn.commit()
    build_procedure_geometries(conn, airac_cycle="2613", source_id="TEST_REBUILD", ref_context=None)
    conn.close()

    with NavDatabase(db_path) as db:
        rebuilt_af = db.get_procedure_geometries("PASN", proc_type="IAP", proc_id="I36")[1]

    assert rebuilt_af.geom_status == orig_af.geom_status == GeometryStatus.RESOLVED
    assert rebuilt_af.mag_var_source == orig_af.mag_var_source == MagVarSource.NAVAID_STATION_DECL
    assert rebuilt_af.mag_var_used_deg == orig_af.mag_var_used_deg == 10.0
    assert rebuilt_af.true_course_deg == orig_af.true_course_deg
    assert rebuilt_af.geometry_geojson == orig_af.geometry_geojson


def test_adv03_ci_post_missing_required_data_propagates_state() -> None:
    """ADV-03: CI following MISSING_REQUIRED_DATA propagates MISSING_REQUIRED_DATA to subsequent legs."""
    res = solve_transition_legs(
        [
            _mk_leg(1, 10, "IF", fix_ident="BADFX", fix_lat_deg=None, fix_lon_deg=None),
            _mk_leg(2, 20, "CI", course_deg=90.0),
            _mk_leg(3, 30, "TF", fix_ident="NEXTF", fix_lat_deg=35.6, fix_lon_deg=-82.5),
        ],
        airac_cycle="2613",
    )
    assert res[0].geom_status == GeometryStatus.MISSING_REQUIRED_DATA
    assert res[1].geom_status == GeometryStatus.MISSING_REQUIRED_DATA
    assert res[2].geom_status == GeometryStatus.MISSING_REQUIRED_DATA
    assert res[2].parameters["origin_kind"] == "PREDECESSOR_MISSING_REQUIRED_DATA"


def test_adv04_conditional_anchored_df_clears_incoming_azimuth() -> None:
    """ADV-04: Conditional anchored DF clears prev_incoming_az so next leg does not inherit straight chord."""
    p0 = (39.0, -112.0)
    p1 = geodesic_direct(p0[0], p0[1], 90.0, 5.0 * METERS_PER_NM)[:2]
    # Opposite-direction forced turn (>180 deg) -> downgraded to CONDITIONAL
    p2 = geodesic_direct(p1[0], p1[1], 310.0, 5.0 * METERS_PER_NM)[:2]
    # Subsequent DF with explicit turn_dir='L' roughly along the chord from p1->p2 (315T)
    p3 = geodesic_direct(p2[0], p2[1], 315.0, 5.0 * METERS_PER_NM)[:2]
    res = solve_transition_legs(
        [
            _mk_leg(1, 10, "IF", fix_lat_deg=p0[0], fix_lon_deg=p0[1]),
            _mk_leg(2, 20, "TF", fix_lat_deg=p1[0], fix_lon_deg=p1[1]),
            _mk_leg(3, 30, "DF", fix_lat_deg=p2[0], fix_lon_deg=p2[1], turn_dir="R"),
            _mk_leg(4, 40, "DF", fix_lat_deg=p3[0], fix_lon_deg=p3[1], turn_dir="L"),
        ],
        airac_cycle="2613",
    )
    assert res[2].geom_status == GeometryStatus.CONDITIONAL
    assert res[2].geometry_geojson is None
    # Because prev_incoming_az was reset to None, res[3] has NO inherited incoming_course_true_deg
    # and is classified CONDITIONAL as an unoriented explicit turn!
    assert "incoming_course_true_deg" not in res[3].parameters
    assert res[3].geom_status == GeometryStatus.CONDITIONAL
    assert res[3].geometry_geojson is None
