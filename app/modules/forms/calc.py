"""Field arithmetic shared by the bot and the reports (roadmap: fitur umum, Fase 1).

- Computed fields (`formula`): `berat * 0.1`, `(panen - susut) / panen * 100`. Only numbers,
  keys of number fields placed before it, `+ - * /` and parentheses; parsed here, never `eval`.
- Specification limits (`spec_low`/`spec_high`, optionally per option of a choice field with
  `spec_by`): a value outside is kept but sends the report to review (`out_of_spec:<key>`).

Pure functions over a FormDefinition and an answers dict (numbers as decimal strings).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, DivisionByZero, InvalidOperation
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.modules.forms.schemas import FieldDefinition, FormDefinition

_TOKEN = re.compile(r"\s*(?:(\d+(?:[.,]\d+)?)|([a-z][a-z0-9_]*)|(.))")
_PLACES = Decimal("0.0001")


class FormulaError(ValueError):
    """Why a formula cannot be read: `invalid` (syntax) or `unknown:<key>`."""


@dataclass(frozen=True)
class _Num:
    value: Decimal


@dataclass(frozen=True)
class _Ref:
    key: str


@dataclass(frozen=True)
class _Op:
    op: str
    left: Any
    right: Any


@dataclass(frozen=True)
class _Neg:
    inner: Any


def _tokens(text: str) -> list[str | Decimal]:
    out: list[str | Decimal] = []
    pos = 0
    text = text.strip()
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if m is None:
            raise FormulaError("invalid")
        number, name, other = m.groups()
        if number is not None:
            out.append(Decimal(number.replace(",", ".")))
        elif name is not None:
            out.append(name)
        elif other is not None and other in "+-*/()":
            out.append(other)
        elif other is not None and other.strip():
            raise FormulaError("invalid")
        pos = m.end()
    return out


class _Parser:
    """expr := term (('+'|'-') term)*; term := unary (('*'|'/') unary)*;
    unary := '-' unary | atom; atom := number | key | '(' expr ')'."""

    def __init__(self, tokens: list[str | Decimal]):
        self.tokens = tokens
        self.i = 0

    def _peek(self) -> str | Decimal | None:
        return self.tokens[self.i] if self.i < len(self.tokens) else None

    def _take(self) -> str | Decimal:
        token = self._peek()
        if token is None:
            raise FormulaError("invalid")
        self.i += 1
        return token

    def parse(self) -> Any:
        if not self.tokens:
            raise FormulaError("invalid")
        tree = self._expr()
        if self._peek() is not None:
            raise FormulaError("invalid")
        return tree

    def _expr(self) -> Any:
        node = self._term()
        while self._peek() in ("+", "-"):
            op = self._take()
            node = _Op(str(op), node, self._term())
        return node

    def _term(self) -> Any:
        node = self._unary()
        while self._peek() in ("*", "/"):
            op = self._take()
            node = _Op(str(op), node, self._unary())
        return node

    def _unary(self) -> Any:
        if self._peek() == "-":
            self._take()
            return _Neg(self._unary())
        return self._atom()

    def _atom(self) -> Any:
        token = self._take()
        if isinstance(token, Decimal):
            return _Num(token)
        if token == "(":
            node = self._expr()
            if self._take() != ")":
                raise FormulaError("invalid")
            return node
        if token in "+-*/)":
            raise FormulaError("invalid")
        return _Ref(token)


def parse_formula(text: str) -> Any:
    return _Parser(_tokens(text)).parse()


def formula_keys(text: str) -> list[str]:
    """Field keys a formula reads, in order; raises FormulaError when it cannot be read."""
    keys: list[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, _Ref) and node.key not in keys:
            keys.append(node.key)
        elif isinstance(node, _Op):
            walk(node.left)
            walk(node.right)
        elif isinstance(node, _Neg):
            walk(node.inner)

    walk(parse_formula(text))
    return keys


def _number(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def _evaluate(node: Any, answers: dict[str, Any]) -> Decimal | None:
    if isinstance(node, _Num):
        return node.value
    if isinstance(node, _Ref):
        return _number(answers.get(node.key))
    if isinstance(node, _Neg):
        inner = _evaluate(node.inner, answers)
        return None if inner is None else -inner
    left, right = _evaluate(node.left, answers), _evaluate(node.right, answers)
    if left is None or right is None:
        return None
    try:
        if node.op == "+":
            return left + right
        if node.op == "-":
            return left - right
        if node.op == "*":
            return left * right
        return left / right
    except DivisionByZero, InvalidOperation:
        return None


def compute(formula: str, answers: dict[str, Any]) -> str | None:
    """The formula's value as a stored number (decimal string, at most 4 places), or None when
    an input is missing or the result is undefined (division by zero)."""
    try:
        value = _evaluate(parse_formula(formula), answers)
    except FormulaError:
        return None
    if value is None:
        return None
    text = format(value.quantize(_PLACES).normalize(), "f")
    return "0" if text in ("-0", "") else text


def apply_formulas(definition: FormDefinition, answers: dict[str, Any]) -> dict[str, Any]:
    """`answers` with every computed field (re)set, in field order (a formula only reads the
    fields before it, so one pass is enough)."""
    out = dict(answers)
    for f in definition.fields:
        if f.formula:
            out[f.key] = compute(f.formula, out)
    return out


def spec_range(f: FieldDefinition, answers: dict[str, Any]) -> tuple[float | None, float | None]:
    """The limits that apply to this answer: the range for the chosen option of `spec_by`
    when there is one, else `spec_low`/`spec_high`."""
    if f.spec_by is not None:
        chosen = answers.get(f.spec_by.field)
        for r in f.spec_by.ranges:
            if r.option == chosen:
                return r.low, r.high
    return f.spec_low, f.spec_high


def out_of_spec(definition: FormDefinition, answers: dict[str, Any]) -> list[str]:
    """Keys of number answers outside their limits, in field order."""
    keys: list[str] = []
    for f in definition.fields:
        if f.type != "number":
            continue
        value = _number(answers.get(f.key))
        if value is None:
            continue
        low, high = spec_range(f, answers)
        if (low is not None and value < Decimal(str(low))) or (
            high is not None and value > Decimal(str(high))
        ):
            keys.append(f.key)
    return keys


def missing_human(definition: FormDefinition, answers: dict[str, Any]) -> list[str]:
    """Keys of fields only a person may fill (`human_only`) that are still empty."""
    return [
        f.key for f in definition.fields if f.human_only and answers.get(f.key) in (None, "", [])
    ]
