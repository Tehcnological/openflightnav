"""Deterministic seeded property-based & metamorphic tests for WGS84 geodesy and IGRF-14.

Campaign: OpenFlightNav Navigation Geometry, Data Integrity & Reproducibility (Workstream E)
All random generators use explicit fixed seeds for 100% deterministic reproduction.
"""

from __future__ import annotations

import math
import random
from datetime import datetime, timezone

import pytest

from openflightnav.geo import (
    METERS_PER_NM,
    WGS84_F,
    geodesic_arc_points,
    geodesic_direct,
    geodesic_distance_m,
    geodesic_inverse,
    geodesic_ray_circle_intersection,
    geodesic_ray_intersection,
    wrap_angle_deg,
    wrap_heading_deg,
)
from openflightnav.magnetic import IGRFModel
from openflightnav.procedures.magvar import resolve_course_true
from openflightnav.types import DataQuality, MagVarSource

# Deterministic seeds recorded in verification_catalog.json
SEED_METRIC = 20260101
SEED_ROUNDTRIP = 20260102
SEED_METAMORPHIC = 20260103
SEED_INTERSECT = 20260104
SEED_ARC = 20260105
SEED_IGRF = 20260106

WGS84_F1 = 1.0 - WGS84_F


def _ang_diff_deg(a: float, b: float) -> float:
    """Smallest signed angular difference (a - b) in (-180, 180]."""
    return ((a - b + 180.0) % 360.0) - 180.0


def _rand_point(rng: random.Random, lat_min: float = -89.0, lat_max: float = 89.0) -> tuple[float, float]:
    return rng.uniform(lat_min, lat_max), rng.uniform(-180.0, 180.0)


# ---------------------------------------------------------------------------
# 1. Geodesic Metric Space Axioms (1000 seeded trials)
# ---------------------------------------------------------------------------


def test_geodesic_metric_axioms_global_and_high_latitude() -> None:
    """Verify non-negativity, identity, symmetry, and triangle inequality over 1000 seeded triples."""
    rng = random.Random(SEED_METRIC)
    max_sym_err = 0.0
    max_tri_violation = 0.0

    for i in range(1000):
        # Mix global, high-latitude, equatorial, and antimeridian-straddling regimes
        regime = i % 4
        if regime == 0:
            a, b, c = _rand_point(rng), _rand_point(rng), _rand_point(rng)
        elif regime == 1:
            sign = 1.0 if (i % 8 < 4) else -1.0
            a = (sign * rng.uniform(60.0, 89.5), rng.uniform(-180.0, 180.0))
            b = (sign * rng.uniform(60.0, 89.5), rng.uniform(-180.0, 180.0))
            c = (sign * rng.uniform(60.0, 89.5), rng.uniform(-180.0, 180.0))
        elif regime == 2:
            a = (rng.uniform(-2.0, 2.0), rng.uniform(-180.0, 180.0))
            b = (rng.uniform(-2.0, 2.0), rng.uniform(-180.0, 180.0))
            c = (rng.uniform(-2.0, 2.0), rng.uniform(-180.0, 180.0))
        else:
            # Antimeridian cluster: longitudes in [+170, +180] U [-180, -170]
            def _anti_lon() -> float:
                return rng.uniform(170.0, 180.0) if rng.random() < 0.5 else rng.uniform(-180.0, -170.0)

            a = (rng.uniform(-80.0, 80.0), _anti_lon())
            b = (rng.uniform(-80.0, 80.0), _anti_lon())
            c = (rng.uniform(-80.0, 80.0), _anti_lon())

        # Identity
        assert geodesic_inverse(a[0], a[1], a[0], a[1]) == (0.0, 0.0, 0.0)

        # Non-negativity & finiteness
        dab, az1_ab, az2_ab = geodesic_inverse(a[0], a[1], b[0], b[1])
        dba, az1_ba, az2_ba = geodesic_inverse(b[0], b[1], a[0], a[1])
        dbc = geodesic_distance_m(b[0], b[1], c[0], c[1])
        dac = geodesic_distance_m(a[0], a[1], c[0], c[1])

        assert math.isfinite(dab) and dab >= 0.0
        assert math.isfinite(dba) and dba >= 0.0
        assert math.isfinite(dbc) and dbc >= 0.0
        assert math.isfinite(dac) and dac >= 0.0

        # Symmetry
        sym_err = abs(dab - dba)
        max_sym_err = max(max_sym_err, sym_err)
        assert sym_err < 1e-6, f"Trial {i}: symmetry error {sym_err} m for {a} <-> {b}"

        # Reverse azimuth consistency (away from exact antipode / coincident)
        if 1.0 < dab < 19_900_000.0:
            az_err1 = abs(_ang_diff_deg(az1_ab, wrap_heading_deg(az2_ba + 180.0)))
            az_err2 = abs(_ang_diff_deg(az2_ab, wrap_heading_deg(az1_ba + 180.0)))
            assert az_err1 < 1e-5, f"Trial {i}: reverse az1 mismatch {az_err1} deg"
            assert az_err2 < 1e-5, f"Trial {i}: reverse az2 mismatch {az_err2} deg"

        # Triangle inequality: d(A, C) <= d(A, B) + d(B, C) + eps
        violation = dac - (dab + dbc)
        max_tri_violation = max(max_tri_violation, violation)
        assert violation <= 1e-4, f"Trial {i}: triangle inequality violated by {violation} m"

    assert max_sym_err < 1e-6
    assert max_tri_violation <= 1e-4


