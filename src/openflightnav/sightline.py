"""SightLine Phase 4 Integration Adapter (`nav_schema_v1` + ML Context Vector/Graph Encoders).

Implements SightLine's hexagonal Navigation Database Adapter contract
(`research/phase4/06-context/CONTEXT_AND_MULTIMODAL_AUDIT.md`, §3–§4):
  - Canonical `nav_schema_v1` DTOs with mandatory provenance & AIRAC validity windows
  - Historically correct AIRAC selection for recorded training trajectories
  - Canonical Runway-Relative Chirality-Normalized Frame (F_rwy) & Ego-Velocity Frame (F_ego)
  - Compact, fixed-width, permutation-invariant float32 token/graph tensors for ML encoders
    without airport coordinate memorization or reliance on satellite imagery embeddings.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from openflightnav.catalog import AiracCatalog
from openflightnav.database import NavDatabase
from openflightnav.geo import (
    METERS_PER_FT,
    METERS_PER_NM,
    enu_to_ego_frame,
    enu_to_runway_frame,
    geodetic_to_enu,
    wrap_angle_deg,
)
from openflightnav.types import (
    AirspaceVolume,
    CanonicalAirport,
    CanonicalAirspaceVol,
    CanonicalProcedureLeg,
    CanonicalRunwayEnd,
    CurrencyAssessment,
    DataQuality,
    MagneticField,
    Navaid,
    Obstacle,
    ProcedureLeg,
    RunwayEnd,
    TerrainSample,
)

try:
    import numpy as np  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    np = None  # type: ignore[assignment]


@dataclass(frozen=True)
class RunwayContextToken:
    """Candidate runway end projected into both F_ego and F_rwy frames with causal wind."""

    runway_end: RunwayEnd
    x_ego_m: float
    y_ego_m: float
    z_ego_m: float
    rel_hdg_deg: float
    ego_x_rwy_m: float
    ego_y_rwy_m: float
    ego_z_rwy_m: float
    ego_hdg_rwy_deg: float
    headwind_kt: float | None
    crosswind_kt: float | None  # chirality-signed
    tpa_agl_ft: int | None
    is_towered: bool


@dataclass(frozen=True)
class TrackContext:
    """Dynamic aviation context surrounding an observed aircraft state."""

    timestamp_utc: datetime
    currency: CurrencyAssessment
    lat_deg: float
    lon_deg: float
    alt_ft_msl: float
    track_deg: float
    groundspeed_kt: float
    magnetic: MagneticField
    terrain: TerrainSample
    airports: list[CanonicalAirport]
    runway_tokens: list[RunwayContextToken]
    containing_airspace: list[AirspaceVolume]
    nearby_airspace: list[AirspaceVolume]
    nearby_procedure_legs: list[ProcedureLeg]
    nearby_navaids: list[Navaid]
    nearby_obstacles: list[Obstacle]
    warnings: list[str] = field(default_factory=list)


class SightLineAdapter:
    """SightLine `nav_schema_v1` adapter & canonical ML context graph builder."""

    def __init__(self, source: NavDatabase | AiracCatalog) -> None:
        self._source = source

    def _resolve_db(
        self, timestamp_utc: datetime, allow_stale_fallback: bool
    ) -> tuple[NavDatabase, CurrencyAssessment]:
        if isinstance(self._source, AiracCatalog):
            return self._source.for_timestamp(
                timestamp_utc, allow_stale_fallback=allow_stale_fallback
            )
        return self._source, self._source.currency(timestamp_utc)

    # ------------------------------------------------------------------
    # SightLine `nav_schema_v1` Canonical Accessors
    # ------------------------------------------------------------------

    @staticmethod
    def canonical_airport(db: NavDatabase, ident: str) -> CanonicalAirport | None:
        a = db.get_airport(ident)
        if not a:
            return None
        prov = {p.source_id: p for p in db.provenance()}.get(a.source_id)
        sha = prov.sha256 if prov else ""
        tpa_piston = a.tpa_agl_ft if a.tpa_agl_ft is not None else 1000
        return CanonicalAirport(
            airac_id=db.airac_cycle,
            icao_id=a.ident,
            lat_deg=a.lat_deg,
            lon_deg=a.lon_deg,
            elev_ft_msl=a.elev_ft_msl,
            tpa_piston_ft_agl=tpa_piston,
            tpa_turbine_ft_agl=tpa_piston + 500,
            tpa_heli_ft_agl=max(500, tpa_piston - 500),
            is_towered=a.is_towered,
            tower_hours_utc="",
            ctaf_mhz=a.ctaf_mhz,
            mag_var_deg=a.mag_var_deg,
            source_provider=a.source_id,
            airac_eff_start_utc=db.effective_start_utc,
            airac_eff_end_utc=db.effective_end_utc,
            sha256_digest=sha,
            quality=a.quality if a.tpa_agl_ft is not None else DataQuality.DERIVED,
        )

    @staticmethod
    def canonical_runway_ends(db: NavDatabase, ident: str) -> list[CanonicalRunwayEnd]:
        out: list[CanonicalRunwayEnd] = []
        for e in db.get_runway_ends(ident):
            if e.thr_lat_deg is None or e.thr_lon_deg is None or e.true_hdg_deg is None:
                continue
            inter = tuple(x for x in e.intersects_rwy_ids.split(",") if x)
            out.append(
                CanonicalRunwayEnd(
                    airac_id=db.airac_cycle,
                    icao_id=e.icao_id,
                    rwy_end_id=e.rwy_end_id,
                    thr_lat_deg=e.thr_lat_deg,
                    thr_lon_deg=e.thr_lon_deg,
                    disp_thr_ft=e.disp_thr_ft or 0,
                    thr_elev_ft_msl=e.thr_elev_ft_msl,
                    true_hdg_deg=e.true_hdg_deg,
                    len_ft=e.len_ft or 0,
                    width_ft=e.width_ft or 0,
                    pattern_chirality=e.pattern_chirality,
                    vgpa_deg=e.vgpa_deg,
                    parallel_group_id=e.parallel_group_id,
                    intersects_rwy_ids=inter,
                    source_provider=e.source_id,
                    airac_eff_start_utc=db.effective_start_utc,
                    airac_eff_end_utc=db.effective_end_utc,
                    quality=e.quality,
                )
            )
        return out

    @staticmethod
    def canonical_procedure_legs(
        db: NavDatabase, airport_id: str, proc_type: str | None = None
    ) -> list[CanonicalProcedureLeg]:
        return [
            CanonicalProcedureLeg(
                airac_id=db.airac_cycle,
                icao_id=leg.airport_id,
                proc_type=leg.proc_type,
                proc_id=leg.proc_id,
                seq_no=leg.seq_no,
                rwy_end_id=leg.transition_id,
                path_term=leg.path_term,
                fix_id=leg.fix_ident,
                fix_lat_deg=leg.fix_lat_deg,
                fix_lon_deg=leg.fix_lon_deg,
                alt_desc=leg.alt_desc,
                alt1_ft_msl=leg.alt1_ft,
                alt2_ft_msl=leg.alt2_ft,
                speed_kt=leg.speed_kt,
                is_missed_approach=leg.is_missed_approach,
                source_provider=leg.source_id,
                airac_eff_start_utc=db.effective_start_utc,
                airac_eff_end_utc=db.effective_end_utc,
            )
            for leg in db.get_procedures(airport_id, proc_type=proc_type)
        ]

    @staticmethod
    def canonical_airspace_vols(
        db: NavDatabase, lat_deg: float, lon_deg: float, radius_nm: float = 15.0
    ) -> list[CanonicalAirspaceVol]:
        return [
            CanonicalAirspaceVol(
                airac_id=db.airac_cycle,
                vol_id=v.vol_id,
                airspace_class=v.airspace_class,
                polygon_geojson=v.polygon_geojson,
                floor_ft=v.lower_ft,
                floor_ref=v.lower_ref,
                ceil_ft=v.upper_ft,
                ceil_ref=v.upper_ref,
                source_provider=v.source_id,
                airac_eff_start_utc=db.effective_start_utc,
                airac_eff_end_utc=db.effective_end_utc,
                metadata={"name": v.name, "kind": v.airspace_kind},
            )
            for v in db.nearby_airspace(lat_deg, lon_deg, radius_nm)
        ]

    # ------------------------------------------------------------------
    # Dynamic Trajectory Context Query (Historically Aligned)
    # ------------------------------------------------------------------

    def query_track_context(
        self,
        lat_deg: float,
        lon_deg: float,
        alt_ft_msl: float,
        track_deg: float,
        groundspeed_kt: float,
        timestamp_utc: datetime,
        *,
        radius_nm: float = 10.0,
        max_runways: int = 8,
        wind_dir_deg: float | None = None,
        wind_speed_kt: float | None = None,
        allow_stale_fallback: bool = False,
    ) -> TrackContext:
        """Retrieve complete, historically aligned aviation context around an aircraft state."""
        ts = (
            timestamp_utc.replace(tzinfo=timezone.utc)
            if timestamp_utc.tzinfo is None
            else timestamp_utc.astimezone(timezone.utc)
        )
        db, currency = self._resolve_db(ts, allow_stale_fallback=allow_stale_fallback)
        warnings: list[str] = []
        if currency.warning:
            warnings.append(currency.warning)

        ego_alt_m = alt_ft_msl * METERS_PER_FT
        mag = db.magnetic_field(lat_deg, lon_deg, alt_km=max(0.0, ego_alt_m / 1000.0), when=ts)
        terrain = db.terrain_elevation(lat_deg, lon_deg)
        if terrain.quality == DataQuality.MISSING:
            warnings.append(f"Terrain unavailable ({terrain.source}); AGL falls back to airport elevation.")

        raw_apts = db.nearby_airports(lat_deg, lon_deg, radius_nm, limit=12, public_only=False)
        apt_by_site = {a.site_no: a for a in raw_apts}
        canonical_apts = [
            c for a in raw_apts if (c := self.canonical_airport(db, a.ident)) is not None
        ]

        # Candidate runway ends transformed into both F_ego and F_rwy
        rwy_tokens: list[RunwayContextToken] = []
        for re_obj in db.nearby_runway_ends(lat_deg, lon_deg, radius_nm, limit=max_runways * 3):
            if re_obj.thr_lat_deg is None or re_obj.thr_lon_deg is None or re_obj.true_hdg_deg is None:
                continue
            apt = apt_by_site.get(re_obj.site_no)
            thr_alt_m = (re_obj.thr_elev_ft_msl or (apt.elev_ft_msl if apt else 0.0) or 0.0) * METERS_PER_FT

            # Runway threshold in ego-velocity frame F_ego
            e_r, n_r, u_r = geodetic_to_enu(
                re_obj.thr_lat_deg, re_obj.thr_lon_deg, thr_alt_m,
                lat_deg, lon_deg, ego_alt_m,
            )
            x_e, y_e, z_e = enu_to_ego_frame(e_r, n_r, u_r, track_deg)
            rel_hdg = wrap_angle_deg(re_obj.true_hdg_deg - track_deg)

            # Ego position in canonical chirality-normalized runway frame F_rwy
            e_ego, n_ego, u_ego = geodetic_to_enu(
                lat_deg, lon_deg, ego_alt_m,
                re_obj.thr_lat_deg, re_obj.thr_lon_deg, thr_alt_m,
            )
            x_rwy, y_rwy, z_rwy = enu_to_runway_frame(
                e_ego, n_ego, u_ego, re_obj.true_hdg_deg, chirality=re_obj.pattern_chirality
            )
            ego_hdg_rwy = re_obj.pattern_chirality * wrap_angle_deg(track_deg - re_obj.true_hdg_deg)

            hw: float | None = None
            xw: float | None = None
            if wind_dir_deg is not None and wind_speed_kt is not None:
                dw = math.radians(wind_dir_deg - re_obj.true_hdg_deg)
                hw = round(wind_speed_kt * math.cos(dw), 2)
                xw = round(re_obj.pattern_chirality * wind_speed_kt * math.sin(dw), 2)

            rwy_tokens.append(
                RunwayContextToken(
                    runway_end=re_obj,
                    x_ego_m=round(x_e, 2),
                    y_ego_m=round(y_e, 2),
                    z_ego_m=round(z_e, 2),
                    rel_hdg_deg=round(rel_hdg, 2),
                    ego_x_rwy_m=round(x_rwy, 2),
                    ego_y_rwy_m=round(y_rwy, 2),
                    ego_z_rwy_m=round(z_rwy, 2),
                    ego_hdg_rwy_deg=round(ego_hdg_rwy, 2),
                    headwind_kt=hw,
                    crosswind_kt=xw,
                    tpa_agl_ft=apt.tpa_agl_ft if apt else None,
                    is_towered=apt.is_towered if apt else False,
                )
            )
            if len(rwy_tokens) >= max_runways:
                break

        containing_asp = db.airspace_at_point(lat_deg, lon_deg, alt_ft_msl=alt_ft_msl)
        nearby_asp = db.nearby_airspace(lat_deg, lon_deg, radius_nm, limit=24)

        # Nearby procedure legs for the closest 3 airports
        proc_legs: list[ProcedureLeg] = []
        for a in raw_apts[:3]:
            proc_legs.extend(db.get_procedures(a.ident, proc_type="IAP")[:20])

        navs = db.nearby_navaids(lat_deg, lon_deg, max(radius_nm, 25.0), limit=12)
        obs = db.nearby_obstacles(lat_deg, lon_deg, min(radius_nm, 5.0), min_agl_ft=100, limit=16)

        return TrackContext(
            timestamp_utc=ts,
            currency=currency,
            lat_deg=lat_deg,
            lon_deg=lon_deg,
            alt_ft_msl=alt_ft_msl,
            track_deg=track_deg,
            groundspeed_kt=groundspeed_kt,
            magnetic=mag,
            terrain=terrain,
            airports=canonical_apts,
            runway_tokens=rwy_tokens,
            containing_airspace=containing_asp,
            nearby_airspace=nearby_asp,
            nearby_procedure_legs=proc_legs,
            nearby_navaids=navs,
            nearby_obstacles=obs,
            warnings=warnings,
        )

    # ------------------------------------------------------------------
    # Compact ML Vector & Graph Encoder Representation (Rotation/Translation Invariant!)
    # ------------------------------------------------------------------

    @staticmethod
    def build_context_graph(
        ctx: TrackContext,
        *,
        max_runways: int = 8,
        max_airspace: int = 8,
        max_proc_fixes: int = 12,
        max_obstacles: int = 8,
    ) -> dict[str, Any]:
        """Build fixed-shape, translation- and rotation-invariant float32 ML context tensors.

        Zero absolute latitude/longitude coordinates appear in node feature vectors,
        preventing airport memorization (`EXP-P4-03`) while preserving full relational
        runway, chirality, wind, airspace shelf, procedure fix, and obstacle geometry.

        Feature layouts:
          - `runway_nodes`   [max_runways, 14]:
            (x_ego_nm, y_ego_nm, z_ego_kft, cos_rel_hdg, sin_rel_hdg,
             len_kft, chirality, tpa_kft, is_towered, has_parallel,
             has_wind, headwind_kt/50, crosswind_kt/50, ego_dist_rwy_nm)
          - `airspace_nodes` [max_airspace, 8]:
            (class_id_norm, is_containing, is_sua, has_floor, floor_rel_kft,
             has_ceil, ceil_rel_kft, bbox_center_dist_nm)
          - `proc_fix_nodes` [max_proc_fixes, 7]:
            (x_ego_nm, y_ego_nm, has_alt, alt_rel_kft, is_missed, is_iap, has_speed)
          - `obstacle_nodes` [max_obstacles, 5]:
            (x_ego_nm, y_ego_nm, agl_kft, amsl_rel_kft, is_lit)
          - `ego_global`     [6]:
            (gs_kt/200, alt_agl_est_kft, has_terrain, mag_decl_deg/45,
             is_currency_current, n_containing_airspace/5)
        """
        rwy_feats = [[0.0] * 14 for _ in range(max_runways)]
        rwy_mask = [0.0] * max_runways
        rwy_edges: list[tuple[int, int, int]] = []  # (src_rwy_idx, dst_rwy_idx, rel_type: 1=parallel, 2=intersect)

        for i, tok in enumerate(ctx.runway_tokens[:max_runways]):
            re_obj = tok.runway_end
            rad = math.radians(tok.rel_hdg_deg)
            has_w = 1.0 if (tok.headwind_kt is not None and tok.crosswind_kt is not None) else 0.0
            rwy_feats[i] = [
                tok.x_ego_m / METERS_PER_NM,
                tok.y_ego_m / METERS_PER_NM,
                (tok.z_ego_m / METERS_PER_FT) / 1000.0,
                math.cos(rad),
                math.sin(rad),
                (re_obj.len_ft or 0) / 1000.0,
                float(re_obj.pattern_chirality),
                (tok.tpa_agl_ft or 1000) / 1000.0,
                1.0 if tok.is_towered else 0.0,
                1.0 if re_obj.parallel_group_id else 0.0,
                has_w,
                (tok.headwind_kt or 0.0) / 50.0,
                (tok.crosswind_kt or 0.0) / 50.0,
                math.hypot(tok.ego_x_rwy_m, tok.ego_y_rwy_m) / METERS_PER_NM,
            ]
            rwy_mask[i] = 1.0

        # Build runway-to-runway relational edges (parallel & intersecting)
        n_r = min(len(ctx.runway_tokens), max_runways)
        for i in range(n_r):
            ri = ctx.runway_tokens[i].runway_end
            inter_i = set(x for x in ri.intersects_rwy_ids.split(",") if x)
            for j in range(i + 1, n_r):
                rj = ctx.runway_tokens[j].runway_end
                if ri.site_no != rj.site_no:
                    continue
                if ri.parallel_group_id and ri.parallel_group_id == rj.parallel_group_id:
                    rwy_edges.append((i, j, 1))
                    rwy_edges.append((j, i, 1))
                elif rj.rwy_id in inter_i:
                    rwy_edges.append((i, j, 2))
                    rwy_edges.append((j, i, 2))

        # Airspace nodes (prioritize containing airspace first)
        cls_map = {"B": 1.0, "C": 2.0, "D": 3.0, "E": 4.0, "TRSA": 5.0, "SFRA": 6.0, "P": 7.0, "R": 8.0, "MOA": 9.0}
        containing_ids = {v.vol_id for v in ctx.containing_airspace}
        ordered_asp = list(ctx.containing_airspace) + [
            v for v in ctx.nearby_airspace if v.vol_id not in containing_ids
        ]
        asp_feats = [[0.0] * 8 for _ in range(max_airspace)]
        asp_mask = [0.0] * max_airspace
        for i, v in enumerate(ordered_asp[:max_airspace]):
            c_lat = 0.5 * (v.min_lat + v.max_lat)
            c_lon = 0.5 * (v.min_lon + v.max_lon)
            e_a, n_a, _ = geodetic_to_enu(c_lat, c_lon, 0.0, ctx.lat_deg, ctx.lon_deg, 0.0)
            dist_nm = math.hypot(e_a, n_a) / METERS_PER_NM
            asp_feats[i] = [
                cls_map.get(v.airspace_class[:4], 0.0) / 10.0,
                1.0 if v.vol_id in containing_ids else 0.0,
                1.0 if v.airspace_kind == "SUA" else 0.0,
                1.0 if v.lower_ft is not None else 0.0,
                ((v.lower_ft - ctx.alt_ft_msl) / 1000.0) if v.lower_ft is not None else 0.0,
                1.0 if v.upper_ft is not None else 0.0,
                ((v.upper_ft - ctx.alt_ft_msl) / 1000.0) if v.upper_ft is not None else 0.0,
                dist_nm,
            ]
            asp_mask[i] = 1.0

        # Procedure fix nodes
        proc_feats = [[0.0] * 7 for _ in range(max_proc_fixes)]
        proc_mask = [0.0] * max_proc_fixes
        seen_fixes: set[tuple[str, str]] = set()
        idx_p = 0
        for leg in ctx.nearby_procedure_legs:
            if idx_p >= max_proc_fixes:
                break
            if leg.fix_lat_deg is None or leg.fix_lon_deg is None:
                continue
            fkey = (leg.airport_id, leg.fix_ident)
            if fkey in seen_fixes:
                continue
            seen_fixes.add(fkey)
            ef, nf, _ = geodetic_to_enu(
                leg.fix_lat_deg, leg.fix_lon_deg, 0.0, ctx.lat_deg, ctx.lon_deg, 0.0
            )
            xf, yf, _ = enu_to_ego_frame(ef, nf, 0.0, ctx.track_deg)
            proc_feats[idx_p] = [
                xf / METERS_PER_NM,
                yf / METERS_PER_NM,
                1.0 if leg.alt1_ft is not None else 0.0,
                ((leg.alt1_ft - ctx.alt_ft_msl) / 1000.0) if leg.alt1_ft is not None else 0.0,
                1.0 if leg.is_missed_approach else 0.0,
                1.0 if leg.proc_type == "IAP" else 0.0,
                1.0 if leg.speed_kt is not None else 0.0,
            ]
            proc_mask[idx_p] = 1.0
            idx_p += 1

        # Obstacle nodes
        obs_feats = [[0.0] * 5 for _ in range(max_obstacles)]
        obs_mask = [0.0] * max_obstacles
        for i, o in enumerate(ctx.nearby_obstacles[:max_obstacles]):
            eo, no, _ = geodetic_to_enu(o.lat_deg, o.lon_deg, 0.0, ctx.lat_deg, ctx.lon_deg, 0.0)
            xo, yo, _ = enu_to_ego_frame(eo, no, 0.0, ctx.track_deg)
            obs_feats[i] = [
                xo / METERS_PER_NM,
                yo / METERS_PER_NM,
                (o.agl_ft or 0) / 1000.0,
                ((o.amsl_ft - ctx.alt_ft_msl) / 1000.0) if o.amsl_ft is not None else 0.0,
                1.0 if o.lighting and o.lighting != "N" else 0.0,
            ]
            obs_mask[i] = 1.0

        ref_ground_ft = (
            ctx.terrain.elev_ft_msl
            if ctx.terrain.elev_ft_msl is not None
            else (ctx.airports[0].elev_ft_msl if ctx.airports and ctx.airports[0].elev_ft_msl is not None else 0.0)
        )
        ego_global = [
            ctx.groundspeed_kt / 200.0,
            (ctx.alt_ft_msl - ref_ground_ft) / 1000.0,
            1.0 if ctx.terrain.quality == DataQuality.EXACT else 0.0,
            ctx.magnetic.declination_deg / 45.0,
            1.0 if ctx.currency.status.value == "CURRENT" else 0.0,
            len(ctx.containing_airspace) / 5.0,
        ]

        def to_arr(data: Any) -> Any:
            return np.asarray(data, dtype=np.float32) if np is not None else data

        return {
            "schema": "openflightnav.sightline.context_graph.v1",
            "airac_cycle": ctx.currency.airac_cycle,
            "currency_status": ctx.currency.status.value,
            "ego_global": to_arr(ego_global),
            "runway_nodes": to_arr(rwy_feats),
            "runway_mask": to_arr(rwy_mask),
            "runway_edges": rwy_edges,
            "airspace_nodes": to_arr(asp_feats),
            "airspace_mask": to_arr(asp_mask),
            "proc_fix_nodes": to_arr(proc_feats),
            "proc_fix_mask": to_arr(proc_mask),
            "obstacle_nodes": to_arr(obs_feats),
            "obstacle_mask": to_arr(obs_mask),
        }
