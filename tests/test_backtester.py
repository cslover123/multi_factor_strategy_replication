"""
Unit tests for backtester and portfolio (synthetic data only).
"""

from __future__ import annotations

import pandas as pd
import pytest

from src.backtester import _compute_turnover_and_cost, run_backtest
from src.portfolio import build_holdings, next_trading_day


def _minimal_config(cost_scale: float = 1.0) -> dict:
    return {
        "backtest": {
            "transaction_cost": {
                "buy_commission": 0.0003 * cost_scale,
                "sell_commission": 0.0003 * cost_scale,
                "stamp_tax": 0.0005 * cost_scale,
                "slippage": 0.0005 * cost_scale,
            }
        }
    }


def _price_and_benchmark():
    dates = pd.bdate_range("2020-01-01", periods=5)
    price_rows = []
    for d in dates:
        price_rows.append(
            {
                "trade_date": d,
                "ticker": "000001",
                "adj_close": 10.0,
                "daily_return": 0.01,
                "amount": 1e8,
                "is_tradable": True,
            }
        )
        price_rows.append(
            {
                "trade_date": d,
                "ticker": "600519",
                "adj_close": 20.0,
                "daily_return": 0.02,
                "amount": 1e8,
                "is_tradable": True,
            }
        )
    price = pd.DataFrame(price_rows)
    bench = pd.DataFrame(
        {
            "trade_date": dates,
            "benchmark_code": "000300",
            "close": 3000.0,
            "daily_return": 0.005,
        }
    )
    return price, bench, dates


def test_next_trading_day_is_t_plus_1():
    dates = pd.bdate_range("2020-01-01", periods=5)
    signal = pd.Timestamp("2020-01-01")
    exec_date = next_trading_day(signal, dates)
    assert exec_date == pd.Timestamp("2020-01-02")


def test_no_strategy_return_before_execution_date():
    price, bench, dates = _price_and_benchmark()
    signal = dates[0]
    exec_date = dates[1]

    score = pd.DataFrame(
        {
            "trade_date": [signal],
            "ticker": ["000001"],
            "score": [1.0],
        }
    )
    holdings = build_holdings(score, price, n=1, weighting_method="equal_weight")
    assert holdings.iloc[0]["rebalance_date"] == signal
    assert holdings.iloc[0]["execution_date"] == exec_date

    daily, _, _ = run_backtest(price, holdings, bench, _minimal_config(cost_scale=0.0))
    before = daily[daily["trade_date"] < exec_date]
    assert (before["strategy_return"] == 0.0).all()


def test_equal_weight_portfolio_return():
    price, bench, dates = _price_and_benchmark()
    exec_date = dates[1]
    holdings = pd.DataFrame(
        {
            "rebalance_date": [dates[0], dates[0]],
            "execution_date": [exec_date, exec_date],
            "ticker": ["000001", "600519"],
            "score": [1.0, 0.5],
            "target_weight": [0.5, 0.5],
        }
    )
    daily, _, _ = run_backtest(price, holdings, bench, _minimal_config(cost_scale=0.0))
    row = daily[daily["trade_date"] == exec_date].iloc[0]
    # 0.5 * 1% + 0.5 * 2% = 1.5% (no cost)
    assert row["strategy_return"] == pytest.approx(0.015, rel=1e-6)


def test_turnover_and_transaction_cost():
    old = pd.Series({"A": 0.5, "B": 0.5})
    new = pd.Series({"A": 1.0, "B": 0.0})
    cost_cfg = _minimal_config()["backtest"]["transaction_cost"]
    turnover, cost = _compute_turnover_and_cost(old, new, cost_cfg)
    assert turnover == pytest.approx(1.0)
    assert cost > 0.0

    price, bench, dates = _price_and_benchmark()
    holdings = pd.DataFrame(
        {
            "rebalance_date": [dates[0]],
            "execution_date": [dates[1]],
            "ticker": ["000001"],
            "score": [1.0],
            "target_weight": [1.0],
        }
    )
    daily_no_cost, _, turnover_df = run_backtest(price, holdings, bench, _minimal_config(cost_scale=0.0))
    daily_with_cost, _, _ = run_backtest(price, holdings, bench, _minimal_config(cost_scale=1.0))
    exec_date = dates[1]
    r0 = daily_no_cost.loc[daily_no_cost["trade_date"] == exec_date, "strategy_return"].iloc[0]
    r1 = daily_with_cost.loc[daily_with_cost["trade_date"] == exec_date, "strategy_return"].iloc[0]
    assert r1 < r0
    assert not turnover_df.empty
    assert turnover_df.iloc[0]["turnover"] == pytest.approx(1.0)
