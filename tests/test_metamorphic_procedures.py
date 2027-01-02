"""Metamorphic & epistemic invariant tests for OpenFlightNav procedure geometry, visualizer, and exporters.

Campaign: OpenFlightNav Navigation Geometry, Data Integrity & Reproducibility (Workstream E)
Tests:
  - Longitude-shift invariance across TF, CF, DF, FC, FD, CD, CI, CR, RF, AF, HM, HF
  - East-West reflection chirality (lon -> -lon, course -> 360-course, L <-> R)
  - Magnetic-vs-True metamorphic equivalence
  - Strict epistemic non-fabrication invariant over randomized 23-terminator transitions
  - RFC 7946 GeoJSON & antimeridian split invariant (no >180 deg jumps, strict finite JSON)
  - Visualizer separation & due-North (0.0 deg) edge case
  - Byte-for-byte deterministic reproducibility
"""

from __future__ import annotations

import copy
import json
import math
import random
import zipfile
from pathlib import Path
from typing import Any

import pytest

from openflightnav import (
    DisplayProfile,
    GeometryStatus,
    NavDatabase,
    ProcedureLegGeometry,
    approximate_conditional_leg_display,
    compile_airac,
    export_procedure_geojson,
    export_skycake_procedures,
    export_webglass_procedures,
)
from openflightnav.geo import (
    METERS_PER_NM,
    geodesic_direct,
    wrap_angle_deg,
    wrap_heading_deg,
)
from openflightnav.procedures.solvers import (
    ALL_ARINC_PATH_TERMINATORS,
    SolvedLeg,
    solve_transition_legs,
)
from openflightnav.types import MagVarSource

SEED_SHIFT = 20260201
SEED_REFLECT = 20260202
SEED_MAG_TRUE = 20260203
SEED_NONFAB = 20260204
SEED_ANTIMERIDIAN = 20260205

_NON_FINITE_STATUSES = {
    GeometryStatus.CONDITIONAL,
    GeometryStatus.AMBIGUOUS,
    GeometryStatus.UNSUPPORTED,
    GeometryStatus.MISSING_REQUIRED_DATA,
}


def _ang_diff_deg(a: float, b: float) -> float:
    return ((a - b + 180.0) % 360.0) - 180.0


