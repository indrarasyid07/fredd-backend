"""Reference data: what answers are matched against, and where a GPS point falls.

Other modules call `locate` (reports fill region_id from a report's point), `list_items` and
`unit_aliases` (the chat engine's extra unit words). A workspace manages its own commodities,
farmer groups and units here (roadmap 2.9); platform rows are read-only.
"""

import csv
import io
import json
import uuid
from typing import Any

from fastapi.exceptions import RequestValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.pagination import InvalidCursor
from app.modules.audit import service as audit
from app.modules.reference_data import errors, repository
from app.modules.reference_data.constants import (
    MAX_ALIASES,
    MAX_GEOMETRY_LIMIT,
    MAX_IMPORT_ROWS,
    NEAREST_DISTRICT_METERS,
    REFERENCE_TYPES,
)
from app.modules.reference_data.models import ReferenceData
from app.modules.reference_data.schemas import (
    LatLng,
    ReferenceCountOut,
    ReferenceImportIn,
    ReferenceImportOut,
    ReferenceItemIn,
    ReferenceItemOut,
    ReferenceItemUpdate,
    ReferenceSummaryOut,
    RegionPathOut,
    RegionRef,
)

_LEVELS_BY_DEPTH = {1: "province", 2: "regency", 3: "district", 4: "village"}
_SEED_BATCH = 500


async def list_items(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    *,
    type_: str,
    parent_id: uuid.UUID | None = None,
    level: str | None = None,
    q: str | None = None,
    after: list[str] | None = None,
    limit: int = 20,
    with_geometry: bool = False,
) -> tuple[list[ReferenceItemOut], tuple[str, str] | None]:
    """A page of rows visible to the workspace and the cursor values of its last row when more
    follow."""
    if with_geometry and type_ != "region":
        raise errors.GeometryOnlyForRegions()
    if with_geometry and limit > MAX_GEOMETRY_LIMIT:
        raise errors.GeometryLimitTooHigh()
    if parent_id is not None and await repository.get_visible(db, workspace_id, parent_id) is None:
        raise errors.ReferenceItemNotFound()
    rows = await repository.list_items(
        db,
        workspace_id,
        type_=type_,
        parent_id=parent_id,
        level=level,
        q=q,
        after=_parse_after(after),
        limit=limit,
        with_geometry=with_geometry,
    )
    more = None
    if len(rows) > limit:
        rows = rows[:limit]
        more = (rows[-1].sort_key, str(rows[-1].id))
    return [_to_out(r, with_geometry) for r in rows], more


async def locate(db: AsyncSession, *, lat: float, lng: float) -> RegionPathOut:
    """District, regency and province of a GPS point (platform regions)."""
    found = await repository.find_region_at(
        db, lat=lat, lng=lng, level="district", nearest_meters=NEAREST_DISTRICT_METERS
    )
    if found is None:
        found = await repository.find_region_at(
            db, lat=lat, lng=lng, level="regency", nearest_meters=NEAREST_DISTRICT_METERS
        )
    path: dict[str, RegionRef | None] = {"district": None, "regency": None, "province": None}
    current = found
    while current is not None:
        if current.level in path:
            path[current.level] = RegionRef(id=current.id, code=current.code, value=current.value)
        if current.parent_id is None:
            break
        parents = await repository.get_platform_regions(db, [current.parent_id])
        current = parents[0] if parents else None
    return RegionPathOut(**path)


async def get_region(
    db: AsyncSession, workspace_id: uuid.UUID, region_id: uuid.UUID, *, field: str = "region_id"
) -> ReferenceData:
    """A region the workspace can see (platform or its own). Raises UnknownRegion on `field`."""
    item = await repository.get_visible(db, workspace_id, region_id)
    if item is None or item.type != "region":
        raise errors.UnknownRegion(field=field)
    return item


async def check_work_area(
    db: AsyncSession,
    province_id: uuid.UUID | None,
    regency_ids: list[uuid.UUID],
    *,
    field_prefix: str = "",
) -> None:
    """A work area is a platform province plus, optionally, some of its regencies. Raises
    UnknownRegion with the dotted path of the first bad id."""
    if province_id is None:
        if regency_ids:
            raise errors.UnknownRegion(field=f"{field_prefix}regency_ids.0")
        return
    ids = [province_id, *regency_ids]
    found = {r.id: r for r in await repository.get_platform_regions(db, ids)}
    province = found.get(province_id)
    if province is None or province.level != "province":
        raise errors.UnknownRegion(field=f"{field_prefix}province_id")
    for i, regency_id in enumerate(regency_ids):
        regency = found.get(regency_id)
        if regency is None or regency.level != "regency" or regency.parent_id != province_id:
            raise errors.UnknownRegion(field=f"{field_prefix}regency_ids.{i}")


