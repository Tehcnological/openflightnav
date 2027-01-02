"""WGS84 ellipsoidal geodesics based on Karney (2013), *Algorithms for Geodesics*.

Reference:
    C. F. F. Karney, "Algorithms for geodesics," Journal of Geodesy,
    87(1), 43–55 (2013), doi:10.1007/s00190-012-0578-z.
    (Formulation and series expansions consistent with MIT-licensed GeographicLib.)

Pure Python stdlib implementation (zero native or third-party dependencies)
providing sub-millimeter WGS84 direct/inverse geodesics globally, including
polar, high-latitude, antimeridian, and near-antipodal pairs.
"""

from __future__ import annotations

import math

WGS84_A = 6378137.0
WGS84_F = 1.0 / 298.257223563
WGS84_B = WGS84_A * (1.0 - WGS84_F)
WGS84_F1 = 1.0 - WGS84_F
WGS84_E2 = WGS84_F * (2.0 - WGS84_F)
WGS84_EP2 = WGS84_E2 / (1.0 - WGS84_E2)
WGS84_N = WGS84_F / (2.0 - WGS84_F)
WGS84_C2 = (
    WGS84_A * WGS84_A
    + WGS84_B * WGS84_B
    * (math.atanh(math.sqrt(WGS84_E2)) / math.sqrt(WGS84_E2))
) / 2.0

_TINY = math.sqrt(2.2250738585072014e-308)
_EPS = 2.220446049250313e-16
_TOL0 = _EPS
_TOL1 = 200.0 * _TOL0
_TOL2 = math.sqrt(_TOL0)
_TOLB = _TOL0 * _TOL2
_XTHRESH = 1000.0 * _TOL2

# Precompute A3 and C3 polynomial coefficients in third flattening n (Karney 2013, Eqs. 24-25)
_A3_COEFF = (
    -3.0, 128.0,
    -2.0, -3.0, 64.0,
    -1.0, -3.0, -1.0, 16.0,
    3.0, -1.0, -2.0, 8.0,
    1.0, -1.0, 2.0,
    1.0, 1.0,
)


def _polyval(n_deg: int, p: tuple[float, ...], idx: int, x: float) -> float:
    y = 0.0 if n_deg < 0 else p[idx]
    k = idx
    while n_deg > 0:
        n_deg -= 1
        k += 1
        y = y * x + p[k]
    return y


def _init_a3x(n: float) -> list[float]:
    a3x = [0.0] * 6
    o = 0
    k = 0
    for j in range(5, -1, -1):
        m = min(5 - j, j)
        a3x[k] = _polyval(m, _A3_COEFF, o, n) / _A3_COEFF[o + m + 1]
        k += 1
        o += m + 2
    return a3x


_C3_COEFF = (
    # C3[1], order 5
    3.0, 128.0,
    2.0, 5.0, 128.0,
    -1.0, 3.0, 3.0, 64.0,
    -1.0, 0.0, 1.0, 8.0,
    -1.0, 1.0, 4.0,
    # C3[2], order 4
    5.0, 256.0,
    1.0, 3.0, 128.0,
    -3.0, -2.0, 3.0, 64.0,
    1.0, -3.0, 2.0, 32.0,
    # C3[3], order 3
    7.0, 512.0,
    -10.0, 9.0, 384.0,
    5.0, -9.0, 5.0, 192.0,
    # C3[4], order 2
    7.0, 512.0,
    -14.0, 7.0, 512.0,
    # C3[5], order 1
    21.0, 2560.0,
)


def _init_c3x(n: float) -> list[float]:
    c3x = [0.0] * 15
    o = 0
    k = 0
    for l_idx in range(1, 6):
        for j in range(5, l_idx - 1, -1):
            m = min(5 - j, j)
            c3x[k] = _polyval(m, _C3_COEFF, o, n) / _C3_COEFF[o + m + 1]
            k += 1
            o += m + 2
    return c3x


_A3X = _init_a3x(WGS84_N)
_C3X = _init_c3x(WGS84_N)


def _a1m1f(eps: float) -> float:
    """A1 - 1 (Karney 2013, Eq. 17)."""
    eps2 = eps * eps
    t = (eps2 * (eps2 * (eps2 + 4.0) + 64.0)) / 256.0
    return (t + eps) / (1.0 - eps)


