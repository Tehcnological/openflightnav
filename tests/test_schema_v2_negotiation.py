"""Schema v2 DDL, schema version negotiation (v1/v2/v3), and additive compatibility tests."""

from __future__ import annotations

import sqlite3
import zipfile
from pathlib import Path

import pytest

from openflightnav import (
    SCHEMA_VERSION,
    GeometryStatus,
    Navaid,
    NavDatabase,
    ProcedureLeg,
    compile_airac,
    validate_database,
)


def _make_tiny_archives(base_dir: Path) -> dict[str, Path]:
    nasr_zip = base_dir / "nasr.zip"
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
            "TREATMENT_CODE,RWY_LGT_CODE\n",
        )
        zf.writestr(
            "APT_RWY_END.csv",
            "SITE_NO,SITE_TYPE_CODE,ARPT_ID,RWY_ID,RWY_END_ID,LAT_DECIMAL,LONG_DECIMAL,"
            "DISPLACED_THR_LAT_DECIMAL,DISPLACED_THR_LONG_DECIMAL,DISPLACED_THR_LEN,"
            "RWY_END_ELEV,TRUE_ALIGNMENT,RIGHT_HAND_TRAFFIC_PAT_FLAG,VISUAL_GLIDE_PATH_ANGLE,ILS_TYPE\n",
        )
    wp = list(" " * 132)
    wp[0:6] = list("SUSAP ")
    wp[6:13] = list("KDVTK2C")
    wp[13:18] = list("JALOP")
    wp[19:22] = list("K20")
    wp[26:29] = list("R  ")
    wp[32:41] = list("N33410000")
    wp[41:51] = list("W112100000")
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
    hdr01 = ("HDR01FAACIFP18         P0132       2601" + " " * 132)[:132]
    hdr02 = ("HDR0222-JAN-2026 19-FEB-2026" + " " * 132)[:132]
    cifp_zip = base_dir / "cifp.zip"
    with zipfile.ZipFile(cifp_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("FAACIFP18", hdr01 + "\n" + hdr02 + "\n" + "".join(wp) + "\n" + "".join(iap) + "\n")
    return {"nasr": nasr_zip, "cifp": cifp_zip}


def test_schema_v2_version_and_v1_dataclass_deserialization_compat() -> None:
    """Verify SightLine v1 tile caches (`ProcedureLeg(**v1_dict)`, `Navaid(**v1_dict)`) stay unbroken."""
    assert SCHEMA_VERSION == "2.1.0"

    v1_leg_dict = {
        "id": 1,
        "area_code": "USA",
        "airport_id": "KDVT",
        "proc_type": "IAP",
        "proc_id": "R07R",
        "route_type": "R",
        "transition_id": "",
        "seq_no": 10,
        "fix_ident": "JALOP",
        "fix_region": "K2",
        "path_term": "IF",
        "turn_dir": "",
        "alt_desc": "+",
        "alt1_ft": 3500,
        "alt2_ft": None,
        "speed_kt": None,
        "is_missed_approach": False,
        "fix_lat_deg": 33.6833,
        "fix_lon_deg": -112.1667,
        "source_id": "FAA_CIFP_2601",
    }
    leg = ProcedureLeg(**v1_leg_dict)
    assert leg.fix_ident == "JALOP"
    assert leg.course_deg is None
    assert leg.is_flyover is False

    v1_nav_dict = {
        "id": 1,
        "area_code": "USA",
        "nav_kind": "VHF",
        "ident": "PXR",
        "icao_region": "K2",
        "freq_khz_or_10khz": "11560",
        "nav_class": "VT H",
        "lat_deg": 33.4331,
        "lon_deg": -111.9700,
        "mag_var_deg": 10.0,
        "name": "PHOENIX",
        "source_id": "FAA_CIFP_2601",
        "distance_nm": 12.3,
    }
    nav = Navaid(**v1_nav_dict)
    assert nav.ident == "PXR"
    assert nav.dme_lat_deg is None
    assert nav.station_decl_deg is None


def test_schema_version_negotiation_v1_v2_and_unsupported_v3(tmp_path: Path) -> None:
    """Verify NavDatabase & validate_database negotiate v2, legacy v1, and reject unsupported v3."""
    files = _make_tiny_archives(tmp_path)
    db_v2 = tmp_path / "openflightnav_v2.sqlite"
    compile_airac("2601", db_v2, nasr_zip=files["nasr"], cifp_zip=files["cifp"])

    # 1. Schema v2.1 opens & validates cleanly
    val_v2 = validate_database(db_v2)
    assert val_v2.passed is True, val_v2.errors
    with NavDatabase(db_v2) as db:
        assert db.schema_version == "2.1.0"
        assert db.schema_major == 2
        assert db.schema_minor == 1
        assert db.has_localizers is True
        assert db.has_gbas_paths is True
        assert db.has_procedure_geometries is True

    # 1b. Simulated Schema v2.0.0 database (without gbas_paths table) opens & validates cleanly
    db_v20 = tmp_path / "openflightnav_v20_compat.sqlite"
    db_v20.write_bytes(db_v2.read_bytes())
    conn = sqlite3.connect(str(db_v20))
    conn.execute("UPDATE build_metadata SET value = '2.0.0' WHERE key = 'schema_version'")
    conn.execute("DROP TABLE gbas_paths")
    conn.commit()
    conn.close()

    val_v20 = validate_database(db_v20)
    assert val_v20.passed is True, val_v20.errors
    with NavDatabase(db_v20) as db:
        assert db.schema_version == "2.0.0"
        assert db.schema_major == 2
        assert db.schema_minor == 0
        assert db.has_gbas_paths is False
        assert db.get_gbas_paths("KDVT") == []
        assert len(db.get_procedures("KDVT")) == 1

    # 2. Simulated legacy Schema v1 database (without localizers / procedure_leg_geometries)
    db_v1 = tmp_path / "openflightnav_v1_legacy.sqlite"
    db_v1.write_bytes(db_v2.read_bytes())
    conn = sqlite3.connect(str(db_v1))
    conn.execute("UPDATE build_metadata SET value = '1.0.0' WHERE key = 'schema_version'")
    conn.execute("DROP TABLE localizers")
    conn.execute("DROP TABLE procedure_leg_geometries")
    conn.execute("DROP TABLE rtree_procedure_geoms")
    conn.commit()
    conn.close()

    val_v1 = validate_database(db_v1)
    assert val_v1.passed is True, val_v1.errors
    assert any("legacy Schema v1" in w for w in val_v1.warnings)
    with NavDatabase(db_v1) as db:
        assert db.schema_version == "1.0.0"
        assert db.schema_major == 1
        assert db.has_localizers is False
        assert db.has_procedure_geometries is False
        assert db.get_localizers("KDVT") == []
        assert db.get_procedure_geometries("KDVT") == []
        assert db.nearby_procedure_geometries(33.6883, -112.0826) == []
        assert len(db.get_procedures("KDVT")) == 1

    # 3. Unsupported future Schema v3 MUST be rejected cleanly
    db_v3 = tmp_path / "openflightnav_v3_future.sqlite"
    db_v3.write_bytes(db_v2.read_bytes())
    conn = sqlite3.connect(str(db_v3))
    conn.execute("UPDATE build_metadata SET value = '3.0.0' WHERE key = 'schema_version'")
    conn.commit()
    conn.close()

    val_v3 = validate_database(db_v3)
    assert val_v3.passed is False
    assert any("Unsupported schema_version" in e for e in val_v3.errors)
    with pytest.raises(ValueError, match="Unsupported OpenFlightNav database schema_version"):
        NavDatabase(db_v3)


def test_validator_rejects_fabricated_geometry_on_conditional_leg(tmp_path: Path) -> None:
    """Validation gate MUST fail if any CONDITIONAL leg stores non-NULL geometry_geojson."""
    files = _make_tiny_archives(tmp_path)
    db_bad = tmp_path / "openflightnav_fabricated.sqlite"
    compile_airac("2601", db_bad, nasr_zip=files["nasr"], cifp_zip=files["cifp"])

    conn = sqlite3.connect(str(db_bad))
    conn.execute(
        """INSERT INTO procedure_leg_geometries (
            leg_id, leg_uid, airport_id, proc_type, proc_id, route_type,
            transition_id, seq_no, path_term, geom_status, status_reason,
            geometry_geojson, source_id
        ) VALUES (
            999999, '2601:KDVT:SID:TEST:1:RW07R:10', 'KDVT', 'SID', 'TEST', '1',
            'RW07R', 10, 'VA', ?, 'Synthetic test',
            '{"type":"LineString","coordinates":[[-112.0,33.6],[-112.1,33.7]]}', 'TEST'
        )""",
        (GeometryStatus.CONDITIONAL.value,),
    )
    conn.commit()
    conn.close()

    val = validate_database(db_bad)
    assert val.passed is False
    assert any("Non-fabrication violation" in e for e in val.errors)
