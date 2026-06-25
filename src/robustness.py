"""
Robustness analysis: sensitivity to holding number, rebalance frequency,
transaction costs, and market regimes.
"""

from __future__ import annotations

import copy
import logging
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from src.backtester import run_backtest
from src.factor_engine import FactorEngine, build_factor_df
from src.factor_preprocess import preprocess_factors
from src.metrics import (
    AVERAGE_TURNOVER_DEFINITION,
    annualized_return,
    annualized_turnover,
    annualized_volatility,
    average_turnover,
    calmar_ratio,
    cumulative_return,
    excess_annualized_return,
    information_ratio,
    max_drawdown,
    sharpe_ratio,
    yearly_performance_table,
)
from src.portfolio import build_holdings
from src.utils import save_dataframe

logger = logging.getLogger(__name__)

ROBUSTNESS_METRIC_COLS = [
    "cumulative_return",
    "annualized_return",
    "annualized_volatility",
    "sharpe_ratio",
    "max_drawdown",
    "calmar_ratio",
    "information_ratio",
    "average_turnover",
    "average_turnover_definition",
    "annualized_turnover",
]


def _effective_holding_n(score_df: pd.DataFrame, n: int) -> int:
    """Cap holding number by available names per rebalance date."""
    if score_df.empty:
        return n
    max_avail = int(score_df.groupby("trade_date").size().max())
    return min(n, max_avail)


