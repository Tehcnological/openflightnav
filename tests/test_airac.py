"""Unit tests for ICAO Annex 15 28-day AIRAC calendar and currency checks."""

from datetime import date, datetime, timedelta, timezone

import pytest

from openflightnav.airac import (
    assess_currency,
    cycle_for_date,
    cycle_from_id,
    cycles_in_year,
    next_cycle,
    prev_cycle,
)
from openflightnav.types import CurrencyStatus


def test_verified_2026_airac_anchor_dates() -> None:
    c2601 = cycle_from_id("2601")
    assert c2601.effective_date == date(2026, 1, 22)
    assert c2601.expiration_date == date(2026, 2, 19)
    assert c2601.faa_yymmdd == "260122"
    assert c2601.faa_iso_date == "2026-01-22"

    c2613 = cycle_from_id("2613")
    assert c2613.effective_date == date(2026, 12, 24)
    assert c2613.expiration_date == date(2027, 1, 21)
    assert c2613.faa_yymmdd == "261224"


def test_cycle_for_date_and_stepping() -> None:
    assert cycle_for_date(date(2026, 1, 22)).cycle_id == "2601"
    assert cycle_for_date(date(2026, 2, 18)).cycle_id == "2601"
    assert cycle_for_date(date(2026, 2, 19)).cycle_id == "2602"
    assert next_cycle("2601").cycle_id == "2602"
    assert prev_cycle("2602").cycle_id == "2601"
    assert len(cycles_in_year(2026)) == 13


def test_cycles_change_at_0901z() -> None:
    before = datetime(2026, 2, 19, 9, 0, 59, tzinfo=timezone.utc)
    at = datetime(2026, 2, 19, 9, 1, tzinfo=timezone.utc)
    assert (cycle_for_date(before).cycle_id, cycle_for_date(at).cycle_id) == ("2601", "2602")
    assert cycle_for_date(before.replace(tzinfo=None)).cycle_id == "2601"
    assert cycle_for_date(before.astimezone(timezone(timedelta(hours=14)))).cycle_id == "2601"
    assert cycle_from_id("2601").contains(before) and not cycle_from_id("2601").contains(at)
    assert assess_currency("2601", before).status == CurrencyStatus.CURRENT
    assert assess_currency("2602", before).status == CurrencyStatus.NOT_YET_EFFECTIVE
    assert assess_currency("2602", at).status == CurrencyStatus.CURRENT


def test_currency_assessment_states() -> None:
    cur = assess_currency("2601", datetime(2026, 2, 1, 12, 0, tzinfo=timezone.utc))
    assert cur.status == CurrencyStatus.CURRENT
    assert cur.days_offset == 0.0
    assert cur.warning == ""

    stale = assess_currency("2601", datetime(2026, 3, 1, 0, 0, tzinfo=timezone.utc))
    assert stale.status == CurrencyStatus.EXPIRED_STALE
    assert stale.days_offset == 9.62  # since 2026-02-19 09:01Z
    assert "expired" in stale.warning.lower()

    early = assess_currency("2613", datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc))
    assert early.status == CurrencyStatus.NOT_YET_EFFECTIVE
    assert early.days_offset is not None and early.days_offset < 0


def test_invalid_cycle_rejected() -> None:
    with pytest.raises(ValueError):
        cycle_from_id("2699")
    with pytest.raises(ValueError):
        cycle_from_id("bad")
