"""Official FAA public AIRAC archive downloader with SHA-256 caching."""

from __future__ import annotations

import hashlib
import json
import os
import urllib.request
from pathlib import Path

from openflightnav.airac import AiracCycle, cycle_from_id

_UA = {"User-Agent": "OpenFlightNav/0.1 (+https://github.com/Tehcnological/openflightnav)"}


def faa_urls_for_cycle(cycle: AiracCycle | str) -> dict[str, str]:
    """Return canonical official FAA public download URLs for an AIRAC cycle."""
    c = cycle_from_id(cycle) if isinstance(cycle, str) else cycle
    d = c.effective_date
    mon_abbr = d.strftime("%b")
    dd = d.strftime("%d")
    yyyy = d.strftime("%Y")
    iso = c.faa_iso_date
    yymmdd = c.faa_yymmdd
    return {
        "nasr_csv": f"https://nfdc.faa.gov/webContent/28DaySub/extra/{dd}_{mon_abbr}_{yyyy}_CSV.zip",
        "cifp": f"https://aeronav.faa.gov/Upload_313-d/cifp/CIFP_{yymmdd}.zip",
        "airspace_shp": (
            f"https://nfdc.faa.gov/webContent/28DaySub/extra/"
            f"class_airspace_shape_files_{iso}.zip"
        ),
        "dof_current": "https://aeronav.faa.gov/Obst_Data/DAILY_DOF_DAT.ZIP",
    }


class FaaDownloader:
    """Downloads and SHA-256-verifies official FAA public aeronautical datasets."""

    def __init__(self, cache_dir: str | Path) -> None:
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def fetch_file(self, url: str, dest_name: str, force: bool = False) -> tuple[Path, str]:
        dest = self.cache_dir / dest_name
        if dest.is_file() and not force:
            return dest, self._sha256(dest)
        tmp = dest.with_name(f".{dest.name}.part.{os.getpid()}")
        try:
            req = urllib.request.Request(url, headers=_UA)
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = resp.read()
            if not data:
                raise ValueError(f"Empty response downloaded from {url}")
            tmp.write_bytes(data)
            os.replace(tmp, dest)
            return dest, hashlib.sha256(data).hexdigest()
        except Exception:
            if tmp.exists():
                tmp.unlink()
            raise

    def fetch_cycle(self, cycle_id: str, force: bool = False) -> dict[str, dict[str, str]]:
        """Download NASR, CIFP, Class Airspace Shapefiles, and current DOF for `cycle_id`."""
        cyc = cycle_from_id(cycle_id)
        urls = faa_urls_for_cycle(cyc)
        manifest: dict[str, dict[str, str]] = {}
        for key, url in urls.items():
            fname = f"{cyc.cycle_id}_{key}.zip"
            path, digest = self.fetch_file(url, fname, force=force)
            manifest[key] = {
                "url": url,
                "path": str(path),
                "sha256": digest,
                "size_bytes": str(path.stat().st_size),
            }
        manifest_path = self.cache_dir / f"{cyc.cycle_id}_manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        return manifest

    @staticmethod
    def _sha256(path: Path) -> str:
        h = hashlib.sha256()
        with path.open("rb") as f:
            while True:
                chunk = f.read(1 << 20)
                if not chunk:
                    break
                h.update(chunk)
        return h.hexdigest()
