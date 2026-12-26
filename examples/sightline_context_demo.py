"""SightLine integration demo: historical AIRAC context & ML graph tensors at KDVT."""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

from openflightnav import AiracCatalog, SightLineAdapter


def main() -> None:
    catalog_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("cache/out")
    with AiracCatalog(catalog_dir) as catalog:
        adapter = SightLineAdapter(catalog)
        # Simulated GA trainer on left downwind for KDVT RWY 25L (AIRAC 2601 window)
        ctx = adapter.query_track_context(
            lat_deg=33.6750,
            lon_deg=-112.0820,
            alt_ft_msl=2478.0,
            track_deg=88.0,
            groundspeed_kt=92.0,
            timestamp_utc=datetime(2026, 2, 1, 17, 30, tzinfo=timezone.utc),
            radius_nm=10.0,
            wind_dir_deg=255.0,
            wind_speed_kt=11.0,
        )
        graph = adapter.build_context_graph(ctx)
        print(f"Resolved AIRAC: {ctx.currency.airac_cycle} ({ctx.currency.status.value})")
        print(f"Nearby airports: {[a.icao_id for a in ctx.airports[:5]]}")
        print(f"Candidate runways ({len(ctx.runway_tokens)}):")
        for tok in ctx.runway_tokens[:4]:
            print(
                f"  {tok.runway_end.icao_id} {tok.runway_end.rwy_end_id:3s} | "
                f"chirality={tok.runway_end.pattern_chirality:+d} | "
                f"F_rwy=({tok.ego_x_rwy_m:+.0f}m, {tok.ego_y_rwy_m:+.0f}m, {tok.ego_z_rwy_m:+.0f}m) | "
                f"hw={tok.headwind_kt:+.1f}kt xw={tok.crosswind_kt:+.1f}kt"
            )
        print("ML Context Graph tensor shapes:")
        for key in ("ego_global", "runway_nodes", "airspace_nodes", "proc_fix_nodes", "obstacle_nodes"):
            arr = graph[key]
            shape = getattr(arr, "shape", f"len={len(arr)}")
            print(f"  {key:16s}: {shape}")
        print(f"  runway_edges    : {len(graph['runway_edges'])} relational edges")


if __name__ == "__main__":
    main()
