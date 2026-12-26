# Integration Guide: SightLine ML Context Adapter (`openflightnav.sightline`)

This optional adapter provides canonical `nav_schema_v1` DTOs and translation-/rotation-invariant float32 ML context graphs for trajectory-prediction pipelines (initially designed for compatibility with SightLine Phase 4 `CONTEXT_AND_MULTIMODAL_AUDIT.md`, §3–§4, and reusable by any aviation ML project).

## Installation

```bash
pip install -e ".[ml]"
```

## Capabilities

1. **Canonical `nav_schema_v1` Accessors:** `SightLineAdapter.canonical_airport()`, `canonical_runway_ends()`, `canonical_procedure_legs()`, and `canonical_airspace_vols()` return typed DTOs stamped with `airac_id`, `source_provider`, `[airac_eff_start_utc, airac_eff_end_utc)`, and `sha256_digest`.
2. **Historically Aligned Track Context:** `query_track_context()` resolves the aircraft's UTC timestamp via `AiracCatalog` and retrieves nearby airports, candidate runways with causal headwind/crosswind, containing and nearby 3D airspace, procedure legs, navaids, obstacles, terrain, and IGRF-14 declination.
3. **Anti-Memorization Canonical Frames:** Projects candidate runways into both:
   - **Runway-Relative Frame ($\mathcal{F}_{\text{rwy}}$):** Origin at runway threshold, $+x$ along true runway heading, $+y$ chirality-reflected (`+1` Left, `-1` Right) so Left and Right traffic patterns share one canonical half-plane.
   - **Ego-Velocity Frame ($\mathcal{F}_{\text{ego}}$):** Origin at ego position, $+x$ along ego ground track, $+y$ `90°` left of track. Zero absolute latitude/longitude values appear in output node tensors.

## Context Graph Tensor Schema (`openflightnav.sightline.context_graph.v1`)

| Tensor | Shape / Type | Features |
|---|---|---|
| `ego_global` | `float32[6]` | `[gs_kt/200, alt_agl_est_kft, has_terrain, mag_decl_deg/45, is_currency_current, n_containing_airspace/5]` |
| `runway_nodes` / `runway_mask` | `float32[K, 14]` / `[K]` | `[x_ego_nm, y_ego_nm, z_ego_kft, cos(Δhdg), sin(Δhdg), len_kft, chirality, tpa_kft, is_towered, has_parallel, has_wind, headwind_kt/50, crosswind_kt/50, ego_dist_rwy_nm]` |
| `runway_edges` | `list[(src, dst, rel)]` | Bidirectional relational edges (`1` = parallel runway pair, `2` = intersecting runways) |
| `airspace_nodes` / `airspace_mask` | `float32[M, 8]` / `[M]` | `[class_id_norm, is_containing, is_sua, has_floor, (floor-alt)/1000, has_ceil, (ceil-alt)/1000, bbox_center_dist_nm]` |
| `proc_fix_nodes` / `proc_fix_mask` | `float32[P, 7]` / `[P]` | `[x_ego_nm, y_ego_nm, has_alt, (alt1-alt)/1000, is_missed_approach, is_iap, has_speed]` |
| `obstacle_nodes` / `obstacle_mask` | `float32[O, 5]` / `[O]` | `[x_ego_nm, y_ego_nm, agl_kft, (amsl-alt)/1000, is_lit]` |

## Measured Latency & Runnable Example

Across 5 major U.S. hubs on FAA AIRAC `2601`, end-to-end `query_track_context() + build_context_graph()` runs in **19.7 ms median** (`p95 29.1 ms`). See [`examples/sightline_context_demo.py`](../../examples/sightline_context_demo.py).