def build_score_panel(
    price_df: pd.DataFrame,
    fundamental_df: pd.DataFrame,
    industry_df: pd.DataFrame | None,
    config: dict[str, Any],
    rebalance_frequency: str | None = None,
    score_df: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """
    Build or reuse multi-factor score panel.

    Parameters
    ----------
    price_df, fundamental_df, industry_df : pd.DataFrame
        Processed market data.
    config : dict
        Project config.
    rebalance_frequency : str | None
        Override rebalance frequency for factor signal dates.
    score_df : pd.DataFrame | None
        Pre-built scores (used when frequency matches default monthly cache).

    Returns
    -------
    pd.DataFrame
        score_df with trade_date, ticker, score.
    """
    default_freq = config.get("backtest", {}).get("rebalance_frequency", "monthly")
    if score_df is not None and not score_df.empty and (
        rebalance_frequency is None or rebalance_frequency == default_freq
    ):
        return score_df

    freq = rebalance_frequency or default_freq
    factor_df = build_factor_df(
        price_df,
        fundamental_df,
        industry_df,
        rebalance_frequency=freq,
        include_forward_return=False,
    )
    processed = preprocess_factors(factor_df, config=config)
    engine = FactorEngine(config=config)
    scores, _ = engine.score(processed)
    return scores


def run_scenario_backtest(
    price_df: pd.DataFrame,
    benchmark_df: pd.DataFrame,
    score_df: pd.DataFrame,
    config: dict[str, Any],
    holding_number: int | None = None,
    transaction_cost_scale: float | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """
    Run one backtest scenario with optional parameter overrides.

    Parameters
    ----------
    price_df, benchmark_df : pd.DataFrame
        Market data.
    score_df : pd.DataFrame
        Multi-factor scores.
    config : dict
        Base config (deep-copied if overrides applied).
    holding_number : int | None
        Top N override.
    transaction_cost_scale : float | None
        If set, replaces cost bundle with symmetric scaled rates.

    Returns
    -------
    tuple
        daily_df, turnover_df, holdings_df.
    """
    cfg = copy.deepcopy(config)
    bt = cfg.setdefault("backtest", {})
    n = holding_number or bt.get("holding_number", 50)
    weight_method = bt.get("weighting_method", "equal_weight")

    if transaction_cost_scale is not None:
        c = transaction_cost_scale
        bt["transaction_cost"] = {
            "buy_commission": c / 4,
            "sell_commission": c / 4,
            "stamp_tax": c / 2,
            "slippage": c / 4,
        }

    holdings = build_holdings(
        score_df,
        price_df,
        n=_effective_holding_n(score_df, n),
        weighting_method=weight_method,
    )
    daily_df, _, turnover_df = run_backtest(price_df, holdings, benchmark_df, cfg)
    return daily_df, turnover_df, holdings


def _summary_row(
    daily_df: pd.DataFrame,
    turnover_df: pd.DataFrame,
    extra: dict[str, Any],
) -> dict[str, Any]:
    """Extract key metrics into one dict row."""
    if daily_df.empty:
        return {**extra, "status": "empty"}

    strat = daily_df["strategy_return"]
    bench = daily_df["benchmark_return"]
    nav = daily_df["strategy_nav"]
    n_days = len(daily_df)
    row = {
        **extra,
        "cumulative_return": cumulative_return(strat),
        "annualized_return": annualized_return(strat),
        "annualized_volatility": annualized_volatility(strat),
        "sharpe_ratio": sharpe_ratio(strat),
        "max_drawdown": max_drawdown(nav),
        "calmar_ratio": calmar_ratio(strat, nav),
        "information_ratio": information_ratio(strat, bench),
        "average_turnover": average_turnover(turnover_df),
        "average_turnover_definition": AVERAGE_TURNOVER_DEFINITION,
        "annualized_turnover": annualized_turnover(turnover_df, n_trading_days=n_days),
        "benchmark_annualized_return": annualized_return(bench),
        "excess_annualized_return": excess_annualized_return(strat, bench),
        "n_trading_days": n_days,
        "n_rebalances": len(turnover_df) if turnover_df is not None and not turnover_df.empty else 0,
        "status": "ok",
    }
    return row


def run_holding_number_sensitivity(
    price_df: pd.DataFrame,
    benchmark_df: pd.DataFrame,
    score_df: pd.DataFrame,
    config: dict[str, Any],
    holding_numbers: list[int] | None = None,
) -> pd.DataFrame:
    """
    Test strategy under different Top-N holding sizes.

    Parameters
    ----------
    price_df, benchmark_df : pd.DataFrame
        Market data.
    score_df : pd.DataFrame
        Base multi-factor scores.
    config : dict
        Project config.
    holding_numbers : list[int] | None
        Candidate N values; defaults to config holding_number_candidates.

    Returns
    -------
    pd.DataFrame
        Robustness summary per holding number.
    """
    candidates = holding_numbers or config.get("backtest", {}).get(
        "holding_number_candidates", [5, 10, 20]
    )
    rows: list[dict] = []
    for n in candidates:
        logger.info("Robustness: holding_number=%d", n)
        daily, turnover, _ = run_scenario_backtest(
            price_df, benchmark_df, score_df, config, holding_number=n
        )
        rows.append(_summary_row(daily, turnover, {"holding_number": n, "scenario": "holding_number"}))
    return pd.DataFrame(rows)


def run_rebalance_frequency_sensitivity(
    price_df: pd.DataFrame,
    fundamental_df: pd.DataFrame,
    industry_df: pd.DataFrame | None,
    benchmark_df: pd.DataFrame,
    config: dict[str, Any],
    frequencies: list[str] | None = None,
) -> pd.DataFrame:
    """
    Test strategy under different rebalance frequencies.

    Rebuilds factor scores at each frequency.

    Parameters
    ----------
    price_df, fundamental_df, industry_df, benchmark_df : pd.DataFrame
        Market data.
    config : dict
        Project config.
    frequencies : list[str] | None
        e.g. ['monthly', 'bi-monthly', 'quarterly'].

    Returns
    -------
    pd.DataFrame
        Robustness summary per frequency.
    """
    freqs = frequencies or ["monthly", "bi-monthly", "quarterly"]
    holding_n = config.get("backtest", {}).get("holding_number", 50)
    rows: list[dict] = []

    for freq in freqs:
        logger.info("Robustness: rebalance_frequency=%s", freq)
        scores = build_score_panel(
            price_df, fundamental_df, industry_df, config, rebalance_frequency=freq
        )
        if scores.empty:
            rows.append({"rebalance_frequency": freq, "scenario": "rebalance_frequency", "status": "no_scores"})
            continue
        daily, turnover, _ = run_scenario_backtest(
            price_df, benchmark_df, scores, config, holding_number=holding_n
        )
        rows.append(
            _summary_row(
                daily,
                turnover,
                {"rebalance_frequency": freq, "scenario": "rebalance_frequency"},
            )
        )
    return pd.DataFrame(rows)


def run_transaction_cost_sensitivity(
    price_df: pd.DataFrame,
    benchmark_df: pd.DataFrame,
    score_df: pd.DataFrame,
    config: dict[str, Any],
    cost_levels: list[float] | None = None,
) -> pd.DataFrame:
    """
    Test strategy under different transaction cost assumptions.

    Parameters
    ----------
    price_df, benchmark_df : pd.DataFrame
        Market data.
    score_df : pd.DataFrame
        Multi-factor scores.
    config : dict
        Project config.
    cost_levels : list[float] | None
        Approximate one-way total cost rates (default from config cost_sensitivity).

    Returns
    -------
    pd.DataFrame
        Robustness summary per cost level.
    """
    levels = cost_levels or config.get("backtest", {}).get("cost_sensitivity", [0.0005, 0.0010, 0.0020])
    holding_n = config.get("backtest", {}).get("holding_number", 50)
    rows: list[dict] = []

    for cost in levels:
        logger.info("Robustness: transaction_cost=%.4f", cost)
        daily, turnover, _ = run_scenario_backtest(
            price_df,
            benchmark_df,
            score_df,
            config,
            holding_number=holding_n,
            transaction_cost_scale=cost,
        )
        rows.append(
            _summary_row(
                daily,
                turnover,
                {"transaction_cost": cost, "scenario": "transaction_cost"},
            )
        )
    return pd.DataFrame(rows)


def classify_market_regime(benchmark_annual_return: float) -> str:
    """
    Classify market regime from benchmark annual return.

    Parameters
    ----------
    benchmark_annual_return : float
        Calendar-year benchmark return.

    Returns
    -------
    str
        'bull' (>10%), 'bear' (<-10%), or 'sideways'.
    """
    if benchmark_annual_return > 0.10:
        return "bull"
    if benchmark_annual_return < -0.10:
        return "bear"
    return "sideways"


def run_market_regime_analysis(
    daily_df: pd.DataFrame,
    turnover_df: pd.DataFrame | None = None,
    bull_threshold: float = 0.10,
    bear_threshold: float = -0.10,
) -> pd.DataFrame:
    """
    Aggregate strategy performance by market regime (yearly benchmark return buckets).

    Parameters
    ----------
    daily_df : pd.DataFrame
        Backtest daily panel.
    turnover_df : pd.DataFrame | None
        Turnover panel with trade_date, turnover columns.
    bull_threshold, bear_threshold : float
        Regime cutoffs for benchmark annual return.

    Returns
    -------
    pd.DataFrame
        Regime-level aggregated metrics.
    """
    if daily_df.empty:
        return pd.DataFrame()

    yearly = yearly_performance_table(daily_df).reset_index()
    yearly["regime"] = yearly["benchmark_return"].apply(
        lambda r: "bull" if r > bull_threshold else ("bear" if r < bear_threshold else "sideways")
    )

    df = daily_df.copy()
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    df["year"] = df["trade_date"].dt.year
    year_regime = yearly.set_index("year")["regime"].to_dict()
    df["regime"] = df["year"].map(year_regime)

    turnover = turnover_df.copy() if turnover_df is not None else pd.DataFrame()
    if not turnover.empty and "trade_date" in turnover.columns:
        turnover["trade_date"] = pd.to_datetime(turnover["trade_date"])
        turnover["year"] = turnover["trade_date"].dt.year
        turnover["regime"] = turnover["year"].map(year_regime)

    rows: list[dict] = []
    for regime, grp in df.dropna(subset=["regime"]).groupby("regime"):
        strat = grp["strategy_return"]
        bench = grp["benchmark_return"]
        nav_regime = (1 + strat.fillna(0)).cumprod()
        regime_turnover = pd.DataFrame()
        if not turnover.empty:
            regime_turnover = turnover[turnover["regime"] == regime]

        rows.append(
            {
                "regime": regime,
                "scenario": "market_regime",
                "n_years": int(grp["year"].nunique()),
                "n_trading_days": len(grp),
                "cumulative_return": cumulative_return(strat),
                "annualized_return": annualized_return(strat),
                "annualized_volatility": annualized_volatility(strat),
                "sharpe_ratio": sharpe_ratio(strat),
                "max_drawdown": max_drawdown(nav_regime),
                "calmar_ratio": calmar_ratio(strat, nav_regime),
                "information_ratio": information_ratio(strat, bench),
                "average_turnover": average_turnover(regime_turnover),
                "average_turnover_definition": AVERAGE_TURNOVER_DEFINITION,
                "annualized_turnover": annualized_turnover(
                    regime_turnover, n_trading_days=len(grp)
                ),
                "benchmark_annualized_return": annualized_return(bench),
                "excess_annualized_return": excess_annualized_return(strat, bench),
                "avg_benchmark_year_return": yearly.loc[yearly["regime"] == regime, "benchmark_return"].mean(),
                "n_rebalances": len(regime_turnover) if not regime_turnover.empty else 0,
                "status": "ok",
            }
        )

    return pd.DataFrame(rows)


def run_all_robustness_tests(
    price_df: pd.DataFrame,
    fundamental_df: pd.DataFrame,
    industry_df: pd.DataFrame | None,
    benchmark_df: pd.DataFrame,
    config: dict[str, Any],
    score_df: pd.DataFrame | None = None,
    base_daily_df: pd.DataFrame | None = None,
    base_turnover_df: pd.DataFrame | None = None,
) -> dict[str, pd.DataFrame]:
    """
    Run full robustness suite and return result tables.

    Parameters
    ----------
    price_df, fundamental_df, industry_df, benchmark_df : pd.DataFrame
        Processed data.
    config : dict
        Project config.
    score_df : pd.DataFrame | None
        Cached multi-factor scores (monthly).
    base_daily_df : pd.DataFrame | None
        Primary backtest daily panel for regime analysis.
    base_turnover_df : pd.DataFrame | None
        Primary backtest turnover panel for regime analysis.

    Returns
    -------
    dict
        Keys: holding_number, rebalance_frequency, transaction_cost, market_regime, yearly.
    """
    if score_df is None or score_df.empty:
        score_df = build_score_panel(price_df, fundamental_df, industry_df, config)

    holding_df = run_holding_number_sensitivity(price_df, benchmark_df, score_df, config)
    freq_df = run_rebalance_frequency_sensitivity(
        price_df, fundamental_df, industry_df, benchmark_df, config
    )
    cost_df = run_transaction_cost_sensitivity(price_df, benchmark_df, score_df, config)

    if base_daily_df is None:
        base_daily_df, base_turnover_df, _ = run_scenario_backtest(
            price_df, benchmark_df, score_df, config
        )

    regime_df = run_market_regime_analysis(base_daily_df, turnover_df=base_turnover_df)
    yearly_df = yearly_performance_table(base_daily_df).reset_index()

    return {
        "robustness_holding_number": holding_df,
        "robustness_rebalance_frequency": freq_df,
        "robustness_transaction_cost": cost_df,
        "market_regime_performance": regime_df,
        "yearly_performance": yearly_df,
    }


def save_robustness_tables(results: dict[str, pd.DataFrame], tables_dir: str | Any) -> None:
    """Save robustness result tables to CSV/parquet."""
    from pathlib import Path

    out = Path(tables_dir)
    out.mkdir(parents=True, exist_ok=True)
    mapping = {
        "robustness_holding_number": "robustness_holding_number",
        "robustness_rebalance_frequency": "robustness_rebalance_frequency",
        "robustness_transaction_cost": "robustness_transaction_cost",
        "market_regime_performance": "market_regime_performance",
        "yearly_performance": "yearly_performance",
    }
    for key, filename in mapping.items():
        df = results.get(key)
        if df is not None and not df.empty:
            save_dataframe(df, out / filename)
            logger.info("Saved %s (%d rows)", filename, len(df))


def save_robustness_figures(
    results: dict[str, pd.DataFrame],
    figures_dir: str | Path,
) -> dict[str, Path | None]:
    """Save robustness comparison charts."""
    from src.plotter import generate_robustness_figures

    return generate_robustness_figures(results, Path(figures_dir))
