"""Explicitly separate visualization approximation helper for conditional legs.

Designed for interactive UI renderers (e.g., SkyCake 3D view, WebGlass MFD/map)
that want to draw reference rays, climbs, holds, or procedure turns for
`CONDITIONAL` legs while keeping them structurally separated from authoritative
`RESOLVED` procedure geometries.

Every output is a `DisplayApproximation` with `is_approximation = True` and an
explicit disclaimer; it can never be inserted into `procedure_leg_geometries` or
mistaken for a `ProcedureLegGeometry`.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any

from openflightnav.geo import (
    METERS_PER_NM,
    geodesic_arc_points,
    geodesic_direct,
    geodesic_interpolate,
    geodesic_inverse,
    geodesic_ray_intersection,
    split_antimeridian_linestring,
    wrap_heading_deg,
)
from openflightnav.procedures.solvers import _build_racetrack_wgs84
from openflightnav.types import DisplayApproximation, GeometryStatus, ProcedureLegGeometry


@dataclass(frozen=True)
class DisplayProfile:
    """Caller-supplied performance & display assumptions for conditional visualization."""

    climb_ft_per_nm: float = 300.0
    min_climb_nm: float = 0.5
    max_climb_nm: float = 25.0
    vectors_stub_nm: float = 2.5
    tas_kt: float = 180.0
    standard_rate_deg_s: float = 3.0
    wind_dir_deg: float = 0.0
    wind_speed_kt: float = 0.0
    pi_outbound_nm: float = 2.0
    pi_barb_nm: float = 2.0
    start_alt_ft: float | None = None


def _turn_radius_nm(tas_kt: float, rate_deg_s: float) -> float:
    """Standard-rate turn radius in NM: R = V / (omega * 3600)."""
    omega_rad_s = math.radians(max(rate_deg_s, 0.5))
    v_nm_s = max(tas_kt, 60.0) / 3600.0
    return v_nm_s / omega_rad_s


def _wind_corrected_track_deg(heading_true_deg: float, tas_kt: float, wind_dir_deg: float, wind_speed_kt: float) -> float:
    """Compute ground track from true heading + wind vector (wind_dir = direction wind blows FROM)."""
    if wind_speed_kt <= 0.0 or tas_kt <= 0.0:
        return wrap_heading_deg(heading_true_deg)
    hdg_rad = math.radians(heading_true_deg)
    # Wind velocity blows TOWARD wind_dir + 180
    w_to_rad = math.radians(wind_dir_deg + 180.0)
    ve = tas_kt * math.sin(hdg_rad) + wind_speed_kt * math.sin(w_to_rad)
    vn = tas_kt * math.cos(hdg_rad) + wind_speed_kt * math.cos(w_to_rad)
    return wrap_heading_deg(math.degrees(math.atan2(ve, vn)))


def _first_not_none(a: Any, b: Any) -> Any:
    """Return `a` if it is not None (preserving valid 0.0 values), else `b`."""
    return a if a is not None else b


def _is_finite_num(v: Any) -> bool:
    return v is not None and isinstance(v, (int, float)) and math.isfinite(float(v))


def approximate_conditional_leg_display(
    leg_geom: ProcedureLegGeometry,
    profile: DisplayProfile | None = None,
) -> DisplayApproximation:
    """Generate an explicitly tagged visualization approximation for one `CONDITIONAL` leg.

    Raises `ValueError` if called on a `RESOLVED` leg (use `leg_geom.geometry_geojson`
    directly for resolved legs so approximations are never mixed with exact paths).
    """
    if leg_geom.geom_status == GeometryStatus.RESOLVED:
        raise ValueError(
            f"Leg {leg_geom.leg_uid} is already RESOLVED; render geometry_geojson directly "
            "instead of requesting a conditional display approximation."
        )

    prof = profile or DisplayProfile()
    params: dict[str, Any] = json.loads(leg_geom.parameters_json) if leg_geom.parameters_json else {}
    pt = leg_geom.path_term

    # 1. Climb-to-altitude legs: CA, VA, FA
    if pt in ("CA", "VA", "FA"):
        ola, olo = params.get("origin_lat_deg"), params.get("origin_lon_deg")
        crs = _first_not_none(params.get("ray_course_true_deg"), leg_geom.true_course_deg)
        if not (_is_finite_num(ola) and _is_finite_num(olo) and _is_finite_num(crs)):
            return DisplayApproximation(
                leg_uid=leg_geom.leg_uid,
                path_term=pt,
                approximation_kind="UNANCHORED_ALTITUDE_RAY",
                geometry_geojson=None,
                assumptions={"reason": "No origin anchor available"},
            )
        track = (
            _wind_corrected_track_deg(crs, prof.tas_kt, prof.wind_dir_deg, prof.wind_speed_kt)
            if pt == "VA"
            else crs
        )
        alt_info = params.get("altitude") or {}
        target_alt = alt_info.get("alt1_ft")
        if target_alt is not None and prof.start_alt_ft is not None:
            delta_ft = max(0.0, float(target_alt) - float(prof.start_alt_ft))
            run_nm = max(prof.min_climb_nm, min(prof.max_climb_nm, delta_ft / max(prof.climb_ft_per_nm, 50.0)))
        else:
            run_nm = prof.vectors_stub_nm
        ela, elo, _ = geodesic_direct(ola, olo, track, run_nm * METERS_PER_NM)
        pts = geodesic_interpolate(ola, olo, ela, elo, max_sagitta_m=5.0)
        return DisplayApproximation(
            leg_uid=leg_geom.leg_uid,
            path_term=pt,
            approximation_kind="PERFORMANCE_CLIMB_RAY",
            geometry_geojson=split_antimeridian_linestring(pts),
            assumptions={
                "climb_ft_per_nm": prof.climb_ft_per_nm,
                "start_alt_ft": prof.start_alt_ft,
                "target_alt_ft": target_alt,
                "rendered_dist_nm": round(run_nm, 3),
                "track_true_deg": round(track, 3),
                "wind_dir_deg": prof.wind_dir_deg if pt == "VA" else None,
                "wind_speed_kt": prof.wind_speed_kt if pt == "VA" else None,
            },
        )

    # 2. Manual termination rays: FM, VM
    if pt in ("FM", "VM"):
        ola, olo = params.get("origin_lat_deg"), params.get("origin_lon_deg")
        crs = _first_not_none(params.get("ray_course_true_deg"), leg_geom.true_course_deg)
        if not (_is_finite_num(ola) and _is_finite_num(olo) and _is_finite_num(crs)):
            return DisplayApproximation(
                leg_uid=leg_geom.leg_uid,
                path_term=pt,
                approximation_kind="UNANCHORED_MANUAL_RAY",
                geometry_geojson=None,
                assumptions={"reason": "No origin anchor available"},
            )
        track = (
            _wind_corrected_track_deg(crs, prof.tas_kt, prof.wind_dir_deg, prof.wind_speed_kt)
            if pt == "VM"
            else crs
        )
        ela, elo, _ = geodesic_direct(ola, olo, track, prof.vectors_stub_nm * METERS_PER_NM)
        pts = geodesic_interpolate(ola, olo, ela, elo, max_sagitta_m=5.0)
        return DisplayApproximation(
            leg_uid=leg_geom.leg_uid,
            path_term=pt,
            approximation_kind="MANUAL_VECTORS_RAY_STUB",
            geometry_geojson=split_antimeridian_linestring(pts),
            assumptions={
                "vectors_stub_nm": prof.vectors_stub_nm,
                "track_true_deg": round(track, 3),
                "wind_dir_deg": prof.wind_dir_deg if pt == "VM" else None,
                "wind_speed_kt": prof.wind_speed_kt if pt == "VM" else None,
            },
        )

    # 3. Wind-dependent heading intercepts: VI, VD, VR
    if pt in ("VI", "VD", "VR"):
        ola, olo = params.get("origin_lat_deg"), params.get("origin_lon_deg")
        ref = params.get("zero_wind_reference_point")
        if ola is not None and olo is not None and ref is not None:
            pts = geodesic_interpolate(ola, olo, ref["lat_deg"], ref["lon_deg"], max_sagitta_m=5.0)
            return DisplayApproximation(
                leg_uid=leg_geom.leg_uid,
                path_term=pt,
                approximation_kind="ZERO_WIND_HEADING_INTERCEPT",
                geometry_geojson=split_antimeridian_linestring(pts),
                assumptions={
                    "wind_kt": 0.0,
                    "heading_true_deg": params.get("ray_course_true_deg"),
                    "zero_wind_dist_m": ref.get("dist_m"),
                },
            )
        crs = _first_not_none(params.get("ray_course_true_deg"), leg_geom.true_course_deg)
        if _is_finite_num(ola) and _is_finite_num(olo) and _is_finite_num(crs):
            ela, elo, _ = geodesic_direct(ola, olo, crs, prof.vectors_stub_nm * METERS_PER_NM)
            pts = geodesic_interpolate(ola, olo, ela, elo, max_sagitta_m=5.0)
            return DisplayApproximation(
                leg_uid=leg_geom.leg_uid,
                path_term=pt,
                approximation_kind="HEADING_RAY_STUB",
                geometry_geojson=split_antimeridian_linestring(pts),
                assumptions={"vectors_stub_nm": prof.vectors_stub_nm, "heading_true_deg": crs},
            )

    # 4. Time-coded holds (HM/HF) & altitude holds (HA)
    if pt in ("HM", "HF", "HA"):
        fla, flo = params.get("hold_fix_lat_deg"), params.get("hold_fix_lon_deg")
        inbound = _first_not_none(params.get("inbound_course_true_deg"), leg_geom.true_course_deg)
        td = params.get("turn_dir")
        if _is_finite_num(fla) and _is_finite_num(flo) and _is_finite_num(inbound) and td in ("L", "R"):
            raw_dist = params.get("leg_dist_nm")
            raw_time = params.get("leg_time_min")
            if raw_dist is not None:
                if not (_is_finite_num(raw_dist) and float(raw_dist) > 0.0):
                    return DisplayApproximation(
                        leg_uid=leg_geom.leg_uid,
                        path_term=pt,
                        approximation_kind="UNRENDERABLE_CONDITIONAL",
                        geometry_geojson=None,
                        assumptions={"reason": "Non-positive hold leg_dist_nm", "leg_dist_nm": raw_dist},
                    )
                leg_nm = float(raw_dist)
            else:
                if raw_time is not None:
                    if not (_is_finite_num(raw_time) and float(raw_time) > 0.0):
                        return DisplayApproximation(
                            leg_uid=leg_geom.leg_uid,
                            path_term=pt,
                            approximation_kind="UNRENDERABLE_CONDITIONAL",
                            geometry_geojson=None,
                            assumptions={"reason": "Non-positive hold leg_time_min", "leg_time_min": raw_time},
                        )
                    mins = float(raw_time)
                else:
                    mins = 1.0
                leg_nm = (prof.tas_kt / 60.0) * mins
            r_nm = _turn_radius_nm(prof.tas_kt, prof.standard_rate_deg_s)
            pts, _ = _build_racetrack_wgs84(
                fla, flo, inbound, td, leg_nm * METERS_PER_NM, r_nm * METERS_PER_NM
            )
            return DisplayApproximation(
                leg_uid=leg_geom.leg_uid,
                path_term=pt,
                approximation_kind="TAS_BASED_HOLDING_RACETRACK",
                geometry_geojson=split_antimeridian_linestring(pts),
                assumptions={
                    "tas_kt": prof.tas_kt,
                    "standard_rate_deg_s": prof.standard_rate_deg_s,
                    "turn_radius_nm": round(r_nm, 3),
                    "leg_dist_nm": round(leg_nm, 3),
                    "leg_time_min": params.get("leg_time_min"),
                    "wind_kt": 0.0,
                },
            )

    # 5. Procedure Turn 45/180 (PI)
    if pt == "PI":
        ala, alo = params.get("anchor_lat_deg"), params.get("anchor_lon_deg")
        barb = _first_not_none(params.get("barb_course_true_deg"), leg_geom.true_course_deg)
        td = params.get("turn_dir")
        if _is_finite_num(ala) and _is_finite_num(alo) and _is_finite_num(barb) and td in ("L", "R"):
            side = 1.0 if td == "R" else -1.0
            # In ARINC 424 PI, barb diverges 45 deg from outbound toward -side so the 180 deg turn
            # in direction `td` (`side`) reverses back toward the inbound course:
            #   barb = outbound - side * 45  =>  outbound = barb + side * 45
            next_in = params.get("next_inbound_course_true_deg")
            outbound = (
                wrap_heading_deg(next_in + 180.0)
                if _is_finite_num(next_in)
                else wrap_heading_deg(barb + side * 45.0)
            )
            p1_la, p1_lo, _ = geodesic_direct(ala, alo, outbound, prof.pi_outbound_nm * METERS_PER_NM)
            p2_la, p2_lo, _ = geodesic_direct(p1_la, p1_lo, barb, prof.pi_barb_nm * METERS_PER_NM)
            r_m = _turn_radius_nm(prof.tas_kt, prof.standard_rate_deg_s) * METERS_PER_NM
            perp = wrap_heading_deg(barb + side * 90.0)
            c_la, c_lo, _ = geodesic_direct(p2_la, p2_lo, perp, r_m)
            _, az_s, _ = geodesic_inverse(c_la, c_lo, p2_la, p2_lo)
            az_e = wrap_heading_deg(az_s + 180.0)
            turn_pts, _ = geodesic_arc_points(c_la, c_lo, r_m, az_s, az_e, td, max_step_deg=5.0, start_point=(p2_la, p2_lo))
            p3_la, p3_lo = turn_pts[-1]
            # Intercept rollout ray (barb + 180 deg) onto inbound course line (extending from anchor along outbound),
            # falling back cleanly to direct rejoin if high TAS overshoots the inbound centerline.
            rollout = wrap_heading_deg(barb + 180.0)
            max_ix_m = max(prof.pi_outbound_nm + prof.pi_barb_nm, 10.0) * 2.0 * METERS_PER_NM
            ix = geodesic_ray_intersection(
                p3_la, p3_lo, rollout,
                ala, alo, outbound,
                max_dist_m=max_ix_m,
                allow_backward_ray2=False,
            )
            if ix is not None:
                ix_la, ix_lo = ix[0], ix[1]
                rejoin_pts = (
                    geodesic_interpolate(p3_la, p3_lo, ix_la, ix_lo, max_sagitta_m=5.0)[1:]
                    + geodesic_interpolate(ix_la, ix_lo, ala, alo, max_sagitta_m=5.0)[1:]
                )
            else:
                rejoin_pts = geodesic_interpolate(p3_la, p3_lo, ala, alo, max_sagitta_m=5.0)[1:]
            pts = (
                geodesic_interpolate(ala, alo, p1_la, p1_lo, max_sagitta_m=5.0)
                + geodesic_interpolate(p1_la, p1_lo, p2_la, p2_lo, max_sagitta_m=5.0)[1:]
                + turn_pts[1:]
                + rejoin_pts
            )
            return DisplayApproximation(
                leg_uid=leg_geom.leg_uid,
                path_term=pt,
                approximation_kind="PROCEDURE_TURN_45_180_BARB",
                geometry_geojson=split_antimeridian_linestring(pts),
                assumptions={
                    "pi_outbound_nm": prof.pi_outbound_nm,
                    "pi_barb_nm": prof.pi_barb_nm,
                    "tas_kt": prof.tas_kt,
                    "turn_dir": td,
                    "barb_course_true_deg": barb,
                    "outbound_course_true_deg": round(outbound, 4),
                    "rollout_intercepted": ix is not None,
                    "excursion_limit_nm": params.get("excursion_dist_nm"),
                },
            )

    return DisplayApproximation(
        leg_uid=leg_geom.leg_uid,
        path_term=pt,
        approximation_kind="UNRENDERABLE_CONDITIONAL",
        geometry_geojson=None,
        assumptions={"status": leg_geom.geom_status.value, "reason": leg_geom.status_reason},
    )
