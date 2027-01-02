"""Pure-Python FAA Class Airspace Shapefile (.shp/.dbf) & FAA ADDS JSON ingester.

Zero GDAL / Fiona / Shapely binary dependencies — parses standard ESRI Shapefile
Polygon records (type 5) and dBase III attribute tables directly using `struct`.
"""

from __future__ import annotations

import json
import math
import sqlite3
import struct
import zipfile
from pathlib import Path

from openflightnav.types import DataQuality


def _read_dbf_records(dbf_bytes: bytes) -> list[dict[str, str]]:
    """Parse dBase III (.dbf) table bytes into a list of field dicts with strict bounds checks."""
    n = len(dbf_bytes)
    if n < 32:
        raise ValueError(f"Invalid DBF file: size {n} bytes is smaller than 32-byte header")

    num_records = struct.unpack_from("<I", dbf_bytes, 4)[0]
    header_len = struct.unpack_from("<H", dbf_bytes, 8)[0]
    record_len = struct.unpack_from("<H", dbf_bytes, 10)[0]

    if header_len < 32 or header_len > n:
        raise ValueError(f"Invalid DBF header_len={header_len} for file size {n}")
    if record_len <= 0:
        raise ValueError(f"Invalid DBF record_len={record_len} (must be > 0)")
    if header_len + num_records * record_len > n:
        raise ValueError(
            f"Invalid DBF bounds: header_len({header_len}) + num_records({num_records}) * "
            f"record_len({record_len}) exceeds file size ({n})"
        )

    fields: list[tuple[str, str, int]] = []
    pos = 32
    total_field_len = 1  # 1-byte deletion marker at start of each record
    while pos < header_len:
        if dbf_bytes[pos] == 0x0D:
            break
        if pos + 32 > header_len:
            raise ValueError(
                f"Truncated DBF field descriptor at offset {pos} (header_len={header_len})"
            )
        name = dbf_bytes[pos : pos + 11].split(b"\x00", 1)[0].decode("ascii", errors="ignore").strip()
        ftype = chr(dbf_bytes[pos + 11])
        flen = dbf_bytes[pos + 16]
        total_field_len += flen
        fields.append((name, ftype, flen))
        pos += 32

    if total_field_len > record_len:
        raise ValueError(
            f"Invalid DBF field layout: total field bytes ({total_field_len}) "
            f"exceeds record_len ({record_len})"
        )

    records: list[dict[str, str]] = []
    rec_start = header_len
    for i in range(num_records):
        base = rec_start + i * record_len
        if dbf_bytes[base] == 0x2A:  # deleted record flag
            continue
        row: dict[str, str] = {}
        off = base + 1
        for fname, _, flen in fields:
            row[fname] = dbf_bytes[off : off + flen].decode("latin1", errors="replace").strip()
            off += flen
        records.append(row)
    return records


def _iter_shp_polygons(shp_bytes: bytes) -> list[tuple[tuple[float, float, float, float], list[list[list[float]]]]]:
    """Parse ESRI Shapefile (.shp) polygon records (type 5) -> (bbox, rings) with strict bounds checks."""
    n = len(shp_bytes)
    if n < 100:
        raise ValueError(f"Invalid SHP file: size {n} bytes is smaller than 100-byte header")

    out: list[tuple[tuple[float, float, float, float], list[list[list[float]]]]] = []
    pos = 100  # 100-byte file header
    while pos < n:
        if pos + 8 > n:
            raise ValueError(f"Truncated SHP record header at offset {pos} (file size {n})")
        _, content_words = struct.unpack_from(">II", shp_bytes, pos)
        pos += 8
        content_bytes = content_words * 2
        if content_words < 2:
            raise ValueError(f"Invalid SHP record content_words={content_words} (must be >= 2)")
        rec_end = pos + content_bytes
        if rec_end > n:
            raise ValueError(f"Truncated SHP record: rec_end={rec_end} exceeds file size {n}")

        shape_type = struct.unpack_from("<I", shp_bytes, pos)[0]
        if shape_type == 0:
            out.append(((0.0, 0.0, 0.0, 0.0), []))
        elif shape_type in (5, 15, 25):  # Polygon, PolygonZ, PolygonM
            if content_bytes < 44:
                raise ValueError(
                    f"Truncated SHP polygon header: content_bytes={content_bytes} < 44"
                )
            xmin, ymin, xmax, ymax = struct.unpack_from("<4d", shp_bytes, pos + 4)
            if not all(math.isfinite(v) for v in (xmin, ymin, xmax, ymax)):
                raise ValueError("Invalid SHP polygon bounding box contains non-finite value")
            num_parts, num_points = struct.unpack_from("<II", shp_bytes, pos + 36)
            min_required = 44 + 4 * num_parts + 16 * num_points
            if min_required > content_bytes:
                raise ValueError(
                    f"Invalid SHP polygon bounds: num_parts={num_parts}, num_points={num_points} "
                    f"require {min_required} bytes, exceeds record content_bytes={content_bytes}"
                )
            parts = list(struct.unpack_from(f"<{num_parts}I", shp_bytes, pos + 44))
            for pi, p_idx in enumerate(parts):
                if p_idx > num_points:
                    raise ValueError(
                        f"Invalid SHP part index parts[{pi}]={p_idx} exceeds num_points={num_points}"
                    )
                if pi == 0 and p_idx != 0:
                    raise ValueError(f"Invalid SHP parts[0]={p_idx} (expected 0)")
                if pi > 0 and p_idx < parts[pi - 1]:
                    raise ValueError(
                        f"Non-monotonic SHP parts array: parts[{pi}]={p_idx} < parts[{pi - 1}]={parts[pi - 1]}"
                    )
            pts_off = pos + 44 + 4 * num_parts
            pts = [
                struct.unpack_from("<2d", shp_bytes, pts_off + idx * 16)
                for idx in range(num_points)
            ]
            if any(not (math.isfinite(px) and math.isfinite(py)) for px, py in pts):
                raise ValueError("Invalid SHP polygon point contains non-finite coordinate")
            rings: list[list[list[float]]] = []
            for pi in range(num_parts):
                start = parts[pi]
                end = parts[pi + 1] if pi + 1 < num_parts else num_points
                ring = [[round(pts[k][0], 6), round(pts[k][1], 6)] for k in range(start, end)]
                if len(ring) >= 3:
                    if ring[0] != ring[-1]:
                        ring.append(ring[0])
                    rings.append(ring)
            out.append(((ymin, ymax, xmin, xmax), rings))
        else:
            out.append(((0.0, 0.0, 0.0, 0.0), []))
        pos = rec_end
    return out


