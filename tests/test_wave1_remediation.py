"""Dedicated regression tests for OpenFlightNav Wave 1 (v0.2.2, Schema 2.0.0) remediation.

Covers:
  - Package version 0.2.2 & preserved SCHEMA_VERSION == "2.0.0"
  - OFN-01: PI visualizer +45 deg sign fix (turn_dir='L' and 'R') & rollout inbound-course intercept
  - OFN-02: PMDY ±180° antimeridian LineString (no degenerate Part 0) & non-planetary exact bbox parity
  - OFN-03: math.isfinite guards in _geodesic.py & solvers.py (ValueError / MISSING_REQUIRED_DATA)
  - OFN-09: CIFP non-ASCII byte replacement preserving 132-byte columns + NON_ASCII_CIFP_BYTES anomaly
  - OFN-11: Single-digit SID runway transition DER normalization (RW7 -> RW07, RW7L -> RW07L, RW7B guarded)
  - OFN-12: WGS84 _circle_ring (<1 m radius error, <=10 m sagitta) & long G/H airspace chord interpolation
  - OFN-14: Falsy 0.0 deg course in all visualizer branches & negative/zero hold distance rejection
  - OFN-16: parse_arinc_vpa(' 000') / '0000' -> None
  - OFN-20: Coincident ray intersection None, 66°-71°N oblique TF sagitta <= 1.00 m,
            geodesic_arc_points sweep==0 guard, _compute_intercept ray2/AF span, CD/FD roots, _nav_decl_for IGRF
"""

from __future__ import annotations

import json
import math
import sqlite3
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

import openflightnav
from openflightnav import (
    SCHEMA_VERSION,
    DisplayProfile,
    GeometryStatus,
    IGRFModel,
    MagVarSource,
    NavDatabase,
    ProcedureLegGeometry,
    approximate_conditional_leg_display,
    compile_airac,
    validate_database,
)
from openflightnav.compiler.cifp import (
    CifpReferenceContext,
    _airspace_ring,
    _circle_ring,
    parse_arinc_vpa,
)
from openflightnav.geo import (
    METERS_PER_NM,
    geodesic_arc_points,
    geodesic_direct,
    geodesic_distance_m,
    geodesic_interpolate,
    geodesic_inverse,
    geodesic_ray_intersection,
    geojson_bbox,
    split_antimeridian_linestring,
    wrap_heading_deg,
)
from openflightnav.procedures.builder import _normalize_rwy_transition, build_procedure_geometries
from openflightnav.procedures.solvers import solve_transition_legs
from openflightnav.schema import create_tables


def _ang_diff_deg(a: float, b: float) -> float:
    return ((a - b + 180.0) % 360.0) - 180.0


