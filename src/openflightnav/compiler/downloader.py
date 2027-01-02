"""Official FAA public AIRAC archive downloader with strict HTTPS allowlist & SHA-256 caching."""

from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from openflightnav.airac import AiracCycle, cycle_from_id
from openflightnav.compiler.effective_dates import (
    extract_airspace_shp_effective_date,
    extract_cifp_effective_info,
    extract_dof_currency_date,
    extract_nasr_effective_date,
    validate_archive_effective_date,
)

_UA = {"User-Agent": "OpenFlightNav/0.2 (+https://github.com/Tehcnological/openflightnav)"}
DEFAULT_MAX_DOWNLOAD_BYTES = 512 * 1024 * 1024  # 512 MiB cap per FAA archive
DEFAULT_CHUNK_SIZE = 65536  # 64 KiB streaming chunks
_RE_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_RE_HOST_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


def _validate_faa_url(url: str) -> str:
    """Enforce `https://` scheme ONLY and strict `faa.gov` / `*.faa.gov` host allowlist."""
    if not isinstance(url, str) or not url:
        raise ValueError("Download URL must be a non-empty string")
    if any(ord(ch) < 32 or ord(ch) == 127 or ch.isspace() for ch in url):
        raise ValueError(f"Download URL contains illegal whitespace or control characters: {url!r}")

    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme.lower() != "https":
        raise ValueError(f"Disallowed URL scheme {parsed.scheme!r} (only 'https' is permitted): {url!r}")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError(f"Embedded credentials are not permitted in download URL: {url!r}")

    host = (parsed.hostname or "").lower()
    if not host or host.endswith(".") or ".." in host:
        raise ValueError(f"Invalid or missing hostname in URL: {url!r}")
    labels = host.split(".")
    if not all(_RE_HOST_LABEL.match(lbl) for lbl in labels):
        raise ValueError(f"Malformed hostname {host!r} in URL: {url!r}")
    if host != "faa.gov" and not host.endswith(".faa.gov"):
        raise ValueError(f"Disallowed host {host!r} (must be 'faa.gov' or '*.faa.gov'): {url!r}")

    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError(f"Invalid port in URL: {url!r}") from exc
    if port not in (None, 443):
        raise ValueError(f"Disallowed port {port} (only 443 is permitted): {url!r}")
    return url


def _validate_dest_name(dest_name: str, cache_dir: Path) -> Path:
    """Enforce strict basename containment within `cache_dir`."""
    if not isinstance(dest_name, str) or not dest_name or dest_name.strip() != dest_name:
        raise ValueError(f"Invalid destination filename: {dest_name!r}")
    if (
        "\x00" in dest_name
        or "/" in dest_name
        or "\\" in dest_name
        or ".." in dest_name
        or ":" in dest_name
        or dest_name in (".", "..")
        or os.path.isabs(dest_name)
    ):
        raise ValueError(f"Unsafe destination filename rejected (basename only): {dest_name!r}")

    root = cache_dir.resolve()
    dest = (root / dest_name).resolve()
    if dest.parent != root or dest.name != dest_name:
        raise ValueError(f"Destination path escapes cache directory: {dest_name!r}")
    return dest


class _FaaStrictRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Custom redirect handler enforcing HTTPS-only and `*.faa.gov` / `faa.gov` on every hop."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        _validate_faa_url(resolved)
        return super().redirect_request(req, fp, code, msg, headers, resolved)


def _build_faa_opener() -> urllib.request.OpenerDirector:
    """Construct an OpenerDirector with ONLY HTTPS + strict FAA redirect handler (no file:// or http://)."""
    opener = urllib.request.OpenerDirector()
    opener.add_handler(urllib.request.HTTPSHandler())
    opener.add_handler(_FaaStrictRedirectHandler())
    opener.add_handler(urllib.request.HTTPDefaultErrorHandler())
    opener.add_handler(urllib.request.HTTPErrorProcessor())
    opener.add_handler(urllib.request.UnknownHandler())
    return opener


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
            f"https://nfdc.faa.gov/webContent/28DaySub/{iso}/class_airspace_shape_files.zip"
        ),
        "dof_current": "https://aeronav.faa.gov/Obst_Data/DAILY_DOF_DAT.ZIP",
    }


