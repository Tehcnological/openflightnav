"""Core data models, provenance tags, and explicit quality/uncertainty enums.

OpenFlightNav processes publicly available aeronautical data. It is not
FAA-certified or approved as a primary IFR navigation database. Users and
integrating applications are responsible for determining its suitability
for their intended use.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any


class DataQuality(str, Enum):
    """Explicit representation of data completeness, certainty, and conflicts."""

    EXACT = "EXACT"
    DERIVED = "DERIVED"
    UNCERTAIN = "UNCERTAIN"
    STALE = "STALE"
    CONFLICTING = "CONFLICTING"
    MISSING = "MISSING"


class CurrencyStatus(str, Enum):
    """Temporal validity of a database snapshot relative to a query timestamp."""

    CURRENT = "CURRENT"  # query_dt inside [eff_start_utc, eff_end_utc)
    EXPIRED_STALE = "EXPIRED_STALE"  # query_dt >= eff_end_utc
    NOT_YET_EFFECTIVE = "NOT_YET_EFFECTIVE"  # query_dt < eff_start_utc
    UNKNOWN = "UNKNOWN"


class LicenseClass(str, Enum):
    """Legal/redistribution provenance tier for ingested data sources."""

    US_GOV_PUBLIC_DOMAIN = "US_GOV_PUBLIC_DOMAIN"  # 17 U.S.C. § 105
    OPEN_SCIENTIFIC_PUBLIC = "OPEN_SCIENTIFIC_PUBLIC"  # e.g. IAGA IGRF-14
    PERMISSIVE_OPEN = "PERMISSIVE_OPEN"  # CC0 / Unlicense / MIT / BSD / Apache
    SHARE_ALIKE_ODBL = "SHARE_ALIKE_ODBL"  # OpenStreetMap ODbL (strictly opt-in)
    NON_COMMERCIAL_RESTRICTED = "NON_COMMERCIAL_RESTRICTED"  # e.g. OpenAIP CC BY-NC


class GeometryStatus(str, Enum):
    """Epistemic classification of reconstructed instrument procedure leg geometry.

    Never fabricates a unique trajectory for conditional or underdetermined legs:
    only `RESOLVED` and `RESOLVED_NOMINAL` carry `geometry_geojson`.
    """

    RESOLVED = "RESOLVED"
    RESOLVED_NOMINAL = "RESOLVED_NOMINAL"
    CONDITIONAL = "CONDITIONAL"
    AMBIGUOUS = "AMBIGUOUS"
    UNSUPPORTED = "UNSUPPORTED"
    MISSING_REQUIRED_DATA = "MISSING_REQUIRED_DATA"


class MagVarSource(str, Enum):
    """Provenance of magnetic variation / station declination applied to a procedure leg."""

    PUBLISHED_TRUE = "PUBLISHED_TRUE"
    LOC_STATION_DECL = "LOC_STATION_DECL"
    NAVAID_STATION_DECL = "NAVAID_STATION_DECL"
    CIFP_AIRPORT_MAGVAR = "CIFP_AIRPORT_MAGVAR"
    NASR_AIRPORT_MAGVAR = "NASR_AIRPORT_MAGVAR"
    IGRF14_AIRAC_EPOCH = "IGRF14_AIRAC_EPOCH"
    UNAVAILABLE = "UNAVAILABLE"


@dataclass(frozen=True)
class SourceProvenance:
    """Record-level provenance and cryptographic integrity of an ingested source."""

    source_id: str
    authority: str
    dataset_name: str
    airac_cycle: str
    effective_start_utc: str
    effective_end_utc: str
    license_class: str
    license_notes: str
    file_name: str
    sha256: str
    record_count: int
    source_url: str = ""


@dataclass(frozen=True)
class DataAnomaly:
    """Explicitly recorded missing, conflicting, or out-of-range source anomaly."""

    anomaly_id: int | None
    severity: str  # INFO | WARNING | CONFLICT
    category: str
    entity_key: str
    source_a: str
    source_b: str
    description: str
    metric_value: float | None = None


@dataclass(frozen=True)
class Airport:
    """Normalized airport/heliport/seaplane facility record."""

    id: int
    site_no: str
    arpt_id: str
    icao_id: str
    ident: str
    site_type: str
    name: str
    city: str
    state_code: str
    country_code: str
    ownership: str
    facility_use: str
    lat_deg: float
    lon_deg: float
    elev_ft_msl: float | None
    mag_var_deg: float | None
    tpa_agl_ft: int | None
    is_towered: bool
    twr_type: str
    ctaf_mhz: float | None
    unicom_mhz: float | None
    fss_name: str
    chart_name: str
    fuel_types: str
    bcn_color: str
    status: str
    source_id: str
    quality: DataQuality = DataQuality.EXACT
    distance_nm: float | None = None


@dataclass(frozen=True)
class Runway:
    """Physical runway surface metadata."""

    id: int
    site_no: str
    arpt_id: str
    rwy_id: str
    length_ft: int | None
    width_ft: int | None
    surface_code: str
    condition: str
    treatment_code: str
    lighting_code: str
    source_id: str


@dataclass(frozen=True)
class RunwayEnd:
    """Individual runway end threshold geometry, heading, pattern chirality, and VGSI."""

    id: int
    site_no: str
    arpt_id: str
    icao_id: str
    rwy_id: str
    rwy_end_id: str
    thr_lat_deg: float | None
    thr_lon_deg: float | None
    disp_thr_lat_deg: float | None
    disp_thr_lon_deg: float | None
    disp_thr_ft: int | None
    thr_elev_ft_msl: float | None
    true_hdg_deg: float | None
    len_ft: int | None
    width_ft: int | None
    pattern_chirality: int  # +1 Left (default standard), -1 Right
    right_hand_traffic: bool
    vgpa_deg: float | None
    ils_type: str
    parallel_group_id: str
    intersects_rwy_ids: str
    surface_polygon_json: str
    source_id: str
    quality: DataQuality = DataQuality.EXACT
    distance_nm: float | None = None


@dataclass(frozen=True)
class Frequency:
    """Airport or ATC communication / weather frequency record."""

    id: int
    site_no: str
    arpt_id: str
    source_table: str
    freq_mhz: float | None
    freq_raw: str
    freq_use: str
    facility_type: str
    callsign: str
    phone: str
    source_id: str


@dataclass(frozen=True)
class Navaid:
    """VHF (VOR/VORTAC/DME/TACAN) or NDB navigation aid.

    Schema v2 fields (`dme_lat_deg` .. `dme_bias_nm`) are strictly additive
    defaulted fields at the end for full v1 deserialization compatibility.
    """

    id: int
    area_code: str
    nav_kind: str
    ident: str
    icao_region: str
    freq_khz_or_10khz: str
    nav_class: str
    lat_deg: float
    lon_deg: float
    mag_var_deg: float | None
    name: str
    source_id: str
    distance_nm: float | None = None
    dme_lat_deg: float | None = None
    dme_lon_deg: float | None = None
    dme_elev_ft: float | None = None
    station_decl_deg: float | None = None
    dme_bias_nm: float | None = None
    nav_scope: str = ""


@dataclass(frozen=True)
class Localizer:
    """Published FAA CIFP Localizer / Glideslope (`PI`) reference record."""

    id: int
    area_code: str
    airport_id: str
    icao_region: str
    loc_ident: str
    category: str
    freq_10khz: str
    runway_id: str
    loc_lat_deg: float
    loc_lon_deg: float
    loc_bearing_deg: float | None
    loc_bearing_is_true: bool
    gs_lat_deg: float | None
    gs_lon_deg: float | None
    loc_width_deg: float | None
    gs_angle_deg: float | None
    station_decl_deg: float | None
    gs_elev_ft: float | None
    tch_ft: float | None
    source_id: str


@dataclass(frozen=True)
class GbasPath:
    """Published FAA CIFP GBAS / GLS (`PT`) reference path record (Schema v2.1)."""

    id: int
    area_code: str
    airport_id: str
    icao_region: str
    gls_ref_path_ident: str
    category: str
    gls_channel: int | None
    runway_id: str
    approach_bearing_deg: float | None
    approach_bearing_is_true: bool
    station_lat_deg: float
    station_lon_deg: float
    station_ident: str
    glidepath_angle_deg: float | None
    mag_var_deg: float | None
    station_elev_ft: float | None
    service_volume_radius_nm: int | None
    source_id: str


@dataclass(frozen=True)
class Waypoint:
    """Enroute or terminal fix/waypoint."""

    id: int
    area_code: str
    wp_scope: str  # ENROUTE | TERMINAL
    airport_id: str
    ident: str
    icao_region: str
    wp_type: str
    lat_deg: float
    lon_deg: float
    name: str
    source_id: str
    distance_nm: float | None = None


@dataclass(frozen=True)
class AirwayLeg:
    """Published enroute airway segment (Victor, Jet, RNAV T/Q)."""

    id: int
    area_code: str
    route_id: str
    seq_no: int
    fix_ident: str
    fix_region: str
    fix_sec: str
    route_type: str
    min_alt: str
    max_alt: str
    source_id: str


@dataclass(frozen=True)
class ProcedureLeg:
    """Published ARINC 424 SID/STAR/IAP procedure leg.

    All 20 Schema v1 fields retain exact names and positions; Schema v2 ARINC 424-18
    fields are strictly additive defaulted attributes at the end so v1 caches and
    keyword deserializers (`ProcedureLeg(**v1_dict)`) remain 100% compatible.
    """

    id: int
    area_code: str
    airport_id: str
    proc_type: str  # SID | STAR | IAP
    proc_id: str
    route_type: str
    transition_id: str
    seq_no: int
    fix_ident: str
    fix_region: str
    path_term: str
    turn_dir: str
    alt_desc: str
    alt1_ft: int | None
    alt2_ft: int | None
    speed_kt: int | None
    is_missed_approach: bool
    fix_lat_deg: float | None
    fix_lon_deg: float | None
    source_id: str
    # Schema v2 additive ARINC 424-18 fields
    fix_sec: str = ""
    wp_desc: str = ""
    is_flyover: bool = False
    is_end_of_route: bool = False
    fix_role: str = ""
    turn_dir_valid: bool = False
    rnp_nm: float | None = None
    rec_navaid: str = ""
    rec_navaid_region: str = ""
    rec_navaid_sec: str = ""
    arc_radius_nm: float | None = None
    theta_deg: float | None = None
    rho_nm: float | None = None
    course_deg: float | None = None
    course_is_true: bool = False
    route_dist_nm: float | None = None
    hold_time_min: float | None = None
    alt1_ref: str = ""
    alt2_ref: str = ""
    trans_alt_ft: int | None = None
    speed_desc: str = ""
    vpa_deg: float | None = None
    center_fix: str = ""
    center_fix_region: str = ""
    center_fix_sec: str = ""
    center_fix_lat_deg: float | None = None
    center_fix_lon_deg: float | None = None
    rec_navaid_lat_deg: float | None = None
    rec_navaid_lon_deg: float | None = None
    rec_navaid_dme_lat_deg: float | None = None
    rec_navaid_dme_lon_deg: float | None = None
    route_qual1: str = ""
    route_qual2: str = ""
    los_flags: str = ""
    cifp_record_no: int | None = None
    cifp_cycle_date: str = ""
    # Schema v2.1 strictly trailing additive fields
    arinc_wp_desc_role: str = ""
    msa_center_fix: str = ""
    msa_center_fix_region: str = ""
    msa_center_fix_sec: str = ""
    rec_navaid_dme_bias_nm: float | None = None


@dataclass(frozen=True)
class ProcedureLegGeometry:
    """Reconstructed WGS84 geometry and epistemic status for one ARINC 424 procedure leg.

    Invariant:
      - `geometry_geojson` is non-None ONLY when `geom_status` is `RESOLVED` or
        `RESOLVED_NOMINAL`.
      - `CONDITIONAL`, `AMBIGUOUS`, `UNSUPPORTED`, and `MISSING_REQUIRED_DATA`
        legs ALWAYS have `geometry_geojson = None` and carry structured
        constraints/ray/target metadata in `parameters_json`.
    """

    id: int
    leg_id: int
    leg_uid: str
    airport_id: str
    proc_type: str
    proc_id: str
    route_type: str
    transition_id: str
    seq_no: int
    path_term: str
    geom_status: GeometryStatus
    status_reason: str
    is_missed_approach: bool
    is_flyover: bool
    fix_role: str
    mag_var_used_deg: float | None
    mag_var_source: MagVarSource
    true_course_deg: float | None
    start_lat_deg: float | None
    start_lon_deg: float | None
    end_lat_deg: float | None
    end_lon_deg: float | None
    arc_center_lat_deg: float | None
    arc_center_lon_deg: float | None
    arc_radius_m: float | None
    arc_sweep_deg: float | None
    length_m: float | None
    min_lat: float | None
    max_lat: float | None
    min_lon: float | None
    max_lon: float | None
    geometry_geojson: str | None
    parameters_json: str
    assumptions_json: str
    source_id: str
    arinc_wp_desc_role: str = ""


@dataclass(frozen=True)
class DisplayApproximation:
    """Explicitly non-authoritative visualization approximation for a conditional leg.

    Returned ONLY by the opt-in `openflightnav.procedures.visualizer` helper for
    UI renderers (e.g. SkyCake, WebGlass). Structurally distinct from
    `ProcedureLegGeometry` so approximation geometry can never be mistaken for
    resolved published procedure geometry.
    """

    leg_uid: str
    path_term: str
    approximation_kind: str
    geometry_geojson: dict[str, Any] | None
    assumptions: dict[str, Any]
    is_approximation: bool = True
    disclaimer: str = (
        "DISPLAY APPROXIMATION ONLY — NOT PUBLISHED OR RESOLVED PROCEDURE GEOMETRY."
    )


@dataclass(frozen=True)
class FasBlock:
    """Published FAA CIFP WAAS SBAS Final Approach Segment (FAS) block."""

    id: int
    area_code: str
    airport_id: str
    approach_id: str
    runway_id: str
    waas_channel: int | None
    operation_type: int | None
    ltp_lat_deg: float | None
    ltp_lon_deg: float | None
    ltp_ellipsoidal_height_m: float | None
    glidepath_angle_deg: float | None
    tch_ft: float | None
    fas_crc32: str
    source_id: str


@dataclass(frozen=True)
class AirspaceVolume:
    """3D Controlled (Class B/C/D/E, TRSA, SFRA) or Special-Use Airspace volume."""

    id: int
    vol_id: str
    airspace_class: str  # B, C, D, E, TRSA, SFRA, MOA, R, P, W, A, NSA
    airspace_kind: str  # CONTROLLED | SUA
    name: str
    icao_region: str
    lower_ft: float | None
    lower_ref: str  # MSL | AGL | FL | SFC | UNK
    upper_ft: float | None
    upper_ref: str  # MSL | AGL | FL | UNL | UNK
    min_lat: float
    max_lat: float
    min_lon: float
    max_lon: float
    polygon_geojson: str
    source_id: str
    quality: DataQuality = DataQuality.EXACT


@dataclass(frozen=True)
class Obstacle:
    """FAA Digital Obstacle File (DOF) obstacle record."""

    id: int
    oas_num: str
    verified: str
    country: str
    state: str
    city: str
    lat_deg: float
    lon_deg: float
    obs_type: str
    quantity: int
    agl_ft: int | None
    amsl_ft: int | None
    lighting: str
    horiz_acc: str
    vert_acc: str
    marking: str
    asn: str
    source_id: str
    distance_nm: float | None = None


@dataclass(frozen=True)
class MagneticField:
    """Geomagnetic vector computed from public IAGA IGRF-14 spherical harmonics."""

    lat_deg: float
    lon_deg: float
    alt_km: float
    decimal_year: float
    declination_deg: float  # East positive
    inclination_deg: float  # Down positive
    horizontal_nt: float
    total_nt: float
    north_nt: float
    east_nt: float
    down_nt: float
    model_version: str = "IGRF-14"
    quality: DataQuality = DataQuality.DERIVED


@dataclass(frozen=True)
class TerrainSample:
    """Terrain elevation query result with explicit availability & uncertainty."""

    lat_deg: float
    lon_deg: float
    elev_ft_msl: float | None
    source: str
    uncertainty_ft: float | None
    quality: DataQuality


@dataclass(frozen=True)
class CurrencyAssessment:
    """Explicit report of database temporal alignment for a query timestamp."""

    airac_cycle: str
    effective_start_utc: datetime | None
    effective_end_utc: datetime | None
    query_utc: datetime
    status: CurrencyStatus
    days_offset: float | None
    warning: str = ""


# ---------------------------------------------------------------------------
# SightLine Phase 4 `nav_schema_v1` Canonical Contract Models
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CanonicalAirport:
    """SightLine `nav_schema_v1` CanonicalAirport contract."""

    airac_id: str
    icao_id: str
    lat_deg: float
    lon_deg: float
    elev_ft_msl: float | None
    tpa_piston_ft_agl: int | None
    tpa_turbine_ft_agl: int | None
    tpa_heli_ft_agl: int | None
    is_towered: bool
    tower_hours_utc: str
    ctaf_mhz: float | None
    mag_var_deg: float | None
    source_provider: str
    airac_eff_start_utc: str
    airac_eff_end_utc: str
    sha256_digest: str
    quality: DataQuality = DataQuality.EXACT


@dataclass(frozen=True)
class CanonicalRunwayEnd:
    """SightLine `nav_schema_v1` CanonicalRunwayEnd contract."""

    airac_id: str
    icao_id: str
    rwy_end_id: str
    thr_lat_deg: float
    thr_lon_deg: float
    disp_thr_ft: int
    thr_elev_ft_msl: float | None
    true_hdg_deg: float
    len_ft: int
    width_ft: int
    pattern_chirality: int  # +1 Left / -1 Right
    vgpa_deg: float | None
    parallel_group_id: str
    intersects_rwy_ids: tuple[str, ...]
    source_provider: str
    airac_eff_start_utc: str
    airac_eff_end_utc: str
    quality: DataQuality = DataQuality.EXACT


@dataclass(frozen=True)
class CanonicalProcedureLeg:
    """SightLine `nav_schema_v1` CanonicalProcedureLeg contract."""

    airac_id: str
    icao_id: str
    proc_type: str
    proc_id: str
    seq_no: int
    rwy_end_id: str
    path_term: str
    fix_id: str
    fix_lat_deg: float | None
    fix_lon_deg: float | None
    alt_desc: str
    alt1_ft_msl: int | None
    alt2_ft_msl: int | None
    speed_kt: int | None
    is_missed_approach: bool
    source_provider: str
    airac_eff_start_utc: str
    airac_eff_end_utc: str


@dataclass(frozen=True)
class CanonicalAirspaceVol:
    """SightLine `nav_schema_v1` CanonicalAirspaceVol contract."""

    airac_id: str
    vol_id: str
    airspace_class: str
    polygon_geojson: str
    floor_ft: float | None
    floor_ref: str
    ceil_ft: float | None
    ceil_ref: str
    source_provider: str
    airac_eff_start_utc: str
    airac_eff_end_utc: str
    metadata: dict[str, Any] = field(default_factory=dict)