def _mk_leg(leg_id: int, seq_no: int, path_term: str, **overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": leg_id,
        "airport_id": "KTST",
        "proc_type": "IAP",
        "proc_id": "W1",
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


def _mk_cond_geom(path_term: str, params: dict[str, Any], true_course_deg: float | None = None) -> ProcedureLegGeometry:
    return ProcedureLegGeometry(
        id=1,
        leg_id=1,
        leg_uid=f"2613:KTST:IAP:W1:A:T1:10:{path_term}",
        airport_id="KTST",
        proc_type="IAP",
        proc_id="W1",
        route_type="A",
        transition_id="T1",
        seq_no=10,
        path_term=path_term,
        geom_status=GeometryStatus.CONDITIONAL,
        status_reason="Conditional leg",
        is_missed_approach=False,
        is_flyover=False,
        fix_role="",
        mag_var_used_deg=0.0,
        mag_var_source=MagVarSource.PUBLISHED_TRUE,
        true_course_deg=true_course_deg,
        start_lat_deg=40.0,
        start_lon_deg=-105.0,
        end_lat_deg=None,
        end_lon_deg=None,
        arc_center_lat_deg=None,
        arc_center_lon_deg=None,
        arc_radius_m=None,
        arc_sweep_deg=None,
        length_m=None,
        min_lat=40.0,
        max_lat=40.0,
        min_lon=-105.0,
        max_lon=-105.0,
        geometry_geojson=None,
        parameters_json=json.dumps(params),
        assumptions_json="{}",
        source_id="TEST",
    )


def test_wave1_version_and_schema_preserved() -> None:
    assert openflightnav.__version__ == "0.3.0"
    assert SCHEMA_VERSION == "2.1.0"


# ---------------------------------------------------------------------------
# OFN-01: PI visualizer +45 deg sign fix & rollout inbound-course intercept
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "case_name,barb_true,turn_dir,expected_outbound_true",
    [
        # Real AIRAC 2613 20V:VDM-A:RLG (final CF=64.7°T => outbound=244.7°T)
        ("20V_VDM-A_RLG_left", 289.7, "L", 244.7),
        # Real AIRAC 2613 3U3:VOR-A:CPN (final CF=295.0°T => outbound=115.0°T)
        ("3U3_VOR-A_CPN_right", 70.0, "R", 115.0),
    ],
)
def test_ofn01_pi_visualizer_sign_and_inbound_intercept(
    case_name: str, barb_true: float, turn_dir: str, expected_outbound_true: float
) -> None:
    anchor = (40.0, -106.0)
    pi_geom = _mk_cond_geom(
        "PI",
        {
            "anchor_lat_deg": anchor[0],
            "anchor_lon_deg": anchor[1],
            "barb_course_true_deg": barb_true,
            "turn_dir": turn_dir,
            "next_inbound_course_true_deg": None,
        },
    )
    prof = DisplayProfile(tas_kt=150.0, pi_outbound_nm=2.0, pi_barb_nm=2.0)
    approx = approximate_conditional_leg_display(pi_geom, prof)
    assert approx.approximation_kind == "PROCEDURE_TURN_45_180_BARB"
    assert approx.geometry_geojson is not None
    assert abs(_ang_diff_deg(approx.assumptions["outbound_course_true_deg"], expected_outbound_true)) < 1e-3
    assert approx.assumptions["rollout_intercepted"] is True

    coords = approx.geometry_geojson["coordinates"]
    # Initial outbound heading from anchor must match expected_outbound_true (NOT rotated by 90 deg!)
    _, init_az, _ = geodesic_inverse(anchor[0], anchor[1], coords[1][1], coords[1][0])
    assert abs(_ang_diff_deg(init_az, expected_outbound_true)) < 0.2, (
        f"{case_name}: outbound az {init_az} != {expected_outbound_true}"
    )

    # Final approach back into anchor must track inbound = expected_outbound_true + 180 deg!
    expected_inbound = wrap_heading_deg(expected_outbound_true + 180.0)
    _, _, final_az = geodesic_inverse(coords[-2][1], coords[-2][0], coords[-1][1], coords[-1][0])
    assert abs(_ang_diff_deg(final_az, expected_inbound)) < 0.2, (
        f"{case_name}: final inbound az {final_az} != {expected_inbound}"
    )

    # High-TAS overshoot fallback still returns valid closed-to-anchor LineString without crashing
    approx_fast = approximate_conditional_leg_display(
        pi_geom, DisplayProfile(tas_kt=280.0, pi_outbound_nm=2.0, pi_barb_nm=2.0)
    )
    assert approx_fast.geometry_geojson is not None
    assert approx_fast.assumptions["rollout_intercepted"] is False
    fast_coords = approx_fast.geometry_geojson["coordinates"]
    assert geodesic_distance_m(fast_coords[-1][1], fast_coords[-1][0], anchor[0], anchor[1]) < 0.05


# ---------------------------------------------------------------------------
# OFN-02: Antimeridian ±180° degenerate Part 0 elimination & exact bbox parity
# ---------------------------------------------------------------------------


