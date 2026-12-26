"""Deterministic ICAO Annex 15 28-day AIRAC cycle calendar & currency logic.

Reference anchor verified against official FAA/ICAO schedules (00:00 UTC day boundaries):
  AIRAC 2601 -> effective 2026-01-22 00:00 UTC (28-day window to 2026-02-19 00:00 UTC)
  AIRAC 2613 -> effective 2026-12-24 00:00 UTC (28-day window to 2027-01-21 00:00 UTC)
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from openflightnav.types import CurrencyAssessment, CurrencyStatus

# Verified ICAO Annex 15 anchor date (AIRAC 2601 = 2026-01-22)
_ANCHOR_DATE = date(2026, 1, 22)
AIRAC_PERIOD_DAYS = 28


@dataclass(frozen=True)
class AiracCycle:
    """Exact 28-day AIRAC cycle identifier and UTC effective window."""

    cycle_id: str  # e.g., "2601"
    year: int
    ordinal: int  # 1..14
    effective_date: date
    expiration_date: date  # exclusive upper bound (next cycle's effective_date)

    @property
    def effective_start_utc(self) -> datetime:
        return datetime(
            self.effective_date.year,
            self.effective_date.month,
            self.effective_date.day,
            0,
            0,
            0,
            tzinfo=timezone.utc,
        )

    @property
    def effective_end_utc(self) -> datetime:
        return datetime(
            self.expiration_date.year,
            self.expiration_date.month,
            self.expiration_date.day,
            0,
            0,
            0,
            tzinfo=timezone.utc,
        )

    @property
    def faa_yymmdd(self) -> str:
        """FAA CIFP filename date format, e.g., '260122'."""
        return self.effective_date.strftime("%y%m%d")

    @property
    def faa_iso_date(self) -> str:
        """FAA NASR/Airspace ISO date format, e.g., '2026-01-22'."""
        return self.effective_date.isoformat()

    def contains(self, dt: datetime | date) -> bool:
        d = dt.date() if isinstance(dt, datetime) else dt
        return self.effective_date <= d < self.expiration_date


def _first_cycle_date_of_year(year: int) -> date:
    """Return the first AIRAC effective date falling inside `year`."""
    jan1 = date(year, 1, 1)
    delta_days = (jan1 - _ANCHOR_DATE).days
    rem = delta_days % AIRAC_PERIOD_DAYS
    if rem == 0:
        return jan1
    return jan1 + timedelta(days=(AIRAC_PERIOD_DAYS - rem))


def cycles_in_year(year: int) -> list[AiracCycle]:
    """Return all 13 (or occasionally 14) AIRAC cycles effective in `year`."""
    d = _first_cycle_date_of_year(year)
    out: list[AiracCycle] = []
    ordinal = 1
    while d.year == year:
        cid = f"{year % 100:02d}{ordinal:02d}"
        out.append(
            AiracCycle(
                cycle_id=cid,
                year=year,
                ordinal=ordinal,
                effective_date=d,
                expiration_date=d + timedelta(days=AIRAC_PERIOD_DAYS),
            )
        )
        d += timedelta(days=AIRAC_PERIOD_DAYS)
        ordinal += 1
    return out


def cycle_from_id(cycle_id: str) -> AiracCycle:
    """Resolve a 4-digit AIRAC ID like '2601' or '2026-01' to its exact window."""
    cleaned = cycle_id.strip().replace("-", "")
    if len(cleaned) == 6 and cleaned.isdigit():
        year = int(cleaned[:4])
        ordinal = int(cleaned[4:6])
    elif len(cleaned) == 4 and cleaned.isdigit():
        yy = int(cleaned[:2])
        year = 2000 + yy if yy < 80 else 1900 + yy
        ordinal = int(cleaned[2:4])
    else:
        raise ValueError(f"Invalid AIRAC cycle identifier: {cycle_id!r}")

    year_cycles = cycles_in_year(year)
    if ordinal < 1 or ordinal > len(year_cycles):
        raise ValueError(
            f"AIRAC ordinal {ordinal} out of range for year {year} (1..{len(year_cycles)})"
        )
    return year_cycles[ordinal - 1]


def cycle_for_date(dt: datetime | date) -> AiracCycle:
    """Return the exact AIRAC cycle active on a given UTC datetime or date."""
    d = dt.astimezone(timezone.utc).date() if isinstance(dt, datetime) and dt.tzinfo else (
        dt.date() if isinstance(dt, datetime) else dt
    )
    delta_days = (d - _ANCHOR_DATE).days
    step = delta_days // AIRAC_PERIOD_DAYS
    eff = _ANCHOR_DATE + timedelta(days=step * AIRAC_PERIOD_DAYS)
    first_in_year = _first_cycle_date_of_year(eff.year)
    ordinal = ((eff - first_in_year).days // AIRAC_PERIOD_DAYS) + 1
    cid = f"{eff.year % 100:02d}{ordinal:02d}"
    return AiracCycle(
        cycle_id=cid,
        year=eff.year,
        ordinal=ordinal,
        effective_date=eff,
        expiration_date=eff + timedelta(days=AIRAC_PERIOD_DAYS),
    )


def next_cycle(cycle: AiracCycle | str) -> AiracCycle:
    c = cycle_from_id(cycle) if isinstance(cycle, str) else cycle
    return cycle_for_date(c.expiration_date)


def prev_cycle(cycle: AiracCycle | str) -> AiracCycle:
    c = cycle_from_id(cycle) if isinstance(cycle, str) else cycle
    return cycle_for_date(c.effective_date - timedelta(days=1))


def assess_currency(cycle_id: str, query_utc: datetime | None = None) -> CurrencyAssessment:
    """Evaluate whether a database snapshot is CURRENT, EXPIRED_STALE, or NOT_YET_EFFECTIVE."""
    q = query_utc or datetime.now(timezone.utc)
    if q.tzinfo is None:
        q = q.replace(tzinfo=timezone.utc)
    else:
        q = q.astimezone(timezone.utc)

    try:
        cyc = cycle_from_id(cycle_id)
    except ValueError:
        return CurrencyAssessment(
            airac_cycle=cycle_id,
            effective_start_utc=None,
            effective_end_utc=None,
            query_utc=q,
            status=CurrencyStatus.UNKNOWN,
            days_offset=None,
            warning=f"Unrecognized AIRAC cycle ID {cycle_id!r}.",
        )

    if cyc.effective_start_utc <= q < cyc.effective_end_utc:
        return CurrencyAssessment(
            airac_cycle=cyc.cycle_id,
            effective_start_utc=cyc.effective_start_utc,
            effective_end_utc=cyc.effective_end_utc,
            query_utc=q,
            status=CurrencyStatus.CURRENT,
            days_offset=0.0,
            warning="",
        )
    if q >= cyc.effective_end_utc:
        days_past = (q - cyc.effective_end_utc).total_seconds() / 86400.0
        return CurrencyAssessment(
            airac_cycle=cyc.cycle_id,
            effective_start_utc=cyc.effective_start_utc,
            effective_end_utc=cyc.effective_end_utc,
            query_utc=q,
            status=CurrencyStatus.EXPIRED_STALE,
            days_offset=round(days_past, 2),
            warning=f"AIRAC {cyc.cycle_id} expired {days_past:.1f} days before query time.",
        )
    days_early = (cyc.effective_start_utc - q).total_seconds() / 86400.0
    return CurrencyAssessment(
        airac_cycle=cyc.cycle_id,
        effective_start_utc=cyc.effective_start_utc,
        effective_end_utc=cyc.effective_end_utc,
        query_utc=q,
        status=CurrencyStatus.NOT_YET_EFFECTIVE,
        days_offset=round(-days_early, 2),
        warning=f"AIRAC {cyc.cycle_id} not yet effective ({days_early:.1f} days after query time).",
    )
