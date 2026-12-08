"""`FormDefinition`: the shape of `form_versions.definition`, shared by every domain.

The conversation engine asks the fields in order and applies the rules; reports copy the
`condition` and `area` answers into filter columns. Keys and option values are English and
stable (data, analytics); `label`, `question` and option labels are Indonesian (people see them).

Every problem is reported at once with a dotted path (`fields.2.options`) and an
`app_code` in the error context, so the API returns one `errors[]` item per problem.
"""

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal, LiteralString, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    model_validator,
)
from pydantic_core import InitErrorDetails, PydanticCustomError

from app.modules.forms import calc
from app.modules.forms.constants import (
    ANSWER_MODES_BY_TYPE,
    BOUNDED_TYPES,
    CHOICE_TYPES,
    CONDITION_VALUES,
    MAX_FIELDS,
    MAX_OPTIONS,
    MAX_RULES,
    READABLE_MEDIA_TYPES,
    SPOKEN_TYPES,
    UNIQUE_ROLES,
    AnswerMode,
    FieldRole,
    FieldType,
    FormStatus,
)

Key = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*$", min_length=1, max_length=50)]
Color = Annotated[str, Field(pattern=r"^#[0-9A-Fa-f]{6}$")]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


VoiceWord = Annotated[str, Field(min_length=1, max_length=60)]


class ChoiceOption(_Strict):
    value: Key
    label: str = Field(min_length=1, max_length=100)
    # Shared with the dashboard map for the answers of a condition field.
    color: Color | None = None


class SpecRange(_Strict):
    """Limits for one option of the `spec_by` field (e.g. species "kucing": 37.5 to 39.2)."""

    option: Key
    low: float | None = None
    high: float | None = None


class SpecBy(_Strict):
    """Limits that depend on the answer to a single choice field placed earlier."""

    field: Key
    ranges: list[SpecRange] = Field(min_length=1, max_length=MAX_OPTIONS)


class FieldDefinition(_Strict):
    key: Key
    type: FieldType
    # Column title in the dashboard.
    label: str = Field(min_length=1, max_length=100)
    # What Fluctuz asks in chat.
    question: str = Field(min_length=1, max_length=500)
    required: bool = True
    # number: the value; multi_choice: how many options; photo/video/document: how many files.
    min: float | None = None
    max: float | None = None
    # number: answers above this go to the review queue.
    review_above: float | None = None
    # number only, e.g. "ha", "kg", "Rp".
    unit: str | None = Field(default=None, max_length=20)
    # single_choice and multi_choice only.
    options: list[ChoiceOption] = Field(default_factory=list, max_length=MAX_OPTIONS)
    # Empty = every mode of the type is allowed.
    answer_modes: list[AnswerMode] = Field(default_factory=list)
    role: FieldRole | None = None
    # location only: a shared point less accurate than this is asked again.
    max_accuracy_m: int | None = Field(default=None, gt=0, le=10_000)
    # Voice (roadmap 12.2): other names people say for this field ("sampel", "suhu ruang"),
    # and, for numbers, words said for its unit ("derajat", "celcius").
    voice_cues: list[VoiceWord] = Field(default_factory=list, max_length=10)
    unit_aliases: list[VoiceWord] = Field(default_factory=list, max_length=10)
    # photo/document only ("Baca struk dan foto"): the photo sent here is read by AI for the
    # answers not given yet (a receipt's price and weight, say); each is confirmed in chat.
    read_values: bool = False
    # number: specification limits (calc.py). A value outside is kept, flagged and sent to the
    # review queue (`out_of_spec:<key>`); `min`/`max` stay the hard limits the bot refuses.
    spec_low: float | None = None
    spec_high: float | None = None
    # number: limits per option of an earlier single choice field; other options use spec_low/high.
    spec_by: SpecBy | None = None
    # number: computed from number fields placed before it (`berat * 0.1`); never asked.
    formula: str | None = Field(default=None, max_length=200)
    # Filled only by a person on the dashboard: the bot never asks it, AI never fills it, and the
    # report cannot be verified while it is empty (a diagnosis, a QA decision).
    human_only: bool = False
    # role "subject": which kind of subject the answer names ("pasien", "batch", "lahan").
    subject_kind: Key | None = None

    @property
    def asked(self) -> bool:
        """The bot asks it and AI may fill it: not computed, not left to a person."""
        return not self.formula and not self.human_only