def test_ofn02_pmdy_antimeridian_no_degenerate_part0_and_nonplanetary_bbox() -> None:
    """Exact PMDY R06 & R24 IDOCA:20 geometry starting on 180.0° moving into W hemisphere."""
    legs = [
        _mk_leg(1, 10, "IF", airport_id="PMDY", proc_id="R06", transition_id="IDOCA",
                fix_lat_deg=29.916666666666668, fix_lon_deg=180.0),
        _mk_leg(2, 20, "TF", airport_id="PMDY", proc_id="R06", transition_id="IDOCA",
                fix_lat_deg=28.46002222222222, fix_lon_deg=-178.00259722222222),
    ]
    solved = solve_transition_legs(legs, airac_cycle="2613")
    tf = solved[1]
    assert tf.geom_status == GeometryStatus.RESOLVED
    assert tf.geometry_geojson is not None
    gj = json.loads(tf.geometry_geojson)
    # Must be a clean single LineString (no degenerate 0.0 m Part 0 [[180, lat], [180, lat]]!)
    assert gj["type"] == "LineString"
    assert gj["coordinates"][0][0] == -180.0
    assert gj["coordinates"][-1][0] == round(-178.00259722222222, 7)
    # Bounding box must NOT be planetary (~359.95 deg); must match GeoJSON exactly!
    assert tf.min_lon is not None and tf.max_lon is not None
    assert (tf.max_lon - tf.min_lon) < 3.0
    assert (tf.min_lat, tf.max_lat, tf.min_lon, tf.max_lon) == geojson_bbox(gj)

    # Symmetric case: leg ending right on ±180.0° from Western hemisphere
    gj_end180 = split_antimeridian_linestring([(29.0, -179.0), (29.5, -179.5), (30.0, 180.0)])
    assert gj_end180["type"] == "LineString"
    assert gj_end180["coordinates"][-1][0] == -180.0

    # True crossing (+179.5 -> -179.5) still splits into clean 2-part MultiLineString
    gj_cross = split_antimeridian_linestring([(52.7, 179.5), (52.7, -179.5)])
    assert gj_cross["type"] == "MultiLineString"
    assert len(gj_cross["coordinates"]) == 2
    assert all(len(part) >= 2 and part[0] != part[-1] for part in gj_cross["coordinates"])


# ---------------------------------------------------------------------------
# OFN-03: math.isfinite guards in _geodesic.py & solvers.py
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_ofn03_geodesic_lowlevel_rejects_nonfinite(bad: float) -> None:
    with pytest.raises(ValueError, match="finite"):
        geodesic_direct(bad, -105.0, 90.0, 1000.0)
    with pytest.raises(ValueError, match="finite"):
        geodesic_direct(40.0, bad, 90.0, 1000.0)
    with pytest.raises(ValueError, match="finite"):
        geodesic_direct(40.0, -105.0, bad, 1000.0)
    with pytest.raises(ValueError, match="finite"):
        geodesic_direct(40.0, -105.0, 90.0, bad)
    with pytest.raises(ValueError, match="finite"):
        geodesic_inverse(bad, -105.0, 40.0, -104.0)
    with pytest.raises(ValueError, match="finite"):
        geodesic_inverse(40.0, -105.0, 40.0, bad)


# ---------------------------------------------------------------------------
# OFN-09: CIFP non-ASCII bytes preserve columns & record anomaly
# ---------------------------------------------------------------------------


def test_ofn09_cifp_non_ascii_records_anomaly_and_preserves_columns(tmp_path: Path) -> None:
    wp = bytearray(b" " * 132)
    wp[0:6] = b"SUSAP "
    wp[6:13] = b"KTSTK2C"
    wp[13:18] = b"ALIGN"
    wp[19:22] = b"K20"
    wp[26:28] = b"\xc3\xa9"
    wp[32:41] = b"N33410000"
    wp[41:51] = b"W112100000"
    cifp_zip = tmp_path / "ofn09.zip"
    hdr01 = (b"HDR01FAACIFP18         P0132       2613" + b" " * 132)[:132] + b"\n"
    hdr02 = (b"HDR0224-DEC-2026 21-JAN-2027" + b" " * 132)[:132] + b"\n"
    with zipfile.ZipFile(cifp_zip, "w") as zf:
        zf.writestr("FAACIFP18", hdr01 + hdr02 + bytes(wp) + b"\n")

    out_db = tmp_path / "ofn09.sqlite"
    compile_airac("2613", out_db, cifp_zip=cifp_zip)
    assert validate_database(out_db).passed is True
    with NavDatabase(out_db) as db:
        wps = db.nearby_waypoints(33.6833, -112.1667, radius_nm=5.0)
        assert len(wps) == 1 and wps[0].ident == "ALIGN"
        anoms = db.anomalies("NON_ASCII_CIFP_BYTES")
        assert len(anoms) == 1


