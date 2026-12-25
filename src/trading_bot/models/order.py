from dataclasses import dataclass
from decimal import Decimal
from typing import Literal, TypeAlias

from trading_bot.errors import InvalidOrderRequestError

OrderSide = Literal["BUY", "SELL"]
OrderType = Literal["MARKET", "LIMIT"]


@dataclass(frozen=True)
class LimitBuy:
    max_quote: Decimal
    max_price: Decimal

    def __post_init__(self) -> None:
        if self.max_quote <= Decimal("0"):
            raise InvalidOrderRequestError("Maximum quote quantity must be positive")

        if self.max_price <= Decimal("0"):
            raise InvalidOrderRequestError("Maximum price must be positive")


@dataclass(frozen=True)
class LimitSell:
    max_base: Decimal
    min_price: Decimal

    def __post_init__(self) -> None:
        if self.max_base <= Decimal("0"):
            raise InvalidOrderRequestError("Maximum base quantity must be positive")

        if self.min_price <= Decimal("0"):
            raise InvalidOrderRequestError("Minimum price must be positive")


@dataclass(frozen=True)
class MarketBuy:
    max_quote: Decimal

    def __post_init__(self) -> None:
        if self.max_quote <= Decimal("0"):
            raise InvalidOrderRequestError("Maximum quote quantity must be positive")


@dataclass(frozen=True)
class MarketSell:
    max_base: Decimal

    def __post_init__(self) -> None:
        if self.max_base <= Decimal("0"):
            raise InvalidOrderRequestError("Maximum base quantity must be positive")


OrderRequest: TypeAlias = LimitBuy | LimitSell | MarketBuy | MarketSell

OrderStatus = Literal["NEW", "PARTIALLY_FILLED", "FILLED", "CANCELED", "VENUE_EXPIRED"]


@dataclass(frozen=True)
class Order:
    order_id: str
    side: OrderSide
    order_type: OrderType
    quantity: Decimal
    price: Decimal | None
    status: OrderStatus
    filled_quantity: Decimal = Decimal("0.0")
    average_fill_price: Decimal | None = None