# ---------------------------------------------------------------------------
# 2. Direct / Inverse Round-Trip Closure & Clairaut Invariant (2000 trials)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "regime,lat_lo,lat_hi,lon_mode,dist_lo,dist_hi,trials",
    [
        ("global", -85.0, 85.0, "global", 50.0, 15_000_000.0, 600),
        ("high_lat_north", 60.0, 89.5, "global", 50.0, 1_500_000.0, 400),
        ("high_lat_south", -89.5, -60.0, "global", 50.0, 1_500_000.0, 400),
        ("equatorial", -1.5, 1.5, "global", 50.0, 15_000_000.0, 300),
        ("antimeridian", -75.0, 75.0, "antimeridian", 100.0, 2_000_000.0, 300),
    ],
)
def test_direct_inverse_roundtrip_and_clairaut(
    regime: str,
    lat_lo: float,
    lat_hi: float,
    lon_mode: str,
    dist_lo: float,
    dist_hi: float,
    trials: int,
) -> None:
    """Verify Direct -> Inverse round-trip closure, reverse-step closure, and Clairaut invariant."""
    rng = random.Random(SEED_ROUNDTRIP + hash(regime) % 10000)
    # Use deterministic offset from regime name instead of Python's salted hash
    regime_offset = sum(ord(ch) for ch in regime)
    rng = random.Random(SEED_ROUNDTRIP + regime_offset)

    for i in range(trials):
        lat1 = rng.uniform(lat_lo, lat_hi)
        if lon_mode == "antimeridian":
            lon1 = rng.uniform(175.0, 180.0) if (i % 2 == 0) else rng.uniform(-180.0, -175.0)
            az1 = rng.uniform(45.0, 135.0) if lon1 > 0 else rng.uniform(225.0, 315.0)
        else:
            lon1 = rng.uniform(-180.0, 180.0)
            az1 = rng.uniform(0.0, 360.0)
        dist_m = rng.uniform(dist_lo, dist_hi)

        lat2, lon2, az2 = geodesic_direct(lat1, lon1, az1, dist_m)
        assert -90.0 <= lat2 <= 90.0
        assert -180.0 <= lon2 <= 180.0
        assert 0.0 <= az2 < 360.0

        # Inverse closure
        s_inv, az1_inv, az2_inv = geodesic_inverse(lat1, lon1, lat2, lon2)
        assert abs(s_inv - dist_m) < 1e-3, f"{regime}[{i}]: dist err {abs(s_inv - dist_m)} m"
        if abs(lat2) < 89.95:
            assert abs(_ang_diff_deg(az1_inv, az1)) < 1e-4, f"{regime}[{i}]: az1 err"
            assert abs(_ang_diff_deg(az2_inv, az2)) < 1e-4, f"{regime}[{i}]: az2 err"

        # Clairaut's constant: cos(beta) * sin(az) is strictly conserved along a WGS84 geodesic
        beta1 = math.atan(WGS84_F1 * math.tan(math.radians(lat1)))
        beta2 = math.atan(WGS84_F1 * math.tan(math.radians(lat2)))
        c1 = math.cos(beta1) * math.sin(math.radians(az1))
        c2 = math.cos(beta2) * math.sin(math.radians(az2))
        assert abs(c1 - c2) < 1e-10, f"{regime}[{i}]: Clairaut drift {abs(c1 - c2)}"

        # Reverse negative-distance direct step returns to start
        lat_back, lon_back, _ = geodesic_direct(lat2, lon2, az2, -dist_m)
        back_err = geodesic_distance_m(lat1, lon1, lat_back, lon_back)
        assert back_err < 1e-3, f"{regime}[{i}]: reverse direct error {back_err} m"