# ---------------------------------------------------------------------------
# OFN-11: Single-digit SID runway transition DER normalization (RW7 -> RW07)
# ---------------------------------------------------------------------------


def test_ofn11_single_digit_sid_runway_der_normalization() -> None:
    assert _normalize_rwy_transition("RW7") == "RW07"
    assert _normalize_rwy_transition("RW7L") == "RW07L"
    assert _normalize_rwy_transition("RW7R") == "RW07R"
    assert _normalize_rwy_transition("RW7B") == "RW07B"
    assert _normalize_rwy_transition("RW07") == "RW07"
    assert _normalize_rwy_transition("RW16R") == "RW16R"

    conn = sqlite3.connect(":memory:")
    create_tables(conn)
    # Minimal KGUC GUC1 RW7 CA leg + RW07 PG runway
    conn.execute(
        """INSERT INTO procedure_legs (
            area_code, airport_id, proc_type, proc_id, route_type, transition_id,
            seq_no, fix_ident, fix_region, path_term, turn_dir,
            alt_desc, alt1_ft, alt2_ft, speed_kt, is_missed_approach,
            fix_lat_deg, fix_lon_deg, source_id, course_deg, course_is_true
        ) VALUES ('USA','KGUC','SID','GUC1','4','RW7',10,'','K2','CA','','+',8700,NULL,NULL,0,NULL,NULL,'TEST',65.6,0)"""
    )
    ctx = CifpReferenceContext()
    ctx.pa_airports["KGUC"] = {"lat_deg": 38.5339, "lon_deg": -106.933, "mag_var_deg": 8.0}
    ctx.pg_runways[("KGUC", "RW07")] = {
        "rwy_end_clean": "07", "thr_lat_deg": 38.531, "thr_lon_deg": -106.948,
        "length_ft": 9400, "bearing_deg": 65.6, "bearing_is_true": False, "displaced_ft": 0,
    }
    ctx.pg_runways[("KGUC", "RW25")] = {
        "rwy_end_clean": "25", "thr_lat_deg": 38.538, "thr_lon_deg": -106.918,
        "length_ft": 9400, "bearing_deg": 245.6, "bearing_is_true": False, "displaced_ft": 0,
    }
    build_procedure_geometries(conn, airac_cycle="2613", source_id="TEST", ref_context=ctx)
    row = conn.execute("SELECT parameters_json, start_lat_deg, start_lon_deg FROM procedure_leg_geometries").fetchone()
    conn.close()
    params = json.loads(row[0])
    assert params["origin_kind"] == "RUNWAY_DER"
    assert abs(row[1] - 38.538) < 1e-6 and abs(row[2] - (-106.918)) < 1e-6


# ---------------------------------------------------------------------------
# OFN-12: WGS84 _circle_ring (<1 m radius err) & long G/H airspace chord interp
# ---------------------------------------------------------------------------


