"""Offline spatial query SDK over compiled OpenFlightNav SQLite databases."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from openflightnav.airac import assess_currency
from openflightnav.geo import bounding_boxes_deg, haversine_nm, point_in_geojson_geometry
from openflightnav.magnetic import IGRFModel
from openflightnav.schema import SUPPORTED_SCHEMA_MAJORS, parse_schema_version
from openflightnav.terrain import SrtmHgtTerrainProvider
from openflightnav.types import (
    Airport,
    AirspaceVolume,
    AirwayLeg,
    CurrencyAssessment,
    DataAnomaly,
    DataQuality,
    FasBlock,
    Frequency,
    GbasPath,
    GeometryStatus,
    Localizer,
    MagneticField,
    MagVarSource,
    Navaid,
    Obstacle,
    ProcedureLeg,
    ProcedureLegGeometry,
    Runway,
    RunwayEnd,
    SourceProvenance,
    TerrainSample,
    Waypoint,
)


class NavDatabase:
    """Read-only, offline spatial aeronautical query interface over SQLite + R-Tree."""

    def __init__(
        self,
        db_path: str | Path,
        *,
        terrain_provider: SrtmHgtTerrainProvider | None = None,
        igrf_model: IGRFModel | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        if not self.db_path.is_file():
            raise FileNotFoundError(f"OpenFlightNav database not found: {self.db_path}")
        self._conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)
        self._conn.row_factory = sqlite3.Row
        self._terrain = terrain_provider or SrtmHgtTerrainProvider(None)
        self._igrf = igrf_model or IGRFModel()
        self._meta_cache: dict[str, str] | None = None
        self._tables_cache: set[str] | None = None
        self._schema_version_tuple: tuple[int, int, int] = self._negotiate_schema_version()

    def _negotiate_schema_version(self) -> tuple[int, int, int]:
        """Validate database schema version compatibility (supports Schema v1 and v2)."""
        ver_str = self.metadata().get("schema_version", "1.0.0")
        parsed = parse_schema_version(ver_str)
        if parsed[0] not in SUPPORTED_SCHEMA_MAJORS:
            self._conn.close()
            raise ValueError(
                f"Unsupported OpenFlightNav database schema_version {ver_str!r} "
                f"(supported major versions: {SUPPORTED_SCHEMA_MAJORS})."
            )
        return parsed

    def _tables(self) -> set[str]:
        if self._tables_cache is None:
            rows = self._conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
            self._tables_cache = {r[0] for r in rows}
        return self._tables_cache

    @staticmethod
    def _opt(row: sqlite3.Row, col: str, default: Any = None) -> Any:
        try:
            val = row[col]
            return default if val is None else val
        except (IndexError, KeyError):
            return default

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> NavDatabase:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    # ------------------------------------------------------------------
    # Metadata, Provenance, Currency & Anomalies
    # ------------------------------------------------------------------

    def metadata(self) -> dict[str, str]:
        if self._meta_cache is None:
            rows = self._conn.execute("SELECT key, value FROM build_metadata").fetchall()
            self._meta_cache = {r["key"]: r["value"] for r in rows}
        return dict(self._meta_cache)

    @property
    def schema_version(self) -> str:
        return self.metadata().get("schema_version", "1.0.0")

    @property
    def schema_major(self) -> int:
        return self._schema_version_tuple[0]

    @property
    def schema_minor(self) -> int:
        return self._schema_version_tuple[1]

    @property
    def has_localizers(self) -> bool:
        return "localizers" in self._tables()

    @property
    def has_gbas_paths(self) -> bool:
        return "gbas_paths" in self._tables()

    @property
    def has_procedure_geometries(self) -> bool:
        return "procedure_leg_geometries" in self._tables()

    @property
    def airac_cycle(self) -> str:
        return self.metadata().get("airac_cycle", "")

    @property
    def effective_start_utc(self) -> str:
        return self.metadata().get("effective_start_utc", "")

    @property
    def effective_end_utc(self) -> str:
        return self.metadata().get("effective_end_utc", "")

    @property
    def dof_currency_date(self) -> str:
        return self.metadata().get("dof_currency_date", "")

    def currency(self, query_utc: datetime | None = None) -> CurrencyAssessment:
        """Evaluate whether this database snapshot is current for `query_utc`."""
        return assess_currency(self.airac_cycle, query_utc=query_utc)

    def provenance(self) -> list[SourceProvenance]:
        rows = self._conn.execute(
            "SELECT * FROM source_provenance ORDER BY source_id"
        ).fetchall()
        return [
            SourceProvenance(
                source_id=r["source_id"],
                authority=r["authority"],
                dataset_name=r["dataset_name"],
                airac_cycle=r["airac_cycle"],
                effective_start_utc=r["effective_start_utc"],
                effective_end_utc=r["effective_end_utc"],
                license_class=r["license_class"],
                license_notes=r["license_notes"],
                file_name=r["file_name"],
                sha256=r["sha256"],
                record_count=r["record_count"],
                source_url=r["source_url"],
            )
            for r in rows
        ]

    def anomalies(self, category: str | None = None, limit: int = 500) -> list[DataAnomaly]:
        if category:
            rows = self._conn.execute(
                "SELECT * FROM data_anomalies WHERE category = ? ORDER BY id LIMIT ?",
                (category, limit),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM data_anomalies ORDER BY id LIMIT ?", (limit,)
            ).fetchall()
        return [
            DataAnomaly(
                anomaly_id=r["id"],
                severity=r["severity"],
                category=r["category"],
                entity_key=r["entity_key"],
                source_a=r["source_a"],
                source_b=r["source_b"],
                description=r["description"],
                metric_value=r["metric_value"],
            )
            for r in rows
        ]

    # ------------------------------------------------------------------
    # Airports, Runways, Frequencies & Remarks
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_airport(r: sqlite3.Row, dist_nm: float | None = None) -> Airport:
        return Airport(
            id=r["id"],
            site_no=r["site_no"],
            arpt_id=r["arpt_id"],
            icao_id=r["icao_id"],
            ident=r["ident"],
            site_type=r["site_type"],
            name=r["name"],
            city=r["city"],
            state_code=r["state_code"],
            country_code=r["country_code"],
            ownership=r["ownership"],
            facility_use=r["facility_use"],
            lat_deg=r["lat_deg"],
            lon_deg=r["lon_deg"],
            elev_ft_msl=r["elev_ft_msl"],
            mag_var_deg=r["mag_var_deg"],
            tpa_agl_ft=r["tpa_agl_ft"],
            is_towered=bool(r["is_towered"]),
            twr_type=r["twr_type"],
            ctaf_mhz=r["ctaf_mhz"],
            unicom_mhz=r["unicom_mhz"],
            fss_name=r["fss_name"],
            chart_name=r["chart_name"],
            fuel_types=r["fuel_types"],
            bcn_color=r["bcn_color"],
            status=r["status"],
            source_id=r["source_id"],
            quality=DataQuality(r["quality"]),
            distance_nm=round(dist_nm, 4) if dist_nm is not None else None,
        )

    @staticmethod
    def _row_to_runway_end(r: sqlite3.Row, dist_nm: float | None = None) -> RunwayEnd:
        return RunwayEnd(
            id=r["id"],
            site_no=r["site_no"],
            arpt_id=r["arpt_id"],
            icao_id=r["icao_id"],
            rwy_id=r["rwy_id"],
            rwy_end_id=r["rwy_end_id"],
            thr_lat_deg=r["thr_lat_deg"],
            thr_lon_deg=r["thr_lon_deg"],
            disp_thr_lat_deg=r["disp_thr_lat_deg"],
            disp_thr_lon_deg=r["disp_thr_lon_deg"],
            disp_thr_ft=r["disp_thr_ft"],
            thr_elev_ft_msl=r["thr_elev_ft_msl"],
            true_hdg_deg=r["true_hdg_deg"],
            len_ft=r["len_ft"],
            width_ft=r["width_ft"],
            pattern_chirality=r["pattern_chirality"],
            right_hand_traffic=bool(r["right_hand_traffic"]),
            vgpa_deg=r["vgpa_deg"],
            ils_type=r["ils_type"],
            parallel_group_id=r["parallel_group_id"],
            intersects_rwy_ids=r["intersects_rwy_ids"],
            surface_polygon_json=r["surface_polygon_json"],
            source_id=r["source_id"],
            quality=DataQuality(r["quality"]),
            distance_nm=round(dist_nm, 4) if dist_nm is not None else None,
        )

    def get_airport(self, ident: str) -> Airport | None:
        key = ident.strip().upper()
        row = self._conn.execute(
            "SELECT * FROM airports WHERE ident = ? OR icao_id = ? OR arpt_id = ? "
            "ORDER BY CASE WHEN ident = ? THEN 0 WHEN icao_id = ? THEN 1 ELSE 2 END LIMIT 1",
            (key, key, key, key, key),
        ).fetchone()
        return self._row_to_airport(row) if row else None

    def _query_rtree_points(
        self, table: str, rtree: str, lat_deg: float, lon_deg: float, radius_nm: float
    ) -> list[sqlite3.Row]:
        rows: list[sqlite3.Row] = []
        seen: set[int] = set()
        for min_lat, max_lat, min_lon, max_lon in bounding_boxes_deg(lat_deg, lon_deg, radius_nm):
            chunk = self._conn.execute(
                f"""SELECT t.* FROM {table} t
                    JOIN {rtree} r ON t.id = r.id
                    WHERE r.min_lat >= ? AND r.max_lat <= ?
                      AND r.min_lon >= ? AND r.max_lon <= ?""",
                (min_lat, max_lat, min_lon, max_lon),
            ).fetchall()
            for r in chunk:
                rid = r["id"]
                if rid not in seen:
                    seen.add(rid)
                    rows.append(r)
        return rows

    def nearby_airports(
        self,
        lat_deg: float,
        lon_deg: float,
        radius_nm: float = 25.0,
        *,
        limit: int = 50,
        public_only: bool = False,
        site_types: tuple[str, ...] | None = None,
    ) -> list[Airport]:
        rows = self._query_rtree_points("airports", "rtree_airports", lat_deg, lon_deg, radius_nm)
        out: list[tuple[float, Airport]] = []
        for r in rows:
            if public_only and r["facility_use"] != "PU":
                continue
            if site_types and r["site_type"] not in site_types:
                continue
            d = haversine_nm(lat_deg, lon_deg, r["lat_deg"], r["lon_deg"])
            if d <= radius_nm:
                out.append((d, self._row_to_airport(r, d)))
        out.sort(key=lambda x: (x[0], x[1].ident))
        return [a for _, a in out[:limit]]

    def get_runways(self, ident: str) -> list[Runway]:
        apt = self.get_airport(ident)
        if not apt:
            return []
        rows = self._conn.execute(
            "SELECT * FROM runways WHERE site_no = ? ORDER BY rwy_id", (apt.site_no,)
        ).fetchall()
        return [
            Runway(
                id=r["id"],
                site_no=r["site_no"],
                arpt_id=r["arpt_id"],
                rwy_id=r["rwy_id"],
                length_ft=r["length_ft"],
                width_ft=r["width_ft"],
                surface_code=r["surface_code"],
                condition=r["condition"],
                treatment_code=r["treatment_code"],
                lighting_code=r["lighting_code"],
                source_id=r["source_id"],
            )
            for r in rows
        ]

    def get_runway_ends(self, ident: str) -> list[RunwayEnd]:
        apt = self.get_airport(ident)
        if not apt:
            return []
        rows = self._conn.execute(
            "SELECT * FROM runway_ends WHERE site_no = ? ORDER BY rwy_id, rwy_end_id",
            (apt.site_no,),
        ).fetchall()
        return [self._row_to_runway_end(r) for r in rows]

    def nearby_runway_ends(
        self,
        lat_deg: float,
        lon_deg: float,
        radius_nm: float = 10.0,
        *,
        limit: int = 32,
    ) -> list[RunwayEnd]:
        rows = self._query_rtree_points("runway_ends", "rtree_runway_ends", lat_deg, lon_deg, radius_nm)
        out: list[tuple[float, RunwayEnd]] = []
        for r in rows:
            d = haversine_nm(lat_deg, lon_deg, r["thr_lat_deg"], r["thr_lon_deg"])
            if d <= radius_nm:
                out.append((d, self._row_to_runway_end(r, d)))
        out.sort(key=lambda x: (x[0], x[1].icao_id, x[1].rwy_end_id))
        return [e for _, e in out[:limit]]

    def get_frequencies(self, ident: str) -> list[Frequency]:
        apt = self.get_airport(ident)
        if not apt:
            return []
        rows = self._conn.execute(
            "SELECT * FROM frequencies WHERE site_no = ? OR arpt_id = ? ORDER BY source_table, freq_use, freq_mhz",
            (apt.site_no, apt.arpt_id),
        ).fetchall()
        return [
            Frequency(
                id=r["id"],
                site_no=r["site_no"],
                arpt_id=r["arpt_id"],
                source_table=r["source_table"],
                freq_mhz=r["freq_mhz"],
                freq_raw=r["freq_raw"],
                freq_use=r["freq_use"],
                facility_type=r["facility_type"],
                callsign=r["callsign"],
                phone=r["phone"],
                source_id=r["source_id"],
            )
            for r in rows
        ]

    def get_remarks(self, ident: str) -> list[tuple[str, str]]:
        apt = self.get_airport(ident)
        if not apt:
            return []
        rows = self._conn.execute(
            "SELECT element, remark FROM airport_remarks WHERE site_no = ? ORDER BY id",
            (apt.site_no,),
        ).fetchall()
        return [(r["element"], r["remark"]) for r in rows]

    # ------------------------------------------------------------------
    # Navaids, Waypoints, Airways & Procedures
    # ------------------------------------------------------------------

    def nearby_navaids(
        self,
        lat_deg: float,
        lon_deg: float,
        radius_nm: float = 50.0,
        *,
        nav_kind: str | None = None,
        limit: int = 50,
    ) -> list[Navaid]:
        rows = self._query_rtree_points("navaids", "rtree_navaids", lat_deg, lon_deg, radius_nm)
        out: list[tuple[float, Navaid]] = []
        for r in rows:
            if nav_kind and r["nav_kind"] != nav_kind:
                continue
            d = haversine_nm(lat_deg, lon_deg, r["lat_deg"], r["lon_deg"])
            if d <= radius_nm:
                out.append((
                    d,
                    Navaid(
                        id=r["id"],
                        area_code=r["area_code"],
                        nav_kind=r["nav_kind"],
                        ident=r["ident"],
                        icao_region=r["icao_region"],
                        freq_khz_or_10khz=r["freq_khz_or_10khz"],
                        nav_class=r["nav_class"],
                        lat_deg=r["lat_deg"],
                        lon_deg=r["lon_deg"],
                        mag_var_deg=r["mag_var_deg"],
                        name=r["name"],
                        source_id=r["source_id"],
                        distance_nm=round(d, 4),
                        dme_lat_deg=self._opt(r, "dme_lat_deg"),
                        dme_lon_deg=self._opt(r, "dme_lon_deg"),
                        dme_elev_ft=self._opt(r, "dme_elev_ft"),
                        station_decl_deg=self._opt(r, "station_decl_deg"),
                        dme_bias_nm=self._opt(r, "dme_bias_nm"),
                        nav_scope=self._opt(r, "nav_scope", ""),
                    ),
                ))
        out.sort(key=lambda x: (x[0], x[1].ident))
        return [n for _, n in out[:limit]]

    def nearby_waypoints(
        self,
        lat_deg: float,
        lon_deg: float,
        radius_nm: float = 25.0,
        *,
        wp_scope: str | None = None,
        limit: int = 100,
    ) -> list[Waypoint]:
        rows = self._query_rtree_points("waypoints", "rtree_waypoints", lat_deg, lon_deg, radius_nm)
        out: list[tuple[float, Waypoint]] = []
        for r in rows:
            if wp_scope and r["wp_scope"] != wp_scope:
                continue
            d = haversine_nm(lat_deg, lon_deg, r["lat_deg"], r["lon_deg"])
            if d <= radius_nm:
                out.append((
                    d,
                    Waypoint(
                        id=r["id"],
                        area_code=r["area_code"],
                        wp_scope=r["wp_scope"],
                        airport_id=r["airport_id"],
                        ident=r["ident"],
                        icao_region=r["icao_region"],
                        wp_type=r["wp_type"],
                        lat_deg=r["lat_deg"],
                        lon_deg=r["lon_deg"],
                        name=r["name"],
                        source_id=r["source_id"],
                        distance_nm=round(d, 4),
                    ),
                ))
        out.sort(key=lambda x: (x[0], x[1].ident))
        return [w for _, w in out[:limit]]

    def get_airway(self, route_id: str) -> list[AirwayLeg]:
        rows = self._conn.execute(
            "SELECT * FROM airways WHERE route_id = ? ORDER BY seq_no",
            (route_id.strip().upper(),),
        ).fetchall()
        return [
            AirwayLeg(
                id=r["id"],
                area_code=r["area_code"],
                route_id=r["route_id"],
                seq_no=r["seq_no"],
                fix_ident=r["fix_ident"],
                fix_region=r["fix_region"],
                fix_sec=r["fix_sec"],
                route_type=r["route_type"],
                min_alt=r["min_alt"],
                max_alt=r["max_alt"],
                source_id=r["source_id"],
            )
            for r in rows
        ]

    def get_procedures(
        self,
        airport_id: str,
        *,
        proc_type: str | None = None,
        proc_id: str | None = None,
    ) -> list[ProcedureLeg]:
        aid = airport_id.strip().upper()
        sql = "SELECT * FROM procedure_legs WHERE airport_id = ?"
        params: list[Any] = [aid]
        if proc_type:
            sql += " AND proc_type = ?"
            params.append(proc_type.strip().upper())
        if proc_id:
            sql += " AND proc_id = ?"
            params.append(proc_id.strip().upper())
        sql += " ORDER BY proc_type, proc_id, transition_id, seq_no"
        rows = self._conn.execute(sql, params).fetchall()
        return [
            ProcedureLeg(
                id=r["id"],
                area_code=r["area_code"],
                airport_id=r["airport_id"],
                proc_type=r["proc_type"],
                proc_id=r["proc_id"],
                route_type=r["route_type"],
                transition_id=r["transition_id"],
                seq_no=r["seq_no"],
                fix_ident=r["fix_ident"],
                fix_region=r["fix_region"],
                path_term=r["path_term"],
                turn_dir=r["turn_dir"],
                alt_desc=r["alt_desc"],
                alt1_ft=r["alt1_ft"],
                alt2_ft=r["alt2_ft"],
                speed_kt=r["speed_kt"],
                is_missed_approach=bool(r["is_missed_approach"]),
                fix_lat_deg=r["fix_lat_deg"],
                fix_lon_deg=r["fix_lon_deg"],
                source_id=r["source_id"],
                fix_sec=self._opt(r, "fix_sec", ""),
                wp_desc=self._opt(r, "wp_desc", ""),
                is_flyover=bool(self._opt(r, "is_flyover", 0)),
                is_end_of_route=bool(self._opt(r, "is_end_of_route", 0)),
                fix_role=self._opt(r, "fix_role", ""),
                turn_dir_valid=bool(self._opt(r, "turn_dir_valid", 0)),
                rnp_nm=self._opt(r, "rnp_nm"),
                rec_navaid=self._opt(r, "rec_navaid", ""),
                rec_navaid_region=self._opt(r, "rec_navaid_region", ""),
                rec_navaid_sec=self._opt(r, "rec_navaid_sec", ""),
                arc_radius_nm=self._opt(r, "arc_radius_nm"),
                theta_deg=self._opt(r, "theta_deg"),
                rho_nm=self._opt(r, "rho_nm"),
                course_deg=self._opt(r, "course_deg"),
                course_is_true=bool(self._opt(r, "course_is_true", 0)),
                route_dist_nm=self._opt(r, "route_dist_nm"),
                hold_time_min=self._opt(r, "hold_time_min"),
                alt1_ref=self._opt(r, "alt1_ref", ""),
                alt2_ref=self._opt(r, "alt2_ref", ""),
                trans_alt_ft=self._opt(r, "trans_alt_ft"),
                speed_desc=self._opt(r, "speed_desc", ""),
                vpa_deg=self._opt(r, "vpa_deg"),
                center_fix=self._opt(r, "center_fix", ""),
                center_fix_region=self._opt(r, "center_fix_region", ""),
                center_fix_sec=self._opt(r, "center_fix_sec", ""),
                center_fix_lat_deg=self._opt(r, "center_fix_lat_deg"),
                center_fix_lon_deg=self._opt(r, "center_fix_lon_deg"),
                rec_navaid_lat_deg=self._opt(r, "rec_navaid_lat_deg"),
                rec_navaid_lon_deg=self._opt(r, "rec_navaid_lon_deg"),
                rec_navaid_dme_lat_deg=self._opt(r, "rec_navaid_dme_lat_deg"),
                rec_navaid_dme_lon_deg=self._opt(r, "rec_navaid_dme_lon_deg"),
                route_qual1=self._opt(r, "route_qual1", ""),
                route_qual2=self._opt(r, "route_qual2", ""),
                los_flags=self._opt(r, "los_flags", ""),
                cifp_record_no=self._opt(r, "cifp_record_no"),
                cifp_cycle_date=self._opt(r, "cifp_cycle_date", ""),
                arinc_wp_desc_role=self._opt(r, "arinc_wp_desc_role", ""),
                msa_center_fix=self._opt(r, "msa_center_fix", ""),
                msa_center_fix_region=self._opt(r, "msa_center_fix_region", ""),
                msa_center_fix_sec=self._opt(r, "msa_center_fix_sec", ""),
                rec_navaid_dme_bias_nm=self._opt(r, "rec_navaid_dme_bias_nm"),
            )
            for r in rows
        ]

    def get_localizers(self, airport_id: str) -> list[Localizer]:
        """Return published CIFP `PI` localizers/glideslopes for an airport (Schema v2)."""
        if not self.has_localizers:
            return []
        rows = self._conn.execute(
            "SELECT * FROM localizers WHERE airport_id = ? ORDER BY runway_id, loc_ident",
            (airport_id.strip().upper(),),
        ).fetchall()
        return [
            Localizer(
                id=r["id"],
                area_code=r["area_code"],
                airport_id=r["airport_id"],
                icao_region=r["icao_region"],
                loc_ident=r["loc_ident"],
                category=r["category"],
                freq_10khz=r["freq_10khz"],
                runway_id=r["runway_id"],
                loc_lat_deg=r["loc_lat_deg"],
                loc_lon_deg=r["loc_lon_deg"],
                loc_bearing_deg=r["loc_bearing_deg"],
                loc_bearing_is_true=bool(r["loc_bearing_is_true"]),
                gs_lat_deg=r["gs_lat_deg"],
                gs_lon_deg=r["gs_lon_deg"],
                loc_width_deg=r["loc_width_deg"],
                gs_angle_deg=r["gs_angle_deg"],
                station_decl_deg=r["station_decl_deg"],
                gs_elev_ft=r["gs_elev_ft"],
                tch_ft=r["tch_ft"],
                source_id=r["source_id"],
            )
            for r in rows
        ]

    def get_gbas_paths(self, airport_id: str) -> list[GbasPath]:
        """Return published CIFP `PT` GBAS/GLS reference paths for an airport (Schema v2.1)."""
        if not self.has_gbas_paths:
            return []
        rows = self._conn.execute(
            "SELECT * FROM gbas_paths WHERE airport_id = ? ORDER BY runway_id, gls_ref_path_ident",
            (airport_id.strip().upper(),),
        ).fetchall()
        return [
            GbasPath(
                id=r["id"],
                area_code=r["area_code"],
                airport_id=r["airport_id"],
                icao_region=r["icao_region"],
                gls_ref_path_ident=r["gls_ref_path_ident"],
                category=r["category"],
                gls_channel=r["gls_channel"],
                runway_id=r["runway_id"],
                approach_bearing_deg=r["approach_bearing_deg"],
                approach_bearing_is_true=bool(r["approach_bearing_is_true"]),
                station_lat_deg=r["station_lat_deg"],
                station_lon_deg=r["station_lon_deg"],
                station_ident=r["station_ident"],
                glidepath_angle_deg=r["glidepath_angle_deg"],
                mag_var_deg=r["mag_var_deg"],
                station_elev_ft=r["station_elev_ft"],
                service_volume_radius_nm=r["service_volume_radius_nm"],
                source_id=r["source_id"],
            )
            for r in rows
        ]

    @staticmethod
    def _row_to_procedure_geometry(r: sqlite3.Row) -> ProcedureLegGeometry:
        mv_src_raw = r["mag_var_source"] or MagVarSource.UNAVAILABLE.value
        try:
            mv_src = MagVarSource(mv_src_raw)
        except ValueError:
            mv_src = MagVarSource.UNAVAILABLE
        return ProcedureLegGeometry(
            id=r["id"],
            leg_id=r["leg_id"],
            leg_uid=r["leg_uid"],
            airport_id=r["airport_id"],
            proc_type=r["proc_type"],
            proc_id=r["proc_id"],
            route_type=r["route_type"],
            transition_id=r["transition_id"],
            seq_no=r["seq_no"],
            path_term=r["path_term"],
            geom_status=GeometryStatus(r["geom_status"]),
            status_reason=r["status_reason"],
            is_missed_approach=bool(r["is_missed_approach"]),
            is_flyover=bool(r["is_flyover"]),
            fix_role=r["fix_role"],
            mag_var_used_deg=r["mag_var_used_deg"],
            mag_var_source=mv_src,
            true_course_deg=r["true_course_deg"],
            start_lat_deg=r["start_lat_deg"],
            start_lon_deg=r["start_lon_deg"],
            end_lat_deg=r["end_lat_deg"],
            end_lon_deg=r["end_lon_deg"],
            arc_center_lat_deg=r["arc_center_lat_deg"],
            arc_center_lon_deg=r["arc_center_lon_deg"],
            arc_radius_m=r["arc_radius_m"],
            arc_sweep_deg=r["arc_sweep_deg"],
            length_m=r["length_m"],
            min_lat=r["min_lat"],
            max_lat=r["max_lat"],
            min_lon=r["min_lon"],
            max_lon=r["max_lon"],
            geometry_geojson=r["geometry_geojson"],
            parameters_json=r["parameters_json"],
            assumptions_json=r["assumptions_json"],
            source_id=r["source_id"],
            arinc_wp_desc_role=NavDatabase._opt(r, "arinc_wp_desc_role", ""),
        )

    def get_procedure_geometries(
        self,
        airport_id: str,
        *,
        proc_type: str | None = None,
        proc_id: str | None = None,
        transition_id: str | None = None,
        status: GeometryStatus | str | None = None,
    ) -> list[ProcedureLegGeometry]:
        """Return reconstructed procedure leg geometries for an airport (Schema v2)."""
        if not self.has_procedure_geometries:
            return []
        sql = "SELECT * FROM procedure_leg_geometries WHERE airport_id = ?"
        params: list[Any] = [airport_id.strip().upper()]
        if proc_type:
            sql += " AND proc_type = ?"
            params.append(proc_type.strip().upper())
        if proc_id:
            sql += " AND proc_id = ?"
            params.append(proc_id.strip().upper())
        if transition_id is not None:
            sql += " AND transition_id = ?"
            params.append(transition_id.strip().upper())
        if status is not None:
            st_val = status.value if isinstance(status, GeometryStatus) else str(status).strip().upper()
            sql += " AND geom_status = ?"
            params.append(st_val)
        sql += " ORDER BY proc_type, proc_id, route_type, transition_id, seq_no"
        rows = self._conn.execute(sql, params).fetchall()
        return [self._row_to_procedure_geometry(r) for r in rows]

    def nearby_procedure_geometries(
        self,
        lat_deg: float,
        lon_deg: float,
        radius_nm: float = 15.0,
        *,
        proc_type: str | None = None,
        limit: int = 500,
    ) -> list[ProcedureLegGeometry]:
        """Spatial R-Tree lookup for resolved/anchored procedure leg geometries (Schema v2)."""
        if not self.has_procedure_geometries or "rtree_procedure_geoms" not in self._tables():
            return []
        rows: list[sqlite3.Row] = []
        seen: set[int] = set()
        pt_filter = proc_type.strip().upper() if proc_type else None
        for min_lat, max_lat, min_lon, max_lon in bounding_boxes_deg(lat_deg, lon_deg, radius_nm):
            sql = """SELECT g.* FROM procedure_leg_geometries g
                     JOIN rtree_procedure_geoms r ON g.id = r.id
                     WHERE r.max_lat >= ? AND r.min_lat <= ?
                       AND r.max_lon >= ? AND r.min_lon <= ?"""
            params: list[Any] = [min_lat, max_lat, min_lon, max_lon]
            if pt_filter:
                sql += " AND g.proc_type = ?"
                params.append(pt_filter)
            sql += " ORDER BY g.airport_id, g.proc_type, g.proc_id, g.route_type, g.transition_id, g.seq_no LIMIT ?"
            params.append(limit)
            for r in self._conn.execute(sql, params).fetchall():
                if r["id"] not in seen:
                    seen.add(r["id"])
                    rows.append(r)
        return [self._row_to_procedure_geometry(r) for r in rows[:limit]]

    def get_fas_blocks(self, airport_id: str) -> list[FasBlock]:
        rows = self._conn.execute(
            "SELECT * FROM fas_blocks WHERE airport_id = ? ORDER BY approach_id, runway_id",
            (airport_id.strip().upper(),),
        ).fetchall()
        return [
            FasBlock(
                id=r["id"],
                area_code=r["area_code"],
                airport_id=r["airport_id"],
                approach_id=r["approach_id"],
                runway_id=r["runway_id"],
                waas_channel=r["waas_channel"],
                operation_type=r["operation_type"],
                ltp_lat_deg=r["ltp_lat_deg"],
                ltp_lon_deg=r["ltp_lon_deg"],
                ltp_ellipsoidal_height_m=r["ltp_ellipsoidal_height_m"],
                glidepath_angle_deg=r["glidepath_angle_deg"],
                tch_ft=r["tch_ft"],
                fas_crc32=r["fas_crc32"],
                source_id=r["source_id"],
            )
            for r in rows
        ]

    # ------------------------------------------------------------------
    # Airspace & Obstacles
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_airspace(r: sqlite3.Row) -> AirspaceVolume:
        return AirspaceVolume(
            id=r["id"],
            vol_id=r["vol_id"],
            airspace_class=r["airspace_class"],
            airspace_kind=r["airspace_kind"],
            name=r["name"],
            icao_region=r["icao_region"],
            lower_ft=r["lower_ft"],
            lower_ref=r["lower_ref"],
            upper_ft=r["upper_ft"],
            upper_ref=r["upper_ref"],
            min_lat=r["min_lat"],
            max_lat=r["max_lat"],
            min_lon=r["min_lon"],
            max_lon=r["max_lon"],
            polygon_geojson=r["polygon_geojson"],
            source_id=r["source_id"],
            quality=DataQuality(r["quality"]),
        )

    def airspace_at_point(
        self,
        lat_deg: float,
        lon_deg: float,
        alt_ft_msl: float | None = None,
    ) -> list[AirspaceVolume]:
        """Return all airspace volumes whose 2D polygon (and optional MSL altitude) contain point."""
        rows = self._conn.execute(
            """SELECT a.* FROM airspace_volumes a
               JOIN rtree_airspace r ON a.id = r.id
               WHERE r.min_lat <= ? AND r.max_lat >= ?
                 AND r.min_lon <= ? AND r.max_lon >= ?""",
            (lat_deg, lat_deg, lon_deg, lon_deg),
        ).fetchall()
        hits: list[AirspaceVolume] = []
        for r in rows:
            if alt_ft_msl is not None:
                if r["lower_ref"] in ("MSL", "FL") and r["lower_ft"] is not None:
                    if alt_ft_msl < r["lower_ft"]:
                        continue
                if r["upper_ref"] in ("MSL", "FL") and r["upper_ft"] is not None:
                    if alt_ft_msl > r["upper_ft"]:
                        continue
            geom = json.loads(r["polygon_geojson"])
            if point_in_geojson_geometry(lon_deg, lat_deg, geom):
                hits.append(self._row_to_airspace(r))
        hits.sort(key=lambda v: (v.airspace_kind, v.airspace_class, v.lower_ft or 0.0, v.name))
        return hits

    def nearby_airspace(
        self,
        lat_deg: float,
        lon_deg: float,
        radius_nm: float = 15.0,
        *,
        limit: int = 100,
    ) -> list[AirspaceVolume]:
        """Return airspace volumes whose bounding boxes intersect the search box."""
        rows: list[sqlite3.Row] = []
        seen: set[int] = set()
        for min_lat, max_lat, min_lon, max_lon in bounding_boxes_deg(lat_deg, lon_deg, radius_nm):
            chunk = self._conn.execute(
                """SELECT a.* FROM airspace_volumes a
                   JOIN rtree_airspace r ON a.id = r.id
                   WHERE r.max_lat >= ? AND r.min_lat <= ?
                     AND r.max_lon >= ? AND r.min_lon <= ?
                   ORDER BY a.airspace_kind, a.airspace_class, a.name
                   LIMIT ?""",
                (min_lat, max_lat, min_lon, max_lon, limit),
            ).fetchall()
            for r in chunk:
                if r["id"] not in seen:
                    seen.add(r["id"])
                    rows.append(r)
        return [self._row_to_airspace(r) for r in rows[:limit]]

    def nearby_obstacles(
        self,
        lat_deg: float,
        lon_deg: float,
        radius_nm: float = 10.0,
        *,
        min_agl_ft: int = 0,
        limit: int = 200,
    ) -> list[Obstacle]:
        rows = self._query_rtree_points("obstacles", "rtree_obstacles", lat_deg, lon_deg, radius_nm)
        out: list[tuple[float, Obstacle]] = []
        for r in rows:
            if min_agl_ft > 0 and (r["agl_ft"] is None or r["agl_ft"] < min_agl_ft):
                continue
            d = haversine_nm(lat_deg, lon_deg, r["lat_deg"], r["lon_deg"])
            if d <= radius_nm:
                out.append((
                    d,
                    Obstacle(
                        id=r["id"],
                        oas_num=r["oas_num"],
                        verified=r["verified"],
                        country=r["country"],
                        state=r["state"],
                        city=r["city"],
                        lat_deg=r["lat_deg"],
                        lon_deg=r["lon_deg"],
                        obs_type=r["obs_type"],
                        quantity=r["quantity"],
                        agl_ft=r["agl_ft"],
                        amsl_ft=r["amsl_ft"],
                        lighting=r["lighting"],
                        horiz_acc=r["horiz_acc"],
                        vert_acc=r["vert_acc"],
                        marking=r["marking"],
                        asn=r["asn"],
                        source_id=r["source_id"],
                        distance_nm=round(d, 4),
                    ),
                ))
        out.sort(key=lambda x: (x[0], -(x[1].agl_ft or 0)))
        return [o for _, o in out[:limit]]

    # ------------------------------------------------------------------
    # Magnetic Field, Terrain & Language-Independent GeoJSON Export
    # ------------------------------------------------------------------

    def magnetic_field(
        self,
        lat_deg: float,
        lon_deg: float,
        alt_km: float = 0.0,
        when: datetime | date | float | None = None,
    ) -> MagneticField:
        ts = when if when is not None else datetime.now(timezone.utc)
        return self._igrf.evaluate(lat_deg, lon_deg, alt_km=alt_km, when=ts)

    def terrain_elevation(self, lat_deg: float, lon_deg: float) -> TerrainSample:
        return self._terrain.sample(lat_deg, lon_deg)

    def export_region_geojson(
        self,
        lat_deg: float,
        lon_deg: float,
        radius_nm: float = 25.0,
        *,
        include_airspace: bool = True,
        include_runway_surfaces: bool = True,
        airspace_limit: int = 100,
    ) -> dict[str, Any]:
        """Export a language-independent GeoJSON FeatureCollection for web maps and GIS tools."""
        features: list[dict[str, Any]] = []
        airports = self.nearby_airports(lat_deg, lon_deg, radius_nm, limit=200)
        for a in airports:
            features.append({
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [a.lon_deg, a.lat_deg]},
                "properties": {
                    "layer": "airport",
                    "ident": a.ident,
                    "arpt_id": a.arpt_id,
                    "name": a.name,
                    "site_type": a.site_type,
                    "elev_ft_msl": a.elev_ft_msl,
                    "tpa_agl_ft": a.tpa_agl_ft,
                    "is_towered": a.is_towered,
                    "ctaf_mhz": a.ctaf_mhz,
                    "source_id": a.source_id,
                },
            })
        if include_runway_surfaces:
            seen_rwys: set[tuple[str, str]] = set()
            for e in self.nearby_runway_ends(lat_deg, lon_deg, radius_nm, limit=400):
                key = (e.site_no, e.rwy_id)
                if key in seen_rwys or not e.surface_polygon_json:
                    continue
                seen_rwys.add(key)
                features.append({
                    "type": "Feature",
                    "geometry": json.loads(e.surface_polygon_json),
                    "properties": {
                        "layer": "runway_surface",
                        "icao_id": e.icao_id,
                        "rwy_id": e.rwy_id,
                        "len_ft": e.len_ft,
                        "width_ft": e.width_ft,
                        "source_id": e.source_id,
                    },
                })
        for n in self.nearby_navaids(lat_deg, lon_deg, radius_nm, limit=100):
            features.append({
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [n.lon_deg, n.lat_deg]},
                "properties": {
                    "layer": "navaid",
                    "ident": n.ident,
                    "nav_kind": n.nav_kind,
                    "freq": n.freq_khz_or_10khz,
                    "name": n.name,
                    "source_id": n.source_id,
                },
            })
        if include_airspace:
            for v in self.nearby_airspace(lat_deg, lon_deg, radius_nm, limit=airspace_limit):
                features.append({
                    "type": "Feature",
                    "geometry": json.loads(v.polygon_geojson),
                    "properties": {
                        "layer": "airspace",
                        "vol_id": v.vol_id,
                        "airspace_class": v.airspace_class,
                        "airspace_kind": v.airspace_kind,
                        "name": v.name,
                        "lower_ft": v.lower_ft,
                        "lower_ref": v.lower_ref,
                        "upper_ft": v.upper_ft,
                        "upper_ref": v.upper_ref,
                        "source_id": v.source_id,
                    },
                })
        return {
            "type": "FeatureCollection",
            "metadata": {
                "contract": "openflightnav.region_geojson.v1",
                "schema_version": self.schema_version,
                "generator": "openflightnav",
                "airac_cycle": self.airac_cycle,
                "effective_start_utc": self.effective_start_utc,
                "effective_end_utc": self.effective_end_utc,
                "disclaimer": (
                    "OpenFlightNav processes publicly available aeronautical data. It is not "
                    "FAA-certified or approved as a primary IFR navigation database. Users and "
                    "integrating applications are responsible for determining its suitability for "
                    "their intended use."
                ),
            },
            "features": features,
        }