class RuleCondition(_Strict):
    field: Key
    # For multi_choice, "equals" means "includes this option".
    equals: str | float | bool


class RuleAction(_Strict):
    # Make this field required.
    require: Key | None = None
    # Send the report to the review queue.
    needs_review: bool = False


class Rule(_Strict):
    """IF `if.field` equals `if.equals` THEN `then` (JIKA ... MAKA ... in the UI)."""

    model_config = ConfigDict(
        extra="forbid", populate_by_name=True, serialize_by_alias=True, validate_by_alias=True
    )

    if_: RuleCondition = Field(alias="if")
    then: RuleAction


class FormDefinition(_Strict):
    fields: list[FieldDefinition] = Field(min_length=1, max_length=MAX_FIELDS)
    rules: list[Rule] = Field(default_factory=list, max_length=MAX_RULES)

    @model_validator(mode="after")
    def _check(self) -> Self:
        problems = _Problems()
        _check_fields(self.fields, problems)
        _check_rules(self, problems)
        problems.raise_if_any(self)
        return self

    def field(self, key: str) -> FieldDefinition | None:
        return next((f for f in self.fields if f.key == key), None)

    def field_with_role(self, role: str) -> FieldDefinition | None:
        return next((f for f in self.fields if f.role == role), None)

    def to_json(self) -> dict[str, Any]:
        return self.model_dump(mode="json", by_alias=True, exclude_none=True)


# Message per problem code; codes never change once the frontend uses them.
MESSAGES: dict[str, LiteralString] = {
    "duplicate_field_key": "Kunci isian sudah dipakai isian lain.",
    "options_too_few": "Isian pilihan butuh minimal 2 pilihan.",
    "options_not_allowed": "Hanya isian pilihan yang punya daftar pilihan.",
    "duplicate_option": "Pilihan ini sudah ada.",
    "duplicate_option_label": "Nama pilihan ini sudah dipakai pilihan lain.",
    "duplicate_field_label": "Nama isian ini sudah dipakai isian lain.",
    "no_fields": "Tambahkan minimal satu isian.",
    "label_required": "Nama isian belum diisi.",
    "question_required": "Pertanyaan untuk penyuluh belum diisi.",
    "option_label_required": "Nama pilihan belum diisi.",
    "bounds_not_allowed": "Batas minimal/maksimal tidak berlaku untuk tipe ini.",
    "invalid_range": "Batas maksimal harus lebih besar dari batas minimal.",
    "negative_count": "Jumlah minimal tidak boleh negatif.",
    "review_above_not_allowed": "Batas tinjauan hanya untuk isian angka.",
    "unit_not_allowed": "Satuan hanya untuk isian angka.",
    "accuracy_not_allowed": "Akurasi hanya untuk isian lokasi.",
    "invalid_answer_mode": "Cara menjawab ini tidak berlaku untuk tipe isian ini.",
    "duplicate_role": "Peran isian ini sudah dipakai isian lain.",
    "person_not_text": "Isian nama orang harus berupa teks pendek.",
    "condition_not_single_choice": "Isian kondisi harus berupa pilihan tunggal.",
    "area_not_number": "Isian luas harus berupa angka.",
    "invalid_condition_value": "Nilai kondisi harus healthy, attention, atau infected.",
    "invalid_area_unit": "Isian luas memakai satuan ha.",
    "status_not_choice": "Isian status harus berupa pilihan.",
    "unit_aliases_not_allowed": "Sebutan satuan hanya untuk isian angka.",
    "voice_cues_not_allowed": "Contoh sebutan hanya untuk isian yang bisa diucapkan.",
    "measure_not_number": "Isian ukuran harus berupa angka.",
    "read_values_not_allowed": "Baca isi foto hanya untuk isian foto atau dokumen.",
    "unknown_field": "Aturan merujuk isian yang tidak ada.",
    "unknown_option": "Nilai ini tidak ada di pilihan isian.",
    "empty_rule_action": "Aturan butuh tindakan MAKA.",
    "self_reference": "Aturan tidak boleh mewajibkan isian pemicunya sendiri.",
    "spec_not_allowed": "Batas spesifikasi hanya untuk isian angka.",
    "invalid_spec_range": "Batas atas spesifikasi harus lebih besar dari batas bawah.",
    "spec_by_not_choice": "Batas per pilihan harus merujuk isian pilihan tunggal sebelumnya.",
    "formula_not_allowed": "Rumus hanya untuk isian angka.",
    "invalid_formula": "Rumus tidak bisa dibaca. Pakai angka, kunci isian, + - * / dan kurung.",
    "formula_unknown_field": "Rumus hanya boleh memakai isian angka yang ada sebelum isian ini.",
    "formula_and_human_only": "Isian terhitung tidak bisa sekaligus diisi petugas.",
    "subject_not_text": "Isian subjek harus berupa teks pendek.",
    "subject_kind_required": "Isian subjek butuh jenis subjek (mis. pasien, batch).",
    "subject_kind_not_allowed": "Jenis subjek hanya untuk isian berperan subjek.",
}


