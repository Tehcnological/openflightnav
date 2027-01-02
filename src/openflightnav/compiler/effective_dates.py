"""Embedded FAA effective-date and DOF currency-date extractors (AVN-07).

Parses authoritative embedded date metadata from official FAA archives so the
downloader and compiler can cross-validate inputs fail-closed against `--cycle`
and stamp rolling daily DOF currency dates independently of 28-day AIRAC cycles.
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from datetime import date, datetime
from pathlib import Path

from openflightnav.airac import AiracCycle, cycle_for_date, cycle_from_id
from openflightnav.compiler.airspace import _read_dbf_records

_DATE_FORMATS = (
    "%Y/%m/%d",
    "%Y-%m-%d",
    "%m/%d/%Y",
    "%m/%d/%y",
    "%d-%b-%Y",
    "%d-%b-%y",
    "%Y%m%d",
)

_RE_EXPLICIT_DATE = re.compile(
    r"\b(\d{2}-[A-Za-z]{3}-\d{4}|\d{4}[-/]\d{2}[-/]\d{2}|\d{2}/\d{2}/\d{4})\b"
)
_RE_YYMMDD = re.compile(r"\b(\d{6})\b")
_RE_DOF_CURRENCY = re.compile(
    r"CURRENCY\s+DATE\s*[:=]?\s*(\d{2}/\d{2}/\d{4}|\d{2}/\d{2}/\d{2}|\d{4}[-/]\d{2}[-/]\d{2}|\d{2}-[A-Za-z]{3}-\d{4}|\d{2}-[A-Za-z]{3}-\d{2})",
    re.IGNORECASE,
)
_RE_XML_BEGDATE = re.compile(r"<(?:begdate|eff_date|effective_date)>\s*([^<]+?)\s*</", re.IGNORECASE)

_NASR_DATE_CSVS = (
    "APT_BASE.csv",
    "APT_RWY.csv",
    "APT_RWY_END.csv",
    "FRQ.csv",
    "AWOS.csv",
    "ATC_ATIS.csv",
    "APT_RMK.csv",
)


def parse_faa_date(raw: str) -> date | None:
    """Parse common FAA date formats (`YYYY/MM/DD`, `MM/DD/YYYY`, `DD-MMM-YYYY`, ISO)."""
    s = raw.strip()
    if not s:
        return None
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def extract_nasr_effective_date(nasr_zip_path: str | Path) -> date | None:
    """Extract and consistency-check embedded `EFF_DATE` across FAA NASR CSV files."""
    found_dates: set[date] = set()
    with zipfile.ZipFile(nasr_zip_path) as zf:
        names = set(zf.namelist())
        csv_names = [n for n in _NASR_DATE_CSVS if n in names]
        if not csv_names:
            csv_names = [n for n in zf.namelist() if n.lower().endswith(".csv")]

        for cname in csv_names:
            with zf.open(cname) as f:
                reader = csv.DictReader(io.TextIOWrapper(f, encoding="utf-8", errors="replace"))
                if not reader.fieldnames:
                    continue
                eff_col = next(
                    (col for col in reader.fieldnames if col and col.strip().upper() == "EFF_DATE"),
                    None,
                )
                if eff_col is None:
                    continue
                for row_idx, row in enumerate(reader, start=2):
                    raw_val = (row.get(eff_col) or "").strip()
                    if not raw_val:
                        continue
                    parsed = parse_faa_date(raw_val)
                    if parsed is None:
                        raise ValueError(
                            f"Unparseable NASR EFF_DATE {raw_val!r} in {cname} row {row_idx}"
                        )
                    found_dates.add(parsed)

    if len(found_dates) > 1:
        ordered = ", ".join(sorted(d.isoformat() for d in found_dates))
        raise ValueError(f"NASR archive contains conflicting embedded EFF_DATE values: {ordered}")
    if len(found_dates) == 1:
        return next(iter(found_dates))
    return None


def extract_cifp_effective_info(cifp_zip_path: str | Path) -> tuple[str | None, date | None]:
    """Extract embedded AIRAC cycle ID and effective date from `FAACIFP18` HDR01/HDR02 lines."""
    hdr01_cycle: str | None = None
    hdr01_date: date | None = None
    hdr02_date: date | None = None

    with zipfile.ZipFile(cifp_zip_path) as zf:
        cifp_names = [n for n in zf.namelist() if "FAACIFP" in n.upper()]
        if not cifp_names:
            raise ValueError(f"No FAACIFP18 file found in {cifp_zip_path}")
        with zf.open(cifp_names[0]) as f:
            for line_no, raw_line in enumerate(f, start=1):
                if line_no > 20 or raw_line.startswith(b"S"):
                    break
                line = raw_line.decode("ascii", errors="ignore").rstrip("\r\n")
                if line.startswith("HDR01"):
                    # ARINC 424-18 HDR01 cols 36-39 (0-based 35:39): 4-digit AIRAC cycle YYCC
                    cyc_field = line[35:39].strip() if len(line) >= 39 else ""
                    if cyc_field:
                        if not (len(cyc_field) == 4 and cyc_field.isdigit()):
                            raise ValueError(f"Invalid CIFP HDR01 cycle field: {cyc_field!r}")
                        hdr01_cycle = cycle_from_id(cyc_field).cycle_id
                    else:
                        # Fallback for space-delimited HDR01 carrying YYMMDD effective date
                        m_date = _RE_EXPLICIT_DATE.search(line[5:])
                        if m_date:
                            hdr01_date = parse_faa_date(m_date.group(1))
                        else:
                            m_yymmdd = _RE_YYMMDD.search(line[5:])
                            if m_yymmdd:
                                try:
                                    hdr01_date = datetime.strptime(m_yymmdd.group(1), "%y%m%d").date()
                                except ValueError as exc:
                                    raise ValueError(
                                        f"Invalid CIFP HDR01 date token: {m_yymmdd.group(1)!r}"
                                    ) from exc
                elif line.startswith("HDR02"):
                    # ARINC 424-18 HDR02 cols 6-16 (0-based 5:16): effective date (e.g. 22-JAN-2026)
                    eff_field = line[5:16].strip() if len(line) >= 16 else line[5:].strip()
                    parsed = parse_faa_date(eff_field)
                    if parsed is None:
                        m_date = _RE_EXPLICIT_DATE.search(line[5:])
                        if m_date:
                            parsed = parse_faa_date(m_date.group(1))
                    if parsed is not None:
                        hdr02_date = parsed

    resolved_cycle = hdr01_cycle
    resolved_date = hdr02_date or hdr01_date

    if resolved_cycle is not None and resolved_date is not None:
        cyc_from_hdr01 = cycle_from_id(resolved_cycle)
        if cyc_from_hdr01.effective_date != resolved_date:
            raise ValueError(
                f"Inconsistent CIFP header dates: HDR01 cycle {resolved_cycle!r} "
                f"(effective {cyc_from_hdr01.effective_date.isoformat()}) conflicts with "
                f"HDR02 effective date {resolved_date.isoformat()}"
            )
    elif resolved_cycle is not None:
        resolved_date = cycle_from_id(resolved_cycle).effective_date
    elif resolved_date is not None:
        inferred = cycle_for_date(resolved_date)
        if inferred.effective_date != resolved_date:
            raise ValueError(
                f"CIFP embedded effective date {resolved_date.isoformat()} is not a valid "
                f"AIRAC cycle start date (expected {inferred.effective_date.isoformat()} for {inferred.cycle_id})"
            )
        resolved_cycle = inferred.cycle_id

    return resolved_cycle, resolved_date


def extract_airspace_shp_effective_date(shp_zip_path: str | Path) -> date | None:
    """Extract embedded effective date from Class Airspace Shapefile DBF or XML metadata, if present."""
    with zipfile.ZipFile(shp_zip_path) as zf:
        dbf_name = next((n for n in zf.namelist() if n.lower().endswith(".dbf")), None)
        if dbf_name:
            records = _read_dbf_records(zf.read(dbf_name))
            found_dates: set[date] = set()
            for rec in records:
                for k, v in rec.items():
                    if k.strip().upper() in ("EFF_DATE", "EFFECTIVE", "EFFDATE") and v.strip():
                        parsed = parse_faa_date(v)
                        if parsed is None:
                            raise ValueError(f"Unparseable Airspace DBF {k} value: {v!r}")
                        found_dates.add(parsed)
            if len(found_dates) > 1:
                ordered = ", ".join(sorted(d.isoformat() for d in found_dates))
                raise ValueError(
                    f"Airspace Shapefile DBF contains conflicting effective dates: {ordered}"
                )
            if len(found_dates) == 1:
                return next(iter(found_dates))

        xml_names = [n for n in zf.namelist() if n.lower().endswith(".xml")]
        for xname in xml_names:
            text = zf.read(xname).decode("utf-8", errors="ignore")
            m = _RE_XML_BEGDATE.search(text)
            if m:
                parsed = parse_faa_date(m.group(1))
                if parsed is not None:
                    return parsed
    return None


def extract_dof_currency_date(dof_zip_path: str | Path) -> date | None:
    """Extract actual `CURRENCY DATE` from FAA `DOF.DAT` header."""
    with zipfile.ZipFile(dof_zip_path) as zf:
        dof_name = next((n for n in zf.namelist() if n.upper().endswith("DOF.DAT")), None)
        if not dof_name:
            raise ValueError(f"No DOF.DAT found inside {dof_zip_path}")
        with zf.open(dof_name) as f:
            for line_no, raw_line in enumerate(f, start=1):
                if line_no > 10:
                    break
                # Stop once obstacle detail records begin (cols 0-9 like '04-000001')
                if len(raw_line) >= 95 and raw_line[2:3] == b"-":
                    break
                line = raw_line.decode("latin1", errors="ignore").strip()
                if not line:
                    continue
                m = _RE_DOF_CURRENCY.search(line)
                if m:
                    parsed = parse_faa_date(m.group(1))
                    if parsed is None:
                        raise ValueError(f"Unparseable DOF CURRENCY DATE: {m.group(1)!r}")
                    return parsed
                if line_no == 1:
                    m_plain = _RE_EXPLICIT_DATE.search(line)
                    if m_plain:
                        parsed = parse_faa_date(m_plain.group(1))
                        if parsed is not None:
                            return parsed
    return None


def validate_archive_effective_date(
    dataset_name: str,
    expected_cycle: AiracCycle,
    found_date: date | None,
    *,
    found_cycle_id: str | None = None,
    require_date: bool = True,
) -> date | None:
    """Fail-closed cross-validation of an archive's embedded effective date against `--cycle`."""
    if found_cycle_id is not None and found_cycle_id != expected_cycle.cycle_id:
        raise ValueError(
            f"{dataset_name} embedded AIRAC cycle {found_cycle_id!r} does not match "
            f"requested --cycle {expected_cycle.cycle_id!r} "
            f"(effective {expected_cycle.effective_date.isoformat()})"
        )
    if found_date is not None and found_date != expected_cycle.effective_date:
        raise ValueError(
            f"{dataset_name} embedded effective date {found_date.isoformat()} does not match "
            f"requested --cycle {expected_cycle.cycle_id!r} effective date "
            f"{expected_cycle.effective_date.isoformat()}"
        )
    if found_date is None and found_cycle_id is None and require_date:
        raise ValueError(
            f"{dataset_name} is missing an embedded FAA effective date; cannot verify against "
            f"--cycle {expected_cycle.cycle_id!r} (fail-closed)"
        )
    return found_date
