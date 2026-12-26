"""Public-domain IAGA IGRF-14 geomagnetic spherical harmonic model (1900-2030).

Uses official IAGA Working Group V-MOD IGRF-14 coefficients bundled in
`openflightnav/data/igrf14coeffs.txt` (degree N=13 main field, N=8 secular variation).
Pure Python standard library implementation with zero binary dependencies.

Scientific accuracy caveat:
  Exact numerical agreement with IAGA IGRF-14 reference implementations verifies
  mathematical implementation fidelity only; it does NOT equal real-world local
  magnetic field accuracy. IGRF models Earth's large-scale core field and omits
  local crustal magnetic anomalies, space-weather/ionospheric disturbances, and
  aircraft magnetic compass deviation.
"""

from __future__ import annotations

import math
from datetime import date, datetime
from importlib import resources
from pathlib import Path

from openflightnav.types import DataQuality, MagneticField

_RE_KM = 6371.2
_WGS84_A_KM = 6378.137
_WGS84_B_KM = 6356.752314245


def date_to_decimal_year(dt: datetime | date) -> float:
    """Convert UTC datetime or date to fractional decimal year."""
    d = dt.date() if isinstance(dt, datetime) else dt
    year_start = date(d.year, 1, 1)
    next_year = date(d.year + 1, 1, 1)
    return d.year + (d - year_start).days / (next_year - year_start).days


