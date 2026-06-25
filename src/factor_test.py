"""
Single-factor testing: IC, Rank IC, quantile returns, correlation analysis.
"""

from __future__ import annotations

import logging
from typing import Iterable

import numpy as np
import pandas as pd
from scipy import stats

from src.utils import ensure_datetime

logger = logging.getLogger(__name__)


def calculate_ic(
    factor_df: pd.DataFrame,
    factor_cols: Iterable[str],
    return_col: str = "forward_return_1m",
) -> pd.DataFrame:
    """
    Compute Pearson IC and Spearman Rank IC per factor per trade_date.

    Parameters
    ----------
    factor_df : pd.DataFrame
        Panel with factor values and forward returns.
    factor_cols : Iterable[str]
        Factor column names.
    return_col : str
        Forward return column for IC calculation.

    Returns
    -------
    pd.DataFrame
        Columns: trade_date, factor, ic, rank_ic, n_obs.
    """
    df = factor_df.copy()
    df["trade_date"] = ensure_datetime(df["trade_date"])
    cols = [c for c in factor_cols if c in df.columns]

    if return_col not in df.columns:
        logger.warning("Return column %s not found — IC will be empty", return_col)
        return pd.DataFrame(columns=["trade_date", "factor", "ic", "rank_ic", "n_obs"])

    records: list[dict] = []
    for dt, grp in df.groupby("trade_date"):
        ret = grp[return_col]
        for col in cols:
            fac = grp[col]
            valid = fac.notna() & ret.notna()
            n = int(valid.sum())
            if n < 5:
                records.append(
                    {"trade_date": dt, "factor": col, "ic": np.nan, "rank_ic": np.nan, "n_obs": n}
                )
                continue
            ic, _ = stats.pearsonr(fac[valid], ret[valid])
            rank_ic, _ = stats.spearmanr(fac[valid], ret[valid])
            records.append(
                {
                    "trade_date": dt,
                    "factor": col,
                    "ic": ic,
                    "rank_ic": rank_ic,
                    "n_obs": n,
                }
            )

    if not records:
        return pd.DataFrame(columns=["trade_date", "factor", "ic", "rank_ic", "n_obs"])

    return pd.DataFrame(records).sort_values(["factor", "trade_date"]).reset_index(drop=True)


def summarize_ic(ic_series_df: pd.DataFrame) -> pd.DataFrame:
    """
    Summarize IC time series into per-factor statistics.

    Parameters
    ----------
    ic_series_df : pd.DataFrame
        Output of calculate_ic.

    Returns
    -------
    pd.DataFrame
        Columns: factor, ic_mean, ic_std, ic_ir, ic_positive_ratio,
        rank_ic_mean, rank_ic_std, rank_ic_ir, rank_ic_positive_ratio,
        t_stat, p_value, n_periods.
    """
    if ic_series_df.empty:
        return pd.DataFrame()

    rows: list[dict] = []
    for factor, grp in ic_series_df.groupby("factor"):
        ic = grp["ic"].dropna()
        ric = grp["rank_ic"].dropna()

        ic_mean = ic.mean() if len(ic) else np.nan
        ic_std = ic.std(ddof=1) if len(ic) > 1 else np.nan
        ric_mean = ric.mean() if len(ric) else np.nan
        ric_std = ric.std(ddof=1) if len(ric) > 1 else np.nan

        ic_ir = ic_mean / ic_std if ic_std and ic_std != 0 else np.nan
        ric_ir = ric_mean / ric_std if ric_std and ric_std != 0 else np.nan

        t_stat, p_value = (np.nan, np.nan)
        if len(ic) > 2 and ic_std and ic_std != 0:
            t_stat, p_value = stats.ttest_1samp(ic, 0, nan_policy="omit")

        rows.append(
            {
                "factor": factor,
                "ic_mean": ic_mean,
                "ic_std": ic_std,
                "ic_ir": ic_ir,
                "ic_positive_ratio": (ic > 0).mean() if len(ic) else np.nan,
                "rank_ic_mean": ric_mean,
                "rank_ic_std": ric_std,
                "rank_ic_ir": ric_ir,
                "rank_ic_positive_ratio": (ric > 0).mean() if len(ric) else np.nan,
                "t_stat": t_stat,
                "p_value": p_value,
                "n_periods": len(grp),
            }
        )

    return pd.DataFrame(rows).sort_values("factor").reset_index(drop=True)


