"""Self-contained CI-safe end-to-end tests: compiler, validation, catalog, and SightLine adapter."""

from __future__ import annotations

import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import pytest

from openflightnav import (
    AiracCatalog,
    CurrencyStatus,
    NavDatabase,
    SightLineAdapter,
    compile_airac,
    validate_database,
)


def _build_synthetic_faa_archives(base_dir: Path) -> dict[str, Path]:
    """Create minimal spec-accurate FAA NASR, CIFP, ADDS, and DOF ZIP archives."""
    nasr_zip = base_dir / "nasr_2601.zip"
    with zipfile.ZipFile(nasr_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "APT_BASE.csv",
            "EFF_DATE,SITE_NO,SITE_TYPE_CODE,ARPT_ID,ICAO_ID,ARPT_NAME,CITY,STATE_CODE,COUNTRY_CODE,"
            "OWNERSHIP_TYPE_CODE,FACILITY_USE_CODE,LAT_DECIMAL,LONG_DECIMAL,ELEV,MAG_VARN,"
            "MAG_HEMIS,TPA,TWR_TYPE_CODE,CTAF_FREQ,UNICOM_FREQ,FSS_NAME,CHART_NAME,FUEL_TYPES,"
            "BCN_LENS_COLOR,ARPT_STATUS\n"
            "2026/01/22,00816.,A,DVT,KDVT,PHOENIX DEER VALLEY,PHOENIX,AZ,US,PU,PU,33.6883056,-112.0825556,"
            "1478,10,E,1000,ATCT,118.4,122.95,PRESCOTT,PHOENIX,100LL,CG,O\n",
        )
        zf.writestr(
            "APT_RWY.csv",
            "SITE_NO,SITE_TYPE_CODE,ARPT_ID,RWY_ID,RWY_LEN,RWY_WIDTH,SURFACE_TYPE_CODE,COND,"
            "TREATMENT_CODE,RWY_LGT_CODE\n"
            "00816.,A,DVT,07L/25R,4500,75,ASPH,GOOD,NONE,MIRL\n"
            "00816.,A,DVT,07R/25L,8196,100,ASPH,GOOD,GRVD,HIRL\n",
        )
        zf.writestr(
            "APT_RWY_END.csv",
            "SITE_NO,SITE_TYPE_CODE,ARPT_ID,RWY_ID,RWY_END_ID,LAT_DECIMAL,LONG_DECIMAL,"
            "DISPLACED_THR_LAT_DECIMAL,DISPLACED_THR_LONG_DECIMAL,DISPLACED_THR_LEN,"
            "RWY_END_ELEV,TRUE_ALIGNMENT,RIGHT_HAND_TRAFFIC_PAT_FLAG,VISUAL_GLIDE_PATH_ANGLE,ILS_TYPE\n"
            "00816.,A,DVT,07L/25R,07L,33.689700,-112.090000,,,0,1456,88.0,N,3.00,\n"
            "00816.,A,DVT,07L/25R,25R,33.690200,-112.075200,,,0,1478,268.0,Y,3.00,\n"
            "00816.,A,DVT,07R/25L,07R,33.686900,-112.095000,,,0,1455,88.0,Y,3.00,ILS\n"
            "00816.,A,DVT,07R/25L,25L,33.687800,-112.068000,,,0,1475,268.0,N,3.00,\n",
        )
        zf.writestr(
            "FRQ.csv",
            "SERVICED_FACILITY,FREQ,FREQ_USE,FACILITY_TYPE,TOWER_OR_COMM_CALL\n"
            "DVT,118.4,LCL/P,ATCT,DEER VALLEY TOWER\n",
        )
        zf.writestr(
            "AWOS.csv",
            "ASOS_AWOS_ID,SITE_NO,SITE_TYPE_CODE,ASOS_AWOS_TYPE,FREQ,PHONE_NO\n"
            "DVT,00816.,A,ASOS,126.4,623-582-3221\n",
        )
        zf.writestr(
            "APT_RMK.csv",
            "SITE_NO,SITE_TYPE_CODE,ARPT_ID,ELEMENT,REMARK\n"
            "00816.,A,DVT,A110,HEAVY FLIGHT TRAINING INVOF ARPT.\n",
        )

    # Minimal ARINC 424-18 CIFP file (132-byte fixed-width lines)
    def pad132(s: str) -> str:
        return (s + " " * 132)[:132] + "\n"

    # VHF Navaid PXR (33 25 59.00N, 111 58 12.00W)
    nav_line = list(" " * 132)
    nav_line[0:6] = list("SUSAD ")
    nav_line[13:17] = list("PXR ")
    nav_line[19:22] = list("K20")
    nav_line[22:27] = list("11560")
    nav_line[27:32] = list("VT H ")
    nav_line[32:41] = list("N33255900")
    nav_line[41:51] = list("W111581200")
    nav_line[74:79] = list("E0100")
    nav_line[93:100] = list("PHOENIX")

    # Terminal Waypoint JALOP at KDVT
    wp_line = list(" " * 132)
    wp_line[0:6] = list("SUSAP ")
    wp_line[6:13] = list("KDVTK2C")
    wp_line[13:18] = list("JALOP")
    wp_line[19:22] = list("K20")
    wp_line[26:29] = list("R  ")
    wp_line[32:41] = list("N33410000")
    wp_line[41:51] = list("W112100000")

    # IAP Leg at KDVT using JALOP
    iap_line = list(" " * 132)
    iap_line[0:6] = list("SUSAP ")
    iap_line[6:13] = list("KDVTK2F")
    iap_line[13:19] = list("R07R  ")
    iap_line[19:20] = list("R")
    iap_line[20:25] = list("     ")
    iap_line[26:29] = list("010")
    iap_line[29:34] = list("JALOP")
    iap_line[34:36] = list("K2")
    iap_line[38:39] = list("0")
    iap_line[47:49] = list("IF")
    iap_line[82:83] = list("+")
    iap_line[84:89] = list("03500")

    hdr01 = "HDR01FAACIFP18         P0132       2601"
    hdr02 = "HDR0222-JAN-2026 19-FEB-2026"
    cifp_zip = base_dir / "cifp_2601.zip"
    with zipfile.ZipFile(cifp_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "FAACIFP18",
            pad132(hdr01)
            + pad132(hdr02)
            + pad132("".join(nav_line))
            + pad132("".join(wp_line))
            + pad132("".join(iap_line)),
        )

    # Minimal ADDS Boundary JSON (KDVT Class D polygon)
    adds_json = base_dir / "adds_2601.json"
    adds_json.write_text(
        json.dumps(
            {
                "features": [
                    {
                        "attributes": {
                            "GLOBAL_ID": "KDVT-CLASS-D",
                            "LOCAL_TYPE": "CLASS_D",
                            "NAME": "PHOENIX DEER VALLEY CLASS D",
                            "STATE": "AZ",
                            "LOWER_VAL": "0",
                            "LOWER_UOM": "FT",
                            "LOWER_CODE": "SFC",
                            "UPPER_VAL": "4000",
                            "UPPER_UOM": "FT",
                            "UPPER_CODE": "MSL",
                        },
                        "geometry": {
                            "rings": [
                                [
                                    [-112.15, 33.63],
                                    [-112.01, 33.63],
                                    [-112.01, 33.75],
                                    [-112.15, 33.75],
                                    [-112.15, 33.63],
                                ]
                            ]
                        },
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    # Minimal DOF.DAT
    dof_line = (
        "  CURRENCY DATE: 01/22/2026\n"
        "04-000001 O US AZ PHOENIX          33 41 18.00N 112 04 50.00W "
        "TOWER              1 00250 01728 R 1 1 M 2024AWP00001OE\n"
    )
    dof_zip = base_dir / "dof_2601.zip"
    with zipfile.ZipFile(dof_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("DOF.DAT", dof_line)

    return {"nasr": nasr_zip, "cifp": cifp_zip, "adds": adds_json, "dof": dof_zip}


def test_deterministic_compile_validate_and_sightline_adapter(tmp_path: Path) -> None:
    files = _build_synthetic_faa_archives(tmp_path)
    db1 = tmp_path / "openflightnav_2601_a.sqlite"
    db2 = tmp_path / "openflightnav_2601_b.sqlite"

    rep1 = compile_airac(
        "2601",
        db1,
        nasr_zip=files["nasr"],
        cifp_zip=files["cifp"],
        adds_boundary_json=files["adds"],
        dof_zip=files["dof"],
    )
    rep2 = compile_airac(
        "2601",
        db2,
        nasr_zip=files["nasr"],
        cifp_zip=files["cifp"],
        adds_boundary_json=files["adds"],
        dof_zip=files["dof"],
    )

    # Byte-for-byte deterministic compilation!
    assert rep1.sha256 == rep2.sha256
    assert rep1.crc32_hex == rep2.crc32_hex
    assert rep1.table_counts["airports"] == 1
    assert rep1.table_counts["runway_ends"] == 4
    assert rep1.table_counts["obstacles"] == 1

    # Strict validation passes
    val = validate_database(db1)
    assert val.passed is True
    assert val.checks_failed == 0

    # Offline NavDatabase queries + GeoJSON export
    with NavDatabase(db1) as db:
        apt = db.get_airport("KDVT")
        assert apt is not None and apt.is_towered is True
        ends = db.get_runway_ends("KDVT")
        assert len(ends) == 4
        # 07L/07R share parallel group P07, 25R/25L share P25; 25R & 07R are right-hand (-1)
        by_end = {e.rwy_end_id: e for e in ends}
        assert by_end["07L"].pattern_chirality == 1
        assert by_end["07R"].pattern_chirality == -1
        assert by_end["07L"].parallel_group_id == "P07"
        assert by_end["07R"].parallel_group_id == "P07"
        assert by_end["07R"].surface_polygon_json.startswith('{"type":"Polygon"')

        # Point-in-airspace check
        asp = db.airspace_at_point(33.6883, -112.0826, alt_ft_msl=2500.0)
        assert len(asp) == 1 and asp[0].airspace_class == "CLASS_D"
        assert db.airspace_at_point(33.6883, -112.0826, alt_ft_msl=5500.0) == []

        # GeoJSON export
        gj = db.export_region_geojson(33.6883, -112.0826, radius_nm=15.0)
        assert gj["type"] == "FeatureCollection"
        assert len(gj["features"]) >= 4

    # Historical AiracCatalog & SightLineAdapter
    cat_dir = tmp_path / "catalog"
    cat_dir.mkdir()
    db1.rename(cat_dir / "openflightnav_2601.sqlite")
    with AiracCatalog(cat_dir) as catalog:
        assert catalog.available_cycles() == ["2601"]
        adapter = SightLineAdapter(catalog)

        # In-window query succeeds with CURRENT currency
        ctx = adapter.query_track_context(
            lat_deg=33.6980,
            lon_deg=-112.0820,
            alt_ft_msl=2478.0,
            track_deg=268.0,
            groundspeed_kt=90.0,
            timestamp_utc=datetime(2026, 2, 1, 18, 0, tzinfo=timezone.utc),
            wind_dir_deg=260.0,
            wind_speed_kt=12.0,
        )
        assert ctx.currency.status == CurrencyStatus.CURRENT
        assert len(ctx.runway_tokens) == 4
        assert len(ctx.containing_airspace) == 1
        assert len(ctx.nearby_procedure_legs) == 1
        assert len(ctx.nearby_obstacles) == 1

        # ML Context Graph tensor shapes & zero-NaN invariants
        graph = adapter.build_context_graph(ctx, max_runways=8, max_airspace=4)
        assert graph["schema"] == "openflightnav.sightline.context_graph.v1"
        assert tuple(graph["runway_nodes"].shape) == (8, 14)
        assert tuple(graph["airspace_nodes"].shape) == (4, 8)
        assert int(graph["runway_mask"].sum()) == 4
        assert len(graph["runway_edges"]) >= 2  # Parallel edges between 07L/07R & 25L/25R

        # Out-of-window timestamp MUST fail cleanly unless allow_stale_fallback=True
        with pytest.raises(KeyError):
            adapter.query_track_context(
                33.6980, -112.0820, 2478.0, 268.0, 90.0,
                datetime(2025, 6, 1, 0, 0, tzinfo=timezone.utc),
            )
        stale_ctx = adapter.query_track_context(
            33.6980, -112.0820, 2478.0, 268.0, 90.0,
            datetime(2025, 6, 1, 0, 0, tzinfo=timezone.utc),
            allow_stale_fallback=True,
        )
        assert stale_ctx.currency.status == CurrencyStatus.NOT_YET_EFFECTIVE
        assert any("not yet effective" in w.lower() for w in stale_ctx.warnings)