def test_geodesic_near_antipodal_closure() -> None:
    """Verify inverse -> direct closure to < 1e-4 m across 200 seeded near-antipodal WGS84 pairs."""
    rng = random.Random(SEED_ROUNDTRIP + 999)
    for i in range(200):
        lat1 = rng.uniform(-60.0, 60.0)
        lon1 = rng.uniform(-180.0, 180.0)
        lat2 = -lat1 + rng.uniform(-1.0, 1.0)
        lon2 = wrap_angle_deg(lon1 + 180.0 + rng.uniform(-1.0, 1.0))
        s, az1, _ = geodesic_inverse(lat1, lon1, lat2, lon2)
        assert math.isfinite(s) and s > 19_000_000.0
        la2_c, lo2_c, _ = geodesic_direct(lat1, lon1, az1, s)
        err = geodesic_distance_m(lat2, lon2, la2_c, lo2_c)
        assert err < 1e-4, f"Near-antipodal trial {i}: closure error {err} m"


# ---------------------------------------------------------------------------
# 3. Metamorphic Longitude-Translation & Hemisphere Reflection Symmetries
# ---------------------------------------------------------------------------


def test_geodesic_longitude_translation_and_hemisphere_reflection() -> None:
    """Verify exact rotational invariance in longitude and N/S + E/W reflection symmetries (500 trials)."""
    rng = random.Random(SEED_METAMORPHIC)

    for i in range(500):
        lat1, lon1 = _rand_point(rng, -85.0, 85.0)
        lat2, lon2 = _rand_point(rng, -85.0, 85.0)
        # Avoid exact antipodal degeneracy
        s0, az1_0, az2_0 = geodesic_inverse(lat1, lon1, lat2, lon2)
        if s0 < 10.0 or s0 > 19_800_000.0:
            continue

        # (A) Longitude translation invariance: lon -> wrap(lon + delta)
        delta = rng.uniform(-180.0, 180.0)
        s_sh, az1_sh, az2_sh = geodesic_inverse(
            lat1, wrap_angle_deg(lon1 + delta), lat2, wrap_angle_deg(lon2 + delta)
        )
        assert abs(s_sh - s0) < 1e-6, f"Trial {i}: lon-shift dist diff {abs(s_sh - s0)} m"
        assert abs(_ang_diff_deg(az1_sh, az1_0)) < 1e-6
        assert abs(_ang_diff_deg(az2_sh, az2_0)) < 1e-6

        # Direct problem longitude shift invariance
        la_d0, lo_d0, az_d0 = geodesic_direct(lat1, lon1, az1_0, min(s0, 500_000.0))
        la_ds, lo_ds, az_ds = geodesic_direct(lat1, wrap_angle_deg(lon1 + delta), az1_0, min(s0, 500_000.0))
        assert abs(la_ds - la_d0) < 1e-9
        assert abs(_ang_diff_deg(lo_ds, wrap_angle_deg(lo_d0 + delta))) < 1e-9
        assert abs(_ang_diff_deg(az_ds, az_d0)) < 1e-9

        # (B) North-South reflection: (lat, lon) -> (-lat, lon) => az -> (180 - az) % 360
        s_ns, az1_ns, az2_ns = geodesic_inverse(-lat1, lon1, -lat2, lon2)
        assert abs(s_ns - s0) < 1e-6
        assert abs(_ang_diff_deg(az1_ns, wrap_heading_deg(180.0 - az1_0))) < 1e-6
        assert abs(_ang_diff_deg(az2_ns, wrap_heading_deg(180.0 - az2_0))) < 1e-6

        # (C) East-West reflection: (lat, lon) -> (lat, -lon) => az -> (360 - az) % 360
        s_ew, az1_ew, az2_ew = geodesic_inverse(lat1, wrap_angle_deg(-lon1), lat2, wrap_angle_deg(-lon2))
        assert abs(s_ew - s0) < 1e-6
        assert abs(_ang_diff_deg(az1_ew, wrap_heading_deg(360.0 - az1_0))) < 1e-6
        assert abs(_ang_diff_deg(az2_ew, wrap_heading_deg(360.0 - az2_0))) < 1e-6


