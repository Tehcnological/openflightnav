"""OpenFlightNav — Free, vendor-neutral open aeronautical data SDK.

OpenFlightNav processes publicly available aeronautical data. It is not
FAA-certified or approved as a primary IFR navigation database. Users and
integrating applications are responsible for determining its suitability
for their intended use.
"""

from openflightnav.airac import (
    AiracCycle,
    assess_currency,
    cycle_for_date,
    cycle_from_id,
    cycles_in_year,
    next_cycle,
    prev_cycle,
)
from openflightnav.catalog import AiracCatalog
from openflightnav.compiler.pipeline import BuildReport, compile_airac
from openflightnav.database import NavDatabase
from openflightnav.magnetic import IGRFModel
from openflightnav.procedures import (
    DisplayProfile,
    approximate_conditional_leg_display,
    export_procedure_geojson,
    export_skycake_procedures,
    export_webglass_procedures,
)
from openflightnav.schema import SCHEMA_VERSION, SUPPORTED_SCHEMA_MAJORS
from openflightnav.sightline import SightLineAdapter, TrackContext
from openflightnav.terrain import SrtmHgtTerrainProvider
from openflightnav.types import (
    Airport,
    AirspaceVolume,
    AirwayLeg,
    CanonicalAirport,
    CanonicalAirspaceVol,
    CanonicalProcedureLeg,
    CanonicalRunwayEnd,
    CurrencyAssessment,
    CurrencyStatus,
    DataAnomaly,
    DataQuality,
    DisplayApproximation,
    FasBlock,
    Frequency,
    GbasPath,
    GeometryStatus,
    LicenseClass,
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
from openflightnav.validation import ValidationResult, validate_database

__version__ = "0.3.0"

__all__ = [
    "__version__",
    "SCHEMA_VERSION",
    "SUPPORTED_SCHEMA_MAJORS",
    "AiracCatalog",
    "AiracCycle",
    "Airport",
    "AirspaceVolume",
    "AirwayLeg",
    "BuildReport",
    "CanonicalAirport",
    "CanonicalAirspaceVol",
    "CanonicalProcedureLeg",
    "CanonicalRunwayEnd",
    "CurrencyAssessment",
    "CurrencyStatus",
    "DataAnomaly",
    "DataQuality",
    "DisplayApproximation",
    "DisplayProfile",
    "FasBlock",
    "Frequency",
    "GbasPath",
    "GeometryStatus",
    "IGRFModel",
    "LicenseClass",
    "Localizer",
    "MagneticField",
    "MagVarSource",
    "NavDatabase",
    "Navaid",
    "Obstacle",
    "ProcedureLeg",
    "ProcedureLegGeometry",
    "Runway",
    "RunwayEnd",
    "SightLineAdapter",
    "SourceProvenance",
    "SrtmHgtTerrainProvider",
    "TerrainSample",
    "TrackContext",
    "ValidationResult",
    "Waypoint",
    "approximate_conditional_leg_display",
    "assess_currency",
    "compile_airac",
    "cycle_for_date",
    "cycle_from_id",
    "cycles_in_year",
    "export_procedure_geojson",
    "export_skycake_procedures",
    "export_webglass_procedures",
    "next_cycle",
    "prev_cycle",
    "validate_database",
]
