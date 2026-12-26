"""OpenFlightNav SQLite + R-Tree Schema v1 DDL.

Designed for deterministic, single-file, offline spatial queries across Python,
SQLite CLI, Rust, Go, and browser WASM (`wa-sqlite`) consumers.
"""

from __future__ import annotations

import sqlite3

SCHEMA_VERSION = "1.0.0"

DDL_TABLES = """
PRAGMA foreign_keys = OFF;

CREATE TABLE build_metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE source_provenance (
    source_id TEXT PRIMARY KEY,
    authority TEXT NOT NULL,
    dataset_name TEXT NOT NULL,
    airac_cycle TEXT NOT NULL,
    effective_start_utc TEXT NOT NULL,
    effective_end_utc TEXT NOT NULL,
    license_class TEXT NOT NULL,
    license_notes TEXT NOT NULL,
    file_name TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    record_count INTEGER NOT NULL,
    source_url TEXT NOT NULL DEFAULT ''
);

CREATE TABLE data_anomalies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    severity TEXT NOT NULL,
    category TEXT NOT NULL,
    entity_key TEXT NOT NULL,
    source_a TEXT NOT NULL,
    source_b TEXT NOT NULL,
    description TEXT NOT NULL,
    metric_value REAL
);

CREATE TABLE airports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_no TEXT NOT NULL,
    arpt_id TEXT NOT NULL,
    icao_id TEXT NOT NULL,
    ident TEXT NOT NULL,
    site_type TEXT NOT NULL,
    name TEXT NOT NULL,
    city TEXT NOT NULL,
    state_code TEXT NOT NULL,
    country_code TEXT NOT NULL,
    ownership TEXT NOT NULL,
    facility_use TEXT NOT NULL,
    lat_deg REAL NOT NULL,
    lon_deg REAL NOT NULL,
    elev_ft_msl REAL,
    mag_var_deg REAL,
    tpa_agl_ft INTEGER,
    is_towered INTEGER NOT NULL,
    twr_type TEXT NOT NULL,
    ctaf_mhz REAL,
    unicom_mhz REAL,
    fss_name TEXT NOT NULL,
    chart_name TEXT NOT NULL,
    fuel_types TEXT NOT NULL,
    bcn_color TEXT NOT NULL,
    status TEXT NOT NULL,
    source_id TEXT NOT NULL,
    quality TEXT NOT NULL DEFAULT 'EXACT'
);

CREATE TABLE runways (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_no TEXT NOT NULL,
    arpt_id TEXT NOT NULL,
    rwy_id TEXT NOT NULL,
    length_ft INTEGER,
    width_ft INTEGER,
    surface_code TEXT NOT NULL,
    condition TEXT NOT NULL,
    treatment_code TEXT NOT NULL,
    lighting_code TEXT NOT NULL,
    source_id TEXT NOT NULL
);

CREATE TABLE runway_ends (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_no TEXT NOT NULL,
    arpt_id TEXT NOT NULL,
    icao_id TEXT NOT NULL,
    rwy_id TEXT NOT NULL,
    rwy_end_id TEXT NOT NULL,
    thr_lat_deg REAL,
    thr_lon_deg REAL,
    disp_thr_lat_deg REAL,
    disp_thr_lon_deg REAL,
    disp_thr_ft INTEGER,
    thr_elev_ft_msl REAL,
    true_hdg_deg REAL,
    len_ft INTEGER,
    width_ft INTEGER,
    pattern_chirality INTEGER NOT NULL,
    right_hand_traffic INTEGER NOT NULL,
    vgpa_deg REAL,
    ils_type TEXT NOT NULL,
    parallel_group_id TEXT NOT NULL,
    intersects_rwy_ids TEXT NOT NULL,
    surface_polygon_json TEXT NOT NULL,
    source_id TEXT NOT NULL,
    quality TEXT NOT NULL DEFAULT 'EXACT'
);

CREATE TABLE frequencies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_no TEXT NOT NULL,
    arpt_id TEXT NOT NULL,
    source_table TEXT NOT NULL,
    freq_mhz REAL,
    freq_raw TEXT NOT NULL,
    freq_use TEXT NOT NULL,
    facility_type TEXT NOT NULL,
    callsign TEXT NOT NULL,
    phone TEXT NOT NULL,
    source_id TEXT NOT NULL
);

CREATE TABLE airport_remarks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_no TEXT NOT NULL,
    arpt_id TEXT NOT NULL,
    element TEXT NOT NULL,
    remark TEXT NOT NULL,
    source_id TEXT NOT NULL
);

CREATE TABLE navaids (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    area_code TEXT NOT NULL,
    nav_kind TEXT NOT NULL,
    ident TEXT NOT NULL,
    icao_region TEXT NOT NULL,
    freq_khz_or_10khz TEXT NOT NULL,
    nav_class TEXT NOT NULL,
    lat_deg REAL NOT NULL,
    lon_deg REAL NOT NULL,
    mag_var_deg REAL,
    name TEXT NOT NULL,
    source_id TEXT NOT NULL
);

CREATE TABLE waypoints (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    area_code TEXT NOT NULL,
    wp_scope TEXT NOT NULL,
    airport_id TEXT NOT NULL,
    ident TEXT NOT NULL,
    icao_region TEXT NOT NULL,
    wp_type TEXT NOT NULL,
    lat_deg REAL NOT NULL,
    lon_deg REAL NOT NULL,
    name TEXT NOT NULL,
    source_id TEXT NOT NULL
);

CREATE TABLE airways (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    area_code TEXT NOT NULL,
    route_id TEXT NOT NULL,
    seq_no INTEGER NOT NULL,
    fix_ident TEXT NOT NULL,
    fix_region TEXT NOT NULL,
    fix_sec TEXT NOT NULL,
    route_type TEXT NOT NULL,
    min_alt TEXT NOT NULL,
    max_alt TEXT NOT NULL,
    source_id TEXT NOT NULL
);

CREATE TABLE procedure_legs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    area_code TEXT NOT NULL,
    airport_id TEXT NOT NULL,
    proc_type TEXT NOT NULL,
    proc_id TEXT NOT NULL,
    route_type TEXT NOT NULL,
    transition_id TEXT NOT NULL,
    seq_no INTEGER NOT NULL,
    fix_ident TEXT NOT NULL,
    fix_region TEXT NOT NULL,
    path_term TEXT NOT NULL,
    turn_dir TEXT NOT NULL,
    alt_desc TEXT NOT NULL,
    alt1_ft INTEGER,
    alt2_ft INTEGER,
    speed_kt INTEGER,
    is_missed_approach INTEGER NOT NULL DEFAULT 0,
    fix_lat_deg REAL,
    fix_lon_deg REAL,
    source_id TEXT NOT NULL
);

CREATE TABLE fas_blocks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    area_code TEXT NOT NULL,
    airport_id TEXT NOT NULL,
    approach_id TEXT NOT NULL,
    runway_id TEXT NOT NULL,
    waas_channel INTEGER,
    operation_type INTEGER,
    ltp_lat_deg REAL,
    ltp_lon_deg REAL,
    ltp_ellipsoidal_height_m REAL,
    glidepath_angle_deg REAL,
    tch_ft REAL,
    fas_crc32 TEXT NOT NULL,
    source_id TEXT NOT NULL
);

CREATE TABLE airspace_volumes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vol_id TEXT NOT NULL,
    airspace_class TEXT NOT NULL,
    airspace_kind TEXT NOT NULL,
    name TEXT NOT NULL,
    icao_region TEXT NOT NULL,
    lower_ft REAL,
    lower_ref TEXT NOT NULL,
    upper_ft REAL,
    upper_ref TEXT NOT NULL,
    min_lat REAL NOT NULL,
    max_lat REAL NOT NULL,
    min_lon REAL NOT NULL,
    max_lon REAL NOT NULL,
    polygon_geojson TEXT NOT NULL,
    source_id TEXT NOT NULL,
    quality TEXT NOT NULL DEFAULT 'EXACT'
);

CREATE TABLE obstacles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    oas_num TEXT NOT NULL,
    verified TEXT NOT NULL,
    country TEXT NOT NULL,
    state TEXT NOT NULL,
    city TEXT NOT NULL,
    lat_deg REAL NOT NULL,
    lon_deg REAL NOT NULL,
    obs_type TEXT NOT NULL,
    quantity INTEGER NOT NULL,
    agl_ft INTEGER,
    amsl_ft INTEGER,
    lighting TEXT NOT NULL,
    horiz_acc TEXT NOT NULL,
    vert_acc TEXT NOT NULL,
    marking TEXT NOT NULL,
    asn TEXT NOT NULL,
    source_id TEXT NOT NULL
);

CREATE TABLE magnetic_model (
    n INTEGER NOT NULL,
    m INTEGER NOT NULL,
    g_2025 REAL NOT NULL,
    h_2025 REAL NOT NULL,
    dg_dt REAL NOT NULL,
    dh_dt REAL NOT NULL,
    source_id TEXT NOT NULL,
    PRIMARY KEY (n, m)
);
"""

