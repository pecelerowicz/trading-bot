from dataclasses import replace
from decimal import Decimal

from trading_bot.errors import OrderCancellationRejectedError, OrderNotFoundError, OrderPlacementRejectedError
from trading_bot.models.account import AssetBalance, AccountSnapshot
from trading_bot.models.execution_rules import ExecutionRules
from trading_bot.models.instrument import Instrument
from trading_bot.models.kline_event import KlineEvent
from trading_bot.trading.debug_logger import TradingDebugLogger
from trading_bot.models.order import LimitBuyIntent, LimitSellIntent, MarketBuyIntent, MarketSellIntent, Order, OrderIntent


# TODO: Extract account settlement if fees, partial fills, or multiple instruments make this class grow further.
class PaperExecutor:
    def __init__(self, logger: TradingDebugLogger, instrument: Instrument, initial_account: AccountSnapshot,
                 execution_rules: ExecutionRules) -> None:
        self._next_order_id = 1
        self._logger = logger
        self._instrument = instrument
        self._execution_rules = execution_rules
        self._current_kline: KlineEvent | None = None
        self._orders_by_id: dict[str, Order] = {}
        self._balances_by_asset: dict[str, AssetBalance] = {
            balance.asset: balance
            for balance in initial_account.balances
        }

    # TODO: Replace temporary balance printing with configurable logging.
    def _print_balances(self) -> None:
        print("ACCOUNT")

        for asset in sorted(self._balances_by_asset):
            balance = self._balances_by_asset[asset]

            print(
                f"  {asset}: "
                f"free={balance.free} | "
                f"locked={balance.locked} | "
                f"total={balance.total}"
            )

    def _get_current_kline(self) -> KlineEvent:
        if self._current_kline is None:
            raise RuntimeError("PaperExecutor has not received a kline yet")

        return self._current_kline

    def _try_settle_market_buy(
        self,
        order_intent: MarketBuyIntent,
        execution_price: Decimal,
    ) -> Decimal | None:
        base_asset = self._instrument.base_asset
        quote_asset = self._instrument.quote_asset

        base_balance = self._balances_by_asset[base_asset]
        quote_balance = self._balances_by_asset[quote_asset]

        if quote_balance.free < order_intent.max_quote_quantity:
            return None

        quantity = order_intent.max_quote_quantity / execution_price

        self._balances_by_asset[base_asset] = replace(
            base_balance,
            free=base_balance.free + quantity,
        )
        self._balances_by_asset[quote_asset] = replace(
            quote_balance,
            free=quote_balance.free - order_intent.max_quote_quantity,
        )

        return quantity

    def _try_settle_market_sell(
        self,
        order_intent: MarketSellIntent,
        execution_price: Decimal,
    ) -> Decimal | None:
        base_asset = self._instrument.base_asset
        quote_asset = self._instrument.quote_asset

        base_balance = self._balances_by_asset[base_asset]
        quote_balance = self._balances_by_asset[quote_asset]

        if base_balance.free < order_intent.max_base_quantity:
            return None

        quote_quantity = order_intent.max_base_quantity * execution_price

        self._balances_by_asset[base_asset] = replace(
            base_balance,
            free=base_balance.free - order_intent.max_base_quantity,
        )
        self._balances_by_asset[quote_asset] = replace(
            quote_balance,
            free=quote_balance.free + quote_quantity,
        )

        return order_intent.max_base_quantity

    def _try_reserve_limit_buy(self, order_intent: LimitBuyIntent) -> Decimal | None:
        quote_asset = self._instrument.quote_asset

        quote_balance = self._balances_by_asset[quote_asset]

        if quote_balance.free < order_intent.max_quote_quantity:
            return None

        quantity = order_intent.max_quote_quantity / order_intent.max_price

        self._balances_by_asset[quote_asset] = replace(
            quote_balance,
            free=quote_balance.free - order_intent.max_quote_quantity,
            locked=quote_balance.locked + order_intent.max_quote_quantity,
        )

        return quantity

    def _try_reserve_limit_sell(self, order_intent: LimitSellIntent) -> Decimal | None:
        base_asset = self._instrument.base_asset

        base_balance = self._balances_by_asset[base_asset]

        if base_balance.free < order_intent.max_base_quantity:
            return None

        self._balances_by_asset[base_asset] = replace(
            base_balance,
            free=base_balance.free - order_intent.max_base_quantity,
            locked=base_balance.locked + order_intent.max_base_quantity,
        )

        return order_intent.max_base_quantity

    def _settle_limit_order(self, order: Order) -> None:
        if order.price is None:
            raise RuntimeError(f"Limit order {order.order_id} has no price")

        base_asset = self._instrument.base_asset
        quote_asset = self._instrument.quote_asset

        base_balance = self._balances_by_asset[base_asset]
        quote_balance = self._balances_by_asset[quote_asset]

        quantity = order.quantity
        quote_quantity = quantity * order.price

        if order.side == "BUY":
            updated_base_balance = replace(
                base_balance,
                free=base_balance.free + quantity,
            )

            updated_quote_balance = replace(
                quote_balance,
                locked=quote_balance.locked - quote_quantity,
            )

        elif order.side == "SELL":
            updated_base_balance = replace(
                base_balance,
                locked=base_balance.locked - quantity,
            )

            updated_quote_balance = replace(
                quote_balance,
                free=quote_balance.free + quote_quantity,
            )

        else:
            raise ValueError(f"Unsupported order side: {order.side}")

        self._balances_by_asset[base_asset] = updated_base_balance
        self._balances_by_asset[quote_asset] = updated_quote_balance

    def _release_limit_order(self, order: Order) -> None:
        if order.price is None:
            raise RuntimeError(f"Limit order {order.order_id} has no price")

        base_asset = self._instrument.base_asset
        quote_asset = self._instrument.quote_asset

        base_balance = self._balances_by_asset[base_asset]
        quote_balance = self._balances_by_asset[quote_asset]

        quantity = order.quantity
        quote_quantity = quantity * order.price

        if order.side == "BUY":
            updated_quote_balance = replace(
                quote_balance,
                free=quote_balance.free + quote_quantity,
                locked=quote_balance.locked - quote_quantity,
            )

            self._balances_by_asset[quote_asset] = updated_quote_balance
            return

        if order.side == "SELL":
            updated_base_balance = replace(
                base_balance,
                free=base_balance.free + quantity,
                locked=base_balance.locked - quantity,
            )

            self._balances_by_asset[base_asset] = updated_base_balance
            return

        raise ValueError(f"Unsupported order side: {order.side}")

    async def update_executor(self, kline: KlineEvent) -> None:
        self._current_kline = kline

        for order_id, order in tuple(self._orders_by_id.items()):
            # TODO: Add proper partial-fill settlement before handling PARTIALLY_FILLED orders.
            if order.status != "NEW":
                continue

            if order.order_type != "LIMIT" or order.price is None:
                continue

            buy_filled = order.side == "BUY" and kline.low <= order.price
            sell_filled = order.side == "SELL" and kline.high >= order.price

            if not (buy_filled or sell_filled):
                continue

            self._settle_limit_order(order)

            updated_order = replace(
                order,
                status="FILLED",
                filled_quantity=order.quantity,
                average_fill_price=order.price,
            )

            self._orders_by_id[order_id] = updated_order
            self._logger.fill_limit_order(updated_order, kline)

        self._print_balances()

    def get_execution_rules(self) -> ExecutionRules:
        return self._execution_rules

    async def place_order(self, order_intent: OrderIntent) -> Order:
        order_id = str(self._next_order_id)

        if isinstance(order_intent, MarketBuyIntent):
            execution_price = self._get_current_kline().close
            quantity = self._try_settle_market_buy(order_intent, execution_price)

            if quantity is None:
                raise OrderPlacementRejectedError("Insufficient balance for market order")

            order = Order(
                order_id=order_id,
                side="BUY",
                order_type="MARKET",
                quantity=quantity,
                price=None,
                status="FILLED",
                filled_quantity=quantity,
                average_fill_price=execution_price,
            )

        elif isinstance(order_intent, MarketSellIntent):
            execution_price = self._get_current_kline().close
            quantity = self._try_settle_market_sell(order_intent, execution_price)

            if quantity is None:
                raise OrderPlacementRejectedError("Insufficient balance for market order")

            order = Order(
                order_id=order_id,
                side="SELL",
                order_type="MARKET",
                quantity=quantity,
                price=None,
                status="FILLED",
                filled_quantity=quantity,
                average_fill_price=execution_price,
            )

        elif isinstance(order_intent, LimitBuyIntent):
            quantity = self._try_reserve_limit_buy(order_intent)

            if quantity is None:
                raise OrderPlacementRejectedError("Limit order was not accepted")

            order = Order(
                order_id=order_id,
                side="BUY",
                order_type="LIMIT",
                quantity=quantity,
                price=order_intent.max_price,
                status="NEW",
                filled_quantity=Decimal("0.0"),
                average_fill_price=None,
            )

        elif isinstance(order_intent, LimitSellIntent):
            quantity = self._try_reserve_limit_sell(order_intent)

            if quantity is None:
                raise OrderPlacementRejectedError("Limit order was not accepted")

            order = Order(
                order_id=order_id,
                side="SELL",
                order_type="LIMIT",
                quantity=quantity,
                price=order_intent.min_price,
                status="NEW",
                filled_quantity=Decimal("0.0"),
                average_fill_price=None,
            )

        else:
            raise TypeError(f"Unsupported order intent: {type(order_intent).__name__}")

        self._next_order_id += 1
        self._orders_by_id[order_id] = order
        return order

    async def cancel_order(self, order_id: str) -> Order:
        try:
            stored_order = self._orders_by_id[order_id]
        except KeyError as error:
            raise OrderNotFoundError(f"Unknown paper order: {order_id}") from error

        if stored_order.status in {"FILLED", "CANCELED", "VENUE_EXPIRED"}:
            raise OrderCancellationRejectedError(
                f"Cannot cancel order #{order_id} with status {stored_order.status}"
            )

        if stored_order.status == "PARTIALLY_FILLED":
            raise OrderCancellationRejectedError(
                f"PaperExecutor does not support canceling partially filled order #{order_id}"
            )

        if stored_order.order_type != "LIMIT":
            raise RuntimeError(
                f"Unexpected NEW {stored_order.order_type} order: {order_id}"
            )

        self._release_limit_order(stored_order)

        updated_order = replace(
            stored_order,
            status="CANCELED",
        )

        self._orders_by_id[order_id] = updated_order
        return updated_order

    async def get_order(self, order_id: str) -> Order:
        try:
            return self._orders_by_id[order_id]
        except KeyError as error:
            raise OrderNotFoundError(f"Unknown paper order: {order_id}") from error

    async def get_account_snapshot(self) -> AccountSnapshot:
        return AccountSnapshot(
            balances=tuple(
                self._balances_by_asset[asset]
                for asset in sorted(self._balances_by_asset)
            )
        )