# --- Seeding (scripts/seed.py reference) ----------------------------------------------------


async def seed_platform_regions(db: AsyncSession, features: list[dict[str, Any]]) -> int:
    """Insert or update Kemendagri regions from GeoJSON features (properties: code, name,
    centroid [lng, lat]), level by level so each parent exists before its children."""
    by_depth: dict[int, list[dict[str, Any]]] = {}
    for feature in features:
        depth = feature["properties"]["code"].count(".") + 1
        by_depth.setdefault(depth, []).append(feature)
    total = 0
    for depth in sorted(by_depth):
        level = _LEVELS_BY_DEPTH[depth]
        batch = by_depth[depth]
        parent_codes = sorted({_parent_code(f) for f in batch if depth > 1})
        parents = await repository.get_platform_ids_by_code(db, "region", parent_codes)
        rows = []
        for feature in batch:
            props = feature["properties"]
            parent = parents.get(_parent_code(feature)) if depth > 1 else None
            if depth > 1 and parent is None:
                raise ValueError(f"region {props['code']} has no parent in the data")
            lng, lat = props.get("centroid") or _first_point(feature["geometry"])
            rows.append(
                {
                    "code": props["code"],
                    "value": props["name"],
                    "level": level,
                    "parent_id": parent,
                    "lat": lat,
                    "lng": lng,
                    "geometry": feature["geometry"],
                }
            )
        for start in range(0, len(rows), _SEED_BATCH):
            await repository.upsert_platform_regions(db, rows[start : start + _SEED_BATCH])
        await db.flush()
        total += len(rows)
    await db.commit()
    return total


async def seed_platform_items(db: AsyncSession, type_: str, items: list[dict[str, Any]]) -> int:
    """Insert or update platform commodities or units (code, value, aliases)."""
    rows = [
        {
            "type": type_,
            "code": item["code"],
            "value": item["value"],
            "aliases": sorted({a.strip().lower() for a in item.get("aliases", []) if a.strip()}),
        }
        for item in items
    ]
    await repository.upsert_platform_items(db, rows)
    await db.commit()
    return len(rows)


def _parse_after(after: list[str] | None) -> tuple[str, uuid.UUID] | None:
    if after is None:
        return None
    try:
        return after[0], uuid.UUID(after[1])
    except ValueError:
        raise InvalidCursor() from None


def _parent_code(feature: dict[str, Any]) -> str:
    return feature["properties"]["code"].rsplit(".", 1)[0]


def _first_point(geometry: dict[str, Any]) -> tuple[float, float]:
    lng, lat = geometry["coordinates"][0][0][0]
    return lng, lat


def _to_out(row: Any, with_geometry: bool) -> ReferenceItemOut:
    centroid = LatLng(lat=row.lat, lng=row.lng) if row.lat is not None else None
    return ReferenceItemOut(
        id=row.id,
        type=row.type,
        code=row.code,
        value=row.value,
        aliases=list(row.aliases or []),
        parent_id=row.parent_id,
        level=row.level,
        centroid=centroid,
        geometry=json.loads(row.geojson) if with_geometry and row.geojson else None,
        source="platform" if row.workspace_id is None else "workspace",
    )


# --- A workspace's own rows (roadmap 2.9) ---------------------------------------------------


async def summary(db: AsyncSession, workspace_id: uuid.UUID) -> ReferenceSummaryOut:
    found = {(t, platform): n for t, platform, n in await repository.counts(db, workspace_id)}
    return ReferenceSummaryOut(
        counts=[
            ReferenceCountOut(
                type=t, platform=found.get((t, True), 0), workspace=found.get((t, False), 0)
            )
            for t in REFERENCE_TYPES
        ]
    )


def _own_out(row: ReferenceData) -> ReferenceItemOut:
    return ReferenceItemOut(
        id=row.id,
        type=row.type,  # type: ignore[arg-type]
        code=row.code,
        value=row.value,
        aliases=list(row.aliases or []),
        parent_id=row.parent_id,
        level=None,
        centroid=None,
        source="workspace",
    )


def _clash(
    rows: list[ReferenceData], value: str, code: str | None, skip: uuid.UUID | None = None
) -> str | None:
    """`value` or `code` when another visible row of the type already uses it, else None."""
    for row in rows:
        if row.id == skip:
            continue
        if row.value.lower() == value.lower():
            return "value"
        if code and row.code and row.code.lower() == code.lower():
            return "code"
    return None


