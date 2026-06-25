"""
Performance metrics and summary tables for backtest results.
"""

from __future__ import annotations

import logging
from typing import Any

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

TRADING_DAYS_PER_YEAR = 252


def cumulative_return(returns: pd.Series) -> float:
    """Total cumulative return from a return series."""
    return float((1 + returns.fillna(0)).prod() - 1)


def annualized_return(returns: pd.Series, periods_per_year: int = TRADING_DAYS_PER_YEAR) -> float:
    """Annualized return from daily returns."""
    r = returns.dropna()
    if r.empty:
        return np.nan
    total = (1 + r).prod()
    n_years = len(r) / periods_per_year
    if n_years <= 0:
        return np.nan
    return float(total ** (1 / n_years) - 1)


def annualized_volatility(returns: pd.Series, periods_per_year: int = TRADING_DAYS_PER_YEAR) -> float:
    """Annualized volatility."""
    r = returns.dropna()
    if len(r) < 2:
        return np.nan
    return float(r.std(ddof=1) * np.sqrt(periods_per_year))


def sharpe_ratio(
    returns: pd.Series,
    risk_free_rate: float = 0.0,
    periods_per_year: int = TRADING_DAYS_PER_YEAR,
) -> float:
    """Sharpe ratio with annualized excess return over risk_free_rate."""
    ann_ret = annualized_return(returns, periods_per_year)
    ann_vol = annualized_volatility(returns, periods_per_year)
    if ann_vol == 0 or np.isnan(ann_vol):
        return np.nan
    return float((ann_ret - risk_free_rate) / ann_vol)


def max_drawdown(nav: pd.Series) -> float:
    """Maximum drawdown from NAV series."""
    if nav.empty:
        return np.nan
    peak = nav.cummax()
    dd = nav / peak - 1
    return float(dd.min())


def calmar_ratio(returns: pd.Series, nav: pd.Series, periods_per_year: int = TRADING_DAYS_PER_YEAR) -> float:
    """Calmar = annualized return / |max drawdown|."""
    ann = annualized_return(returns, periods_per_year)
    mdd = abs(max_drawdown(nav))
    if mdd == 0 or np.isnan(mdd):
        return np.nan
    return float(ann / mdd)


def win_rate(returns: pd.Series) -> float:
    """Fraction of positive return periods."""
    r = returns.dropna()
    if r.empty:
        return np.nan
    return float((r > 0).mean())


def monthly_win_rate(daily_df: pd.DataFrame, return_col: str = "strategy_return") -> float:
    """Fraction of months with positive returns."""
    df = daily_df.copy()
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    df["month"] = df["trade_date"].dt.to_period("M")
    monthly = df.groupby("month")[return_col].apply(lambda s: (1 + s).prod() - 1)
    if monthly.empty:
        return np.nan
    return float((monthly > 0).mean())


def excess_annualized_return(
    strategy_returns: pd.Series,
    benchmark_returns: pd.Series,
    periods_per_year: int = TRADING_DAYS_PER_YEAR,
) -> float:
    """Annualized strategy return minus annualized benchmark return."""
    return annualized_return(strategy_returns, periods_per_year) - annualized_return(
        benchmark_returns, periods_per_year
    )


def tracking_error(
    strategy_returns: pd.Series,
    benchmark_returns: pd.Series,
    periods_per_year: int = TRADING_DAYS_PER_YEAR,
) -> float:
    """Annualized std of excess returns."""
    excess = strategy_returns - benchmark_returns
    return annualized_volatility(excess, periods_per_year)


def information_ratio(
    strategy_returns: pd.Series,
    benchmark_returns: pd.Series,
    periods_per_year: int = TRADING_DAYS_PER_YEAR,
) -> float:
    """Information ratio = excess ann return / tracking error."""
    exc_ann = excess_annualized_return(strategy_returns, benchmark_returns, periods_per_year)
    te = tracking_error(strategy_returns, benchmark_returns, periods_per_year)
    if te == 0 or np.isnan(te):
        return np.nan
    return float(exc_ann / te)


def average_turnover(turnover_df: pd.DataFrame) -> float:
    """
    Mean turnover per rebalance event (not daily / monthly / annual).

    Each rebalance records ``turnover = sum(|new_weight - old_weight|)`` on the
    execution date (see ``backtester._compute_turnover_and_cost``). This function
    returns the arithmetic mean across rebalance dates only.

    Returns
    -------
    float
        Average one-sided portfolio turnover per rebalance (e.g. 0.59 = 59%).
    """
    if turnover_df.empty or "turnover" not in turnover_df.columns:
        return np.nan
    return float(turnover_df["turnover"].mean())


AVERAGE_TURNOVER_DEFINITION = (
    "per_rebalance_mean: mean of sum(|Δweight|) on each rebalance execution date"
)


def annualized_turnover(
    turnover_df: pd.DataFrame,
    n_trading_days: int | None = None,
    periods_per_year: int = TRADING_DAYS_PER_YEAR,
) -> float:
    """
    Annualized portfolio turnover for cross-frequency comparison.

    Defined as total rebalance turnover over the backtest horizon divided by
    backtest length in years::

        annualized_turnover = sum(per_rebalance_turnover) / (n_trading_days / 252)

    Parameters
    ----------
    turnover_df : pd.DataFrame
        Turnover panel with ``turnover`` column (one row per rebalance).
    n_trading_days : int | None
        Calendar length of the backtest in trading days; required for scaling.
    periods_per_year : int
        Trading days per year (default 252).

    Returns
    -------
    float
        Turnover per calendar year (same units as per-rebalance turnover).
    """
    if turnover_df.empty or "turnover" not in turnover_df.columns:
        return np.nan
    if n_trading_days is None or n_trading_days <= 0:
        return np.nan
    n_years = n_trading_days / periods_per_year
    if n_years <= 0:
        return np.nan
    return float(turnover_df["turnover"].sum() / n_years)