class _Problems:
    def __init__(self) -> None:
        self.items: list[InitErrorDetails] = []

    def add(self, loc: tuple[str | int, ...], code: LiteralString, value: object) -> None:
        error = PydanticCustomError(code, MESSAGES[code], {"app_code": code})
        self.items.append(InitErrorDetails(type=error, loc=loc, input=value))

    def found(self) -> list[tuple[str, str, str]]:
        """(dotted path, code, message) of every problem."""
        return [
            (".".join(str(x) for x in item["loc"]), item["type"].type, item["type"].message())  # type: ignore[union-attr]
            for item in self.items
        ]

    def raise_if_any(self, model: BaseModel) -> None:
        if self.items:
            raise ValidationError.from_exception_data(type(model).__name__, self.items)


def _same(text: str) -> str:
    return " ".join(text.lower().split())


def _check_fields(fields: list[FieldDefinition], p: _Problems) -> None:
    seen: set[str] = set()
    labels: set[str] = set()
    roles: set[str] = set()
    for i, f in enumerate(fields):
        at = ("fields", i)
        # Keys are made from labels (with a suffix on clashes), so twin labels pass the key check.
        if _same(f.label) and _same(f.label) in labels:
            p.add((*at, "label"), "duplicate_field_label", f.label)
        labels.add(_same(f.label))
        if f.key in seen:
            p.add((*at, "key"), "duplicate_field_key", f.key)
        seen.add(f.key)

        is_choice = f.type in CHOICE_TYPES
        if is_choice and len(f.options) < 2:
            p.add((*at, "options"), "options_too_few", None)
        if not is_choice and f.options:
            p.add((*at, "options"), "options_not_allowed", None)
        values = [o.value for o in f.options]
        for j, value in enumerate(values):
            if value in values[:j]:
                p.add((*at, "options", j, "value"), "duplicate_option", value)
        option_labels = [_same(o.label) for o in f.options]
        for j, label in enumerate(option_labels):
            if label and label in option_labels[:j]:
                p.add((*at, "options", j, "label"), "duplicate_option_label", f.options[j].label)

        if f.type not in BOUNDED_TYPES and (f.min is not None or f.max is not None):
            p.add((*at, "min"), "bounds_not_allowed", f.min)
        if f.min is not None and f.max is not None and f.min > f.max:
            p.add((*at, "max"), "invalid_range", f.max)
        if f.type != "number" and f.min is not None and f.min < 0:
            p.add((*at, "min"), "negative_count", f.min)
        if f.type != "number" and f.review_above is not None:
            p.add((*at, "review_above"), "review_above_not_allowed", f.review_above)
        if f.type != "number" and f.unit:
            p.add((*at, "unit"), "unit_not_allowed", f.unit)
        if f.type != "location" and f.max_accuracy_m is not None:
            p.add((*at, "max_accuracy_m"), "accuracy_not_allowed", f.max_accuracy_m)

        allowed_modes = ANSWER_MODES_BY_TYPE[f.type]
        for j, mode in enumerate(f.answer_modes):
            if mode not in allowed_modes or mode in f.answer_modes[:j]:
                p.add((*at, "answer_modes", j), "invalid_answer_mode", mode)

        if f.role in UNIQUE_ROLES:
            if f.role in roles:
                p.add((*at, "role"), "duplicate_role", f.role)
            roles.add(f.role)
        if f.role == "status" and f.type not in CHOICE_TYPES:
            p.add((*at, "type"), "status_not_choice", f.type)
        if f.role == "measure" and f.type != "number":
            p.add((*at, "type"), "measure_not_number", f.type)
        if f.role == "person" and f.type != "short_text":
            p.add((*at, "type"), "person_not_text", f.type)
        if f.unit_aliases and f.type != "number":
            p.add((*at, "unit_aliases"), "unit_aliases_not_allowed", f.type)
        if f.voice_cues and f.type not in SPOKEN_TYPES:
            p.add((*at, "voice_cues"), "voice_cues_not_allowed", f.type)
        if f.read_values and f.type not in READABLE_MEDIA_TYPES:
            p.add((*at, "read_values"), "read_values_not_allowed", f.type)
        if f.role == "condition":
            if f.type != "single_choice":
                p.add((*at, "type"), "condition_not_single_choice", f.type)
            for j, value in enumerate(values):
                if value not in CONDITION_VALUES:
                    p.add((*at, "options", j, "value"), "invalid_condition_value", value)
        if f.role == "area":
            if f.type != "number":
                p.add((*at, "type"), "area_not_number", f.type)
            if f.unit not in (None, "ha"):
                p.add((*at, "unit"), "invalid_area_unit", f.unit)
        if f.role == "subject":
            if f.type != "short_text":
                p.add((*at, "type"), "subject_not_text", f.type)
            if not f.subject_kind:
                p.add((*at, "subject_kind"), "subject_kind_required", None)
        elif f.subject_kind:
            p.add((*at, "subject_kind"), "subject_kind_not_allowed", f.subject_kind)
        _check_calc(fields, i, f, p)