def _c1f(eps: float) -> list[float]:
    """Coefficients C1[1..6] (Karney 2013, Eq. 18)."""
    eps2 = eps * eps
    c = [0.0] * 7
    d = eps
    c[1] = d * (eps2 * (eps2 * (205.0 * eps2 - 432.0) + 768.0) - 1024.0) / 2048.0
    d *= eps
    c[2] = d * (eps2 * (661.0 * eps2 - 1280.0) + 1280.0) / 2048.0  # Wait: exact Eq. 18 below
    # Recompute strictly from Karney (2013) Eq. 18:
    # C1[1] = -1/2*e + 3/16*e^3 - 1/32*e^5
    # C1[2] = -1/16*e^2 + 1/32*e^4 - 9/2048*e^6
    # C1[3] = -1/48*e^3 + 3/256*e^5
    # C1[4] = -5/512*e^4 + 3/512*e^6
    # C1[5] = -7/1280*e^5
    # C1[6] = -7/2048*e^6
    e = eps
    e2 = eps2
    e3 = e2 * e
    e4 = e2 * e2
    e5 = e4 * e
    e6 = e4 * e2
    c[1] = -0.5 * e + (3.0 / 16.0) * e3 - (1.0 / 32.0) * e5
    c[2] = -(1.0 / 16.0) * e2 + (1.0 / 32.0) * e4 - (9.0 / 2048.0) * e6
    c[3] = -(1.0 / 48.0) * e3 + (3.0 / 256.0) * e5
    c[4] = -(5.0 / 512.0) * e4 + (3.0 / 512.0) * e6
    c[5] = -(7.0 / 1280.0) * e5
    c[6] = -(7.0 / 2048.0) * e6
    return c


def _c1pf(eps: float) -> list[float]:
    """Coefficients C1'[1..6] for reverting sigma from tau (Karney 2013, Eq. 21)."""
    e = eps
    e2 = e * e
    e3 = e2 * e
    e4 = e2 * e2
    e5 = e4 * e
    e6 = e4 * e2
    return [
        0.0,
        0.5 * e - (9.0 / 32.0) * e3 + (205.0 / 1536.0) * e5,
        (5.0 / 16.0) * e2 - (37.0 / 96.0) * e4 + (1335.0 / 4096.0) * e6,
        (29.0 / 96.0) * e3 - (75.0 / 128.0) * e5,
        (539.0 / 1536.0) * e4 - (2391.0 / 2560.0) * e6,
        (3467.0 / 7680.0) * e5,
        (38081.0 / 61440.0) * e6,
    ]


def _a2m1f(eps: float) -> float:
    """A2 - 1 (Karney 2013, Eq. 42)."""
    e2 = eps * eps
    t = (e2 * (e2 * (-25.0 * e2 - 12.0) - 64.0)) / 256.0
    return (t - eps) / (1.0 + eps)


def _c2f(eps: float) -> list[float]:
    """Coefficients C2[1..6] (Karney 2013, Eq. 43)."""
    e = eps
    e2 = e * e
    e3 = e2 * e
    e4 = e2 * e2
    e5 = e4 * e
    e6 = e4 * e2
    return [
        0.0,
        0.5 * e + (1.0 / 16.0) * e3 + (1.0 / 32.0) * e5,
        (3.0 / 16.0) * e2 + (1.0 / 32.0) * e4 + (9.0 / 2048.0) * e6,
        (5.0 / 48.0) * e3 + (5.0 / 256.0) * e5,
        (35.0 / 512.0) * e4 + (7.0 / 512.0) * e6,
        (63.0 / 1280.0) * e5,
        (77.0 / 2048.0) * e6,
    ]


def _a3f(eps: float) -> float:
    """Evaluate A3(eps) via Horner's method."""
    y = 0.0
    for c in _A3X:
        y = y * eps + c
    return y


def _c3f(eps: float) -> list[float]:
    """Evaluate C3[1..5](eps)."""
    c = [0.0] * 6
    mult = 1.0
    o = 0
    for l_idx in range(1, 6):
        m = 5 - l_idx
        mult *= eps
        y = 0.0
        for _ in range(m + 1):
            y = y * eps + _C3X[o]
            o += 1
        c[l_idx] = mult * y
    return c


