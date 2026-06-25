"""
Unit tests for factor_preprocess (synthetic data only).
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.factor_preprocess import (
    fill_missing_by_industry_median,
    neutralize_industry_size,
    standardize_zscore,
    winsorize_mad,
)


def _cross_section_panel() -> pd.DataFrame:
    dt = pd.Timestamp("2020-06-30")
    return pd.DataFrame(
        {
            "trade_date": [dt] * 6,
            "ticker": [f"T{i}" for i in range(6)],
            "industry": ["Bank", "Bank", "Tech", "Tech", "Tech", "Tech"],
            "EP": [0.05, np.nan, 0.08, 0.10, 100.0, 0.07],
            "total_mv": [1e9, 2e9, 3e9, 4e9, 5e9, 6e9],
        }
    )


def test_winsorize_mad_clips_extreme_value():
    df = _cross_section_panel()
    out = winsorize_mad(df, ["EP"], n=3.0)
    assert out["EP"].max() < 100.0
    assert out["EP"].min() >= 0.05


def test_standardize_zscore_zero_mean_unit_scale():
    df = _cross_section_panel()
    df = winsorize_mad(df, ["EP"], n=3.0)
    out = standardize_zscore(df, ["EP"])
    z = out["EP"]
    assert z.mean() == pytest.approx(0.0, abs=1e-12)
    assert z.std(ddof=0) == pytest.approx(1.0, rel=1e-9)


def test_fill_missing_by_industry_median():
    df = _cross_section_panel()
    out = fill_missing_by_industry_median(df, ["EP"])
    filled = out.loc[out["ticker"] == "T1", "EP"].iloc[0]
    bank_median = df.loc[df["industry"] == "Bank", "EP"].median()
    assert filled == pytest.approx(bank_median)


def test_neutralize_preserves_length_and_index_order():
    """Neutralized output has same rows; index reset is consistent."""
    rng = np.random.default_rng(42)
    n = 40
    dt = pd.Timestamp("2021-01-29")
    df = pd.DataFrame(
        {
            "trade_date": [dt] * n,
            "ticker": [f"S{i:03d}" for i in range(n)],
            "industry": rng.choice(["A", "B", "C"], size=n),
            "EP": rng.normal(0.05, 0.01, n),
            "total_mv": rng.uniform(1e8, 1e10, n),
        }
    )
    out = neutralize_industry_size(
        df,
        ["EP"],
        min_samples=10,
        neutralize_industry=True,
        neutralize_size=True,
    )
    assert len(out) == len(df)
    assert set(out["ticker"]) == set(df["ticker"])
    # Residuals should be roughly zero-mean when regression runs
    assert out["EP"].mean() == pytest.approx(0.0, abs=0.05)