# ---------------------------------------------------------------------------
# 4. Geodesic Ray Intersection Metamorphic Properties (300 trials)
# ---------------------------------------------------------------------------


def test_geodesic_ray_intersection_metamorphic_properties() -> None:
    """Verify swap invariance, origin slide invariance, symmetry, and parallel/diverging rejection."""
    rng = random.Random(SEED_INTERSECT)

    for i in range(300):
        # Construct true crossing point X, then back-project two non-collinear rays
        x_lat = rng.uniform(-75.0, 75.0)
        x_lon = rng.uniform(-180.0, 180.0)
        arr_az1 = rng.uniform(0.0, 360.0)
        # Ensure crossing angle between 15 and 165 deg (well-conditioned)
        sep = rng.uniform(15.0, 165.0) * (1.0 if i % 2 == 0 else -1.0)
        arr_az2 = wrap_heading_deg(arr_az1 + sep)
        d1 = rng.uniform(2_000.0, 150_000.0)
        d2 = rng.uniform(2_000.0, 150_000.0)

        p1_lat, p1_lon, p1_back_az = geodesic_direct(x_lat, x_lon, wrap_heading_deg(arr_az1 + 180.0), d1)
        p2_lat, p2_lon, p2_back_az = geodesic_direct(x_lat, x_lon, wrap_heading_deg(arr_az2 + 180.0), d2)
        ray1_az = wrap_heading_deg(p1_back_az + 180.0)
        ray2_az = wrap_heading_deg(p2_back_az + 180.0)

        ix12 = geodesic_ray_intersection(p1_lat, p1_lon, ray1_az, p2_lat, p2_lon, ray2_az)
        assert ix12 is not None, f"Trial {i}: failed to find constructed crossing"
        assert geodesic_distance_m(ix12[0], ix12[1], x_lat, x_lon) < 0.05
        assert abs(ix12[2] - d1) < 0.05
        assert abs(ix12[3] - d2) < 0.05

        # (A) Swapping ray order returns identical crossing point and swapped distances
        ix21 = geodesic_ray_intersection(p2_lat, p2_lon, ray2_az, p1_lat, p1_lon, ray1_az)
        assert ix21 is not None
        assert geodesic_distance_m(ix12[0], ix12[1], ix21[0], ix21[1]) < 1e-3
        assert abs(ix12[2] - ix21[3]) < 1e-3
        assert abs(ix12[3] - ix21[2]) < 1e-3

        # (B) Sliding ray 1 origin backward along ray 1 preserves crossing X and adds delta_s to s1
        slide = rng.uniform(500.0, 20_000.0)
        q1_lat, q1_lon, q1_back_az = geodesic_direct(p1_lat, p1_lon, wrap_heading_deg(ray1_az + 180.0), slide)
        q1_fwd_az = wrap_heading_deg(q1_back_az + 180.0)
        ix_slide = geodesic_ray_intersection(q1_lat, q1_lon, q1_fwd_az, p2_lat, p2_lon, ray2_az)
        assert ix_slide is not None
        assert geodesic_distance_m(ix_slide[0], ix_slide[1], x_lat, x_lon) < 0.05
        assert abs(ix_slide[2] - (d1 + slide)) < 0.05

        # (C) Reversing ray 1 (pointing directly away from crossing) MUST return None
        assert geodesic_ray_intersection(
            p1_lat, p1_lon, wrap_heading_deg(ray1_az + 180.0), p2_lat, p2_lon, ray2_az
        ) is None

    # Parallel & antiparallel rays on equator and mid-latitudes must return None
    for lat in (0.0, 35.0, -52.0, 70.0):
        # Parallel northward along distinct meridians -> converges at pole (> max_dist_m=200 km)
        assert geodesic_ray_intersection(lat, -100.0, 0.0, lat, -99.0, 0.0, max_dist_m=200_000.0) is None
        # Exact equatorial parallel (az=90) and antiparallel (az=90 vs 270)
        assert geodesic_ray_intersection(0.0, 10.0, 90.0, 0.5, 10.0, 90.0, max_dist_m=200_000.0) is None
        assert geodesic_ray_intersection(0.0, 10.0, 90.0, 0.5, 10.0, 270.0, max_dist_m=200_000.0) is None