def _sin_cos_series_6(sinx: float, cosx: float, c1: float, c2: float, c3: float, c4: float, c5: float, c6: float) -> float:
    """Allocation-free Clenshaw summation for sum_{k=1..6} c_k * sin(2*k*x)."""
    ar = 2.0 * (cosx - sinx) * (cosx + sinx)
    y0 = c6
    y1 = ar * y0 + c5
    y0 = ar * y1 - y0 + c4
    y1 = ar * y0 - y1 + c3
    y0 = ar * y1 - y0 + c2
    y1 = ar * y0 - y1 + c1
    return 2.0 * sinx * cosx * y1


def _sin_cos_series_5(sinx: float, cosx: float, c1: float, c2: float, c3: float, c4: float, c5: float) -> float:
    """Allocation-free Clenshaw summation for sum_{k=1..5} c_k * sin(2*k*x)."""
    ar = 2.0 * (cosx - sinx) * (cosx + sinx)
    y0 = c5
    y1 = ar * y0 + c4
    y0 = ar * y1 - y0 + c3
    y1 = ar * y0 - y1 + c2
    y0 = ar * y1 - y0 + c1
    return 2.0 * sinx * cosx * y0


def _sin_cos_series(sinp: bool, sinx: float, cosx: float, c: list[float]) -> float:
    """Clenshaw summation for sum_{k=1..n} c[k] * sin(2*k*x) (or cos((2*k-1)*x))."""
    k = len(c) - 1
    ar = 2.0 * (cosx - sinx) * (cosx + sinx)  # 2 * cos(2x)
    y0 = 0.0
    y1 = 0.0
    if k & 1:
        y0 = c[k]
        k -= 1
    while k > 0:
        y1 = ar * y0 - y1 + c[k]
        y0 = ar * y1 - y0 + c[k - 1]
        k -= 2
    if sinp:
        return 2.0 * sinx * cosx * y0
    return cosx * (y0 - y1)


def _norm2(x: float, y: float) -> tuple[float, float]:
    r = math.hypot(x, y)
    if r == 0.0:
        return 0.0, 1.0
    return x / r, y / r


def _ang_normalize(x: float) -> float:
    """Wrap angle in degrees to (-180, 180]."""
    y = math.remainder(x, 360.0)
    return 180.0 if y == -180.0 else y


def _ang_diff(x: float, y: float) -> float:
    """Compute y - x wrapped to (-180, 180]."""
    d = _ang_normalize(_ang_normalize(y) - _ang_normalize(x))
    return 180.0 if d == -180.0 else d


def _sind_cosd(deg: float) -> tuple[float, float]:
    """Exact-quadrant sine and cosine for angle in degrees."""
    r = math.remainder(deg, 360.0)
    q = round(r / 90.0)
    r -= 90.0 * q
    rad = math.radians(r)
    s = math.sin(rad)
    c = math.cos(rad)
    q &= 3
    if q == 0:
        return s, c
    if q == 1:
        return c, -s
    if q == 2:
        return -s, -c
    return -c, s


def _atan2d(y: float, x: float) -> float:
    """Exact-quadrant atan2 in degrees in (-180, 180]."""
    if abs(y) > abs(x):
        q = 2
        x, y = y, x
    else:
        q = 0
    if x < 0.0:
        q += 1
        x = -x
    ang = math.degrees(math.atan2(y, x))
    if q == 1:
        ang = (180.0 if y >= 0.0 else -180.0) - ang
    elif q == 2:
        ang = 90.0 - ang
    elif q == 3:
        ang = -90.0 + ang
    return ang


def _astroid(x: float, y: float) -> float:
    """Solve k^4 + 2*k^3 - (x^2 + y^2 - 1)*k^2 - 2*y^2*k - y^2 = 0 for positive root k (Karney 2013, §5)."""
    p = x * x
    q = y * y
    r = (p + q - 1.0) / 6.0
    if not (q == 0.0 and r <= 0.0):
        s = p * q / 4.0
        r2 = r * r
        r3 = r * r2
        disc = s * (s + 2.0 * r3)
        u = r
        if disc >= 0.0:
            t3 = s + r3
            t3 += -math.sqrt(disc) if t3 < 0.0 else math.sqrt(disc)
            t = math.copysign(abs(t3) ** (1.0 / 3.0), t3)
            u += t + (r2 / t if t != 0.0 else 0.0)
        else:
            ang = math.atan2(math.sqrt(-disc), -(s + r3))
            u += 2.0 * r * math.cos(ang / 3.0)
        v = math.sqrt(u * u + q)
        uv = q / (v - u) if u < 0.0 else u + v
        w = (uv - q) / (2.0 * v)
        return uv / (math.sqrt(uv + w * w) + w)
    return 0.0


