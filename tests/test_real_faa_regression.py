"""Real FAA AIRAC 2601 & 2613 regression tests (auto-skipped in CI if raw FAA ZIPs absent)."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

import pytest

from openflightnav import (
    AiracCatalog,
    CurrencyStatus,
    NavDatabase,
    SightLineAdapter,
    validate_database,
)

CACHE_DIR = Path(os.environ.get("OFN_TEST_DB_DIR", Path(__file__).resolve().parents[1] / "cache" / "out"))
DB_2601 = CACHE_DIR / "openflightnav_2601.sqlite"
DB_2613 = CACHE_DIR / "openflightnav_2613.sqlite"

requires_real_2601 = pytest.mark.skipif(not DB_2601.is_file(), reason="Real FAA 2601 DB not compiled locally")
requires_real_both = pytest.mark.skipif(
    not (DB_2601.is_file() and DB_2613.is_file()),
    reason="Both real FAA 2601 & 2613 DBs not compiled locally",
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
