"""Unit tests for WGS84 geodesy, canonical runway/ego frames, terrain, and IGRF-14."""

import math
import struct
from pathlib import Path

from openflightnav.geo import (
    build_runway_polygon,
    destination_point,
    enu_to_ego_frame,
    enu_to_runway_frame,
    geodetic_to_enu,
    haversine_m,
    haversine_nm,
    initial_bearing_deg,
    point_in_geojson_geometry,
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
