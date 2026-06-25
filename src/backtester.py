"""
Portfolio backtester with t-day signal / t+1 execution and transaction costs.
"""

from __future__ import annotations

import logging
from typing import Any

import numpy as np
import pandas as pd

from src.utils import ensure_datetime, normalize_ticker

logger = logging.getLogger(__name__)

TRADING_DAYS_PER_YEAR = 252


def _single_side_cost(cost_cfg: dict) -> float:
    """Combined one-way transaction cost (commission + half slippage)."""
    buy = cost_cfg.get("buy_commission", 0.0003)
    sell = cost_cfg.get("sell_commission", 0.0003)
    stamp = cost_cfg.get("stamp_tax", 0.0005)
    slip = cost_cfg.get("slippage", 0.0005)
    # Average buy/sell commission; stamp tax applies on sell only -> half on turnover
    return (buy + sell) / 2 + stamp / 2 + slip


def _compute_turnover_and_cost(
    old_weights: pd.Series,
    new_weights: pd.Series,
    cost_cfg: dict,
) -> tuple[float, float]:
    """
    Compute turnover and transaction cost for a rebalance.

    turnover = sum(|new_weight - old_weight|)  (one-sided, on execution date)
    This is a single rebalance event measure — not daily/monthly/annual unless
    aggregated elsewhere (see metrics.average_turnover / annualized_turnover).
    cost applied on execution date against portfolio value.
    """
    tickers = old_weights.index.union(new_weights.index)
    old = old_weights.reindex(tickers, fill_value=0.0)
    new = new_weights.reindex(tickers, fill_value=0.0)
    turnover = (new - old).abs().sum()

    buy_c = cost_cfg.get("buy_commission", 0.0003)
    sell_c = cost_cfg.get("sell_commission", 0.0003)
    stamp = cost_cfg.get("stamp_tax", 0.0005)
    slip = cost_cfg.get("slippage", 0.0005)

    delta = new - old
    buy_turnover = delta.clip(lower=0).sum()
    sell_turnover = (-delta.clip(upper=0)).sum()
    cost = buy_turnover * (buy_c + slip) + sell_turnover * (sell_c + stamp + slip)
    return float(turnover), float(cost)


