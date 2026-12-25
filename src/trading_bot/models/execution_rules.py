from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class ExecutionRules:
    limit_base_step: Decimal
    market_base_step: Decimal
    market_quote_step: Decimal
    price_tick: Decimal

    def __post_init__(self) -> None:
        for name, value in (
            ("limit_base_step", self.limit_base_step),
            ("market_base_step", self.market_base_step),
            ("market_quote_step", self.market_quote_step),
            ("price_tick", self.price_tick),
        ):
            if not value.is_finite() or value <= Decimal("0"):
                raise ValueError(f"{name} must be finite and positive")