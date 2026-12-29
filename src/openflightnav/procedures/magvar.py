"""Magnetic vs. True course resolution with explicit per-leg provenance."""

from __future__ import annotations

from datetime import datetime

from openflightnav.geo import wrap_heading_deg
from openflightnav.magnetic import IGRFModel
from openflightnav.types import MagVarSource


def resolve_course_true(
    course_deg: float | None,
    course_is_true: bool,
    *,
    rec_navaid: str = "",
    rec_navaid_region: str = "",
    rec_navaid_sec: str = "",
    airport_id: str = "",
    navaid_station_decl: dict[tuple[str, str, str], float] | None = None,
    localizers: dict[tuple[str, str], dict] | None = None,
    pa_airports: dict[str, dict] | None = None,
    nasr_airport_magvar: dict[str, float] | None = None,
    ref_lat_deg: float | None = None,
    ref_lon_deg: float | None = None,
    igrf_model: IGRFModel | None = None,
    airac_epoch_utc: datetime | None = None,
    igrf_cache: dict[str, float] | None = None,
) -> tuple[float | None, float | None, MagVarSource]:
    """Convert published ARINC 424 course to true course with strict provenance hierarchy.

    Hierarchy:
      1. Published True (`course_is_true=True`) -> `PUBLISHED_TRUE` (mag_var = 0.0).
      2. Localizer (`PI`) station declination -> `LOC_STATION_DECL`.
      3. VHF Navaid (`D `) station declination -> `NAVAID_STATION_DECL`.
      4. CIFP Airport (`PA`/`HA`) magnetic variation -> `CIFP_AIRPORT_MAGVAR`.
      5. NASR Airport magnetic variation -> `NASR_AIRPORT_MAGVAR`.
      6. Bundled IAGA IGRF-14 at AIRAC effective epoch -> `IGRF14_AIRAC_EPOCH`.

    Returns:
        `(true_course_deg, mag_var_used_deg, mag_var_source)`.
    """
    if course_deg is None:
        return None, None, MagVarSource.UNAVAILABLE

    if course_is_true:
        return wrap_heading_deg(course_deg), 0.0, MagVarSource.PUBLISHED_TRUE

    # 2. Localizer (PI) station declination
    if rec_navaid and rec_navaid_sec == "PI":
        decl: float | None = None
        if localizers and (airport_id, rec_navaid) in localizers:
            decl = localizers[(airport_id, rec_navaid)].get("station_decl_deg")
        if decl is None and navaid_station_decl:
            decl = navaid_station_decl.get(("PI", rec_navaid_region, rec_navaid))
        if decl is not None:
            return wrap_heading_deg(course_deg + decl), decl, MagVarSource.LOC_STATION_DECL

    # 3. VHF Navaid (D ) station declination
    if rec_navaid and rec_navaid_sec == "D " and navaid_station_decl:
        decl = navaid_station_decl.get(("D ", rec_navaid_region, rec_navaid))
        if decl is not None:
            return wrap_heading_deg(course_deg + decl), decl, MagVarSource.NAVAID_STATION_DECL

    # 4. CIFP Airport (PA/HA) magnetic variation
    if pa_airports and airport_id in pa_airports:
        mv = pa_airports[airport_id].get("mag_var_deg")
        if mv is not None:
            return wrap_heading_deg(course_deg + mv), mv, MagVarSource.CIFP_AIRPORT_MAGVAR

    # 5. NASR Airport magnetic variation
    if nasr_airport_magvar and airport_id in nasr_airport_magvar:
        mv = nasr_airport_magvar[airport_id]
        return wrap_heading_deg(course_deg + mv), mv, MagVarSource.NASR_AIRPORT_MAGVAR

    # 6. Bundled IAGA IGRF-14 evaluated at AIRAC effective epoch
    if igrf_model is not None and ref_lat_deg is not None and ref_lon_deg is not None:
        cache_key = airport_id or f"{ref_lat_deg:.2f},{ref_lon_deg:.2f}"
        if igrf_cache is not None and cache_key in igrf_cache:
            mv = igrf_cache[cache_key]
        else:
            when = airac_epoch_utc if airac_epoch_utc is not None else 2026.0
            mv = round(igrf_model.evaluate(ref_lat_deg, ref_lon_deg, when=when).declination_deg, 3)
            if igrf_cache is not None:
                igrf_cache[cache_key] = mv
        return wrap_heading_deg(course_deg + mv), mv, MagVarSource.IGRF14_AIRAC_EPOCH

    return None, None, MagVarSource.UNAVAILABLE
