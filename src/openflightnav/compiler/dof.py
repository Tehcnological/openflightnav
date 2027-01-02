"""FAA Digital Obstacle File (DOF) ingester (17 U.S.C. § 105 public domain)."""

from __future__ import annotations

import math
import sqlite3
import zipfile
from pathlib import Path


def parse_dof_dms(s: str) -> float | None:
    s = s.strip()
    if not s:
        return None
    hemi = s[-1]
    if hemi not in ("N", "S", "E", "W"):
        return None
    parts = s[:-1].split()
    if len(parts) != 3:
        return None
    if not (parts[0].isascii() and parts[0].isdigit() and parts[1].isascii() and parts[1].isdigit()):
        return None
    try:
        deg = int(parts[0])
        mn = int(parts[1])
        sec = float(parts[2])
        if not math.isfinite(sec) or mn >= 60 or sec < 0.0 or sec >= 60.0:
            return None
        val = deg + mn / 60.0 + sec / 3600.0
        limit = 90.0 if hemi in ("N", "S") else 180.0
        if val > limit:
            return None
        return -val if hemi in ("S", "W") else val
    except ValueError:
        return None


def _sint(s: str) -> int | None:
    t = s.strip()
    if not t:
        return None
    try:
        return int(t)
    except ValueError:
        return None


def ingest_dof_zip(
    conn: sqlite3.Connection,
    dof_zip_path: str | Path,
    source_id: str,
    min_agl_ft: int = 0,
) -> int:
    """Ingest FAA DOF.DAT into `obstacles` table, deduplicated by OAS number."""
    obs_by_oas: dict[str, tuple] = {}
    with zipfile.ZipFile(dof_zip_path) as zf:
        dof_name = next((n for n in zf.namelist() if n.upper().endswith("DOF.DAT")), None)
        if not dof_name:
            raise ValueError(f"No DOF.DAT found inside {dof_zip_path}")
        with zf.open(dof_name) as f:
            for raw_line in f:
                if len(raw_line) < 95 or raw_line[2:3] != b"-":
                    continue
                line = raw_line.decode("latin1", errors="ignore")
                oas = line[0:9].strip()
                if not oas or oas in obs_by_oas:
                    continue
                lat = parse_dof_dms(line[35:47])
                lon = parse_dof_dms(line[48:61])
                if lat is None or lon is None:
                    continue
                agl = _sint(line[83:88])
                if min_agl_ft > 0 and (agl is None or agl < min_agl_ft):
                    continue
                obs_by_oas[oas] = (
                    oas,
                    line[10:11].strip(),
                    line[12:14].strip(),
                    line[15:17].strip(),
                    line[18:34].strip(),
                    lat,
                    lon,
                    line[62:80].strip(),
                    _sint(line[81:82]) or 1,
                    agl,
                    _sint(line[89:94]),
                    line[95:96].strip(),
                    line[97:98].strip(),
                    line[99:100].strip(),
                    line[101:102].strip(),
                    line[103:117].strip() if len(line) >= 117 else "",
                    source_id,
                )

    rows = [obs_by_oas[k] for k in sorted(obs_by_oas.keys())]
    conn.executemany(
        """INSERT INTO obstacles (
            oas_num, verified, country, state, city, lat_deg, lon_deg,
            obs_type, quantity, agl_ft, amsl_ft, lighting,
            horiz_acc, vert_acc, marking, asn, source_id
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        rows,
    )
    conn.commit()
    return len(rows)
