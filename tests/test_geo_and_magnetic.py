"""Unit tests for WGS84 geodesy, canonical runway/ego frames, terrain, and IGRF-14."""

import math
import struct
from pathlib import Path

from openflightnav.geo import (
    METERS_PER_NM,
    build_runway_polygon,
    destination_point,
    enu_to_ego_frame,
    enu_to_runway_frame,
    geodesic_arc_points,
    geodesic_direct,
    geodesic_distance_m,
    geodesic_distance_nm,
    geodesic_interpolate,
    geodesic_inverse,
    geodesic_ray_circle_intersection,
    geodesic_ray_intersection,
    geodetic_to_enu,
    geometry_bbox,
    haversine_m,
    haversine_nm,
    initial_bearing_deg,
    point_in_geojson_geometry,
    split_antimeridian_linestring,
)
from openflightnav.magnetic import IGRFModel
from openflightnav.terrain import SrtmHgtTerrainProvider
from openflightnav.types import DataQuality


def test_geodesy_roundtrip_and_enu() -> None:
    lat0, lon0 = 33.6883, -112.0826  # KDVT Phoenix Deer Valley
    lat1, lon1 = destination_point(lat0, lon0, 90.0, 1852.0)
    assert abs(haversine_nm(lat0, lon0, lat1, lon1) - 1.0) < 1e-4
    assert abs(initial_bearing_deg(lat0, lon0, lat1, lon1) - 90.0) < 0.05

    east, north, up = geodetic_to_enu(lat1, lon1, 100.0, lat0, lon0, 0.0)
    assert abs(east - 1852.0) < 5.0
    assert abs(north) < 5.0
    assert abs(up - 100.0) < 2.0


def test_runway_frame_chirality_and_rotation_invariance() -> None:
    # A point 500 m ahead along centerline and 800 m on the active traffic pattern side
    # must map to the EXACT same (x_rwy=+500, y_rwy=+800) regardless of runway heading
    # or Left (+1) vs Right (-1) traffic pattern chirality!
    for hdg in (0.0, 73.5, 180.0, 253.5, 312.0):
        rad = math.radians(hdg)
        for chirality in (1, -1):
            # Construct ENU of point (+500 along hdg, +800 on active pattern side)
            # Left unit vector in ENU is (-cos(hdg), sin(hdg)); right is opposite
            e = 500.0 * math.sin(rad) + chirality * (-800.0 * math.cos(rad))
            n = 500.0 * math.cos(rad) + chirality * (800.0 * math.sin(rad))
            xr, yr, zr = enu_to_runway_frame(e, n, 304.8, hdg, chirality=chirality)
            assert abs(xr - 500.0) < 1e-6
            assert abs(yr - 800.0) < 1e-6
            assert abs(zr - 304.8) < 1e-6

    xe, ye, ze = enu_to_ego_frame(100.0, 0.0, 10.0, 90.0)
    assert abs(xe - 100.0) < 1e-6 and abs(ye) < 1e-6 and abs(ze - 10.0) < 1e-6


def test_runway_polygon_contains_centerpoint() -> None:
    p1 = (33.6880, -112.0900)
    p2 = destination_point(p1[0], p1[1], 88.0, 2500.0)
    ring = build_runway_polygon(p1[0], p1[1], p2[0], p2[1], 88.0, 8200, 100)
    assert len(ring) == 5 and ring[0] == ring[-1]
    mid_lat = 0.5 * (p1[0] + p2[0])
    mid_lon = 0.5 * (p1[1] + p2[1])
    geom = {"type": "Polygon", "coordinates": [ring]}
    assert point_in_geojson_geometry(mid_lon, mid_lat, geom) is True
    assert point_in_geojson_geometry(mid_lon, mid_lat + 0.05, geom) is False


