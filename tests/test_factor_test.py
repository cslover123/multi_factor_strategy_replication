"""
Unit tests for factor_test (synthetic data only).
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.factor_test import (
    calculate_ic,
    factor_correlation_analysis,
    quantile_return_test,
    run_factor_tests,
    summarize_ic,
)


def _ic_panel(n_stocks: int = 20, n_dates: int = 3) -> pd.DataFrame:
    """Factor perfectly correlated with forward return."""
    rows: list[dict] = []
    for d in pd.bdate_range("2020-01-01", periods=n_dates):
        for i in range(n_stocks):
            fac = float(i)
            rows.append(
                {
                    "trade_date": d,
                    "ticker": f"S{i:03d}",
                    "EP": fac,
                    "forward_return_1m": fac / 100.0,
                }
            )
    return pd.DataFrame(rows)


def test_calculate_ic_and_rank_ic_positive():
    panel = _ic_panel()
    ic = calculate_ic(panel, ["EP"])
    assert not ic.empty
    assert (ic["ic"] > 0.99).all()
    assert (ic["rank_ic"] > 0.99).all()

    summary = summarize_ic(ic)
    assert summary.loc[0, "factor"] == "EP"
    assert summary.loc[0, "ic_mean"] > 0.99
    assert summary.loc[0, "rank_ic_mean"] > 0.99
    assert summary.loc[0, "n_periods"] == 3


def test_quantile_return_test_monotonic_spread():
    panel = _ic_panel(n_stocks=30, n_dates=2)
    period, summary, cumulative = quantile_return_test(panel, "EP", n_quantiles=5)
    assert not period.empty
    assert not summary.empty
    # High factor -> high return: Q5 mean > Q1 mean
    q1 = summary.loc[summary["quantile"] == 1, "mean_return"].iloc[0]
    q5 = summary.loc[summary["quantile"] == 5, "mean_return"].iloc[0]
    assert q5 > q1
    assert not cumulative.empty
    assert (cumulative["long_short"] >= 0).all()


def test_empty_and_missing_inputs_do_not_crash():
    empty = pd.DataFrame(columns=["trade_date", "ticker", "EP", "forward_return_1m"])
    ic = calculate_ic(empty, ["EP"])
    assert ic.empty
    assert summarize_ic(ic).empty

    no_return = pd.DataFrame({"trade_date": [pd.Timestamp("2020-01-01")], "ticker": ["A"], "EP": [1.0]})
    ic2 = calculate_ic(no_return, ["EP"], return_col="forward_return_1m")
    assert ic2.empty

    qp, qs, qc = quantile_return_test(no_return, "EP")
    assert qp.empty and qs.empty and qc.empty

    processed = pd.DataFrame({"trade_date": [pd.Timestamp("2020-01-01")], "ticker": ["A"], "EP": [1.0]})
    results = run_factor_tests(
        factor_df=no_return,
        processed_factor_df=processed,
        factor_cols=["EP"],
    )
    assert isinstance(results, dict)
    assert results["ic_series"].empty


def test_run_factor_tests_merges_forward_return_when_processed_has_column():
    """Duplicate forward_return_1m column must not break IC after merge."""
    raw = _ic_panel(n_stocks=20, n_dates=3)
    processed = raw[["trade_date", "ticker", "EP", "forward_return_1m"]].copy()
    processed["EP"] = processed["EP"] * 0.5  # preprocessed values differ from raw

    results = run_factor_tests(
        factor_df=raw,
        processed_factor_df=processed,
        factor_cols=["EP"],
    )
    assert not results["ic_series"].empty
    assert not results["ic_summary"].empty
    assert results["ic_summary"].loc[0, "rank_ic_mean"] > 0.99


def test_factor_correlation_diagonal_is_one():
    """Average cross-sectional correlation matrix must have unit diagonal."""
    rows: list[dict] = []
    dates = pd.bdate_range("2020-01-01", periods=5)
    for d in dates:
        for i in range(12):
            rows.append(
                {
                    "trade_date": d,
                    "ticker": f"S{i:03d}",
                    "EP": float(i) + np.random.default_rng(0).normal(0, 0.01),
                    "MOM_60_5": float(i * 2) + np.random.default_rng(1).normal(0, 0.01),
                }
            )
    panel = pd.DataFrame(rows)
    corr = factor_correlation_analysis(panel, ["EP", "MOM_60_5"])
    assert not corr.empty
    assert np.allclose(np.diag(corr.values), 1.0)
    assert np.isclose(corr.loc["MOM_60_5", "MOM_60_5"], 1.0)
