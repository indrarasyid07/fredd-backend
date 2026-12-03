from typing import Literal

ReferenceType = Literal["region", "commodity", "farmer_group", "unit"]
REFERENCE_TYPES: tuple[ReferenceType, ...] = ("region", "commodity", "farmer_group", "unit")

# Kemendagri administrative levels, from the code's number of parts (32 / 32.01 / 32.01.01 / ...).
RegionLevel = Literal["province", "regency", "district", "village"]
REGION_LEVELS: tuple[RegionLevel, ...] = ("province", "regency", "district", "village")

# Geometry rows are large (a regency can be tens of KB); keep pages small when asked for them.
MAX_GEOMETRY_LIMIT = 50

# GPS points this close (meters) to a district boundary still belong to it: boundaries are
# simplified and coastlines cut off points taken on the shore.
NEAREST_DISTRICT_METERS = 2000

# Types a workspace may add its own rows to. Regions come from Kemendagri with boundaries, so they
# stay platform-only (roadmap 2.9).
EditableType = Literal["commodity", "farmer_group", "unit"]
EDITABLE_TYPES: tuple[EditableType, ...] = ("commodity", "farmer_group", "unit")

# CSV import (POST /reference-data/import): the file travels as text in JSON.
MAX_IMPORT_BYTES = 256 * 1024
MAX_IMPORT_ROWS = 2000
MAX_ALIASES = 30