def geodesic_direct_wgs84(
    lat1_deg: float, lon1_deg: float, az1_deg: float, dist_m: float
) -> tuple[float, float, float]:
    """WGS84 ellipsoidal direct geodesic problem (Karney 2013).

    Args:
        lat1_deg: Start latitude in degrees [-90, 90].
        lon1_deg: Start longitude in degrees.
        az1_deg: Initial forward azimuth in degrees clockwise from true North.
        dist_m: Geodesic distance in meters (may be negative or zero).

    Returns:
        (lat2_deg, lon2_deg, az2_deg) with lon2 in (-180, 180] and az2 in [0, 360).
    """
    lat1_f = float(lat1_deg)
    lon1 = float(lon1_deg)
    az1_f = float(az1_deg)
    s12 = float(dist_m)
    if not (math.isfinite(lat1_f) and math.isfinite(lon1) and math.isfinite(az1_f) and math.isfinite(s12)):
        raise ValueError(
            f"geodesic_direct_wgs84 requires finite inputs, got lat1={lat1_deg!r}, lon1={lon1_deg!r}, "
            f"az1={az1_deg!r}, dist_m={dist_m!r}"
        )
    lat1 = max(-90.0, min(90.0, lat1_f))
    az1 = _ang_normalize(az1_f)

    if s12 == 0.0:
        return lat1, _ang_normalize(lon1), az1 % 360.0

    salp1, calp1 = _sind_cosd(az1)
    sbet1, cbet1 = _sind_cosd(lat1)
    sbet1 *= WGS84_F1
    sbet1, cbet1 = _norm2(sbet1, cbet1)
    cbet1 = max(_TINY, cbet1)

    # Geodesic equatorial azimuth alpha0
    salp0 = salp1 * cbet1
    calp0 = math.hypot(calp1, salp1 * sbet1)

    # Starting arc length sigma1 and longitude omega1 on auxiliary sphere
    ssig1 = sbet1
    somg1 = salp0 * sbet1
    csig1 = comg1 = calp1 * cbet1 if (sbet1 != 0.0 or calp1 != 0.0) else 1.0
    ssig1, csig1 = _norm2(ssig1, csig1)

    k2 = calp0 * calp0 * WGS84_EP2
    eps = k2 / (2.0 * (1.0 + math.sqrt(1.0 + k2)) + k2)
    e = eps
    e2 = e * e
    e3 = e2 * e
    e4 = e2 * e2
    e5 = e4 * e
    e6 = e4 * e2
    a1m1 = ((e2 * (e2 * (e2 + 4.0) + 64.0)) / 256.0 + e) / (1.0 - e)

    c1_1 = -0.5 * e + 0.1875 * e3 - 0.03125 * e5
    c1_2 = -0.0625 * e2 + 0.03125 * e4 - (9.0 / 2048.0) * e6
    c1_3 = -(1.0 / 48.0) * e3 + (3.0 / 256.0) * e5
    c1_4 = -(5.0 / 512.0) * e4 + (3.0 / 512.0) * e6
    c1_5 = -(7.0 / 1280.0) * e5
    c1_6 = -(7.0 / 2048.0) * e6

    c1p_1 = 0.5 * e - (9.0 / 32.0) * e3 + (205.0 / 1536.0) * e5
    c1p_2 = 0.3125 * e2 - (37.0 / 96.0) * e4 + (1335.0 / 4096.0) * e6
    c1p_3 = (29.0 / 96.0) * e3 - (75.0 / 128.0) * e5
    c1p_4 = (539.0 / 1536.0) * e4 - (2391.0 / 2560.0) * e6
    c1p_5 = (3467.0 / 7680.0) * e5
    c1p_6 = (38081.0 / 61440.0) * e6

    a3c = -WGS84_F * salp0 * _a3f(e)
    c3x = _C3X
    c3_1 = e * ((((c3x[0] * e + c3x[1]) * e + c3x[2]) * e + c3x[3]) * e + c3x[4])
    c3_2 = e2 * (((c3x[5] * e + c3x[6]) * e + c3x[7]) * e + c3x[8])
    c3_3 = e3 * ((c3x[9] * e + c3x[10]) * e + c3x[11])
    c3_4 = e4 * (c3x[12] * e + c3x[13])
    c3_5 = e5 * c3x[14]

    b11 = _sin_cos_series_6(ssig1, csig1, c1_1, c1_2, c1_3, c1_4, c1_5, c1_6)
    s_b11 = math.sin(b11)
    c_b11 = math.cos(b11)
    stau1 = ssig1 * c_b11 + csig1 * s_b11
    ctau1 = csig1 * c_b11 - ssig1 * s_b11

    tau12 = s12 / (WGS84_B * (1.0 + a1m1))
    s_t12 = math.sin(tau12)
    c_t12 = math.cos(tau12)
    b12 = -_sin_cos_series_6(
        stau1 * c_t12 + ctau1 * s_t12,
        ctau1 * c_t12 - stau1 * s_t12,
        c1p_1, c1p_2, c1p_3, c1p_4, c1p_5, c1p_6,
    )
    sig12 = tau12 - (b12 - b11)
    ssig12 = math.sin(sig12)
    csig12 = math.cos(sig12)

    ssig2 = ssig1 * csig12 + csig1 * ssig12
    csig2 = csig1 * csig12 - ssig1 * ssig12

    sbet2 = calp0 * ssig2
    cbet2 = math.hypot(salp0, calp0 * csig2)
    if cbet2 == 0.0:
        cbet2 = csig2 = _TINY
    somg2 = salp0 * ssig2
    comg2 = csig2

    salp2 = salp0
    calp2 = calp0 * csig2

    lat2 = _atan2d(sbet2, WGS84_F1 * cbet2)
    # Spherical longitude difference on auxiliary sphere
    omg12 = math.atan2(somg2 * comg1 - comg2 * somg1, comg2 * comg1 + somg2 * somg1)
    # Handle multiple wraps for very long distances (> pi)
    if abs(sig12) > 0.5 * math.pi:
        omg12_approx = math.atan2(somg2, comg2) - math.atan2(somg1, comg1)
        if salp0 != 0.0:
            est = sig12 * math.copysign(1.0, salp0)
            k_wrap = round((est - omg12) / (2.0 * math.pi))
            omg12 += 2.0 * math.pi * k_wrap
        else:
            omg12 = omg12_approx

    b31 = _sin_cos_series_5(ssig1, csig1, c3_1, c3_2, c3_3, c3_4, c3_5)
    b32 = _sin_cos_series_5(ssig2, csig2, c3_1, c3_2, c3_3, c3_4, c3_5)
    lam12 = omg12 + a3c * (sig12 + (b32 - b31))
    lon2 = _ang_normalize(lon1 + math.degrees(lam12))
    az2 = _atan2d(salp2, calp2) % 360.0
    return lat2, lon2, az2