async def _get_editable(
    db: AsyncSession, workspace_id: uuid.UUID, item_id: uuid.UUID
) -> ReferenceData:
    row = await repository.get_own(db, workspace_id, item_id)
    if row is None:
        if await repository.get_visible(db, workspace_id, item_id) is not None:
            raise errors.PlatformItemReadOnly()
        raise errors.ReferenceItemNotFound()
    return row


async def create_item(
    db: AsyncSession, workspace_id: uuid.UUID, actor_id: uuid.UUID, data: ReferenceItemIn
) -> ReferenceItemOut:
    rows = await repository.list_visible_of_type(db, workspace_id, data.type)
    if field := _clash(rows, data.value, data.code):
        raise errors.DuplicateReferenceItem(field)
    row = ReferenceData(
        workspace_id=workspace_id,
        type=data.type,
        code=data.code,
        value=data.value,
        aliases=data.aliases,
    )
    db.add(row)
    await db.flush()
    await audit.record(
        db,
        workspace_id=workspace_id,
        actor_user_id=actor_id,
        action="reference_data.created",
        target=f"reference_data:{row.id}",
        details={"type": data.type, "value": data.value},
    )
    await db.commit()
    return _own_out(row)


async def update_item(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    actor_id: uuid.UUID,
    item_id: uuid.UUID,
    data: ReferenceItemUpdate,
) -> ReferenceItemOut:
    row = await _get_editable(db, workspace_id, item_id)
    changes = data.model_dump(exclude_unset=True)
    if changes.get("value") is None:
        changes.pop("value", None)  # the name cannot be cleared
    if "aliases" in changes and changes["aliases"] is None:
        changes["aliases"] = []
    value = changes.get("value", row.value)
    code = changes["code"] if "code" in changes else row.code
    rows = await repository.list_visible_of_type(db, workspace_id, row.type)
    if field := _clash(rows, value, code, skip=row.id):
        raise errors.DuplicateReferenceItem(field)
    for key, new in changes.items():
        setattr(row, key, new)
    await audit.record(
        db,
        workspace_id=workspace_id,
        actor_user_id=actor_id,
        action="reference_data.updated",
        target=f"reference_data:{row.id}",
        details={"type": row.type, "value": row.value},
    )
    await db.commit()
    return _own_out(row)


async def delete_item(
    db: AsyncSession, workspace_id: uuid.UUID, actor_id: uuid.UUID, item_id: uuid.UUID
) -> None:
    """Reports and workers pointing at it keep their data; the link becomes empty (SET NULL)."""
    row = await _get_editable(db, workspace_id, item_id)
    await audit.record(
        db,
        workspace_id=workspace_id,
        actor_user_id=actor_id,
        action="reference_data.deleted",
        target=f"reference_data:{row.id}",
        details={"type": row.type, "value": row.value},
    )
    await db.delete(row)
    await db.commit()


_HEADERS = {
    "nama": "value",
    "value": "value",
    "name": "value",
    "kode": "code",
    "code": "code",
    "alias": "aliases",
    "aliases": "aliases",
}
_ROW_MESSAGES = {
    "reference_row_value_missing": "Nama wajib diisi.",
    "reference_row_value_too_long": "Nama paling panjang 200 karakter.",
    "reference_row_code_too_long": "Kode paling panjang 40 karakter.",
    "reference_row_alias_too_long": "Setiap alias paling panjang 100 karakter.",
    "reference_row_too_many_aliases": f"Paling banyak {MAX_ALIASES} alias per baris.",
    "reference_row_duplicate": "Nama atau kode ini muncul lebih dari sekali di berkas.",
    "reference_row_platform": "Sudah ada di data bawaan platform; tambahkan sebagai alias saja.",
}


def _row_error(line: int, column: str, code: str) -> dict[str, Any]:
    # `rows.<line>.<column>`: line counts from 1 at the first data row (row 2 of the file).
    return {
        "loc": ("body", "rows", line, column),
        "msg": _ROW_MESSAGES[code],
        "type": code,
        "ctx": {"app_code": code},
    }