# ---------------------------------------------------------------------------
# 5. geodesic_arc_points Properties (300 seeded trials)
# ---------------------------------------------------------------------------


def test_geodesic_arc_points_radius_sagitta_shift_and_chirality() -> None:
    """Verify radius accuracy, chord sagitta bound, longitude-shift invariance, and L<->R reflection."""
    rng = random.Random(SEED_ARC)

    for i in range(300):
        c_lat = rng.uniform(-78.0, 78.0)
        c_lon = rng.uniform(-180.0, 180.0)
        r_m = rng.uniform(0.5, 40.0) * METERS_PER_NM
        start_az = rng.uniform(0.0, 360.0)
        # Non-zero sweep between 5 and 350 degrees
        sweep_mag = rng.uniform(5.0, 350.0)
        td = "R" if (i % 2 == 0) else "L"
        end_az = wrap_heading_deg(start_az + sweep_mag) if td == "R" else wrap_heading_deg(start_az - sweep_mag)
        max_sag = 1.0

        pts, signed_sweep = geodesic_arc_points(
            c_lat, c_lon, r_m, start_az, end_az, td, max_step_deg=5.0, max_sagitta_m=max_sag
        )
        expected_signed = sweep_mag if td == "R" else -sweep_mag
        assert abs(signed_sweep - expected_signed) < 1e-9
        assert len(pts) >= 3

        # (A) Every vertex lies at exact target geodesic radius within 1e-2 m
        for plat, plon in pts:
            r_err = abs(geodesic_distance_m(c_lat, c_lon, plat, plon) - r_m)
            assert r_err < 1e-2, f"Trial {i}: vertex radius error {r_err} m"

        # (B) Consecutive chord sagitta satisfies bound
        for j in range(len(pts) - 1):
            chord_m = geodesic_distance_m(pts[j][0], pts[j][1], pts[j + 1][0], pts[j + 1][1])
            # For circular arc of radius R and chord c, exact sagitta = R - sqrt(R^2 - (c/2)^2)
            half_c = min(chord_m * 0.5, r_m)
            sag_m = r_m - math.sqrt(max(0.0, r_m * r_m - half_c * half_c))
            assert sag_m <= max_sag + 0.05, f"Trial {i}: sagitta {sag_m:.3f} m > {max_sag} m"

        # (C) Longitude-shift invariance
        dlon = rng.uniform(-180.0, 180.0)
        pts_sh, sweep_sh = geodesic_arc_points(
            c_lat, wrap_angle_deg(c_lon + dlon), r_m, start_az, end_az, td,
            max_step_deg=5.0, max_sagitta_m=max_sag,
        )
        assert abs(sweep_sh - signed_sweep) < 1e-9
        assert len(pts_sh) == len(pts)
        for (la0, lo0), (las, los) in zip(pts, pts_sh, strict=True):
            assert abs(las - la0) < 1e-9
            assert abs(_ang_diff_deg(los, wrap_angle_deg(lo0 + dlon))) < 1e-9

        # (D) East-West chirality reflection: lon -> -lon, az -> 360 - az, L <-> R
        td_flip = "L" if td == "R" else "R"
        pts_ref, sweep_ref = geodesic_arc_points(
            c_lat,
            wrap_angle_deg(-c_lon),
            r_m,
            wrap_heading_deg(360.0 - start_az),
            wrap_heading_deg(360.0 - end_az),
            td_flip,
            max_step_deg=5.0,
            max_sagitta_m=max_sag,
        )
        assert abs(sweep_ref + signed_sweep) < 1e-9
        assert len(pts_ref) == len(pts)
        for (la0, lo0), (lar, lor) in zip(pts, pts_ref, strict=True):
            assert abs(lar - la0) < 1e-7
            assert abs(_ang_diff_deg(lor, wrap_angle_deg(-lo0))) < 1e-7


