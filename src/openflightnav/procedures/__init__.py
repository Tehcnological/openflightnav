"""Independent open-source instrument procedure geometry engine (Apache-2.0).

Reconstructs WGS84 ellipsoidal geometry for all 23 ARINC 424-18 path terminators
using pure Python stdlib (Karney 2013 geodesics, zero GIS/proprietary dependencies).

Epistemic contract:
  - `RESOLVED` and `RESOLVED_NOMINAL` legs emit WGS84 GeoJSON in `geometry_geojson`.
  - `CONDITIONAL`, `AMBIGUOUS`, `UNSUPPORTED`, and `MISSING_REQUIRED_DATA` legs
    NEVER fabricate finite trajectories (`geometry_geojson = None`); they preserve
    full structured parameters in `parameters_json`.
  - UI visualizers (SkyCake, WebGlass) that need approximate rendering for conditional
    legs must explicitly opt into `approximate_conditional_leg_display()`, which
    returns a structurally distinct `DisplayApproximation(is_approximation=True)`.
"""

from openflightnav.procedures.builder import build_procedure_geometries
from openflightnav.procedures.export import (
    export_procedure_geojson,
    export_skycake_procedures,
    export_webglass_procedures,
)
from openflightnav.procedures.magvar import resolve_course_true
from openflightnav.procedures.solvers import (
    ALL_ARINC_PATH_TERMINATORS,
    SolvedLeg,
    solve_transition_legs,
)
from openflightnav.procedures.visualizer import (
    DisplayProfile,
    approximate_conditional_leg_display,
)

__all__ = [
    "ALL_ARINC_PATH_TERMINATORS",
    "DisplayProfile",
    "SolvedLeg",
    "approximate_conditional_leg_display",
    "build_procedure_geometries",
    "export_procedure_geojson",
    "export_skycake_procedures",
    "export_webglass_procedures",
    "resolve_course_true",
    "solve_transition_legs",
]