def _lengths(
    eps: float,
    sig12: float,
    ssig1: float,
    csig1: float,
    dn1: float,
    ssig2: float,
    csig2: float,
    dn2: float,
    cbet1: float,
    cbet2: float,
    c1a: list[float],
    c2a: list[float],
) -> tuple[float, float]:
    """Return (s12_b, m12_b) scaled by 1/b (Karney 2013, Eqs. 37-43)."""
    a1m1 = _a1m1f(eps)
    ab1 = (1.0 + a1m1) * (_sin_cos_series(True, ssig2, csig2, c1a) - _sin_cos_series(True, ssig1, csig1, c1a))
    a2m1 = _a2m1f(eps)
    ab2 = (1.0 + a2m1) * (_sin_cos_series(True, ssig2, csig2, c2a) - _sin_cos_series(True, ssig1, csig1, c2a))
    m0x = a1m1 - a2m1
    j12 = m0x * sig12 + (ab1 - ab2)
    m12b = dn2 * (csig1 * ssig2) - dn1 * (ssig1 * csig2) - csig1 * csig2 * j12
    s12b = (1.0 + a1m1) * sig12 + ab1
    return s12b, m12b


def _lambda12(
    sbet1: float,
    cbet1: float,
    dn1: float,
    sbet2: float,
    cbet2: float,
    dn2: float,
    salp1: float,
    calp1: float,
    slam120: float,
    clam120: float,
) -> tuple[float, float, float, float, float, float, float, float, float, float]:
    """Evaluate lambda12(alpha1) and d(lambda12)/d(alpha1) for Karney inverse Newton step."""
    if sbet1 == 0.0 and calp1 == 0.0:
        calp1 = -_TINY

    salp0 = salp1 * cbet1
    calp0 = math.hypot(calp1, salp1 * sbet1)

    ssig1 = sbet1
    somg1 = salp0 * sbet1
    csig1 = comg1 = calp1 * cbet1
    ssig1, csig1 = _norm2(ssig1, csig1)

    salp2 = salp0 / cbet2 if cbet2 != cbet1 else salp1
    if cbet2 != cbet1 or abs(sbet2) != -sbet1:
        num = (
            (cbet2 - cbet1) * (cbet2 + cbet1)
            if cbet1 < -sbet1
            else (sbet1 - sbet2) * (sbet1 + sbet2)
        )
        calp2 = math.sqrt(max(0.0, (calp1 * cbet1) ** 2 + num)) / cbet2
    else:
        calp2 = abs(calp1)

    ssig2 = sbet2
    somg2 = salp0 * sbet2
    csig2 = comg2 = calp2 * cbet2
    ssig2, csig2 = _norm2(ssig2, csig2)

    sig12 = math.atan2(
        max(0.0, csig1 * ssig2 - ssig1 * csig2),
        csig1 * csig2 + ssig1 * ssig2,
    )
    somg12 = max(0.0, comg1 * somg2 - somg1 * comg2)
    comg12 = comg1 * comg2 + somg1 * somg2
    eta = math.atan2(
        somg12 * clam120 - comg12 * slam120,
        comg12 * clam120 + somg12 * slam120,
    )

    k2 = calp0 * calp0 * WGS84_EP2
    eps = k2 / (2.0 * (1.0 + math.sqrt(1.0 + k2)) + k2)
    c3a = _c3f(eps)
    b312 = _sin_cos_series(True, ssig2, csig2, c3a) - _sin_cos_series(True, ssig1, csig1, c3a)
    domg12 = -WGS84_F * _a3f(eps) * salp0 * (sig12 + b312)
    lam12_diff = eta + domg12

    if calp2 == 0.0:
        dlam12 = -2.0 * WGS84_F1 * dn1 / sbet1
    else:
        c1a = _c1f(eps)
        c2a = _c2f(eps)
        _, m12b = _lengths(eps, sig12, ssig1, csig1, dn1, ssig2, csig2, dn2, cbet1, cbet2, c1a, c2a)
        dlam12 = WGS84_F1 * m12b / (calp2 * cbet2)

    return lam12_diff, salp2, calp2, sig12, ssig1, csig1, ssig2, csig2, eps, dlam12