def test_igrf14_known_us_declinations_and_staleness() -> None:
    model = IGRFModel()
    assert len(model.g) == 104  # Degree N=13 -> 104 (n,m) pairs

    # Phoenix (KDVT): ~+9.5 to +10.2 deg East in 2026
    phx = model.evaluate(33.6883, -112.0826, alt_km=0.45, when=2026.0)
    assert 8.5 < phx.declination_deg < 11.5
    assert 44000.0 < phx.total_nt < 52000.0
    assert phx.quality == DataQuality.DERIVED

    # Anchorage (PANC): ~+13.5 to +15.5 deg East in 2026
    anc = model.evaluate(61.1741, -149.9981, alt_km=0.05, when=2026.0)
    assert 12.0 < anc.declination_deg < 17.0

    # New York (KJFK): ~-12.5 to -13.5 deg West in 2026
    jfk = model.evaluate(40.6399, -73.7787, alt_km=0.0, when=2026.0)
    assert -15.0 < jfk.declination_deg < -11.0

    # Extrapolation past 2030 must explicitly report STALE quality
    stale = model.evaluate(33.6883, -112.0826, when=2035.0)
    assert stale.quality == DataQuality.STALE


def test_terrain_hgt_bilinear_and_missingness(tmp_path: Path) -> None:
    # Unconfigured provider must explicitly report MISSING (never fake 0.0!)
    empty = SrtmHgtTerrainProvider(None)
    s_miss = empty.sample(33.5, -112.5)
    assert s_miss.elev_ft_msl is None
    assert s_miss.quality == DataQuality.MISSING

    # Build a synthetic 3x3 .hgt tile for N33W113 (lat 33..34, lon -113..-112)
    # Center sample at (33.5, -112.5) = 500 m -> ~1640.42 ft
    grid = [
        400, 400, 400,
        500, 500, 500,
        600, 600, 600,
    ]
    tile_path = tmp_path / "N33W113.hgt"
    tile_path.write_bytes(struct.pack(">9h", *grid))

    prov = SrtmHgtTerrainProvider(tmp_path)
    s_ok = prov.sample(33.5, -112.5)
    assert s_ok.quality == DataQuality.EXACT
    assert s_ok.elev_ft_msl is not None
    assert abs(s_ok.elev_ft_msl - (500.0 / 0.3048)) < 0.2
    assert haversine_m(33.5, -112.5, 33.5, -112.5) == 0.0


def test_wgs84_karney_direct_inverse_roundtrip_and_extremes() -> None:
    """Verify sub-millimeter WGS84 direct/inverse roundtrip across latitudes, poles, and antimeridian."""
    cases = [
        (33.6883, -112.0826, 90.0, 10.0 * METERS_PER_NM),
        (39.8561, -104.6737, 213.4, 5.0 * METERS_PER_NM),
        (71.2854, -156.7660, 42.5, 16.0 * METERS_PER_NM),
        (52.7123, 179.5000, 88.2, 100.0 * METERS_PER_NM),
        (0.0, -179.0, 90.0, 500.0 * METERS_PER_NM),
        (-33.8688, 151.2093, 225.7, 250.0 * METERS_PER_NM),
        (89.5, 45.0, 10.0, 120_000.0),
    ]
    for lat1, lon1, az1, dist_m in cases:
        lat2, lon2, az2 = geodesic_direct(lat1, lon1, az1, dist_m)
        s_inv, az1_inv, az2_inv = geodesic_inverse(lat1, lon1, lat2, lon2)
        assert abs(s_inv - dist_m) < 1e-4, f"Distance roundtrip error {abs(s_inv - dist_m)} m"
        assert abs(((az1_inv - az1 + 180.0) % 360.0) - 180.0) < 1e-6
        assert abs(((az2_inv - az2 + 180.0) % 360.0) - 180.0) < 1e-6
        # Clairaut constant on WGS84 ellipsoid: cos(beta) * sin(az) is invariant along a geodesic!
        f1 = 1.0 - 1.0 / 298.257223563
        b1 = math.atan(f1 * math.tan(math.radians(lat1)))
        b2 = math.atan(f1 * math.tan(math.radians(lat2)))
        c1 = math.cos(b1) * math.sin(math.radians(az1))
        c2 = math.cos(b2) * math.sin(math.radians(az2))
        assert abs(c1 - c2) < 1e-11

    # Exact coincident point & polar meridian (WGS84 quarter-meridian = 10,001,965.7293 m)
    assert geodesic_inverse(40.0, -105.0, 40.0, -105.0) == (0.0, 0.0, 0.0)
    q_merid, _, _ = geodesic_inverse(0.0, 0.0, 90.0, 0.0)
    assert abs(q_merid - 10_001_965.7293) < 0.001
    assert abs(geodesic_distance_nm(0.0, 0.0, 90.0, 0.0) - 10_001_965.7293 / METERS_PER_NM) < 1e-6