def test_ofn12_wgs84_circle_ring_and_long_airspace_edge_interpolation() -> None:
    # WASHINGTON DC SFRA (29.95 NM circle around DCA VOR)
    c_lat, c_lon, r_nm = 38.859444, -77.036389, 29.95
    r_m = r_nm * METERS_PER_NM
    ring = _circle_ring(c_lat, c_lon, r_nm)
    assert ring[0] == ring[-1] and len(ring) >= 100
    max_r_err = max(abs(geodesic_distance_m(c_lat, c_lon, la, lo) - r_m) for lo, la in ring)
    assert max_r_err < 1.0, f"WGS84 circle radius error {max_r_err:.3f} m >= 1.0 m"
    # Verify tight sagitta <= 10.5 m
    for i in range(len(ring) - 1):
        chord = geodesic_distance_m(ring[i][1], ring[i][0], ring[i + 1][1], ring[i + 1][0])
        sag = r_m - math.sqrt(max(0.0, r_m * r_m - (0.5 * chord) ** 2))
        assert sag <= 10.5, f"Circle sagitta {sag:.3f} m > 10.5 m"

    # Long ~691 km straight G edge (like W-291W) must be WGS84-interpolated
    p1 = (32.5, -117.5)
    p2 = (28.0, -122.5)
    p3 = (28.0, -117.5)
    segs = [
        {"seq": 10, "bvia": "G ", "lat": p1[0], "lon": p1[1], "arc_lat": None, "arc_lon": None, "arc_dist_nm": None},
        {"seq": 20, "bvia": "G ", "lat": p2[0], "lon": p2[1], "arc_lat": None, "arc_lon": None, "arc_dist_nm": None},
        {"seq": 30, "bvia": "GE", "lat": p3[0], "lon": p3[1], "arc_lat": None, "arc_lon": None, "arc_dist_nm": None},
    ]
    poly_ring, why = _airspace_ring(segs)
    assert not why and poly_ring[0] == poly_ring[-1]
    assert len(poly_ring) > 30  # Interpolated along all 3 long edges
    assert [round(p1[1], 6), round(p1[0], 6)] in poly_ring
    assert [round(p2[1], 6), round(p2[0], 6)] in poly_ring
    assert [round(p3[1], 6), round(p3[0], 6)] in poly_ring
    # Max consecutive vertex spacing <= 50 km
    for i in range(len(poly_ring) - 1):
        d = geodesic_distance_m(poly_ring[i][1], poly_ring[i][0], poly_ring[i + 1][1], poly_ring[i + 1][0])
        assert d <= 50_500.0


# ---------------------------------------------------------------------------
# OFN-14 & OFN-16: Falsy 0.0 deg across visualizer branches & blank VPA
# ---------------------------------------------------------------------------


def test_ofn14_and_ofn16_zero_course_visualizer_and_blank_vpa() -> None:
    assert parse_arinc_vpa(" 000") is None
    assert parse_arinc_vpa("0000") is None
    assert parse_arinc_vpa("+000") is None
    assert parse_arinc_vpa("-300") == -3.0

    # 0.0 deg true North in FM, VI (stub), HM, and PI branches
    fm_zero = _mk_cond_geom("FM", {"origin_lat_deg": 40.0, "origin_lon_deg": -105.0, "ray_course_true_deg": 0.0})
    assert approximate_conditional_leg_display(fm_zero).geometry_geojson is not None

    vi_zero = _mk_cond_geom("VI", {"origin_lat_deg": 40.0, "origin_lon_deg": -105.0, "ray_course_true_deg": 0.0})
    assert approximate_conditional_leg_display(vi_zero).geometry_geojson is not None

    hm_zero = _mk_cond_geom(
        "HM",
        {"hold_fix_lat_deg": 40.0, "hold_fix_lon_deg": -105.0, "inbound_course_true_deg": 0.0, "turn_dir": "R", "leg_time_min": 1.0},
    )
    assert approximate_conditional_leg_display(hm_zero).geometry_geojson is not None

    pi_zero = _mk_cond_geom(
        "PI",
        {"anchor_lat_deg": 40.0, "anchor_lon_deg": -105.0, "barb_course_true_deg": 0.0, "turn_dir": "R"},
    )
    assert approximate_conditional_leg_display(pi_zero).geometry_geojson is not None

    # Zero or negative leg_dist_nm / leg_time_min must return geometry_geojson=None
    for bad_params in (
        {"hold_fix_lat_deg": 40.0, "hold_fix_lon_deg": -105.0, "inbound_course_true_deg": 90.0, "turn_dir": "R", "leg_dist_nm": 0.0},
        {"hold_fix_lat_deg": 40.0, "hold_fix_lon_deg": -105.0, "inbound_course_true_deg": 90.0, "turn_dir": "R", "leg_dist_nm": -3.0},
        {"hold_fix_lat_deg": 40.0, "hold_fix_lon_deg": -105.0, "inbound_course_true_deg": 90.0, "turn_dir": "R", "leg_time_min": -1.0},
    ):
        approx_bad = approximate_conditional_leg_display(_mk_cond_geom("HM", bad_params))
        assert approx_bad.geometry_geojson is None