def _check_calc(fields: list[FieldDefinition], i: int, f: FieldDefinition, p: _Problems) -> None:
    """Specification limits, `spec_by` and `formula` (calc.py)."""
    at = ("fields", i)
    before = {x.key: x for x in fields[:i]}
    if f.type != "number":
        for name in ("spec_low", "spec_high", "spec_by"):
            if getattr(f, name) is not None:
                p.add((*at, name), "spec_not_allowed", getattr(f, name))
        if f.formula:
            p.add((*at, "formula"), "formula_not_allowed", f.formula)
        return
    if f.spec_low is not None and f.spec_high is not None and f.spec_low > f.spec_high:
        p.add((*at, "spec_high"), "invalid_spec_range", f.spec_high)
    if f.spec_by is not None:
        source = before.get(f.spec_by.field)
        if source is None or source.type != "single_choice":
            p.add((*at, "spec_by", "field"), "spec_by_not_choice", f.spec_by.field)
        else:
            values = [o.value for o in source.options]
            for j, r in enumerate(f.spec_by.ranges):
                if r.option not in values:
                    p.add((*at, "spec_by", "ranges", j, "option"), "unknown_option", r.option)
                if r.low is not None and r.high is not None and r.low > r.high:
                    p.add((*at, "spec_by", "ranges", j, "high"), "invalid_spec_range", r.high)
    if f.formula:
        if f.human_only:
            p.add((*at, "human_only"), "formula_and_human_only", True)
        try:
            keys = calc.formula_keys(f.formula)
        except calc.FormulaError:
            p.add((*at, "formula"), "invalid_formula", f.formula)
            return
        for key in keys:
            source = before.get(key)
            if source is None or source.type != "number":
                p.add((*at, "formula"), "formula_unknown_field", key)
                break


def _check_rules(d: FormDefinition | DraftFormDefinition, p: _Problems) -> None:
    for i, rule in enumerate(d.rules):
        at = ("rules", i)
        source = d.field(rule.if_.field)
        if source is None:
            p.add((*at, "if", "field"), "unknown_field", rule.if_.field)
        elif source.type in CHOICE_TYPES:
            if rule.if_.equals not in [o.value for o in source.options]:
                p.add((*at, "if", "equals"), "unknown_option", rule.if_.equals)
        action = rule.then
        if action.require is None and not action.needs_review:
            p.add((*at, "then"), "empty_rule_action", None)
        if action.require is not None:
            if d.field(action.require) is None:
                p.add((*at, "then", "require"), "unknown_field", action.require)
            elif action.require == rule.if_.field:
                p.add((*at, "then", "require"), "self_reference", action.require)


