"""WGS84 ellipsoidal procedure leg solvers for all 23 ARINC 424-18 path terminators.

Epistemic integrity guarantee:
  - Resolved legs (`IF`, `TF`, `FC`, `CF`, `RF`, `AF`, `CI`, `CD`, `CR`, `FD`,
    and anchored `DF`) emit exact WGS84 ellipsoidal geometry.
  - Distance-coded holding patterns (`HM`/`HF` with `route_dist_nm` and no
    `hold_time_min`) emit `RESOLVED_NOMINAL` racetracks with explicit nominal
    turn-radius assumptions in `assumptions_json`.
  - Conditional / aircraft-dependent / open / heading legs (`CA`, `VA`, `FA`,
    `FM`, `VM`, `VI`, `VD`, `VR`, `HA`, time-coded `HM`/`HF`, `PI`, unanchored
    `DF`/`TF`/`CF`/`RF`) NEVER emit fabricated `geometry_geojson` (`None`) and
    always record structured parameters in `parameters_json`.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from openflightnav.geo import (
    METERS_PER_NM,
    geodesic_arc_points,
    geodesic_direct,
    geodesic_distance_m,
    geodesic_interpolate,
    geodesic_inverse,
    geodesic_ray_circle_intersection,
    geodesic_ray_intersection,
    geojson_bbox,
    geometry_bbox,
    split_antimeridian_linestring,
    wrap_angle_deg,
    wrap_heading_deg,
)
from openflightnav.magnetic import IGRFModel
from openflightnav.procedures.magvar import resolve_course_true
from openflightnav.types import GeometryStatus, MagVarSource

ALL_ARINC_PATH_TERMINATORS: frozenset[str] = frozenset({
    "IF", "TF", "CF", "DF", "FA", "FC", "FD", "FM",
    "CA", "CD", "CI", "CR", "RF", "AF",
    "VA", "VD", "VI", "VM", "VR",
    "PI", "HA", "HF", "HM",
})

# Standard nominal turn radius for distance-coded holds (1.0 NM ~ 180-200 KT TAS, 3 deg/s)
DEFAULT_HOLD_TURN_RADIUS_NM: float = 1.0
MAX_SAGITTA_M: float = 1.0
# A straight CF this far off its published course is recorded in `data_anomalies`
CF_COURSE_WARN_DEG: float = 10.0


@dataclass
class SolvedLeg:
    """Result of solving a single procedure leg in a transition sequence."""

    leg_id: int
    leg_uid: str
    airport_id: str
    proc_type: str
    proc_id: str
    route_type: str
    transition_id: str
    seq_no: int
    path_term: str
    geom_status: GeometryStatus
    status_reason: str
    is_missed_approach: bool
    is_flyover: bool
    fix_role: str
    mag_var_used_deg: float | None = None
    mag_var_source: MagVarSource = MagVarSource.UNAVAILABLE
    true_course_deg: float | None = None
    start_lat_deg: float | None = None
    start_lon_deg: float | None = None
    end_lat_deg: float | None = None
    end_lon_deg: float | None = None
    arc_center_lat_deg: float | None = None
    arc_center_lon_deg: float | None = None
    arc_radius_m: float | None = None
    arc_sweep_deg: float | None = None
    length_m: float | None = None
    min_lat: float | None = None
    max_lat: float | None = None
    min_lon: float | None = None
    max_lon: float | None = None
    geometry_geojson: str | None = None
    parameters: dict[str, Any] = field(default_factory=dict)
    assumptions: dict[str, Any] = field(default_factory=dict)
    anomalies: list[tuple[str, str, str, str, float | None]] = field(default_factory=list)
    arinc_wp_desc_role: str = ""


def _finite_float(val: Any) -> float | None:
    if val is None:
        return None
    try:
        fv = float(val)
    except (TypeError, ValueError):
        return None
    return fv if math.isfinite(fv) else None


def _valid_point(lat: Any, lon: Any) -> tuple[float, float] | None:
    """Return finite WGS84 `(lat, lon)` tuple within valid bounds, else None."""
    la = _finite_float(lat)
    lo = _finite_float(lon)
    if la is None or lo is None:
        return None
    if not (-90.0 <= la <= 90.0 and -180.0 <= lo <= 180.0):
        return None
    return (la, lo)


def _dme_center(leg: dict[str, Any]) -> tuple[tuple[float, float] | None, str]:
    """Return DME antenna coordinate (preferring split DME coords when present)."""
    dpt = _valid_point(leg.get("rec_navaid_dme_lat_deg"), leg.get("rec_navaid_dme_lon_deg"))
    npt = _valid_point(leg.get("rec_navaid_lat_deg"), leg.get("rec_navaid_lon_deg"))
    if dpt is not None:
        if npt is not None and (abs(dpt[0] - npt[0]) > 1e-6 or abs(dpt[1] - npt[1]) > 1e-6):
            return dpt, "DME_SPLIT"
        return dpt, "DME_COLLOCATED"
    if npt is not None:
        return npt, "NAVAID_PRIMARY"
    return None, "NONE"


def _vor_center(leg: dict[str, Any]) -> tuple[float, float] | None:
    return _valid_point(leg.get("rec_navaid_lat_deg"), leg.get("rec_navaid_lon_deg"))


def _base_params(leg: dict[str, Any]) -> dict[str, Any]:
    """Extract authoritative source metadata preserved in `parameters_json`."""
    p: dict[str, Any] = {}
    if leg.get("fix_ident"):
        p["fix_ident"] = leg["fix_ident"]
    if (crs := _finite_float(leg.get("course_deg"))) is not None:
        p["course_raw_deg"] = crs
        p["course_is_true"] = bool(leg.get("course_is_true"))
    if leg.get("turn_dir"):
        p["turn_dir"] = leg["turn_dir"]
        p["turn_dir_valid"] = bool(leg.get("turn_dir_valid"))
    if (rdist := _finite_float(leg.get("route_dist_nm"))) is not None:
        p["route_dist_nm"] = rdist
    if (htime := _finite_float(leg.get("hold_time_min"))) is not None:
        p["hold_time_min"] = htime
    if (arad := _finite_float(leg.get("arc_radius_nm"))) is not None:
        p["published_arc_radius_nm"] = arad
    if (theta := _finite_float(leg.get("theta_deg"))) is not None:
        p["theta_deg"] = theta
    if (rho := _finite_float(leg.get("rho_nm"))) is not None:
        p["rho_nm"] = rho
    if leg.get("rec_navaid"):
        p["rec_navaid"] = leg["rec_navaid"]
        p["rec_navaid_sec"] = leg.get("rec_navaid_sec", "")
    if leg.get("alt_desc") or leg.get("alt1_ft") is not None:
        p["altitude"] = {
            "desc": leg.get("alt_desc", ""),
            "alt1_ft": leg.get("alt1_ft"),
            "alt1_ref": leg.get("alt1_ref", ""),
            "alt2_ft": leg.get("alt2_ft"),
            "alt2_ref": leg.get("alt2_ref", ""),
            "trans_alt_ft": leg.get("trans_alt_ft"),
        }
    if leg.get("speed_kt") is not None:
        p["speed"] = {
            "speed_kt": leg["speed_kt"],
            "desc": leg.get("speed_desc", ""),
        }
    if (vpa := _finite_float(leg.get("vpa_deg"))) is not None:
        p["vpa_deg"] = vpa
    if (rnp := _finite_float(leg.get("rnp_nm"))) is not None:
        p["rnp_nm"] = rnp
    if leg.get("los_flags"):
        p["los_flags"] = leg["los_flags"]
    return p


def _build_racetrack_wgs84(
    fix_lat: float,
    fix_lon: float,
    inbound_true_deg: float,
    turn_dir: str,
    leg_dist_m: float,
    turn_radius_m: float,
) -> tuple[list[tuple[float, float]], float]:
    """Construct exact WGS84 holding racetrack anchored at `(fix_lat, fix_lon)`.

    Geometry (with meridian-convergence parallel transport across Turn 1):
      1. Start at holding fix, turn 180° (`turn_dir` 'R' or 'L') around `c1` (at `inbound ± 90°`, `R`).
      2. Parallel-transport outbound azimuth across Turn 1 diameter geodesic so outbound
         and inbound legs remain symmetric even at high latitudes (> 60°N).
      3. Straight outbound WGS84 geodesic of length `leg_dist_m` along parallel-transported `outbound_az`.
      4. Turn 180° (`turn_dir`) around `c2` to reach inbound entry point.
      5. Straight inbound WGS84 geodesic back to `(fix_lat, fix_lon)` (exact 0.0 m closure).
    """
    td = turn_dir.strip().upper()
    side_sign = 1.0 if td == "R" else -1.0
    perp_az = wrap_heading_deg(inbound_true_deg + side_sign * 90.0)

    # Center 1: abeam holding fix on protected side; continue diameter across c1 to parallel-transport azimuth
    c1_lat, c1_lon, az_at_c1 = geodesic_direct(fix_lat, fix_lon, perp_az, turn_radius_m)
    _, _, az_diam_at_out = geodesic_direct(c1_lat, c1_lon, az_at_c1, turn_radius_m)
    az_c1_to_fix = wrap_heading_deg(az_at_c1 + 180.0)
    az_c1_to_out = az_at_c1
    arc1_pts, _ = geodesic_arc_points(
        c1_lat, c1_lon, turn_radius_m, az_c1_to_fix, az_c1_to_out, td,
        max_step_deg=10.0, max_sagitta_m=10.0,
        start_point=(fix_lat, fix_lon),
    )
    out_start_lat, out_start_lon = arc1_pts[-1]
    outbound_az = wrap_heading_deg(az_diam_at_out + side_sign * 90.0)

    # Outbound leg along parallel-transported outbound azimuth
    out_end_lat, out_end_lon, out_end_az = geodesic_direct(
        out_start_lat, out_start_lon, outbound_az, leg_dist_m
    )
    out_pts = geodesic_interpolate(out_start_lat, out_start_lon, out_end_lat, out_end_lon, max_sagitta_m=5.0)

    # Center 2: offset from outbound end back toward inbound course
    perp2_az = wrap_heading_deg(out_end_az + side_sign * 90.0)
    c2_lat, c2_lon, az_at_c2 = geodesic_direct(out_end_lat, out_end_lon, perp2_az, turn_radius_m)
    az_c2_to_out_end = wrap_heading_deg(az_at_c2 + 180.0)
    az_c2_to_in_start = az_at_c2
    arc2_pts, _ = geodesic_arc_points(
        c2_lat, c2_lon, turn_radius_m, az_c2_to_out_end, az_c2_to_in_start, td,
        max_step_deg=10.0, max_sagitta_m=10.0,
        start_point=(out_end_lat, out_end_lon),
    )
    in_start_lat, in_start_lon = arc2_pts[-1]

    # Inbound leg back to holding fix
    in_pts = geodesic_interpolate(in_start_lat, in_start_lon, fix_lat, fix_lon, max_sagitta_m=5.0)

    pts = arc1_pts + out_pts[1:] + arc2_pts[1:] + in_pts[1:]
    total_len = 2.0 * math.pi * turn_radius_m + 2.0 * leg_dist_m
    return pts, total_len


def _compute_intercept(
    origin: tuple[float, float],
    course_true_deg: float,
    next_leg: dict[str, Any] | None,
    next_course_true: float | None,
    next_nav_decl: float | None,
    next_dme_bias_nm: float | None = None,
) -> tuple[tuple[float, float, float] | None, str]:
    """Compute exact WGS84 forward intercept of ray `(origin, course_true_deg)` with `next_leg`.

    Supports intercepting:
      - Linear course leg (`CF`, `FA`, `FC`, `CA`, `FM`) via `geodesic_ray_intersection`.
      - DME arc leg (`AF`) via `geodesic_ray_circle_intersection`.
    """
    if next_leg is None:
        return None, "No subsequent leg to intercept"
    npt = next_leg.get("path_term", "")

    # Case A: Intercepting an AF DME arc circle
    if npt == "AF":
        dme_pt, _ = _dme_center(next_leg)
        rho = _finite_float(next_leg.get("rho_nm"))
        if dme_pt is None or rho is None or rho <= 0.0:
            return None, "Next AF leg missing DME antenna or rho radius"
        eff_rho = rho + (next_dme_bias_nm if next_dme_bias_nm else 0.0)
        if eff_rho <= 0.0:
            return None, "Next AF leg has non-positive effective DME radius"
        roots = geodesic_ray_circle_intersection(
            origin[0], origin[1], course_true_deg, dme_pt[0], dme_pt[1], eff_rho * METERS_PER_NM
        )
        if not roots:
            return None, "Intercept ray does not intersect next AF DME arc"
        n_td = (next_leg.get("turn_dir") or "").strip().upper()
        n_end = _valid_point(next_leg.get("fix_lat_deg"), next_leg.get("fix_lon_deg"))
        if n_td in ("L", "R") and n_end is not None and next_course_true is not None:
            _, az_end, _ = geodesic_inverse(dme_pt[0], dme_pt[1], n_end[0], n_end[1])
            az_start = wrap_heading_deg(next_course_true)
            total_sweep = (az_end - az_start) % 360.0 if n_td == "R" else (az_start - az_end) % 360.0
            if total_sweep == 0.0:
                total_sweep = 360.0
            tol_deg = 2.0
            for la, lo, s1 in roots:
                _, az_root, _ = geodesic_inverse(dme_pt[0], dme_pt[1], la, lo)
                r_sweep = (az_root - az_start) % 360.0 if n_td == "R" else (az_start - az_root) % 360.0
                if r_sweep <= total_sweep + tol_deg or (360.0 - r_sweep) <= tol_deg:
                    return (la, lo, s1), "AF_DME_ARC_INTERCEPT"
            return None, "Intercept ray does not intersect next AF DME arc within published arc span"
        la, lo, s1 = roots[0]
        return (la, lo, s1), "AF_DME_ARC_INTERCEPT"

    # Case B: Intercepting a course-defined leg (CF, FC, FA, FM, etc.)
    nfix_pt = _valid_point(next_leg.get("fix_lat_deg"), next_leg.get("fix_lon_deg"))
    if nfix_pt is None or next_course_true is None:
        return None, f"Next {npt} leg missing anchor fix or course"
    nfix_lat, nfix_lon = nfix_pt

    if npt == "CF":
        # CF inbound course arrives at nfix along next_course_true, so the inbound line
        # extends BACKWARD from nfix along reciprocal (next_course_true + 180)
        recip = wrap_heading_deg(next_course_true + 180.0)
        ix = geodesic_ray_intersection(
            origin[0], origin[1], course_true_deg,
            nfix_lat, nfix_lon, recip,
            max_dist_m=300_000.0,
            allow_backward_ray2=False,
        )
        if ix is None:
            return None, "No forward intercept onto next CF inbound course prior to fix"
        return (ix[0], ix[1], ix[2]), "CF_INBOUND_COURSE_INTERCEPT"

    # Outbound course from nfix (FC/FA/FM): intersection MUST lie forward of nfix (s2 >= 0)
    ix = geodesic_ray_intersection(
        origin[0], origin[1], course_true_deg,
        nfix_lat, nfix_lon, next_course_true,
        max_dist_m=300_000.0,
        allow_backward_ray2=False,
    )
    if ix is None:
        return None, f"No forward intercept onto next {npt} course"
    return (ix[0], ix[1], ix[2]), f"{npt}_COURSE_INTERCEPT"


def _build_solved_leg(
    leg: dict[str, Any],
    uid: str,
    pt: str,
    params: dict[str, Any],
    status: GeometryStatus,
    reason: str,
    *,
    start_pt: tuple[float, float] | None = None,
    end_pt: tuple[float, float] | None = None,
    pts: list[tuple[float, float]] | None = None,
    point_geom: tuple[float, float] | None = None,
    arc_center: tuple[float, float] | None = None,
    arc_radius_m: float | None = None,
    arc_sweep_deg: float | None = None,
    length_m: float | None = None,
    t_crs: float | None = None,
    mv: float | None = None,
    mvs: MagVarSource = MagVarSource.UNAVAILABLE,
    extra_params: dict[str, Any] | None = None,
    assumptions: dict[str, Any] | None = None,
    anoms: list[tuple[str, str, str, str, float | None]] | None = None,
) -> SolvedLeg:
    # On RESOLVED legs, avoid duplicating columns already stored on `procedure_legs`
    # (joined 1:1 via leg_id); on CONDITIONAL / RESOLVED_NOMINAL / non-resolved legs,
    # preserve full structured parameters so visualizers work standalone without joins.
    p_out = dict(extra_params or {}) if status == GeometryStatus.RESOLVED else {**params, **(extra_params or {})}

    # Enforce non-fabrication invariant at construction time
    geom_str: str | None = None
    min_la = max_la = min_lo = max_lo = None
    if status in (GeometryStatus.RESOLVED, GeometryStatus.RESOLVED_NOMINAL):
        if point_geom is not None:
            gj = {"type": "Point", "coordinates": [round(wrap_angle_deg(point_geom[1]), 7), round(point_geom[0], 7)]}
            geom_str = json.dumps(gj, separators=(",", ":"), allow_nan=False)
            bbox = geojson_bbox(gj)
            if bbox is not None:
                min_la, max_la, min_lo, max_lo = bbox
        elif pts:
            gj = split_antimeridian_linestring(pts)
            geom_str = json.dumps(gj, separators=(",", ":"), allow_nan=False)
            bbox = geojson_bbox(gj)
            if bbox is not None:
                min_la, max_la, min_lo, max_lo = bbox
    else:
        anchor_pts = [p for p in (start_pt, end_pt) if p is not None]
        if anchor_pts:
            min_la, max_la, min_lo, max_lo = geometry_bbox(anchor_pts)

    return SolvedLeg(
        leg_id=leg["id"],
        leg_uid=uid,
        airport_id=leg["airport_id"],
        proc_type=leg["proc_type"],
        proc_id=leg["proc_id"],
        route_type=leg["route_type"],
        transition_id=leg["transition_id"],
        seq_no=leg["seq_no"],
        path_term=pt,
        geom_status=status,
        status_reason=reason,
        is_missed_approach=bool(leg["is_missed_approach"]),
        is_flyover=bool(leg.get("is_flyover")),
        fix_role=leg.get("fix_role", ""),
        mag_var_used_deg=mv,
        mag_var_source=mvs,
        true_course_deg=round(t_crs, 4) if t_crs is not None else None,
        start_lat_deg=start_pt[0] if start_pt else None,
        start_lon_deg=start_pt[1] if start_pt else None,
        end_lat_deg=end_pt[0] if end_pt else None,
        end_lon_deg=end_pt[1] if end_pt else None,
        arc_center_lat_deg=arc_center[0] if arc_center else None,
        arc_center_lon_deg=arc_center[1] if arc_center else None,
        arc_radius_m=round(arc_radius_m, 3) if arc_radius_m is not None else None,
        arc_sweep_deg=round(arc_sweep_deg, 4) if arc_sweep_deg is not None else None,
        length_m=round(length_m, 3) if length_m is not None else None,
        min_lat=min_la,
        max_lat=max_la,
        min_lon=min_lo,
        max_lon=max_lo,
        geometry_geojson=geom_str,
        parameters=p_out,
        assumptions=assumptions or {},
        anomalies=anoms or [],
        arinc_wp_desc_role=leg.get("arinc_wp_desc_role", ""),
    )


def solve_transition_legs(
    legs: list[dict[str, Any]],
    *,
    airac_cycle: str,
    initial_anchor: tuple[float, float] | None = None,
    initial_anchor_kind: str = "NONE",
    initial_anchor_heading_deg: float | None = None,
    continuation_leg: dict[str, Any] | None = None,
    navaid_station_decl: dict[tuple[str, str, str], float] | None = None,
    paired_dme_station_decl: dict[tuple[str, str, str], float] | None = None,
    navaid_dme_bias: dict[tuple[str, str, str], float] | None = None,
    navaid_nav_class: dict[tuple[str, str, str], str] | None = None,
    localizers: dict[tuple[str, str], dict] | None = None,
    gbas_paths: dict[tuple[str, str], dict] | None = None,
    pa_airports: dict[str, dict] | None = None,
    nasr_airport_magvar: dict[str, float] | None = None,
    igrf_model: IGRFModel | None = None,
    airac_epoch_utc: datetime | None = None,
    igrf_cache: dict[str, float] | None = None,
) -> list[SolvedLeg]:
    """Solve all legs in one ordered `(airport, proc_type, proc_id, route_type, transition_id)`."""
    results: list[SolvedLeg] = []
    safe_initial_anchor = (
        _valid_point(initial_anchor[0], initial_anchor[1]) if initial_anchor is not None else None
    )

    def _dme_bias_for(leg: dict[str, Any]) -> float | None:
        raw = _finite_float(leg.get("rec_navaid_dme_bias_nm"))
        if raw is not None:
            return raw
        if navaid_dme_bias:
            nav = leg.get("rec_navaid", "")
            nreg = leg.get("rec_navaid_region", "")
            nsec = leg.get("rec_navaid_sec", "")
            if nav and (nsec, nreg, nav) in navaid_dme_bias:
                return navaid_dme_bias[(nsec, nreg, nav)]
            if nav and nsec == "DB" and ("D ", nreg, nav) in navaid_dme_bias:
                return navaid_dme_bias[("D ", nreg, nav)]
        return None

    def _course_for(
        leg: dict[str, Any],
        *,
        start_ref: tuple[float, float] | None = None,
        prev_loc: tuple[float, float] | None = None,
        diag: dict[str, Any] | None = None,
    ) -> tuple[float | None, float | None, MagVarSource]:
        pt_leg = leg.get("path_term", "")
        fix_p = _valid_point(leg.get("fix_lat_deg"), leg.get("fix_lon_deg"))
        nav_p = _valid_point(leg.get("rec_navaid_lat_deg"), leg.get("rec_navaid_lon_deg"))
        arpt_p: tuple[float, float] | None = None
        if pa_airports and leg["airport_id"] in pa_airports:
            arpt_info = pa_airports[leg["airport_id"]]
            arpt_p = _valid_point(arpt_info.get("lat_deg"), arpt_info.get("lon_deg"))

        # Reference point for distant-navaid check (MUST NOT be rec_navaid itself!)
        local_ref_pt = fix_p or start_ref or safe_initial_anchor or arpt_p
        igrf_ref_pt = local_ref_pt or nav_p
        ref_lat, ref_lon = (igrf_ref_pt[0], igrf_ref_pt[1]) if igrf_ref_pt is not None else (None, None)

        # OFN-07: On CD/FD/CR, terminating rec_navaid (D ) station decl is ONLY valid when the
        # leg course is actually radial-defined by that navaid (or an ILS-DME facility).
        allow_nav_decl = True
        preceding_loc_decl: float | None = None
        raw_crs = _finite_float(leg.get("course_deg"))
        rec_nav = leg.get("rec_navaid", "")
        rec_nav_reg = leg.get("rec_navaid_region", "")
        rec_nav_sec = leg.get("rec_navaid_sec", "")

        if pt_leg in ("CD", "FD", "CR") and rec_nav and rec_nav_sec == "D ":
            nav_cls = (navaid_nav_class or {}).get(("D ", rec_nav_reg, rec_nav), "")
            if nav_cls.startswith("I"):
                allow_nav_decl = True
            else:
                leg_start = fix_p if pt_leg == "FD" else start_ref
                nav_decl_cand = (navaid_station_decl or {}).get(("D ", rec_nav_reg, rec_nav))
                if leg_start is not None and nav_p is not None and raw_crs is not None and nav_decl_cand is not None:
                    d_nav, az_nav_to_start, _ = geodesic_inverse(nav_p[0], nav_p[1], leg_start[0], leg_start[1])
                    if d_nav < 100.0:
                        allow_nav_decl = True
                    else:
                        cand_true = wrap_heading_deg(raw_crs + nav_decl_cand)
                        radial_diff = min(
                            abs(wrap_angle_deg(az_nav_to_start - cand_true)),
                            abs(wrap_angle_deg(az_nav_to_start - wrap_heading_deg(cand_true + 180.0))),
                        )
                        allow_nav_decl = radial_diff <= 5.0
                else:
                    allow_nav_decl = False
            if not allow_nav_decl and prev_loc is not None and raw_crs is not None:
                if abs(wrap_angle_deg(raw_crs - prev_loc[0])) <= 2.0:
                    preceding_loc_decl = prev_loc[1]

        return resolve_course_true(
            raw_crs,
            bool(leg.get("course_is_true")),
            path_term=pt_leg,
            rec_navaid=rec_nav,
            rec_navaid_region=rec_nav_reg,
            rec_navaid_sec=rec_nav_sec,
            airport_id=leg["airport_id"],
            navaid_station_decl=navaid_station_decl,
            paired_dme_station_decl=paired_dme_station_decl,
            localizers=localizers,
            gbas_paths=gbas_paths,
            pa_airports=pa_airports,
            nasr_airport_magvar=nasr_airport_magvar,
            ref_lat_deg=ref_lat,
            ref_lon_deg=ref_lon,
            rec_navaid_lat_deg=nav_p[0] if (nav_p is not None and local_ref_pt is not None) else None,
            rec_navaid_lon_deg=nav_p[1] if (nav_p is not None and local_ref_pt is not None) else None,
            allow_navaid_decl=allow_nav_decl,
            preceding_loc_decl=preceding_loc_decl,
            igrf_model=igrf_model,
            airac_epoch_utc=airac_epoch_utc,
            igrf_cache=igrf_cache,
            diagnostics=diag,
        )

    def _nav_decl_for(leg: dict[str, Any]) -> float | None:
        nav = leg.get("rec_navaid", "")
        nreg = leg.get("rec_navaid_region", "")
        nsec = leg.get("rec_navaid_sec", "")
        arpt = leg["airport_id"]
        if nav and nsec == "PI":
            if localizers and (arpt, nav) in localizers:
                d = localizers[(arpt, nav)].get("station_decl_deg")
                if d is not None:
                    return d
            if navaid_station_decl and ("PI", nreg, nav) in navaid_station_decl:
                return navaid_station_decl[("PI", nreg, nav)]
        if nav and nsec == "PT":
            if gbas_paths and (arpt, nav) in gbas_paths:
                d = gbas_paths[(arpt, nav)].get("mag_var_deg")
                if d is not None:
                    return d
            if navaid_station_decl and ("PT", nreg, nav) in navaid_station_decl:
                return navaid_station_decl[("PT", nreg, nav)]
        if nav and nsec == "D " and navaid_station_decl and ("D ", nreg, nav) in navaid_station_decl:
            return navaid_station_decl[("D ", nreg, nav)]
        if nav and nsec == "DB" and paired_dme_station_decl and ("DB", nreg, nav) in paired_dme_station_decl:
            return paired_dme_station_decl[("DB", nreg, nav)]
        if pa_airports and arpt in pa_airports and pa_airports[arpt].get("mag_var_deg") is not None:
            return pa_airports[arpt]["mag_var_deg"]
        if nasr_airport_magvar and arpt in nasr_airport_magvar:
            return nasr_airport_magvar[arpt]
        if igrf_model is not None:
            ref_pt = (
                _vor_center(leg)
                or _valid_point(leg.get("fix_lat_deg"), leg.get("fix_lon_deg"))
                or safe_initial_anchor
            )
            if ref_pt is None and pa_airports and arpt in pa_airports:
                arpt_info = pa_airports[arpt]
                ref_pt = _valid_point(arpt_info.get("lat_deg"), arpt_info.get("lon_deg"))
            if ref_pt is not None:
                if airac_epoch_utc is not None:
                    y = airac_epoch_utc.year
                    doy = airac_epoch_utc.timetuple().tm_yday
                    epoch = y + (doy - 1.0) / 365.25
                else:
                    epoch = 2026.0
                ckey = f"{round(ref_pt[0], 2):.2f},{round(ref_pt[1], 2):.2f},{round(epoch, 3):.3f}"
                if igrf_cache is not None and ckey in igrf_cache:
                    return igrf_cache[ckey]
                decl = round(igrf_model.evaluate(ref_pt[0], ref_pt[1], when=epoch).declination_deg, 3)
                if igrf_cache is not None:
                    igrf_cache[ckey] = decl
                return decl
        return None

    prev_end: tuple[float, float] | None = safe_initial_anchor
    prev_deterministic: bool = safe_initial_anchor is not None
    prev_state: str = "DETERMINISTIC" if safe_initial_anchor is not None else "NONE"
    prev_pt: str = ""
    prev_origin_kind: str = initial_anchor_kind if safe_initial_anchor is not None else "NONE"
    prev_was_ci_intercept: bool = False
    prev_incoming_az: float | None = (
        _finite_float(initial_anchor_heading_deg) if safe_initial_anchor is not None else None
    )
    prev_vi_zero_wind_pt: tuple[float, float] | None = None
    prev_pi_excursion_nm: float | None = None
    prev_loc_info: tuple[float, float] | None = None

    # Pre-resolve lookahead courses for next_leg targets (CI / VI / PI)
    courses_lookahead = [_course_for(lg) for lg in legs]
    cont_course_true = _course_for(continuation_leg)[0] if continuation_leg is not None else None

    for idx, leg in enumerate(legs):
        pt = leg["path_term"]
        uid = (
            f"{airac_cycle}:{leg['airport_id']}:{leg['proc_type']}:{leg['proc_id']}:"
            f"{leg['route_type']}:{leg['transition_id']}:{leg['seq_no']}"
        )
        # Disambiguate rare duplicate seq_no in same transition cleanly
        if any(r.leg_uid == uid for r in results):
            uid = f"{uid}#{leg['id']}"

        course_diag: dict[str, Any] = {}
        true_crs, mv_used, mv_src = _course_for(
            leg,
            start_ref=prev_end if prev_deterministic else None,
            prev_loc=prev_loc_info,
            diag=course_diag,
        )
        course_anoms: list[tuple[str, str, str, str, float | None]] = []
        if course_diag.get("distant_rec_navaid_skipped"):
            dist_nm_val = float(course_diag["rec_navaid_dist_nm"])
            course_anoms.append((
                "WARNING",
                "DISTANT_REC_NAVAID_DECL_SKIPPED",
                uid,
                (
                    f"Skipped rec_navaid {leg.get('rec_navaid', '')!r} station declination "
                    f"({dist_nm_val:.1f} NM > 300 NM from leg/airport); fell back to {mv_src.value}."
                ),
                dist_nm_val,
            ))

        # Remember localizer course/declination for non-radial missed-approach CD legs (OFN-07)
        if leg.get("rec_navaid_sec") == "PI" and mv_src == MagVarSource.LOC_STATION_DECL and mv_used is not None:
            raw_c = _finite_float(leg.get("course_deg"))
            if raw_c is not None:
                prev_loc_info = (raw_c, mv_used)

        params = _base_params(leg)
        fix_pt = _valid_point(leg.get("fix_lat_deg"), leg.get("fix_lon_deg"))

        def _make(
            status: GeometryStatus,
            reason: str,
            *,
            _leg: dict[str, Any] = leg,
            _uid: str = uid,
            _pt: str = pt,
            _params: dict[str, Any] = params,
            _default_crs: float | None = true_crs,
            _default_mv: float | None = mv_used,
            _default_mvs: MagVarSource = mv_src,
            _course_anoms: list[tuple[str, str, str, str, float | None]] = course_anoms,
            start_pt: tuple[float, float] | None = None,
            end_pt: tuple[float, float] | None = None,
            pts: list[tuple[float, float]] | None = None,
            point_geom: tuple[float, float] | None = None,
            arc_center: tuple[float, float] | None = None,
            arc_radius_m: float | None = None,
            arc_sweep_deg: float | None = None,
            length_m: float | None = None,
            t_crs: float | None = None,
            mv: float | None = None,
            mvs: MagVarSource | None = None,
            extra_params: dict[str, Any] | None = None,
            assumptions: dict[str, Any] | None = None,
            anoms: list[tuple[str, str, str, str, float | None]] | None = None,
        ) -> SolvedLeg:
            merged_anoms = list(_course_anoms) + list(anoms or [])
            return _build_solved_leg(
                _leg,
                _uid,
                _pt,
                _params,
                status,
                reason,
                start_pt=start_pt,
                end_pt=end_pt,
                pts=pts,
                point_geom=point_geom,
                arc_center=arc_center,
                arc_radius_m=arc_radius_m,
                arc_sweep_deg=arc_sweep_deg,
                length_m=length_m,
                t_crs=_default_crs if t_crs is None else t_crs,
                mv=_default_mv if mv is None else mv,
                mvs=_default_mvs if mvs is None else mvs,
                extra_params=extra_params,
                assumptions=assumptions,
                anoms=merged_anoms,
            )

        # ------------------------------------------------------------------
        # 1. IF — Initial Fix
        # ------------------------------------------------------------------
        if pt == "IF":
            if fix_pt is None:
                results.append(_make(GeometryStatus.MISSING_REQUIRED_DATA, "IF leg missing resolved fix coordinates"))
                prev_end, prev_deterministic, prev_state, prev_pt = None, False, "MISSING_REQUIRED_DATA", pt
                prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "NONE", False, None
            else:
                results.append(_make(
                    GeometryStatus.RESOLVED, "Initial fix anchor point",
                    start_pt=fix_pt, end_pt=fix_pt, point_geom=fix_pt, length_m=0.0,
                ))
                prev_end, prev_deterministic, prev_state, prev_pt = fix_pt, True, "DETERMINISTIC", pt
                prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "PREV_END", False, None
            prev_vi_zero_wind_pt, prev_pi_excursion_nm = None, None
            continue

        # ------------------------------------------------------------------
        # 2. TF — Track to Fix
        # ------------------------------------------------------------------
        if pt == "TF":
            if fix_pt is None:
                results.append(_make(GeometryStatus.MISSING_REQUIRED_DATA, "TF leg missing resolved fix coordinates"))
                prev_end, prev_deterministic, prev_state, prev_pt = None, False, "MISSING_REQUIRED_DATA", pt
                prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "NONE", False, None
            elif prev_end is None or not prev_deterministic:
                if prev_state == "MISSING_REQUIRED_DATA":
                    results.append(_make(
                        GeometryStatus.MISSING_REQUIRED_DATA,
                        "TF leg depends on preceding leg with missing required source data",
                        end_pt=fix_pt,
                        extra_params={"origin_kind": "PREDECESSOR_MISSING_REQUIRED_DATA"},
                    ))
                else:
                    results.append(_make(
                        GeometryStatus.CONDITIONAL,
                        "TF leg follows conditional/unanchored leg; start position is aircraft-dependent",
                        end_pt=fix_pt,
                        extra_params={"origin_kind": "CONDITIONAL_PREDECESSOR"},
                    ))
                prev_end, prev_deterministic, prev_state, prev_pt = fix_pt, True, "DETERMINISTIC", pt
                prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "PREV_END", False, None
            else:
                dist_m, az1, az2 = geodesic_inverse(prev_end[0], prev_end[1], fix_pt[0], fix_pt[1])
                pts = geodesic_interpolate(prev_end[0], prev_end[1], fix_pt[0], fix_pt[1], max_sagitta_m=MAX_SAGITTA_M)
                results.append(_make(
                    GeometryStatus.RESOLVED,
                    "WGS84 geodesic track to fix",
                    start_pt=prev_end, end_pt=fix_pt, pts=pts, length_m=dist_m,
                    t_crs=az1 if true_crs is None else true_crs,
                    extra_params={
                        "geodesic_az1_deg": round(az1, 4),
                        "geodesic_az2_deg": round(az2, 4),
                        "origin_kind": prev_origin_kind,
                    },
                ))
                prev_end, prev_deterministic, prev_state, prev_pt = fix_pt, True, "DETERMINISTIC", pt
                prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "PREV_END", False, az2
            prev_vi_zero_wind_pt, prev_pi_excursion_nm = None, None
            continue

        # ------------------------------------------------------------------
        # 3. FC — Track from Fix for Distance
        # ------------------------------------------------------------------
        if pt == "FC":
            dist_nm = _finite_float(leg.get("route_dist_nm"))
            if fix_pt is None or true_crs is None or not dist_nm or dist_nm <= 0.0:
                results.append(_make(
                    GeometryStatus.MISSING_REQUIRED_DATA,
                    "FC leg missing fix coordinates, course, or positive route distance",
                    start_pt=fix_pt,
                ))
                prev_end, prev_deterministic, prev_state, prev_pt = None, False, "MISSING_REQUIRED_DATA", pt
                prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "NONE", False, None
            else:
                dist_m = dist_nm * METERS_PER_NM
                e_lat, e_lon, end_az = geodesic_direct(fix_pt[0], fix_pt[1], true_crs, dist_m)
                end_pt = (e_lat, e_lon)
                pts = geodesic_interpolate(fix_pt[0], fix_pt[1], end_pt[0], end_pt[1], max_sagitta_m=MAX_SAGITTA_M)
                results.append(_make(
                    GeometryStatus.RESOLVED,
                    "WGS84 direct geodesic from fix for published distance",
                    start_pt=fix_pt, end_pt=end_pt, pts=pts, length_m=dist_m,
                    extra_params={"origin_kind": "FIX"},
                ))
                prev_end, prev_deterministic, prev_state, prev_pt = end_pt, True, "DETERMINISTIC", pt
                prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "PREV_END", False, end_az
            prev_vi_zero_wind_pt, prev_pi_excursion_nm = None, None
            continue

        # ------------------------------------------------------------------
        # 4. CF — Course to Fix
        # ------------------------------------------------------------------
        if pt == "CF":
            if fix_pt is None or true_crs is None:
                results.append(_make(
                    GeometryStatus.MISSING_REQUIRED_DATA,
                    "CF leg missing resolved fix coordinates or course",
                    end_pt=fix_pt,
                ))
                if fix_pt is not None:
                    prev_end, prev_deterministic, prev_state, prev_pt = fix_pt, True, "DETERMINISTIC", pt
                    prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "PREV_END", False, None
                else:
                    prev_end, prev_deterministic, prev_state, prev_pt = None, False, "MISSING_REQUIRED_DATA", pt
                    prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "NONE", False, None
            else:
                dist_nm = _finite_float(leg.get("route_dist_nm"))
                start_pt: tuple[float, float] | None = None
                start_source = ""
                if prev_end is not None and prev_deterministic:
                    start_pt = prev_end
                    start_source = "CI_INTERCEPT" if prev_was_ci_intercept else prev_origin_kind
                elif dist_nm is not None and dist_nm > 0.0:
                    recip = wrap_heading_deg(true_crs + 180.0)
                    s_lat, s_lon, _ = geodesic_direct(fix_pt[0], fix_pt[1], recip, dist_nm * METERS_PER_NM)
                    start_pt = (s_lat, s_lon)
                    start_source = "PUBLISHED_ROUTE_DIST_BACKPROJECTION"

                if start_pt is None:
                    if prev_state == "MISSING_REQUIRED_DATA":
                        results.append(_make(
                            GeometryStatus.MISSING_REQUIRED_DATA,
                            "CF leg depends on preceding leg with missing required source data and has no published route distance",
                            end_pt=fix_pt,
                            extra_params={
                                "origin_kind": "PREDECESSOR_MISSING_REQUIRED_DATA",
                                "inbound_course_true_deg": round(true_crs, 4),
                            },
                        ))
                    else:
                        results.append(_make(
                            GeometryStatus.CONDITIONAL,
                            "CF leg has no deterministic start anchor or published route distance",
                            end_pt=fix_pt,
                            extra_params={"inbound_course_true_deg": round(true_crs, 4)},
                        ))
                    prev_incoming_az = true_crs
                else:
                    dist_m, az1, az2 = geodesic_inverse(start_pt[0], start_pt[1], fix_pt[0], fix_pt[1])
                    if dist_m < 1.0:
                        cf_status = (
                            GeometryStatus.RESOLVED_NOMINAL
                            if start_source == "PUBLISHED_ROUTE_DIST_BACKPROJECTION"
                            else GeometryStatus.RESOLVED
                        )
                        cf_assump = (
                            {
                                "start_point_source": start_source,
                                "predecessor_is_conditional": prev_state == "CONDITIONAL",
                            }
                            if cf_status == GeometryStatus.RESOLVED_NOMINAL
                            else {}
                        )
                        results.append(_make(
                            cf_status,
                            "CF leg coincident with preceding anchor",
                            start_pt=start_pt, end_pt=fix_pt, point_geom=fix_pt, length_m=0.0,
                            extra_params={"start_source": start_source},
                            assumptions=cf_assump,
                        ))
                        prev_incoming_az = true_crs
                    else:
                        pts = geodesic_interpolate(start_pt[0], start_pt[1], fix_pt[0], fix_pt[1], max_sagitta_m=MAX_SAGITTA_M)
                        crs_dev = wrap_angle_deg(az2 - true_crs)
                        anoms_cf: list[tuple[str, str, str, str, float | None]] = []
                        cf_extra: dict[str, Any] = {
                            "start_source": start_source,
                            "geodesic_az1_deg": round(az1, 4),
                            "geodesic_az2_deg": round(az2, 4),
                            "course_alignment_diff_deg": round(crs_dev, 4),
                        }
                        cf_assump = {}
                        cf_status = GeometryStatus.RESOLVED
                        cf_reason = f"WGS84 course to fix ({start_source})"

                        # OFN-05: Back-projected CF after conditional/unanchored leg -> RESOLVED_NOMINAL
                        if start_source == "PUBLISHED_ROUTE_DIST_BACKPROJECTION":
                            pred_cond = prev_state == "CONDITIONAL"
                            cf_status = GeometryStatus.RESOLVED_NOMINAL
                            cf_assump = {
                                "start_point_source": "PUBLISHED_ROUTE_DIST_BACKPROJECTION",
                                "predecessor_is_conditional": pred_cond,
                            }
                            if prev_pt:
                                cf_assump["predecessor_path_term"] = prev_pt
                            cf_reason = (
                                f"WGS84 nominal back-projected CF after conditional {prev_pt or 'predecessor'}"
                                if pred_cond
                                else "WGS84 nominal back-projected CF without deterministic start anchor"
                            )
                            if prev_pt == "VI" and prev_vi_zero_wind_pt is not None:
                                vi_gap_m = geodesic_distance_m(
                                    start_pt[0], start_pt[1],
                                    prev_vi_zero_wind_pt[0], prev_vi_zero_wind_pt[1],
                                )
                                cf_extra["vi_zero_wind_gap_m"] = round(vi_gap_m, 3)
                                if vi_gap_m > 2.0 * METERS_PER_NM:
                                    anoms_cf.append((
                                        "WARNING",
                                        "CF_BACKPROJ_EXTREME_MISMATCH",
                                        uid,
                                        (
                                            f"CF back-projection start disagrees with preceding VI zero-wind intercept "
                                            f"by {vi_gap_m / METERS_PER_NM:.2f} NM ({vi_gap_m:.1f} m)."
                                        ),
                                        round(vi_gap_m, 3),
                                    ))
                            if (
                                prev_pt == "PI"
                                and prev_pi_excursion_nm is not None
                                and dist_nm is not None
                                and dist_nm > 2.0 * prev_pi_excursion_nm
                            ):
                                anoms_cf.append((
                                    "WARNING",
                                    "CF_BACKPROJ_EXTREME_MISMATCH",
                                    uid,
                                    (
                                        f"CF back-projection distance ({dist_nm:.1f} NM) exceeds 2x preceding PI "
                                        f"excursion distance ({prev_pi_excursion_nm:.1f} NM)."
                                    ),
                                    round(dist_nm, 3),
                                ))
                        # OFN-08: Straight deterministic CF misaligned > 10 deg MUST NOT be stamped RESOLVED
                        elif abs(crs_dev) > CF_COURSE_WARN_DEG:
                            anoms_cf.append((
                                "WARNING", "CF_COURSE_MISALIGNED", uid,
                                f"Straight CF from {start_source} arrives {abs(crs_dev):.1f} deg off its published course",
                                round(crs_dev, 4),
                            ))
                            if abs(crs_dev) > 90.0:
                                cf_status = GeometryStatus.AMBIGUOUS
                                cf_reason = (
                                    f"Contradictory CF geometry: chord from {start_source} deviates "
                                    f"{abs(crs_dev):.1f} deg from published course"
                                )
                            else:
                                cf_status = GeometryStatus.RESOLVED_NOMINAL
                                cf_reason = (
                                    f"WGS84 nominal CF chord ({start_source}); deviates "
                                    f"{abs(crs_dev):.1f} deg from published course"
                                )
                                cf_assump = {
                                    "course_misaligned_deg": round(crs_dev, 4),
                                    "unmodeled_intercept_turn": True,
                                }

                        results.append(_make(
                            cf_status,
                            cf_reason,
                            start_pt=start_pt,
                            end_pt=fix_pt,
                            pts=pts if cf_status in (GeometryStatus.RESOLVED, GeometryStatus.RESOLVED_NOMINAL) else None,
                            length_m=dist_m if cf_status in (GeometryStatus.RESOLVED, GeometryStatus.RESOLVED_NOMINAL) else None,
                            extra_params=cf_extra,
                            assumptions=cf_assump,
                            anoms=anoms_cf,
                        ))
                        prev_incoming_az = az2
                prev_end, prev_deterministic, prev_state, prev_pt = fix_pt, True, "DETERMINISTIC", pt
                prev_origin_kind, prev_was_ci_intercept = "PREV_END", False
            prev_vi_zero_wind_pt, prev_pi_excursion_nm = None, None
            continue

        # ------------------------------------------------------------------
        # 5. RF — Constant Radius Arc to Fix
        # ------------------------------------------------------------------
        if pt == "RF":
            ctr_pt = _valid_point(leg.get("center_fix_lat_deg"), leg.get("center_fix_lon_deg"))
            td = leg.get("turn_dir", "").strip().upper()
            if fix_pt is None or ctr_pt is None or td not in ("L", "R"):
                results.append(_make(
                    GeometryStatus.MISSING_REQUIRED_DATA,
                    "RF leg missing fix, arc center fix, or turn direction",
                    end_pt=fix_pt,
                ))
                if fix_pt is not None:
                    prev_end, prev_deterministic, prev_state, prev_pt = fix_pt, True, "DETERMINISTIC", pt
                    prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "PREV_END", False, None
                else:
                    prev_end, prev_deterministic, prev_state, prev_pt = None, False, "MISSING_REQUIRED_DATA", pt
                    prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "NONE", False, None
            elif prev_end is None or not prev_deterministic:
                if prev_state == "MISSING_REQUIRED_DATA":
                    results.append(_make(
                        GeometryStatus.MISSING_REQUIRED_DATA,
                        "RF leg depends on preceding leg with missing required source data",
                        end_pt=fix_pt, arc_center=ctr_pt,
                        extra_params={"origin_kind": "PREDECESSOR_MISSING_REQUIRED_DATA"},
                    ))
                else:
                    results.append(_make(
                        GeometryStatus.CONDITIONAL,
                        "RF leg missing deterministic preceding start anchor",
                        end_pt=fix_pt, arc_center=ctr_pt,
                    ))
                prev_end, prev_deterministic, prev_state, prev_pt = fix_pt, True, "DETERMINISTIC", pt
                prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "PREV_END", False, None
            else:
                clat, clon = ctr_pt
                r_start, az_start, _ = geodesic_inverse(clat, clon, prev_end[0], prev_end[1])
                r_end, az_end, az_end_arrival = geodesic_inverse(clat, clon, fix_pt[0], fix_pt[1])
                r_diff = abs(r_start - r_end)
                r_mean = 0.5 * (r_start + r_end)
                arc_rad_nm = _finite_float(leg.get("arc_radius_nm"))
                pub_r_m = arc_rad_nm * METERS_PER_NM if (arc_rad_nm is not None and arc_rad_nm > 0.0) else None
                anoms_rf: list[tuple[str, str, str, str, float | None]] = []
                if r_start < 10.0 or r_end < 10.0 or r_diff > 500.0:
                    anoms_rf.append((
                        "WARNING", "RF_RADIUS_ASYMMETRY", uid,
                        f"RF start/end geodesic radii differ by {r_diff:.2f} m (r_start={r_start:.2f} m, r_end={r_end:.2f} m).",
                        round(r_diff, 3),
                    ))
                    results.append(_make(
                        GeometryStatus.AMBIGUOUS,
                        f"RF start/end radius asymmetry exceeds 500 m ({r_diff:.2f} m)",
                        start_pt=prev_end, end_pt=fix_pt, arc_center=(clat, clon),
                        arc_radius_m=r_mean,
                        extra_params={"r_start_m": round(r_start, 3), "r_end_m": round(r_end, 3), "r_diff_m": round(r_diff, 3)},
                        anoms=anoms_rf,
                    ))
                    prev_incoming_az = None
                else:
                    if r_diff > 5.0:
                        anoms_rf.append((
                            "INFO", "RF_RADIUS_ASYMMETRY", uid,
                            f"FAA CIFP RF start/end geodesic radius difference is {r_diff:.2f} m.",
                            round(r_diff, 3),
                        ))
                    pts, sweep_deg = geodesic_arc_points(
                        clat, clon, r_start, az_start, az_end, td,
                        max_step_deg=2.0, max_sagitta_m=MAX_SAGITTA_M,
                        start_point=prev_end, end_point=fix_pt, end_radius_m=r_end,
                        full_circle_on_zero=True,
                    )
                    arc_len = r_mean * math.radians(abs(sweep_deg))
                    extra_rf: dict[str, Any] = {
                        "r_start_m": round(r_start, 3),
                        "r_end_m": round(r_end, 3),
                        "r_diff_m": round(r_diff, 3),
                    }
                    if pub_r_m is not None:
                        extra_rf["published_radius_m"] = round(pub_r_m, 3)
                        extra_rf["published_radius_diff_m"] = round(abs(r_mean - pub_r_m), 3)
                    results.append(_make(
                        GeometryStatus.RESOLVED,
                        "WGS84 constant-radius RF arc to fix",
                        start_pt=prev_end, end_pt=fix_pt, pts=pts,
                        arc_center=(clat, clon), arc_radius_m=r_mean,
                        arc_sweep_deg=sweep_deg, length_m=arc_len,
                        extra_params=extra_rf, anoms=anoms_rf,
                    ))
                    prev_incoming_az = wrap_heading_deg(az_end_arrival + (90.0 if td == "R" else -90.0))
                prev_end, prev_deterministic, prev_state, prev_pt = fix_pt, True, "DETERMINISTIC", pt
                prev_origin_kind, prev_was_ci_intercept = "PREV_END", False
            prev_vi_zero_wind_pt, prev_pi_excursion_nm = None, None
            continue

        # ------------------------------------------------------------------
        # 6. AF — DME Arc to Fix
        # ------------------------------------------------------------------
        if pt == "AF":
            dme_pt, dme_kind = _dme_center(leg)
            rho_nm = _finite_float(leg.get("rho_nm"))
            dme_bias_nm = _dme_bias_for(leg)
            td = leg.get("turn_dir", "").strip().upper()
            eff_rho_nm = (rho_nm + (dme_bias_nm or 0.0)) if rho_nm is not None else None
            if fix_pt is None or dme_pt is None or not eff_rho_nm or eff_rho_nm <= 0.0 or td not in ("L", "R"):
                results.append(_make(
                    GeometryStatus.MISSING_REQUIRED_DATA,
                    "AF leg missing fix, DME navaid, rho radius, or turn direction",
                    end_pt=fix_pt,
                ))
                if fix_pt is not None:
                    prev_end, prev_deterministic, prev_state, prev_pt = fix_pt, True, "DETERMINISTIC", pt
                    prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "PREV_END", False, None
                else:
                    prev_end, prev_deterministic, prev_state, prev_pt = None, False, "MISSING_REQUIRED_DATA", pt
                    prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "NONE", False, None
            else:
                pub_r_m = eff_rho_nm * METERS_PER_NM
                r_end, az_end, az_end_arrival = geodesic_inverse(dme_pt[0], dme_pt[1], fix_pt[0], fix_pt[1])

                start_pt = None
                r_start = pub_r_m
                az_start = None
                start_src = ""
                boundary_from_vor = False
                if prev_end is not None and prev_deterministic:
                    r_p, az_p, _ = geodesic_inverse(dme_pt[0], dme_pt[1], prev_end[0], prev_end[1])
                    if abs(r_p - pub_r_m) <= max(1000.0, 0.1 * pub_r_m):
                        start_pt = prev_end
                        r_start = r_p
                        az_start = az_p
                        start_src = prev_origin_kind
                if az_start is None and true_crs is not None:
                    # Boundary radial (ARINC 424 col 71-74 on AF = boundary radial from navaid).
                    # OFN-10: On split VOR/DME, project the VOR radial from _vor_center onto the DME circle!
                    vor_pt = _vor_center(leg)
                    if dme_kind == "DME_SPLIT" and vor_pt is not None:
                        vor_roots = geodesic_ray_circle_intersection(
                            vor_pt[0], vor_pt[1], true_crs, dme_pt[0], dme_pt[1], pub_r_m
                        )
                        if vor_roots:
                            s_la, s_lo, _ = vor_roots[0]
                            start_pt = (s_la, s_lo)
                            _, az_start, _ = geodesic_inverse(dme_pt[0], dme_pt[1], s_la, s_lo)
                            r_start = pub_r_m
                            start_src = "BOUNDARY_RADIAL"
                            boundary_from_vor = True
                    if az_start is None:
                        az_start = true_crs
                        s_la, s_lo, _ = geodesic_direct(dme_pt[0], dme_pt[1], az_start, pub_r_m)
                        start_pt = (s_la, s_lo)
                        r_start = pub_r_m
                        start_src = "BOUNDARY_RADIAL"

                if az_start is None or start_pt is None:
                    reason_af = (
                        "AF leg depends on preceding leg with missing required source data and has no boundary radial"
                        if prev_state == "MISSING_REQUIRED_DATA"
                        else "AF leg missing start anchor and boundary radial"
                    )
                    extra_af_miss = (
                        {"origin_kind": "PREDECESSOR_MISSING_REQUIRED_DATA"}
                        if prev_state == "MISSING_REQUIRED_DATA"
                        else {}
                    )
                    results.append(_make(
                        GeometryStatus.MISSING_REQUIRED_DATA,
                        reason_af,
                        end_pt=fix_pt, arc_center=dme_pt, arc_radius_m=pub_r_m,
                        extra_params=extra_af_miss,
                    ))
                    prev_incoming_az = None
                elif abs(r_end - pub_r_m) > max(1000.0, 0.1 * pub_r_m):
                    # OFN-18: Guard > 1 km last-vertex radial jump on AF
                    r_end_diff = abs(r_end - pub_r_m)
                    anoms_af = [(
                        "WARNING",
                        "AF_END_RADIUS_MISMATCH",
                        uid,
                        (
                            f"AF terminating fix radius ({r_end:.1f} m) differs from effective DME radius "
                            f"({pub_r_m:.1f} m) by {r_end_diff:.1f} m (> 1 km / 10%)."
                        ),
                        round(r_end_diff, 3),
                    )]
                    results.append(_make(
                        GeometryStatus.AMBIGUOUS,
                        f"AF terminating fix deviates {r_end_diff:.1f} m from DME arc radius",
                        start_pt=start_pt, end_pt=fix_pt, arc_center=dme_pt, arc_radius_m=pub_r_m,
                        extra_params={
                            "arc_center_antenna": dme_kind,
                            "start_source": start_src,
                            "r_start_m": round(r_start, 3),
                            "r_end_m": round(r_end, 3),
                            "published_rho_m": round(pub_r_m, 3),
                        },
                        anoms=anoms_af,
                    ))
                    prev_incoming_az = None
                else:
                    r_use_end = r_end
                    pts, sweep_deg = geodesic_arc_points(
                        dme_pt[0], dme_pt[1], r_start, az_start, az_end, td,
                        max_step_deg=2.0, max_sagitta_m=MAX_SAGITTA_M,
                        start_point=start_pt, end_point=fix_pt, end_radius_m=r_use_end,
                    )
                    r_mean = 0.5 * (r_start + r_use_end)
                    arc_len = r_mean * math.radians(abs(sweep_deg))
                    af_extra: dict[str, Any] = {
                        "arc_center_antenna": dme_kind,
                        "start_source": start_src,
                        "r_start_m": round(r_start, 3),
                        "r_end_m": round(r_end, 3),
                        "published_rho_m": round(pub_r_m, 3),
                    }
                    if boundary_from_vor:
                        af_extra["boundary_radial_from_vor"] = True
                    if dme_bias_nm is not None and dme_bias_nm != 0.0:
                        af_extra["dme_bias_nm"] = dme_bias_nm
                        af_extra["effective_dme_nm"] = round(eff_rho_nm, 4)

                    # OFN-10: Post-conditional BOUNDARY_RADIAL AF -> RESOLVED_NOMINAL
                    if start_src == "BOUNDARY_RADIAL" and prev_state == "CONDITIONAL":
                        af_status = GeometryStatus.RESOLVED_NOMINAL
                        af_reason = f"WGS84 nominal DME arc from boundary radial after conditional {prev_pt or 'predecessor'}"
                        af_assump: dict[str, Any] = {
                            "start_point_source": "BOUNDARY_RADIAL",
                            "predecessor_is_conditional": True,
                            "predecessor_path_term": prev_pt,
                            "slant_range_approximated_as_ground_range": True,
                        }
                    else:
                        af_status = GeometryStatus.RESOLVED
                        af_reason = f"WGS84 DME arc to fix ({start_src})"
                        af_assump = {}

                    results.append(_make(
                        af_status,
                        af_reason,
                        start_pt=start_pt, end_pt=fix_pt, pts=pts,
                        arc_center=dme_pt, arc_radius_m=r_mean,
                        arc_sweep_deg=sweep_deg, length_m=arc_len,
                        extra_params=af_extra,
                        assumptions=af_assump,
                    ))
                    prev_incoming_az = wrap_heading_deg(az_end_arrival + (90.0 if td == "R" else -90.0))
                prev_end, prev_deterministic, prev_state, prev_pt = fix_pt, True, "DETERMINISTIC", pt
                prev_origin_kind, prev_was_ci_intercept = "PREV_END", False
            prev_vi_zero_wind_pt, prev_pi_excursion_nm = None, None
            continue

        # ------------------------------------------------------------------
        # 7. DF — Direct to Fix (OFN-08 turn-constrained epistemic tightening)
        # ------------------------------------------------------------------
        if pt == "DF":
            if fix_pt is None:
                results.append(_make(GeometryStatus.MISSING_REQUIRED_DATA, "DF leg missing resolved fix coordinates"))
                prev_end, prev_deterministic, prev_state, prev_pt = None, False, "MISSING_REQUIRED_DATA", pt
                prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "NONE", False, None
            elif prev_end is None or not prev_deterministic:
                if prev_state == "MISSING_REQUIRED_DATA":
                    results.append(_make(
                        GeometryStatus.MISSING_REQUIRED_DATA,
                        "DF leg depends on preceding leg with missing required source data",
                        end_pt=fix_pt,
                        extra_params={
                            "origin_kind": "PREDECESSOR_MISSING_REQUIRED_DATA",
                            "termination_kind": "DIRECT_TO_FIX",
                        },
                    ))
                else:
                    results.append(_make(
                        GeometryStatus.CONDITIONAL,
                        "DF leg follows conditional/unanchored leg; direct trajectory start depends on aircraft state",
                        end_pt=fix_pt,
                        extra_params={"origin_kind": "CONDITIONAL_PREDECESSOR", "termination_kind": "DIRECT_TO_FIX"},
                    ))
                prev_end, prev_deterministic, prev_state, prev_pt = fix_pt, True, "DETERMINISTIC", pt
                prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "PREV_END", False, None
            else:
                dist_m, az1, az2 = geodesic_inverse(prev_end[0], prev_end[1], fix_pt[0], fix_pt[1])
                td = leg.get("turn_dir", "").strip().upper()
                signed_turn: float | None = (
                    wrap_angle_deg(az1 - prev_incoming_az) if prev_incoming_az is not None else None
                )
                opposite_turn = False
                if signed_turn is not None and td in ("L", "R"):
                    if (td == "R" and signed_turn < -1.0) or (td == "L" and signed_turn > 1.0):
                        opposite_turn = True
                effective_turn: float | None = (
                    (360.0 - abs(signed_turn) if opposite_turn else abs(signed_turn))
                    if signed_turn is not None
                    else None
                )
                large_turn = signed_turn is not None and abs(signed_turn) > 45.0
                unoriented_forced_turn = prev_incoming_az is None and td in ("L", "R")

                df_meta: dict[str, Any] = {
                    "origin_kind": prev_origin_kind,
                    "origin_lat_deg": prev_end[0],
                    "origin_lon_deg": prev_end[1],
                    "direct_bearing_true_deg": round(az1, 4),
                    "direct_dist_m": round(dist_m, 3),
                    "geodesic_az1_deg": round(az1, 4),
                    "termination_kind": "DIRECT_TO_FIX",
                }
                if prev_incoming_az is not None and signed_turn is not None and effective_turn is not None:
                    df_meta["incoming_course_true_deg"] = round(prev_incoming_az, 4)
                    df_meta["turn_angle_deg"] = round(signed_turn, 4)
                    df_meta["effective_turn_deg"] = round(effective_turn, 4)
                    df_meta["turn_dir_opposes_shortest"] = opposite_turn

                if large_turn or opposite_turn or unoriented_forced_turn:
                    if opposite_turn:
                        df_reason = (
                            f"DF leg specifies opposite-direction turn_dir={td!r} requiring ~{effective_turn:.1f} deg turn; "
                            "ground track depends on aircraft turn dynamics"
                        )
                    elif large_turn:
                        df_reason = (
                            f"DF leg requires {abs(signed_turn or 0.0):.1f} deg (>45 deg) turn from incoming course; "
                            "ground track depends on aircraft speed and bank angle"
                        )
                    else:
                        df_reason = (
                            f"DF leg specifies turn_dir={td!r} without a known incoming course; "
                            "turn trajectory depends on aircraft heading and dynamics"
                        )
                    results.append(_make(
                        GeometryStatus.CONDITIONAL,
                        df_reason,
                        start_pt=prev_end, end_pt=fix_pt,
                        t_crs=az1,
                        extra_params=df_meta,
                    ))
                else:
                    pts = geodesic_interpolate(prev_end[0], prev_end[1], fix_pt[0], fix_pt[1], max_sagitta_m=MAX_SAGITTA_M)
                    df_assump: dict[str, Any] = {"initial_turn_dynamics_modeled": False}
                    if signed_turn is not None:
                        df_assump["turn_angle_deg"] = round(signed_turn, 4)
                    results.append(_make(
                        GeometryStatus.RESOLVED_NOMINAL,
                        "WGS84 nominal direct geodesic from fixed anchor to fix (aligned turn <= 45 deg)",
                        start_pt=prev_end, end_pt=fix_pt, pts=pts, length_m=dist_m,
                        t_crs=az1,
                        extra_params=df_meta,
                        assumptions=df_assump,
                    ))
                prev_end, prev_deterministic, prev_state, prev_pt = fix_pt, True, "DETERMINISTIC", pt
                prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = (
                    "PREV_END",
                    False,
                    None if (large_turn or opposite_turn or unoriented_forced_turn) else az2,
                )
            prev_vi_zero_wind_pt, prev_pi_excursion_nm = None, None
            continue

        # ------------------------------------------------------------------
        # 8. CI — Course to Intercept (OFN-06 cross-transition lookahead)
        # ------------------------------------------------------------------
        if pt == "CI":
            is_cross_trans = idx + 1 >= len(legs) and continuation_leg is not None
            next_leg = legs[idx + 1] if idx + 1 < len(legs) else continuation_leg
            next_crs = courses_lookahead[idx + 1][0] if idx + 1 < len(legs) else cont_course_true
            next_decl = _nav_decl_for(next_leg) if next_leg else None
            next_bias = _dme_bias_for(next_leg) if next_leg else None
            if true_crs is None:
                results.append(_make(GeometryStatus.MISSING_REQUIRED_DATA, "CI leg missing course"))
                prev_end, prev_deterministic, prev_state, prev_pt = None, False, "MISSING_REQUIRED_DATA", pt
                prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "NONE", False, None
            elif prev_end is None or not prev_deterministic:
                st_ci = (
                    GeometryStatus.MISSING_REQUIRED_DATA
                    if prev_state == "MISSING_REQUIRED_DATA"
                    else GeometryStatus.CONDITIONAL
                )
                if st_ci == GeometryStatus.MISSING_REQUIRED_DATA:
                    results.append(_make(
                        st_ci,
                        "CI leg depends on preceding leg with missing required source data",
                        extra_params={"termination_kind": "INTERCEPT", "origin_kind": "PREDECESSOR_MISSING_REQUIRED_DATA"},
                    ))
                else:
                    results.append(_make(
                        st_ci,
                        "CI leg follows conditional/unanchored leg; intercept start is aircraft-dependent",
                        extra_params={"termination_kind": "INTERCEPT", "origin_kind": "CONDITIONAL_PREDECESSOR"},
                    ))
                prev_end, prev_deterministic, prev_state, prev_pt = None, False, st_ci.value, pt
                prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "NONE", False, None
            else:
                ix_res, ix_note = _compute_intercept(
                    prev_end, true_crs, next_leg, next_crs, next_decl, next_dme_bias_nm=next_bias
                )
                if ix_res is None:
                    results.append(_make(
                        GeometryStatus.AMBIGUOUS,
                        f"CI intercept underdetermined or no forward crossing: {ix_note}",
                        start_pt=prev_end,
                        extra_params={"termination_kind": "INTERCEPT", "origin_kind": prev_origin_kind},
                    ))
                    prev_end, prev_deterministic, prev_state, prev_pt = None, False, "AMBIGUOUS", pt
                    prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "NONE", False, None
                else:
                    end_pt = (ix_res[0], ix_res[1])
                    _, _, az2 = geodesic_inverse(prev_end[0], prev_end[1], end_pt[0], end_pt[1])
                    pts = geodesic_interpolate(prev_end[0], prev_end[1], end_pt[0], end_pt[1], max_sagitta_m=MAX_SAGITTA_M)
                    ci_extra: dict[str, Any] = {"origin_kind": prev_origin_kind, "intercept_kind": ix_note}
                    if is_cross_trans:
                        ci_extra["cross_transition_lookahead"] = True
                    results.append(_make(
                        GeometryStatus.RESOLVED,
                        f"WGS84 geodesic course to intercept ({ix_note})",
                        start_pt=prev_end, end_pt=end_pt, pts=pts, length_m=ix_res[2],
                        extra_params=ci_extra,
                    ))
                    prev_end, prev_deterministic, prev_state, prev_pt = end_pt, True, "DETERMINISTIC", pt
                    prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "CI_INTERCEPT", True, az2
            prev_vi_zero_wind_pt, prev_pi_excursion_nm = None, None
            continue

        # ------------------------------------------------------------------
        # 9. CD / FD — Course (or Fix) to DME Distance
        # ------------------------------------------------------------------
        if pt in ("CD", "FD"):
            dme_pt, dme_kind = _dme_center(leg)
            dist_nm = _finite_float(leg.get("route_dist_nm"))
            dme_bias_nm = _dme_bias_for(leg)
            eff_dist_nm = (dist_nm + (dme_bias_nm or 0.0)) if dist_nm is not None else None
            start_pt = fix_pt if pt == "FD" else (prev_end if prev_deterministic else None)
            if dme_pt is None or true_crs is None or not eff_dist_nm or eff_dist_nm <= 0.0 or (pt == "FD" and fix_pt is None):
                results.append(_make(
                    GeometryStatus.MISSING_REQUIRED_DATA,
                    f"{pt} leg missing start fix, DME navaid, course, or DME distance",
                    start_pt=start_pt,
                ))
                prev_end, prev_deterministic, prev_state, prev_pt = None, False, "MISSING_REQUIRED_DATA", pt
                prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "NONE", False, None
            elif start_pt is None:
                st_cd = (
                    GeometryStatus.MISSING_REQUIRED_DATA
                    if prev_state == "MISSING_REQUIRED_DATA"
                    else GeometryStatus.CONDITIONAL
                )
                results.append(_make(
                    st_cd,
                    (
                        "CD leg depends on preceding leg with missing required source data"
                        if st_cd == GeometryStatus.MISSING_REQUIRED_DATA
                        else "CD leg follows conditional/unanchored leg; DME crossing depends on aircraft start position"
                    ),
                    extra_params={
                        "termination_kind": "DME_DISTANCE",
                        "dme_lat_deg": dme_pt[0], "dme_lon_deg": dme_pt[1],
                        "dme_antenna": dme_kind, "dme_dist_nm": dist_nm,
                    },
                ))
                prev_end, prev_deterministic, prev_state, prev_pt = None, False, st_cd.value, pt
                prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "NONE", False, None
            else:
                r_m = eff_dist_nm * METERS_PER_NM
                roots = geodesic_ray_circle_intersection(start_pt[0], start_pt[1], true_crs, dme_pt[0], dme_pt[1], r_m)
                valid_roots = [rt for rt in roots if rt[2] >= 10.0]
                if not valid_roots:
                    results.append(_make(
                        GeometryStatus.AMBIGUOUS,
                        f"{pt} ray does not intersect {dist_nm} NM DME circle ahead of start",
                        start_pt=start_pt,
                        extra_params={"dme_lat_deg": dme_pt[0], "dme_lon_deg": dme_pt[1], "dme_dist_nm": dist_nm},
                    ))
                    prev_end, prev_deterministic, prev_state, prev_pt = None, False, "AMBIGUOUS", pt
                    prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "NONE", False, None
                else:
                    if len(valid_roots) == 2 and valid_roots[0][2] < 100.0:
                        la, lo, s_m = valid_roots[1]
                    else:
                        la, lo, s_m = valid_roots[0]
                    step_la, step_lo, _ = geodesic_direct(start_pt[0], start_pt[1], true_crs, s_m + 1.0)
                    crossing_sense = (
                        "OUTBOUND_EXIT"
                        if geodesic_distance_m(step_la, step_lo, dme_pt[0], dme_pt[1]) >= r_m
                        else "INBOUND_ENTRY"
                    )
                    end_pt = (la, lo)
                    _, _, az2 = geodesic_inverse(start_pt[0], start_pt[1], end_pt[0], end_pt[1])
                    pts = geodesic_interpolate(start_pt[0], start_pt[1], end_pt[0], end_pt[1], max_sagitta_m=MAX_SAGITTA_M)
                    cd_extra: dict[str, Any] = {
                        "dme_antenna": dme_kind,
                        "dme_lat_deg": dme_pt[0], "dme_lon_deg": dme_pt[1],
                        "dme_dist_nm": dist_nm,
                        "root_count": len(valid_roots),
                        "crossing_sense": crossing_sense,
                    }
                    if dme_bias_nm is not None and dme_bias_nm != 0.0:
                        cd_extra["dme_bias_nm"] = dme_bias_nm
                        cd_extra["effective_dme_nm"] = round(eff_dist_nm, 4)
                    results.append(_make(
                        GeometryStatus.RESOLVED,
                        f"WGS84 geodesic {pt} to {dist_nm} NM DME",
                        start_pt=start_pt, end_pt=end_pt, pts=pts, length_m=s_m,
                        extra_params=cd_extra,
                    ))
                    prev_end, prev_deterministic, prev_state, prev_pt = end_pt, True, "DETERMINISTIC", pt
                    prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "PREV_END", False, az2
            prev_vi_zero_wind_pt, prev_pi_excursion_nm = None, None
            continue

        # ------------------------------------------------------------------
        # 10. CR — Course to Radial Termination
        # ------------------------------------------------------------------
        if pt == "CR":
            vor_pt = _vor_center(leg)
            theta = _finite_float(leg.get("theta_deg"))
            nav_decl = _nav_decl_for(leg)
            if vor_pt is None or true_crs is None or theta is None or nav_decl is None:
                results.append(_make(
                    GeometryStatus.MISSING_REQUIRED_DATA,
                    "CR leg missing VOR navaid, course, radial theta, or station declination",
                    start_pt=prev_end if prev_deterministic else None,
                ))
                prev_end, prev_deterministic, prev_state, prev_pt = None, False, "MISSING_REQUIRED_DATA", pt
                prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "NONE", False, None
            elif prev_end is None or not prev_deterministic:
                st_cr = (
                    GeometryStatus.MISSING_REQUIRED_DATA
                    if prev_state == "MISSING_REQUIRED_DATA"
                    else GeometryStatus.CONDITIONAL
                )
                results.append(_make(
                    st_cr,
                    (
                        "CR leg depends on preceding leg with missing required source data"
                        if st_cr == GeometryStatus.MISSING_REQUIRED_DATA
                        else "CR leg follows conditional/unanchored leg; radial crossing depends on start position"
                    ),
                    extra_params={
                        "termination_kind": "RADIAL",
                        "vor_lat_deg": vor_pt[0], "vor_lon_deg": vor_pt[1],
                        "radial_true_deg": round(wrap_heading_deg(theta + nav_decl), 4),
                    },
                ))
                prev_end, prev_deterministic, prev_state, prev_pt = None, False, st_cr.value, pt
                prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "NONE", False, None
            else:
                rad_true = wrap_heading_deg(theta + nav_decl)
                ix = geodesic_ray_intersection(
                    prev_end[0], prev_end[1], true_crs,
                    vor_pt[0], vor_pt[1], rad_true,
                    max_dist_m=300_000.0, allow_backward_ray2=False,
                )
                if ix is None:
                    results.append(_make(
                        GeometryStatus.AMBIGUOUS,
                        "CR course ray does not intersect VOR radial ahead of start",
                        start_pt=prev_end,
                        extra_params={"radial_true_deg": round(rad_true, 4)},
                    ))
                    prev_end, prev_deterministic, prev_state, prev_pt = None, False, "AMBIGUOUS", pt
                    prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "NONE", False, None
                else:
                    end_pt = (ix[0], ix[1])
                    _, _, az2 = geodesic_inverse(prev_end[0], prev_end[1], end_pt[0], end_pt[1])
                    pts = geodesic_interpolate(prev_end[0], prev_end[1], end_pt[0], end_pt[1], max_sagitta_m=MAX_SAGITTA_M)
                    results.append(_make(
                        GeometryStatus.RESOLVED,
                        "WGS84 geodesic course to VOR radial termination",
                        start_pt=prev_end, end_pt=end_pt, pts=pts, length_m=ix[2],
                        extra_params={"radial_true_deg": round(rad_true, 4), "radial_dist_m": round(ix[3], 3)},
                    ))
                    prev_end, prev_deterministic, prev_state, prev_pt = end_pt, True, "DETERMINISTIC", pt
                    prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "PREV_END", False, az2
            prev_vi_zero_wind_pt, prev_pi_excursion_nm = None, None
            continue

        # ------------------------------------------------------------------
        # 11. HM / HF / HA — Holding Patterns
        # ------------------------------------------------------------------
        if pt in ("HM", "HF", "HA"):
            td = leg.get("turn_dir", "").strip().upper()
            if fix_pt is None or true_crs is None or td not in ("L", "R"):
                results.append(_make(
                    GeometryStatus.MISSING_REQUIRED_DATA,
                    f"{pt} holding leg missing fix, inbound course, or turn direction",
                    start_pt=fix_pt, end_pt=fix_pt,
                ))
                if fix_pt is not None:
                    prev_end, prev_deterministic, prev_state, prev_pt = fix_pt, True, "DETERMINISTIC", pt
                    prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "PREV_END", False, None
                else:
                    prev_end, prev_deterministic, prev_state, prev_pt = None, False, "MISSING_REQUIRED_DATA", pt
                    prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "NONE", False, None
            else:
                dist_nm = _finite_float(leg.get("route_dist_nm"))
                hold_min = _finite_float(leg.get("hold_time_min"))
                hold_params = {
                    "pattern_kind": "HOLDING_PATTERN",
                    "termination_kind": {"HM": "MANUAL", "HF": "SINGLE_CIRCUIT_FIX", "HA": "ALTITUDE"}[pt],
                    "hold_fix_lat_deg": fix_pt[0],
                    "hold_fix_lon_deg": fix_pt[1],
                    "inbound_course_true_deg": round(true_crs, 4),
                    "outbound_course_true_deg": round(wrap_heading_deg(true_crs + 180.0), 4),
                    "turn_dir": td,
                    "leg_dist_nm": dist_nm,
                    "leg_time_min": hold_min,
                }
                if pt in ("HM", "HF") and dist_nm is not None and dist_nm > 0.0 and hold_min is None:
                    r_turn_m = DEFAULT_HOLD_TURN_RADIUS_NM * METERS_PER_NM
                    pts, loop_len = _build_racetrack_wgs84(
                        fix_pt[0], fix_pt[1], true_crs, td, dist_nm * METERS_PER_NM, r_turn_m
                    )
                    results.append(_make(
                        GeometryStatus.RESOLVED_NOMINAL,
                        f"WGS84 distance-coded {pt} racetrack ({dist_nm} NM leg, nominal 1.0 NM turn radius)",
                        start_pt=fix_pt, end_pt=fix_pt, pts=pts, length_m=loop_len,
                        extra_params=hold_params,
                        assumptions={
                            "nominal_turn_radius_nm": DEFAULT_HOLD_TURN_RADIUS_NM,
                            "wind_kt": 0.0,
                            "note": "Exact published leg distance; turn radius depends on aircraft TAS and bank angle.",
                        },
                    ))
                else:
                    if pt == "HA":
                        reason = "HA hold-to-altitude circuit count and leg extent depend on climb gradient, TAS, and wind"
                    elif hold_min is not None:
                        reason = f"Time-coded {pt} hold ({hold_min} min) lateral footprint depends on aircraft TAS and wind"
                    else:
                        reason = f"{pt} hold has unspecified distance/time; lateral footprint depends on aircraft TAS and wind"
                    results.append(_make(
                        GeometryStatus.CONDITIONAL,
                        reason,
                        start_pt=fix_pt, end_pt=fix_pt,
                        extra_params=hold_params,
                    ))
                prev_end, prev_deterministic, prev_state, prev_pt = fix_pt, True, "DETERMINISTIC", pt
                prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "HOLD_FIX", False, true_crs
            prev_vi_zero_wind_pt, prev_pi_excursion_nm = None, None
            continue

        # ------------------------------------------------------------------
        # 12. PI — Procedure Turn (45°/180° Course Reversal, OFN-06 lookahead)
        # ------------------------------------------------------------------
        if pt == "PI":
            td = leg.get("turn_dir", "").strip().upper()
            excursion_nm = _finite_float(leg.get("route_dist_nm")) or 10.0
            if fix_pt is None or true_crs is None or td not in ("L", "R"):
                results.append(_make(
                    GeometryStatus.MISSING_REQUIRED_DATA,
                    "PI procedure turn missing fix, barb course, or turn direction",
                    start_pt=fix_pt,
                ))
                prev_state = "MISSING_REQUIRED_DATA"
            else:
                is_cross_trans = idx + 1 >= len(legs) and continuation_leg is not None
                next_crs = courses_lookahead[idx + 1][0] if idx + 1 < len(legs) else cont_course_true
                # In ARINC 424 PI, course_deg is the outbound procedure turn barb heading/track
                # and turn_dir indicates the side of the 180° reversal turn back to inbound!
                pi_extra: dict[str, Any] = {
                    "pattern_kind": "PROCEDURE_TURN_45_180",
                    "anchor_lat_deg": fix_pt[0],
                    "anchor_lon_deg": fix_pt[1],
                    "barb_course_true_deg": round(true_crs, 4),
                    "turn_dir": td,
                    "excursion_dist_nm": excursion_nm,
                    "next_inbound_course_true_deg": round(next_crs, 4) if next_crs is not None else None,
                }
                if is_cross_trans and next_crs is not None:
                    pi_extra["cross_transition_lookahead"] = True
                results.append(_make(
                    GeometryStatus.CONDITIONAL,
                    "PI 45/180 procedure turn trajectory depends on aircraft airspeed, bank angle, and wind",
                    start_pt=fix_pt,
                    extra_params=pi_extra,
                ))
                prev_state = "CONDITIONAL"
            prev_end, prev_deterministic, prev_pt = None, False, pt
            prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "NONE", False, None
            prev_vi_zero_wind_pt = None
            prev_pi_excursion_nm = excursion_nm if prev_state == "CONDITIONAL" else None
            continue

        # ------------------------------------------------------------------
        # 13. Conditional / Open / Heading Legs: CA, VA, FA, FM, VM, VI, VD, VR
        #     NEVER fabricate finite geometry_geojson!
        # ------------------------------------------------------------------
        if pt in ("CA", "VA", "FA", "FM", "VM", "VI", "VD", "VR"):
            is_heading = pt.startswith("V")
            is_from_fix = pt in ("FA", "FM")
            origin = fix_pt if is_from_fix else (prev_end if prev_deterministic else None)
            origin_kind = "FIX" if (is_from_fix and fix_pt is not None) else (prev_origin_kind if origin is not None else "UNANCHORED")

            if is_from_fix and fix_pt is None:
                results.append(_make(
                    GeometryStatus.MISSING_REQUIRED_DATA,
                    f"{pt} leg missing required origin fix coordinates",
                ))
                prev_end, prev_deterministic, prev_state, prev_pt = None, False, "MISSING_REQUIRED_DATA", pt
                prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "NONE", False, None
                prev_vi_zero_wind_pt, prev_pi_excursion_nm = None, None
                continue

            if true_crs is None:
                results.append(_make(
                    GeometryStatus.MISSING_REQUIRED_DATA,
                    f"{pt} leg missing published course/heading",
                    start_pt=origin,
                ))
                prev_end, prev_deterministic, prev_state, prev_pt = None, False, "MISSING_REQUIRED_DATA", pt
                prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "NONE", False, None
                prev_vi_zero_wind_pt, prev_pi_excursion_nm = None, None
                continue

            term_map = {
                "CA": ("ALTITUDE", "Course-to-altitude termination depends on aircraft climb gradient and performance"),
                "VA": ("ALTITUDE", "Heading-to-altitude track and termination depend on wind and aircraft climb gradient"),
                "FA": ("ALTITUDE", "Course-from-fix-to-altitude termination depends on aircraft climb gradient"),
                "FM": ("MANUAL", "Course-from-fix-to-manual leg terminates on ATC clearance/vectors"),
                "VM": ("MANUAL", "Heading-to-manual leg is wind-dependent and terminates on ATC vectors"),
                "VI": ("INTERCEPT", "Heading-to-intercept track is wind-dependent (heading != ground track)"),
                "VD": ("DME_DISTANCE", "Heading-to-DME-distance track is wind-dependent (heading != ground track)"),
                "VR": ("RADIAL", "Heading-to-radial track is wind-dependent (heading != ground track)"),
            }
            term_kind, reason = term_map[pt]
            cond_extra: dict[str, Any] = {
                "termination_kind": term_kind,
                "wind_dependent": is_heading,
                "origin_kind": origin_kind,
                "ray_course_true_deg": round(true_crs, 4),
            }
            if origin is not None:
                cond_extra["origin_lat_deg"] = origin[0]
                cond_extra["origin_lon_deg"] = origin[1]

            vi_zw_pt: tuple[float, float] | None = None
            # Record optional non-authoritative zero-wind geometric crossing reference ONLY in parameters_json
            if origin is not None and pt == "VI":
                next_leg = legs[idx + 1] if idx + 1 < len(legs) else continuation_leg
                next_crs = courses_lookahead[idx + 1][0] if idx + 1 < len(legs) else cont_course_true
                next_decl = _nav_decl_for(next_leg) if next_leg else None
                next_bias = _dme_bias_for(next_leg) if next_leg else None
                ix_res, ix_note = _compute_intercept(
                    origin, true_crs, next_leg, next_crs, next_decl, next_dme_bias_nm=next_bias
                )
                if ix_res is not None:
                    vi_zw_pt = (ix_res[0], ix_res[1])
                    cond_extra["zero_wind_reference_point"] = {
                        "lat_deg": round(ix_res[0], 7),
                        "lon_deg": round(ix_res[1], 7),
                        "dist_m": round(ix_res[2], 3),
                        "intercept_kind": ix_note,
                        "is_zero_wind_reference_only": True,
                    }
            elif origin is not None and pt == "VD":
                dme_pt, dme_kind = _dme_center(leg)
                dist_nm = _finite_float(leg.get("route_dist_nm"))
                dme_bias_nm = _dme_bias_for(leg)
                eff_dist_nm = (dist_nm + (dme_bias_nm or 0.0)) if dist_nm is not None else None
                if dme_pt is not None and eff_dist_nm and eff_dist_nm > 0.0:
                    cond_extra["dme_lat_deg"] = dme_pt[0]
                    cond_extra["dme_lon_deg"] = dme_pt[1]
                    cond_extra["dme_antenna"] = dme_kind
                    cond_extra["dme_dist_nm"] = dist_nm
                    if dme_bias_nm is not None and dme_bias_nm != 0.0:
                        cond_extra["dme_bias_nm"] = dme_bias_nm
                        cond_extra["effective_dme_nm"] = round(eff_dist_nm, 4)
                    roots = [
                        r for r in geodesic_ray_circle_intersection(
                            origin[0], origin[1], true_crs, dme_pt[0], dme_pt[1], eff_dist_nm * METERS_PER_NM
                        )
                        if r[2] >= 10.0
                    ]
                    if roots:
                        cond_extra["zero_wind_reference_point"] = {
                            "lat_deg": round(roots[0][0], 7),
                            "lon_deg": round(roots[0][1], 7),
                            "dist_m": round(roots[0][2], 3),
                            "is_zero_wind_reference_only": True,
                        }
            elif origin is not None and pt == "VR":
                vor_pt = _vor_center(leg)
                theta = _finite_float(leg.get("theta_deg"))
                nav_decl = _nav_decl_for(leg)
                if vor_pt is not None and theta is not None and nav_decl is not None:
                    rad_true = wrap_heading_deg(theta + nav_decl)
                    cond_extra["vor_lat_deg"] = vor_pt[0]
                    cond_extra["vor_lon_deg"] = vor_pt[1]
                    cond_extra["radial_true_deg"] = round(rad_true, 4)
                    ix = geodesic_ray_intersection(
                        origin[0], origin[1], true_crs, vor_pt[0], vor_pt[1], rad_true,
                        max_dist_m=300_000.0, allow_backward_ray2=False,
                    )
                    if ix is not None:
                        cond_extra["zero_wind_reference_point"] = {
                            "lat_deg": round(ix[0], 7),
                            "lon_deg": round(ix[1], 7),
                            "dist_m": round(ix[2], 3),
                            "is_zero_wind_reference_only": True,
                        }

            results.append(_make(
                GeometryStatus.CONDITIONAL,
                reason,
                start_pt=origin,
                extra_params=cond_extra,
            ))
            prev_end, prev_deterministic, prev_state, prev_pt = None, False, "CONDITIONAL", pt
            prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "NONE", False, None
            prev_vi_zero_wind_pt, prev_pi_excursion_nm = vi_zw_pt, None
            continue

        # ------------------------------------------------------------------
        # 14. Any unrecognized / out-of-scope path terminator
        # ------------------------------------------------------------------
        results.append(_make(
            GeometryStatus.UNSUPPORTED,
            f"Unrecognized ARINC 424 path terminator: {pt!r}",
        ))
        prev_end, prev_deterministic, prev_state, prev_pt = None, False, "UNSUPPORTED", pt
        prev_origin_kind, prev_was_ci_intercept, prev_incoming_az = "NONE", False, None
        prev_vi_zero_wind_pt, prev_pi_excursion_nm = None, None

    return results