def test_wgs84_arc_intersections_and_antimeridian_split() -> None:
    """Verify constant-radius WGS84 arcs, ray-ray/ray-circle intersections, and antimeridian splits."""
    # 1. Constant-radius WGS84 arc at 71°N Barrow (16 NM radius)
    c_lat, c_lon = 71.2854, -156.7660
    r_m = 16.0 * METERS_PER_NM
    pts, sweep = geodesic_arc_points(c_lat, c_lon, r_m, 350.0, 90.0, "R", max_sagitta_m=1.0)
    assert abs(sweep - 100.0) < 1e-9
    assert len(pts) >= 50
    for plat, plon in pts:
        assert abs(geodesic_distance_m(c_lat, c_lon, plat, plon) - r_m) < 1e-3

    # 2. Ray-ray intersection on WGS84 ellipsoid
    ix = geodesic_ray_intersection(39.80, -104.80, 45.0, 39.80, -104.50, 315.0)
    assert ix is not None
    la_i, lo_i, s1, s2 = ix
    p1 = geodesic_direct(39.80, -104.80, 45.0, s1)
    p2 = geodesic_direct(39.80, -104.50, 315.0, s2)
    assert geodesic_distance_m(la_i, lo_i, p1[0], p1[1]) < 1e-3
    assert geodesic_distance_m(la_i, lo_i, p2[0], p2[1]) < 1e-3
    # A shallow crossing far away, where the flat first guess lands well past the limit
    far = geodesic_direct(60.0, -150.0, 80.0, 240_000.0)
    q = geodesic_direct(far[0], far[1], far[2] + 176.0, 240_000.0)
    ix_far = geodesic_ray_intersection(60.0, -150.0, 80.0, q[0], q[1], q[2] + 180.0, max_dist_m=250_000.0)
    assert ix_far is not None and abs(ix_far[2] - 240_000.0) < 1.0
    # Parallel rays return None
    assert geodesic_ray_intersection(39.80, -104.80, 90.0, 39.90, -104.80, 90.0) is None

    # 3. Ray-circle intersection (2 roots: entering & exiting 10 NM DME circle)
    roots = geodesic_ray_circle_intersection(39.80, -105.00, 90.0, 39.85, -104.65, 10.0 * METERS_PER_NM)
    assert len(roots) == 2
    assert roots[0][2] < roots[1][2]
    for la_c, lo_c, _ in roots:
        assert abs(geodesic_distance_m(la_c, lo_c, 39.85, -104.65) - 10.0 * METERS_PER_NM) < 1e-3

    # 4. Geodesic interpolation + antimeridian split
    anti_pts = geodesic_interpolate(52.7, 179.5, 52.7, -179.5, max_sagitta_m=1.0)
    assert len(anti_pts) >= 4
    gj = split_antimeridian_linestring(anti_pts)
    assert gj["type"] == "MultiLineString"
    assert len(gj["coordinates"]) == 2
    assert gj["coordinates"][0][-1][0] == 180.0
    assert gj["coordinates"][1][0][0] == -180.0
    bbox = geometry_bbox(anti_pts)
    assert bbox[0] <= 52.7 <= bbox[1]