# --- Drafts, settings and API shapes (roadmap 2.3) -------------------------------------------


class DraftChoiceOption(ChoiceOption):
    label: str = Field(default="", max_length=100)


class DraftFieldDefinition(FieldDefinition):
    """A field while the wizard is still editing it: label, question and option labels may be
    empty."""

    label: str = Field(default="", max_length=100)
    question: str = Field(default="", max_length=500)
    options: list[DraftChoiceOption] = Field(default_factory=list, max_length=MAX_OPTIONS)  # type: ignore[assignment]


class DraftFormDefinition(_Strict):
    """What autosave stores. Shape is checked, completeness is not (that is find_problems' and
    FormDefinition's job at validate/publish), so saving never fails halfway through an edit."""

    fields: list[DraftFieldDefinition] = Field(default_factory=list, max_length=MAX_FIELDS)
    rules: list[Rule] = Field(default_factory=list, max_length=MAX_RULES)

    def field(self, key: str) -> DraftFieldDefinition | None:
        return next((f for f in self.fields if f.key == key), None)


def find_problems(draft: DraftFormDefinition) -> list[tuple[str, str, str]]:
    """Everything that keeps a draft from becoming a FormDefinition, all at once:
    (dotted path, code, Indonesian message)."""
    p = _Problems()
    if not draft.fields:
        p.add(("fields",), "no_fields", None)
    for i, f in enumerate(draft.fields):
        if not f.label.strip():
            p.add(("fields", i, "label"), "label_required", f.label)
        if not f.question.strip():
            p.add(("fields", i, "question"), "question_required", f.question)
        for j, option in enumerate(f.options):
            if not option.label.strip():
                p.add(("fields", i, "options", j, "label"), "option_label_required", option.label)
    _check_fields(draft.fields, p)  # type: ignore[arg-type]
    _check_rules(draft, p)
    return p.found()


class ApprovalStep(_Strict):
    """One signature in a report's approval chain (fitur umum Fase 5): who may sign it."""

    name: str = Field(min_length=1, max_length=40)
    user_ids: list[uuid.UUID] = Field(min_length=1, max_length=10)


class FormSettings(_Strict):
    """Wizard choices kept with the form that are not fields."""

    template_code: str | None = Field(default=None, max_length=40)
    sector_code: str | None = Field(default=None, max_length=40)
    # Work area from reference data (GET /reference-data): a province and, optionally, some of
    # its regencies. Empty `regency_ids` = the whole province.
    province_id: uuid.UUID | None = None
    regency_ids: list[uuid.UUID] = Field(default_factory=list, max_length=100)
    commodities: list[Annotated[str, Field(max_length=60)]] = Field(
        default_factory=list, max_length=30
    )
    frequency: Literal["daily", "weekly", "event"] = "weekly"
    # Unused: kept so older drafts still load. The bot's style and voice notes are set once per
    # organization (Pengaturan agent, workspaces.settings["agent"]); blurry photos are noted by the
    # AI photo check for the reviewer instead of being asked again.
    agent_style: Literal["ramah", "singkat", "formal"] = "ramah"
    voice_to_text: bool = True
    # "voice" (Voice Lab, roadmap 12): one voice note fills several fields at once; "chat": the
    # bot asks one field at a time.
    input_mode: Literal["chat", "voice"] = "chat"
    # Checks on a schedule (fitur umum Fase 4): every `check_every_hours` each active worker of
    # the structure (scope "worker") or each active subject of its subject kind ("subject") needs
    # a report; a missed one opens a finding. None = no schedule.
    check_every_hours: int | None = Field(default=None, ge=1, le=720)
    check_scope: Literal["worker", "subject"] = "worker"
    # Signatures in order before a report counts as verified (fitur umum Fase 5): each step names
    # the members who may sign it; empty = the single "Verifikasi" step.
    approval_steps: list[ApprovalStep] = Field(default_factory=list, max_length=5)
    blur_retry: bool = True  # unused, see agent_style