def test_geodesic_ray_circle_intersection_properties() -> None:
    """Verify ray-circle intersection finds exact roots at target radius with longitude-shift invariance."""
    rng = random.Random(SEED_ARC + 99)
    for i in range(150):
        c_lat = rng.uniform(-70.0, 70.0)
        c_lon = rng.uniform(-180.0, 180.0)
        r_m = rng.uniform(2.0, 30.0) * METERS_PER_NM
        # Start outside circle and fire straight through center -> guaranteed 2 roots
        az_out = rng.uniform(0.0, 360.0)
        start_dist = r_m + rng.uniform(5_000.0, 50_000.0)
        s_lat, s_lon, back_az = geodesic_direct(c_lat, c_lon, az_out, start_dist)
        fire_az = wrap_heading_deg(back_az + 180.0)

        roots = geodesic_ray_circle_intersection(s_lat, s_lon, fire_az, c_lat, c_lon, r_m)
        assert len(roots) == 2, f"Trial {i}: expected 2 roots, got {len(roots)}"
        assert roots[0][2] < roots[1][2]
        assert abs(roots[0][2] - (start_dist - r_m)) < 0.2
        assert abs(roots[1][2] - (start_dist + r_m)) < 0.2
        for rla, rlo, _ in roots:
            assert abs(geodesic_distance_m(rla, rlo, c_lat, c_lon) - r_m) < 0.05


# ---------------------------------------------------------------------------
# 6. IGRF-14 Geomagnetic Model & MagVar Sign/Round-Trip Properties
# ---------------------------------------------------------------------------


def test_igrf14_global_finiteness_antimeridian_continuity_and_smoothness() -> None:
    """Verify IGRF-14 continuity at ±180°, smoothness in altitude/year, and finite global grid."""
    model = IGRFModel()

    # (A) Global lat/lon grid including near-poles and exact poles
    for lat in (-90.0, -89.9, -75.0, -45.0, -15.0, 0.0, 15.0, 45.0, 75.0, 89.9, 90.0):
        for lon in (-180.0, -120.0, -60.0, 0.0, 60.0, 120.0, 180.0):
            f = model.evaluate(lat, lon, alt_km=1.0, when=2026.5)
            for val in (
                f.declination_deg, f.inclination_deg, f.horizontal_nt,
                f.total_nt, f.north_nt, f.east_nt, f.down_nt,
            ):
                assert math.isfinite(val), f"Non-finite IGRF output at ({lat}, {lon})"
            assert f.total_nt > 10_000.0
            assert f.horizontal_nt >= 0.0
            assert abs(f.total_nt - math.sqrt(f.north_nt**2 + f.east_nt**2 + f.down_nt**2)) < 1e-6
            assert f.quality == DataQuality.DERIVED

    # (B) Exact periodicity / continuity across ±180° antimeridian
    for lat in (-70.0, -35.0, 0.0, 35.0, 65.0):
        f_pos = model.evaluate(lat, 180.0, alt_km=0.0, when=2026.0)
        f_neg = model.evaluate(lat, -180.0, alt_km=0.0, when=2026.0)
        assert abs(_ang_diff_deg(f_pos.declination_deg, f_neg.declination_deg)) < 1e-9
        assert abs(f_pos.total_nt - f_neg.total_nt) < 1e-7

        f_w = model.evaluate(lat, 179.99, alt_km=0.0, when=2026.0)
        f_e = model.evaluate(lat, -179.99, alt_km=0.0, when=2026.0)
        assert abs(_ang_diff_deg(f_w.declination_deg, f_e.declination_deg)) < 0.05
        assert abs(f_w.total_nt - f_e.total_nt) < 50.0

    # (C) Smooth monotonic decay of total field with altitude (0..50 km) & smooth year evolution (2025..2030)
    rng = random.Random(SEED_IGRF)
    for _ in range(50):
        lat, lon = _rand_point(rng, -70.0, 70.0)
        prev_total = None
        prev_decl = None
        for alt_km in (0.0, 5.0, 10.0, 20.0, 35.0, 50.0):
            f = model.evaluate(lat, lon, alt_km=alt_km, when=2026.0)
            if prev_total is not None:
                # Dipole field decays roughly as (Re/r)^3 -> strictly decreases with altitude
                assert f.total_nt < prev_total
                assert abs(_ang_diff_deg(f.declination_deg, prev_decl)) < 1.0
            prev_total = f.total_nt
            prev_decl = f.declination_deg

        # Smooth secular variation across 2025.0..2030.0 (max drift < 1 deg/year away from dip poles)
        prev_y = model.evaluate(lat, lon, alt_km=0.0, when=2025.0)
        for yr in (2026.0, 2027.0, 2028.0, 2029.0, 2030.0):
            cur = model.evaluate(lat, lon, alt_km=0.0, when=yr)
            assert cur.quality == DataQuality.DERIVED
            assert abs(_ang_diff_deg(cur.declination_deg, prev_y.declination_deg)) < 1.5
            prev_y = cur

    # Staleness bounds: < 1900 or > 2030 must be marked STALE
    assert model.evaluate(40.0, -105.0, when=1899.9).quality == DataQuality.STALE
    assert model.evaluate(40.0, -105.0, when=2030.1).quality == DataQuality.STALE


