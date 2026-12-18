from dataclasses import replace
from decimal import Decimal

from trading_bot.errors import OrderCancellationRejectedError, OrderNotFoundError, OrderPlacementRejectedError
from trading_bot.models.account import AssetBalance, AccountSnapshot
from trading_bot.models.instrument import Instrument
from trading_bot.models.kline_event import KlineEvent
from trading_bot.trading.debug_logger import TradingDebugLogger
from trading_bot.models.order import Order, OrderRequest


# TODO: Extract account settlement if fees, partial fills, or multiple instruments make this class grow further.
class PaperExecutor:
    def __init__(self, logger: TradingDebugLogger, instrument: Instrument, initial_account: AccountSnapshot) -> None:
        self._next_order_id = 1
        self._logger = logger
        self._instrument = instrument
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

    def _try_settle_market_order(
        self,
        order_request: OrderRequest,
        execution_price: Decimal,
    ) -> Decimal | None:
        base_asset = self._instrument.base_asset
        quote_asset = self._instrument.quote_asset

        base_balance = self._balances_by_asset[base_asset]
        quote_balance = self._balances_by_asset[quote_asset]

        if order_request.quantity_asset == "QUOTE":
            quote_quantity = order_request.quantity
            quantity = quote_quantity / execution_price
        else:
            quantity = order_request.quantity
            quote_quantity = quantity * execution_price

        if order_request.side == "BUY":
            if quote_balance.free < quote_quantity:
                return None

            updated_base_balance = replace(
                base_balance,
                free=base_balance.free + quantity,
            )

            updated_quote_balance = replace(
                quote_balance,
                free=quote_balance.free - quote_quantity,
            )

        elif order_request.side == "SELL":
            if base_balance.free < quantity:
                return None

            updated_base_balance = replace(
                base_balance,
                free=base_balance.free - quantity,
            )

            updated_quote_balance = replace(
                quote_balance,
                free=quote_balance.free + quote_quantity,
            )

        else:
            raise ValueError(f"Unsupported order side: {order_request.side}")

        self._balances_by_asset[base_asset] = updated_base_balance
        self._balances_by_asset[quote_asset] = updated_quote_balance

        return quantity

    def _try_reserve_limit_order(self, order_request: OrderRequest) -> Decimal | None:
        if order_request.price is None:
            raise RuntimeError("Limit order request has no price")

        base_asset = self._instrument.base_asset
        quote_asset = self._instrument.quote_asset

        base_balance = self._balances_by_asset[base_asset]
        quote_balance = self._balances_by_asset[quote_asset]

        if order_request.quantity_asset == "QUOTE":
            quote_quantity = order_request.quantity
            quantity = quote_quantity / order_request.price
        else:
            quantity = order_request.quantity
            quote_quantity = quantity * order_request.price

        if order_request.side == "BUY":
            if quote_balance.free < quote_quantity:
                return None

            updated_quote_balance = replace(
                quote_balance,
                free=quote_balance.free - quote_quantity,
                locked=quote_balance.locked + quote_quantity,
            )

            self._balances_by_asset[quote_asset] = updated_quote_balance
            return quantity

        if order_request.side == "SELL":
            if base_balance.free < quantity:
                return None

            updated_base_balance = replace(
                base_balance,
                free=base_balance.free - quantity,
                locked=base_balance.locked + quantity,
            )

            self._balances_by_asset[base_asset] = updated_base_balance
            return quantity

        raise ValueError(f"Unsupported order side: {order_request.side}")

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

    async def place_order(self, order_request: OrderRequest) -> Order:
        if order_request.order_type == "MARKET":
            execution_price = self._get_current_kline().close
            quantity = self._try_settle_market_order(order_request, execution_price)

            if quantity is None:
                raise OrderPlacementRejectedError("Insufficient balance for market order")

            order_id = str(self._next_order_id)
            self._next_order_id += 1

            order = Order(
                order_id=order_id,
                side=order_request.side,
                order_type=order_request.order_type,
                quantity=quantity,
                price=order_request.price,
                status="FILLED",
                filled_quantity=quantity,
                average_fill_price=execution_price,
            )

        elif order_request.order_type == "LIMIT":
            quantity = self._try_reserve_limit_order(order_request)

            if quantity is None:
                raise OrderPlacementRejectedError("Limit order was not accepted")

            order_id = str(self._next_order_id)
            self._next_order_id += 1

            order = Order(
                order_id=order_id,
                side=order_request.side,
                order_type=order_request.order_type,
                quantity=quantity,
                price=order_request.price,
                status="NEW",
                filled_quantity=Decimal("0.0"),
                average_fill_price=None,
            )

        else:
            raise ValueError(f"Unsupported order type: {order_request.order_type}")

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