"""Real FAA AIRAC 2601 & 2613 regression tests (auto-skipped in CI if raw FAA ZIPs absent)."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

import pytest

from openflightnav import (
    AiracCatalog,
    CurrencyStatus,
    GeometryStatus,
    MagVarSource,
    NavDatabase,
    SightLineAdapter,
    export_skycake_procedures,
    export_webglass_procedures,
    validate_database,
)

CACHE_DIR = Path(os.environ.get("OFN_TEST_DB_DIR", Path(__file__).resolve().parents[1] / "cache" / "out"))
_V1_BACKUP = Path(__file__).resolve().parents[1] / "cache" / "out_v1_backup"
CACHE_V1_DIR = Path(
    os.environ.get("OFN_TEST_V1_DB_DIR", _V1_BACKUP if _V1_BACKUP.is_dir() else CACHE_DIR)
)
CACHE_V2_DIR = Path(os.environ.get("OFN_TEST_V2_DB_DIR", Path(__file__).resolve().parents[1] / "cache" / "out_v2"))
DB_2601 = CACHE_DIR / "openflightnav_2601.sqlite"
DB_2613 = CACHE_DIR / "openflightnav_2613.sqlite"
DB_V1_2613 = CACHE_V1_DIR / "openflightnav_2613.sqlite"
DB_V2_2601 = CACHE_V2_DIR / "openflightnav_2601.sqlite"
DB_V2_2613 = CACHE_V2_DIR / "openflightnav_2613.sqlite"

requires_real_2601 = pytest.mark.skipif(not DB_2601.is_file(), reason="Real FAA 2601 DB not compiled locally")
requires_real_both = pytest.mark.skipif(
    not (DB_2601.is_file() and DB_2613.is_file()),
    reason="Both real FAA 2601 & 2613 DBs not compiled locally",
)
requires_v1_and_v2 = pytest.mark.skipif(
    not (DB_V1_2613.is_file() and DB_V2_2613.is_file()),
    reason="Both Schema v1 backup and Schema v2 2613 DBs not available locally",
)
requires_v2_2613 = pytest.mark.skipif(not DB_V2_2613.is_file(), reason="Staged Schema v2 2613 DB not compiled locally")
requires_v2_both = pytest.mark.skipif(
    not (DB_V2_2601.is_file() and DB_V2_2613.is_file()),
    reason="Both staged Schema v2 2601 & 2613 DBs not compiled locally",
)


@requires_real_2601
def test_real_faa_2601_validation_and_counts() -> None:
    res = validate_database(DB_2601)
    assert res.passed is True, f"Validation errors: {res.errors}"
    assert res.summary["airports"] > 19000
    assert res.summary["navaids"] > 2400
    assert res.summary["waypoints"] > 65000
    assert res.summary["obstacles"] > 600000
    assert res.summary["rtree_airspace"] > 5000


@requires_real_2601
def test_real_faa_2601_airports_runways_procedures_airspace() -> None:
    with NavDatabase(DB_2601) as db:
        # KDVT Phoenix Deer Valley — SightLine primary testbed
        kdvt = db.get_airport("KDVT")
        assert kdvt is not None
        assert kdvt.state_code == "AZ"
        assert kdvt.is_towered is True
        ends = db.get_runway_ends("KDVT")
        end_ids = {e.rwy_end_id for e in ends}
        assert {"07L", "25R", "07R", "25L"}.issubset(end_ids)
        # Verify Phoenix Class B & Deer Valley Class D airspace present
        asp_dvt = db.airspace_at_point(kdvt.lat_deg, kdvt.lon_deg, alt_ft_msl=2500.0)
        assert any("D" in v.airspace_class for v in asp_dvt)

        # KDEN Denver Intl — procedures & WAAS FAS blocks (verify non-null WAAS channel, TCH, op_type!)
        kden = db.get_airport("KDEN")
        assert kden is not None
        assert len(db.get_procedures("KDEN", proc_type="IAP")) > 50
        kden_fas = db.get_fas_blocks("KDEN")
        assert len(kden_fas) >= 10
        assert all(f.waas_channel is not None for f in kden_fas)
        assert all(f.tch_ft is not None and 20.0 <= f.tch_ft <= 100.0 for f in kden_fas)
        assert all(f.operation_type is not None for f in kden_fas)

        # Cross-source NASR vs CIFP threshold anomalies should reflect ONLY genuine conflicts (< 25)
        assert len(db.anomalies("RUNWAY_THRESHOLD_DISCREPANCY")) < 25

        # Antimeridian wrapping check: Shemya, AK (PASY, +174.11E) within 500 NM reaches Adak (PADK, -176.65W)
        pasy = db.get_airport("PASY")
        assert pasy is not None
        near_pasy_ids = {a.ident for a in db.nearby_airports(pasy.lat_deg, pasy.lon_deg, 500.0, limit=50)}
        assert "PADK" in near_pasy_ids

        # PANC Anchorage, AK — verify US country code & Alaska state
        panc = db.get_airport("PANC")
        assert panc is not None
        assert panc.state_code == "AK"
        assert panc.country_code == "US"

        # Enroute airway V4 exists
        assert len(db.get_airway("V4")) > 10


@requires_real_both
def test_multi_cycle_historical_catalog_2601_and_2613() -> None:
    with AiracCatalog(CACHE_DIR) as cat:
        cycles = cat.available_cycles()
        assert "2601" in cycles and "2613" in cycles
        adapter = SightLineAdapter(cat)

        ctx_jan = adapter.query_track_context(
            33.6883, -112.0826, 2500.0, 250.0, 95.0,
            datetime(2026, 2, 1, 16, 0, tzinfo=timezone.utc),
            wind_dir_deg=250.0, wind_speed_kt=8.0,
        )
        assert ctx_jan.currency.airac_cycle == "2601"
        assert ctx_jan.currency.status == CurrencyStatus.CURRENT

        ctx_dec = adapter.query_track_context(
            33.6883, -112.0826, 2500.0, 250.0, 95.0,
            datetime(2026, 12, 26, 16, 0, tzinfo=timezone.utc),
            wind_dir_deg=250.0, wind_speed_kt=8.0,
        )
        assert ctx_dec.currency.airac_cycle == "2613"
        assert ctx_dec.currency.status == CurrencyStatus.CURRENT

        g = adapter.build_context_graph(ctx_dec)
        assert int(g["runway_mask"].sum()) >= 4
        assert int(g["airspace_mask"].sum()) >= 1


@requires_v2_both
def test_real_faa_v2_nationwide_validation_and_non_fabrication() -> None:
    """Nationwide AIRAC 2601 & 2613 Schema v2 regression gate."""
    for db_path, cycle in ((DB_V2_2601, "2601"), (DB_V2_2613, "2613")):
        res = validate_database(db_path)
        assert res.passed is True, f"AIRAC {cycle} v2 validation errors: {res.errors}"
        with NavDatabase(db_path) as db:
            assert db.schema_version in ("2.0.0", "2.1.0")
            assert db.schema_major == 2
            assert db.has_localizers is True
            assert db.has_procedure_geometries is True

            # Non-fabrication invariant: zero geometries emitted for non-resolved statuses
            fabricated = db._conn.execute(
                """
                SELECT COUNT(*) FROM procedure_leg_geometries
                WHERE geom_status IN ('CONDITIONAL', 'AMBIGUOUS', 'UNSUPPORTED', 'MISSING_REQUIRED_DATA')
                  AND geometry_geojson IS NOT NULL
                """
            ).fetchone()[0]
            assert fabricated == 0

            # Zero unsupported ARINC 424-18 path terminators nationwide
            unsupported = db._conn.execute(
                "SELECT COUNT(*) FROM procedure_leg_geometries WHERE geom_status = 'UNSUPPORTED'"
            ).fetchone()[0]
            assert unsupported == 0

            # Localizers and split VOR/DME antennas preserved
            n_loc = db._conn.execute("SELECT COUNT(*) FROM localizers").fetchone()[0]
            n_split = db._conn.execute(
                """
                SELECT COUNT(*) FROM navaids
                WHERE dme_lat_deg IS NOT NULL AND dme_lon_deg IS NOT NULL
                  AND (ABS(dme_lat_deg - lat_deg) > 1e-6 OR ABS(dme_lon_deg - lon_deg) > 1e-6)
                """
            ).fetchone()[0]
            assert n_loc >= 1200
            assert n_split >= 50


@requires_v2_2613
def test_real_faa_v2_2613_missed_approach_localizer_split_dme_and_omissions() -> None:
    """Verify missed-approach fix, localizer station decl, split DME, and unfabricated omissions."""
    with NavDatabase(DB_V2_2613) as db:
        # 1. KPHX ILS 25L: MAPt (RW25L) is final approach (is_missed_approach=False);
        #    subsequent missed-approach legs (CA, VI, CF POPKE, HM POPKE) are all True.
        i25l = [
            lg for lg in db.get_procedures("KPHX", proc_type="IAP", proc_id="I25L")
            if lg.route_type != "A"
        ]
        mapt = [lg for lg in i25l if lg.fix_ident == "RW25L"]
        assert len(mapt) == 1
        assert mapt[0].fix_role == "MAP"
        assert mapt[0].is_missed_approach is False
        missed = [lg for lg in i25l if lg.is_missed_approach]
        assert len(missed) >= 4
        assert [lg.path_term for lg in missed[:4]] == ["CA", "VI", "CF", "HM"]
        assert missed[-1].fix_ident == "POPKE"

        # 2. Localizer station declination used on KPHX I25L CF legs
        i25l_geoms = db.get_procedure_geometries("KPHX", proc_type="IAP", proc_id="I25L")
        assert any(g.mag_var_source == MagVarSource.LOC_STATION_DECL for g in i25l_geoms)

        # 3. Genuine FAA 2613 omissions are preserved as MISSING_REQUIRED_DATA, never fabricated
        for apt, pid, fix in (("KAVL", "I17", "WEAKS"), ("KAVL", "L17", "WEAKS"), ("KDAF", "R36", "CMY")):
            legs = [lg for lg in db.get_procedures(apt, proc_type="IAP", proc_id=pid) if lg.fix_ident == fix]
            assert legs, f"Expected FAA omission {apt} {pid} {fix}"
            assert all(lg.fix_lat_deg is None and lg.fix_lon_deg is None for lg in legs)
            leg_ids = {lg.id for lg in legs}
            geoms = [g for g in db.get_procedure_geometries(apt, proc_type="IAP", proc_id=pid) if g.leg_id in leg_ids]
            assert geoms and all(
                g.geom_status == GeometryStatus.MISSING_REQUIRED_DATA and g.geometry_geojson is None
                for g in geoms
            )

        # 4. Downstream exporters preserve strict separation between resolved & approximate layers
        sc_default = export_skycake_procedures(db, "KPHX")
        assert sc_default["metadata"]["contract"] == "openflightnav.procedure_geometry.v2"
        assert all(not f["properties"]["is_approximation"] for f in sc_default["features"])

        sc_approx = export_skycake_procedures(db, "KPHX", include_display_approximations=True)
        approx_feats = [f for f in sc_approx["features"] if f["properties"]["layer"] == "procedure_display_approximation"]
        resolved_feats = [f for f in sc_approx["features"] if f["properties"]["layer"] == "procedure_leg"]
        assert resolved_feats and approx_feats
        assert all(f["properties"]["is_approximation"] is False for f in resolved_feats)
        assert all(f["properties"]["is_approximation"] is True for f in approx_feats)

        wg = export_webglass_procedures(db, "KPHX")
        assert wg["contract"] == "openflightnav.webglass_procedures.v1"
        wg_i25l = next(p for p in wg["procedures"] if p["proc_id"] == "I25L")
        assert any(leg["role"] == "MAP" for leg in wg_i25l["common"])
        assert len(wg_i25l["missed"]) >= 4
        assert all(leg["role"] == "MISSED" for leg in wg_i25l["missed"])
        assert all(leg["geometry"] is None for leg in wg_i25l["missed"] if leg["geom_status"] == "CONDITIONAL")


@requires_v1_and_v2
def test_real_faa_v1_and_v2_backward_compatible_negotiation() -> None:
    """Confirm v2 SDK negotiates both archived Schema v1 and production Schema v2 DBs cleanly."""
    with NavDatabase(DB_V1_2613) as db_v1, NavDatabase(DB_V2_2613) as db_v2:
        assert db_v1.schema_major == 1
        assert db_v1.has_procedure_geometries is False
        assert db_v2.schema_major == 2
        assert db_v2.has_procedure_geometries is True
        assert db_v1.get_airport("KPHX") is not None
        assert db_v2.get_airport("KPHX") is not None
        assert len(db_v1.get_procedures("KPHX", proc_type="IAP")) > 50
        assert len(db_v2.get_procedures("KPHX", proc_type="IAP")) > 50