class FaaDownloader:
    """Downloads and SHA-256-verifies official FAA public aeronautical datasets."""

    def __init__(
        self,
        cache_dir: str | Path,
        *,
        max_bytes: int = DEFAULT_MAX_DOWNLOAD_BYTES,
        chunk_size: int = DEFAULT_CHUNK_SIZE,
        opener: Any | None = None,
    ) -> None:
        if max_bytes <= 0:
            raise ValueError(f"max_bytes must be positive, got {max_bytes}")
        if chunk_size <= 0:
            raise ValueError(f"chunk_size must be positive, got {chunk_size}")
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.max_bytes = max_bytes
        self.chunk_size = chunk_size
        self._opener = opener if opener is not None else _build_faa_opener()

    def fetch_file(
        self,
        url: str,
        dest_name: str,
        force: bool = False,
        *,
        expected_sha256: str | None = None,
        max_bytes: int | None = None,
    ) -> tuple[Path, str]:
        _validate_faa_url(url)
        dest = _validate_dest_name(dest_name, self.cache_dir)
        limit = self.max_bytes if max_bytes is None else max_bytes
        if limit <= 0:
            raise ValueError(f"max_bytes must be positive, got {limit}")

        if dest.is_file() and not force:
            digest = self._sha256(dest)
            if expected_sha256 is not None:
                exp = expected_sha256.strip().lower()
                if not _RE_SHA256.match(exp) or digest != exp:
                    raise ValueError(
                        f"Cached file {dest.name!r} failed SHA-256 integrity check: "
                        f"expected {exp!r}, got {digest!r}"
                    )
            return dest, digest

        tmp = dest.with_name(f".{dest.name}.part.{os.getpid()}")
        try:
            req = urllib.request.Request(url, headers=_UA)
            hasher = hashlib.sha256()
            total = 0
            with self._opener.open(req, timeout=120) as resp:
                hdrs = getattr(resp, "headers", None)
                if hdrs is not None:
                    raw_cl = hdrs.get("Content-Length")
                    if raw_cl is not None:
                        try:
                            cl_val = int(str(raw_cl).strip())
                        except ValueError:
                            cl_val = -1
                        if cl_val > limit:
                            raise ValueError(
                                f"Response Content-Length ({cl_val} bytes) from {url} "
                                f"exceeds maximum allowed size cap ({limit} bytes)"
                            )
                with tmp.open("wb") as out_f:
                    while True:
                        chunk = resp.read(self.chunk_size)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > limit:
                            raise ValueError(
                                f"Download from {url} exceeded maximum allowed size cap ({limit} bytes)"
                            )
                        hasher.update(chunk)
                        out_f.write(chunk)
            if total == 0:
                raise ValueError(f"Empty response downloaded from {url}")
            digest = hasher.hexdigest()
            if expected_sha256 is not None:
                exp = expected_sha256.strip().lower()
                if not _RE_SHA256.match(exp) or digest != exp:
                    raise ValueError(
                        f"Downloaded file {dest.name!r} failed SHA-256 check: "
                        f"expected {exp!r}, got {digest!r}"
                    )
            os.replace(tmp, dest)
            return dest, digest
        except Exception:
            if tmp.exists():
                tmp.unlink()
            raise

    def _load_existing_manifest(self, manifest_path: Path) -> dict[str, Any] | None:
        if not manifest_path.is_file():
            return None
        try:
            parsed = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise ValueError(f"Corrupt manifest file {manifest_path.name}: {exc}") from exc
        if not isinstance(parsed, dict):
            raise ValueError(f"Manifest file {manifest_path.name} must contain a JSON object")
        return parsed

    @staticmethod
    def _inspect_archive_dates(
        key: str,
        path: Path,
        cyc: AiracCycle,
        *,
        verify_effective_dates: bool,
    ) -> dict[str, str]:
        """Extract & optionally cross-validate embedded FAA effective / DOF currency dates."""
        extra: dict[str, str] = {}
        if key == "nasr_csv":
            eff = extract_nasr_effective_date(path)
            if verify_effective_dates:
                validate_archive_effective_date("FAA NASR", cyc, eff, require_date=True)
            if eff is not None:
                extra["embedded_effective_date"] = eff.isoformat()
        elif key == "cifp":
            cifp_cyc, eff = extract_cifp_effective_info(path)
            if verify_effective_dates:
                validate_archive_effective_date(
                    "FAA CIFP", cyc, eff, found_cycle_id=cifp_cyc, require_date=True
                )
            if eff is not None:
                extra["embedded_effective_date"] = eff.isoformat()
            if cifp_cyc is not None:
                extra["embedded_airac_cycle"] = cifp_cyc
        elif key == "airspace_shp":
            eff = extract_airspace_shp_effective_date(path)
            if verify_effective_dates and eff is not None:
                validate_archive_effective_date(
                    "FAA Class Airspace Shapefile", cyc, eff, require_date=False
                )
            if eff is not None:
                extra["embedded_effective_date"] = eff.isoformat()
        elif key == "dof_current":
            dof_date = extract_dof_currency_date(path)
            extra["cadence"] = "DAILY_ROLLING"
            if dof_date is not None:
                extra["dof_currency_date"] = dof_date.isoformat()
            elif verify_effective_dates:
                raise ValueError(
                    f"FAA DOF archive {path.name} is missing a parseable CURRENCY DATE header"
                )
        return extra

    def fetch_cycle(
        self,
        cycle_id: str,
        force: bool = False,
        *,
        verify_effective_dates: bool = True,
    ) -> dict[str, dict[str, str]]:
        """Download NASR, CIFP, Class Airspace Shapefiles, and current DOF for `cycle_id`.

        Fail-closed cache verification:
          When `force=False`, any pre-existing cached file MUST match its recorded SHA-256
          digest in `{cycle_id}_manifest.json`. Missing manifests or tampered cached files
          raise `ValueError`.
        """
        cyc = cycle_from_id(cycle_id)
        urls = faa_urls_for_cycle(cyc)
        manifest_path = _validate_dest_name(f"{cyc.cycle_id}_manifest.json", self.cache_dir)
        existing_manifest = None if force else self._load_existing_manifest(manifest_path)

        manifest: dict[str, dict[str, str]] = {}
        for key, url in urls.items():
            fname = f"{cyc.cycle_id}_{key}.zip"
            dest = _validate_dest_name(fname, self.cache_dir)
            expected_sha: str | None = None
            if dest.is_file() and not force:
                if existing_manifest is None:
                    raise ValueError(
                        f"Refusing to reuse unverified cached file {fname!r}: "
                        f"{manifest_path.name} is missing (re-run with force=True to download fresh)"
                    )
                entry = existing_manifest.get(key)
                if not isinstance(entry, dict) or not isinstance(entry.get("sha256"), str):
                    raise ValueError(
                        f"Refusing to reuse cached file {fname!r}: "
                        f"missing SHA-256 entry for {key!r} in {manifest_path.name}"
                    )
                expected_sha = entry["sha256"]

            path, digest = self.fetch_file(
                url,
                fname,
                force=force,
                expected_sha256=expected_sha,
            )
            date_meta = self._inspect_archive_dates(
                key, path, cyc, verify_effective_dates=verify_effective_dates
            )
            manifest[key] = {
                "url": url,
                "path": str(path),
                "sha256": digest,
                "size_bytes": str(path.stat().st_size),
                **date_meta,
            }

        tmp_manifest = manifest_path.with_name(f".{manifest_path.name}.part.{os.getpid()}")
        try:
            tmp_manifest.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
            os.replace(tmp_manifest, manifest_path)
        except Exception:
            if tmp_manifest.exists():
                tmp_manifest.unlink()
            raise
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