def test_magvar_sign_and_true_magnetic_roundtrip_invariance() -> None:
    """Verify East (+)/West (-) sign convention and exact true <-> magnetic round-trip across 500 trials."""
    rng = random.Random(SEED_IGRF + 1)
    model = IGRFModel()

    for _ in range(500):
        mag_crs = rng.uniform(0.0, 360.0)
        var_deg = rng.uniform(-45.0, 45.0)  # +East, -West

        # Tier 2: LOC_STATION_DECL
        t_loc, mv_loc, src_loc = resolve_course_true(
            mag_crs, False,
            rec_navaid="ITST", rec_navaid_region="K2", rec_navaid_sec="PI", airport_id="KTST",
            localizers={("KTST", "ITST"): {"station_decl_deg": var_deg}},
        )
        assert src_loc == MagVarSource.LOC_STATION_DECL
        assert mv_loc == var_deg
        expected_true = wrap_heading_deg(mag_crs + var_deg)
        assert t_loc is not None and abs(_ang_diff_deg(t_loc, expected_true)) < 1e-9
        # Inverse round-trip: mag = (true - var) % 360
        mag_rt = wrap_heading_deg(t_loc - mv_loc)
        assert abs(_ang_diff_deg(mag_rt, mag_crs)) < 1e-9

        # Tier 1: PUBLISHED_TRUE overrides magnetic variation
        t_pub, mv_pub, src_pub = resolve_course_true(
            expected_true, True,
            rec_navaid="ITST", rec_navaid_region="K2", rec_navaid_sec="PI", airport_id="KTST",
            localizers={("KTST", "ITST"): {"station_decl_deg": var_deg}},
        )
        assert src_pub == MagVarSource.PUBLISHED_TRUE
        assert mv_pub == 0.0
        assert t_pub is not None and abs(_ang_diff_deg(t_pub, expected_true)) < 1e-9

    # Tier 6: IGRF-14 fallback sign check (East in Phoenix +, West in New York -)
    t_phx, mv_phx, src_phx = resolve_course_true(
        90.0, False, ref_lat_deg=33.6883, ref_lon_deg=-112.0826,
        igrf_model=model, airac_epoch_utc=datetime(2026, 2, 1, tzinfo=timezone.utc),
    )
    assert src_phx == MagVarSource.IGRF14_AIRAC_EPOCH
    assert mv_phx is not None and mv_phx > 0.0  # East variation -> True > Mag
    assert t_phx is not None and t_phx > 90.0

    t_jfk, mv_jfk, src_jfk = resolve_course_true(
        90.0, False, ref_lat_deg=40.6399, ref_lon_deg=-73.7787,
        igrf_model=model, airac_epoch_utc=datetime(2026, 2, 1, tzinfo=timezone.utc),
    )
    assert src_jfk == MagVarSource.IGRF14_AIRAC_EPOCH
    assert mv_jfk is not None and mv_jfk < 0.0  # West variation -> True < Mag
    assert t_jfk is not None and t_jfk < 90.0
