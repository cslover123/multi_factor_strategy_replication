"""
Visualization utilities for factor tests and backtest results.

Uses matplotlib only (no seaborn required).
"""

from __future__ import annotations

import logging
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

# Use a clean default style suitable for reports
plt.rcParams.update(
    {
        "figure.figsize": (10, 5),
        "axes.grid": True,
        "grid.alpha": 0.3,
        "font.size": 10,
        "axes.titlesize": 12,
        "axes.labelsize": 10,
        "legend.fontsize": 9,
    }
)


def _ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def _save_fig(fig: plt.Figure, path: Path) -> Path:
    _ensure_dir(path.parent)
    fig.savefig(path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    logger.info("Saved figure: %s", path)
    return path


def plot_ic_timeseries(
    ic_series_df: pd.DataFrame,
    output_path: Path,
    value_col: str = "ic",
    title: str = "Factor IC Time Series",
) -> Path | None:
    """
    Plot IC or Rank IC time series for all factors.

    Parameters
    ----------
    ic_series_df : pd.DataFrame
        Output of factor_test.calculate_ic.
    output_path : Path
        Save path (.png).
    value_col : str
        'ic' or 'rank_ic'.
    title : str
        Chart title.

    Returns
    -------
    Path | None
        Saved path or None if no data.
    """
    if ic_series_df.empty:
        logger.warning("Empty IC series — skip plot %s", output_path.name)
        return None

    fig, ax = plt.subplots(figsize=(12, 5))
    for factor, grp in ic_series_df.groupby("factor"):
        ax.plot(grp["trade_date"], grp[value_col], label=factor, alpha=0.8)

    ax.axhline(0, color="black", linewidth=0.8, linestyle="--")
    ax.set_xlabel("Trade Date")
    ax.set_ylabel(value_col.upper())
    ax.set_title(title)
    ax.legend(loc="best", ncol=2)
    fig.autofmt_xdate()
    return _save_fig(fig, output_path)


def plot_ic_distribution(
    ic_series_df: pd.DataFrame,
    output_path: Path,
    value_col: str = "ic",
    title: str = "Factor IC Distribution",
) -> Path | None:
    """
    Histogram of IC / Rank IC values per factor.

    Parameters
    ----------
    ic_series_df : pd.DataFrame
        IC time series.
    output_path : Path
        Save path.
    value_col : str
        'ic' or 'rank_ic'.
    title : str
        Chart title.

    Returns
    -------
    Path | None
        Saved path or None.
    """
    if ic_series_df.empty:
        return None

    factors = ic_series_df["factor"].unique()
    n = len(factors)
    ncols = min(3, n)
    nrows = int(np.ceil(n / ncols))

    fig, axes = plt.subplots(nrows, ncols, figsize=(4 * ncols, 3 * nrows), squeeze=False)
    for i, factor in enumerate(factors):
        ax = axes[i // ncols][i % ncols]
        vals = ic_series_df.loc[ic_series_df["factor"] == factor, value_col].dropna()
        if len(vals):
            ax.hist(vals, bins=min(20, max(5, len(vals))), edgecolor="white", alpha=0.85)
        ax.axvline(0, color="red", linestyle="--", linewidth=0.8)
        ax.set_title(factor)
        ax.set_xlabel(value_col.upper())

    for j in range(n, nrows * ncols):
        axes[j // ncols][j % ncols].set_visible(False)

    fig.suptitle(title, y=1.02)
    fig.tight_layout()
    return _save_fig(fig, output_path)


def plot_quantile_returns(
    quantile_summary: pd.DataFrame,
    output_path: Path,
    title: str = "Factor Quantile Annualized Returns",
    focus_factors: list[str] | None = None,
    max_factors: int = 3,
) -> Path | None:
    """
    Bar chart of annualized returns by quantile for selected factors (stacked vertically).
    """
    if quantile_summary.empty:
        return None

    all_factors = list(quantile_summary["factor"].unique())
    if focus_factors:
        factors = [f for f in focus_factors if f in all_factors][:max_factors]
    else:
        factors = all_factors[:max_factors]
    if not factors:
        return None

    n = len(factors)
    fig, axes = plt.subplots(n, 1, figsize=(10, 3.8 * n), squeeze=False)

    for i, factor in enumerate(factors):
        ax = axes[i, 0]
        sub = quantile_summary[quantile_summary["factor"] == factor].sort_values("quantile")
        ax.bar(
            sub["quantile"].astype(str),
            sub["annualized_return"] * 100,
            color="steelblue",
            edgecolor="white",
        )
        ax.axhline(0, color="black", linewidth=0.6)
        ax.set_title(factor, fontsize=12)
        ax.set_xlabel("Quantile (1=Low)")
        ax.set_ylabel("Annualized Return (%)")

    fig.suptitle(title, y=1.01, fontsize=13)
    fig.tight_layout()
    return _save_fig(fig, output_path)


def plot_quantile_cumulative(
    quantile_cumulative: pd.DataFrame,
    output_path: Path,
    title: str = "Q5 vs Q1 vs Long-Short Cumulative NAV",
    focus_factors: list[str] | None = None,
    max_factors: int = 3,
) -> Path | None:
    """
    Cumulative NAV curves for selected factors (one subplot per factor, vertical stack).
    """
    if quantile_cumulative.empty:
        return None

    all_factors = list(quantile_cumulative["factor"].unique())
    if focus_factors:
        factors = [f for f in focus_factors if f in all_factors][:max_factors]
    else:
        factors = all_factors[:max_factors]
    if not factors:
        return None

    n = len(factors)
    fig, axes = plt.subplots(n, 1, figsize=(10, 4 * n), squeeze=False)

    for i, factor in enumerate(factors):
        ax = axes[i, 0]
        sub = quantile_cumulative[quantile_cumulative["factor"] == factor].sort_values("trade_date")
        if "cum_q_high" in sub.columns:
            ax.plot(sub["trade_date"], sub["cum_q_high"], label="Q High", linewidth=1.5)
        if "cum_q_low" in sub.columns:
            ax.plot(sub["trade_date"], sub["cum_q_low"], label="Q Low", linewidth=1.5)
        if "cum_long_short" in sub.columns:
            ax.plot(sub["trade_date"], sub["cum_long_short"], label="Long-Short", linewidth=1.5, linestyle="--")
        ax.set_title(factor, fontsize=12)
        ax.set_xlabel("Trade Date")
        ax.set_ylabel("Cumulative NAV")
        ax.legend(loc="best")

    fig.suptitle(title, y=1.01, fontsize=13)
    fig.tight_layout()
    return _save_fig(fig, output_path)


def plot_factor_correlation_heatmap(
    corr_matrix: pd.DataFrame,
    output_path: Path,
    title: str = "Factor Cross-Sectional Correlation (Avg)",
) -> Path | None:
    """
    Heatmap of average factor correlation matrix.

    Parameters
    ----------
    corr_matrix : pd.DataFrame
        Square correlation matrix.
    output_path : Path
        Save path.
    title : str
        Chart title.

    Returns
    -------
    Path | None
        Saved path or None.
    """
    if corr_matrix.empty:
        return None

    data = corr_matrix.values.astype(float)
    labels = list(corr_matrix.columns)
    n = len(labels)

    fig, ax = plt.subplots(figsize=(max(6, n * 0.9), max(5, n * 0.8)))
    im = ax.imshow(data, cmap="RdBu_r", vmin=-1, vmax=1, aspect="auto")
    ax.set_xticks(range(n))
    ax.set_yticks(range(n))
    ax.set_xticklabels(labels, rotation=45, ha="right")
    ax.set_yticklabels(labels)

    for i in range(n):
        for j in range(n):
            if not np.isnan(data[i, j]):
                ax.text(j, i, f"{data[i, j]:.2f}", ha="center", va="center", fontsize=8)

    fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04)
    ax.set_title(title)
    fig.tight_layout()
    return _save_fig(fig, output_path)


def plot_strategy_vs_benchmark_nav(
    daily_return_df: pd.DataFrame,
    output_path: Path,
    title: str = "Strategy vs Benchmark NAV",
) -> Path | None:
    """Plot strategy and benchmark cumulative NAV."""
    if daily_return_df.empty:
        return None
    fig, ax = plt.subplots(figsize=(10, 5))
    df = daily_return_df.sort_values("trade_date")
    if "strategy_nav" in df.columns:
        ax.plot(df["trade_date"], df["strategy_nav"], label="Strategy", linewidth=1.5)
    if "benchmark_nav" in df.columns:
        ax.plot(df["trade_date"], df["benchmark_nav"], label="Benchmark", linewidth=1.5)
    ax.set_xlabel("Trade Date")
    ax.set_ylabel("NAV")
    ax.set_title(title)
    ax.legend()
    fig.autofmt_xdate()
    return _save_fig(fig, output_path)


def plot_drawdown_curve(
    daily_return_df: pd.DataFrame,
    output_path: Path,
    title: str = "Strategy Drawdown",
) -> Path | None:
    """Plot strategy drawdown curve."""
    if daily_return_df.empty or "drawdown" not in daily_return_df.columns:
        return None
    fig, ax = plt.subplots(figsize=(10, 4))
    df = daily_return_df.sort_values("trade_date")
    ax.fill_between(df["trade_date"], df["drawdown"] * 100, 0, alpha=0.5, color="firebrick")
    ax.set_xlabel("Trade Date")
    ax.set_ylabel("Drawdown (%)")
    ax.set_title(title)
    fig.autofmt_xdate()
    return _save_fig(fig, output_path)


def plot_excess_nav(
    daily_return_df: pd.DataFrame,
    output_path: Path,
    title: str = "Excess NAV (Strategy / Benchmark)",
) -> Path | None:
    """Plot excess NAV curve."""
    if daily_return_df.empty or "excess_nav" not in daily_return_df.columns:
        return None
    fig, ax = plt.subplots(figsize=(10, 5))
    df = daily_return_df.sort_values("trade_date")
    ax.plot(df["trade_date"], df["excess_nav"], color="darkgreen", linewidth=1.5)
    ax.axhline(1.0, color="black", linestyle="--", linewidth=0.8)
    ax.set_xlabel("Trade Date")
    ax.set_ylabel("Excess NAV")
    ax.set_title(title)
    fig.autofmt_xdate()
    return _save_fig(fig, output_path)


def plot_yearly_returns(
    yearly_df: pd.DataFrame,
    output_path: Path,
    title: str = "Yearly Returns",
) -> Path | None:
    """Bar chart of yearly strategy, benchmark, and excess returns."""
    if yearly_df.empty:
        return None
    fig, ax = plt.subplots(figsize=(10, 5))
    df = yearly_df.copy()
    if "year" in df.columns:
        labels = df["year"].astype(str)
        x = np.arange(len(df))
    else:
        labels = df.index.astype(str)
        x = np.arange(len(df))
    w = 0.25
    if "strategy_return" in df.columns:
        ax.bar(x - w, df["strategy_return"] * 100, w, label="Strategy")
    if "benchmark_return" in df.columns:
        ax.bar(x, df["benchmark_return"] * 100, w, label="Benchmark")
    if "excess_return" in df.columns:
        ax.bar(x + w, df["excess_return"] * 100, w, label="Excess")
    ax.set_xticks(x)
    ax.set_xticklabels(labels)
    ax.set_ylabel("Return (%)")
    ax.set_title(title)
    ax.legend()
    ax.axhline(0, color="black", linewidth=0.6)
    fig.tight_layout()
    return _save_fig(fig, output_path)


def plot_turnover(
    turnover_df: pd.DataFrame,
    output_path: Path,
    title: str = "Portfolio Turnover by Rebalance",
) -> Path | None:
    """Bar chart of turnover per rebalance date."""
    if turnover_df.empty:
        return None
    fig, ax = plt.subplots(figsize=(10, 4))
    df = turnover_df.sort_values("trade_date")
    ax.bar(df["trade_date"], df["turnover"] * 100, width=20, color="steelblue", edgecolor="white")
    ax.set_xlabel("Trade Date")
    ax.set_ylabel("Turnover (%)")
    ax.set_title(title)
    fig.autofmt_xdate()
    return _save_fig(fig, output_path)


def generate_factor_test_figures(
    test_results: dict,
    figures_dir: Path,
) -> dict[str, Path | None]:
    """
    Generate all factor-test figures and return paths.

    Parameters
    ----------
    test_results : dict
        Output of factor_test.run_factor_tests.
    figures_dir : Path
        Output directory.

    Returns
    -------
    dict
        Figure name -> path mapping.
    """
    figures_dir = _ensure_dir(figures_dir)
    ic = test_results.get("ic_series", pd.DataFrame())
    ic_summary = test_results.get("ic_summary", pd.DataFrame())
    focus: list[str] = []
    if not ic_summary.empty and "rank_ic_ir" in ic_summary.columns:
        ranked = ic_summary.reindex(ic_summary["rank_ic_ir"].abs().sort_values(ascending=False).index)
        focus = ranked["factor"].head(3).tolist()

    paths = {
        "factor_ic_timeseries": plot_ic_timeseries(
            ic, figures_dir / "factor_ic_timeseries.png", value_col="ic",
            title="Factor IC Time Series",
        ),
        "factor_rank_ic_timeseries": plot_ic_timeseries(
            ic, figures_dir / "factor_rank_ic_timeseries.png", value_col="rank_ic",
            title="Factor Rank IC Time Series",
        ),
        "factor_ic_distribution": plot_ic_distribution(
            ic, figures_dir / "factor_ic_distribution.png", value_col="ic",
        ),
        "factor_rank_ic_distribution": plot_ic_distribution(
            ic, figures_dir / "factor_rank_ic_distribution.png", value_col="rank_ic",
            title="Factor Rank IC Distribution",
        ),
        "quantile_returns": plot_quantile_returns(
            test_results.get("quantile_summary", pd.DataFrame()),
            figures_dir / "quantile_returns.png",
            focus_factors=focus or None,
        ),
        "quantile_cumulative": plot_quantile_cumulative(
            test_results.get("quantile_cumulative", pd.DataFrame()),
            figures_dir / "quantile_cumulative_nav.png",
            focus_factors=focus or None,
        ),
        "factor_correlation_heatmap": plot_factor_correlation_heatmap(
            test_results.get("corr_matrix", pd.DataFrame()),
            figures_dir / "factor_correlation_heatmap.png",
        ),
    }
    return paths


def plot_robustness_sensitivity(
    df: pd.DataFrame,
    x_col: str,
    output_path: Path,
    title: str,
    x_label: str | None = None,
) -> Path | None:
    """
    Plot key robustness metrics as grouped bar subplots.

    Parameters
    ----------
    df : pd.DataFrame
        Robustness summary table.
    x_col : str
        Scenario parameter column (e.g. holding_number).
    output_path : Path
        Save path.
    title : str
        Figure title.
    x_label : str | None
        X-axis label override.

    Returns
    -------
    Path | None
        Saved path or None if empty input.
    """
    if df is None or df.empty or x_col not in df.columns:
        return None

    plot_df = df[df.get("status", "ok") == "ok"].copy() if "status" in df.columns else df.copy()
    if plot_df.empty:
        return None

    metrics = [
        ("annualized_return", "Annualized Return"),
        ("sharpe_ratio", "Sharpe Ratio"),
        ("max_drawdown", "Max Drawdown"),
        ("information_ratio", "Information Ratio"),
    ]
    fig, axes = plt.subplots(2, 2, figsize=(10, 7))
    axes_flat = axes.flatten()
    x_vals = plot_df[x_col].astype(str)

    for ax, (col, label) in zip(axes_flat, metrics):
        if col not in plot_df.columns:
            ax.set_visible(False)
            continue
        vals = plot_df[col].astype(float)
        display = vals * 100 if col in ("annualized_return", "max_drawdown") else vals
        ax.bar(x_vals, display, color="steelblue", edgecolor="white")
        ax.axhline(0, color="black", linewidth=0.6)
        ax.set_title(label)
        ax.set_xlabel(x_label or x_col)
        if col in ("annualized_return", "max_drawdown"):
            ax.set_ylabel("%")
        ax.tick_params(axis="x", rotation=15)

    fig.suptitle(title, y=1.02)
    fig.tight_layout()
    return _save_fig(fig, output_path)


def generate_robustness_figures(
    results: dict[str, pd.DataFrame],
    figures_dir: Path,
) -> dict[str, Path | None]:
    """
    Generate robustness sensitivity charts from result tables.

    Parameters
    ----------
    results : dict
        Output of run_all_robustness_tests.
    figures_dir : Path
        Output directory.

    Returns
    -------
    dict
        Figure name -> path.
    """
    figures_dir = _ensure_dir(figures_dir)
    return {
        "robustness_holding_number": plot_robustness_sensitivity(
            results.get("robustness_holding_number", pd.DataFrame()),
            "holding_number",
            figures_dir / "robustness_holding_number.png",
            title="Robustness: Holding Number (Top N)",
            x_label="Top N",
        ),
        "robustness_transaction_cost": plot_robustness_sensitivity(
            results.get("robustness_transaction_cost", pd.DataFrame()),
            "transaction_cost",
            figures_dir / "robustness_transaction_cost.png",
            title="Robustness: Transaction Cost",
            x_label="Cost scale",
        ),
        "robustness_rebalance_frequency": plot_robustness_sensitivity(
            results.get("robustness_rebalance_frequency", pd.DataFrame()),
            "rebalance_frequency",
            figures_dir / "robustness_rebalance_frequency.png",
            title="Robustness: Rebalance Frequency",
            x_label="Frequency",
        ),
    }