DDL_INDEXES_AND_RTREES = """
CREATE INDEX idx_airports_ident ON airports(ident);
CREATE INDEX idx_airports_arpt ON airports(arpt_id);
CREATE INDEX idx_airports_icao ON airports(icao_id);
CREATE INDEX idx_airports_site ON airports(site_no);
CREATE INDEX idx_airports_state ON airports(state_code);
CREATE INDEX idx_runways_arpt ON runways(arpt_id);
CREATE INDEX idx_rwy_ends_arpt ON runway_ends(arpt_id);
CREATE INDEX idx_rwy_ends_icao ON runway_ends(icao_id);
CREATE INDEX idx_freqs_arpt ON frequencies(arpt_id);
CREATE INDEX idx_rmk_arpt ON airport_remarks(arpt_id);
CREATE INDEX idx_nav_ident ON navaids(ident);
CREATE INDEX idx_wp_ident ON waypoints(ident);
CREATE INDEX idx_wp_arpt ON waypoints(airport_id);
CREATE INDEX idx_awy_route ON airways(route_id, seq_no);
CREATE INDEX idx_proc_arpt ON procedure_legs(airport_id, proc_type, proc_id, seq_no);
CREATE INDEX idx_fas_arpt ON fas_blocks(airport_id);
CREATE INDEX idx_asp_class ON airspace_volumes(airspace_class);
CREATE INDEX idx_asp_kind ON airspace_volumes(airspace_kind);
CREATE INDEX idx_obs_oas ON obstacles(oas_num);
CREATE INDEX idx_obs_agl ON obstacles(agl_ft);
CREATE INDEX idx_anom_cat ON data_anomalies(category);

CREATE VIRTUAL TABLE rtree_airports USING rtree(id, min_lat, max_lat, min_lon, max_lon);
INSERT INTO rtree_airports (id, min_lat, max_lat, min_lon, max_lon)
    SELECT id, lat_deg, lat_deg, lon_deg, lon_deg FROM airports;

CREATE VIRTUAL TABLE rtree_runway_ends USING rtree(id, min_lat, max_lat, min_lon, max_lon);
INSERT INTO rtree_runway_ends (id, min_lat, max_lat, min_lon, max_lon)
    SELECT id, thr_lat_deg, thr_lat_deg, thr_lon_deg, thr_lon_deg
    FROM runway_ends WHERE thr_lat_deg IS NOT NULL AND thr_lon_deg IS NOT NULL;

CREATE VIRTUAL TABLE rtree_navaids USING rtree(id, min_lat, max_lat, min_lon, max_lon);
INSERT INTO rtree_navaids (id, min_lat, max_lat, min_lon, max_lon)
    SELECT id, lat_deg, lat_deg, lon_deg, lon_deg FROM navaids;

CREATE VIRTUAL TABLE rtree_waypoints USING rtree(id, min_lat, max_lat, min_lon, max_lon);
INSERT INTO rtree_waypoints (id, min_lat, max_lat, min_lon, max_lon)
    SELECT id, lat_deg, lat_deg, lon_deg, lon_deg FROM waypoints;

CREATE VIRTUAL TABLE rtree_airspace USING rtree(id, min_lat, max_lat, min_lon, max_lon);
INSERT INTO rtree_airspace (id, min_lat, max_lat, min_lon, max_lon)
    SELECT id, min_lat, max_lat, min_lon, max_lon FROM airspace_volumes;

CREATE VIRTUAL TABLE rtree_obstacles USING rtree(id, min_lat, max_lat, min_lon, max_lon);
INSERT INTO rtree_obstacles (id, min_lat, max_lat, min_lon, max_lon)
    SELECT id, lat_deg, lat_deg, lon_deg, lon_deg FROM obstacles;
"""


def create_tables(conn: sqlite3.Connection) -> None:
    """Create all Schema v1 base tables (before bulk ingest for max speed)."""
    conn.executescript(DDL_TABLES)


def build_indexes_and_rtrees(conn: sqlite3.Connection) -> None:
    """Create all B-Tree indexes and 6 spatial R-Tree virtual tables."""
    conn.executescript(DDL_INDEXES_AND_RTREES)