def yearly_performance_table(daily_df: pd.DataFrame) -> pd.DataFrame:
    """
    Yearly strategy, benchmark, excess return and max drawdown.

    Parameters
    ----------
    daily_df : pd.DataFrame
        Output of backtester with strategy/benchmark returns and NAV.

    Returns
    -------
    pd.DataFrame
        Index = year; columns include strategy_return, benchmark_return, excess_return, max_drawdown, sharpe.
    """
    df = daily_df.copy()
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    df["year"] = df["trade_date"].dt.year

    rows: list[dict] = []
    for year, grp in df.groupby("year"):
        strat = grp["strategy_return"]
        bench = grp["benchmark_return"]
        nav = grp["strategy_nav"]
        rows.append(
            {
                "year": int(year),
                "strategy_return": cumulative_return(strat),
                "benchmark_return": cumulative_return(bench),
                "excess_return": cumulative_return(strat) - cumulative_return(bench),
                "max_drawdown": max_drawdown(nav),
                "sharpe": sharpe_ratio(strat),
            }
        )
    return pd.DataFrame(rows).set_index("year")


def monthly_return_table(daily_df: pd.DataFrame, return_col: str = "strategy_return") -> pd.DataFrame:
    """
    Pivot table of monthly returns (rows=year, cols=month).

    Parameters
    ----------
    daily_df : pd.DataFrame
        Daily return panel.
    return_col : str
        Return column to aggregate.

    Returns
    -------
    pd.DataFrame
        Monthly return pivot (%).
    """
    df = daily_df.copy()
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    df["year"] = df["trade_date"].dt.year
    df["month"] = df["trade_date"].dt.month
    monthly = df.groupby(["year", "month"])[return_col].apply(lambda s: (1 + s).prod() - 1).reset_index()
    pivot = monthly.pivot(index="year", columns="month", values=return_col)
    pivot.columns = [f"M{int(c)}" for c in pivot.columns]
    return pivot


def compute_performance_summary(
    daily_df: pd.DataFrame,
    turnover_df: pd.DataFrame,
    risk_free_rate: float = 0.0,
) -> pd.DataFrame:
    """
    One-row performance summary table.

    Parameters
    ----------
    daily_df : pd.DataFrame
        Backtest daily returns.
    turnover_df : pd.DataFrame
        Turnover records.
    risk_free_rate : float
        Annual risk-free rate (default 0).

    Returns
    -------
    pd.DataFrame
        Single-row summary metrics.
    """
    strat = daily_df["strategy_return"]
    bench = daily_df["benchmark_return"]
    nav = daily_df["strategy_nav"]

    summary = {
        "cumulative_return": cumulative_return(strat),
        "annualized_return": annualized_return(strat),
        "annualized_volatility": annualized_volatility(strat),
        "sharpe_ratio": sharpe_ratio(strat, risk_free_rate),
        "max_drawdown": max_drawdown(nav),
        "calmar_ratio": calmar_ratio(strat, nav),
        "win_rate": win_rate(strat),
        "monthly_win_rate": monthly_win_rate(daily_df),
        "benchmark_cumulative_return": cumulative_return(bench),
        "benchmark_annualized_return": annualized_return(bench),
        "excess_annualized_return": excess_annualized_return(strat, bench),
        "tracking_error": tracking_error(strat, bench),
        "information_ratio": information_ratio(strat, bench),
        "average_turnover": average_turnover(turnover_df),
        "average_turnover_definition": AVERAGE_TURNOVER_DEFINITION,
        "annualized_turnover": annualized_turnover(turnover_df, n_trading_days=len(daily_df)),
        "n_rebalances": len(turnover_df) if turnover_df is not None and not turnover_df.empty else 0,
        "n_trading_days": len(daily_df),
        "risk_free_rate_assumption": risk_free_rate,
    }
    return pd.DataFrame([summary])


def save_performance_outputs(
    daily_df: pd.DataFrame,
    turnover_df: pd.DataFrame,
    tables_dir: str | Any,
    risk_free_rate: float = 0.0,
) -> dict[str, pd.DataFrame]:
    """
    Compute and save performance tables to CSV.

    Parameters
    ----------
    daily_df : pd.DataFrame
        Backtest daily panel.
    turnover_df : pd.DataFrame
        Turnover panel.
    tables_dir : Path-like
        Output directory.
    risk_free_rate : float
        Risk-free rate assumption.

    Returns
    -------
    dict
        summary, yearly, monthly DataFrames.
    """
    from pathlib import Path
    from src.utils import save_dataframe

    out = Path(tables_dir)
    out.mkdir(parents=True, exist_ok=True)

    summary = compute_performance_summary(daily_df, turnover_df, risk_free_rate)
    yearly = yearly_performance_table(daily_df)
    monthly = monthly_return_table(daily_df)

    save_dataframe(summary, out / "performance_summary")
    save_dataframe(yearly.reset_index(), out / "yearly_performance")
    save_dataframe(monthly.reset_index(), out / "monthly_returns")

    logger.info("Saved performance tables to %s", out)
    return {"summary": summary, "yearly": yearly, "monthly": monthly}