def run_backtest(
    price_df: pd.DataFrame,
    holdings_df: pd.DataFrame,
    benchmark_df: pd.DataFrame,
    config: dict[str, Any],
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """
    Run daily portfolio backtest.

    Rules:
    - Weights from holdings apply from execution_date onward until next execution_date.
    - Strategy P&L uses adj_close daily returns.
    - Transaction costs deducted on execution dates.
    - Benchmark aligned on same calendar.

    Parameters
    ----------
    price_df : pd.DataFrame
        Processed price panel with adj_close, daily_return, is_tradable.
    holdings_df : pd.DataFrame
        rebalance_date, execution_date, ticker, target_weight.
    benchmark_df : pd.DataFrame
        Benchmark daily returns.
    config : dict
        Full project config.

    Returns
    -------
    tuple
        daily_return_df, trade_log_df, turnover_df.
    """
    bt_cfg = config.get("backtest", {})
    cost_cfg = bt_cfg.get("transaction_cost", {})

    price = price_df.copy()
    price["trade_date"] = ensure_datetime(price["trade_date"])
    price["ticker"] = price["ticker"].map(normalize_ticker)
    price = price.sort_values(["ticker", "trade_date"])

    if "daily_return" not in price.columns or price["daily_return"].isna().all():
        price["daily_return"] = price.groupby("ticker")["adj_close"].pct_change()

    ret_matrix = price.pivot(index="trade_date", columns="ticker", values="daily_return").sort_index()
    ret_matrix = ret_matrix.fillna(0.0)  # missing return -> 0 (documented assumption)

    bench = benchmark_df.copy()
    bench["trade_date"] = ensure_datetime(bench["trade_date"])
    if "daily_return" not in bench.columns or bench["daily_return"].isna().all():
        bench["daily_return"] = bench["close"].pct_change()
    bench_ret = bench.set_index("trade_date")["daily_return"].reindex(ret_matrix.index).fillna(0.0)

    holdings = holdings_df.copy()
    if holdings.empty:
        logger.warning("Empty holdings — returning flat benchmark-only backtest")
        daily = pd.DataFrame(
            {
                "trade_date": ret_matrix.index,
                "strategy_return": 0.0,
                "benchmark_return": bench_ret.values,
            }
        )
        daily["excess_return"] = daily["strategy_return"] - daily["benchmark_return"]
        daily["strategy_nav"] = 1.0
        daily["benchmark_nav"] = (1 + daily["benchmark_return"]).cumprod()
        daily["excess_nav"] = daily["strategy_nav"] / daily["benchmark_nav"]
        daily["drawdown"] = 0.0
        return daily, pd.DataFrame(), pd.DataFrame()

    exec_dates = sorted(holdings["execution_date"].unique())
    first_exec = pd.Timestamp(exec_dates[0]) if exec_dates else None
    trade_logs: list[dict] = []
    turnover_records: list[dict] = []

    # Build weight schedule: execution_date -> weight series
    weight_schedule: dict[pd.Timestamp, pd.Series] = {}
    for exec_date, grp in holdings.groupby("execution_date"):
        w = grp.set_index("ticker")["target_weight"]
        weight_schedule[pd.Timestamp(exec_date)] = w

    exec_set = set(pd.Timestamp(d) for d in exec_dates)
    all_dates = ret_matrix.index

    current_weights = pd.Series(dtype=float)
    strategy_returns: list[float] = []
    dates_out: list[pd.Timestamp] = []

    for dt in all_dates:
        dt = pd.Timestamp(dt)

        # No position before first execution date
        if first_exec is not None and dt < first_exec:
            strategy_returns.append(0.0)
            dates_out.append(dt)
            continue

        # Rebalance on execution date
        if dt in exec_set and dt in weight_schedule:
            new_weights = weight_schedule[dt]
            turnover, cost = _compute_turnover_and_cost(current_weights, new_weights, cost_cfg)

            turnover_records.append(
                {"trade_date": dt, "turnover": turnover, "transaction_cost": cost}
            )

            for ticker in new_weights.index.union(current_weights.index):
                old_w = current_weights.get(ticker, 0.0)
                new_w = new_weights.get(ticker, 0.0)
                if abs(new_w - old_w) > 1e-10:
                    trade_logs.append(
                        {
                            "trade_date": dt,
                            "ticker": ticker,
                            "old_weight": old_w,
                            "new_weight": new_w,
                            "trade_weight": new_w - old_w,
                            "cost": abs(new_w - old_w) * _single_side_cost(cost_cfg),
                        }
                    )

            current_weights = new_weights
            day_ret = float((current_weights * ret_matrix.loc[dt].reindex(current_weights.index).fillna(0)).sum())
            day_ret -= cost  # deduct cost from return on rebalance day
        elif len(current_weights) > 0:
            day_ret = float((current_weights * ret_matrix.loc[dt].reindex(current_weights.index).fillna(0)).sum())
        else:
            day_ret = 0.0

        strategy_returns.append(day_ret)
        dates_out.append(dt)

    daily = pd.DataFrame(
        {
            "trade_date": dates_out,
            "strategy_return": strategy_returns,
            "benchmark_return": bench_ret.reindex(dates_out).fillna(0).values,
        }
    )
    daily["excess_return"] = daily["strategy_return"] - daily["benchmark_return"]
    daily["strategy_nav"] = (1 + daily["strategy_return"]).cumprod()
    daily["benchmark_nav"] = (1 + daily["benchmark_return"]).cumprod()
    daily["excess_nav"] = daily["strategy_nav"] / daily["benchmark_nav"]
    running_max = daily["strategy_nav"].cummax()
    daily["drawdown"] = daily["strategy_nav"] / running_max - 1

    trade_log_df = pd.DataFrame(trade_logs)
    turnover_df = pd.DataFrame(turnover_records)

    logger.info(
        "Backtest complete: %d days, final NAV %.4f",
        len(daily),
        daily["strategy_nav"].iloc[-1] if len(daily) else 1.0,
    )
    return daily, trade_log_df, turnover_df
