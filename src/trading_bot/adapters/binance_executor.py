import asyncio
import os
from decimal import Decimal
from fractions import Fraction
from math import lcm
from typing import Any

import aiohttp
from binance import AsyncClient
from binance.exceptions import BinanceAPIException, BinanceRequestException

from trading_bot.errors import (
    OrderCancellationOutcomeUnknownError,
    OrderCancellationRejectedError,
    OrderNotFoundError,
    OrderPlacementOutcomeUnknownError,
    OrderPlacementRejectedError,
    OrderRetrievalError,
)
from trading_bot.models.account import AccountSnapshot, AssetBalance
from trading_bot.models.execution_rules import ExecutionRules
from trading_bot.models.instrument import Instrument
from trading_bot.models.kline_event import KlineEvent
from trading_bot.models.order import (
    LimitBuyRequest,
    LimitSellRequest,
    MarketBuyRequest,
    MarketSellRequest,
    Order,
    OrderRequest,
    OrderStatus,
)


class BinanceExecutor:
    def __init__(
        self,
        client: AsyncClient,
        instrument: Instrument,
        execution_rules: ExecutionRules,
    ) -> None:
        self._client = client
        self._instrument = instrument
        self._execution_rules = execution_rules

    @classmethod
    async def create(cls, environment: str, instrument: Instrument) -> "BinanceExecutor":
        environment_suffix = environment.upper()

        api_key = _get_required_env_var(
            f"BINANCE_API_KEY_{environment_suffix}"
        )
        api_secret = _get_required_env_var(
            f"BINANCE_API_SECRET_{environment_suffix}"
        )

        client = await AsyncClient.create(
            api_key=api_key,
            api_secret=api_secret,
            testnet=environment == "testnet",
        )

        try:
            raw_symbol_info = await client.get_symbol_info(instrument.symbol)

            if raw_symbol_info is None:
                raise ValueError(f"Unknown Binance symbol: {instrument.symbol}")

            execution_rules = _get_execution_rules(raw_symbol_info)
        except Exception:
            await client.close_connection()
            raise

        return cls(
            client=client,
            instrument=instrument,
            execution_rules=execution_rules,
        )

    async def update_executor(self, kline: KlineEvent) -> None:
        pass

    def get_execution_rules(self) -> ExecutionRules:
        return self._execution_rules

    async def place_order(self, order_request: OrderRequest) -> Order:
        order_parameters = self._build_order_parameters(order_request)

        try:
            raw_order = await self._client.create_order(**order_parameters)
        except BinanceAPIException as error:
            if error.code in {-1006, -1007} or error.status_code >= 500:
                raise OrderPlacementOutcomeUnknownError(str(error)) from error

            raise OrderPlacementRejectedError(str(error)) from error
        except (BinanceRequestException, aiohttp.ClientError, asyncio.TimeoutError) as error:
            raise OrderPlacementOutcomeUnknownError(str(error)) from error

        try:
            if raw_order["status"] == "REJECTED":
                raise OrderPlacementRejectedError("Binance rejected the order")

            return self._map_order(raw_order=raw_order)
        except (KeyError, TypeError, ValueError, ArithmeticError) as error:
            raise OrderPlacementOutcomeUnknownError(
                "Invalid Binance response while placing order"
            ) from error

    def _build_order_parameters(self, order_request: OrderRequest) -> dict[str, Any]:
        if isinstance(order_request, MarketBuyRequest):
            return {
                "symbol": self._instrument.symbol,
                "side": "BUY",
                "type": "MARKET",
                "quoteOrderQty": format(order_request.quote_quantity, "f"),
                "newOrderRespType": "RESULT",
            }

        if isinstance(order_request, MarketSellRequest):
            return {
                "symbol": self._instrument.symbol,
                "side": "SELL",
                "type": "MARKET",
                "quantity": format(order_request.base_quantity, "f"),
                "newOrderRespType": "RESULT",
            }

        if isinstance(order_request, LimitBuyRequest):
            return {
                "symbol": self._instrument.symbol,
                "side": "BUY",
                "type": "LIMIT",
                "quantity": format(order_request.base_quantity, "f"),
                "timeInForce": "GTC",
                "price": format(order_request.price, "f"),
                "newOrderRespType": "RESULT",
            }

        if isinstance(order_request, LimitSellRequest):
            return {
                "symbol": self._instrument.symbol,
                "side": "SELL",
                "type": "LIMIT",
                "quantity": format(order_request.base_quantity, "f"),
                "timeInForce": "GTC",
                "price": format(order_request.price, "f"),
                "newOrderRespType": "RESULT",
            }

        raise TypeError(f"Unsupported order request: {type(order_request).__name__}")

    async def get_order(self, order_id: str) -> Order:
        binance_order_id = int(order_id)

        try:
            raw_order = await self._client.get_order(
                symbol=self._instrument.symbol,
                orderId=binance_order_id,
            )
        except BinanceAPIException as error:
            if error.code == -2013:
                raise OrderNotFoundError(
                    f"Order {order_id} was not found"
                ) from error

            raise OrderRetrievalError(str(error)) from error
        except (BinanceRequestException, aiohttp.ClientError, asyncio.TimeoutError) as error:
            raise OrderRetrievalError(str(error)) from error

        try:
            return self._map_order(raw_order=raw_order)
        except (KeyError, TypeError, ValueError, ArithmeticError) as error:
            raise OrderRetrievalError(
                f"Invalid Binance response for order {order_id}"
            ) from error

    async def cancel_order(self, order_id: str) -> Order:
        binance_order_id = int(order_id)

        try:
            raw_order = await self._client.cancel_order(
                symbol=self._instrument.symbol,
                orderId=binance_order_id,
            )
        except BinanceAPIException as error:
            if error.code in {-1006, -1007} or error.status_code >= 500:
                raise OrderCancellationOutcomeUnknownError(str(error)) from error

            raise OrderCancellationRejectedError(str(error)) from error
        except (BinanceRequestException, aiohttp.ClientError, asyncio.TimeoutError) as error:
            raise OrderCancellationOutcomeUnknownError(str(error)) from error

        try:
            return self._map_order(raw_order=raw_order)
        except (KeyError, TypeError, ValueError, ArithmeticError) as error:
            raise OrderCancellationOutcomeUnknownError(
                f"Invalid Binance response while canceling order {order_id}"
            ) from error

    async def get_account_snapshot(self) -> AccountSnapshot:
        raw_account = await self._client.get_account()

        return AccountSnapshot(
            balances=(
                self._get_asset_balance(
                    raw_account=raw_account,
                    asset=self._instrument.base_asset,
                ),
                self._get_asset_balance(
                    raw_account=raw_account,
                    asset=self._instrument.quote_asset,
                ),
            )
        )

    def _map_order(self, raw_order: dict[str, Any]) -> Order:
        filled_base_quantity = Decimal(raw_order.get("executedQty", "0"))
        filled_quote_quantity = Decimal(
            raw_order.get("cummulativeQuoteQty", "0")
        )

        if filled_base_quantity > Decimal("0"):
            if not filled_quote_quantity.is_finite() or filled_quote_quantity <= Decimal("0"):
                raise ValueError("Missing or invalid Binance filled quote quantity")

        side = raw_order["side"]
        order_type = raw_order["type"]

        if order_type not in {"MARKET", "LIMIT"}:
            raise ValueError(f"Unsupported Binance order type: {order_type}")

        base_quantity = None
        quote_quantity = None

        if order_type == "MARKET" and side == "BUY":
            quote_quantity = Decimal(raw_order["origQuoteOrderQty"])
        else:
            base_quantity = Decimal(raw_order["origQty"])

        price = None
        if order_type == "LIMIT":
            price = Decimal(raw_order["price"])

        return Order(
            order_id=str(raw_order["orderId"]),
            side=side,
            order_type=order_type,
            price=price,
            base_quantity=base_quantity,
            quote_quantity=quote_quantity,
            status=self._map_order_status(
                status=raw_order["status"],
                filled_base_quantity=filled_base_quantity,
            ),
            filled_base_quantity=filled_base_quantity,
            filled_quote_quantity=filled_quote_quantity,
        )

    def _map_order_status(
        self,
        status: str,
        filled_base_quantity: Decimal,
    ) -> OrderStatus:
        status_mapping: dict[str, OrderStatus] = {
            "NEW": "NEW",
            "PARTIALLY_FILLED": "PARTIALLY_FILLED",
            "FILLED": "FILLED",
            "CANCELED": "CANCELED",
            "EXPIRED": "VENUE_EXPIRED",
            "EXPIRED_IN_MATCH": "VENUE_EXPIRED",
        }

        if status in status_mapping:
            return status_mapping[status]

        if status in {"PENDING_NEW", "PENDING_CANCEL"}:
            if filled_base_quantity > Decimal("0"):
                return "PARTIALLY_FILLED"

            return "NEW"

        raise ValueError(f"Unsupported Binance order status: {status}")

    def _get_asset_balance(
        self,
        raw_account: dict[str, Any],
        asset: str,
    ) -> AssetBalance:
        for raw_balance in raw_account.get("balances", []):
            if raw_balance["asset"] != asset:
                continue

            return AssetBalance(
                asset=asset,
                free=Decimal(raw_balance["free"]),
                locked=Decimal(raw_balance["locked"]),
            )

        return AssetBalance(
            asset=asset,
            free=Decimal("0"),
            locked=Decimal("0"),
        )

    async def close(self) -> None:
        await self._client.close_connection()


