"""Portable GeoJSON and downstream consumer (SkyCake, WebGlass, SightLine) exporters."""

from __future__ import annotations

import json
from collections import defaultdict
from typing import Any

from openflightnav.database import NavDatabase
from openflightnav.geo import METERS_PER_FT
from openflightnav.procedures.visualizer import (
    DisplayProfile,
    approximate_conditional_leg_display,
)
from openflightnav.types import GeometryStatus, MagVarSource, ProcedureLeg, ProcedureLegGeometry


def _attach_z_to_geojson(geom: dict[str, Any], alt_m: float) -> dict[str, Any]:
    """Return a 3D GeoJSON copy attaching `[lon, lat, alt_m]` Z coordinate."""
    gtype = geom.get("type")
    coords = geom.get("coordinates")
    if gtype == "Point" and isinstance(coords, list) and len(coords) >= 2:
        return {"type": "Point", "coordinates": [coords[0], coords[1], round(alt_m, 2)]}
    if gtype == "LineString" and isinstance(coords, list):
        return {
            "type": "LineString",
            "coordinates": [[c[0], c[1], round(alt_m, 2)] for c in coords],
        }
    if gtype == "MultiLineString" and isinstance(coords, list):
        return {
            "type": "MultiLineString",
            "coordinates": [
                [[c[0], c[1], round(alt_m, 2)] for c in seg] for seg in coords
            ],
        }
    return geom


