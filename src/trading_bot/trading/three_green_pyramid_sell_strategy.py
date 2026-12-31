from decimal import Decimal

from trading_bot.models.account import AccountSnapshot
from trading_bot.models.order_state import OrderStateSnapshot
from trading_bot.models.instrument import Instrument
from trading_bot.models.kline_event import KlineEvent
from trading_bot.models.order import LimitSellIntent, MarketBuyIntent, OrderIntent
from trading_bot.models.step_record import KlineRecord
from trading_bot.trading.signal import SignalType, StrategySignal


class ThreeGreenPyramidSellStrategy:

    def __init__(self, instrument: Instrument) -> None:
        self.instrument = instrument

    def create_signal(
        self,
        kline: KlineEvent,
        klines: list[KlineEvent],
        account_snapshot: AccountSnapshot,
        order_state_snapshot: OrderStateSnapshot,
        step_records: list[KlineRecord],
    ) -> StrategySignal:
        if not self._is_active(step_records):
            if self._should_open_campaign(klines):
                return self._open_campaign(kline=kline, account_snapshot=account_snapshot)
            else:
                return StrategySignal.idle()
        else:
            if self._should_close_campaign(klines):
                return self._close_campaign(order_state_snapshot=order_state_snapshot, account_snapshot=account_snapshot)
            else:
                return StrategySignal.hold_campaign()

    def _is_active(self, step_records: list[KlineRecord]) -> bool:
        if not step_records:
            return False

        return step_records[-1].signal.signal_type in {
            SignalType.OPEN,
            SignalType.HOLD,
        }

    def _should_open_campaign(self, klines: list[KlineEvent]) -> bool:
        if len(klines) < 3:
            return False

        last_three = klines[-3:]

        return all(
            candle.close > candle.open
            for candle in last_three
        )

    def _open_campaign(
        self,
        kline: KlineEvent,
        account_snapshot: AccountSnapshot,
    ) -> StrategySignal:
        available_base = account_snapshot.get_balance(
            self.instrument.base_asset
        ).free

        if available_base <= Decimal("0"):
            return StrategySignal.idle()

        quantity_per_order = available_base / Decimal("10")
        order_intents: list[OrderIntent] = []

        for i in range(10):
            price = kline.close * (1 + i * Decimal("0.0002"))

            order_intents.append(
                LimitSellIntent(
                    max_base_quantity=quantity_per_order,
                    min_price=price,
                )
            )

        return StrategySignal.open_campaign(
            order_intents=order_intents
        )

    def _should_close_campaign(self, klines: list[KlineEvent]) -> bool:
        if len(klines) < 2:
            return False

        last_two = klines[-2:]

        return all(
            candle.close < candle.open
            for candle in last_two
        )

    def _close_campaign(
        self,
        order_state_snapshot: OrderStateSnapshot,
        account_snapshot: AccountSnapshot,
    ) -> StrategySignal:
        summary = order_state_snapshot.fill_summary()
        order_intents: list[OrderIntent] = []

        free_quote = account_snapshot.get_balance(
            self.instrument.quote_asset
        ).free

        max_quote_quantity = min(
            summary.received_quote,
            free_quote,
        )

        if max_quote_quantity > Decimal("0"):
            order_intents.append(
                MarketBuyIntent(
                    max_quote_quantity=max_quote_quantity
                )
            )

        cancel_order_ids = [
            order.order_id
            for order in order_state_snapshot.orders
            if order.status in {"NEW", "PARTIALLY_FILLED"}
        ]

        return StrategySignal.close_campaign(
            cancel_order_ids=cancel_order_ids,
            order_intents=order_intents,
        )