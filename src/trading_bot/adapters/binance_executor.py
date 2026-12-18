import asyncio
import os
from decimal import Decimal, ROUND_DOWN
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
from trading_bot.models.instrument import Instrument
from trading_bot.models.kline_event import KlineEvent
from trading_bot.models.order import (
    LimitBuy,
    LimitSell,
    MarketBuy,
    MarketSell,
    Order,
    OrderRequest,
    OrderStatus,
)


class BinanceExecutor:
    def __init__(
        self,
        client: AsyncClient,
        instrument: Instrument,
        quantity_step_size: Decimal,
        price_tick_size: Decimal,
        quote_asset_precision: int,
    ) -> None:
        self._client = client
        self._instrument = instrument
        self._quantity_step_size = quantity_step_size
        self._price_tick_size = price_tick_size
        self._quote_asset_precision = quote_asset_precision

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

        raw_symbol_info = await client.get_symbol_info(instrument.symbol)

        if raw_symbol_info is None:
            raise ValueError(f"Binance symbol not found: {instrument.symbol}")

        quantity_step_size = _get_quantity_step_size(raw_symbol_info)
        price_tick_size = _get_price_tick_size(raw_symbol_info)
        quote_asset_precision = int(raw_symbol_info["quoteAssetPrecision"])

        print(
            f"BINANCE SYMBOL INFO | "
            f"symbol={instrument.symbol} | "
            f"quantity_step_size={quantity_step_size} | "
            f"price_tick_size={price_tick_size} | "
            f"quote_asset_precision={quote_asset_precision}"
        )

        return cls(
            client=client,
            instrument=instrument,
            quantity_step_size=quantity_step_size,
            price_tick_size=price_tick_size,
            quote_asset_precision=quote_asset_precision,
        )

    async def update_executor(self, kline: KlineEvent) -> None:
        pass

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
        if isinstance(order_request, MarketBuy):
            quantum = Decimal("1").scaleb(-self._quote_asset_precision)
            quote_order_quantity = order_request.max_quote.quantize(
                quantum,
                rounding=ROUND_DOWN,
            )

            if quote_order_quantity <= Decimal("0"):
                raise OrderPlacementRejectedError(
                    "Quote order quantity is too small for Binance precision"
                )

            return {
                "symbol": self._instrument.symbol,
                "side": "BUY",
                "type": "MARKET",
                "quoteOrderQty": str(quote_order_quantity),
                "newOrderRespType": "RESULT",
            }

        if isinstance(order_request, MarketSell):
            return {
                "symbol": self._instrument.symbol,
                "side": "SELL",
                "type": "MARKET",
                "quantity": str(order_request.max_base),
                "newOrderRespType": "RESULT",
            }

        if isinstance(order_request, LimitBuy):
            price = _round_down_to_step(
                value=order_request.max_price,
                step_size=self._price_tick_size,
            )

            if price <= Decimal("0"):
                raise OrderPlacementRejectedError(
                    "Order price is too small for Binance price tick size"
                )

            raw_quantity = order_request.max_quote / price
            quantity = _round_down_to_step(
                value=raw_quantity,
                step_size=self._quantity_step_size,
            )

            if quantity <= Decimal("0"):
                raise OrderPlacementRejectedError(
                    "Order quantity is too small for Binance lot size"
                )

            return {
                "symbol": self._instrument.symbol,
                "side": "BUY",
                "type": "LIMIT",
                "quantity": str(quantity),
                "timeInForce": "GTC",
                "price": str(price),
                "newOrderRespType": "RESULT",
            }

        if isinstance(order_request, LimitSell):
            quantity = _round_down_to_step(
                value=order_request.max_base,
                step_size=self._quantity_step_size,
            )

            if quantity <= Decimal("0"):
                raise OrderPlacementRejectedError(
                    "Order quantity is too small for Binance lot size"
                )

            price = _round_up_to_step(
                value=order_request.min_price,
                step_size=self._price_tick_size,
            )

            return {
                "symbol": self._instrument.symbol,
                "side": "SELL",
                "type": "LIMIT",
                "quantity": str(quantity),
                "timeInForce": "GTC",
                "price": str(price),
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
        filled_quantity = Decimal(raw_order.get("executedQty", "0"))
        filled_quote_quantity = Decimal(
            raw_order.get("cummulativeQuoteQty", "0")
        )

        average_fill_price = None
        if filled_quantity > Decimal("0"):
            average_fill_price = filled_quote_quantity / filled_quantity

        order_type = raw_order["type"]

        if order_type not in {"MARKET", "LIMIT"}:
            raise ValueError(f"Unsupported Binance order type: {order_type}")

        price = None
        if order_type == "LIMIT":
            price = Decimal(raw_order["price"])

        return Order(
            order_id=str(raw_order["orderId"]),
            side=raw_order["side"],
            order_type=order_type,
            quantity=Decimal(raw_order["origQty"]),
            price=price,
            status=self._map_order_status(
                status=raw_order["status"],
                filled_quantity=filled_quantity,
            ),
            filled_quantity=filled_quantity,
            average_fill_price=average_fill_price,
        )

    def _map_order_status(
        self,
        status: str,
        filled_quantity: Decimal,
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
            if filled_quantity > Decimal("0"):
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


def _get_quantity_step_size(raw_symbol_info: dict[str, Any]) -> Decimal:
    for raw_filter in raw_symbol_info.get("filters", []):
        if raw_filter.get("filterType") != "LOT_SIZE":
            continue

        step_size = Decimal(raw_filter["stepSize"])

        if step_size <= Decimal("0"):
            raise ValueError("Binance LOT_SIZE stepSize must be positive")

        return step_size

    raise ValueError("Binance LOT_SIZE filter was not found")


def _get_price_tick_size(raw_symbol_info: dict[str, Any]) -> Decimal:
    for raw_filter in raw_symbol_info.get("filters", []):
        if raw_filter.get("filterType") != "PRICE_FILTER":
            continue

        tick_size = Decimal(raw_filter["tickSize"])

        if tick_size <= Decimal("0"):
            raise ValueError("Binance PRICE_FILTER tickSize must be positive")

        return tick_size

    raise ValueError("Binance PRICE_FILTER was not found")


def _round_down_to_step(value: Decimal, step_size: Decimal) -> Decimal:
    return (value // step_size) * step_size


def _round_up_to_step(value: Decimal, step_size: Decimal) -> Decimal:
    rounded_down = _round_down_to_step(value, step_size)

    if rounded_down == value:
        return value

    return rounded_down + step_size


def _get_required_env_var(name: str) -> str:
    value = os.getenv(name)

    if value is None or not value.strip():
        raise ValueError(f"{name} is required")

    return value.strip()