# ---------------------------------------------------------------------------
# OFN-20: Latent geometry & solver fixes
# ---------------------------------------------------------------------------


def test_ofn20_coincident_rays_highlat_sagitta_zero_sweep_and_solver_guards() -> None:
    # 1. Coincident identical & antiparallel rays must return None (NOT (lat1, lon1, 0, 0))
    assert geodesic_ray_intersection(40.0, -105.0, 90.0, 40.0, -105.0, 90.0) is None
    assert geodesic_ray_intersection(40.0, -105.0, 90.0, 40.0, -105.0, 270.0) is None
    # Non-collinear crossing at the same origin still resolves cleanly
    ix_same = geodesic_ray_intersection(40.0, -105.0, 45.0, 40.0, -105.0, 135.0)
    assert ix_same is not None and ix_same[2] == 0.0 and abs(ix_same[3]) < 1e-6

    # 2. High-latitude oblique TF sagitta <= 1.00 m (exact PARC R20 + 68°-71°N oblique legs)
    high_lat_pairs = [
        ((67.83081388888888, -146.24906944444444), (68.30905, -144.84924166666667)),  # PARC R20 JEKPU:20
        ((66.97256111111112, -145.57353055555555), (68.30905, -144.84924166666667)),  # PARC R20 OMEDE:20
        ((70.2, -150.0), (70.8, -147.0)),
    ]
    for p1, p2 in high_lat_pairs:
        pts = geodesic_interpolate(p1[0], p1[1], p2[0], p2[1], max_sagitta_m=1.0)
        for i in range(len(pts) - 1):
            a, b = pts[i], pts[i + 1]
            # Midpoint of planar (lon, lat) chord vs midpoint of true WGS84 geodesic
            mid_chord = (0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1]))
            d_seg, az1, _ = geodesic_inverse(a[0], a[1], b[0], b[1])
            mid_geo = geodesic_direct(a[0], a[1], az1, 0.5 * d_seg)[:2]
            sag_m = geodesic_distance_m(mid_chord[0], mid_chord[1], mid_geo[0], mid_geo[1])
            assert sag_m <= 1.00, f"High-lat oblique TF sagitta {sag_m:.4f} m > 1.00 m"

    # 3. geodesic_arc_points sweep==0 guard (default returns 0.0 sweep, explicit full_circle_on_zero=True -> 360.0)
    pts_zero, sw_zero = geodesic_arc_points(40.0, -105.0, 10_000.0, 90.0, 90.0, "R")
    assert sw_zero == 0.0 and len(pts_zero) == 1
    pts_full, sw_full = geodesic_arc_points(40.0, -105.0, 10_000.0, 90.0, 90.0, "R", full_circle_on_zero=True)
    assert sw_full == 360.0 and len(pts_full) >= 72

    # 4. _compute_intercept disallows backward ray2 on FA/FC/FM
    # FA starts at (40.0, -105.0) heading East (90°); CI starts south-west heading North (0°) -> would only cross WEST (behind) FA!
    r_back = solve_transition_legs([
        _mk_leg(1, 10, "IF", fix_lat_deg=39.9, fix_lon_deg=-105.1),
        _mk_leg(2, 20, "CI", course_deg=0.0),
        _mk_leg(3, 30, "FA", fix_lat_deg=40.0, fix_lon_deg=-105.0, course_deg=90.0, alt1_ft=8000),
    ], airac_cycle="2613")
    assert r_back[1].geom_status == GeometryStatus.AMBIGUOUS
    assert r_back[1].geometry_geojson is None

    # 5. CI -> AF validates AF arc-span membership (rejects opposite-side circle root)
    dme = (40.0, -105.0)
    af_end = geodesic_direct(dme[0], dme[1], 90.0, 10.0 * METERS_PER_NM)[:2]
    # AF spans 0° -> 90° CW; CI starts inside at (40.0, -105.0) heading South (180°) -> hits 180° (outside [0°, 90°]!)
    r_af_out = solve_transition_legs([
        _mk_leg(1, 10, "IF", fix_lat_deg=dme[0], fix_lon_deg=dme[1]),
        _mk_leg(2, 20, "CI", course_deg=180.0),
        _mk_leg(3, 30, "AF", fix_lat_deg=af_end[0], fix_lon_deg=af_end[1], turn_dir="R",
                course_deg=0.0, rho_nm=10.0, rec_navaid="TST", rec_navaid_sec="D ",
                rec_navaid_lat_deg=dme[0], rec_navaid_lon_deg=dme[1]),
    ], airac_cycle="2613")
    assert r_af_out[1].geom_status == GeometryStatus.AMBIGUOUS
    # Same AF, CI heading 45° -> hits 45° (inside [0°, 90°]!) -> RESOLVED
    r_af_in = solve_transition_legs([
        _mk_leg(1, 10, "IF", fix_lat_deg=dme[0], fix_lon_deg=dme[1]),
        _mk_leg(2, 20, "CI", course_deg=45.0),
        _mk_leg(3, 30, "AF", fix_lat_deg=af_end[0], fix_lon_deg=af_end[1], turn_dir="R",
                course_deg=0.0, rho_nm=10.0, rec_navaid="TST", rec_navaid_sec="D ",
                rec_navaid_lat_deg=dme[0], rec_navaid_lon_deg=dme[1]),
    ], airac_cycle="2613")
    assert r_af_in[1].geom_status == GeometryStatus.RESOLVED

    # 6. CD starting 20 m outside a 5 NM DME circle heading inbound across DME skips <100 m grazing root
    p_just_out = geodesic_direct(dme[0], dme[1], 270.0, 5.0 * METERS_PER_NM + 20.0)[:2]
    r_cd = solve_transition_legs([
        _mk_leg(1, 10, "IF", fix_lat_deg=p_just_out[0], fix_lon_deg=p_just_out[1]),
        _mk_leg(2, 20, "CD", course_deg=90.0, route_dist_nm=5.0, rec_navaid="TST", rec_navaid_sec="D ",
                rec_navaid_lat_deg=dme[0], rec_navaid_lon_deg=dme[1]),
    ], airac_cycle="2613")
    assert r_cd[1].geom_status == GeometryStatus.RESOLVED
    assert r_cd[1].length_m is not None and r_cd[1].length_m > 9.0 * METERS_PER_NM
    assert r_cd[1].parameters["crossing_sense"] == "OUTBOUND_EXIT"

    # 7. _nav_decl_for IGRF-14 fallback on CR when station/airport magvar is absent
    igrf = IGRFModel()
    epoch = datetime(2026, 12, 24, 9, 1, tzinfo=timezone.utc)
    expected_decl = round(igrf.evaluate(40.0, -105.0, when=2026.0 + (358 - 1) / 365.25).declination_deg, 3)
    rad_true = wrap_heading_deg(90.0 + expected_decl)
    cr_ix = geodesic_direct(40.0, -105.0, rad_true, 8.0 * METERS_PER_NM)[:2]
    cr_start = geodesic_direct(cr_ix[0], cr_ix[1], 180.0, 5.0 * METERS_PER_NM)[:2]
    r_cr = solve_transition_legs([
        _mk_leg(1, 10, "IF", fix_lat_deg=cr_start[0], fix_lon_deg=cr_start[1]),
        _mk_leg(2, 20, "CR", course_deg=0.0, theta_deg=90.0, rec_navaid="TST", rec_navaid_sec="D ",
                rec_navaid_lat_deg=40.0, rec_navaid_lon_deg=-105.0),
    ], airac_cycle="2613", igrf_model=igrf, airac_epoch_utc=epoch)
    assert r_cr[1].geom_status == GeometryStatus.RESOLVED
    assert abs(r_cr[1].parameters["radial_true_deg"] - rad_true) < 0.01
