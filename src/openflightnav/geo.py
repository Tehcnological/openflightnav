"""WGS84 geodesy, local ENU projections, runway surface polygons, and SightLine frames."""

from __future__ import annotations

import math
from collections.abc import Sequence

from openflightnav._geodesic import (
    WGS84_B,
    geodesic_direct_wgs84,
    geodesic_inverse_wgs84,
)

EARTH_RADIUS_M = 6371008.8
WGS84_A = 6378137.0
WGS84_F = 1.0 / 298.257223563
WGS84_E2 = WGS84_F * (2.0 - WGS84_F)
METERS_PER_NM = 1852.0
METERS_PER_FT = 0.3048


def wrap_angle_deg(angle_deg: float) -> float:
    """Wrap angle to (-180, 180]."""
    a = (angle_deg + 180.0) % 360.0 - 180.0
    return 180.0 if a == -180.0 else a


def wrap_heading_deg(angle_deg: float) -> float:
    """Wrap heading to [0, 360)."""
    return angle_deg % 360.0


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in meters on mean spherical Earth."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi * 0.5) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam * 0.5) ** 2
    return 2.0 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(a)))


def haversine_nm(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in nautical miles."""
    return haversine_m(lat1, lon1, lat2, lon2) / METERS_PER_NM


def initial_bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Initial true bearing in degrees [0, 360) from point 1 to point 2."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dlam = math.radians(lon2 - lon1)
    y = math.sin(dlam) * math.cos(phi2)
    x = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(dlam)
    return wrap_heading_deg(math.degrees(math.atan2(y, x)))


def destination_point(
    lat_deg: float, lon_deg: float, bearing_deg: float, dist_m: float
) -> tuple[float, float]:
    """Spherical destination point given start (deg), true bearing (deg), and distance (m)."""
    phi1 = math.radians(lat_deg)
    lam1 = math.radians(lon_deg)
    theta = math.radians(bearing_deg)
    delta = dist_m / EARTH_RADIUS_M
    sin_phi2 = math.sin(phi1) * math.cos(delta) + math.cos(phi1) * math.sin(delta) * math.cos(theta)
    phi2 = math.asin(max(-1.0, min(1.0, sin_phi2)))
    y = math.sin(theta) * math.sin(delta) * math.cos(phi1)
    x = math.cos(delta) - math.sin(phi1) * math.sin(phi2)
    lam2 = lam1 + math.atan2(y, x)
    return math.degrees(phi2), wrap_angle_deg(math.degrees(lam2))


def bounding_box_deg(
    lat_deg: float, lon_deg: float, radius_nm: float
) -> tuple[float, float, float, float]:
    """Conservative WGS84 bounding box (min_lat, max_lat, min_lon, max_lon) for R-Tree prefilter."""
    dlat = (radius_nm / 60.0) * 1.02
    min_lat = max(-90.0, lat_deg - dlat)
    max_lat = min(90.0, lat_deg + dlat)
    pole_lat = max(abs(min_lat), abs(max_lat))
    cos_lat = max(0.05, math.cos(math.radians(pole_lat)))
    dlon = min(180.0, (radius_nm / (60.0 * cos_lat)) * 1.02)
    return (min_lat, max_lat, lon_deg - dlon, lon_deg + dlon)


def bounding_boxes_deg(
    lat_deg: float, lon_deg: float, radius_nm: float
) -> list[tuple[float, float, float, float]]:
    """Return 1 or 2 bounding boxes, splitting cleanly across the ±180° antimeridian."""
    min_lat, max_lat, min_lon, max_lon = bounding_box_deg(lat_deg, lon_deg, radius_nm)
    if max_lon - min_lon >= 360.0:
        return [(min_lat, max_lat, -180.0, 180.0)]
    if min_lon < -180.0:
        return [
            (min_lat, max_lat, -180.0, max_lon),
            (min_lat, max_lat, min_lon + 360.0, 180.0),
        ]
    if max_lon > 180.0:
        return [
            (min_lat, max_lat, min_lon, 180.0),
            (min_lat, max_lat, -180.0, max_lon - 360.0),
        ]
    return [(min_lat, max_lat, min_lon, max_lon)]


def geodetic_to_ecef(lat_deg: float, lon_deg: float, alt_m: float = 0.0) -> tuple[float, float, float]:
    """Convert WGS84 geodetic coordinates to ECEF (meters)."""
    phi = math.radians(lat_deg)
    lam = math.radians(lon_deg)
    sin_p = math.sin(phi)
    cos_p = math.cos(phi)
    n = WGS84_A / math.sqrt(1.0 - WGS84_E2 * sin_p * sin_p)
    x = (n + alt_m) * cos_p * math.cos(lam)
    y = (n + alt_m) * cos_p * math.sin(lam)
    z = (n * (1.0 - WGS84_E2) + alt_m) * sin_p
    return x, y, z


def geodetic_to_enu(
    lat_deg: float,
    lon_deg: float,
    alt_m: float,
    ref_lat_deg: float,
    ref_lon_deg: float,
    ref_alt_m: float = 0.0,
) -> tuple[float, float, float]:
    """Convert WGS84 geodetic point into local East-North-Up (meters) at reference origin."""
    x, y, z = geodetic_to_ecef(lat_deg, lon_deg, alt_m)
    x0, y0, z0 = geodetic_to_ecef(ref_lat_deg, ref_lon_deg, ref_alt_m)
    dx, dy, dz = x - x0, y - y0, z - z0
    phi0 = math.radians(ref_lat_deg)
    lam0 = math.radians(ref_lon_deg)
    sin_p, cos_p = math.sin(phi0), math.cos(phi0)
    sin_l, cos_l = math.sin(lam0), math.cos(lam0)
    east = -sin_l * dx + cos_l * dy
    north = -sin_p * cos_l * dx - sin_p * sin_l * dy + cos_p * dz
    up = cos_p * cos_l * dx + cos_p * sin_l * dy + sin_p * dz
    return east, north, up


def enu_to_runway_frame(
    east_m: float,
    north_m: float,
    up_m: float,
    true_hdg_deg: float,
    chirality: int = 1,
) -> tuple[float, float, float]:
    """Transform local ENU (m) into SightLine Canonical Runway-Relative Frame F_rwy.

    +x_rwy points along the runway heading (threshold at 0, final approach x < 0).
    +y_rwy is chirality-normalized (+1 Left traffic, -1 Right traffic) so both
    Left and Right traffic patterns occupy the +y_rwy half-plane identically.
    +z_rwy is height above threshold in meters.
    """
    theta = math.radians(true_hdg_deg)
    sin_t = math.sin(theta)
    cos_t = math.cos(theta)
    x_rwy = sin_t * east_m + cos_t * north_m
    y_raw = -cos_t * east_m + sin_t * north_m
    s = 1 if chirality >= 0 else -1
    return x_rwy, s * y_raw, up_m


def enu_to_ego_frame(
    east_m: float,
    north_m: float,
    up_m: float,
    ego_track_deg: float,
) -> tuple[float, float, float]:
    """Transform local ENU (m) into Canonical Ego-Velocity Frame F_ego.

    +x_ego points along ego ground track, +y_ego points 90 deg left of track, +z_ego up.
    """
    return enu_to_runway_frame(east_m, north_m, up_m, ego_track_deg, chirality=1)


def build_runway_polygon(
    lat1: float,
    lon1: float,
    lat2: float | None,
    lon2: float | None,
    true_hdg_deg: float | None,
    length_ft: int | None,
    width_ft: int | None,
) -> list[list[float]]:
    """Build a closed 5-vertex GeoJSON [lon, lat] rectangle for a runway surface."""
    w_m = max(10.0, (width_ft or 75) * METERS_PER_FT)
    half_w = w_m * 0.5
    if lat2 is not None and lon2 is not None:
        hdg = initial_bearing_deg(lat1, lon1, lat2, lon2)
        p2_lat, p2_lon = lat2, lon2
    elif true_hdg_deg is not None and length_ft:
        hdg = true_hdg_deg
        p2_lat, p2_lon = destination_point(lat1, lon1, hdg, length_ft * METERS_PER_FT)
    else:
        return []

    left_hdg = wrap_heading_deg(hdg - 90.0)
    right_hdg = wrap_heading_deg(hdg + 90.0)
    c1_lat, c1_lon = destination_point(lat1, lon1, left_hdg, half_w)
    c2_lat, c2_lon = destination_point(p2_lat, p2_lon, left_hdg, half_w)
    c3_lat, c3_lon = destination_point(p2_lat, p2_lon, right_hdg, half_w)
    c4_lat, c4_lon = destination_point(lat1, lon1, right_hdg, half_w)
    return [
        [round(c1_lon, 7), round(c1_lat, 7)],
        [round(c2_lon, 7), round(c2_lat, 7)],
        [round(c3_lon, 7), round(c3_lat, 7)],
        [round(c4_lon, 7), round(c4_lat, 7)],
        [round(c1_lon, 7), round(c1_lat, 7)],
    ]


def point_in_ring(lon: float, lat: float, ring: Sequence[Sequence[float]]) -> bool:
    """Ray-casting point-in-polygon test on a closed [lon, lat] ring."""
    inside = False
    n = len(ring)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if ((yi > lat) != (yj > lat)) and (
            lon < (xj - xi) * (lat - yi) / ((yj - yi) or 1e-15) + xi
        ):
            inside = not inside
        j = i
    return inside


def point_in_geojson_geometry(lon: float, lat: float, geom: dict) -> bool:
    """Test whether (lon, lat) lies inside a GeoJSON Polygon or MultiPolygon."""
    gtype = geom.get("type")
    coords = geom.get("coordinates") or []
    if gtype == "Polygon":
        if not coords or not point_in_ring(lon, lat, coords[0]):
            return False
        for hole in coords[1:]:
            if point_in_ring(lon, lat, hole):
                return False
        return True
    if gtype == "MultiPolygon":
        for poly in coords:
            if poly and point_in_ring(lon, lat, poly[0]):
                if not any(point_in_ring(lon, lat, hole) for hole in poly[1:]):
                    return True
        return False
    return False


# ---------------------------------------------------------------------------
# WGS84 Ellipsoidal Geodesics (Karney 2013) & Procedure Geometry Primitives
# ---------------------------------------------------------------------------


def geodesic_direct(
    lat1_deg: float, lon1_deg: float, az1_deg: float, dist_m: float
) -> tuple[float, float, float]:
    """WGS84 ellipsoidal direct geodesic problem -> (lat2_deg, lon2_deg, az2_deg)."""
    return geodesic_direct_wgs84(lat1_deg, lon1_deg, az1_deg, dist_m)


def geodesic_inverse(
    lat1_deg: float, lon1_deg: float, lat2_deg: float, lon2_deg: float
) -> tuple[float, float, float]:
    """WGS84 ellipsoidal inverse geodesic problem -> (dist_m, az1_deg, az2_deg)."""
    return geodesic_inverse_wgs84(lat1_deg, lon1_deg, lat2_deg, lon2_deg)


def geodesic_distance_m(
    lat1_deg: float, lon1_deg: float, lat2_deg: float, lon2_deg: float
) -> float:
    """Exact WGS84 ellipsoidal geodesic distance in meters."""
    return geodesic_inverse_wgs84(lat1_deg, lon1_deg, lat2_deg, lon2_deg)[0]


def geodesic_distance_nm(
    lat1_deg: float, lon1_deg: float, lat2_deg: float, lon2_deg: float
) -> float:
    """Exact WGS84 ellipsoidal geodesic distance in nautical miles."""
    return geodesic_distance_m(lat1_deg, lon1_deg, lat2_deg, lon2_deg) / METERS_PER_NM


def geodesic_interpolate(
    lat1_deg: float,
    lon1_deg: float,
    lat2_deg: float,
    lon2_deg: float,
    *,
    max_seg_m: float = 10_000.0,
    max_sagitta_m: float = 1.0,
) -> list[tuple[float, float]]:
    """Sample a WGS84 geodesic segment between two points with bounded chord deviation.

    Note: On a sphere/ellipsoid of radius ~R, the lateral sagitta in geographic
    (lon, lat) coordinates grows with meridian convergence near high latitudes
    and with segment length L^2 / (8 R). Limiting segment length by both
    `max_seg_m` and latitude-scaled meridian curvature guarantees `< max_sagitta_m`
    lateral deviation globally (including 71°N Barrow and antimeridian crossings).
    """
    dist_m, az1, _ = geodesic_inverse_wgs84(lat1_deg, lon1_deg, lat2_deg, lon2_deg)
    if dist_m <= 1e-6:
        return [(lat1_deg, wrap_angle_deg(lon1_deg))]

    # Lateral sagitta of a straight chord on the ellipsoid is <= L^2 / (8 * R).
    # In lon/lat Plate Carree rendering, oblique azimuths experience an additional
    # sqrt(4/3) * tan(|lat|) metric convergence factor relative to true geodesic curvature.
    max_lat = max(abs(lat1_deg), abs(lat2_deg))
    tan_lat = math.tan(math.radians(min(max_lat, 85.0)))
    curv_scale = math.hypot(1.0, math.sqrt(4.0 / 3.0) * tan_lat)
    sag_seg_m = math.sqrt(8.0 * WGS84_B * max(max_sagitta_m, 0.05) / max(curv_scale, 1.0))
    step_m = min(max_seg_m, sag_seg_m)
    n_steps = max(1, int(math.ceil(dist_m / max(step_m, 100.0))))

    pts: list[tuple[float, float]] = [(lat1_deg, wrap_angle_deg(lon1_deg))]
    for i in range(1, n_steps):
        s = dist_m * (i / n_steps)
        lat_i, lon_i, _ = geodesic_direct_wgs84(lat1_deg, lon1_deg, az1, s)
        pts.append((lat_i, lon_i))
    pts.append((lat2_deg, wrap_angle_deg(lon2_deg)))
    return pts


def geodesic_arc_points(
    center_lat_deg: float,
    center_lon_deg: float,
    radius_m: float,
    start_az_deg: float,
    end_az_deg: float,
    turn_dir: str,
    *,
    max_step_deg: float = 2.0,
    max_sagitta_m: float = 1.0,
    start_point: tuple[float, float] | None = None,
    end_point: tuple[float, float] | None = None,
    end_radius_m: float | None = None,
    full_circle_on_zero: bool = False,
) -> tuple[list[tuple[float, float]], float]:
    """Sample a true WGS84 constant-geodesic-radius arc around (center_lat, center_lon).

    Args:
        center_lat_deg, center_lon_deg: Arc center (RF center fix or DME antenna).
        radius_m: Starting geodesic radius in meters (> 0).
        start_az_deg, end_az_deg: True azimuths from center to start and end points [0, 360).
        turn_dir: 'R'/'CW' for clockwise (increasing azimuth), 'L'/'CCW' for counter-clockwise.
        max_step_deg: Upper bound on angular step (degrees).
        max_sagitta_m: Upper bound on chord-to-arc sagitta (meters).
        start_point, end_point: Optional exact published endpoint coordinates to pin vertices.
        end_radius_m: Optional end radius for smooth linear blending when published start/end
            radii differ slightly (sub-meter rounding in CIFP).
        full_circle_on_zero: When True, coincident start/end azimuths sweep a full 360° circle;
            when False (default), coincident azimuths return a 0° sweep instead of silently
            fabricating a 360° loop.

    Returns:
        (points_lat_lon, signed_sweep_deg) where positive sweep = CW ('R'), negative = CCW ('L').
    """
    if not (
        math.isfinite(center_lat_deg)
        and math.isfinite(center_lon_deg)
        and math.isfinite(radius_m)
        and math.isfinite(start_az_deg)
        and math.isfinite(end_az_deg)
    ) or radius_m <= 0.0:
        raise ValueError(f"Arc parameters must be finite with positive radius, got radius_m={radius_m!r}")
    r0 = float(radius_m)
    r1 = float(end_radius_m) if end_radius_m is not None else r0
    if not (math.isfinite(r1) and r1 > 0.0):
        raise ValueError(f"Arc end_radius_m must be finite and positive, got {end_radius_m!r}")
    r_max = max(r0, r1, 1.0)

    td = turn_dir.strip().upper()
    if td in ("R", "CW"):
        sweep = (end_az_deg - start_az_deg) % 360.0
        if sweep == 0.0:
            if not full_circle_on_zero:
                p0 = (
                    (start_point[0], wrap_angle_deg(start_point[1]))
                    if start_point is not None
                    else geodesic_direct_wgs84(center_lat_deg, center_lon_deg, start_az_deg, r0)[:2]
                )
                return [p0], 0.0
            sweep = 360.0
        signed_sweep = sweep
    elif td in ("L", "CCW"):
        sweep = (start_az_deg - end_az_deg) % 360.0
        if sweep == 0.0:
            if not full_circle_on_zero:
                p0 = (
                    (start_point[0], wrap_angle_deg(start_point[1]))
                    if start_point is not None
                    else geodesic_direct_wgs84(center_lat_deg, center_lon_deg, start_az_deg, r0)[:2]
                )
                return [p0], 0.0
            sweep = 360.0
        signed_sweep = -sweep
    else:
        raise ValueError(f"Unsupported turn_dir {turn_dir!r}; expected 'L' or 'R'")

    # Exact circular chord sagitta: s = R * (1 - cos(dtheta / 2)) <= max_sagitta_m
    ratio = max(0.0, min(1.0, 1.0 - max(max_sagitta_m, 0.05) / r_max))
    sag_step_deg = 2.0 * math.degrees(math.acos(ratio)) if ratio < 1.0 else max_step_deg
    step_deg = max(0.1, min(max_step_deg, sag_step_deg))
    n_steps = max(2, int(math.ceil(abs(signed_sweep) / step_deg)))

    pts: list[tuple[float, float]] = []
    for i in range(n_steps + 1):
        t = i / n_steps
        if i == 0 and start_point is not None:
            pts.append((start_point[0], wrap_angle_deg(start_point[1])))
            continue
        if i == n_steps and end_point is not None:
            pts.append((end_point[0], wrap_angle_deg(end_point[1])))
            continue
        az = wrap_heading_deg(start_az_deg + t * signed_sweep)
        r_t = r0 + t * (r1 - r0)
        lat_i, lon_i, _ = geodesic_direct_wgs84(center_lat_deg, center_lon_deg, az, r_t)
        pts.append((lat_i, lon_i))
    return pts, signed_sweep


def geodesic_ray_intersection(
    lat1_deg: float,
    lon1_deg: float,
    az1_deg: float,
    lat2_deg: float,
    lon2_deg: float,
    az2_deg: float,
    *,
    max_dist_m: float = 500_000.0,
    allow_backward_ray2: bool = False,
) -> tuple[float, float, float, float] | None:
    """Find exact WGS84 ellipsoidal intersection of geodesic ray 1 and geodesic ray/line 2.

    Solves p1(s1) == p2(s2) using local ENU initial estimate + Newton-Raphson
    refinement on exact Karney WGS84 direct geodesics to `< 1e-4 m` residual.

    Returns:
        (lat_deg, lon_deg, s1_m, s2_m) if a valid intersection exists with
        `0 <= s1_m <= max_dist_m` (and `0 <= s2_m <= max_dist_m`, or
        `|s2_m| <= max_dist_m` when `allow_backward_ray2=True`), else `None`.
    """
    # Initial guess in local ENU frame centered at (lat1, lon1)
    e2, n2, _ = geodetic_to_enu(lat2_deg, lon2_deg, 0.0, lat1_deg, lon1_deg, 0.0)
    a1 = math.radians(az1_deg)
    a2 = math.radians(az2_deg)
    d1e, d1n = math.sin(a1), math.cos(a1)
    d2e, d2n = math.sin(a2), math.cos(a2)

    det = d1e * (-d2n) - (-d2e) * d1n  # = d2e*d1n - d1e*d2n
    # The flat estimate is only a starting point: far away or at a shallow angle it can be off by
    # more than the limits, or have no solution, where the ellipsoidal crossing is valid.
    s1 = s2 = 0.0
    if abs(det) >= 1e-4:
        s1 = max(-max_dist_m, min(max_dist_m, (e2 * (-d2n) - (-d2e) * n2) / det))
        s2 = max(-max_dist_m, min(max_dist_m, (d1e * n2 - e2 * d1n) / det))

    # Exact Newton-Raphson refinement on the WGS84 ellipsoid
    for _ in range(40):
        lat_a, lon_a, a_az = geodesic_direct_wgs84(lat1_deg, lon1_deg, az1_deg, s1)
        lat_b, lon_b, b_az = geodesic_direct_wgs84(lat2_deg, lon2_deg, az2_deg, s2)
        # Tangent vectors at current points (meters/meter)
        ra = math.radians(a_az)
        rb = math.radians(b_az)
        t1e, t1n = math.sin(ra), math.cos(ra)
        t2e, t2n = math.sin(rb), math.cos(rb)
        j_det = t1e * (-t2n) - (-t2e) * t1n
        if abs(j_det) < 1e-6:
            return None
        de, dn, _ = geodetic_to_enu(lat_b, lon_b, 0.0, lat_a, lon_a, 0.0)
        err = math.hypot(de, dn)
        if err < 1e-4:
            break
        ds1 = (de * (-t2n) - (-t2e) * dn) / j_det
        ds2 = (t1e * dn - de * t1n) / j_det
        s1 += ds1
        s2 += ds2
        if abs(s1) > 5e6 or abs(s2) > 5e6:
            return None  # Diverging: parallel, or the crossing is an ocean away

    # Final verification on WGS84 ellipsoid (including collinearity/coincident singularity check)
    lat_a, lon_a, a_az = geodesic_direct_wgs84(lat1_deg, lon1_deg, az1_deg, s1)
    lat_b, lon_b, b_az = geodesic_direct_wgs84(lat2_deg, lon2_deg, az2_deg, s2)
    if abs(math.sin(math.radians(b_az - a_az))) < 1e-6:
        return None
    residual = geodesic_distance_m(lat_a, lon_a, lat_b, lon_b)
    if residual > 0.05:
        return None
    if s1 < -1e-3 or s1 > max_dist_m:
        return None
    if not allow_backward_ray2 and (s2 < -1e-3 or s2 > max_dist_m):
        return None
    if allow_backward_ray2 and abs(s2) > max_dist_m:
        return None
    return lat_a, lon_a, max(0.0, s1), s2


def geodesic_ray_circle_intersection(
    lat1_deg: float,
    lon1_deg: float,
    az1_deg: float,
    center_lat_deg: float,
    center_lon_deg: float,
    radius_m: float,
    *,
    max_dist_m: float = 500_000.0,
) -> list[tuple[float, float, float]]:
    """Find all forward WGS84 intersections of a geodesic ray with a geodesic circle.

    Solves `geodesic_distance_m(geodesic_direct(lat1, lon1, az1, s), center) == radius_m`
    for `0 <= s <= max_dist_m`.

    Returns:
        List of `(lat_deg, lon_deg, s_m)` tuples sorted by increasing `s_m`.
    """
    if radius_m <= 0.0:
        return []

    # Initial planar estimates in local ENU anchored at circle center
    x0, y0, _ = geodetic_to_enu(lat1_deg, lon1_deg, 0.0, center_lat_deg, center_lon_deg, 0.0)
    a = math.radians(az1_deg)
    dx, dy = math.sin(a), math.cos(a)
    b_coef = x0 * dx + y0 * dy
    c_coef = x0 * x0 + y0 * y0 - radius_m * radius_m
    disc = b_coef * b_coef - c_coef

    candidates: list[float] = []
    if disc >= 0.0:
        sq = math.sqrt(disc)
        for root in (-b_coef - sq, -b_coef + sq):
            if -500.0 <= root <= max_dist_m * 1.1:
                candidates.append(max(0.0, root))
    elif disc > -(radius_m * 0.02) ** 2:
        # Near-tangent grazing check
        s_min = -b_coef
        if 0.0 <= s_min <= max_dist_m:
            candidates.append(s_min)

    def _f(s: float) -> float:
        la, lo, _ = geodesic_direct_wgs84(lat1_deg, lon1_deg, az1_deg, s)
        return geodesic_distance_m(la, lo, center_lat_deg, center_lon_deg) - radius_m

    results: list[tuple[float, float, float]] = []
    for s_init in candidates:
        # Secant / damped Newton refinement on exact WGS84 geodesic distance
        s0 = max(0.0, s_init)
        f0 = _f(s0)
        s1 = s0 + (50.0 if f0 < 0.0 else -50.0)
        if s1 < 0.0:
            s1 = s0 + 50.0
        f1 = _f(s1)
        converged = abs(f0) < 1e-4
        s_best = s0 if abs(f0) <= abs(f1) else s1
        if not converged:
            for _ in range(25):
                denom = f1 - f0
                if abs(denom) < 1e-12:
                    break
                step = -f1 * (s1 - s0) / denom
                step = max(-50_000.0, min(50_000.0, step))
                s2 = s1 + step
                if s2 < -100.0 or s2 > max_dist_m * 1.2:
                    break
                f2 = _f(s2)
                s0, f0 = s1, f1
                s1, f1 = s2, f2
                s_best = s1
                if abs(f1) < 1e-4:
                    converged = True
                    break
        if converged and 0.0 <= s_best <= max_dist_m:
            la, lo, _ = geodesic_direct_wgs84(lat1_deg, lon1_deg, az1_deg, s_best)
            if abs(geodesic_distance_m(la, lo, center_lat_deg, center_lon_deg) - radius_m) < 0.05:
                if not any(abs(s_best - prev[2]) < 1.0 for prev in results):
                    results.append((la, lo, s_best))

    results.sort(key=lambda item: item[2])
    return results


def split_antimeridian_linestring(
    points_lat_lon: Sequence[tuple[float, float]],
    *,
    z_values: Sequence[float] | None = None,
    round_digits: int = 7,
) -> dict:
    """Convert `(lat, lon)` sequence into RFC 7946 antimeridian-safe GeoJSON LineString/MultiLineString."""
    if not points_lat_lon:
        return {"type": "LineString", "coordinates": []}

    has_z = z_values is not None and len(z_values) == len(points_lat_lon)

    def _pt(lon: float, lat: float, z: float | None) -> list[float]:
        if z is not None:
            return [round(lon, round_digits), round(lat, round_digits), round(z, 2)]
        return [round(lon, round_digits), round(lat, round_digits)]

    segments: list[list[list[float]]] = []
    cur: list[list[float]] = []

    prev_lat, prev_lon = points_lat_lon[0][0], wrap_angle_deg(points_lat_lon[0][1])
    prev_z = z_values[0] if has_z else None
    cur.append(_pt(prev_lon, prev_lat, prev_z))

    for i in range(1, len(points_lat_lon)):
        lat, lon = points_lat_lon[i][0], wrap_angle_deg(points_lat_lon[i][1])
        z = z_values[i] if has_z else None
        dlon = lon - prev_lon
        if abs(dlon) > 180.0:
            # Crosses ±180° antimeridian: split cleanly at exact crossing latitude
            if dlon > 180.0:
                # Going west across -180 -> +180
                lon_unwrapped = lon - 360.0
                t = (-180.0 - prev_lon) / (lon_unwrapped - prev_lon)
                edge_out, edge_in = -180.0, 180.0
            else:
                # Going east across +180 -> -180
                lon_unwrapped = lon + 360.0
                t = (180.0 - prev_lon) / (lon_unwrapped - prev_lon)
                edge_out, edge_in = 180.0, -180.0
            t = max(0.0, min(1.0, t))
            cross_lat = prev_lat + t * (lat - prev_lat)
            cross_z = (prev_z + t * (z - prev_z)) if (prev_z is not None and z is not None) else None
            p_out = _pt(edge_out, cross_lat, cross_z)
            p_in = _pt(edge_in, cross_lat, cross_z)
            p_end = _pt(lon, lat, z)
            # Only append boundary point if distinct from current tip; skip degenerate <2-vertex parts
            # (e.g. a leg starting directly on ±180.0° and moving into the western hemisphere).
            if cur[-1] != p_out:
                cur.append(p_out)
            if len(cur) >= 2:
                segments.append(cur)
            cur = [p_in] if p_in == p_end else [p_in, p_end]
        else:
            p_end = _pt(lon, lat, z)
            if cur[-1] != p_end:
                cur.append(p_end)
        prev_lat, prev_lon, prev_z = lat, lon, z

    if len(cur) >= 2:
        segments.append(cur)
    elif not segments and cur:
        # Preserve degenerate single-point/zero-length input as a 2-vertex line if nothing else emitted
        segments.append([cur[0], cur[0]] if len(points_lat_lon) >= 2 else cur)

    if len(segments) == 1:
        return {"type": "LineString", "coordinates": segments[0]}
    return {"type": "MultiLineString", "coordinates": segments}


def geojson_bbox(geom: dict) -> tuple[float, float, float, float] | None:
    """Compute exact `(min_lat, max_lat, min_lon, max_lon)` directly from RFC 7946 GeoJSON geometry."""
    gtype = geom.get("type")
    coords = geom.get("coordinates")
    if not coords:
        return None
    pts: list[Sequence[float]] = []
    if gtype == "Point":
        pts = [coords]
    elif gtype == "LineString":
        pts = list(coords)
    elif gtype == "MultiLineString":
        for seg in coords:
            pts.extend(seg)
    elif gtype == "Polygon":
        for ring in coords:
            pts.extend(ring)
    elif gtype == "MultiPolygon":
        for poly in coords:
            for ring in poly:
                pts.extend(ring)
    if not pts:
        return None
    lons = [float(p[0]) for p in pts]
    lats = [float(p[1]) for p in pts]
    return min(lats), max(lats), min(lons), max(lons)


def geometry_bbox(points_lat_lon: Sequence[tuple[float, float]]) -> tuple[float, float, float, float]:
    """Compute `(min_lat, max_lat, min_lon, max_lon)` for a sequence of `(lat, lon)` points.

    Handles points lying directly on the ±180° antimeridian cleanly so a leg on
    `[-180°, -177°]` does not expand to a planetary `[-179.9°, +180°]` box.
    """
    lats = [p[0] for p in points_lat_lon]
    lons = [wrap_angle_deg(p[1]) for p in points_lat_lon]
    non_180 = [lo for lo in lons if abs(lo) != 180.0]
    if non_180 and all(lo < 0.0 for lo in non_180):
        lons = [-180.0 if lo == 180.0 else lo for lo in lons]
    return min(lats), max(lats), min(lons), max(lons)
