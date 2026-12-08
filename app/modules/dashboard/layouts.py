"""Dashboards the workspace arranges itself (roadmap 11.3b, D17): which structure the dashboard
opens on, and a structure's widgets in the admin's order. Only from the widget catalogue and only
over the structure's own fields: no free queries. Every number is still computed by
`service.form_dashboard`."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.db.base import in_workspace
from app.modules.dashboard.models import DashboardLayout, DashboardSetting
from app.modules.dashboard.schemas import (
    DashboardLayoutOut,
    DashboardSettingsOut,
    WidgetIn,
)
from app.modules.forms import service as forms
from app.modules.forms.schemas import FieldDefinition

_CHOICE = {"single_choice", "multi_choice"}


class InvalidWidget(AppError):
    status_code = 422
    code = "invalid_widget"
    message = "Widget tidak cocok dengan struktur data ini."


# --- Opening dashboard ---------------------------------------------------------------------------


async def get_settings(db: AsyncSession, workspace_id: uuid.UUID) -> DashboardSettingsOut:
    row = await _setting(db, workspace_id)
    return DashboardSettingsOut(default_form_id=row.default_form_id if row else None)


async def set_default_form(
    db: AsyncSession, workspace_id: uuid.UUID, form_id: uuid.UUID | None
) -> DashboardSettingsOut:
    if form_id is not None:
        await forms.get_form(db, workspace_id, form_id)  # another workspace's: 404
    row = await _setting(db, workspace_id)
    if row is None:
        row = DashboardSetting(workspace_id=workspace_id)
        db.add(row)
    row.default_form_id = form_id
    await db.commit()
    return DashboardSettingsOut(default_form_id=form_id)


async def _setting(db: AsyncSession, workspace_id: uuid.UUID) -> DashboardSetting | None:
    return await db.scalar(in_workspace(select(DashboardSetting), DashboardSetting, workspace_id))


# --- A structure's widgets -----------------------------------------------------------------------


async def get_layout(
    db: AsyncSession, workspace_id: uuid.UUID, form_id: uuid.UUID
) -> DashboardLayoutOut:
    await forms.get_form(db, workspace_id, form_id)
    row = await _layout(db, workspace_id, form_id)
    return _out(form_id, row)


async def save_layout(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    form_id: uuid.UUID,
    widgets: list[WidgetIn],
    user_id: uuid.UUID,
) -> DashboardLayoutOut:
    fields = await _current_fields(db, workspace_id, form_id)
    clean = check_widgets(widgets, fields)
    row = await _layout(db, workspace_id, form_id)
    if row is None:
        row = DashboardLayout(workspace_id=workspace_id, form_id=form_id)
        db.add(row)
    row.widgets = [w.model_dump() for w in clean]
    row.updated_by = user_id
    await db.commit()
    await db.refresh(row)
    return _out(form_id, row)


async def reset_layout(
    db: AsyncSession, workspace_id: uuid.UUID, form_id: uuid.UUID
) -> DashboardLayoutOut:
    await forms.get_form(db, workspace_id, form_id)
    row = await _layout(db, workspace_id, form_id)
    if row is not None:
        await db.delete(row)
        await db.commit()
    return DashboardLayoutOut(form_id=form_id, widgets=None)


async def stored_widgets(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    form_id: uuid.UUID,
    fields: list[FieldDefinition],
) -> list[WidgetIn] | None:
    """The saved layout for the dashboard, minus widgets whose field the structure dropped or
    retyped since. Null when none is saved or nothing of it is left."""
    row = await _layout(db, workspace_id, form_id)
    if row is None:
        return None
    by_key = {f.key: f for f in fields}
    kept = [w for w in (WidgetIn.model_validate(x) for x in row.widgets) if _fits(w, by_key)]
    return kept or None


def check_widgets(widgets: list[WidgetIn], fields: list[FieldDefinition]) -> list[WidgetIn]:
    """Each widget fits the structure; returns them with keys the type does not use cleared."""
    by_key = {f.key: f for f in fields}
    has_location = any(f.type == "location" for f in fields)
    # Per (type, field): widgets without a field (KPIs, map, ...) appear once.
    seen: set[tuple[str, str | None]] = set()
    clean: list[WidgetIn] = []
    for i, w in enumerate(widgets):
        at = f"widgets.{i}"
        w = _normalized(w)
        if (w.type, w.field) in seen:
            raise InvalidWidget("Widget ini sudah ada di dashboard.", field=at)
        if w.type == "map" and not has_location:
            raise InvalidWidget("Struktur ini tidak punya isian lokasi untuk peta.", field=at)
        if w.type in ("composition", "measure") and w.field is None:
            raise InvalidWidget("Pilih isian untuk widget ini.", field=f"{at}.field")
        if not _fits(w, by_key):
            where = f"{at}.color_by" if w.type == "map" else f"{at}.field"
            raise InvalidWidget(field=where)
        seen.add((w.type, w.field))
        clean.append(w)
    return clean


def _normalized(w: WidgetIn) -> WidgetIn:
    if w.type == "map":
        return WidgetIn(type="map", mode=w.mode, color_by=w.color_by)
    if w.type in ("composition", "measure"):
        return WidgetIn(type=w.type, field=w.field)
    return WidgetIn(type=w.type)


def _fits(w: WidgetIn, by_key: dict[str, FieldDefinition]) -> bool:
    if w.type == "composition":
        f = by_key.get(w.field or "")
        return f is not None and f.type in _CHOICE
    if w.type == "measure":
        f = by_key.get(w.field or "")
        return f is not None and f.type == "number"
    if w.type == "map" and w.color_by is not None:
        f = by_key.get(w.color_by)
        return f is not None and f.type == "single_choice"
    return True


async def _current_fields(
    db: AsyncSession, workspace_id: uuid.UUID, form_id: uuid.UUID
) -> list[FieldDefinition]:
    form = await forms.get_form(db, workspace_id, form_id)
    if form.current_version_id is None:
        raise InvalidWidget("Terbitkan struktur ini dulu sebelum mengatur dashboard-nya.")
    version = await forms.get_version_definition(db, workspace_id, form.current_version_id)
    return list(version.definition.fields)


async def _layout(
    db: AsyncSession, workspace_id: uuid.UUID, form_id: uuid.UUID
) -> DashboardLayout | None:
    stmt = in_workspace(select(DashboardLayout), DashboardLayout, workspace_id)
    return await db.scalar(stmt.where(DashboardLayout.form_id == form_id))


def _out(form_id: uuid.UUID, row: DashboardLayout | None) -> DashboardLayoutOut:
    if row is None:
        return DashboardLayoutOut(form_id=form_id, widgets=None)
    return DashboardLayoutOut(
        form_id=form_id,
        widgets=[WidgetIn.model_validate(x) for x in row.widgets],
        updated_at=row.updated_at,
    )
