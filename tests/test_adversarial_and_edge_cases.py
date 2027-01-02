"""Adversarial, malformed-input, atomic-safety, geometry, IGRF, and CLI tests."""

from __future__ import annotations

import json
import math
import struct
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import pytest

from openflightnav import (
    AiracCatalog,
    DataQuality,
    IGRFModel,
    NavDatabase,
    SightLineAdapter,
    compile_airac,
    validate_database,
)
from openflightnav.cli import main as cli_main
from openflightnav.compiler.airspace import _rings_to_geojson
from openflightnav.compiler.cifp import (
    parse_arinc_alt,
    parse_arinc_lat,
    parse_arinc_lat_hr,
    parse_arinc_lon,
    parse_arinc_lon_hr,
    parse_arinc_mag_var,
)
from openflightnav.geo import (
    bounding_boxes_deg,
    enu_to_runway_frame,
    point_in_geojson_geometry,
)


def _pad132(s: str) -> str:
    return (s + " " * 132)[:132] + "\n"


def _make_minimal_nasr(path: Path, *, include_missing_coord: bool = False, disp_lat: str = "") -> None:
    apt_csv = (
        "EFF_DATE,SITE_NO,SITE_TYPE_CODE,ARPT_ID,ICAO_ID,ARPT_NAME,CITY,STATE_CODE,COUNTRY_CODE,"
        "OWNERSHIP_TYPE_CODE,FACILITY_USE_CODE,LAT_DECIMAL,LONG_DECIMAL,ELEV,MAG_VARN,"
        "MAG_HEMIS,TPA,TWR_TYPE_CODE,CTAF_FREQ,UNICOM_FREQ,FSS_NAME,CHART_NAME,FUEL_TYPES,"
        "BCN_LENS_COLOR,ARPT_STATUS\n"
        "2026/01/22,10001.,A,TST,KTST,TEST FIELD,TEST CITY,AZ,US,PU,PU,33.500000,-112.000000,"
        "1200,10,E,1000,NON-ATCT,122.8,122.8,PRESCOTT,PHOENIX,100LL,CG,O\n"
        "2026/01/22,10002.,A,ANT,KANT,ANTIMERIDIAN STRIP,SHEMYA,AK,US,PU,PU,52.700000,179.920000,"
        "100,5,E,1000,NON-ATCT,122.9,,ANCHORAGE,ALEUTIAN,,CG,O\n"
    )
    if include_missing_coord:
        apt_csv += (
            "2026/01/22,10003.,A,BAD,KBAD,MISSING COORD FIELD,NOWHERE,AZ,US,PR,PR,,,"
            "500,10,E,,NON-ATCT,,,,,,O\n"
        )

    rwy_csv = (
        "SITE_NO,SITE_TYPE_CODE,ARPT_ID,RWY_ID,RWY_LEN,RWY_WIDTH,SURFACE_TYPE_CODE,COND,"
        "TREATMENT_CODE,RWY_LGT_CODE\n"
        "10001.,A,TST,09/27,5000,75,ASPH,GOOD,NONE,MIRL\n"
    )
    # Deliberately omit TRUE_ALIGNMENT on 09 to test derived heading from reciprocal endpoint!
    rwy_end_csv = (
        "SITE_NO,SITE_TYPE_CODE,ARPT_ID,RWY_ID,RWY_END_ID,LAT_DECIMAL,LONG_DECIMAL,"
        "LAT_DISPLACED_THR_DECIMAL,LONG_DISPLACED_THR_DECIMAL,DISPLACED_THR_LEN,"
        "RWY_END_ELEV,TRUE_ALIGNMENT,RIGHT_HAND_TRAFFIC_PAT_FLAG,VISUAL_GLIDE_PATH_ANGLE,ILS_TYPE\n"
        f"10001.,A,TST,09/27,09,33.500000,-112.010000,{disp_lat},{'-112.008000' if disp_lat else ''},{'600' if disp_lat else '0'},1200,,N,3.00,\n"
        "10001.,A,TST,09/27,27,33.500000,-111.993500,,,0,1200,270.0,Y,3.00,\n"
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("APT_BASE.csv", apt_csv)
        zf.writestr("APT_RWY.csv", rwy_csv)
        zf.writestr("APT_RWY_END.csv", rwy_end_csv)


def test_atomic_compile_preserves_existing_valid_db_on_failure(tmp_path: Path) -> None:
    """A failed or corrupted compile MUST NEVER clobber an existing valid database."""
    nasr_ok = tmp_path / "nasr_ok.zip"
    _make_minimal_nasr(nasr_ok)
    out_db = tmp_path / "openflightnav_2601.sqlite"

    rep = compile_airac("2601", out_db, nasr_zip=nasr_ok, write_manifest=True)
    orig_bytes = out_db.read_bytes()
    assert (tmp_path / "openflightnav_2601.sqlite.sha256").is_file()
    assert (tmp_path / "openflightnav_2601.manifest.json").is_file()

    # Now attempt an update using a corrupt ZIP targeting the exact same output path
    bad_zip = tmp_path / "corrupt.zip"
    bad_zip.write_bytes(b"NOT A VALID ZIP ARCHIVE")
    with pytest.raises(zipfile.BadZipFile):
        compile_airac("2601", out_db, nasr_zip=bad_zip)

    # Original DB must be 100% untouched and zero staging .tmp files may remain
    assert out_db.read_bytes() == orig_bytes
    assert validate_database(out_db).passed is True
    assert list(tmp_path.glob("*.tmp.*")) == []
    assert rep.sha256


def test_malformed_inputs_anomalies_and_cifp_pp_waas_parsing(tmp_path: Path) -> None:
    """Verify missing coords, derived headings, NASR-vs-CIFP conflict detection, and PP FAS units."""
    nasr_zip = tmp_path / "nasr.zip"
    _make_minimal_nasr(nasr_zip, include_missing_coord=True, disp_lat="33.500000")

    # Build CIFP with:
    # 1) PG threshold deliberately shifted ~111 m north of NASR displaced threshold -> CONFLICT!
    # 2) PF missed-approach IAP leg with speed & altitude constraints
    # 3) PP cont '1' (0.0001" LTP, Meters TCH = 16.8 m -> 55.12 ft) + cont '2' (WAAS ch 87128)
    pg = list(" " * 132)
    pg[0:6] = list("SUSAP ")
    pg[6:13] = list("KTSTK2G")
    pg[13:18] = list("RW09 ")
    pg[21:22] = list("0")
    pg[32:41] = list("N33300360")  # 33.501000 (~111 m north of 33.500000)
    pg[41:51] = list("W112002880")  # -112.008000

    pf = list(" " * 132)
    pf[0:6] = list("SUSAP ")
    pf[6:13] = list("KTSTK2F")
    pf[13:19] = list("R09   ")
    pf[19:20] = list("R")
    pf[26:29] = list("050")
    pf[29:34] = list("MISSD")
    pf[34:36] = list("K2")
    pf[38:39] = list("0")
    pf[39:43] = list("  M ")  # Missed approach marker
    pf[43:44] = list("L")
    pf[47:49] = list("DF")
    pf[82:83] = list("B")
    pf[84:89] = list("05000")
    pf[89:94] = list("03000")
    pf[99:102] = list("180")

    pp1 = list(" " * 132)
    pp1[0:6] = list("SUSAP ")
    pp1[6:13] = list("KTSTK2P")
    pp1[13:19] = list("R09   ")
    pp1[19:24] = list("RW09 ")
    pp1[26:27] = list("1")
    pp1[28:30] = list("00")
    pp1[37:48] = list("N3330000050")  # 33.500001388...
    pp1[48:60] = list("W11200288000")
    pp1[60:66] = list("003658")  # 365.8 m
    pp1[66:70] = list("0300")  # 3.00 deg
    pp1[102:108] = list("000168")  # 16.8 m -> 55.12 ft
    pp1[108:109] = list("M")
    pp1[115:123] = list("DEADBEEF")

    pp2 = list(" " * 132)
    pp2[0:6] = list("SUSAP ")
    pp2[6:13] = list("KTSTK2P")
    pp2[13:19] = list("R09   ")
    pp2[19:24] = list("RW09 ")
    pp2[26:27] = list("2")
    pp2[56:61] = list("87128")

    cifp_zip = tmp_path / "cifp.zip"
    with zipfile.ZipFile(cifp_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "FAACIFP18",
            _pad132("HDR01FAACIFP18         P0132       2601")
            + _pad132("HDR0222-JAN-2026 19-FEB-2026")
            + _pad132("".join(pg))
            + _pad132("".join(pf))
            + _pad132("".join(pp1))
            + _pad132("".join(pp2)),
        )

    # DOF with duplicate OAS, header line, and low/high obstacles
    dof_zip = tmp_path / "dof.zip"
    dof_txt = (
        "  CURRENCY DATE: 01/22/2026\n"
        "HEADER LINE IGNORED\n"
        "04-111111 O US AZ TEST             33 30 00.00N 112 00 00.00W TOWER              1 00090 01290 N 1 1 N 2024AWP0001\n"
        "04-111111 O US AZ TEST             33 30 00.00N 112 00 00.00W TOWER              1 00090 01290 N 1 1 N 2024AWP0001\n"
        "04-222222 O US AZ TEST             33 30 05.00N 112 00 05.00W STACK              1 00350 01550 R 1 1 M 2024AWP0002\n"
    )
    with zipfile.ZipFile(dof_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("DOF.DAT", dof_txt)

    out_db = tmp_path / "test_2601.sqlite"
    rep = compile_airac("2601", out_db, nasr_zip=nasr_zip, cifp_zip=cifp_zip, dof_zip=dof_zip, min_obstacle_agl_ft=100)
    assert rep.table_counts["obstacles"] == 1  # 90 ft filtered out, duplicate OAS deduplicated

    with NavDatabase(out_db) as db:
        # Missing-coord airport skipped & logged; threshold conflict logged
        anoms = db.anomalies()
        cats = {a.category for a in anoms}
        assert "MISSING_COORDINATE" in cats
        assert "RUNWAY_THRESHOLD_DISCREPANCY" in cats

        # Derived heading on RWY 09 (eastbound ~90 deg)
        ends = {e.rwy_end_id: e for e in db.get_runway_ends("KTST")}
        assert ends["09"].quality == DataQuality.DERIVED
        assert ends["09"].true_hdg_deg is not None and abs(ends["09"].true_hdg_deg - 90.0) < 1.0

        # Procedure leg semantics
        legs = db.get_procedures("KTST", proc_type="IAP")
        assert len(legs) == 1
        assert legs[0].is_missed_approach is True
        assert legs[0].alt_desc == "B" and legs[0].alt1_ft == 5000 and legs[0].alt2_ft == 3000
        assert legs[0].speed_kt == 180

        # WAAS FAS cont-1 + cont-2 merge + meters->feet TCH conversion
        fas = db.get_fas_blocks("KTST")
        assert len(fas) == 1
        assert fas[0].waas_channel == 87128
        assert fas[0].operation_type == 0
        assert fas[0].tch_ft is not None and abs(fas[0].tch_ft - 55.12) < 0.05
        assert fas[0].ltp_lat_deg is not None and abs(fas[0].ltp_lat_deg - (33.5 + 0.005 / 3600.0)) < 1e-8

        # Antimeridian wrapping: query from -179.92W must find KANT at +179.92E (~6 NM away!)
        near_anti = db.nearby_airports(52.7000, -179.9200, radius_nm=20.0)
        assert any(a.ident == "KANT" for a in near_anti)


def test_multipolygon_disjoint_outer_rings_and_hole() -> None:
    """ESRI Shapefile CW outer rings + CCW hole must become MultiPolygon and test accurately."""
    # Outer 1 (CW): [0..10, 0..10], Hole 1 (CCW): [3..7, 3..7], Outer 2 (CW): [20..30, 0..10]
    outer1 = [[0.0, 0.0], [0.0, 10.0], [10.0, 10.0], [10.0, 0.0], [0.0, 0.0]]
    hole1 = [[3.0, 3.0], [7.0, 3.0], [7.0, 7.0], [3.0, 7.0], [3.0, 3.0]]
    outer2 = [[20.0, 0.0], [20.0, 10.0], [30.0, 10.0], [30.0, 0.0], [20.0, 0.0]]
    geom = _rings_to_geojson([outer1, hole1, outer2])
    assert geom["type"] == "MultiPolygon"
    assert len(geom["coordinates"]) == 2
    assert point_in_geojson_geometry(1.0, 1.0, geom) is True
    assert point_in_geojson_geometry(5.0, 5.0, geom) is False  # inside hole!
    assert point_in_geojson_geometry(25.0, 5.0, geom) is True  # inside disjoint outer 2!
    assert point_in_geojson_geometry(15.0, 5.0, geom) is False


def test_arinc_parsers_and_antimeridian_boxes() -> None:
    assert parse_arinc_alt("FL180") == (18000.0, "FL")
    assert parse_arinc_alt("03500") == (3500.0, "MSL")
    assert parse_arinc_alt("1200A") == (1200.0, "AGL")
    assert parse_arinc_alt("GND") == (0.0, "SFC")
    assert parse_arinc_alt("UNLTD") == (None, "UNL")
    assert parse_arinc_alt("BAD!") == (None, "UNK")
    assert parse_arinc_lat("BAD") is None
    assert parse_arinc_lon("BAD") is None
    assert parse_arinc_lat_hr("N3950274020") is not None
    assert parse_arinc_lon_hr("W10443359630") is not None
    assert parse_arinc_mag_var("W0125") == -12.5
    assert parse_arinc_mag_var("E0097") == 9.7
    assert parse_arinc_mag_var("T0000") == 0.0
    assert len(bounding_boxes_deg(52.7, 179.5, 100.0)) == 2
    assert len(bounding_boxes_deg(52.7, -179.5, 100.0)) == 2
    assert len(bounding_boxes_deg(33.6, -112.0, 25.0)) == 1


def test_igrf14_global_hemispheres_and_secular_variation() -> None:
    """Verify IGRF-14 signs, magnitudes, and secular drift across all four hemispheres."""
    m = IGRFModel()
    # London (N/W -> near 0°/+1° E in 2025-2026)
    lon_25 = m.evaluate(51.5074, -0.1278, when=2025.0)
    lon_28 = m.evaluate(51.5074, -0.1278, when=2028.0)
    assert -1.0 < lon_25.declination_deg < 3.0
    assert lon_28.declination_deg > lon_25.declination_deg  # Eastward secular drift in UK
    assert 60.0 < lon_25.inclination_deg < 70.0

    # Sydney (S/E -> +12° to +13° E, negative inclination in Southern Hemisphere)
    syd = m.evaluate(-33.8688, 151.2093, when=2026.0)
    assert 11.5 < syd.declination_deg < 14.0
    assert -70.0 < syd.inclination_deg < -58.0

    # Equator Quito (near 0° inclination)
    eq = m.evaluate(-0.1807, -78.4678, when=2026.0)
    assert -10.0 < eq.declination_deg < 5.0
    assert abs(eq.inclination_deg) < 25.0


def test_cli_end_to_end_and_missing_wind_terrain_flags(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    nasr_zip = tmp_path / "nasr.zip"
    _make_minimal_nasr(nasr_zip)
    out_db = tmp_path / "cli_2601.sqlite"
    gj_out = tmp_path / "region.geojson"

    assert cli_main(["airac", "--cycle", "2601"]) == 0
    assert "2026-01-22" in capsys.readouterr().out

    assert cli_main(["magvar", "33.6883", "-112.0826", "--year", "2026.0"]) == 0
    assert "IGRF-14" in capsys.readouterr().out

    assert cli_main(["compile", "--cycle", "2601", "--nasr", str(nasr_zip), "--write-manifest", "--output", str(out_db)]) == 0
    capsys.readouterr()
    assert cli_main(["validate", str(out_db)]) == 0
    val_out = json.loads(capsys.readouterr().out)
    assert val_out["passed"] is True

    assert cli_main(["query", str(out_db), "--airport", "KTST"]) == 0
    assert "TEST FIELD" in capsys.readouterr().out

    assert cli_main(["query", str(out_db), "--near", "33.5", "-112.0", "--radius-nm", "15"]) == 0
    assert "KTST" in capsys.readouterr().out

    assert cli_main(["export-geojson", str(out_db), "33.5", "-112.0", "--radius-nm", "15", "--output", str(gj_out)]) == 0
    assert gj_out.is_file()

    # SightLine missing wind & missing terrain explicit flags + rotation invariance
    cat_dir = tmp_path / "cat"
    cat_dir.mkdir()
    out_db.rename(cat_dir / "openflightnav_2601.sqlite")
    with AiracCatalog(cat_dir) as cat:
        ad = SightLineAdapter(cat)
        ctx = ad.query_track_context(
            33.505, -112.005, 2200.0, 90.0, 85.0,
            datetime(2026, 2, 1, 12, 0, tzinfo=timezone.utc),
        )
        g = ad.build_context_graph(ctx)
        assert float(g["ego_global"][2]) == 0.0  # has_terrain == 0 (explicit missing)
        assert float(g["runway_nodes"][0][10]) == 0.0  # has_wind == 0 (explicit missing)
        assert not any(math.isnan(float(x)) for x in g["ego_global"])
        # Verify rigid rotation invariance on synthetic ENU vector
        x1, y1, _ = enu_to_runway_frame(100.0, 200.0, 0.0, 45.0, chirality=-1)
        # Rotate both point and heading by +90 deg clockwise: (E, N) -> (N, -E)
        x2, y2, _ = enu_to_runway_frame(200.0, -100.0, 0.0, 135.0, chirality=-1)
        assert abs(x1 - x2) < 1e-6 and abs(y1 - y2) < 1e-6

    # Synthetic HGT void sentinel check
    void_tile = tmp_path / "N33W113.hgt"
    void_tile.write_bytes(struct.pack(">9h", *([-32768] * 9)))
    from openflightnav.terrain import SrtmHgtTerrainProvider

    s_void = SrtmHgtTerrainProvider(tmp_path).sample(33.5, -112.5)
    assert s_void.quality == DataQuality.UNCERTAIN and s_void.elev_ft_msl is None