def _read_csv(text: str) -> list[dict[str, str]]:
    sample = text.lstrip("\ufeff")
    try:
        dialect = csv.Sniffer().sniff(sample.split("\n", 1)[0], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(sample), dialect)
    try:
        header = next(reader)
    except StopIteration:
        raise errors.ImportFileInvalid("Berkas kosong.") from None
    columns = [_HEADERS.get(h.strip().lower()) for h in header]
    if "value" not in columns:
        raise errors.ImportFileInvalid("Baris pertama harus berisi judul kolom, minimal `nama`.")
    rows = []
    for cells in reader:
        if not any(c.strip() for c in cells):
            continue
        rows.append({col: cell.strip() for col, cell in zip(columns, cells, strict=False) if col})
        if len(rows) > MAX_IMPORT_ROWS:
            raise errors.ImportFileInvalid(f"Paling banyak {MAX_IMPORT_ROWS} baris per impor.")
    if not rows:
        raise errors.ImportFileInvalid("Berkas tidak berisi baris data.")
    return rows


async def import_csv(
    db: AsyncSession, workspace_id: uuid.UUID, actor_id: uuid.UUID, data: ReferenceImportIn
) -> ReferenceImportOut:
    """All rows or none: any row error returns every problem with its line, nothing is saved.

    A row whose name or code matches one of the workspace's own rows updates it (aliases are
    replaced); a new name adds a row; a name of a platform row is refused."""
    rows = _read_csv(data.csv)
    existing = await repository.list_visible_of_type(db, workspace_id, data.type)
    problems: list[dict[str, Any]] = []
    seen: set[str] = set()
    plan: list[tuple[ReferenceData | None, str, str | None, list[str]]] = []
    for line, row in enumerate(rows, start=1):
        value = row.get("value", "")
        code = row.get("code") or None
        aliases = []
        for word in (row.get("aliases") or "").replace("|", ";").split(";"):
            word = word.strip().lower()
            if word and word not in aliases:
                aliases.append(word)
        if not value:
            problems.append(_row_error(line, "nama", "reference_row_value_missing"))
            continue
        if len(value) > 200:
            problems.append(_row_error(line, "nama", "reference_row_value_too_long"))
        if code and len(code) > 40:
            problems.append(_row_error(line, "kode", "reference_row_code_too_long"))
        if any(len(a) > 100 for a in aliases):
            problems.append(_row_error(line, "alias", "reference_row_alias_too_long"))
        if len(aliases) > MAX_ALIASES:
            problems.append(_row_error(line, "alias", "reference_row_too_many_aliases"))
        keys = {f"v:{value.lower()}"} | ({f"c:{code.lower()}"} if code else set())
        if keys & seen:
            problems.append(_row_error(line, "nama", "reference_row_duplicate"))
        seen |= keys
        match = next(
            (
                r
                for r in existing
                if r.value.lower() == value.lower()
                or (code and r.code and r.code.lower() == code.lower())
            ),
            None,
        )
        if match is not None and match.workspace_id is None:
            problems.append(_row_error(line, "nama", "reference_row_platform"))
            continue
        plan.append((match, value, code, aliases))
    if problems:
        raise RequestValidationError(problems)

    created = updated = 0
    for match, value, code, aliases in plan:
        if match is None:
            db.add(
                ReferenceData(
                    workspace_id=workspace_id,
                    type=data.type,
                    code=code,
                    value=value,
                    aliases=aliases,
                )
            )
            created += 1
        else:
            match.value, match.aliases = value, aliases
            if code:
                match.code = code
            updated += 1
    await db.flush()
    await audit.record(
        db,
        workspace_id=workspace_id,
        actor_user_id=actor_id,
        action="reference_data.imported",
        target=f"reference_data:{data.type}",
        details={"type": data.type, "created": created, "updated": updated},
    )
    await db.commit()
    return ReferenceImportOut(created=created, updated=updated)


async def unit_aliases(db: AsyncSession, workspace_id: uuid.UUID) -> dict[str, str]:
    """Extra unit words for the chat engine (alias or name → unit code), the workspace's own
    units included, so a worker may answer "3 bata" once the workspace added that unit."""
    words: dict[str, str] = {}
    for code, value, aliases in await repository.unit_aliases(db, workspace_id):
        # The engine compares units in lower case (a field's unit "Bata" is "bata").
        for word in (value, *aliases):
            words[word.lower()] = code.lower()
    return words


# Farmer group names first: a speech model knows commodity words, never a group's name.
_SPOKEN_NAME_TYPES = ("farmer_group", "commodity")


async def spoken_names(db: AsyncSession, workspace_id: uuid.UUID, limit: int = 40) -> list[str]:
    """The organization's own farmer groups and commodities with the other names people say for
    them ("pari", "gabah"), for the speech hint. Platform rows are left out: they hold ordinary
    words the speech model already knows, and would crowd out the organization's own."""
    names: list[str] = []
    for value, aliases in await repository.own_names(db, workspace_id, _SPOKEN_NAME_TYPES, limit):
        names.extend([value, *aliases])
    return names
