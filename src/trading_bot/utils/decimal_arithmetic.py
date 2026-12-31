from decimal import Decimal


def exact_add(left: Decimal, right: Decimal) -> Decimal:
    left_coefficient, left_exponent = _to_coefficient(left)
    right_coefficient, right_exponent = _to_coefficient(right)

    exponent = min(left_exponent, right_exponent)
    coefficient = (
        left_coefficient * 10 ** (left_exponent - exponent)
        + right_coefficient * 10 ** (right_exponent - exponent)
    )

    return _from_coefficient(coefficient, exponent)


def exact_subtract(left: Decimal, right: Decimal) -> Decimal:
    return exact_add(left, right.copy_negate())


def exact_multiply(left: Decimal, right: Decimal) -> Decimal:
    left_coefficient, left_exponent = _to_coefficient(left)
    right_coefficient, right_exponent = _to_coefficient(right)

    return _from_coefficient(
        left_coefficient * right_coefficient,
        left_exponent + right_exponent,
    )


def _to_coefficient(value: Decimal) -> tuple[int, int]:
    if not value.is_finite():
        raise ValueError("Value must be finite")

    value_tuple = value.as_tuple()
    coefficient = int(Decimal((0, value_tuple.digits, 0)))

    if value_tuple.sign:
        coefficient = -coefficient

    return coefficient, int(value_tuple.exponent)


def _from_coefficient(coefficient: int, exponent: int) -> Decimal:
    coefficient_tuple = Decimal(coefficient).as_tuple()
    return Decimal((coefficient_tuple.sign, coefficient_tuple.digits, exponent))