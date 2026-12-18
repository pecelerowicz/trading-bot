from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from trading_bot.errors import InvalidOrderRequestError

OrderSide = Literal["BUY", "SELL"]
OrderType = Literal["MARKET", "LIMIT"]
QuantityAsset = Literal["BASE", "QUOTE"]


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


@dataclass(frozen=True)
class OrderRequest:
    side: OrderSide
    order_type: OrderType
    quantity: Decimal
    price: Decimal | None = None
    quantity_asset: QuantityAsset = "BASE"

    @classmethod
    def limit_buy(cls, max_quote: Decimal, max_price: Decimal) -> "OrderRequest":
        return cls(
            side="BUY",
            order_type="LIMIT",
            quantity=max_quote,
            price=max_price,
            quantity_asset="QUOTE",
        )

    @classmethod
    def limit_sell(cls, max_base: Decimal, min_price: Decimal) -> "OrderRequest":
        return cls(
            side="SELL",
            order_type="LIMIT",
            quantity=max_base,
            price=min_price,
            quantity_asset="BASE",
        )

    @classmethod
    def market_buy(cls, max_quote: Decimal) -> "OrderRequest":
        return cls(
            side="BUY",
            order_type="MARKET",
            quantity=max_quote,
            quantity_asset="QUOTE",
        )

    @classmethod
    def market_sell(cls, max_base: Decimal) -> "OrderRequest":
        return cls(
            side="SELL",
            order_type="MARKET",
            quantity=max_base,
            quantity_asset="BASE",
        )

    def __post_init__(self) -> None:
        if self.side not in {"BUY", "SELL"}:
            raise InvalidOrderRequestError(f"Unsupported order side: {self.side}")

        if self.order_type not in {"MARKET", "LIMIT"}:
            raise InvalidOrderRequestError(f"Unsupported order type: {self.order_type}")

        if self.quantity <= Decimal("0"):
            raise InvalidOrderRequestError("Order quantity must be positive")

        if self.quantity_asset not in {"BASE", "QUOTE"}:
            raise InvalidOrderRequestError(
                f"Unsupported quantity asset: {self.quantity_asset}"
            )

        if self.order_type == "MARKET":
            if self.price is not None:
                raise InvalidOrderRequestError("Market order must not define a price")
            return

        if self.price is None:
            raise InvalidOrderRequestError("Limit order requires a price")

        if self.price <= Decimal("0"):
            raise InvalidOrderRequestError("Limit order price must be positive")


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