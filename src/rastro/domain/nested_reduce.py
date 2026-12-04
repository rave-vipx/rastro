"""Filter (``where``) and reduce nested items after extraction; pure and bounded."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from decimal import Decimal, InvalidOperation
from typing import Literal

from rastro.domain.json import MISSING

Scalar = str | int | float | bool | None
Reduce = Literal["first", "min", "max", "count"]
NUMBER = re.compile(r"-?\d+(\.\d+)?")

__all__ = ["Reduce", "Scalar", "filter_items", "reduce_values"]


def _same(left: object, right: Scalar) -> bool:
    if left is MISSING or isinstance(left, bool) != isinstance(right, bool):
        return False
    return type(left) in (str, int, float, bool, type(None)) and left == right


def filter_items[T](
    items: Sequence[T], where: dict[str, Scalar], read: Callable[[T, str], object]
) -> list[T]:
    """Items whose every ``where`` member equals its value exactly (a missing one never does)."""
    return [i for i in items if all(_same(read(i, k), v) for k, v in where.items())]


def _number(value: object) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | float):
        return Decimal(str(value))
    if isinstance(value, str) and NUMBER.fullmatch(value):
        try:
            return Decimal(value)
        except InvalidOperation:  # pragma: no cover - the pattern guarantees a decimal
            return None
    return None


def reduce_values(values: list[object], how: Reduce) -> tuple[object, bool]:
    """Return ``(result, valid)``; result is ``MISSING`` when empty (count gives 0).

    ``valid`` is False when min/max met a non-numeric value (the field is then missing).
    """
    if how == "count":
        return len(values), True
    if not values:
        return MISSING, True
    if how == "first":
        return values[0], True
    numbers = [_number(v) for v in values]
    if any(n is None for n in numbers):
        return MISSING, False
    pick = min if how == "min" else max
    best = pick(range(len(values)), key=lambda i: numbers[i])  # type: ignore[arg-type,return-value]
    return values[best], True