def _ring_signed_area(ring: list[list[float]]) -> float:
    """Shoelace signed area: negative = clockwise (ESRI outer ring), positive = CCW (hole)."""
    area = 0.0
    for i in range(len(ring) - 1):
        area += ring[i][0] * ring[i + 1][1] - ring[i + 1][0] * ring[i][1]
    return 0.5 * area


def _rings_to_geojson(rings: list[list[list[float]]]) -> dict:
    """Convert ESRI Shapefile rings into valid GeoJSON Polygon or MultiPolygon."""
    if len(rings) == 1:
        return {"type": "Polygon", "coordinates": rings}
    outers: list[list[list[float]]] = []
    holes: list[list[list[float]]] = []
    for r in rings:
        if _ring_signed_area(r) <= 0.0:
            outers.append(r)
        else:
            holes.append(r)
    if not outers:
        return {"type": "Polygon", "coordinates": rings}
    if len(outers) == 1:
        return {"type": "Polygon", "coordinates": [outers[0], *holes]}
    # Group holes with their containing outer ring (using bbox check + first point)
    from openflightnav.geo import point_in_ring

    polys: list[list[list[list[float]]]] = [[o] for o in outers]
    for h in holes:
        assigned = False
        pt = h[0]
        for p in polys:
            if point_in_ring(pt[0], pt[1], p[0]):
                p.append(h)
                assigned = True
                break
        if not assigned:
            polys[0].append(h)
    return {"type": "MultiPolygon", "coordinates": polys}


def _parse_faa_val_ft(val_str: str, uom_str: str) -> float | None:
    s = (val_str or "").strip()
    if not s:
        return None
    try:
        v = float(s)
    except ValueError:
        return None
    if v <= -9990:
        return None
    if (uom_str or "").strip().upper() == "FL":
        return v * 100.0
    return v


