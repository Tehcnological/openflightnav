"""WGS84 geodesy, local ENU projections, runway surface polygons, and SightLine frames."""

from __future__ import annotations

import math
from collections.abc import Sequence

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
