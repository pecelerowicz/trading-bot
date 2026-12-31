from decimal import Decimal

from trading_bot.errors import InvalidOrderRequestError
from trading_bot.models.execution_rules import ExecutionRules
from trading_bot.models.order import (
    LimitBuyIntent,
    LimitBuyRequest,
    LimitSellIntent,
    LimitSellRequest,
    MarketBuyIntent,
    MarketBuyRequest,
    MarketSellIntent,
    MarketSellRequest,
    OrderIntent,
    OrderRequest,
)
from trading_bot.trading.granularity import calculate_base_quantity, round_down_to_step, round_up_to_step


def normalize_order_intent(order_intent: OrderIntent, execution_rules: ExecutionRules) -> OrderRequest:
    try:
        if isinstance(order_intent, LimitBuyIntent):
            price = round_down_to_step(order_intent.max_price, execution_rules.price_tick)

            if price == Decimal("0"):
                raise InvalidOrderRequestError("Maximum price is below the price tick")

            return LimitBuyRequest(
                base_quantity=calculate_base_quantity(
                    order_intent.max_quote_quantity,
                    price,
                    execution_rules.limit_base_step,
                ),
                price=price,
            )

        if isinstance(order_intent, LimitSellIntent):
            return LimitSellRequest(
                base_quantity=round_down_to_step(order_intent.max_base_quantity, execution_rules.limit_base_step),
                price=round_up_to_step(order_intent.min_price, execution_rules.price_tick),
            )

        if isinstance(order_intent, MarketBuyIntent):
            return MarketBuyRequest(
                quote_quantity=round_down_to_step(order_intent.max_quote_quantity, execution_rules.market_quote_step),
            )

        if isinstance(order_intent, MarketSellIntent):
            return MarketSellRequest(
                base_quantity=round_down_to_step(order_intent.max_base_quantity, execution_rules.market_base_step),
            )

    except InvalidOrderRequestError:
        raise

    except ValueError as error:
        raise InvalidOrderRequestError(str(error)) from error

    raise TypeError(f"Unsupported order intent: {type(order_intent).__name__}")