class IGRFModel:
    """IAGA IGRF-14 spherical harmonic geomagnetic model."""

    def __init__(self, coeff_path: str | Path | None = None) -> None:
        if coeff_path is None:
            raw = resources.files("openflightnav.data").joinpath("igrf14coeffs.txt").read_text(
                encoding="utf-8"
            )
            self.source_name = "bundled:igrf14coeffs.txt"
        else:
            raw = Path(coeff_path).read_text(encoding="utf-8")
            self.source_name = str(coeff_path)

        self.epochs: list[float] = []
        self.g: dict[tuple[int, int], list[float]] = {}
        self.h: dict[tuple[int, int], list[float]] = {}
        self.dg: dict[tuple[int, int], float] = {}
        self.dh: dict[tuple[int, int], float] = {}
        self.max_n = 13
        self._parse_coeffs(raw)

    def _parse_coeffs(self, text: str) -> None:
        header_parsed = False
        for line in text.splitlines():
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            parts = s.split()
            if parts[0] == "g/h" and parts[1] == "n":
                # Header columns: g/h n m 1900.0 ... 2025.0 2025-30
                self.epochs = [float(x) for x in parts[3:-1]]
                header_parsed = True
                continue
            if not header_parsed or parts[0] not in ("g", "h"):
                continue
            kind = parts[0]
            n = int(parts[1])
            m = int(parts[2])
            vals = [float(x) for x in parts[3:-1]]
            sv = float(parts[-1])
            if kind == "g":
                self.g[(n, m)] = vals
                self.dg[(n, m)] = sv
            else:
                self.h[(n, m)] = vals
                self.dh[(n, m)] = sv
        if not self.epochs:
            raise ValueError("Failed to parse IGRF-14 header epochs.")

    def coefficients_for_year(
        self, decimal_year: float
    ) -> tuple[dict[tuple[int, int], float], dict[tuple[int, int], float], DataQuality]:
        """Interpolate or extrapolate (g, h) Gauss coefficients for `decimal_year`."""
        first_ep = self.epochs[0]
        last_ep = self.epochs[-1]
        g_out: dict[tuple[int, int], float] = {}
        h_out: dict[tuple[int, int], float] = {}

        if decimal_year >= last_ep:
            dt = decimal_year - last_ep
            quality = DataQuality.DERIVED if decimal_year <= last_ep + 5.0 else DataQuality.STALE
            for k, vals in self.g.items():
                g_out[k] = vals[-1] + self.dg.get(k, 0.0) * dt
            for k, vals in self.h.items():
                h_out[k] = vals[-1] + self.dh.get(k, 0.0) * dt
            return g_out, h_out, quality

        if decimal_year < first_ep:
            return (
                {k: v[0] for k, v in self.g.items()},
                {k: v[0] for k, v in self.h.items()},
                DataQuality.STALE,
            )

        # Piecewise linear interpolation between consecutive 5-year epochs
        idx = 0
        for i in range(len(self.epochs) - 1):
            if self.epochs[i] <= decimal_year < self.epochs[i + 1]:
                idx = i
                break
        t0, t1 = self.epochs[idx], self.epochs[idx + 1]
        w = (decimal_year - t0) / (t1 - t0)
        for k, vals in self.g.items():
            g_out[k] = vals[idx] + w * (vals[idx + 1] - vals[idx])
        for k, vals in self.h.items():
            h_out[k] = vals[idx] + w * (vals[idx + 1] - vals[idx])
        return g_out, h_out, DataQuality.DERIVED

    def evaluate(
        self,
        lat_deg: float,
        lon_deg: float,
        alt_km: float = 0.0,
        when: datetime | date | float = 2026.0,
    ) -> MagneticField:
        """Evaluate WGS84 geomagnetic field vector and declination (East positive)."""
        dec_year = (
            float(when) if isinstance(when, (int, float)) else date_to_decimal_year(when)
        )
        g_c, h_c, quality = self.coefficients_for_year(dec_year)

        # Avoid exact pole singularity
        lat_clamped = max(-89.999, min(89.999, lat_deg))
        phi_g = math.radians(lat_clamped)
        lam = math.radians(lon_deg)

        # WGS84 geodetic -> geocentric (r_km, colatitude theta)
        sin_p = math.sin(phi_g)
        cos_p = math.cos(phi_g)
        a2 = _WGS84_A_KM * _WGS84_A_KM
        b2 = _WGS84_B_KM * _WGS84_B_KM
        rho = math.sqrt(a2 * cos_p * cos_p + b2 * sin_p * sin_p)
        r = math.sqrt(
            alt_km * alt_km
            + 2.0 * alt_km * rho
            + (a2 * a2 * cos_p * cos_p + b2 * b2 * sin_p * sin_p) / (rho * rho)
        )
        cd = (alt_km + rho) / r
        sd = (a2 - b2) / rho * cos_p * sin_p / r
        sin_theta = cos_p * cd + sin_p * sd  # colatitude sin(theta) = cos(phi_c)
        cos_theta = sin_p * cd - cos_p * sd  # colatitude cos(theta) = sin(phi_c)

        nmax = self.max_n
        # Schmidt quasi-normalized associated Legendre functions P[n][m] and dP/dtheta
        p = [[0.0] * (nmax + 1) for _ in range(nmax + 1)]
        dp = [[0.0] * (nmax + 1) for _ in range(nmax + 1)]
        p[0][0] = 1.0

        for n in range(1, nmax + 1):
            for m in range(0, n + 1):
                if n == m:
                    p[n][m] = sin_theta * p[n - 1][m - 1]
                    dp[n][m] = sin_theta * dp[n - 1][m - 1] + cos_theta * p[n - 1][m - 1]
                elif n == 1 and m == 0:
                    p[n][m] = cos_theta * p[n - 1][m]
                    dp[n][m] = cos_theta * dp[n - 1][m] - sin_theta * p[n - 1][m]
                else:
                    k_nm = ((n - 1) ** 2 - m * m) / ((2 * n - 1) * (2 * n - 3))
                    p[n][m] = cos_theta * p[n - 1][m] - k_nm * p[n - 2][m]
                    dp[n][m] = (
                        cos_theta * dp[n - 1][m]
                        - sin_theta * p[n - 1][m]
                        - k_nm * dp[n - 2][m]
                    )

        # Convert Gauss normalization to Schmidt quasi-normalization
        schmidt = [[1.0] * (nmax + 1) for _ in range(nmax + 1)]
        for n in range(1, nmax + 1):
            schmidt[n][0] = schmidt[n - 1][0] * (2 * n - 1) / n
            for m in range(1, n + 1):
                factor = 2.0 if m == 1 else 1.0
                schmidt[n][m] = schmidt[n][m - 1] * math.sqrt(
                    factor * (n - m + 1) / (n + m)
                )

        cos_m = [math.cos(m * lam) for m in range(nmax + 1)]
        sin_m = [math.sin(m * lam) for m in range(nmax + 1)]

        br = 0.0
        btheta = 0.0
        bphi = 0.0
        ar = _RE_KM / r
        ar_pow = ar * ar

        for n in range(1, nmax + 1):
            ar_pow *= ar  # (Re/r)^(n+2)
            for m in range(0, n + 1):
                s_nm = schmidt[n][m]
                g_nm = g_c.get((n, m), 0.0)
                h_nm = h_c.get((n, m), 0.0)
                term = g_nm * cos_m[m] + h_nm * sin_m[m]
                dterm = -g_nm * sin_m[m] + h_nm * cos_m[m]
                p_nm = p[n][m] * s_nm
                dp_nm = dp[n][m] * s_nm

                br += (n + 1) * ar_pow * term * p_nm
                btheta -= ar_pow * term * dp_nm
                if m > 0:
                    bphi -= ar_pow * m * dterm * p_nm / max(1e-9, sin_theta)

        # Geocentric -> geodetic North (X), East (Y), Down (Z)
        x_geo = -btheta * cd - br * sd
        y_geo = bphi
        z_geo = btheta * sd - br * cd

        h_horiz = math.hypot(x_geo, y_geo)
        f_total = math.sqrt(h_horiz * h_horiz + z_geo * z_geo)
        decl_deg = math.degrees(math.atan2(y_geo, x_geo))
        incl_deg = math.degrees(math.atan2(z_geo, h_horiz))

        return MagneticField(
            lat_deg=lat_deg,
            lon_deg=lon_deg,
            alt_km=alt_km,
            decimal_year=round(dec_year, 4),
            declination_deg=decl_deg,
            inclination_deg=incl_deg,
            horizontal_nt=h_horiz,
            total_nt=f_total,
            north_nt=x_geo,
            east_nt=y_geo,
            down_nt=z_geo,
            model_version="IGRF-14",
            quality=quality,
        )

    def declination_deg(
        self,
        lat_deg: float,
        lon_deg: float,
        alt_km: float = 0.0,
        when: datetime | date | float = 2026.0,
    ) -> float:
        """Convenience helper returning magnetic declination in degrees (East positive)."""
        return self.evaluate(lat_deg, lon_deg, alt_km=alt_km, when=when).declination_deg