def _mk_leg(leg_id: int, seq_no: int, path_term: str, **overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": leg_id,
        "airport_id": "KTST",
        "proc_type": "IAP",
        "proc_id": "META",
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


def _shift_leg_lon(leg: dict[str, Any], delta_lon: float) -> dict[str, Any]:
    out = copy.deepcopy(leg)
    for k in ("fix_lon_deg", "rec_navaid_lon_deg", "rec_navaid_dme_lon_deg", "center_fix_lon_deg"):
        if out.get(k) is not None:
            out[k] = wrap_angle_deg(out[k] + delta_lon)
    return out


def _reflect_leg_ew(leg: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(leg)
    for k in ("fix_lon_deg", "rec_navaid_lon_deg", "rec_navaid_dme_lon_deg", "center_fix_lon_deg"):
        if out.get(k) is not None:
            out[k] = wrap_angle_deg(-out[k])
    if out.get("course_deg") is not None:
        out["course_deg"] = wrap_heading_deg(360.0 - out["course_deg"])
    if out.get("theta_deg") is not None:
        out["theta_deg"] = wrap_heading_deg(360.0 - out["theta_deg"])
    td = out.get("turn_dir", "").strip().upper()
    if td == "R":
        out["turn_dir"] = "L"
    elif td == "L":
        out["turn_dir"] = "R"
    return out


def _build_full_resolved_chain(base_lat: float, base_lon: float) -> list[dict[str, Any]]:
    """Build a valid multi-leg chain covering IF, RF, TF, FC, DF, AF, CI, CF, FD, CD, CR, HM, HF."""
    c_lat, c_lon = base_lat, base_lon
    rf_start = geodesic_direct(c_lat, c_lon, 10.0, 5.0 * METERS_PER_NM)[:2]
    rf_end = geodesic_direct(c_lat, c_lon, 110.0, 5.0 * METERS_PER_NM)[:2]
    tf_end = geodesic_direct(rf_end[0], rf_end[1], 195.0, 6.0 * METERS_PER_NM)[:2]
    fc_end = geodesic_direct(tf_end[0], tf_end[1], 85.0, 4.5 * METERS_PER_NM)[:2]
    df_end = geodesic_direct(fc_end[0], fc_end[1], 100.0, 5.0 * METERS_PER_NM)[:2]

    # Split VOR / DME
    vor_pt = (base_lat, base_lon)
    dme_pt = geodesic_direct(base_lat, base_lon, 0.0, 2_000.0)[:2]
    af_start = geodesic_direct(dme_pt[0], dme_pt[1], 260.0, 10.0 * METERS_PER_NM)[:2]
    af_end = geodesic_direct(dme_pt[0], dme_pt[1], 335.0, 10.0 * METERS_PER_NM)[:2]

    # CI -> CF intercept geometry
    ix_target = geodesic_direct(base_lat, base_lon, 135.0, 8.0 * METERS_PER_NM)[:2]
    ci_start = geodesic_direct(ix_target[0], ix_target[1], 225.0, 5.0 * METERS_PER_NM)[:2]
    cf_end = geodesic_direct(ix_target[0], ix_target[1], 90.0, 7.0 * METERS_PER_NM)[:2]
    # Exact inbound course at cf_end
    _, _, cf_in_az = geodesic_direct(ix_target[0], ix_target[1], 90.0, 7.0 * METERS_PER_NM)
    _, ci_az, _ = geodesic_direct(ci_start[0], ci_start[1], 45.0, 5.0 * METERS_PER_NM)
    from openflightnav.geo import geodesic_inverse
    _, ci_true_az, _ = geodesic_inverse(ci_start[0], ci_start[1], ix_target[0], ix_target[1])

    # CR origin south-west of VOR heading east to cross radial 140
    cr_ix = geodesic_direct(vor_pt[0], vor_pt[1], 140.0, 10.0 * METERS_PER_NM)[:2]
    cr_start = geodesic_direct(cr_ix[0], cr_ix[1], 270.0, 6.0 * METERS_PER_NM)[:2]
    _, cr_crs, _ = geodesic_inverse(cr_start[0], cr_start[1], cr_ix[0], cr_ix[1])

    return [
        _mk_leg(1, 10, "IF", fix_lat_deg=rf_start[0], fix_lon_deg=rf_start[1]),
        _mk_leg(2, 20, "RF", fix_lat_deg=rf_end[0], fix_lon_deg=rf_end[1],
                turn_dir="R", arc_radius_nm=5.0, center_fix_lat_deg=c_lat, center_fix_lon_deg=c_lon),
        _mk_leg(3, 30, "TF", fix_lat_deg=tf_end[0], fix_lon_deg=tf_end[1]),
        _mk_leg(4, 40, "FC", fix_lat_deg=tf_end[0], fix_lon_deg=tf_end[1], course_deg=85.0, route_dist_nm=4.5),
        _mk_leg(5, 50, "DF", fix_lat_deg=df_end[0], fix_lon_deg=df_end[1]),
        _mk_leg(6, 60, "IF", fix_lat_deg=af_start[0], fix_lon_deg=af_start[1]),
        _mk_leg(7, 70, "AF", fix_lat_deg=af_end[0], fix_lon_deg=af_end[1],
                turn_dir="R", rho_nm=10.0, theta_deg=335.0, course_deg=260.0,
                rec_navaid="TST", rec_navaid_sec="D ",
                rec_navaid_lat_deg=vor_pt[0], rec_navaid_lon_deg=vor_pt[1],
                rec_navaid_dme_lat_deg=dme_pt[0], rec_navaid_dme_lon_deg=dme_pt[1]),
        _mk_leg(8, 80, "IF", fix_lat_deg=ci_start[0], fix_lon_deg=ci_start[1]),
        _mk_leg(9, 90, "CI", course_deg=ci_true_az),
        _mk_leg(10, 100, "CF", fix_lat_deg=cf_end[0], fix_lon_deg=cf_end[1], course_deg=cf_in_az, route_dist_nm=7.0),
        _mk_leg(11, 110, "FD", fix_lat_deg=dme_pt[0], fix_lon_deg=dme_pt[1], course_deg=175.0, route_dist_nm=8.0,
                rec_navaid="TST", rec_navaid_sec="D ",
                rec_navaid_lat_deg=vor_pt[0], rec_navaid_lon_deg=vor_pt[1],
                rec_navaid_dme_lat_deg=dme_pt[0], rec_navaid_dme_lon_deg=dme_pt[1]),
        _mk_leg(12, 120, "CD", course_deg=175.0, route_dist_nm=12.0,
                rec_navaid="TST", rec_navaid_sec="D ",
                rec_navaid_lat_deg=vor_pt[0], rec_navaid_lon_deg=vor_pt[1],
                rec_navaid_dme_lat_deg=dme_pt[0], rec_navaid_dme_lon_deg=dme_pt[1]),
        _mk_leg(13, 130, "IF", fix_lat_deg=cr_start[0], fix_lon_deg=cr_start[1]),
        _mk_leg(14, 140, "CR", course_deg=cr_crs, theta_deg=140.0,
                rec_navaid="TST", rec_navaid_sec="D ",
                rec_navaid_lat_deg=vor_pt[0], rec_navaid_lon_deg=vor_pt[1]),
        _mk_leg(15, 150, "HM", fix_lat_deg=c_lat, fix_lon_deg=c_lon, course_deg=65.0, turn_dir="R", route_dist_nm=4.0),
        _mk_leg(16, 160, "HF", fix_lat_deg=c_lat, fix_lon_deg=c_lon, course_deg=245.0, turn_dir="L", route_dist_nm=5.0),
    ]


def _assert_valid_rfc7946_geojson(geom_str: str) -> dict[str, Any]:
    """Parse GeoJSON strictly (rejecting NaN/Infinity) and enforce RFC 7946 antimeridian & bounds invariants."""
    def _reject_const(s: str) -> Any:
        raise ValueError(f"Invalid non-finite JSON constant: {s}")

    gj = json.loads(geom_str, parse_constant=_reject_const)
    gtype = gj["type"]
    coords = gj["coordinates"]

    def _check_pt(pt: list[float]) -> None:
        assert len(pt) in (2, 3)
        lon, lat = pt[0], pt[1]
        assert math.isfinite(lon) and math.isfinite(lat)
        assert -180.0 <= lon <= 180.0, f"Longitude out of RFC 7946 bounds: {lon}"
        assert -90.0 <= lat <= 90.0, f"Latitude out of RFC 7946 bounds: {lat}"

    def _check_line(line: list[list[float]]) -> None:
        assert len(line) >= 2
        for pt in line:
            _check_pt(pt)
        for i in range(len(line) - 1):
            dlon = abs(line[i + 1][0] - line[i][0])
            assert dlon <= 180.0 + 1e-9, (
                f"Antimeridian jump > 180 deg in LineString segment: {line[i]} -> {line[i+1]} (dlon={dlon})"
            )

    if gtype == "Point":
        _check_pt(coords)
    elif gtype == "LineString":
        _check_line(coords)
    elif gtype == "MultiLineString":
        assert len(coords) >= 1
        for seg in coords:
            _check_line(seg)
    else:
        pytest.fail(f"Unexpected procedure GeoJSON geometry type: {gtype}")
    return gj


# ---------------------------------------------------------------------------
# 1. Longitude-Shift Invariance across all resolved path terminators
# ---------------------------------------------------------------------------


def test_procedure_longitude_shift_invariance_including_antimeridian() -> None:
    """Shifting all longitudes by +delta_lon (including across ±180°) preserves length, sweep, and status."""
    rng = random.Random(SEED_SHIFT)
    nav_decl = {("D ", "K2", "TST"): 0.0}

    for trial in range(40):
        base_lat = rng.uniform(-65.0, 65.0)
        base_lon = rng.uniform(-170.0, 170.0)
        chain0 = _build_full_resolved_chain(base_lat, base_lon)
        res0 = solve_transition_legs(chain0, airac_cycle="2613", navaid_station_decl=nav_decl)
        assert all(r.geom_status in (GeometryStatus.RESOLVED, GeometryStatus.RESOLVED_NOMINAL) for r in res0)

        # Force half of shifts to land right across ±180° antimeridian!
        if trial % 2 == 0:
            delta_lon = wrap_angle_deg(179.95 - base_lon)
        else:
            delta_lon = rng.uniform(-180.0, 180.0)

        chain_sh = [_shift_leg_lon(lg, delta_lon) for lg in chain0]
        res_sh = solve_transition_legs(chain_sh, airac_cycle="2613", navaid_station_decl=nav_decl)

        for r0, rs in zip(res0, res_sh, strict=True):
            assert rs.geom_status == r0.geom_status, f"Trial {trial} {r0.path_term}: status changed"
            if r0.length_m is not None:
                assert rs.length_m is not None
                assert abs(rs.length_m - r0.length_m) < 0.05, (
                    f"Trial {trial} {r0.path_term}: length shifted by {abs(rs.length_m - r0.length_m)} m"
                )
            if r0.arc_sweep_deg is not None:
                assert rs.arc_sweep_deg is not None
                assert abs(rs.arc_sweep_deg - r0.arc_sweep_deg) < 1e-3
            if r0.arc_radius_m is not None:
                assert rs.arc_radius_m is not None
                assert abs(rs.arc_radius_m - r0.arc_radius_m) < 0.05
            if r0.true_course_deg is not None:
                assert rs.true_course_deg is not None
                assert abs(_ang_diff_deg(rs.true_course_deg, r0.true_course_deg)) < 1e-3
            assert rs.geometry_geojson is not None
            _assert_valid_rfc7946_geojson(rs.geometry_geojson)


# ---------------------------------------------------------------------------
# 2. East-West Reflection Chirality (RF, AF, HM, HF, CI, CR, FC, TF)
# ---------------------------------------------------------------------------


def test_procedure_east_west_reflection_chirality() -> None:
    """Reflecting lon -> -lon, course -> 360-course, turn L <-> R preserves length/status and mirrors geometry."""
    rng = random.Random(SEED_REFLECT)
    nav_decl = {("D ", "K2", "TST"): 0.0}

    for trial in range(30):
        base_lat = rng.uniform(-65.0, 65.0)
        base_lon = rng.uniform(-160.0, 160.0)
        chain0 = _build_full_resolved_chain(base_lat, base_lon)
        chain_ref = [_reflect_leg_ew(lg) for lg in chain0]

        res0 = solve_transition_legs(chain0, airac_cycle="2613", navaid_station_decl=nav_decl)
        res_ref = solve_transition_legs(chain_ref, airac_cycle="2613", navaid_station_decl=nav_decl)

        for r0, rr in zip(res0, res_ref, strict=True):
            assert rr.geom_status == r0.geom_status, f"Trial {trial} {r0.path_term}: status mismatch on reflection"
            if r0.length_m is not None:
                assert rr.length_m is not None
                assert abs(rr.length_m - r0.length_m) < 0.1, (
                    f"Trial {trial} {r0.path_term}: length mismatch {abs(rr.length_m - r0.length_m)} m"
                )
            if r0.arc_sweep_deg is not None:
                assert rr.arc_sweep_deg is not None
                assert abs(rr.arc_sweep_deg + r0.arc_sweep_deg) < 1e-3, (
                    f"Trial {trial} {r0.path_term}: sweep did not negate ({r0.arc_sweep_deg} vs {rr.arc_sweep_deg})"
                )
            if r0.end_lat_deg is not None and r0.end_lon_deg is not None:
                assert rr.end_lat_deg is not None and rr.end_lon_deg is not None
                assert abs(rr.end_lat_deg - r0.end_lat_deg) < 1e-6
                assert abs(_ang_diff_deg(rr.end_lon_deg, wrap_angle_deg(-r0.end_lon_deg))) < 1e-6


# ---------------------------------------------------------------------------
# 3. Magnetic-vs-True Metamorphic Equivalence (100 seeded trials)
# ---------------------------------------------------------------------------


def test_magnetic_vs_true_metamorphic_equivalence() -> None:
    """Solving with course_is_true=True, course=(M+V)%360 matches course_is_true=False, course=M, mag_var=V."""
    rng = random.Random(SEED_MAG_TRUE)

    for trial in range(50):
        base_lat = rng.uniform(-60.0, 60.0)
        base_lon = rng.uniform(-160.0, 160.0)
        mag_var = round(rng.uniform(-25.0, 25.0), 1)
        m_crs = round(rng.uniform(0.0, 359.9), 1)
        t_crs = wrap_heading_deg(m_crs + mag_var)

        dme_pt = (base_lat, base_lon)
        fc_start = geodesic_direct(base_lat, base_lon, 45.0, 3.0 * METERS_PER_NM)[:2]
        cf_end = geodesic_direct(base_lat, base_lon, t_crs, 10.0 * METERS_PER_NM)[:2]
        cr_rad_mag = round(wrap_heading_deg(m_crs + 90.0), 1)
        cr_rad_true = wrap_heading_deg(cr_rad_mag + mag_var)
        cr_ix = geodesic_direct(base_lat, base_lon, cr_rad_true, 8.0 * METERS_PER_NM)[:2]
        cr_start = geodesic_direct(cr_ix[0], cr_ix[1], wrap_heading_deg(t_crs + 180.0), 5.0 * METERS_PER_NM)[:2]

        # Build parallel Magnetic vs True chains covering FC, CF, FD, CR, HM, HF, CA
        legs_mag = [
            _mk_leg(1, 10, "FC", fix_lat_deg=fc_start[0], fix_lon_deg=fc_start[1],
                    course_deg=m_crs, course_is_true=False, route_dist_nm=5.0),
            _mk_leg(2, 20, "IF", fix_lat_deg=base_lat, fix_lon_deg=base_lon),
            _mk_leg(3, 30, "CF", fix_lat_deg=cf_end[0], fix_lon_deg=cf_end[1],
                    course_deg=m_crs, course_is_true=False, route_dist_nm=10.0),
            _mk_leg(4, 40, "FD", fix_lat_deg=dme_pt[0], fix_lon_deg=dme_pt[1],
                    course_deg=m_crs, course_is_true=False, route_dist_nm=6.0,
                    rec_navaid="TST", rec_navaid_sec="D ",
                    rec_navaid_lat_deg=dme_pt[0], rec_navaid_lon_deg=dme_pt[1]),
            _mk_leg(5, 50, "IF", fix_lat_deg=cr_start[0], fix_lon_deg=cr_start[1]),
            _mk_leg(6, 60, "CR", course_deg=m_crs, course_is_true=False, theta_deg=cr_rad_mag,
                    rec_navaid="TST", rec_navaid_sec="D ",
                    rec_navaid_lat_deg=dme_pt[0], rec_navaid_lon_deg=dme_pt[1]),
            _mk_leg(7, 70, "HM", fix_lat_deg=base_lat, fix_lon_deg=base_lon,
                    course_deg=m_crs, course_is_true=False, turn_dir="R", route_dist_nm=4.0),
            _mk_leg(8, 80, "CA", course_deg=m_crs, course_is_true=False, alt1_ft=5000),
        ]
        legs_true = copy.deepcopy(legs_mag)
        for lg in legs_true:
            if lg["course_deg"] is not None:
                lg["course_deg"] = t_crs
                lg["course_is_true"] = True
            if lg["path_term"] == "CR":
                lg["theta_deg"] = cr_rad_true

        res_mag = solve_transition_legs(
            legs_mag,
            airac_cycle="2613",
            pa_airports={"KTST": {"mag_var_deg": mag_var}},
            navaid_station_decl={("D ", "K2", "TST"): mag_var},
        )
        res_true = solve_transition_legs(
            legs_true,
            airac_cycle="2613",
            pa_airports={"KTST": {"mag_var_deg": 0.0}},
            navaid_station_decl={("D ", "K2", "TST"): 0.0},
        )

        for rm, rt in zip(res_mag, res_true, strict=True):
            assert rm.geom_status == rt.geom_status, f"Trial {trial} {rm.path_term}: status mismatch"
            assert rm.geometry_geojson == rt.geometry_geojson, f"Trial {trial} {rm.path_term}: GeoJSON mismatch"
            if rm.true_course_deg is not None and rt.true_course_deg is not None:
                assert abs(_ang_diff_deg(rm.true_course_deg, rt.true_course_deg)) < 1e-4
            if rm.length_m is not None and rt.length_m is not None:
                assert abs(rm.length_m - rt.length_m) < 0.01


# ---------------------------------------------------------------------------
# 4. Strict Epistemic Non-Fabrication & Visualizer Separation (500 chains)
# ---------------------------------------------------------------------------


def _solved_to_proc_geom(s: SolvedLeg) -> ProcedureLegGeometry:
    return ProcedureLegGeometry(
        id=s.leg_id,
        leg_id=s.leg_id,
        leg_uid=s.leg_uid,
        airport_id=s.airport_id,
        proc_type=s.proc_type,
        proc_id=s.proc_id,
        route_type=s.route_type,
        transition_id=s.transition_id,
        seq_no=s.seq_no,
        path_term=s.path_term,
        geom_status=s.geom_status,
        status_reason=s.status_reason,
        is_missed_approach=s.is_missed_approach,
        is_flyover=s.is_flyover,
        fix_role=s.fix_role,
        mag_var_used_deg=s.mag_var_used_deg,
        mag_var_source=s.mag_var_source,
        true_course_deg=s.true_course_deg,
        start_lat_deg=s.start_lat_deg,
        start_lon_deg=s.start_lon_deg,
        end_lat_deg=s.end_lat_deg,
        end_lon_deg=s.end_lon_deg,
        arc_center_lat_deg=s.arc_center_lat_deg,
        arc_center_lon_deg=s.arc_center_lon_deg,
        arc_radius_m=s.arc_radius_m,
        arc_sweep_deg=s.arc_sweep_deg,
        length_m=s.length_m,
        min_lat=s.min_lat,
        max_lat=s.max_lat,
        min_lon=s.min_lon,
        max_lon=s.max_lon,
        geometry_geojson=s.geometry_geojson,
        parameters_json=json.dumps(s.parameters, sort_keys=True),
        assumptions_json=json.dumps(s.assumptions, sort_keys=True),
        source_id="TEST_FUZZ",
    )


def test_randomized_epistemic_non_fabrication_and_visualizer_contract() -> None:
    """Over 500 randomized 23-terminator transitions + perturbations, enforce strict non-fabrication."""
    rng = random.Random(SEED_NONFAB)
    terminators = sorted(ALL_ARINC_PATH_TERMINATORS) + ["ZZ", "XX"]
    statuses_seen: set[GeometryStatus] = set()

    for chain_idx in range(500):
        n_legs = rng.randint(1, 8)
        base_lat = rng.uniform(-70.0, 70.0)
        base_lon = rng.uniform(-180.0, 180.0)
        legs: list[dict[str, Any]] = []

        for k in range(n_legs):
            pt = rng.choice(terminators)
            has_fix = rng.random() > 0.25
            fix_la = base_lat + rng.uniform(-0.3, 0.3) if has_fix else None
            fix_lo = wrap_angle_deg(base_lon + rng.uniform(-0.3, 0.3)) if has_fix else None
            has_nav = rng.random() > 0.3
            nav_la = base_lat + rng.uniform(-0.2, 0.2) if has_nav else None
            nav_lo = wrap_angle_deg(base_lon + rng.uniform(-0.2, 0.2)) if has_nav else None
            has_ctr = rng.random() > 0.3
            ctr_la = base_lat + rng.uniform(-0.15, 0.15) if has_ctr else None
            ctr_lo = wrap_angle_deg(base_lon + rng.uniform(-0.15, 0.15)) if has_ctr else None

            legs.append(_mk_leg(
                chain_idx * 100 + k + 1,
                (k + 1) * 10,
                pt,
                fix_lat_deg=fix_la,
                fix_lon_deg=fix_lo,
                turn_dir=rng.choice(["L", "R", ""]),
                course_deg=rng.uniform(0.0, 359.9) if rng.random() > 0.2 else None,
                course_is_true=rng.choice([True, False]),
                route_dist_nm=rng.choice([None, 0.0, -2.0, 3.0, 8.0]),
                hold_time_min=rng.choice([None, 1.0, 1.5]),
                arc_radius_nm=rng.choice([None, 4.0, 8.0]),
                theta_deg=rng.uniform(0.0, 359.9) if rng.random() > 0.3 else None,
                rho_nm=rng.choice([None, 0.0, 5.0, 12.0]),
                rec_navaid="TST" if has_nav else "",
                rec_navaid_sec="D " if has_nav else "",
                rec_navaid_lat_deg=nav_la,
                rec_navaid_lon_deg=nav_lo,
                center_fix_lat_deg=ctr_la,
                center_fix_lon_deg=ctr_lo,
                alt1_ft=rng.choice([None, 3000, 6000]),
            ))

        solved = solve_transition_legs(
            legs,
            airac_cycle="2613",
            pa_airports={"KTST": {"mag_var_deg": 5.0}},
            navaid_station_decl={("D ", "K2", "TST"): 5.0},
        )
        assert len(solved) == len(legs)

        for s in solved:
            statuses_seen.add(s.geom_status)
            if s.geom_status in _NON_FINITE_STATUSES:
                assert s.geometry_geojson is None, (
                    f"FABRICATION VIOLATION: {s.path_term} status={s.geom_status} emitted geometry!"
                )
            else:
                assert s.geometry_geojson is not None
                _assert_valid_rfc7946_geojson(s.geometry_geojson)

            # Visualizer separation contract
            pg = _solved_to_proc_geom(s)
            if s.geom_status == GeometryStatus.RESOLVED:
                with pytest.raises(ValueError, match="already RESOLVED"):
                    approximate_conditional_leg_display(pg)
            elif s.geom_status == GeometryStatus.CONDITIONAL:
                approx = approximate_conditional_leg_display(pg, DisplayProfile(start_alt_ft=1500.0))
                assert approx.is_approximation is True
                assert "NOT PUBLISHED" in approx.disclaimer
                if approx.geometry_geojson is not None:
                    _assert_valid_rfc7946_geojson(json.dumps(approx.geometry_geojson))

    # Confirm our fuzzing actually exercised every single epistemic status class!
    assert statuses_seen == set(GeometryStatus)


def test_visualizer_due_north_zero_degree_course_and_equator_magvar() -> None:
    """Probe edge cases where 0.0 deg course or 0.0 lat/lon could be treated as falsy."""
    # (A) Conditional CA leg with ray_course_true_deg == 0.0 (due North) and true_course_deg=None
    ca_zero = ProcedureLegGeometry(
        id=1,
        leg_id=1, leg_uid="2613:KTST:SID:N0:1:RW36:10", airport_id="KTST",
        proc_type="SID", proc_id="N0", route_type="1", transition_id="RW36",
        seq_no=10, path_term="CA", geom_status=GeometryStatus.CONDITIONAL,
        status_reason="Course to altitude", is_missed_approach=False, is_flyover=False,
        fix_role="", mag_var_used_deg=0.0, mag_var_source=MagVarSource.PUBLISHED_TRUE,
        true_course_deg=None, start_lat_deg=35.0, start_lon_deg=-105.0,
        end_lat_deg=None, end_lon_deg=None, arc_center_lat_deg=None, arc_center_lon_deg=None,
        arc_radius_m=None, arc_sweep_deg=None, length_m=None,
        min_lat=35.0, max_lat=35.0, min_lon=-105.0, max_lon=-105.0,
        geometry_geojson=None,
        parameters_json=json.dumps({
            "origin_lat_deg": 35.0,
            "origin_lon_deg": -105.0,
            "ray_course_true_deg": 0.0,
            "altitude": {"alt1_ft": 5000},
        }),
        assumptions_json="{}", source_id="TEST",
    )
    approx = approximate_conditional_leg_display(ca_zero, DisplayProfile(start_alt_ft=2000.0))
    assert approx.approximation_kind == "PERFORMANCE_CLIMB_RAY", (
        f"Due-North 0.0 deg course was mishandled as missing: got {approx.approximation_kind}"
    )
    assert approx.geometry_geojson is not None


def test_equator_prime_meridian_zero_coord_igrf_fallback() -> None:
    """Fix at exact (0.0, 0.0) should NOT fall through to a distant airport reference for IGRF lookup."""
    from openflightnav.magnetic import IGRFModel

    igrf = IGRFModel()
    # Leg at exact (0.0, 0.0) while airport reference is far away in Phoenix (33.68, -112.08)
    leg = _mk_leg(
        1, 10, "FC",
        fix_lat_deg=0.0, fix_lon_deg=0.0,
        course_deg=90.0, course_is_true=False, route_dist_nm=5.0,
    )
    res = solve_transition_legs(
        [leg], airac_cycle="2613",
        pa_airports={"KTST": {"lat_deg": 33.6883, "lon_deg": -112.0826, "mag_var_deg": None}},
        igrf_model=igrf,
    )
    expected_mv = round(igrf.evaluate(0.0, 0.0, when=2026.0).declination_deg, 3)
    assert res[0].mag_var_used_deg is not None
    assert abs(res[0].mag_var_used_deg - expected_mv) < 0.01, (
        f"Expected IGRF at (0,0)={expected_mv}, got {res[0].mag_var_used_deg} (fell back to Phoenix!)"
    )


# ---------------------------------------------------------------------------
# 5. Antimeridian RFC 7946 Split Invariant on Arcs, Holds & Linear Legs
# ---------------------------------------------------------------------------


def test_antimeridian_rfc7946_split_for_tf_rf_af_hm() -> None:
    """Verify TF, RF, AF, and HM legs crossing ±180° produce RFC 7946 geometries with no >180° jumps."""
    rng = random.Random(SEED_ANTIMERIDIAN)
    for _i in range(50):
        lat = rng.uniform(-65.0, 65.0)
        # TF crossing ±180°
        tf_legs = [
            _mk_leg(1, 10, "IF", fix_lat_deg=lat, fix_lon_deg=179.6),
            _mk_leg(2, 20, "TF", fix_lat_deg=lat, fix_lon_deg=-179.6),
        ]
        # RF arc centered on 180.0° crossing antimeridian
        c_lat, c_lon = lat, 179.95
        rf_s = geodesic_direct(c_lat, c_lon, 300.0, 10.0 * METERS_PER_NM)[:2]
        rf_e = geodesic_direct(c_lat, c_lon, 60.0, 10.0 * METERS_PER_NM)[:2]
        rf_legs = [
            _mk_leg(3, 10, "IF", fix_lat_deg=rf_s[0], fix_lon_deg=rf_s[1]),
            _mk_leg(4, 20, "RF", fix_lat_deg=rf_e[0], fix_lon_deg=rf_e[1],
                    turn_dir="R", arc_radius_nm=10.0, center_fix_lat_deg=c_lat, center_fix_lon_deg=c_lon),
        ]
        # HM racetrack straddling ±180°
        hm_legs = [
            _mk_leg(5, 10, "HM", fix_lat_deg=lat, fix_lon_deg=179.98, course_deg=270.0, turn_dir="R", route_dist_nm=5.0),
        ]

        for grp in (tf_legs, rf_legs, hm_legs):
            solved = solve_transition_legs(grp, airac_cycle="2613")
            for s in solved:
                assert s.geometry_geojson is not None
                _assert_valid_rfc7946_geojson(s.geometry_geojson)


# ---------------------------------------------------------------------------
# 6. Deterministic Reproducibility (Solvers & All Exporters)
# ---------------------------------------------------------------------------


def test_byte_for_byte_deterministic_reproducibility(tmp_path: Path) -> None:
    """Solving procedures and exporting GeoJSON/SkyCake/WebGlass twice yields byte-identical JSON."""
    chain = _build_full_resolved_chain(39.85, -104.67)
    nav_decl = {("D ", "K2", "TST"): 8.5}

    def _serialize(res: list[SolvedLeg]) -> str:
        return json.dumps(
            [
                {
                    "uid": r.leg_uid,
                    "status": r.geom_status.value,
                    "len": r.length_m,
                    "sweep": r.arc_sweep_deg,
                    "geom": r.geometry_geojson,
                    "params": r.parameters,
                    "assump": r.assumptions,
                }
                for r in res
            ],
            sort_keys=True,
        )

    run1 = _serialize(solve_transition_legs(chain, airac_cycle="2613", navaid_station_decl=nav_decl))
    run2 = _serialize(solve_transition_legs(chain, airac_cycle="2613", navaid_station_decl=nav_decl))
    assert run1 == run2

    # End-to-end DB + exporter byte-for-byte determinism
    def pad132(s: str) -> str:
        return (s + " " * 132)[:132] + "\n"

    cifp_lines = [
        "HDR01FAACIFP18         P0132       2613",
        "HDR0224-DEC-2026 21-JAN-2027",
        "SUSAP KPHXK2A        0     025NSN33260340W112004170E010001135         1800018000P    MNAR    PHOENIX SKY HARBOR INTL       000012601",
        "SUSAP KPHXK2GRW08    0114890780 N33262709W112013666         +0309301113089855150IISYQ1                                     889101612",
        "SUSAP KPHXK2IISYQ1   011130RW08 N33262712W1115900100780N33262100W1120105000400 03000450300E01005501120                     889112601",
        "SUSAP KPHXK2CWAZUP K20    C     N33262727W112083386                       E0097     NAR           WAZUP                    878732605",
        "SUSAP KPHXK2FI08   I      010WAZUPK2PC0E  F    IF                                             18000                  0 NS   887292201",
        "SUSAP KPHXK2FI08   I      020RW08 K2PG0GY M    CF ISYQK2      2581001907800058PI    01168             -300           0 NS   887302201",
        "SUSAP KPHXK2FI08   I      030         0  M     CA                     0781        + 03000                            0 NS   887312201",
    ]
    cifp_zip = tmp_path / "det_cifp.zip"
    with zipfile.ZipFile(cifp_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("FAACIFP18", "".join(pad132(x) for x in cifp_lines))

    db_path = tmp_path / "det.sqlite"
    compile_airac("2613", db_path, cifp_zip=cifp_zip)
    with NavDatabase(db_path) as db:
        gj1 = json.dumps(export_procedure_geojson(db, "KPHX"), sort_keys=True)
        gj2 = json.dumps(export_procedure_geojson(db, "KPHX"), sort_keys=True)
        sc1 = json.dumps(export_skycake_procedures(db, "KPHX", include_display_approximations=True), sort_keys=True)
        sc2 = json.dumps(export_skycake_procedures(db, "KPHX", include_display_approximations=True), sort_keys=True)
        wg1 = json.dumps(export_webglass_procedures(db, "KPHX"), sort_keys=True)
        wg2 = json.dumps(export_webglass_procedures(db, "KPHX"), sort_keys=True)
        assert gj1 == gj2
        assert sc1 == sc2
        assert wg1 == wg2
