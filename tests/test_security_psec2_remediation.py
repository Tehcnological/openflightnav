"""Fail-first security & data-integrity regression tests for AVN-06, AVN-07, AVN-08, AVN-09."""

from __future__ import annotations

import email.message
import hashlib
import io
import json
import re
import sqlite3
import struct
import urllib.request
import zipfile
from pathlib import Path

import pytest

from openflightnav import NavDatabase, compile_airac, validate_database
from openflightnav.compiler.airspace import _iter_shp_polygons, _read_dbf_records
from openflightnav.compiler.downloader import FaaDownloader, faa_urls_for_cycle

REPO_ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# Helpers for synthetic FAA archives & mock HTTP responses
# ---------------------------------------------------------------------------


def _pad132(s: str) -> str:
    return (s + " " * 132)[:132] + "\n"


def _make_nasr_zip(path: Path, eff_date: str | None = "2026/01/22", extra_eff_date: str | None = None) -> Path:
    if eff_date is None:
        apt_csv = (
            "SITE_NO,SITE_TYPE_CODE,ARPT_ID,ICAO_ID,ARPT_NAME,CITY,STATE_CODE,COUNTRY_CODE,"
            "OWNERSHIP_TYPE_CODE,FACILITY_USE_CODE,LAT_DECIMAL,LONG_DECIMAL,ELEV,MAG_VARN,"
            "MAG_HEMIS,TPA,TWR_TYPE_CODE,CTAF_FREQ,UNICOM_FREQ,FSS_NAME,CHART_NAME,FUEL_TYPES,"
            "BCN_LENS_COLOR,ARPT_STATUS\n"
            "00816.,A,DVT,KDVT,PHOENIX DEER VALLEY,PHOENIX,AZ,US,PU,PU,33.6883056,-112.0825556,"
            "1478,10,E,1000,ATCT,118.4,122.95,PRESCOTT,PHOENIX,100LL,CG,O\n"
        )
    else:
        rows = [
            f"{eff_date},00816.,A,DVT,KDVT,PHOENIX DEER VALLEY,PHOENIX,AZ,US,PU,PU,33.6883056,-112.0825556,"
            "1478,10,E,1000,ATCT,118.4,122.95,PRESCOTT,PHOENIX,100LL,CG,O"
        ]
        if extra_eff_date is not None:
            rows.append(
                f"{extra_eff_date},00817.,A,PHX,KPHX,PHOENIX SKY HARBOR,PHOENIX,AZ,US,PU,PU,33.4342,-112.0116,"
                "1135,10,E,1000,ATCT,118.7,122.95,PRESCOTT,PHOENIX,100LL,CG,O"
            )
        apt_csv = (
            "EFF_DATE,SITE_NO,SITE_TYPE_CODE,ARPT_ID,ICAO_ID,ARPT_NAME,CITY,STATE_CODE,COUNTRY_CODE,"
            "OWNERSHIP_TYPE_CODE,FACILITY_USE_CODE,LAT_DECIMAL,LONG_DECIMAL,ELEV,MAG_VARN,"
            "MAG_HEMIS,TPA,TWR_TYPE_CODE,CTAF_FREQ,UNICOM_FREQ,FSS_NAME,CHART_NAME,FUEL_TYPES,"
            "BCN_LENS_COLOR,ARPT_STATUS\n"
            + "\n".join(rows)
            + "\n"
        )

    rwy_csv = (
        "SITE_NO,SITE_TYPE_CODE,ARPT_ID,RWY_ID,RWY_LEN,RWY_WIDTH,SURFACE_TYPE_CODE,COND,"
        "TREATMENT_CODE,RWY_LGT_CODE\n"
        "00816.,A,DVT,07L/25R,4500,75,ASPH,GOOD,NONE,MIRL\n"
    )
    rwy_end_csv = (
        "SITE_NO,SITE_TYPE_CODE,ARPT_ID,RWY_ID,RWY_END_ID,LAT_DECIMAL,LONG_DECIMAL,"
        "DISPLACED_THR_LAT_DECIMAL,DISPLACED_THR_LONG_DECIMAL,DISPLACED_THR_LEN,"
        "RWY_END_ELEV,TRUE_ALIGNMENT,RIGHT_HAND_TRAFFIC_PAT_FLAG,VISUAL_GLIDE_PATH_ANGLE,ILS_TYPE\n"
        "00816.,A,DVT,07L/25R,07L,33.689700,-112.090000,,,0,1456,88.0,N,3.00,\n"
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("APT_BASE.csv", apt_csv)
        zf.writestr("APT_RWY.csv", rwy_csv)
        zf.writestr("APT_RWY_END.csv", rwy_end_csv)
    return path


def _make_cifp_zip(
    path: Path,
    hdr01_cycle: str | None = "2601",
    hdr02_eff: str | None = "22-JAN-2026",
) -> Path:
    lines: list[str] = []
    if hdr01_cycle is not None:
        h1 = list(" " * 132)
        h1[0:20] = list("HDR01FAACIFP18      ")
        h1[23:28] = list("P0132")
        h1[35:39] = list(hdr01_cycle.ljust(4)[:4])
        lines.append("".join(h1))
    if hdr02_eff is not None:
        h2 = list(" " * 132)
        h2[0:5] = list("HDR02")
        h2[5 : 5 + len(hdr02_eff)] = list(hdr02_eff)
        lines.append("".join(h2))

    wp = list(" " * 132)
    wp[0:6] = list("SUSAP ")
    wp[6:13] = list("KDVTK2C")
    wp[13:18] = list("JALOP")
    wp[19:22] = list("K20")
    wp[26:29] = list("R  ")
    wp[32:41] = list("N33410000")
    wp[41:51] = list("W112100000")
    lines.append("".join(wp))

    iap = list(" " * 132)
    iap[0:6] = list("SUSAP ")
    iap[6:13] = list("KDVTK2F")
    iap[13:19] = list("R07R  ")
    iap[19:20] = list("R")
    iap[26:29] = list("010")
    iap[29:34] = list("JALOP")
    iap[34:36] = list("K2")
    iap[36:38] = list("PC")
    iap[38:39] = list("0")
    iap[47:49] = list("IF")
    lines.append("".join(iap))

    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("FAACIFP18", "".join(_pad132(x) for x in lines))
    return path


def _make_dof_zip(path: Path, currency_line: str | None = "  CURRENCY DATE: 01/25/2026\n") -> Path:
    body = (
        "04-000001 O US AZ PHOENIX          33 41 18.00N 112 04 50.00W "
        "TOWER              1 00250 01728 R 1 1 M 2024AWP00001OE\n"
    )
    content = (currency_line or "") + body
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("DOF.DAT", content)
    return path


def _make_minimal_valid_shp_zip(path: Path, eff_date: str | None = None) -> Path:
    """Create a valid minimal .shp/.dbf ZIP for airspace ingestion tests."""
    # DBF with NAME (10) and optionally EFF_DATE (10)
    fields_spec = [("NAME", "C", 10), ("CLASS", "C", 4)]
    if eff_date is not None:
        fields_spec.append(("EFF_DATE", "C", 10))
    record_len = 1 + sum(f[2] for f in fields_spec)
    header_len = 32 + 32 * len(fields_spec) + 1
    dbf = bytearray(header_len)
    dbf[0] = 3
    struct.pack_into("<IHH", dbf, 4, 1, header_len, record_len)
    for idx, (fname, ftype, flen) in enumerate(fields_spec):
        off = 32 + idx * 32
        dbf[off : off + len(fname)] = fname.encode("ascii")
        dbf[off + 11] = ord(ftype)
        dbf[off + 16] = flen
    dbf[header_len - 1] = 0x0D
    rec = bytearray(b" ")
    rec.extend(b"TEST_D    ")
    rec.extend(b"D   ")
    if eff_date is not None:
        rec.extend(eff_date.encode("ascii").ljust(10)[:10])
    dbf.extend(rec)

    # SHP with 1 valid polygon (4 points, 1 part)
    pts = [(-112.15, 33.63), (-112.01, 33.63), (-112.01, 33.75), (-112.15, 33.63)]
    content = bytearray()
    content.extend(struct.pack("<I", 5))
    content.extend(struct.pack("<4d", -112.15, 33.63, -112.01, 33.75))
    content.extend(struct.pack("<II", 1, len(pts)))
    content.extend(struct.pack("<I", 0))
    for x, y in pts:
        content.extend(struct.pack("<2d", x, y))
    shp = bytearray(100)
    struct.pack_into(">I", shp, 0, 9994)
    struct.pack_into(">II", shp, 24, (100 + 8 + len(content)) // 2, 0)
    shp.extend(struct.pack(">II", 1, len(content) // 2))
    shp.extend(content)

    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("Class_Airspace.shp", bytes(shp))
        zf.writestr("Class_Airspace.dbf", bytes(dbf))
    return path


class _ChunkedMockResponse:
    """Mock urllib response that enforces chunked reads (fails if read() called unbounded)."""

    def __init__(self, payload: bytes, headers: dict[str, str] | None = None) -> None:
        self._buf = io.BytesIO(payload)
        self.headers = email.message.Message()
        for k, v in (headers or {}).items():
            self.headers[k] = v
        self.read_sizes: list[int | None] = []

    def read(self, size: int = -1) -> bytes:
        self.read_sizes.append(size)
        if size is None or size < 0:
            raise AssertionError("Unbounded resp.read() called — must stream in chunks!")
        return self._buf.read(size)

    def __enter__(self) -> _ChunkedMockResponse:
        return self

    def __exit__(self, *_: object) -> None:
        self._buf.close()


# ---------------------------------------------------------------------------
# AVN-06: Downloader SSRF/Redirect, Streaming Cap, Cache SHA-256, Basename
# ---------------------------------------------------------------------------


def test_avn06_blocks_disallowed_schemes_and_hosts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def _fail_network(*args: object, **kwargs: object) -> object:
        raise RuntimeError("Disallowed URL reached network layer!")

    monkeypatch.setattr(urllib.request, "urlopen", _fail_network)
    dl = FaaDownloader(tmp_path)
    bad_urls = [
        "file:///etc/passwd",
        "file:///C:/Windows/win.ini",
        "http://nfdc.faa.gov/webContent/28DaySub/extra/22_Jan_2026_CSV.zip",
        "ftp://aeronav.faa.gov/Obst_Data/DAILY_DOF_DAT.ZIP",
        "https://evil.example.com/CIFP_260122.zip",
        "https://evilfaa.gov/CIFP_260122.zip",
        "https://faa.gov.evil.com/CIFP_260122.zip",
        "https://faa.gov@evil.com/CIFP_260122.zip",
    ]
    for url in bad_urls:
        with pytest.raises(ValueError):
            dl.fetch_file(url, "ok.zip", force=True)


def test_avn06_redirect_handler_blocks_downgrade_file_and_off_domain() -> None:
    from openflightnav.compiler import downloader as dl_mod

    assert hasattr(dl_mod, "_FaaStrictRedirectHandler"), "Missing custom HTTPRedirectHandler"
    handler = dl_mod._FaaStrictRedirectHandler()
    assert isinstance(handler, urllib.request.HTTPRedirectHandler)

    orig_req = urllib.request.Request("https://nfdc.faa.gov/webContent/28DaySub/test.zip")
    headers = email.message.Message()
    fp = io.BytesIO(b"")

    for bad_target in (
        "file:///etc/passwd",
        "http://nfdc.faa.gov/webContent/28DaySub/test.zip",
        "https://attacker.example/evil.zip",
        "https://notfaa.gov/evil.zip",
        "https://faa.gov.attacker.com/evil.zip",
    ):
        with pytest.raises(ValueError):
            handler.redirect_request(orig_req, fp, 302, "Found", headers, bad_target)

    # Allowed: same-domain relative & *.faa.gov HTTPS redirects
    ok_abs = handler.redirect_request(
        orig_req, fp, 302, "Found", headers, "https://aeronav.faa.gov/Upload_313-d/cifp/CIFP_260122.zip"
    )
    assert ok_abs is not None and ok_abs.full_url.startswith("https://aeronav.faa.gov/")

    ok_rel = handler.redirect_request(orig_req, fp, 302, "Found", headers, "/other/path.zip")
    assert ok_rel is not None and ok_rel.full_url == "https://nfdc.faa.gov/other/path.zip"


def test_avn06_streaming_chunks_and_byte_cap(tmp_path: Path) -> None:
    payload = b"A" * 5000
    resp_ok = _ChunkedMockResponse(payload, headers={"Content-Length": str(len(payload))})

    class _MockOpener:
        def __init__(self, resp: _ChunkedMockResponse) -> None:
            self._resp = resp

        def open(self, req: urllib.request.Request, timeout: int = 120) -> _ChunkedMockResponse:
            return self._resp

    dl = FaaDownloader(tmp_path, max_bytes=10_000, chunk_size=1024, opener=_MockOpener(resp_ok))
    dest, sha = dl.fetch_file("https://aeronav.faa.gov/Obst_Data/DAILY_DOF_DAT.ZIP", "dof.zip", force=True)
    assert dest.read_bytes() == payload
    assert sha == hashlib.sha256(payload).hexdigest()
    assert len(resp_ok.read_sizes) >= 5  # Streamed in <=1024B chunks, never unbounded

    # Exceeding max_bytes via Content-Length header must fail before writing destination
    resp_big_hdr = _ChunkedMockResponse(b"X" * 2048, headers={"Content-Length": "999999"})
    dl_hdr = FaaDownloader(tmp_path, max_bytes=1024, chunk_size=256, opener=_MockOpener(resp_big_hdr))
    with pytest.raises(ValueError, match="(?i)size|limit|cap|exceed"):
        dl_hdr.fetch_file("https://aeronav.faa.gov/Obst_Data/DAILY_DOF_DAT.ZIP", "big_hdr.zip", force=True)
    assert not (tmp_path / "big_hdr.zip").exists()
    assert list(tmp_path.glob("*.part.*")) == []

    # Exceeding max_bytes without Content-Length header must fail mid-stream & clean up .part
    resp_big_stream = _ChunkedMockResponse(b"Y" * 3000)
    dl_stream = FaaDownloader(tmp_path, max_bytes=1024, chunk_size=256, opener=_MockOpener(resp_big_stream))
    with pytest.raises(ValueError, match="(?i)size|limit|cap|exceed"):
        dl_stream.fetch_file("https://aeronav.faa.gov/Obst_Data/DAILY_DOF_DAT.ZIP", "big_stream.zip", force=True)
    assert not (tmp_path / "big_stream.zip").exists()
    assert list(tmp_path.glob("*.part.*")) == []


def test_avn06_cached_file_manifest_sha256_verification_fail_closed(tmp_path: Path) -> None:
    nasr = _make_nasr_zip(tmp_path / "2601_nasr_csv.zip", eff_date="2026/01/22")
    cifp = _make_cifp_zip(tmp_path / "2601_cifp.zip", hdr01_cycle="2601", hdr02_eff="22-JAN-2026")
    shp = _make_minimal_valid_shp_zip(tmp_path / "2601_airspace_shp.zip", eff_date="2026/01/22")
    dof = _make_dof_zip(tmp_path / "2601_dof_current.zip", currency_line="  CURRENCY DATE: 01/25/2026\n")

    urls = faa_urls_for_cycle("2601")
    manifest = {}
    for key, p in (("nasr_csv", nasr), ("cifp", cifp), ("airspace_shp", shp), ("dof_current", dof)):
        manifest[key] = {
            "url": urls[key],
            "path": str(p),
            "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
            "size_bytes": str(p.stat().st_size),
        }
    manifest_path = tmp_path / "2601_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    # Valid cache + matching manifest succeeds without hitting network
    dl = FaaDownloader(tmp_path)
    out = dl.fetch_cycle("2601", force=False)
    assert out["nasr_csv"]["sha256"] == manifest["nasr_csv"]["sha256"]
    assert out["dof_current"]["dof_currency_date"] == "2026-01-25"

    # Tamper with cached file -> MUST fail closed!
    nasr.write_bytes(nasr.read_bytes() + b"TAMPERED")
    with pytest.raises(ValueError, match="(?i)sha-?256|hash|tamper|mismatch|integrity"):
        dl.fetch_cycle("2601", force=False)

    # Direct fetch_file with expected_sha256 mismatch -> MUST fail closed!
    with pytest.raises(ValueError, match="(?i)sha-?256|hash|mismatch"):
        dl.fetch_file(urls["nasr_csv"], "2601_nasr_csv.zip", force=False, expected_sha256="0" * 64)

    # Restore valid file, then delete manifest -> cached reuse without manifest MUST fail closed!
    _make_nasr_zip(nasr, eff_date="2026/01/22")
    manifest_path.unlink()
    with pytest.raises(ValueError, match="(?i)manifest|unverified"):
        dl.fetch_cycle("2601", force=False)


def test_avn06_strict_basename_containment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def _fail_network(*args: object, **kwargs: object) -> object:
        raise RuntimeError("Disallowed dest_name reached network layer!")

    monkeypatch.setattr(urllib.request, "urlopen", _fail_network)
    dl = FaaDownloader(tmp_path)
    url = "https://aeronav.faa.gov/Obst_Data/DAILY_DOF_DAT.ZIP"
    bad_names = [
        "../escape.zip",
        "..\\escape.zip",
        "subdir/file.zip",
        "subdir\\file.zip",
        "/tmp/abs.zip",
        "C:\\Windows\\evil.zip",
        "bad\x00name.zip",
        "..",
        ".",
        "",
    ]
    for name in bad_names:
        with pytest.raises(ValueError):
            dl.fetch_file(url, name, force=True)


# ---------------------------------------------------------------------------
# AVN-07: Fail-Closed Effective Date Cross-Validation + DOF Currency Stamping
# ---------------------------------------------------------------------------


def test_avn07_nasr_and_cifp_effective_date_cross_validation_fail_closed(tmp_path: Path) -> None:
    out_db = tmp_path / "out.sqlite"

    # 1. NASR effective date mismatch (2602 archive passed for --cycle 2601) -> FAIL CLOSED
    nasr_2602 = _make_nasr_zip(tmp_path / "nasr_2602.zip", eff_date="2026/02/19")
    with pytest.raises(ValueError, match="(?i)effective date|cycle|mismatch"):
        compile_airac("2601", out_db, nasr_zip=nasr_2602)
    assert not out_db.exists()

    # 2. NASR missing embedded EFF_DATE -> FAIL CLOSED by default
    nasr_nodate = _make_nasr_zip(tmp_path / "nasr_nodate.zip", eff_date=None)
    with pytest.raises(ValueError, match="(?i)effective date|missing"):
        compile_airac("2601", out_db, nasr_zip=nasr_nodate)
    assert not out_db.exists()

    # 3. NASR conflicting EFF_DATE rows within same archive -> FAIL CLOSED
    nasr_mixed = _make_nasr_zip(tmp_path / "nasr_mixed.zip", eff_date="2026/01/22", extra_eff_date="2026/02/19")
    with pytest.raises(ValueError, match="(?i)conflicting|multiple|effective date"):
        compile_airac("2601", out_db, nasr_zip=nasr_mixed)
    assert not out_db.exists()

    # 4. CIFP HDR01/HDR02 cycle mismatch (2602 passed for --cycle 2601) -> FAIL CLOSED
    cifp_2602 = _make_cifp_zip(tmp_path / "cifp_2602.zip", hdr01_cycle="2602", hdr02_eff="19-FEB-2026")
    with pytest.raises(ValueError, match="(?i)effective date|cycle|mismatch"):
        compile_airac("2601", out_db, cifp_zip=cifp_2602)
    assert not out_db.exists()

    # 5. CIFP missing HDR01/HDR02 -> FAIL CLOSED by default
    cifp_nodate = _make_cifp_zip(tmp_path / "cifp_nodate.zip", hdr01_cycle=None, hdr02_eff=None)
    with pytest.raises(ValueError, match="(?i)effective date|missing|header"):
        compile_airac("2601", out_db, cifp_zip=cifp_nodate)
    assert not out_db.exists()

    # 6. CIFP internal mismatch (HDR01=2601 vs HDR02=19-FEB-2026) -> FAIL CLOSED
    cifp_inconsistent = _make_cifp_zip(tmp_path / "cifp_bad.zip", hdr01_cycle="2601", hdr02_eff="19-FEB-2026")
    with pytest.raises(ValueError, match="(?i)mismatch|conflict|inconsistent|effective date"):
        compile_airac("2601", out_db, cifp_zip=cifp_inconsistent)
    assert not out_db.exists()

    # 7. Airspace shapefile DBF EFF_DATE mismatch -> FAIL CLOSED
    shp_2602 = _make_minimal_valid_shp_zip(tmp_path / "shp_2602.zip", eff_date="2026/02/19")
    with pytest.raises(ValueError, match="(?i)effective date|mismatch"):
        compile_airac("2601", out_db, airspace_shp_zip=shp_2602)
    assert not out_db.exists()


def test_avn07_dof_currency_date_stamped_separately_and_validated(tmp_path: Path) -> None:
    nasr = _make_nasr_zip(tmp_path / "nasr_2601.zip", eff_date="2026/01/22")
    cifp = _make_cifp_zip(tmp_path / "cifp_2601.zip", hdr01_cycle="2601", hdr02_eff="22-JAN-2026")
    dof = _make_dof_zip(tmp_path / "dof_daily.zip", currency_line="  CURRENCY DATE: 01/25/2026\n")
    out_db = tmp_path / "openflightnav_2601.sqlite"

    rep = compile_airac("2601", out_db, nasr_zip=nasr, cifp_zip=cifp, dof_zip=dof)
    assert rep.dof_currency_date == "2026-01-25"
    assert validate_database(out_db).passed is True

    with NavDatabase(out_db) as db:
        meta = db.metadata()
        assert meta["airac_cycle"] == "2601"
        assert meta["dof_currency_date"] == "2026-01-25"
        assert meta["dof_source_cadence"] == "DAILY_ROLLING"

        prov_by_id = {p.source_id: p for p in db.provenance()}
        dof_provs = [p for sid, p in prov_by_id.items() if sid.startswith("FAA_DOF_")]
        assert len(dof_provs) == 1
        dp = dof_provs[0]
        # Must NOT falsely stamp rolling daily DOF with 28-day AIRAC effective_start/end!
        assert dp.effective_start_utc == "2026-01-25T00:00:00+00:00"
        assert dp.effective_end_utc == "ROLLING_DAILY"
        assert dp.airac_cycle != "2601"

    # Real FAA DAILY_DOF_DAT.ZIP uses 2-digit year `CURRENCY DATE = MM/DD/YY`
    dof_yy = _make_dof_zip(tmp_path / "dof_daily_yy.zip", currency_line="  CURRENCY DATE = 01/01/27\n")
    rep_yy = compile_airac("2601", tmp_path / "openflightnav_2601_yy.sqlite", nasr_zip=nasr, dof_zip=dof_yy)
    assert rep_yy.dof_currency_date == "2027-01-01"
    assert validate_database(tmp_path / "openflightnav_2601_yy.sqlite").passed is True

    # Missing CURRENCY DATE in DOF.DAT fails closed by default
    dof_nodate = _make_dof_zip(tmp_path / "dof_nodate.zip", currency_line=None)
    with pytest.raises(ValueError, match="(?i)currency date|missing"):
        compile_airac("2601", tmp_path / "bad_dof.sqlite", nasr_zip=nasr, dof_zip=dof_nodate)

    # Validation catches tampered build_metadata effective dates or DOF currency date mismatch
    tampered_db = tmp_path / "tampered.sqlite"
    tampered_db.write_bytes(out_db.read_bytes())
    conn = sqlite3.connect(str(tampered_db))
    conn.execute("UPDATE build_metadata SET value = '2026-02-19T09:01:00+00:00' WHERE key = 'effective_start_utc'")
    conn.commit()
    conn.close()
    res = validate_database(tampered_db)
    assert res.passed is False
    assert any("effective_start_utc" in e or "AIRAC" in e for e in res.errors)

    tampered_dof = tmp_path / "tampered_dof.sqlite"
    tampered_dof.write_bytes(out_db.read_bytes())
    conn = sqlite3.connect(str(tampered_dof))
    conn.execute("UPDATE build_metadata SET value = '2026-01-29' WHERE key = 'dof_currency_date'")
    conn.commit()
    conn.close()
    res_dof = validate_database(tampered_dof)
    assert res_dof.passed is False
    assert any("dof_currency_date" in e.lower() or "dof" in e.lower() for e in res_dof.errors)


# ---------------------------------------------------------------------------
# AVN-08: DBF & SHP Binary Parser Bounds Validation
# ---------------------------------------------------------------------------


def test_avn08_dbf_bounds_validation_blocks_infinite_loop_and_oob() -> None:
    # 1. record_len == 0 with huge num_records (previously caused unbounded loop DoS!)
    dbf_zero_rec = bytearray(64)
    struct.pack_into("<IHH", dbf_zero_rec, 4, 200_000, 33, 0)
    dbf_zero_rec[32] = 0x0D
    with pytest.raises(ValueError, match="(?i)record_len"):
        _read_dbf_records(bytes(dbf_zero_rec))

    # 2. header_len < 32
    dbf_small_hdr = bytearray(64)
    struct.pack_into("<IHH", dbf_small_hdr, 4, 0, 16, 10)
    with pytest.raises(ValueError, match="(?i)header_len"):
        _read_dbf_records(bytes(dbf_small_hdr))

    # 3. header_len > file_size
    dbf_big_hdr = bytearray(40)
    struct.pack_into("<IHH", dbf_big_hdr, 4, 0, 200, 10)
    with pytest.raises(ValueError, match="(?i)header_len"):
        _read_dbf_records(bytes(dbf_big_hdr))

    # 4. header_len + num_records * record_len > file_size
    dbf_oob_recs = bytearray(65)
    struct.pack_into("<IHH", dbf_oob_recs, 4, 50, 33, 10)
    dbf_oob_recs[32] = 0x0D
    with pytest.raises(ValueError, match="(?i)bounds|size|num_records|record"):
        _read_dbf_records(bytes(dbf_oob_recs))

    # 5. File < 32 bytes
    with pytest.raises(ValueError):
        _read_dbf_records(b"\x03" * 10)

    # 6. Field total length exceeding record_len
    dbf_bad_fields = bytearray(32 + 32 + 1 + 5)
    struct.pack_into("<IHH", dbf_bad_fields, 4, 1, 65, 5)
    dbf_bad_fields[32:36] = b"NAME"
    dbf_bad_fields[32 + 11] = ord("C")
    dbf_bad_fields[32 + 16] = 20  # 1 + 20 > record_len(5)
    dbf_bad_fields[64] = 0x0D
    with pytest.raises(ValueError, match="(?i)field|record_len"):
        _read_dbf_records(bytes(dbf_bad_fields))


def test_avn08_shp_bounds_validation_blocks_oob_and_non_monotonic_parts() -> None:
    def _wrap_shp_record(content: bytes, words_override: int | None = None) -> bytes:
        hdr = bytearray(100)
        struct.pack_into(">I", hdr, 0, 9994)
        words = (len(content) // 2) if words_override is None else words_override
        return bytes(hdr) + struct.pack(">II", 1, words) + content

    # 1. File smaller than 100-byte header
    with pytest.raises(ValueError):
        _iter_shp_polygons(b"\x00" * 50)

    # 2. content_words < 2 (cannot hold 4-byte shape_type)
    with pytest.raises(ValueError):
        _iter_shp_polygons(_wrap_shp_record(b"\x00\x00", words_override=1))

    # 3. Truncated record (content_words exceeds file length)
    with pytest.raises(ValueError):
        _iter_shp_polygons(_wrap_shp_record(b"\x05\x00\x00\x00", words_override=500))

    # 4. Polygon header truncated (< 44 bytes)
    with pytest.raises(ValueError):
        _iter_shp_polygons(_wrap_shp_record(struct.pack("<I", 5) + b"\x00" * 20))

    # 5. Inflated num_parts / num_points exceeding record length
    bad_counts = struct.pack("<I4dII", 5, 0.0, 0.0, 1.0, 1.0, 0x10000000, 4)
    with pytest.raises(ValueError):
        _iter_shp_polygons(_wrap_shp_record(bad_counts))

    # 6. parts[] out of bounds (> num_points)
    pts = struct.pack("<8d", 0.0, 0.0, 1.0, 0.0, 1.0, 1.0, 0.0, 0.0)
    bad_part_oob = struct.pack("<I4dII", 5, 0.0, 0.0, 1.0, 1.0, 1, 4) + struct.pack("<I", 99) + pts
    with pytest.raises(ValueError):
        _iter_shp_polygons(_wrap_shp_record(bad_part_oob))

    # 7. Non-monotonic parts[] (e.g. [0, 3, 2])
    bad_part_mono = struct.pack("<I4dII", 5, 0.0, 0.0, 1.0, 1.0, 3, 4) + struct.pack("<3I", 0, 3, 2) + pts
    with pytest.raises(ValueError):
        _iter_shp_polygons(_wrap_shp_record(bad_part_mono))

    # 8. Valid polygon still parses cleanly
    good_poly = struct.pack("<I4dII", 5, 0.0, 0.0, 1.0, 1.0, 1, 4) + struct.pack("<I", 0) + pts
    parsed = _iter_shp_polygons(_wrap_shp_record(good_poly))
    assert len(parsed) == 1
    assert len(parsed[0][1]) == 1


# ---------------------------------------------------------------------------
# AVN-09: GitHub Actions Hardening (No Shell Injection, Split Jobs, SHA Pins)
# ---------------------------------------------------------------------------


def test_avn09_workflows_hardened_and_sha_pinned() -> None:
    airac_yml = (REPO_ROOT / ".github" / "workflows" / "airac-update.yml").read_text(encoding="utf-8")
    ci_yml = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

    # 1. Never interpolate ${{ inputs.airac_cycle }} directly inside shell run: blocks
    #    (it must only appear in env: / if:, never inside run: script lines)
    in_run_block = False
    run_indent = 0
    for line in airac_yml.splitlines():
        stripped = line.lstrip()
        indent = len(line) - len(stripped)
        if re.match(r"^-?\s*run:\s*", stripped):
            in_run_block = True
            run_indent = indent
            assert "${{ inputs." not in stripped, f"Direct input interpolation in run: {line!r}"
            continue
        if in_run_block:
            if stripped and indent <= run_indent:
                in_run_block = False
            else:
                assert "${{ inputs." not in line, f"Direct input interpolation in run script: {line!r}"

    # 2. airac-update.yml passes inputs.airac_cycle via env: and validates ^[0-9]{4}$
    assert re.search(r"env:\s*\n\s+[A-Z0-9_]+:\s*\$\{\{\s*inputs\.airac_cycle\s*\}\}", airac_yml)
    assert "^[0-9]{4}$" in airac_yml

    # 3. Split build (contents: read) and publish (contents: write, id-token: write, attestations: write) jobs
    assert re.search(r"(?m)^\s{2}permissions:\s*\n\s{4}contents:\s*read\b", airac_yml) or re.search(
        r"(?m)^\s{4}permissions:\s*\n\s{6}contents:\s*read\b", airac_yml
    )
    assert "id-token: write" in airac_yml
    assert "attestations: write" in airac_yml
    assert re.search(r"(?m)^\s{4}needs:\s*", airac_yml)
    # Top-level must NOT grant contents: write
    top_section = airac_yml.split("\njobs:")[0]
    assert "contents: write" not in top_section

    # 4. SHA-pinned actions across BOTH workflows (40-hex commit SHA on every uses:)
    sha_pin_re = re.compile(r"uses:\s*[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+@[0-9a-f]{40}\b")
    for wf_name, wf_text in (("airac-update.yml", airac_yml), ("ci.yml", ci_yml)):
        uses_lines = [ln.strip() for ln in wf_text.splitlines() if re.match(r"^\s*-?\s*uses:\s*", ln)]
        assert uses_lines, f"No uses: entries found in {wf_name}"
        for uline in uses_lines:
            assert sha_pin_re.search(uline), f"Action not SHA-pinned in {wf_name}: {uline}"

    # 5. Every actions/checkout step sets persist-credentials: false
    for wf_name, wf_text in (("airac-update.yml", airac_yml), ("ci.yml", ci_yml)):
        checkout_matches = list(re.finditer(r"uses:\s*actions/checkout@[0-9a-f]{40}", wf_text))
        assert checkout_matches, f"No SHA-pinned actions/checkout in {wf_name}"
        for m in checkout_matches:
            window = wf_text[m.end() : m.end() + 200]
            assert "persist-credentials: false" in window, (
                f"Missing persist-credentials: false on actions/checkout in {wf_name}"
            )

    # 6. SHA-pinned actions/attest-build-provenance in airac-update.yml
    assert re.search(r"uses:\s*actions/attest-build-provenance@[0-9a-f]{40}\b", airac_yml)
