"""Comprehensive unit & adversarial tests for the independent WGS84 procedure geometry engine.

Covers all 23 ARINC 424-18 path terminators, split VOR/DME antennas, localizer station
declination provenance, transition continuity, high-latitude & antimeridian geometry,
strict non-fabrication of conditional legs, and the separate visualization helper.
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from openflightnav import (
    DisplayApproximation,
    DisplayProfile,
    GeometryStatus,
    MagVarSource,
    NavDatabase,
    approximate_conditional_leg_display,
    compile_airac,
    export_procedure_geojson,
    export_skycake_procedures,
    export_webglass_procedures,
    validate_database,
)
from openflightnav.cli import main as cli_main
from openflightnav.geo import METERS_PER_NM, geodesic_direct, geodesic_distance_m
from openflightnav.procedures.solvers import ALL_ARINC_PATH_TERMINATORS, solve_transition_legs


def _mk_leg(
    leg_id: int,
    seq_no: int,
    path_term: str,
    *,
    airport_id: str = "KDEN",
    proc_type: str = "IAP",
    proc_id: str = "TEST",
    route_type: str = "R",
    transition_id: str = "",
    fix_ident: str = "",
    fix_lat_deg: float | None = None,
    fix_lon_deg: float | None = None,
    turn_dir: str = "",
    course_deg: float | None = None,
    course_is_true: bool = True,
    route_dist_nm: float | None = None,
    hold_time_min: float | None = None,
    arc_radius_nm: float | None = None,
    theta_deg: float | None = None,
    rho_nm: float | None = None,
    rec_navaid: str = "",
    rec_navaid_region: str = "K2",
    rec_navaid_sec: str = "",
    rec_navaid_lat_deg: float | None = None,
    rec_navaid_lon_deg: float | None = None,
    rec_navaid_dme_lat_deg: float | None = None,
    rec_navaid_dme_lon_deg: float | None = None,
    center_fix_lat_deg: float | None = None,
    center_fix_lon_deg: float | None = None,
    alt_desc: str = "",
    alt1_ft: int | None = None,
    is_missed_approach: bool = False,
) -> dict:
    return {
        "id": leg_id,
        "airport_id": airport_id,
        "proc_type": proc_type,
        "proc_id": proc_id,
        "route_type": route_type,
        "transition_id": transition_id,
        "seq_no": seq_no,
        "path_term": path_term,
        "fix_ident": fix_ident,
        "fix_lat_deg": fix_lat_deg,
        "fix_lon_deg": fix_lon_deg,
        "turn_dir": turn_dir,
        "turn_dir_valid": False,
        "course_deg": course_deg,
        "course_is_true": course_is_true,
        "route_dist_nm": route_dist_nm,
        "hold_time_min": hold_time_min,
        "arc_radius_nm": arc_radius_nm,
        "theta_deg": theta_deg,
        "rho_nm": rho_nm,
        "rec_navaid": rec_navaid,
        "rec_navaid_region": rec_navaid_region,
        "rec_navaid_sec": rec_navaid_sec,
        "rec_navaid_lat_deg": rec_navaid_lat_deg,
        "rec_navaid_lon_deg": rec_navaid_lon_deg,
        "rec_navaid_dme_lat_deg": rec_navaid_dme_lat_deg,
        "rec_navaid_dme_lon_deg": rec_navaid_dme_lon_deg,
        "center_fix_lat_deg": center_fix_lat_deg,
        "center_fix_lon_deg": center_fix_lon_deg,
        "alt_desc": alt_desc,
        "alt1_ft": alt1_ft,
        "alt1_ref": "MSL" if alt1_ft is not None else "",
        "alt2_ft": None,
        "alt2_ref": "",
        "trans_alt_ft": None,
        "speed_kt": None,
        "speed_desc": "",
        "vpa_deg": None,
        "rnp_nm": None,
        "los_flags": "",
        "is_missed_approach": is_missed_approach,
        "is_flyover": False,
        "fix_role": "",
    }


def test_all_23_arinc_path_terminators_coverage_and_semantics() -> None:
    """Exercise every single one of the 23 ARINC 424-18 path terminators plus unsupported fallback."""
    assert len(ALL_ARINC_PATH_TERMINATORS) == 23

    # Reference geometry around Denver (39.90, -104.65)
    c_lat, c_lon = 39.90, -104.65
    p_start = geodesic_direct(c_lat, c_lon, 0.0, 5.0 * METERS_PER_NM)[:2]
    p_rf_end = geodesic_direct(c_lat, c_lon, 90.0, 5.0 * METERS_PER_NM)[:2]
    p_tf_end = geodesic_direct(p_rf_end[0], p_rf_end[1], 180.0, 6.0 * METERS_PER_NM)[:2]

    # Split VOR vs DME antenna (~2 km apart) to verify AF/CD/FD use DME while CR uses VOR!
    vor_lat, vor_lon = 39.90, -104.65
    dme_lat, dme_lon = 39.92, -104.65
    af_start = geodesic_direct(dme_lat, dme_lon, 270.0, 10.0 * METERS_PER_NM)[:2]
    af_end = geodesic_direct(dme_lat, dme_lon, 330.0, 10.0 * METERS_PER_NM)[:2]

    # 1. Resolved chain: IF -> RF -> TF -> FC -> DF
    chain1 = [
        _mk_leg(1, 10, "IF", fix_ident="STRT", fix_lat_deg=p_start[0], fix_lon_deg=p_start[1]),
        _mk_leg(2, 20, "RF", fix_ident="REND", fix_lat_deg=p_rf_end[0], fix_lon_deg=p_rf_end[1],
                turn_dir="R", arc_radius_nm=5.0, center_fix_lat_deg=c_lat, center_fix_lon_deg=c_lon),
        _mk_leg(3, 30, "TF", fix_ident="TEND", fix_lat_deg=p_tf_end[0], fix_lon_deg=p_tf_end[1]),
        _mk_leg(4, 40, "FC", fix_ident="TEND", fix_lat_deg=p_tf_end[0], fix_lon_deg=p_tf_end[1],
                course_deg=90.0, route_dist_nm=5.0),
        _mk_leg(5, 50, "DF", fix_ident="STRT", fix_lat_deg=p_start[0], fix_lon_deg=p_start[1]),
    ]
    res1 = solve_transition_legs(chain1, airac_cycle="2613")
    assert [r.geom_status for r in res1[:4]] == [GeometryStatus.RESOLVED] * 4
    # OFN-08: Large-turn DF (>45 deg from FC 90 deg back NW to STRT) is CONDITIONAL (no fabricated geometry)
    assert res1[4].geom_status == GeometryStatus.CONDITIONAL
    assert res1[4].geometry_geojson is None
    # Verify exact RF constant radius & sweep (90 deg CW) and transition continuity (< 0.01 m)
    rf = res1[1]
    assert rf.arc_radius_m is not None and abs(rf.arc_radius_m - 5.0 * METERS_PER_NM) < 0.01
    assert rf.arc_sweep_deg is not None and abs(rf.arc_sweep_deg - 90.0) < 0.01
    assert geodesic_distance_m(rf.end_lat_deg, rf.end_lon_deg, res1[2].start_lat_deg, res1[2].start_lon_deg) < 0.01
    # Verify FC exact 5.0 NM geodesic length
    assert abs(res1[3].length_m - 5.0 * METERS_PER_NM) < 0.01

    # 2. Split DME AF arc + CI -> CF intercept chain + CD + FD + CR
    cf_fix = geodesic_direct(39.80, -104.50, 90.0, 10.0 * METERS_PER_NM)[:2]
    ci_origin = (39.75, -104.60)
    chain2 = [
        _mk_leg(10, 10, "IF", fix_ident="AFST", fix_lat_deg=af_start[0], fix_lon_deg=af_start[1]),
        _mk_leg(11, 20, "AF", fix_ident="AFEN", fix_lat_deg=af_end[0], fix_lon_deg=af_end[1],
                turn_dir="R", rho_nm=10.0, theta_deg=330.0, course_deg=270.0,
                rec_navaid="DEN", rec_navaid_sec="D ",
                rec_navaid_lat_deg=vor_lat, rec_navaid_lon_deg=vor_lon,
                rec_navaid_dme_lat_deg=dme_lat, rec_navaid_dme_lon_deg=dme_lon),
        _mk_leg(12, 30, "IF", fix_ident="CIST", fix_lat_deg=ci_origin[0], fix_lon_deg=ci_origin[1]),
        _mk_leg(13, 40, "CI", course_deg=45.0),
        _mk_leg(14, 50, "CF", fix_ident="CFIX", fix_lat_deg=cf_fix[0], fix_lon_deg=cf_fix[1],
                course_deg=90.0, route_dist_nm=10.0),
        _mk_leg(15, 60, "FD", fix_ident="VORF", fix_lat_deg=dme_lat, fix_lon_deg=dme_lon,
                course_deg=180.0, route_dist_nm=8.0,
                rec_navaid="DEN", rec_navaid_sec="D ",
                rec_navaid_lat_deg=vor_lat, rec_navaid_lon_deg=vor_lon,
                rec_navaid_dme_lat_deg=dme_lat, rec_navaid_dme_lon_deg=dme_lon),
        _mk_leg(16, 70, "CD", course_deg=180.0, route_dist_nm=12.0,
                rec_navaid="DEN", rec_navaid_sec="D ",
                rec_navaid_lat_deg=vor_lat, rec_navaid_lon_deg=vor_lon,
                rec_navaid_dme_lat_deg=dme_lat, rec_navaid_dme_lon_deg=dme_lon),
        _mk_leg(17, 80, "CR", course_deg=90.0, theta_deg=140.0,
                rec_navaid="DEN", rec_navaid_sec="D ",
                rec_navaid_lat_deg=vor_lat, rec_navaid_lon_deg=vor_lon,
                rec_navaid_dme_lat_deg=dme_lat, rec_navaid_dme_lon_deg=dme_lon),
    ]
    res2 = solve_transition_legs(
        chain2, airac_cycle="2613", navaid_station_decl={("D ", "K2", "DEN"): 0.0}
    )
    assert [r.geom_status for r in res2] == [GeometryStatus.RESOLVED] * 8
    # AF MUST center on split DME antenna, NOT VOR!
    assert res2[1].arc_center_lat_deg == dme_lat
    assert res2[1].parameters["arc_center_antenna"] == "DME_SPLIT"
    # CI -> CF exact continuity (0.000 m gap)
    assert geodesic_distance_m(res2[3].end_lat_deg, res2[3].end_lon_deg, res2[4].start_lat_deg, res2[4].start_lon_deg) < 0.01
    # FD & CD endpoints MUST lie at exact 8.0 NM and 12.0 NM from split DME antenna!
    assert abs(geodesic_distance_m(dme_lat, dme_lon, res2[5].end_lat_deg, res2[5].end_lon_deg) - 8.0 * METERS_PER_NM) < 0.05
    assert abs(geodesic_distance_m(dme_lat, dme_lon, res2[6].end_lat_deg, res2[6].end_lon_deg) - 12.0 * METERS_PER_NM) < 0.05

    # 3. Distance-coded HM/HF (RESOLVED_NOMINAL) vs Time-coded HM/HF, HA, PI (CONDITIONAL, NULL geometry!)
    chain3 = [
        _mk_leg(20, 10, "HM", fix_ident="HLD1", fix_lat_deg=39.9, fix_lon_deg=-104.6, course_deg=90.0, turn_dir="R", route_dist_nm=4.0),
        _mk_leg(21, 20, "HF", fix_ident="HLD1", fix_lat_deg=39.9, fix_lon_deg=-104.6, course_deg=90.0, turn_dir="L", route_dist_nm=5.0),
        _mk_leg(22, 30, "HM", fix_ident="HLD1", fix_lat_deg=39.9, fix_lon_deg=-104.6, course_deg=90.0, turn_dir="R", hold_time_min=1.0),
        _mk_leg(23, 40, "HA", fix_ident="HLD1", fix_lat_deg=39.9, fix_lon_deg=-104.6, course_deg=90.0, turn_dir="R", route_dist_nm=4.0, alt1_ft=8000),
        _mk_leg(24, 50, "PI", fix_ident="PTFX", fix_lat_deg=39.9, fix_lon_deg=-104.6, course_deg=225.0, turn_dir="L", route_dist_nm=10.0),
    ]
    res3 = solve_transition_legs(chain3, airac_cycle="2613")
    assert res3[0].geom_status == GeometryStatus.RESOLVED_NOMINAL and res3[0].geometry_geojson is not None
    assert res3[1].geom_status == GeometryStatus.RESOLVED_NOMINAL and res3[1].geometry_geojson is not None
    assert res3[2].geom_status == GeometryStatus.CONDITIONAL and res3[2].geometry_geojson is None
    assert res3[3].geom_status == GeometryStatus.CONDITIONAL and res3[3].geometry_geojson is None
    assert res3[4].geom_status == GeometryStatus.CONDITIONAL and res3[4].geometry_geojson is None

    # 4. ALL conditional/heading/open legs (CA, VA, FA, FM, VM, VI, VD, VR) + CA->DF MUST have geometry_geojson=None!
    cond_types = [
        _mk_leg(30, 10, "CA", course_deg=80.0, alt1_ft=6000),
        _mk_leg(31, 20, "DF", fix_ident="MISS", fix_lat_deg=39.95, fix_lon_deg=-104.55),  # after CA -> CONDITIONAL!
        _mk_leg(32, 30, "VA", course_deg=80.0, alt1_ft=6500),
        _mk_leg(33, 40, "FA", fix_ident="F1", fix_lat_deg=39.9, fix_lon_deg=-104.6, course_deg=90.0, alt1_ft=7000),
        _mk_leg(34, 50, "FM", fix_ident="F1", fix_lat_deg=39.9, fix_lon_deg=-104.6, course_deg=90.0),
        _mk_leg(35, 60, "VM", course_deg=90.0),
        _mk_leg(36, 70, "IF", fix_ident="VI0", fix_lat_deg=ci_origin[0], fix_lon_deg=ci_origin[1]),
        _mk_leg(37, 80, "VI", course_deg=45.0),
        _mk_leg(38, 90, "CF", fix_ident="CFIX", fix_lat_deg=cf_fix[0], fix_lon_deg=cf_fix[1], course_deg=90.0, route_dist_nm=10.0),
        _mk_leg(39, 100, "VD", course_deg=180.0, route_dist_nm=10.0,
                rec_navaid="DEN", rec_navaid_sec="D ", rec_navaid_lat_deg=vor_lat, rec_navaid_lon_deg=vor_lon,
                rec_navaid_dme_lat_deg=dme_lat, rec_navaid_dme_lon_deg=dme_lon),
        _mk_leg(40, 110, "IF", fix_ident="VR0", fix_lat_deg=39.80, fix_lon_deg=-104.65),
        _mk_leg(41, 120, "VR", course_deg=90.0, theta_deg=140.0,
                rec_navaid="DEN", rec_navaid_sec="D ", rec_navaid_lat_deg=vor_lat, rec_navaid_lon_deg=vor_lon),
        _mk_leg(42, 130, "XX", course_deg=90.0),
    ]
    res4 = solve_transition_legs(
        cond_types, airac_cycle="2613", initial_anchor=(39.85, -104.67), initial_anchor_kind="RUNWAY_DER",
        navaid_station_decl={("D ", "K2", "DEN"): 0.0},
    )
    for r in res4:
        if r.path_term in ("CA", "VA", "FA", "FM", "VM", "VI", "VD", "VR", "DF"):
            assert r.geom_status == GeometryStatus.CONDITIONAL, f"{r.path_term} must be CONDITIONAL"
            assert r.geometry_geojson is None, f"{r.path_term} must NEVER fabricate geometry_geojson"
        elif r.path_term == "XX":
            assert r.geom_status == GeometryStatus.UNSUPPORTED
            assert r.geometry_geojson is None
    # Verify VI stored non-authoritative zero_wind_reference_point ONLY in parameters (NOT geometry_geojson)
    vi_res = res4[7]
    assert vi_res.geometry_geojson is None
    assert vi_res.parameters["zero_wind_reference_point"]["is_zero_wind_reference_only"] is True
    # Verify CF after VI resolves as RESOLVED_NOMINAL via PUBLISHED_ROUTE_DIST_BACKPROJECTION (OFN-05)
    assert res4[8].geom_status == GeometryStatus.RESOLVED_NOMINAL
    assert res4[8].parameters["start_source"] == "PUBLISHED_ROUTE_DIST_BACKPROJECTION"
    assert res4[8].assumptions["predecessor_is_conditional"] is True


def test_antimeridian_and_high_latitude_procedure_geometry() -> None:
    """Verify exact antimeridian MultiLineString splitting and 71°N Barrow DME arc precision."""
    # Antimeridian TF crossing +179.5 -> -179.5 at 52.7°N (Aleutians)
    anti_legs = [
        _mk_leg(1, 10, "IF", airport_id="PASY", fix_ident="WEST1", fix_lat_deg=52.7, fix_lon_deg=179.5),
        _mk_leg(2, 20, "TF", airport_id="PASY", fix_ident="EAST1", fix_lat_deg=52.7, fix_lon_deg=-179.5),
    ]
    res_anti = solve_transition_legs(anti_legs, airac_cycle="2613")
    tf = res_anti[1]
    assert tf.geom_status == GeometryStatus.RESOLVED
    gj = json.loads(tf.geometry_geojson)
    assert gj["type"] == "MultiLineString"
    assert len(gj["coordinates"]) == 2
    assert gj["coordinates"][0][-1][0] == 180.0
    assert gj["coordinates"][1][0][0] == -180.0

    # High-latitude 71.285°N Barrow 16 NM DME arc
    brw_lat, brw_lon = 71.2854, -156.7660
    p1 = geodesic_direct(brw_lat, brw_lon, 350.0, 16.0 * METERS_PER_NM)[:2]
    p2 = geodesic_direct(brw_lat, brw_lon, 90.0, 16.0 * METERS_PER_NM)[:2]
    brw_legs = [
        _mk_leg(10, 10, "IF", airport_id="PABR", fix_ident="B1", fix_lat_deg=p1[0], fix_lon_deg=p1[1]),
        _mk_leg(11, 20, "AF", airport_id="PABR", fix_ident="B2", fix_lat_deg=p2[0], fix_lon_deg=p2[1],
                turn_dir="R", rho_nm=16.0, course_deg=350.0,
                rec_navaid="BRW", rec_navaid_sec="D ", rec_navaid_lat_deg=brw_lat, rec_navaid_lon_deg=brw_lon),
    ]
    res_brw = solve_transition_legs(brw_legs, airac_cycle="2613")
    af = res_brw[1]
    assert af.geom_status == GeometryStatus.RESOLVED
    coords = json.loads(af.geometry_geojson)["coordinates"]
    # Every vertex along the 71°N 16 NM arc must lie within < 0.05 m of 16.0 NM from BRW!
    for lon, lat in coords:
        assert abs(geodesic_distance_m(brw_lat, brw_lon, lat, lon) - 16.0 * METERS_PER_NM) < 0.05


def test_end_to_end_pipeline_visualizer_separation_and_exports(tmp_path: Path) -> None:
    """Verify full compile_airac -> DB -> visualizer separation -> GeoJSON/WebGlass/SkyCake/CLI."""
    def pad132(s: str) -> str:
        return (s + " " * 132)[:132] + "\n"

    cifp_lines = [
        "HDR01FAACIFP18         P0132       2613",
        "HDR0224-DEC-2026 21-JAN-2027",
        "SUSAP KPHXK2A        0     025NSN33260340W112004170E010001135         1800018000P    MNAR    PHOENIX SKY HARBOR INTL       000012601",
        "SUSAP KPHXK2GRW08    0114890780 N33262709W112013666         +0309301113089855150IISYQ1                                     889101612",
        "SUSAP KPHXK2IISYQ1   011130RW08 N33262712W1115900100780N33262100W1120105000400 03000450300E01005501120                     889112601",
        "SUSAEAENRT   AVENT K20    C   L N33413173W112020993                       E0097     NAR           AVENT                    281962605",
        "SUSAP KPHXK2CWAZUP K20    C     N33262727W112083386                       E0097     NAR           WAZUP                    878732605",
        "SUSAP KPHXK2FI08   I      010WAZUPK2PC0E  F    IF                                             18000                  0 NS   887292201",
        "SUSAP KPHXK2FI08   I      020RW08 K2PG0GY M    CF ISYQK2      2581001907800058PI    01168             -300           0 NS   887302201",
        "SUSAP KPHXK2FI08   I      030         0  M     CA                     0781        + 03000                            0 NS   887312201",
        "SUSAP KPHXK2FI08   I      040AVENTK2EA0EE  R   HM                     0972T010    + 05000                            0 NS   887342201",
    ]
    cifp_zip = tmp_path / "cifp_e2e.zip"
    with zipfile.ZipFile(cifp_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("FAACIFP18", "".join(pad132(x) for x in cifp_lines))

    out_db = tmp_path / "e2e_v2.sqlite"
    rep = compile_airac("2613", out_db, cifp_zip=cifp_zip)
    assert rep.table_counts["procedure_leg_geometries"] == 4
    assert validate_database(out_db).passed is True

    with NavDatabase(out_db) as db:
        geoms = db.get_procedure_geometries("KPHX", proc_type="IAP", proc_id="I08")
        assert len(geoms) == 4
        # CF to RW08 MUST use LOC_STATION_DECL (+10.0 deg from PI ISYQ)!
        cf = geoms[1]
        assert cf.geom_status == GeometryStatus.RESOLVED
        assert cf.mag_var_source == MagVarSource.LOC_STATION_DECL
        assert cf.mag_var_used_deg == 10.0
        assert cf.true_course_deg == 88.0

        # CA missed approach MUST be CONDITIONAL with geometry_geojson=None
        ca = geoms[2]
        assert ca.geom_status == GeometryStatus.CONDITIONAL
        assert ca.geometry_geojson is None
        assert ca.is_missed_approach is True

        # Separate visualization helper refuses RESOLVED leg and tags CONDITIONAL approximation clearly!
        with pytest.raises(ValueError, match="already RESOLVED"):
            approximate_conditional_leg_display(cf)

        approx_ca = approximate_conditional_leg_display(ca, DisplayProfile(climb_ft_per_nm=400.0, start_alt_ft=1200.0))
        assert isinstance(approx_ca, DisplayApproximation)
        assert approx_ca.is_approximation is True
        assert "NOT PUBLISHED" in approx_ca.disclaimer
        assert approx_ca.geometry_geojson is not None and approx_ca.geometry_geojson["type"] == "LineString"

        approx_hm = approximate_conditional_leg_display(geoms[3], DisplayProfile(tas_kt=180.0))
        assert approx_hm.is_approximation is True
        assert approx_hm.approximation_kind == "TAS_BASED_HOLDING_RACETRACK"
        assert approx_hm.geometry_geojson is not None

        # Default GeoJSON export excludes display approximations; opt-in puts them in a separate layer!
        gj_strict = export_procedure_geojson(db, "KPHX")
        assert not any(f["properties"]["layer"] == "procedure_display_approximation" for f in gj_strict["features"])
        gj_skycake = export_skycake_procedures(db, "KPHX", include_display_approximations=True)
        approx_feats = [f for f in gj_skycake["features"] if f["properties"]["layer"] == "procedure_display_approximation"]
        assert len(approx_feats) == 2
        assert all(f["properties"]["is_approximation"] is True for f in approx_feats)

        # WebGlass export preserves structure + missed approach + resolved vs conditional semantics
        wg = export_webglass_procedures(db, "KPHX")
        assert wg["contract"] == "openflightnav.webglass_procedures.v1"
        assert len(wg["procedures"]) == 1
        assert len(wg["procedures"][0]["common"]) == 2
        assert len(wg["procedures"][0]["missed"]) == 2

        # Spatial R-Tree query finds resolved KPHX procedure legs
        near_g = db.nearby_procedure_geometries(33.44, -112.08, radius_nm=15.0)
        assert len(near_g) >= 2

    # CLI export-procedures works end-to-end
    cli_out = tmp_path / "kphx_procs.geojson"
    assert cli_main(["export-procedures", str(out_db), "--airport", "KPHX", "--output", str(cli_out)]) == 0
    assert cli_out.is_file()
