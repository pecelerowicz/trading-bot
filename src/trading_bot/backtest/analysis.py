from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from trading_bot.models.order import Order
from trading_bot.models.order_state import OrderStateSnapshot
from trading_bot.models.step_record import KlineRecord
from trading_bot.trading.signal import SignalType


class InvalidBacktestError(Exception):
    pass


@dataclass(frozen=True)
class CampaignResult:
    number: int
    opened_at: datetime
    closed_at: datetime
    pnl: Decimal
    sold_notional: Decimal

    @property
    def return_percent(self) -> Decimal:
        if self.sold_notional == Decimal("0"):
            return Decimal("0")

        return self.pnl / self.sold_notional * Decimal("100")


@dataclass(frozen=True)
class BacktestResult:
    campaigns: tuple[CampaignResult, ...]

    @property
    def total_pnl(self) -> Decimal:
        return sum(
            (campaign.pnl for campaign in self.campaigns),
            Decimal("0"),
        )

    @property
    def total_sold_notional(self) -> Decimal:
        return sum(
            (campaign.sold_notional for campaign in self.campaigns),
            Decimal("0"),
        )

    @property
    def total_return_percent(self) -> Decimal:
        if self.total_sold_notional == Decimal("0"):
            return Decimal("0")

        return (
            self.total_pnl
            / self.total_sold_notional
            * Decimal("100")
        )

    @property
    def profitable_campaigns(self) -> int:
        return sum(
            campaign.pnl > Decimal("0")
            for campaign in self.campaigns
        )

    @property
    def losing_campaigns(self) -> int:
        return sum(
            campaign.pnl < Decimal("0")
            for campaign in self.campaigns
        )

    @property
    def break_even_campaigns(self) -> int:
        return sum(
            campaign.pnl == Decimal("0")
            for campaign in self.campaigns
        )

    @property
    def win_rate(self) -> Decimal:
        if not self.campaigns:
            return Decimal("0")

        return (
            Decimal(self.profitable_campaigns)
            / Decimal(len(self.campaigns))
            * Decimal("100")
        )

    def print_summary(self) -> None:
        print()
        print("=" * 78)
        print("BACKTEST SUMMARY")
        print("=" * 78)
        print()
        print(f"Closed campaigns:      {len(self.campaigns)}")
        print(f"Profitable campaigns:  {self.profitable_campaigns}")
        print(f"Losing campaigns:      {self.losing_campaigns}")
        print(f"Break-even campaigns:  {self.break_even_campaigns}")
        print(f"Win rate:               {self.win_rate:.2f}%")
        print()
        print(f"TOTAL P&L (QUOTE):      {self.total_pnl:+.2f}")
        print(f"TOTAL RETURN:           {self.total_return_percent:+.2f}%")

        if self.campaigns:
            print()
            print("-" * 78)
            print(
                f"{'#':>3}  "
                f"{'OPENED':<17}  "
                f"{'CLOSED':<17}  "
                f"{'P&L':>12}  "
                f"{'RETURN':>9}"
            )
            print("-" * 78)

            for campaign in self.campaigns:
                print(
                    f"{campaign.number:>3}  "
                    f"{campaign.opened_at:%Y-%m-%d %H:%M}  "
                    f"{campaign.closed_at:%Y-%m-%d %H:%M}  "
                    f"{campaign.pnl:>+12.2f}  "
                    f"{campaign.return_percent:>+8.2f}%"
                )

        print("=" * 78)
        print("Return is calculated relative to sold notional.")


def analyze_backtest(
    kline_records: list[KlineRecord],
) -> BacktestResult:
    _validate_execution_results(kline_records)
    campaigns = _extract_campaigns(kline_records)

    return BacktestResult(
        campaigns=tuple(
            _calculate_campaign_result(number, records)
            for number, records in enumerate(campaigns, start=1)
        )
    )


def _validate_execution_results(
    kline_records: list[KlineRecord],
) -> None:
    for record in kline_records:
        for cancellation in record.execution.cancellations:
            if cancellation.status != "SUCCESS":
                raise InvalidBacktestError(
                    f"Invalid cancellation at {record.kline.open_time}: "
                    f"order #{cancellation.order_id}, "
                    f"status={cancellation.status}"
                )

        for placement in record.execution.placements:
            if placement.status != "SUCCESS":
                raise InvalidBacktestError(
                    f"Invalid placement at {record.kline.open_time}: "
                    f"status={placement.status}"
                )


def _extract_campaigns(
    kline_records: list[KlineRecord],
) -> list[list[KlineRecord]]:
    campaigns: list[list[KlineRecord]] = []
    current_campaign: list[KlineRecord] | None = None

    for record in kline_records:
        signal_type = record.signal.signal_type

        if signal_type == SignalType.IDLE:
            if current_campaign is not None:
                raise InvalidBacktestError(
                    f"IDLE signal inside active campaign at "
                    f"{record.kline.open_time}"
                )
            continue

        if signal_type == SignalType.OPEN:
            if current_campaign is not None:
                raise InvalidBacktestError(
                    f"OPEN signal inside active campaign at "
                    f"{record.kline.open_time}"
                )

            current_campaign = [record]
            continue

        if signal_type == SignalType.HOLD:
            if current_campaign is None:
                raise InvalidBacktestError(
                    f"HOLD signal without active campaign at "
                    f"{record.kline.open_time}"
                )

            current_campaign.append(record)
            continue

        if signal_type == SignalType.CLOSE:
            if current_campaign is None:
                raise InvalidBacktestError(
                    f"CLOSE signal without active campaign at "
                    f"{record.kline.open_time}"
                )

            current_campaign.append(record)
            campaigns.append(current_campaign)
            current_campaign = None

    if current_campaign is not None:
        raise InvalidBacktestError(
            "Backtest ended with an open campaign"
        )

    return campaigns


def _calculate_campaign_result(
    number: int,
    records: list[KlineRecord],
) -> CampaignResult:
    orders_by_id: dict[str, Order] = {}

    for record in records:
        for order in record.order_state_snapshot.orders:
            orders_by_id[order.order_id] = order

        for cancellation in record.execution.cancellations:
            order = cancellation.order
            if order is not None:
                orders_by_id[order.order_id] = order

        for placement in record.execution.placements:
            order = placement.order
            if order is not None:
                orders_by_id[order.order_id] = order

    campaign_orders: list[Order] = []

    for order_id in orders_by_id:
        campaign_orders.append(orders_by_id[order_id])

    summary = OrderStateSnapshot(
        orders=tuple(campaign_orders),
    ).fill_summary()

    closing_price = records[-1].kline.close
    pnl = (
        summary.net_quote_delta
        + summary.net_base_delta * closing_price
    )

    return CampaignResult(
        number=number,
        opened_at=records[0].kline.open_time,
        closed_at=records[-1].kline.open_time,
        pnl=pnl,
        sold_notional=summary.received_quote,
    )