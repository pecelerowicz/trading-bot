from dataclasses import dataclass
from decimal import Decimal
from typing import Literal, TypeAlias

from trading_bot.errors import InvalidOrderIntentError, InvalidOrderRequestError

OrderSide = Literal["BUY", "SELL"]
OrderType = Literal["MARKET", "LIMIT"]


@dataclass(frozen=True)
class LimitBuyIntent:
    max_quote: Decimal
    max_price: Decimal

    def __post_init__(self) -> None:
        if self.max_quote <= Decimal("0"):
            raise InvalidOrderIntentError("Maximum quote quantity must be positive")

        if self.max_price <= Decimal("0"):
            raise InvalidOrderIntentError("Maximum price must be positive")


@dataclass(frozen=True)
class LimitSellIntent:
    max_base: Decimal
    min_price: Decimal

    def __post_init__(self) -> None:
        if self.max_base <= Decimal("0"):
            raise InvalidOrderIntentError("Maximum base quantity must be positive")

        if self.min_price <= Decimal("0"):
            raise InvalidOrderIntentError("Minimum price must be positive")


@dataclass(frozen=True)
class MarketBuyIntent:
    max_quote: Decimal

    def __post_init__(self) -> None:
        if self.max_quote <= Decimal("0"):
            raise InvalidOrderIntentError("Maximum quote quantity must be positive")


@dataclass(frozen=True)
class MarketSellIntent:
    max_base: Decimal

    def __post_init__(self) -> None:
        if self.max_base <= Decimal("0"):
            raise InvalidOrderIntentError("Maximum base quantity must be positive")


OrderIntent: TypeAlias = LimitBuyIntent | LimitSellIntent | MarketBuyIntent | MarketSellIntent


@dataclass(frozen=True)
class LimitBuyRequest:
    quantity: Decimal
    price: Decimal

    def __post_init__(self) -> None:
        if not self.quantity.is_finite() or self.quantity <= Decimal("0"):
            raise InvalidOrderRequestError("Quantity must be finite and positive")

        if not self.price.is_finite() or self.price <= Decimal("0"):
            raise InvalidOrderRequestError("Price must be finite and positive")


@dataclass(frozen=True)
class LimitSellRequest:
    quantity: Decimal
    price: Decimal

    def __post_init__(self) -> None:
        if not self.quantity.is_finite() or self.quantity <= Decimal("0"):
            raise InvalidOrderRequestError("Quantity must be finite and positive")

        if not self.price.is_finite() or self.price <= Decimal("0"):
            raise InvalidOrderRequestError("Price must be finite and positive")


@dataclass(frozen=True)
class MarketBuyRequest:
    quote_quantity: Decimal

    def __post_init__(self) -> None:
        if not self.quote_quantity.is_finite() or self.quote_quantity <= Decimal("0"):
            raise InvalidOrderRequestError("Quote quantity must be finite and positive")


@dataclass(frozen=True)
class MarketSellRequest:
    quantity: Decimal

    def __post_init__(self) -> None:
        if not self.quantity.is_finite() or self.quantity <= Decimal("0"):
            raise InvalidOrderRequestError("Quantity must be finite and positive")


OrderRequest: TypeAlias = LimitBuyRequest | LimitSellRequest | MarketBuyRequest | MarketSellRequest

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