"""
Unit tests for metrics (synthetic data only).
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.metrics import (
    TRADING_DAYS_PER_YEAR,
    annualized_return,
    information_ratio,
    max_drawdown,
    sharpe_ratio,
)


def test_annualized_return_from_daily_series():
    # 252 days of 0.1% daily
    r = pd.Series([0.001] * TRADING_DAYS_PER_YEAR)
    ann = annualized_return(r)
    expected = (1.001**TRADING_DAYS_PER_YEAR) ** (1.0) - 1
    assert ann == pytest.approx(expected, rel=1e-6)


def test_max_drawdown():
    nav = pd.Series([1.0, 1.2, 1.0, 0.9])
    mdd = max_drawdown(nav)
    assert mdd == pytest.approx(0.9 / 1.2 - 1, rel=1e-9)


def test_sharpe_ratio_positive_for_stable_positive_returns():
    r = pd.Series([0.0005] * TRADING_DAYS_PER_YEAR)
    sr = sharpe_ratio(r, risk_free_rate=0.0)
    assert sr > 0
    assert not np.isnan(sr)


def test_information_ratio():
    strat = pd.Series([0.002] * TRADING_DAYS_PER_YEAR)
    bench = pd.Series([0.001] * TRADING_DAYS_PER_YEAR)
    ir = information_ratio(strat, bench)
    assert ir > 0
    assert not np.isnan(ir)

    # Identical series -> zero excess -> IR undefined (nan)
    ir_same = information_ratio(strat, strat)
    assert np.isnan(ir_same) or abs(ir_same) < 1e-6


def test_average_turnover_is_mean_per_rebalance():
    """average_turnover is arithmetic mean of per-rebalance sum(|Δweight|)."""
    from src.metrics import average_turnover, annualized_turnover

    turnover_df = pd.DataFrame({"turnover": [0.4, 0.8, 0.6]})
    assert average_turnover(turnover_df) == pytest.approx(0.6)
    assert annualized_turnover(turnover_df, n_trading_days=252) == pytest.approx(1.8)


def test_annualized_turnover_lower_when_fewer_rebalances_same_per_event():
    """Less frequent rebalancing -> lower annualized turnover if per-event turnover similar."""
    from src.metrics import annualized_turnover

    monthly = pd.DataFrame({"turnover": [0.6] * 12})
    quarterly = pd.DataFrame({"turnover": [0.6] * 4})
    ann_m = annualized_turnover(monthly, n_trading_days=252)
    ann_q = annualized_turnover(quarterly, n_trading_days=252)
    assert ann_m == pytest.approx(7.2)
    assert ann_q == pytest.approx(2.4)
    assert ann_q < ann_m