def geodesic_inverse_wgs84(
    lat1_deg: float, lon1_deg: float, lat2_deg: float, lon2_deg: float
) -> tuple[float, float, float]:
    """WGS84 ellipsoidal inverse geodesic problem (Karney 2013).

    Args:
        lat1_deg, lon1_deg: Start point in degrees.
        lat2_deg, lon2_deg: End point in degrees.

    Returns:
        (dist_m, az1_deg, az2_deg) where az1_deg is initial forward azimuth [0, 360)
        and az2_deg is final forward azimuth [0, 360).
    """
    lat1_f = float(lat1_deg)
    lon1_f = float(lon1_deg)
    lat2_f = float(lat2_deg)
    lon2_f = float(lon2_deg)
    if not (math.isfinite(lat1_f) and math.isfinite(lon1_f) and math.isfinite(lat2_f) and math.isfinite(lon2_f)):
        raise ValueError(
            f"geodesic_inverse_wgs84 requires finite inputs, got ({lat1_deg!r}, {lon1_deg!r}) -> "
            f"({lat2_deg!r}, {lon2_deg!r})"
        )
    lat1 = max(-90.0, min(90.0, lat1_f))
    lat2 = max(-90.0, min(90.0, lat2_f))
    lon12 = _ang_diff(lon1_f, lon2_f)

    lonsign = 1 if lon12 >= 0.0 else -1
    lon12 = lonsign * lon12
    lon12s = 180.0 - lon12

    # Canonicalize: |lat1| >= |lat2|, lat1 <= 0, 0 <= lon12 <= 180
    swapp = 1
    if abs(lat1) < abs(lat2):
        swapp = -1
        lat1, lat2 = lat2, lat1
    latsign = 1
    if lat1 > 0.0:
        latsign = -1
        lat1, lat2 = -lat1, -lat2

    # Exact coincident points
    if lat1 == lat2 and lon12 == 0.0:
        return 0.0, 0.0, 0.0

    # Reduced latitudes
    sbet1, cbet1 = _sind_cosd(lat1)
    sbet1 *= WGS84_F1
    sbet1, cbet1 = _norm2(sbet1, cbet1)
    cbet1 = max(_TINY, cbet1)

    sbet2, cbet2 = _sind_cosd(lat2)
    sbet2 *= WGS84_F1
    sbet2, cbet2 = _norm2(sbet2, cbet2)
    cbet2 = max(_TINY, cbet2)

    if cbet1 < -sbet1:
        if cbet2 == cbet1:
            sbet2 = math.copysign(sbet1, sbet2)
    else:
        if abs(sbet2) == -sbet1:
            cbet2 = cbet1

    dn1 = math.sqrt(1.0 + WGS84_EP2 * sbet1 * sbet1)
    dn2 = math.sqrt(1.0 + WGS84_EP2 * sbet2 * sbet2)

    lam12 = math.radians(lon12)
    slam12, clam12 = _sind_cosd(lon12)
    if lon12 > 90.0:
        slam12, clam12 = _sind_cosd(lon12s)
        clam12 = -clam12

    # 1. Meridional or polar special case (lon12 == 0 or 180 or lat1 == -90)
    meridian = (lat1 == -90.0 or slam12 == 0.0)
    if meridian:
        calp1, salp1 = clam12, slam12
        calp2, salp2 = 1.0, 0.0
        ssig1, csig1 = sbet1, calp1 * cbet1
        ssig2, csig2 = sbet2, calp2 * cbet2
        sig12 = math.atan2(
            max(0.0, csig1 * ssig2 - ssig1 * csig2),
            csig1 * csig2 + ssig1 * ssig2,
        )
        # Check whether meridian is actually the shortest path (near antipodal)
        eps = WGS84_N  # exact for calp0 = 1: k2 = ep2 -> eps = n
        c1a = _c1f(eps)
        c2a = _c2f(eps)
        s12b, m12b = _lengths(eps, sig12, ssig1, csig1, dn1, ssig2, csig2, dn2, cbet1, cbet2, c1a, c2a)
        if sig12 < 1.0 or m12b >= 0.0:
            if sig12 < 3.0 * _TINY:
                s12b = 0.0
            s12x = WGS84_B * s12b
            return _finish_inverse(s12x, salp1, calp1, salp2, calp2, swapp, latsign, lonsign)
        # Otherwise fall through to general antipodal solver!

    # 2. Equatorial special case (sbet1 == 0 and sbet2 == 0)
    if sbet1 == 0.0 and sbet2 == 0.0 and lam12 <= (1.0 - WGS84_F) * math.pi:
        calp1 = calp2 = 0.0
        salp1 = salp2 = 1.0
        s12x = WGS84_A * lam12
        return _finish_inverse(s12x, salp1, calp1, salp2, calp2, swapp, latsign, lonsign)

    # 3. General case: compute accurate starting guess (Karney 2013, §5)
    if sbet1 == 0.0 and sbet2 == 0.0:
        # Antipodal equatorial
        salp1 = 0.0
        calp1 = 1.0
        # Small perturbation off meridian
        x = (math.pi - lam12) / (WGS84_F * math.pi)
        salp1 = max(0.0, min(1.0, math.sqrt(max(0.0, 1.0 - x * x))))
        calp1 = -math.sqrt(max(0.0, 1.0 - salp1 * salp1))
    else:
        # Spherical approximation
        somg12 = slam12
        comg12 = clam12

        # Near-antipodal starting guess via Karney astroid (Karney 2013, Eq. 55-58)
        lamscale = WGS84_F * cbet1 * _a3f(WGS84_N) * math.pi
        betscale = lamscale * cbet1
        x = (lam12 - math.pi) / lamscale if (sbet1 + sbet2 == 0.0 and lon12 > 90.0) else -(math.pi - lam12) / lamscale
        y = (sbet1 + sbet2) / betscale if betscale > 0.0 else 0.0

        if lon12 > 90.0 and (sbet1 + sbet2) > -0.1 and (math.pi - lam12) < 2.0 * lamscale:
            # Antipodal region
            if y > -_TOL1 and x > -1.0 - _XTHRESH:
                salp1 = min(1.0, -x)
                calp1 = -math.sqrt(max(0.0, 1.0 - salp1 * salp1))
            else:
                k = _astroid(x, y)
                omg12a = lamscale * (-x * k / (1.0 + k) if True else 0.0)
                somg12_a = math.sin(omg12a)
                comg12_a = -math.cos(omg12a)
                salp1 = cbet2 * somg12_a
                calp1 = (sbet1 - sbet2) * cbet2 * comg12_a - cbet1 * sbet2 * (1.0 - comg12_a)
                if salp1 == 0.0 and calp1 == 0.0:
                    salp1, calp1 = 1.0, 0.0
                else:
                    salp1, calp1 = _norm2(salp1, calp1)
                if calp1 > 0.0:
                    calp1 = -calp1
        else:
            # Standard spherical azimuth starting guess
            salp1 = cbet2 * somg12
            if comg12 >= 0.0:
                calp1 = (
                    (cbet1 * sbet2 - sbet1 * cbet2)
                    + sbet1 * cbet2 * (somg12 * somg12 / (1.0 + comg12))
                )
            else:
                calp1 = cbet1 * sbet2 - sbet1 * cbet2 * comg12
            if salp1 == 0.0 and calp1 == 0.0:
                salp1, calp1 = 1.0, 0.0
            else:
                salp1, calp1 = _norm2(salp1, calp1)

    # 4. Bracketed Newton-Raphson iteration on alpha1 (Karney 2013, §5)
    salp1a, calp1a = _TINY, 1.0
    salp1b, calp1b = _TINY, -1.0
    tripn = False
    tripb = False
    salp2 = calp2 = sig12 = ssig1 = csig1 = ssig2 = csig2 = eps = 0.0

    for _ in range(50):
        v, salp2, calp2, sig12, ssig1, csig1, ssig2, csig2, eps, dv = _lambda12(
            sbet1, cbet1, dn1, sbet2, cbet2, dn2, salp1, calp1, slam12, clam12
        )
        if tripb or abs(v) <= (8.0 if tripn else 1.0) * _TOL0:
            break
        # Update bracket
        if v > 0.0 and (calp1 / salp1 > calp1b / salp1b if salp1 > 0.0 else False):
            salp1b, calp1b = salp1, calp1
        elif v < 0.0 and (calp1 / salp1 < calp1a / salp1a if salp1 > 0.0 else False):
            salp1a, calp1a = salp1, calp1

        if dv > 0.0:
            dalp1 = -v / dv
            sdalp1 = math.sin(dalp1)
            cdalp1 = math.cos(dalp1)
            nsalp1 = salp1 * cdalp1 + calp1 * sdalp1
            if nsalp1 > 0.0 and abs(dalp1) < math.pi:
                calp1 = calp1 * cdalp1 - salp1 * sdalp1
                salp1 = nsalp1
                salp1, calp1 = _norm2(salp1, calp1)
                tripn = abs(v) <= 16.0 * _TOL0
                continue

        # Fallback bisection step inside bracket
        salp1 = 0.5 * (salp1a + salp1b)
        calp1 = 0.5 * (calp1a + calp1b)
        salp1, calp1 = _norm2(salp1, calp1)
        tripn = False
        tripb = (
            abs(salp1a - salp1) + (calp1a - calp1) < _TOLB
            or abs(salp1 - salp1b) + (calp1 - calp1b) < _TOLB
        )

    c1a = _c1f(eps)
    c2a = _c2f(eps)
    s12b, _ = _lengths(eps, sig12, ssig1, csig1, dn1, ssig2, csig2, dn2, cbet1, cbet2, c1a, c2a)
    s12x = WGS84_B * s12b
    return _finish_inverse(s12x, salp1, calp1, salp2, calp2, swapp, latsign, lonsign)


def _finish_inverse(
    dist_m: float,
    salp1: float,
    calp1: float,
    salp2: float,
    calp2: float,
    swapp: int,
    latsign: int,
    lonsign: int,
) -> tuple[float, float, float]:
    if swapp < 0:
        salp1, salp2 = salp2, salp1
        calp1, calp2 = calp2, calp1
    salp1 *= lonsign
    calp1 *= swapp * latsign
    salp2 *= lonsign
    calp2 *= swapp * latsign
    az1 = _atan2d(salp1, calp1) % 360.0
    az2 = _atan2d(salp2, calp2) % 360.0
    return max(0.0, dist_m), az1, az2
