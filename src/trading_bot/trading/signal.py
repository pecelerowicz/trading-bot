from dataclasses import dataclass
from enum import Enum

from trading_bot.models.order import MarketBuyIntent, MarketSellIntent, Order, OrderIntent


class SignalType(Enum):
    IDLE = "IDLE"
    OPEN = "OPEN"
    HOLD = "HOLD"
    CLOSE = "CLOSE"


@dataclass(frozen=True)
class StrategySignal:
    signal_type: SignalType
    orders_to_cancel: list[Order]
    order_intents: list[OrderIntent]

    def __post_init__(self) -> None:
        if self.signal_type in {SignalType.IDLE, SignalType.HOLD}:
            if self.orders_to_cancel or self.order_intents:
                raise ValueError(
                    f"{self.signal_type.value} signal cannot contain order operations"
                )

        if self.signal_type == SignalType.OPEN and self.orders_to_cancel:
            raise ValueError("Open signal cannot cancel orders")

        if self.signal_type == SignalType.CLOSE and any(
            not isinstance(order_intent, (MarketBuyIntent, MarketSellIntent))
            for order_intent in self.order_intents
        ):
            raise ValueError("Close signal supports only MARKET orders")

    @classmethod
    def idle(cls) -> "StrategySignal":
        return cls(
            signal_type=SignalType.IDLE,
            orders_to_cancel=[],
            order_intents=[],
        )

    @classmethod
    def open_campaign(
        cls,
        order_intents: list[OrderIntent],
    ) -> "StrategySignal":
        return cls(
            signal_type=SignalType.OPEN,
            orders_to_cancel=[],
            order_intents=order_intents,
        )

    @classmethod
    def hold_campaign(cls) -> "StrategySignal":
        return cls(
            signal_type=SignalType.HOLD,
            orders_to_cancel=[],
            order_intents=[],
        )

    @classmethod
    def close_campaign(
        cls,
        orders_to_cancel: list[Order],
        order_intents: list[OrderIntent],
    ) -> "StrategySignal":
        return cls(
            signal_type=SignalType.CLOSE,
            orders_to_cancel=orders_to_cancel,
            order_intents=order_intents,
        )