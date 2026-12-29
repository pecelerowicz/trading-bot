from decimal import Decimal
from fractions import Fraction
from math import ceil, floor


def round_down_to_step(value: Decimal, step: Decimal) -> Decimal:
    _require_non_negative(value, "value")
    _require_positive(step, "step")

    units = floor(Fraction(value) / Fraction(step))
    return _from_steps(units, step)


def round_up_to_step(value: Decimal, step: Decimal) -> Decimal:
    _require_non_negative(value, "value")
    _require_positive(step, "step")

    units = ceil(Fraction(value) / Fraction(step))
    return _from_steps(units, step)


def calculate_base_quantity(max_quote_quantity: Decimal, price: Decimal, step: Decimal) -> Decimal:
    _require_non_negative(max_quote_quantity, "max_quote_quantity")
    _require_positive(price, "price")
    _require_positive(step, "step")

    units = floor(Fraction(max_quote_quantity) / (Fraction(price) * Fraction(step)))
    return _from_steps(units, step)


def _from_steps(units: int, step: Decimal) -> Decimal:
    if units == 0:
        return Decimal("0")

    step_tuple = step.as_tuple()
    exponent = int(step_tuple.exponent)
    coefficient = int(Decimal((0, step_tuple.digits, 0))) * units

    # Remove insignificant fractional zeros without Decimal.normalize().
    while exponent < 0 and coefficient % 10 == 0:
        coefficient //= 10
        exponent += 1

    return Decimal((0, Decimal(coefficient).as_tuple().digits, exponent))


def _require_non_negative(value: Decimal, name: str) -> None:
    if not value.is_finite() or value < Decimal("0"):
        raise ValueError(f"{name} must be finite and non-negative")


def _require_positive(value: Decimal, name: str) -> None:
    if not value.is_finite() or value <= Decimal("0"):
        raise ValueError(f"{name} must be finite and positive")