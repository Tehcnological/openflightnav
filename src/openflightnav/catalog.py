"""Multi-cycle versioned AIRAC snapshot catalog for historical trajectory queries."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from openflightnav.airac import AiracCycle, assess_currency, cycle_for_date, cycle_from_id
from openflightnav.database import NavDatabase
from openflightnav.terrain import SrtmHgtTerrainProvider
from openflightnav.types import CurrencyAssessment, CurrencyStatus


@dataclass(frozen=True)
class SnapshotEntry:
    """Indexed OpenFlightNav SQLite snapshot metadata."""

    cycle: AiracCycle
    path: Path


class AiracCatalog:
    """Manages versioned historical AIRAC SQLite databases with strict currency checking."""

    def __init__(
        self,
        root_dir: str | Path,
        *,
        terrain_provider: SrtmHgtTerrainProvider | None = None,
    ) -> None:
        self.root_dir = Path(root_dir)
        self._terrain = terrain_provider
        self._snapshots: dict[str, SnapshotEntry] = {}
        self._open_dbs: dict[str, NavDatabase] = {}
        self.refresh()

    def refresh(self) -> None:
        """Scan `root_dir` for compiled OpenFlightNav `.sqlite` files."""
        self._snapshots.clear()
        if not self.root_dir.is_dir():
            return
        for p in sorted(self.root_dir.glob("*.sqlite")):
            try:
                conn = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
                row = conn.execute(
                    "SELECT value FROM build_metadata WHERE key = 'airac_cycle'"
                ).fetchone()
                conn.close()
                if row and row[0]:
                    cyc = cycle_from_id(row[0])
                    self._snapshots[cyc.cycle_id] = SnapshotEntry(cycle=cyc, path=p)
            except (sqlite3.Error, ValueError):
                continue

    def register(self, db_path: str | Path) -> SnapshotEntry:
        """Explicitly register a compiled `.sqlite` database snapshot."""
        p = Path(db_path)
        conn = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
        row = conn.execute(
            "SELECT value FROM build_metadata WHERE key = 'airac_cycle'"
        ).fetchone()
        conn.close()
        if not row or not row[0]:
            raise ValueError(f"Database {p} is missing build_metadata.airac_cycle")
        cyc = cycle_from_id(row[0])
        entry = SnapshotEntry(cycle=cyc, path=p)
        self._snapshots[cyc.cycle_id] = entry
        return entry

    def available_cycles(self) -> list[str]:
        return sorted(self._snapshots.keys())

    def open_cycle(self, cycle_id: str) -> NavDatabase:
        cid = cycle_from_id(cycle_id).cycle_id
        if cid not in self._snapshots:
            raise KeyError(
                f"AIRAC cycle {cid!r} not in catalog (available: {self.available_cycles()})"
            )
        if cid not in self._open_dbs:
            self._open_dbs[cid] = NavDatabase(
                self._snapshots[cid].path, terrain_provider=self._terrain
            )
        return self._open_dbs[cid]

    def for_timestamp(
        self,
        query_utc: datetime,
        *,
        allow_stale_fallback: bool = False,
    ) -> tuple[NavDatabase, CurrencyAssessment]:
        """Resolve a historical trajectory UTC timestamp to its active AIRAC snapshot.

        Raises `KeyError` if the exact active AIRAC cycle is missing unless
        `allow_stale_fallback=True`, in which case the nearest available cycle
        is returned together with an explicit non-CURRENT `CurrencyAssessment`.
        """
        q = query_utc.replace(tzinfo=timezone.utc) if query_utc.tzinfo is None else query_utc.astimezone(timezone.utc)
        target = cycle_for_date(q)
        if target.cycle_id in self._snapshots:
            db = self.open_cycle(target.cycle_id)
            return db, assess_currency(target.cycle_id, q)

        if not allow_stale_fallback or not self._snapshots:
            raise KeyError(
                f"No exact AIRAC snapshot for {q.isoformat()} (requires cycle {target.cycle_id}; "
                f"available: {self.available_cycles()}). Pass allow_stale_fallback=True to opt into "
                "explicitly flagged stale fallback."
            )

        # Pick chronologically nearest snapshot (preferring prior cycle over future cycle on ties)
        def dist_key(entry: SnapshotEntry) -> tuple[float, int]:
            mid = entry.cycle.effective_start_utc
            delta = abs((q - mid).total_seconds())
            is_future = 1 if entry.cycle.effective_start_utc > q else 0
            return (delta, is_future)

        best = min(self._snapshots.values(), key=dist_key)
        db = self.open_cycle(best.cycle.cycle_id)
        assessment = assess_currency(best.cycle.cycle_id, q)
        assert assessment.status != CurrencyStatus.CURRENT
        return db, assessment

    def close(self) -> None:
        for db in self._open_dbs.values():
            db.close()
        self._open_dbs.clear()

    def __enter__(self) -> AiracCatalog:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