class CreateFormRequest(_Strict):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    # A project of this workspace (roadmap 2.8); null = no folder.
    project_id: uuid.UUID | None = None
    definition: DraftFormDefinition = Field(default_factory=DraftFormDefinition)
    settings: FormSettings = Field(default_factory=FormSettings)


class UpdateFormRequest(_Strict):
    """Autosave: only the parts sent change; `definition` and `settings` replace the stored
    ones as a whole."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    definition: DraftFormDefinition | None = None
    settings: FormSettings | None = None


class FormOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    status: FormStatus
    current_version_id: uuid.UUID | None
    # Number of the editable draft version, null when there is none.
    draft_version: int | None
    # Number of the published version new conversations use, null before the first publish.
    current_version: int | None
    published_at: datetime | None
    field_count: int
    project_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class FormDraftOut(BaseModel):
    version_id: uuid.UUID
    version: int
    definition: DraftFormDefinition
    updated_at: datetime


class FormDetailOut(FormOut):
    settings: FormSettings
    draft: FormDraftOut | None


class TemplateChipOut(BaseModel):
    label: str
    default_on: bool


class FormTemplateOut(BaseModel):
    code: str
    title: str
    name: str
    description: str
    field_count: int
    minutes: int
    # Starter fields of a form created from it.
    fields: list[FieldDefinition]
    # Key of the choice field whose options are the sector chips picked in the wizard.
    chip_field: str | None = None


class FormTemplateSectorOut(BaseModel):
    code: str
    name: str
    heading: str
    chips_label: str
    chips: list[TemplateChipOut]
    templates: list[FormTemplateOut]


class FormProblem(BaseModel):
    """One finding of POST /forms/{id}/validate; `field` is a dotted path into the definition
    (`fields.2.question`), null for the form as a whole."""

    code: str
    message: str
    field: str | None


class FormCheckOut(BaseModel):
    # True when there are no errors; warnings never block publishing.
    valid: bool
    errors: list[FormProblem]
    warnings: list[FormProblem]


# --- Voice test (roadmap 12.2) ------------------------------------------------------------------


class FormImportRequest(_Strict):
    """A spreadsheet for the wizard import, sent as base64 in JSON (no multipart, B-XXX)."""

    filename: str = Field(min_length=1, max_length=255)
    # 2 MB of file is at most ~2.8 M base64 characters.
    content_base64: str = Field(min_length=1, max_length=2_800_000)


class FormImportOut(BaseModel):
    # "template": rows of the downloadable Fluctuz template; "columns": one column per answer.
    layout: Literal["columns", "template"]
    sheet: str | None
    rows_read: int
    fields: list[FieldDefinition]
    # Columns not turned into fields (row numbers, untitled columns), and notes for the admin.
    skipped: list[str]
    warnings: list[str]


class VoiceTestRequest(_Strict):
    # What an analyst would say, typed or pasted (the spoken words, not audio).
    text: str = Field(min_length=1, max_length=1000)


class VoiceValueOut(BaseModel):
    key: str
    label: str
    # As it would be stored: decimal string, option value(s), ISO date, text; null if unreadable.
    value: Any
    display: str
    confidence: float
    # True at or above the threshold: kept as heard. False: the analyst would be asked again.
    confident: bool
    # The words this value was read from.
    heard: str
    doubt: str | None


class FieldRefOut(BaseModel):
    key: str
    label: str


class VoiceTestOut(BaseModel):
    text: str
    values: list[VoiceValueOut]
    # Required fields the sentence did not mention.
    missing: list[FieldRefOut]


# --- Projects (roadmap 2.8) ----------------------------------------------------------------------


def _name(value: str) -> str:
    cleaned = " ".join(value.split())
    if not cleaned:
        raise ValueError("Nama proyek wajib diisi.")
    return cleaned


class ProjectIn(_Strict):
    name: Annotated[str, AfterValidator(_name)] = Field(max_length=60)


class ProjectOut(BaseModel):
    id: uuid.UUID
    name: str
    form_count: int
    created_at: datetime


class FormProjectIn(_Strict):
    """Move a form into a project, or out of any (null)."""

    project_id: uuid.UUID | None