def ingest_class_airspace_shapefile_zip(
    conn: sqlite3.Connection,
    shp_zip_path: str | Path,
    source_id: str,
) -> int:
    """Ingest FAA NASR `class_airspace_shape_files_*.zip` into `airspace_volumes`."""
    with zipfile.ZipFile(shp_zip_path) as zf:
        shp_name = next((n for n in zf.namelist() if n.lower().endswith(".shp")), None)
        dbf_name = next((n for n in zf.namelist() if n.lower().endswith(".dbf")), None)
        if not shp_name or not dbf_name:
            raise ValueError(f"Missing .shp or .dbf inside {shp_zip_path}")
        shp_bytes = zf.read(shp_name)
        dbf_bytes = zf.read(dbf_name)

    attrs = _read_dbf_records(dbf_bytes)
    polys = _iter_shp_polygons(shp_bytes)
    n_recs = min(len(attrs), len(polys))

    rows: list[tuple] = []
    for idx in range(n_recs):
        a = attrs[idx]
        (min_lat, max_lat, min_lon, max_lon), rings = polys[idx]
        if not rings:
            continue
        cls = (a.get("CLASS") or a.get("LOCAL_TYPE") or "E").strip().upper()
        ltype = (a.get("LOCAL_TYPE") or "").strip().upper()
        if ltype in ("TRSA", "SFRA", "SATR", "CLASS_B", "CLASS_C", "CLASS_D", "CLASS_E2", "CLASS_E3", "CLASS_E4", "CLASS_E5"):
            if ltype in ("TRSA", "SFRA", "SATR"):
                cls = ltype
        name = (a.get("NAME") or a.get("IDENT") or f"AIRSPACE_{idx}").strip()
        ident = (a.get("IDENT") or "").strip()
        icao_reg = (a.get("ICAO_ID") or a.get("STATE") or ident[:2] or "US").strip()
        low_ft = _parse_faa_val_ft(a.get("LOWER_VAL", ""), a.get("LOWER_UOM", ""))
        low_ref = (a.get("LOWER_CODE") or ("SFC" if low_ft == 0 else "MSL")).strip().upper() or "UNK"
        up_ft = _parse_faa_val_ft(a.get("UPPER_VAL", ""), a.get("UPPER_UOM", ""))
        up_ref = (a.get("UPPER_CODE") or "MSL").strip().upper() or "UNK"
        gid = (a.get("GLOBAL_ID") or f"{ident}:{idx}").strip()
        vol_id = f"FAA_SHP:{cls}:{gid}"
        geom_json = json.dumps(_rings_to_geojson(rings), separators=(",", ":"))
        rows.append((
            vol_id, cls, "CONTROLLED", name, icao_reg,
            low_ft, low_ref, up_ft, up_ref,
            min_lat, max_lat, min_lon, max_lon,
            geom_json, source_id, DataQuality.EXACT.value,
        ))

    rows.sort(key=lambda x: x[0])
    conn.executemany(
        """INSERT INTO airspace_volumes (
            vol_id, airspace_class, airspace_kind, name, icao_region,
            lower_ft, lower_ref, upper_ft, upper_ref,
            min_lat, max_lat, min_lon, max_lon, polygon_geojson, source_id, quality
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        rows,
    )
    conn.commit()
    return len(rows)


def ingest_adds_airspace_json(
    conn: sqlite3.Connection,
    adds_json_path: str | Path,
    source_id: str,
    default_kind: str = "CONTROLLED",
) -> int:
    """Ingest optional FAA ADDS ArcGIS JSON (e.g. TRSA / SFRA Boundary_Airspace)."""
    data = json.loads(Path(adds_json_path).read_text(encoding="utf-8"))
    features = data if isinstance(data, list) else (data.get("features") or [])
    rows: list[tuple] = []
    for idx, feat in enumerate(features):
        props = feat.get("properties") or feat.get("attributes") or {}
        geom = feat.get("geometry") or {}
        rings = geom.get("rings") or geom.get("coordinates")
        if not rings:
            continue
        # Convert ArcGIS rings or GeoJSON Polygon/MultiPolygon to clean GeoJSON
        if "rings" in geom:
            clean_rings = [
                [[round(p[0], 6), round(p[1], 6)] for p in r]
                for r in rings
                if len(r) >= 3
            ]
            if not clean_rings:
                continue
            all_pts = [p for r in clean_rings for p in r]
            geom_obj = {"type": "Polygon", "coordinates": clean_rings}
        else:
            geom_obj = geom
            if geom.get("type") == "Polygon":
                all_pts = [p for r in rings for p in r]
            elif geom.get("type") == "MultiPolygon":
                all_pts = [p for poly in rings for r in poly for p in r]
            else:
                continue
        if not all_pts:
            continue
        lons = [p[0] for p in all_pts]
        lats = [p[1] for p in all_pts]
        ltype = str(props.get("LOCAL_TYPE") or props.get("TYPE_CODE") or "SPEC").strip().upper()
        name = str(props.get("NAME") or props.get("IDENT") or f"ADDS_{idx}").strip()
        gid = str(props.get("GLOBAL_ID") or props.get("OBJECTID") or idx).strip()
        low_ft = _parse_faa_val_ft(str(props.get("LOWER_VAL", "")), str(props.get("LOWER_UOM", "")))
        low_ref = str(props.get("LOWER_CODE") or "MSL").strip().upper() or "UNK"
        up_ft = _parse_faa_val_ft(str(props.get("UPPER_VAL", "")), str(props.get("UPPER_UOM", "")))
        up_ref = str(props.get("UPPER_CODE") or "MSL").strip().upper() or "UNK"
        vol_id = f"FAA_ADDS:{ltype}:{gid}"
        rows.append((
            vol_id, ltype, default_kind, name, str(props.get("STATE") or "US").strip(),
            low_ft, low_ref, up_ft, up_ref,
            min(lats), max(lats), min(lons), max(lons),
            json.dumps(geom_obj, separators=(",", ":")),
            source_id, DataQuality.EXACT.value,
        ))
    rows.sort(key=lambda x: x[0])
    conn.executemany(
        """INSERT INTO airspace_volumes (
            vol_id, airspace_class, airspace_kind, name, icao_region,
            lower_ft, lower_ref, upper_ft, upper_ref,
            min_lat, max_lat, min_lon, max_lon, polygon_geojson, source_id, quality
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        rows,
    )
    conn.commit()
    return len(rows)
