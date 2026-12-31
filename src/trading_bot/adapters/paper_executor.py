from dataclasses import replace
from decimal import Decimal

from trading_bot.errors import OrderCancellationRejectedError, OrderNotFoundError, OrderPlacementRejectedError
from trading_bot.models.account import AssetBalance, AccountSnapshot
from trading_bot.models.execution_rules import ExecutionRules
from trading_bot.models.instrument import Instrument
from trading_bot.models.kline_event import KlineEvent
from trading_bot.trading.debug_logger import TradingDebugLogger
from trading_bot.models.order import LimitBuyRequest, LimitSellRequest, MarketBuyRequest, MarketSellRequest, Order, OrderRequest
from trading_bot.trading.granularity import calculate_base_quantity
from trading_bot.utils.decimal_arithmetic import exact_add, exact_multiply, exact_subtract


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
        order_request: MarketBuyRequest,
        execution_price: Decimal,
    ) -> tuple[Decimal, Decimal] | None:
        base_asset = self._instrument.base_asset
        quote_asset = self._instrument.quote_asset

        base_balance = self._balances_by_asset[base_asset]
        quote_balance = self._balances_by_asset[quote_asset]

        if quote_balance.free < order_request.quote_quantity:
            return None

        quantity = calculate_base_quantity(
            order_request.quote_quantity,
            execution_price,
            self._execution_rules.market_base_step,
        )

        if quantity == Decimal("0"):
            raise OrderPlacementRejectedError("Market buy budget is below the quantity step")

        quote_quantity = exact_multiply(quantity, execution_price)

        self._balances_by_asset[base_asset] = replace(
            base_balance,
            free=exact_add(base_balance.free, quantity),
        )
        self._balances_by_asset[quote_asset] = replace(
            quote_balance,
            free=exact_subtract(quote_balance.free, quote_quantity),
        )

        return quantity, quote_quantity

    def _try_settle_market_sell(
        self,
        order_request: MarketSellRequest,
        execution_price: Decimal,
    ) -> tuple[Decimal, Decimal] | None:
        base_asset = self._instrument.base_asset
        quote_asset = self._instrument.quote_asset

        base_balance = self._balances_by_asset[base_asset]
        quote_balance = self._balances_by_asset[quote_asset]

        if base_balance.free < order_request.base_quantity:
            return None

        quote_quantity = exact_multiply(order_request.base_quantity, execution_price)

        self._balances_by_asset[base_asset] = replace(
            base_balance,
            free=exact_subtract(base_balance.free, order_request.base_quantity),
        )
        self._balances_by_asset[quote_asset] = replace(
            quote_balance,
            free=exact_add(quote_balance.free, quote_quantity),
        )

        return order_request.base_quantity, quote_quantity

    def _try_reserve_limit_buy(self, order_request: LimitBuyRequest) -> Decimal | None:
        quote_asset = self._instrument.quote_asset

        quote_balance = self._balances_by_asset[quote_asset]

        quote_quantity = exact_multiply(order_request.base_quantity, order_request.price)

        if quote_balance.free < quote_quantity:
            return None

        self._balances_by_asset[quote_asset] = replace(
            quote_balance,
            free=exact_subtract(quote_balance.free, quote_quantity),
            locked=exact_add(quote_balance.locked, quote_quantity),
        )

        return order_request.base_quantity

    def _try_reserve_limit_sell(self, order_request: LimitSellRequest) -> Decimal | None:
        base_asset = self._instrument.base_asset

        base_balance = self._balances_by_asset[base_asset]

        if base_balance.free < order_request.base_quantity:
            return None

        self._balances_by_asset[base_asset] = replace(
            base_balance,
            free=exact_subtract(base_balance.free, order_request.base_quantity),
            locked=exact_add(base_balance.locked, order_request.base_quantity),
        )

        return order_request.base_quantity

    def _settle_limit_order(self, order: Order) -> tuple[Decimal, Decimal]:
        if order.price is None:
            raise RuntimeError(f"Limit order {order.order_id} has no price")

        base_asset = self._instrument.base_asset
        quote_asset = self._instrument.quote_asset

        base_balance = self._balances_by_asset[base_asset]
        quote_balance = self._balances_by_asset[quote_asset]

        quantity = order.base_quantity
        if quantity is None:
            raise RuntimeError(f"Limit order {order.order_id} has no base quantity")

        quote_quantity = exact_multiply(quantity, order.price)

        if order.side == "BUY":
            updated_base_balance = replace(
                base_balance,
                free=exact_add(base_balance.free, quantity),
            )

            updated_quote_balance = replace(
                quote_balance,
                locked=exact_subtract(quote_balance.locked, quote_quantity),
            )

        elif order.side == "SELL":
            updated_base_balance = replace(
                base_balance,
                locked=exact_subtract(base_balance.locked, quantity),
            )

            updated_quote_balance = replace(
                quote_balance,
                free=exact_add(quote_balance.free, quote_quantity),
            )

        else:
            raise ValueError(f"Unsupported order side: {order.side}")

        self._balances_by_asset[base_asset] = updated_base_balance
        self._balances_by_asset[quote_asset] = updated_quote_balance

        return quantity, quote_quantity

    def _release_limit_order(self, order: Order) -> None:
        if order.price is None:
            raise RuntimeError(f"Limit order {order.order_id} has no price")

        base_asset = self._instrument.base_asset
        quote_asset = self._instrument.quote_asset

        base_balance = self._balances_by_asset[base_asset]
        quote_balance = self._balances_by_asset[quote_asset]

        quantity = order.base_quantity
        if quantity is None:
            raise RuntimeError(f"Limit order {order.order_id} has no base quantity")

        quote_quantity = exact_multiply(quantity, order.price)

        if order.side == "BUY":
            updated_quote_balance = replace(
                quote_balance,
                free=exact_add(quote_balance.free, quote_quantity),
                locked=exact_subtract(quote_balance.locked, quote_quantity),
            )

            self._balances_by_asset[quote_asset] = updated_quote_balance
            return

        if order.side == "SELL":
            updated_base_balance = replace(
                base_balance,
                free=exact_add(base_balance.free, quantity),
                locked=exact_subtract(base_balance.locked, quantity),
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

            quantity, quote_quantity = self._settle_limit_order(order)

            updated_order = replace(
                order,
                status="FILLED",
                filled_base_quantity=quantity,
                filled_quote_quantity=quote_quantity,
            )

            self._orders_by_id[order_id] = updated_order
            self._logger.fill_limit_order(updated_order, kline)

        self._print_balances()

    def get_execution_rules(self) -> ExecutionRules:
        return self._execution_rules

    async def place_order(self, order_request: OrderRequest) -> Order:
        order_id = str(self._next_order_id)

        if isinstance(order_request, MarketBuyRequest):
            execution_price = self._get_current_kline().close
            settlement = self._try_settle_market_buy(order_request, execution_price)

            if settlement is None:
                raise OrderPlacementRejectedError("Insufficient balance for market order")

            quantity, quote_quantity = settlement

            order = Order(
                order_id=order_id,
                side="BUY",
                order_type="MARKET",
                price=None,
                base_quantity=None,
                quote_quantity=order_request.quote_quantity,
                status="FILLED",
                filled_base_quantity=quantity,
                filled_quote_quantity=quote_quantity,
            )

        elif isinstance(order_request, MarketSellRequest):
            execution_price = self._get_current_kline().close
            settlement = self._try_settle_market_sell(order_request, execution_price)

            if settlement is None:
                raise OrderPlacementRejectedError("Insufficient balance for market order")

            quantity, quote_quantity = settlement

            order = Order(
                order_id=order_id,
                side="SELL",
                order_type="MARKET",
                price=None,
                base_quantity=order_request.base_quantity,
                quote_quantity=None,
                status="FILLED",
                filled_base_quantity=quantity,
                filled_quote_quantity=quote_quantity,
            )

        elif isinstance(order_request, LimitBuyRequest):
            quantity = self._try_reserve_limit_buy(order_request)

            if quantity is None:
                raise OrderPlacementRejectedError("Limit order was not accepted")

            order = Order(
                order_id=order_id,
                side="BUY",
                order_type="LIMIT",
                price=order_request.price,
                base_quantity=quantity,
                quote_quantity=None,
                status="NEW",
            )

        elif isinstance(order_request, LimitSellRequest):
            quantity = self._try_reserve_limit_sell(order_request)

            if quantity is None:
                raise OrderPlacementRejectedError("Limit order was not accepted")

            order = Order(
                order_id=order_id,
                side="SELL",
                order_type="LIMIT",
                price=order_request.price,
                base_quantity=quantity,
                quote_quantity=None,
                status="NEW",
            )

        else:
            raise TypeError(f"Unsupported order request: {type(order_request).__name__}")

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