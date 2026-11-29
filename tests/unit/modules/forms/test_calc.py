"""Computed fields, specification limits and fields left to a person (calc.py) and how a
structure is checked for them."""

from typing import Any

import pytest
from pydantic import ValidationError

from app.modules.forms import calc
from app.modules.forms.schemas import FormDefinition


def clinic(**dose: Any) -> dict[str, Any]:
    """A small clinic note: species, weight, temperature (limits per species), dose, diagnosis."""
    return {
        "fields": [
            {
                "key": "spesies",
                "type": "single_choice",
                "label": "Spesies",
                "question": "Spesies?",
                "options": [
                    {"value": "kucing", "label": "Kucing"},
                    {"value": "anjing", "label": "Anjing"},
                ],
            },
            {
                "key": "berat",
                "type": "number",
                "label": "Berat",
                "question": "Berat?",
                "unit": "kg",
            },
            {
                "key": "suhu",
                "type": "number",
                "label": "Suhu",
                "question": "Suhu?",
                "unit": "°C",
                "spec_low": 37.5,
                "spec_high": 39.5,
                "spec_by": {
                    "field": "spesies",
                    "ranges": [{"option": "kucing", "low": 38.1, "high": 39.2}],
                },
            },
            {
                "key": "dosis",
                "type": "number",
                "label": "Dosis",
                "question": "Dosis?",
                "unit": "mg",
                "formula": "berat * 0.1",
                **dose,
            },
            {
                "key": "asesmen",
                "type": "long_text",
                "label": "Asesmen",
                "question": "Asesmen?",
                "human_only": True,
            },
        ]
    }


@pytest.mark.parametrize(
    ("formula", "answers", "expected"),
    [
        ("berat * 0.1", {"berat": "4.2"}, "0.42"),
        ("(panen - susut) / panen * 100", {"panen": "50", "susut": "5"}, "90"),
        ("-a + 2", {"a": "3"}, "-1"),
        ("a / b", {"a": "1", "b": "3"}, "0.3333"),
        ("a / b", {"a": "1", "b": "0"}, None),  # undefined: no value rather than an error
        ("a + b", {"a": "1"}, None),  # an input is missing
        ("1,5 * a", {"a": "2"}, "3"),  # Indonesian decimal comma
    ],
)
def test_compute(formula: str, answers: dict[str, Any], expected: str | None) -> None:
    assert calc.compute(formula, answers) == expected


@pytest.mark.parametrize("formula", ["", "berat *", "(berat", "berat ^ 2", "import os", "2 3"])
def test_bad_formulas_are_refused(formula: str) -> None:
    with pytest.raises(calc.FormulaError):
        calc.formula_keys(formula)


def test_limits_follow_the_chosen_option() -> None:
    d = FormDefinition.model_validate(clinic())
    cat = {"spesies": "kucing", "suhu": "39.4"}
    dog = {"spesies": "anjing", "suhu": "39.4"}
    assert calc.spec_range(d.field("suhu"), cat) == (38.1, 39.2)  # type: ignore[arg-type]
    assert calc.out_of_spec(d, cat) == ["suhu"]
    assert calc.out_of_spec(d, dog) == []  # 37.5–39.5 for every other species


def test_apply_formulas_and_missing_human_fields() -> None:
    d = FormDefinition.model_validate(clinic())
    answers = calc.apply_formulas(d, {"spesies": "kucing", "berat": "4.2"})
    assert answers["dosis"] == "0.42"
    assert calc.missing_human(d, answers) == ["asesmen"]
    assert calc.missing_human(d, {**answers, "asesmen": "Demam ringan"}) == []
    assert [f.key for f in d.fields if f.asked] == ["spesies", "berat", "suhu"]


def _codes(definition: dict[str, Any]) -> set[tuple[str, str]]:
    with pytest.raises(ValidationError) as caught:
        FormDefinition.model_validate(definition)
    return {(".".join(str(x) for x in e["loc"]), e["type"]) for e in caught.value.errors()}


def test_structure_checks() -> None:
    assert ("fields.3.formula", "formula_unknown_field") in _codes(clinic(formula="tinggi * 2"))
    assert ("fields.3.formula", "invalid_formula") in _codes(clinic(formula="berat **"))
    assert ("fields.3.human_only", "formula_and_human_only") in _codes(clinic(human_only=True))
    later = clinic()
    later["fields"][1]["formula"] = "dosis * 10"  # reads a field placed after it
    assert ("fields.1.formula", "formula_unknown_field") in _codes(later)
    wrong = clinic()
    wrong["fields"][2]["spec_low"] = 40
    wrong["fields"][2]["spec_by"]["ranges"][0]["option"] = "kuda"
    found = _codes(wrong)
    assert ("fields.2.spec_high", "invalid_spec_range") in found
    assert ("fields.2.spec_by.ranges.0.option", "unknown_option") in found
    text = clinic()
    text["fields"][4]["spec_low"] = 1
    assert ("fields.4.spec_low", "spec_not_allowed") in _codes(text)


def test_subject_role_checks() -> None:
    base = {"key": "pasien", "label": "Pasien", "question": "Pasien mana?", "role": "subject"}
    found = _codes({"fields": [{**base, "type": "number", "subject_kind": "pasien"}]})
    assert ("fields.0.type", "subject_not_text") in found
    found = _codes({"fields": [{**base, "type": "short_text"}]})
    assert ("fields.0.subject_kind", "subject_kind_required") in found
    plain = {"key": "nama", "label": "Nama", "question": "Nama?", "type": "short_text"}
    found = _codes({"fields": [{**plain, "subject_kind": "pasien"}]})
    assert ("fields.0.subject_kind", "subject_kind_not_allowed") in found
    ok = FormDefinition.model_validate(
        {"fields": [{**base, "type": "short_text", "subject_kind": "pasien"}]}
    )
    assert ok.field_with_role("subject") is not None


def _template(code: str) -> FormDefinition:
    import json
    from pathlib import Path

    data = json.loads(
        (Path(__file__).parents[4] / "fixtures/templates/form_templates.json").read_text()
    )
    found = [t for s in data["sectors"] for t in s["templates"] if t["code"] == code]
    return FormDefinition.model_validate({"fields": found[0]["fields"]})


def test_sector_packages_use_the_general_features() -> None:
    gmp = _template("74")
    answers = calc.apply_formulas(
        gmp,
        {"suhu_ruang": "27", "berat_tablet": "500", "jumlah_baik": "9850", "jumlah_reject": "150"},
    )
    assert answers["rendemen"] == "98.5"
    assert calc.out_of_spec(gmp, answers) == ["suhu_ruang"]
    assert calc.missing_human(gmp, answers) == ["keputusan_qa"]
    assert gmp.field_with_role("subject").subject_kind == "batch"  # type: ignore[union-attr]

    vet = _template("14")
    cat = calc.apply_formulas(vet, {"spesies": "kucing", "berat": "4", "suhu": "39.4"})
    assert cat["dosis"] == "40" and calc.out_of_spec(vet, cat) == ["suhu"]
    assert [f.key for f in vet.fields if f.asked] == [
        "pasien", "spesies", "berat", "suhu", "keluhan", "foto",
    ]  # fmt: skip