def quantile_return_test(
    factor_df: pd.DataFrame,
    factor_col: str,
    return_col: str = "forward_return_1m",
    n_quantiles: int = 5,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """
    Quintile (or n-quantile) portfolio return test for one factor.

    Each trade_date, sort stocks into quantiles by factor value and compute
    mean forward return per group. Also computes Q_high - Q_low long-short spread.

    Parameters
    ----------
    factor_df : pd.DataFrame
        Factor panel with forward returns.
    factor_col : str
        Factor to test.
    return_col : str
        Forward return column.
    n_quantiles : int
        Number of quantile groups.

    Returns
    -------
    tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]
        period_returns: trade_date, quantile, mean_return
        summary_returns: quantile, mean_return, annualized_return
        cumulative_ls: trade_date, q_high, q_low, long_short, cum_long_short
    """
    df = factor_df.copy()
    if return_col not in df.columns:
        logger.warning("Return column %s missing — quantile test skipped for %s", return_col, factor_col)
        empty = pd.DataFrame()
        return empty, empty, empty

    df = df[["trade_date", "ticker", factor_col, return_col]].copy()
    df["trade_date"] = ensure_datetime(df["trade_date"])
    df = df.dropna(subset=[factor_col, return_col])

    period_rows: list[dict] = []
    ls_rows: list[dict] = []

    for dt, grp in df.groupby("trade_date"):
        if len(grp) < n_quantiles * 2:
            continue
        try:
            grp = grp.copy()
            grp["quantile"] = pd.qcut(
                grp[factor_col].rank(method="first"),
                q=n_quantiles,
                labels=list(range(1, n_quantiles + 1)),
            )
        except ValueError:
            continue

        means = grp.groupby("quantile", observed=True)[return_col].mean()
        for q, ret in means.items():
            period_rows.append(
                {"trade_date": dt, "factor": factor_col, "quantile": int(q), "mean_return": ret}
            )

        q_high = means.max()
        q_low = means.min()
        ls_rows.append(
            {
                "trade_date": dt,
                "factor": factor_col,
                "q_high": q_high,
                "q_low": q_low,
                "long_short": q_high - q_low,
            }
        )

    period_returns = pd.DataFrame(period_rows)
    cumulative_ls = pd.DataFrame(ls_rows)
    if not cumulative_ls.empty:
        cumulative_ls = cumulative_ls.sort_values("trade_date")
        cumulative_ls["cum_q_high"] = (1 + cumulative_ls["q_high"]).cumprod()
        cumulative_ls["cum_q_low"] = (1 + cumulative_ls["q_low"]).cumprod()
        cumulative_ls["cum_long_short"] = (1 + cumulative_ls["long_short"]).cumprod()

    summary_rows: list[dict] = []
    if not period_returns.empty:
        for q, g in period_returns.groupby("quantile"):
            mr = g["mean_return"].mean()
            summary_rows.append(
                {
                    "factor": factor_col,
                    "quantile": int(q),
                    "mean_return": mr,
                    "annualized_return": mr * 12 if mr == mr else np.nan,
                }
            )
    summary_returns = pd.DataFrame(summary_rows)

    return period_returns, summary_returns, cumulative_ls


def factor_correlation_analysis(
    factor_df: pd.DataFrame,
    factor_cols: Iterable[str],
) -> pd.DataFrame:
    """
    Compute average cross-sectional correlation matrix across trade dates.

    Parameters
    ----------
    factor_df : pd.DataFrame
        Factor panel (typically preprocessed factors).
    factor_cols : Iterable[str]
        Factor columns.

    Returns
    -------
    pd.DataFrame
        Square correlation matrix (factor x factor).
    """
    cols = [c for c in factor_cols if c in factor_df.columns]
    if not cols:
        return pd.DataFrame()

    corr_sum = pd.DataFrame(0.0, index=cols, columns=cols)
    count = 0

    for _, grp in factor_df.groupby("trade_date"):
        sub = grp[cols].dropna(how="all")
        if len(sub) < 5:
            continue
        c = sub.corr(method="pearson").reindex(index=cols, columns=cols)
        for col in cols:
            c.loc[col, col] = 1.0
        corr_sum = corr_sum.add(c.fillna(0), fill_value=0)
        count += 1

    if count == 0:
        return pd.DataFrame(np.nan, index=cols, columns=cols)

    avg = corr_sum / count
    for col in cols:
        avg.loc[col, col] = 1.0
    return avg.round(4)


def run_factor_tests(
    factor_df: pd.DataFrame,
    processed_factor_df: pd.DataFrame,
    factor_cols: Iterable[str],
    return_col: str = "forward_return_1m",
    n_quantiles: int = 5,
) -> dict[str, pd.DataFrame]:
    """
    Run full single-factor test suite.

    Parameters
    ----------
    factor_df : pd.DataFrame
        Raw factor panel (for forward returns).
    processed_factor_df : pd.DataFrame
        Preprocessed factors for IC and correlation.
    factor_cols : Iterable[str]
        Factor names to test.
    return_col : str
        Forward return column.
    n_quantiles : int
        Quantile groups.

    Returns
    -------
    dict
        Keys: ic_series, ic_summary, corr_matrix, quantile_period, quantile_summary,
        quantile_cumulative (concatenated across factors).
    """
    cols = [c for c in factor_cols if c in processed_factor_df.columns]

    # Merge forward return into processed panel for testing (label only, not a factor)
    test_panel = processed_factor_df.copy()
    if return_col in test_panel.columns:
        test_panel = test_panel.drop(columns=[return_col])

    has_forward = return_col in factor_df.columns
    if has_forward:
        fwd = factor_df[["trade_date", "ticker", return_col]].drop_duplicates(
            subset=["trade_date", "ticker"]
        )
        test_panel = test_panel.merge(fwd, on=["trade_date", "ticker"], how="left")
    else:
        logger.warning("No %s in factor_df — IC/quantile tests will be limited", return_col)

    ic_series = calculate_ic(test_panel, cols, return_col=return_col) if has_forward else pd.DataFrame()
    ic_summary = summarize_ic(ic_series)
    corr_matrix = factor_correlation_analysis(test_panel, cols)

    q_period_list: list[pd.DataFrame] = []
    q_summary_list: list[pd.DataFrame] = []
    q_cum_list: list[pd.DataFrame] = []

    if has_forward and return_col in test_panel.columns:
        for col in cols:
            qp, qs, qc = quantile_return_test(test_panel, col, return_col, n_quantiles)
            if not qp.empty:
                q_period_list.append(qp)
            if not qs.empty:
                q_summary_list.append(qs)
            if not qc.empty:
                q_cum_list.append(qc)

    return {
        "ic_series": ic_series,
        "ic_summary": ic_summary,
        "corr_matrix": corr_matrix,
        "quantile_period": pd.concat(q_period_list, ignore_index=True) if q_period_list else pd.DataFrame(),
        "quantile_summary": pd.concat(q_summary_list, ignore_index=True) if q_summary_list else pd.DataFrame(),
        "quantile_cumulative": pd.concat(q_cum_list, ignore_index=True) if q_cum_list else pd.DataFrame(),
        "test_panel": test_panel,
    }