def _get_execution_rules(raw_symbol_info: dict[str, Any]) -> ExecutionRules:
    filters = {
        raw_filter["filterType"]: raw_filter
        for raw_filter in raw_symbol_info["filters"]
    }

    limit_base_step = Decimal(filters["LOT_SIZE"]["stepSize"])
    market_lot_size = filters.get("MARKET_LOT_SIZE", {})
    market_step = Decimal(market_lot_size.get("stepSize", "0"))

    return ExecutionRules(
        limit_base_step=limit_base_step,
        market_base_step=_get_market_base_step(limit_base_step, market_step),
        market_quote_step=Decimal(f"1e-{raw_symbol_info['quoteAssetPrecision']}"),
        price_tick=Decimal(filters["PRICE_FILTER"]["tickSize"]),
    )


def _get_market_base_step(limit_base_step: Decimal, market_step: Decimal) -> Decimal:
    if not limit_base_step.is_finite() or limit_base_step <= Decimal("0"):
        raise ValueError("Invalid Binance LOT_SIZE stepSize")

    if not market_step.is_finite() or market_step < Decimal("0"):
        raise ValueError("Invalid Binance MARKET_LOT_SIZE stepSize")

    if market_step == Decimal("0"):
        return limit_base_step

    # MARKET quantities must respect both quantity filters.
    exponent = min(int(limit_base_step.as_tuple().exponent), int(market_step.as_tuple().exponent))
    unit = Fraction(10) ** exponent
    limit_units = int(Fraction(limit_base_step) / unit)
    market_units = int(Fraction(market_step) / unit)

    return Decimal(f"{lcm(limit_units, market_units)}e{exponent}")


def _get_required_env_var(name: str) -> str:
    value = os.getenv(name)

    if value is None or not value.strip():
        raise ValueError(f"{name} is required")

    return value.strip()