def export_procedure_geojson(
    db: NavDatabase,
    airport_id: str,
    *,
    proc_type: str | None = None,
    proc_id: str | None = None,
    include_3d_z: bool = False,
    include_conditional_metadata: bool = True,
    include_display_approximations: bool = False,
    display_profile: DisplayProfile | None = None,
) -> dict[str, Any]:
    """Export portable RFC 7946 GeoJSON FeatureCollection for an airport's procedures.

    Strict separation of authoritative vs. approximate features:
      - `layer = "procedure_leg"`: ONLY `RESOLVED` and `RESOLVED_NOMINAL` legs.
      - `layer = "procedure_leg_conditional_metadata"`: metadata-only anchor points
        (`geometry = Point | null`, `geom_status = CONDITIONAL/...`, `parameters`).
      - `layer = "procedure_display_approximation"`: emitted ONLY when caller passes
        `include_display_approximations=True`, explicitly stamped `is_approximation: True`.
    """
    legs = db.get_procedures(airport_id, proc_type=proc_type, proc_id=proc_id)
    leg_by_id: dict[int, ProcedureLeg] = {lg.id: lg for lg in legs}
    geoms = db.get_procedure_geometries(airport_id, proc_type=proc_type, proc_id=proc_id)

    apt = db.get_airport(airport_id)
    airport_mag_var_deg: float | None = apt.mag_var_deg if apt is not None else None
    if airport_mag_var_deg is None:
        for g in geoms:
            if g.mag_var_source == MagVarSource.CIFP_AIRPORT_MAGVAR and g.mag_var_used_deg is not None:
                airport_mag_var_deg = g.mag_var_used_deg
                break

    features: list[dict[str, Any]] = []
    for g in geoms:
        leg = leg_by_id.get(g.leg_id)
        params = json.loads(g.parameters_json) if g.parameters_json else {}
        assump = json.loads(g.assumptions_json) if g.assumptions_json else {}
        arinc_role = g.arinc_wp_desc_role or (leg.arinc_wp_desc_role if leg else "")
        base_props: dict[str, Any] = {
            "leg_uid": g.leg_uid,
            "airport_id": g.airport_id,
            "proc_type": g.proc_type,
            "proc_id": g.proc_id,
            "route_type": g.route_type,
            "transition_id": g.transition_id,
            "seq_no": g.seq_no,
            "path_term": g.path_term,
            "fix_ident": leg.fix_ident if leg else params.get("fix_ident", ""),
            "fix_role": g.fix_role,
            "arinc_wp_desc_role": arinc_role,
            "is_missed_approach": g.is_missed_approach,
            "is_flyover": g.is_flyover,
            "geom_status": g.geom_status.value,
            "status_reason": g.status_reason,
            "mag_var_used_deg": g.mag_var_used_deg,
            "mag_var_source": g.mag_var_source.value,
            "true_course_deg": g.true_course_deg,
            "length_m": g.length_m,
            "arc_radius_m": g.arc_radius_m,
            "arc_sweep_deg": g.arc_sweep_deg,
            "alt_desc": leg.alt_desc if leg else "",
            "alt1_ft": leg.alt1_ft if leg else None,
            "alt2_ft": leg.alt2_ft if leg else None,
            "speed_kt": leg.speed_kt if leg else None,
            "speed_desc": leg.speed_desc if leg else "",
            "vpa_deg": leg.vpa_deg if leg else None,
            "rnp_nm": leg.rnp_nm if leg else None,
            "source_id": g.source_id,
            "parameters": params,
            "assumptions": assump,
            "approximation_assumptions": None,
        }

        if g.geom_status in (GeometryStatus.RESOLVED, GeometryStatus.RESOLVED_NOMINAL) and g.geometry_geojson:
            geom_obj = json.loads(g.geometry_geojson)
            if include_3d_z and leg and leg.alt1_ft is not None:
                geom_obj = _attach_z_to_geojson(geom_obj, leg.alt1_ft * METERS_PER_FT)
            is_nominal = g.geom_status == GeometryStatus.RESOLVED_NOMINAL
            features.append({
                "type": "Feature",
                "id": g.leg_uid,
                "geometry": geom_obj,
                "properties": {
                    **base_props,
                    "layer": "procedure_leg",
                    "is_approximation": False,
                    "is_nominal": is_nominal,
                    "nominal_assumptions": assump if is_nominal else None,
                },
            })
        else:
            if include_conditional_metadata:
                anchor_pt = None
                if g.start_lat_deg is not None and g.start_lon_deg is not None:
                    anchor_pt = {"type": "Point", "coordinates": [round(g.start_lon_deg, 7), round(g.start_lat_deg, 7)]}
                elif g.end_lat_deg is not None and g.end_lon_deg is not None:
                    anchor_pt = {"type": "Point", "coordinates": [round(g.end_lon_deg, 7), round(g.end_lat_deg, 7)]}
                features.append({
                    "type": "Feature",
                    "id": g.leg_uid,
                    "geometry": anchor_pt,
                    "properties": {
                        **base_props,
                        "layer": "procedure_leg_conditional_metadata",
                        "is_approximation": False,
                    },
                })
            if include_display_approximations and g.geom_status == GeometryStatus.CONDITIONAL:
                approx = approximate_conditional_leg_display(g, profile=display_profile)
                if approx.geometry_geojson is not None:
                    features.append({
                        "type": "Feature",
                        "id": f"{g.leg_uid}:approx",
                        "geometry": approx.geometry_geojson,
                        "properties": {
                            **base_props,
                            "layer": "procedure_display_approximation",
                            "is_approximation": True,
                            "approximation_kind": approx.approximation_kind,
                            "approximation_assumptions": approx.assumptions,
                            "approximation_disclaimer": approx.disclaimer,
                        },
                    })

    return {
        "type": "FeatureCollection",
        "metadata": {
            "contract": "openflightnav.procedure_geometry.v2",
            "contract_minor": 1,
            "schema_version": db.schema_version,
            "airac_cycle": db.airac_cycle,
            "effective_start_utc": db.effective_start_utc,
            "effective_end_utc": db.effective_end_utc,
            "airport_id": airport_id.strip().upper(),
            "airport_mag_var_deg": airport_mag_var_deg,
            "include_display_approximations": include_display_approximations,
            "disclaimer": (
                "OpenFlightNav processes publicly available FAA aeronautical data. "
                "It is not FAA-certified or approved for operational IFR navigation."
            ),
        },
        "features": features,
    }


