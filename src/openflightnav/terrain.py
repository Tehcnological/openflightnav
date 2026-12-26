"""Offline public terrain elevation provider (SRTM / USGS 3DEP .hgt tiles).

Supports standard 1-arcsecond (3601x3601) and 3-arcsecond (1201x1201) big-endian
int16 `.hgt` elevation tiles (NASA SRTM / USGS 3DEP public-domain DEM exports).
When no local tile covers the requested point, returns `DataQuality.MISSING`
explicitly rather than fabricating a zero elevation.
"""

from __future__ import annotations

import math
import struct
from pathlib import Path

from openflightnav.geo import METERS_PER_FT
from openflightnav.types import DataQuality, TerrainSample

_VOID_SENTINEL = -32768


class SrtmHgtTerrainProvider:
    """Offline bilinear `.hgt` elevation sampler with explicit missingness reporting."""

    def __init__(self, tile_dir: str | Path | None = None) -> None:
        self.tile_dir = Path(tile_dir) if tile_dir is not None else None
        self._cache: dict[str, tuple[int, bytes]] = {}

    @staticmethod
    def tile_name(lat_deg: float, lon_deg: float) -> str:
        lat_i = math.floor(lat_deg)
        lon_i = math.floor(lon_deg)
        ns = "N" if lat_i >= 0 else "S"
        ew = "E" if lon_i >= 0 else "W"
        return f"{ns}{abs(lat_i):02d}{ew}{abs(lon_i):03d}.hgt"

    def _load_tile(self, name: str) -> tuple[int, bytes] | None:
        if name in self._cache:
            return self._cache[name]
        if self.tile_dir is None:
            return None
        path = self.tile_dir / name
        if not path.is_file():
            return None
        raw = path.read_bytes()
        n_samples = len(raw) // 2
        dim = int(round(math.sqrt(n_samples)))
        if dim * dim * 2 != len(raw) or dim < 2:
            return None
        self._cache[name] = (dim, raw)
        return dim, raw

    def sample(self, lat_deg: float, lon_deg: float) -> TerrainSample:
        """Sample terrain elevation (ft MSL) via bilinear interpolation on local .hgt tiles."""
        tname = self.tile_name(lat_deg, lon_deg)
        loaded = self._load_tile(tname)
        if loaded is None:
            return TerrainSample(
                lat_deg=lat_deg,
                lon_deg=lon_deg,
                elev_ft_msl=None,
                source="NONE_CONFIGURED" if self.tile_dir is None else f"MISSING_TILE:{tname}",
                uncertainty_ft=None,
                quality=DataQuality.MISSING,
            )

        dim, raw = loaded
        lat_frac = lat_deg - math.floor(lat_deg)
        lon_frac = lon_deg - math.floor(lon_deg)
        # Row 0 is the northern edge of the 1x1 deg tile
        row_f = (1.0 - lat_frac) * (dim - 1)
        col_f = lon_frac * (dim - 1)

        r0 = min(dim - 2, max(0, int(math.floor(row_f))))
        c0 = min(dim - 2, max(0, int(math.floor(col_f))))
        dr = row_f - r0
        dc = col_f - c0

        def read_m(r: int, c: int) -> int:
            off = (r * dim + c) * 2
            return struct.unpack_from(">h", raw, off)[0]

        v00 = read_m(r0, c0)
        v01 = read_m(r0, c0 + 1)
        v10 = read_m(r0 + 1, c0)
        v11 = read_m(r0 + 1, c0 + 1)
        if _VOID_SENTINEL in (v00, v01, v10, v11):
            return TerrainSample(
                lat_deg=lat_deg,
                lon_deg=lon_deg,
                elev_ft_msl=None,
                source=f"SRTM_HGT:{tname}:VOID",
                uncertainty_ft=None,
                quality=DataQuality.UNCERTAIN,
            )

        elev_m = (
            v00 * (1.0 - dr) * (1.0 - dc)
            + v01 * (1.0 - dr) * dc
            + v10 * dr * (1.0 - dc)
            + v11 * dr * dc
        )
        res_label = "SRTM1_1ARCSEC" if dim >= 3601 else "SRTM3_3ARCSEC"
        uncert_ft = 16.0 if dim >= 3601 else 33.0
        return TerrainSample(
            lat_deg=lat_deg,
            lon_deg=lon_deg,
            elev_ft_msl=round(elev_m / METERS_PER_FT, 2),
            source=f"{res_label}:{tname}",
            uncertainty_ft=uncert_ft,
            quality=DataQuality.EXACT,
        )
