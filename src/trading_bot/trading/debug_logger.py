from decimal import Decimal

from trading_bot.models.execution import Execution
from trading_bot.models.kline_event import KlineEvent
from trading_bot.models.order import LimitBuyIntent, LimitSellIntent, MarketBuyIntent, MarketSellIntent, Order, OrderIntent


class TradingDebugLogger:
    INDENT = "    "

    def candle(self, kline: KlineEvent) -> None:
        if abs(kline.close - kline.open) < Decimal("0.0001"):
            color = "⚪ DOJI"
        elif kline.close > kline.open:
            color = "🟢 GREEN"
        else:
            color = "🔴 RED"

        price_change_pct = (
            (kline.close - kline.open) / kline.open * 100
            if kline.open != 0
            else 0
        )

        self._blank_line()
        self._print(
            "CANDLE",
            f"{kline.open_time.strftime('%Y-%m-%d %H:%M')} | "
            f"{color} | "
            f"O:{kline.open:.4f} H:{kline.high:.4f} "
            f"L:{kline.low:.4f} C:{kline.close:.4f} | "
            f"Change: {price_change_pct:+.3f}% | "
            f"Vol: {kline.volume:,.0f}",
        )

    def signal(self, signal_name: str) -> None:
        self._print("SIGNAL", signal_name, indent=1)

    def execution(self, execution: Execution, kline: KlineEvent) -> None:
        canceled_orders = [
            cancellation.order
            for cancellation in execution.cancellations
            if cancellation.status == "SUCCESS"
            and cancellation.order is not None
        ]

        placed_orders = [
            placement.order
            for placement in execution.placements
            if placement.status == "SUCCESS"
            and placement.order is not None
        ]

        self.canceled_orders(canceled_orders)
        self.placed_orders(placed_orders)

        for order in placed_orders:
            if order.status == "FILLED" and order.order_type == "MARKET":
                self.fill_market_order(order, kline)

        for cancellation in execution.cancellations:
            if cancellation.status == "SUCCESS":
                continue

            message = (
                f"Cancel order #{cancellation.order_id}: "
                f"{cancellation.status}"
            )

            if cancellation.order is not None:
                message += (
                    f" | {self._compact_order(cancellation.order)}"
                )

            self.order(message)

        for placement in execution.placements:
            if placement.status == "SUCCESS":
                continue

            label, details = self._order_intent_log_parts(placement.order_intent)
            message = f"Place {label}: {placement.status} | {details}"

            if placement.order is not None:
                message += (
                    f" | {self._compact_order(placement.order)}"
                )

            if placement.error_message is not None:
                message += f" | error={placement.error_message}"

            self.order(message)

    def campaign(self, message: str) -> None:
        self._print("CAMPAIGN", message, indent=1)

    def order(self, message: str) -> None:
        self._print("ORDER", message, indent=2)

    def fill(self, message: str) -> None:
        self._print("FILL", message, indent=3)

    def place_order(
        self,
        order_id: str,
        order_intent: OrderIntent,
    ) -> None:
        label, details = self._order_intent_log_parts(order_intent)

        self.order(
            f"Placing order #{order_id}: "
            f"{label} | {details}"
        )

    def placed_orders(self, orders: list[Order]) -> None:
        if not orders:
            return

        compact_orders = [
            self._compact_order(order)
            for order in orders
        ]

        self.order(
            f"Placed {len(orders)} order(s): "
            + " || ".join(compact_orders)
        )

    def canceled_orders(self, orders: list[Order]) -> None:
        if not orders:
            return

        compact_orders = [
            self._compact_order(order)
            for order in orders
        ]

        self.order(
            f"Canceled {len(orders)} order(s): "
            + " || ".join(compact_orders)
        )

    def _order_intent_log_parts(self, order_intent: OrderIntent) -> tuple[str, str]:
        if isinstance(order_intent, LimitBuyIntent):
            return (
                "BUY LIMIT",
                f"max_quote_quantity={order_intent.max_quote_quantity} | max_price={order_intent.max_price:.4f}",
            )

        if isinstance(order_intent, LimitSellIntent):
            return (
                "SELL LIMIT",
                f"max_base_quantity={order_intent.max_base_quantity} | min_price={order_intent.min_price:.4f}",
            )

        if isinstance(order_intent, MarketBuyIntent):
            return "BUY MARKET", f"max_quote_quantity={order_intent.max_quote_quantity}"

        if isinstance(order_intent, MarketSellIntent):
            return "SELL MARKET", f"max_base_quantity={order_intent.max_base_quantity}"

        raise TypeError(f"Unsupported order intent: {type(order_intent).__name__}")

    def _compact_order(self, order: Order) -> str:
        order_type = (
            "MKT"
            if order.order_type == "MARKET"
            else "LMT"
        )

        price = (
            f"{order.price:.4f}"
            if order.price is not None
            else (
                f"{order.average_fill_price:.4f}"
                if order.average_fill_price is not None
                else "MKT"
            )
        )

        quantity = (
            f"q_base={order.base_quantity}"
            if order.base_quantity is not None
            else f"q_quote={order.quote_quantity}"
        )

        return (
            f"#{order.order_id} "
            f"{order.side} {order_type} "
            f"{quantity} "
            f"p={price} "
            f"[{order.status}]"
        )

    def cancel_order(self, order: Order) -> None:
        self.order(
            f"Canceled order #{order.order_id}: "
            f"{order.side} {order.order_type}"
        )

    def fill_market_order(
        self,
        order: Order,
        kline: KlineEvent,
    ) -> None:
        price = (
            f"{order.average_fill_price:.4f}"
            if order.average_fill_price is not None
            else "-"
        )

        self.fill(
            f"Market order filled: "
            f"#{order.order_id} | "
            f"{order.side} {order.filled_base_quantity} BASE @ {price} | "
            f"filled_quote={order.filled_quote_quantity} | "
            f"kline={kline.open_time.strftime('%H:%M')}"
        )

    def fill_limit_order(
        self,
        order: Order,
        kline: KlineEvent,
    ) -> None:
        price = (
            f"{order.average_fill_price:.4f}"
            if order.average_fill_price is not None
            else "-"
        )

        self.fill(
            f"Limit order filled: "
            f"#{order.order_id} | "
            f"{order.side} {order.filled_base_quantity} BASE @ {price} | "
            f"filled_quote={order.filled_quote_quantity} | "
            f"kline={kline.open_time.strftime('%H:%M')} | "
            f"high={kline.high:.4f} | "
            f"low={kline.low:.4f}"
        )

    def _print(
        self,
        tag: str,
        message: str,
        indent: int = 0,
    ) -> None:
        print(
            f"{self.INDENT * indent}"
            f"[{tag:<6}] {message}"
        )

    def _detail(
        self,
        message: str,
        indent: int = 2,
    ) -> None:
        print(
            f"{self.INDENT * indent}{message}"
        )

    def _blank_line(self) -> None:
        print()