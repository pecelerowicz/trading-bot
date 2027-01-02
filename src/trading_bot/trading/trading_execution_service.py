from trading_bot.errors import (
    InvalidOrderRequestError,
    OrderCancellationOutcomeUnknownError,
    OrderCancellationRejectedError,
    OrderNotFoundError,
    OrderPlacementOutcomeUnknownError,
    OrderPlacementRejectedError,
)
from trading_bot.models.account import AccountSnapshot
from trading_bot.models.order_state import OrderStateSnapshot
from trading_bot.models.execution import (
    Cancellation,
    Execution,
    OperationStatus,
    Placement,
)
from trading_bot.models.kline_event import KlineEvent
from trading_bot.models.order import Order, OrderIntent
from trading_bot.ports.executor import Executor
from trading_bot.trading.debug_logger import TradingDebugLogger
from trading_bot.trading.order_normalization import normalize_order_intent
from trading_bot.trading.signal import StrategySignal


class TradingExecutionService:

    def __init__(self, executor: Executor, logger: TradingDebugLogger) -> None:
        self.executor = executor
        self.logger = logger

    async def update_executor(self, kline: KlineEvent) -> None:
        await self.executor.update_executor(kline)

    async def get_account_snapshot(self) -> AccountSnapshot:
        return await self.executor.get_account_snapshot()

    async def get_order_state_snapshot(self, order_ids: list[str]) -> OrderStateSnapshot:
        orders: list[Order] = []

        for order_id in order_ids:
            order = await self.executor.get_order(order_id)
            orders.append(order)

        return OrderStateSnapshot(orders=tuple(orders))

    async def execute_signal(self, signal: StrategySignal) -> Execution:
        cancellations: list[Cancellation] = []
        placements: list[Placement] = []

        for index, expected_order in enumerate(signal.orders_to_cancel):
            cancellation = await self._execute_cancellation(expected_order)
            cancellations.append(cancellation)

            if cancellation.status != "SUCCESS":
                remaining_orders = signal.orders_to_cancel[index + 1:]

                for remaining_order in remaining_orders:
                    cancellations.append(Cancellation(order_id=remaining_order.order_id, status="NOT_EXECUTED"))

                for order_intent in signal.order_intents:
                    placements.append(Placement(order_intent=order_intent, status="NOT_EXECUTED"))

                return Execution(cancellations=tuple(cancellations), placements=tuple(placements))

        for index, order_intent in enumerate(signal.order_intents):
            placement = await self._execute_placement(order_intent)
            placements.append(placement)

            if placement.status != "SUCCESS":
                remaining_order_intents = signal.order_intents[index + 1:]

                for remaining_order_intent in remaining_order_intents:
                    placements.append(Placement(order_intent=remaining_order_intent, status="NOT_EXECUTED"))

                return Execution(cancellations=tuple(cancellations), placements=tuple(placements))

        return Execution(cancellations=tuple(cancellations), placements=tuple(placements))

    async def _execute_cancellation(self, expected_order: Order) -> Cancellation:
        order_id = expected_order.order_id

        try:
            order = await self.executor.cancel_order(order_id)

        except (OrderNotFoundError, OrderCancellationRejectedError):
            return Cancellation(order_id=order_id, status="FAILURE")

        except OrderCancellationOutcomeUnknownError:
            return Cancellation(order_id=order_id, status="UNKNOWN")

        if order.status != "CANCELED":
            return Cancellation(order_id=order_id, status="UNEXPECTED_RESULT", order=order)

        if (
            order.filled_base_quantity != expected_order.filled_base_quantity
            or order.filled_quote_quantity != expected_order.filled_quote_quantity
        ):
            return Cancellation(order_id=order_id, status="STATE_CHANGED", order=order)

        return Cancellation(order_id=order_id, status="SUCCESS", order=order)

    async def _execute_placement(self, order_intent: OrderIntent) -> Placement:
        try:
            order_request = normalize_order_intent(order_intent, self.executor.get_execution_rules())

        except InvalidOrderRequestError as error:
            return Placement(
                order_intent=order_intent,
                status="FAILURE",
                error_message=str(error),
            )

        try:
            order = await self.executor.place_order(order_request)

        except OrderPlacementRejectedError as error:
            return Placement(
                order_intent=order_intent,
                order_request=order_request,
                status="FAILURE",
                error_message=str(error),
            )

        except OrderPlacementOutcomeUnknownError as error:
            return Placement(
                order_intent=order_intent,
                order_request=order_request,
                status="UNKNOWN",
                error_message=str(error),
            )

        return Placement(
            order_intent=order_intent,
            order_request=order_request,
            status=self._placement_status(order),
            order=order,
        )

    def _placement_status(self, order: Order) -> OperationStatus:
        if order.order_type == "MARKET":
            if order.status == "FILLED":
                return "SUCCESS"

            return "UNEXPECTED_RESULT"

        if order.order_type == "LIMIT":
            if order.status in {"NEW", "PARTIALLY_FILLED", "FILLED"}:
                return "SUCCESS"

            return "UNEXPECTED_RESULT"

        return "UNEXPECTED_RESULT"