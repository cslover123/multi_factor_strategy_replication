"""
Unit tests for factor_engine (synthetic data only — not for strategy reports).
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.factor_engine import (
    _compute_price_factors,
    _compute_valuation_factors,
    compute_forward_return_1m,
)


def _make_price_panel(n_days: int = 70) -> pd.DataFrame:
    """Two tickers with distinct price paths."""
    dates = pd.bdate_range("2020-01-01", periods=n_days)
    rows: list[dict] = []
    for i, d in enumerate(dates):
        # A: upward drift; B: flat
        rows.append(
            {
                "trade_date": d,
                "ticker": "000001",
                "adj_close": 100.0 + i,
                "daily_return": 0.01 if i == 0 else (100.0 + i) / (100.0 + i - 1) - 1,
            }
        )
        rows.append(
            {
                "trade_date": d,
                "ticker": "600519",
                "adj_close": 50.0,
                "daily_return": 0.0,
            }
        )
    return pd.DataFrame(rows)


def test_mom_60_5_computed_per_ticker_group():
    """MOM_60_5 must use per-ticker shifts, not cross-sectional leakage."""
    price = _make_price_panel(70)
    out = _compute_price_factors(price)

    a = out[out["ticker"] == "000001"].sort_values("trade_date")
    b = out[out["ticker"] == "600519"].sort_values("trade_date")

    last_a = a.iloc[-1]
    # MOM_60_5 = adj_close.shift(5) / adj_close.shift(60) - 1
    manual_a = a.iloc[-6]["adj_close"] / a.iloc[-61]["adj_close"] - 1
    assert last_a["MOM_60_5"] == pytest.approx(manual_a, rel=1e-9)

    # Flat ticker B -> zero momentum (when enough history)
    assert b.iloc[-1]["MOM_60_5"] == pytest.approx(0.0, abs=1e-12)

    # Perturb B only — A's MOM unchanged
    price2 = price.copy()
    price2.loc[price2["ticker"] == "600519", "adj_close"] = 999.0
    out2 = _compute_price_factors(price2)
    a2 = out2[out2["ticker"] == "000001"].sort_values("trade_date")
    assert a2.iloc[-1]["MOM_60_5"] == pytest.approx(last_a["MOM_60_5"], rel=1e-9)


def test_low_vol_20_is_negative_rolling_std():
    """LOW_VOL_20 = -rolling_std(daily_return, 20)."""
    dates = pd.bdate_range("2020-01-01", periods=30)
    ret = 0.02
    df = pd.DataFrame(
        {
            "trade_date": dates,
            "ticker": "000001",
            "adj_close": (1 + ret) ** np.arange(len(dates)),
            "daily_return": ret,
        }
    )
    out = _compute_price_factors(df)
    sub = out.iloc[-1]
    expected_vol = df["daily_return"].rolling(20, min_periods=15).std().iloc[-1]
    assert sub["LOW_VOL_20"] == pytest.approx(-expected_vol, rel=1e-9)


def test_ep_bp_negative_and_missing_values():
    """EP/BP/SIZE are NaN when inputs invalid or missing."""
    import warnings

    merged = pd.DataFrame(
        {
            "pe_ttm": [10.0, -5.0, 0.0, np.nan],
            "pb": [2.0, 1.0, -1.0, np.nan],
            "roe": [0.15, np.nan, 0.1, 0.12],
            "debt_to_assets": [0.4, 0.5, np.nan, 0.3],
            "total_mv": [1e9, 2e9, -1.0, np.nan],
        }
    )
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        out = _compute_valuation_factors(merged)

    assert out.loc[0, "EP"] == pytest.approx(0.1)
    assert out.loc[0, "BP"] == pytest.approx(0.5)
    assert out.loc[0, "SIZE"] == pytest.approx(-np.log(1e9))
    assert np.isnan(out.loc[1, "EP"])
    assert np.isnan(out.loc[2, "BP"])
    assert np.isnan(out.loc[3, "EP"])
    assert np.isnan(out.loc[3, "BP"])
    assert np.isnan(out.loc[2, "SIZE"])


def test_size_zero_or_negative_total_mv_is_nan():
    """SIZE must be NaN when total_mv <= 0 without log RuntimeWarning."""
    import warnings

    merged = pd.DataFrame({"total_mv": [1e9, 0.0, -100.0, np.nan]})
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        out = _compute_valuation_factors(merged)

    assert out.loc[0, "SIZE"] == pytest.approx(-np.log(1e9))
    assert np.isnan(out.loc[1, "SIZE"])
    assert np.isnan(out.loc[2, "SIZE"])
    assert np.isnan(out.loc[3, "SIZE"])


def test_compute_forward_return_1m_uses_execution_dates():
    """Forward return spans execution_date to next rebalance execution_date."""
    dates = pd.bdate_range("2020-01-01", periods=40)
    price = pd.DataFrame(
        {
            "trade_date": list(dates) * 2,
            "ticker": ["000001"] * len(dates) + ["000002"] * len(dates),
            "adj_close": [100.0 + i for i in range(len(dates))] + [50.0] * len(dates),
        }
    )
    rebalance = pd.DatetimeIndex([dates[4], dates[24]])
    fwd = compute_forward_return_1m(price, rebalance)
    assert not fwd.empty
    row = fwd[(fwd["trade_date"] == rebalance[0]) & (fwd["ticker"] == "000001")].iloc[0]
    expected = (100.0 + 25) / (100.0 + 5) - 1
    assert row["forward_return_1m"] == pytest.approx(expected, rel=1e-9)