def export_webglass_procedures(
    db: NavDatabase,
    airport_id: str,
) -> dict[str, Any]:
    """Export structured procedure bundle tailored for WebGlass navigation & FMS consumption.

    Groups SIDs, STARs, and IAPs into `runways`, `common`, `transitions`, `final`, and `missed`
    preserving path terminators, fly-over flags, constraints, and resolved vs. conditional status.
    """
    legs = db.get_procedures(airport_id)
    geoms_by_leg: dict[int, ProcedureLegGeometry] = {
        g.leg_id: g for g in db.get_procedure_geometries(airport_id)
    }

    by_proc: dict[tuple[str, str], list[ProcedureLeg]] = defaultdict(list)
    for lg in legs:
        by_proc[(lg.proc_type, lg.proc_id)].append(lg)

    procedures_out: list[dict[str, Any]] = []
    for (ptype, pid), plegs in sorted(by_proc.items()):
        runways: dict[str, list[dict[str, Any]]] = defaultdict(list)
        transitions: dict[str, list[dict[str, Any]]] = defaultdict(list)
        common: list[dict[str, Any]] = []
        missed: list[dict[str, Any]] = []

        for lg in plegs:
            g = geoms_by_leg.get(lg.id)
            item = {
                "leg_uid": g.leg_uid if g else f"{db.airac_cycle}:{lg.airport_id}:{ptype}:{pid}:{lg.route_type}:{lg.transition_id}:{lg.seq_no}",
                "seq_no": lg.seq_no,
                "path_term": lg.path_term,
                "fix_ident": lg.fix_ident or None,
                "lat": lg.fix_lat_deg,
                "lon": lg.fix_lon_deg,
                "role": "MISSED" if lg.is_missed_approach else (lg.fix_role or None),
                "is_flyover": lg.is_flyover,
                "turn_dir": lg.turn_dir or None,
                "course_deg": lg.course_deg,
                "course_is_true": lg.course_is_true,
                "true_course_deg": g.true_course_deg if g else None,
                "dist_nm": lg.route_dist_nm,
                "hold_time_min": lg.hold_time_min,
                "alt_desc": lg.alt_desc or None,
                "alt1_ft": lg.alt1_ft,
                "alt2_ft": lg.alt2_ft,
                "speed_kt": lg.speed_kt,
                "speed_desc": lg.speed_desc or None,
                "vpa_deg": lg.vpa_deg,
                "rnp_nm": lg.rnp_nm,
                "geom_status": g.geom_status.value if g else None,
                "geometry": json.loads(g.geometry_geojson) if (g and g.geometry_geojson) else None,
                "parameters": json.loads(g.parameters_json) if (g and g.parameters_json) else {},
            }
            if ptype == "IAP":
                if lg.route_type == "A":
                    transitions[lg.transition_id or "VECTORS"].append(item)
                elif lg.is_missed_approach:
                    missed.append(item)
                else:
                    common.append(item)
            else:
                if lg.transition_id.startswith("RW"):
                    runways[lg.transition_id].append(item)
                elif not lg.transition_id or lg.transition_id == "ALL":
                    common.append(item)
                else:
                    transitions[lg.transition_id].append(item)

        procedures_out.append({
            "airport_id": airport_id.strip().upper(),
            "proc_type": ptype,
            "proc_id": pid,
            "runways": dict(sorted(runways.items())),
            "common": common,
            "transitions": dict(sorted(transitions.items())),
            "missed": missed,
        })

    return {
        "contract": "openflightnav.webglass_procedures.v1",
        "schema_version": db.schema_version,
        "airac_cycle": db.airac_cycle,
        "airport_id": airport_id.strip().upper(),
        "procedures": procedures_out,
    }


def export_skycake_procedures(
    db: NavDatabase,
    airport_id: str,
    *,
    include_display_approximations: bool = False,
    display_profile: DisplayProfile | None = None,
) -> dict[str, Any]:
    """Export 3D-ready procedure payload for SkyCake visualization with explicit status separation."""
    return export_procedure_geojson(
        db,
        airport_id,
        include_3d_z=True,
        include_conditional_metadata=True,
        include_display_approximations=include_display_approximations,
        display_profile=display_profile,
    )
