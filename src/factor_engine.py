"""
Factor construction engine.

Builds cross-sectional factor panels at rebalance signal dates using only
information available on or before each trade_date. Computes raw factor values,
forward returns for IC testing, and multi-factor composite scores.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Iterable

import numpy as np
import pandas as pd

from src.config import load_config
from src.utils import ensure_datetime, normalize_ticker, save_dataframe

logger = logging.getLogger(__name__)

FACTOR_COLS = ["EP", "BP", "ROE", "LOW_DEBT", "MOM_60_5", "LOW_VOL_20", "SIZE"]


def get_rebalance_dates(
    price_df: pd.DataFrame,
    frequency: str = "monthly",
    trade_calendar: pd.DataFrame | None = None,
) -> pd.DatetimeIndex:
    """
    Derive rebalance signal dates from price panel or trade calendar.

    Parameters
    ----------
    price_df : pd.DataFrame
        Must contain trade_date.
    frequency : str
        'monthly', 'bi-monthly', or 'quarterly'.
    trade_calendar : pd.DataFrame | None
        Optional open-day calendar with trade_date column.

    Returns
    -------
    pd.DatetimeIndex
        Sorted unique rebalance dates (last trading day of each period).
    """
    if trade_calendar is not None and not trade_calendar.empty:
        dates = ensure_datetime(trade_calendar["trade_date"]).drop_duplicates().sort_values()
    else:
        dates = ensure_datetime(price_df["trade_date"]).drop_duplicates().sort_values()

    df = pd.DataFrame({"trade_date": dates})
    df["year"] = df["trade_date"].dt.year
    df["month"] = df["trade_date"].dt.month
    df["quarter"] = df["trade_date"].dt.quarter

    if frequency == "monthly":
        rebalance = df.groupby(["year", "month"])["trade_date"].max()
    elif frequency == "bi-monthly":
        df["bi_month"] = (df["month"] - 1) // 2
        rebalance = df.groupby(["year", "bi_month"])["trade_date"].max()
    elif frequency == "quarterly":
        rebalance = df.groupby(["year", "quarter"])["trade_date"].max()
    else:
        raise ValueError(f"Unsupported rebalance frequency: {frequency}")

    return pd.DatetimeIndex(rebalance.sort_values().values)


def _compute_price_factors(price: pd.DataFrame) -> pd.DataFrame:
    """
    Compute MOM_60_5 and LOW_VOL_20 from price panel (grouped by ticker).

    Parameters
    ----------
    price : pd.DataFrame
        Sorted price panel with adj_close, daily_return.

    Returns
    -------
    pd.DataFrame
        Input with MOM_60_5, LOW_VOL_20 columns added.
    """
    df = price.sort_values(["ticker", "trade_date"]).copy()
    g = df.groupby("ticker", group_keys=False)

    df["MOM_60_5"] = g["adj_close"].transform(
        lambda s: s.shift(5) / s.shift(60) - 1
    )
    vol20 = g["daily_return"].transform(lambda s: s.rolling(20, min_periods=15).std())
    df["LOW_VOL_20"] = -vol20
    return df


def _compute_valuation_factors(merged: pd.DataFrame) -> pd.DataFrame:
    """Compute EP, BP, SIZE from valuation fields."""
    df = merged.copy()
    if "pe_ttm" in df.columns:
        df["EP"] = np.where(df["pe_ttm"] > 0, 1.0 / df["pe_ttm"], np.nan)
    else:
        df["EP"] = np.nan

    if "pb" in df.columns:
        df["BP"] = np.where(df["pb"] > 0, 1.0 / df["pb"], np.nan)
    else:
        df["BP"] = np.nan

    if "roe" in df.columns:
        df["ROE"] = pd.to_numeric(df["roe"], errors="coerce")
    else:
        df["ROE"] = np.nan

    if "debt_to_assets" in df.columns:
        df["LOW_DEBT"] = -pd.to_numeric(df["debt_to_assets"], errors="coerce")
    else:
        df["LOW_DEBT"] = np.nan

    if "total_mv" in df.columns:
        mv = pd.to_numeric(df["total_mv"], errors="coerce")
        df["SIZE"] = np.nan
        valid = mv > 0
        df.loc[valid, "SIZE"] = -np.log(mv.loc[valid])
    else:
        df["SIZE"] = np.nan

    return df


def merge_factor_inputs(
    price_df: pd.DataFrame,
    fundamental_df: pd.DataFrame,
    industry_df: pd.DataFrame | None = None,
    tradable_only: bool = True,
) -> pd.DataFrame:
    """
    Merge price, fundamental, and industry into a daily panel for factor construction.

    Fundamentals are merged on (ticker, trade_date). Industry is static per ticker.

    Parameters
    ----------
    price_df : pd.DataFrame
        Processed price panel.
    fundamental_df : pd.DataFrame
        Processed fundamental panel (daily valuation + asof financials).
    industry_df : pd.DataFrame | None
        ticker -> industry mapping.
    tradable_only : bool
        If True, keep only rows where is_tradable is True.

    Returns
    -------
    pd.DataFrame
        Daily panel with inputs for factor computation.
    """
    price = price_df.copy()
    price["trade_date"] = ensure_datetime(price["trade_date"])
    price["ticker"] = price["ticker"].map(normalize_ticker)

    if tradable_only and "is_tradable" in price.columns:
        price = price[price["is_tradable"]].copy()

    fund_cols = [
        "trade_date", "ticker", "pe_ttm", "pb", "roe",
        "debt_to_assets", "net_profit", "book_value", "total_mv", "circ_mv",
    ]
    if fundamental_df is not None and not fundamental_df.empty:
        fund = fundamental_df.copy()
        fund["trade_date"] = ensure_datetime(fund["trade_date"])
        fund["ticker"] = fund["ticker"].map(normalize_ticker)
        use_cols = [c for c in fund_cols if c in fund.columns]
        merged = price.merge(
            fund[use_cols].drop_duplicates(subset=["ticker", "trade_date"]),
            on=["ticker", "trade_date"],
            how="left",
        )
    else:
        merged = price

    if industry_df is not None and not industry_df.empty:
        ind = industry_df[["ticker", "industry"]].drop_duplicates("ticker").copy()
        ind["ticker"] = ind["ticker"].map(normalize_ticker)
        merged = merged.merge(ind, on="ticker", how="left")
    else:
        merged["industry"] = np.nan

    merged = _compute_price_factors(merged)
    merged = _compute_valuation_factors(merged)
    return merged.sort_values(["trade_date", "ticker"]).reset_index(drop=True)


def compute_forward_return_1m(
    price_df: pd.DataFrame,
    rebalance_dates: pd.DatetimeIndex | Iterable[pd.Timestamp],
) -> pd.DataFrame:
    """
    Compute next-period forward return for factor testing (NOT used in scoring).

    Signal on rebalance_date (trade_date); holding period is from execution_date
    (next trading day after signal) to next_rebalance_execution_date
    (next trading day after the following rebalance signal).

    Parameters
    ----------
    price_df : pd.DataFrame
        Price panel with adj_close.
    rebalance_dates : DatetimeIndex | Iterable
        Rebalance signal dates in ascending order.

    Returns
    -------
    pd.DataFrame
        Columns: trade_date, ticker, forward_return_1m.
    """
    from src.portfolio import next_trading_day

    dates = pd.DatetimeIndex(sorted(set(pd.to_datetime(list(rebalance_dates)))))
    if len(dates) < 2:
        return pd.DataFrame(columns=["trade_date", "ticker", "forward_return_1m"])

    price = price_df.copy()
    price["trade_date"] = ensure_datetime(price["trade_date"])
    price["ticker"] = price["ticker"].map(normalize_ticker)
    trade_dates = pd.DatetimeIndex(sorted(price["trade_date"].unique()))
    close_pivot = price.pivot(index="trade_date", columns="ticker", values="adj_close")

    rows: list[pd.DataFrame] = []
    for i in range(len(dates) - 1):
        sig_date = dates[i]
        exec_date = next_trading_day(sig_date, trade_dates)
        next_sig = dates[i + 1]
        next_exec = next_trading_day(next_sig, trade_dates)
        if exec_date is None or next_exec is None:
            continue
        if exec_date not in close_pivot.index or next_exec not in close_pivot.index:
            continue
        c0 = close_pivot.loc[exec_date]
        c1 = close_pivot.loc[next_exec]
        fwd = c1 / c0 - 1
        tmp = fwd.reset_index()
        tmp.columns = ["ticker", "forward_return_1m"]
        tmp["trade_date"] = sig_date
        rows.append(tmp)

    if not rows:
        return pd.DataFrame(columns=["trade_date", "ticker", "forward_return_1m"])

    out = pd.concat(rows, ignore_index=True)
    return out[["trade_date", "ticker", "forward_return_1m"]]


def build_factor_df(
    price_df: pd.DataFrame,
    fundamental_df: pd.DataFrame,
    industry_df: pd.DataFrame | None = None,
    rebalance_frequency: str = "monthly",
    trade_calendar: pd.DataFrame | None = None,
    include_forward_return: bool = True,
    tradable_only: bool = True,
) -> pd.DataFrame:
    """
    Build cross-sectional factor table at each rebalance signal date.

    Parameters
    ----------
    price_df : pd.DataFrame
        Processed price data.
    fundamental_df : pd.DataFrame
        Processed fundamental data.
    industry_df : pd.DataFrame | None
        Industry mapping.
    rebalance_frequency : str
        Rebalance frequency for signal dates.
    trade_calendar : pd.DataFrame | None
        Optional trading calendar.
    include_forward_return : bool
        Attach forward_return_1m for factor testing.
    tradable_only : bool
        Restrict to tradable stocks.

    Returns
    -------
    pd.DataFrame
        factor_df at rebalance dates with raw factor columns.
    """
    daily = merge_factor_inputs(
        price_df, fundamental_df, industry_df, tradable_only=tradable_only
    )
    rebalance_dates = get_rebalance_dates(daily, rebalance_frequency, trade_calendar)

    factor_cols = [c for c in FACTOR_COLS if c in daily.columns]
    meta_cols = ["trade_date", "ticker", "industry", "total_mv"]
    keep = meta_cols + factor_cols
    keep = [c for c in keep if c in daily.columns]

    panel = daily[daily["trade_date"].isin(rebalance_dates)][keep].copy()

    if include_forward_return:
        fwd = compute_forward_return_1m(price_df, rebalance_dates)
        panel = panel.merge(fwd, on=["trade_date", "ticker"], how="left")

    logger.info(
        "Built factor_df: %d rows, %d rebalance dates, %d tickers",
        len(panel),
        panel["trade_date"].nunique(),
        panel["ticker"].nunique(),
    )
    return panel.sort_values(["trade_date", "ticker"]).reset_index(drop=True)


def equal_weight_score(
    processed_factor_df: pd.DataFrame,
    factor_cols: Iterable[str] | None = None,
    missing_ratio_threshold: float = 0.6,
) -> pd.DataFrame:
    """
    Compute equal-weight multi-factor score from preprocessed factors.

    Parameters
    ----------
    processed_factor_df : pd.DataFrame
        Output of factor_preprocess.preprocess_factors (contains processed factor cols).
    factor_cols : Iterable[str] | None
        Factor names; defaults to FACTOR_COLS present in df.
    missing_ratio_threshold : float
        Exclude factor from a date if missing ratio exceeds threshold.

    Returns
    -------
    pd.DataFrame
        trade_date, ticker, score, and factor_used columns.
    """
    cols = list(factor_cols) if factor_cols else [c for c in FACTOR_COLS if c in processed_factor_df.columns]
    df = processed_factor_df.copy()
    scores: list[pd.DataFrame] = []

    for dt, grp in df.groupby("trade_date"):
        active_cols: list[str] = []
        for col in cols:
            miss_ratio = grp[col].isna().mean() if col in grp.columns else 1.0
            if miss_ratio <= missing_ratio_threshold:
                active_cols.append(col)
        if not active_cols:
            tmp = grp[["trade_date", "ticker"]].copy()
            tmp["score"] = np.nan
            tmp["n_factors"] = 0
            scores.append(tmp)
            continue
        tmp = grp[["trade_date", "ticker"] + active_cols].copy()
        tmp["score"] = tmp[active_cols].mean(axis=1, skipna=True)
        tmp["n_factors"] = tmp[active_cols].notna().sum(axis=1)
        scores.append(tmp[["trade_date", "ticker", "score", "n_factors"]])

    return pd.concat(scores, ignore_index=True)


def rolling_ic_weight_score(
    processed_factor_df: pd.DataFrame,
    ic_series_df: pd.DataFrame,
    factor_cols: Iterable[str] | None = None,
    lookback_months: int = 12,
    missing_ratio_threshold: float = 0.6,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    IC-weighted multi-factor score using historical Rank IC only (no look-ahead).

    weight_i = rank_ic_mean_i / sum(abs(rank_ic_mean_i))

    Parameters
    ----------
    processed_factor_df : pd.DataFrame
        Preprocessed factor panel.
    ic_series_df : pd.DataFrame
        From factor_test.calculate_ic: trade_date, factor, rank_ic.
    factor_cols : Iterable[str] | None
        Factors to combine.
    lookback_months : int
        Months of historical IC for weight estimation.
    missing_ratio_threshold : float
        Skip factors with high missing ratio on a given date.

    Returns
    -------
    tuple[pd.DataFrame, pd.DataFrame]
        score_df (trade_date, ticker, score) and factor_weights (trade_date, factor, weight).
    """
    cols = list(factor_cols) if factor_cols else [c for c in FACTOR_COLS if c in processed_factor_df.columns]
    ic = ic_series_df.copy()
    ic["trade_date"] = ensure_datetime(ic["trade_date"])

    rebalance_dates = sorted(processed_factor_df["trade_date"].unique())
    weight_records: list[dict] = []
    score_frames: list[pd.DataFrame] = []

    for i, dt in enumerate(rebalance_dates):
        dt = pd.Timestamp(dt)
        hist_start = dt - pd.DateOffset(months=lookback_months)
        hist_ic = ic[(ic["trade_date"] >= hist_start) & (ic["trade_date"] < dt)]

        grp = processed_factor_df[processed_factor_df["trade_date"] == dt].copy()
        active_cols: list[str] = []
        for col in cols:
            if col not in grp.columns:
                continue
            if grp[col].isna().mean() > missing_ratio_threshold:
                continue
            active_cols.append(col)

        if hist_ic.empty or len(hist_ic["trade_date"].unique()) < 3:
            # insufficient IC history -> equal weight
            weights = {c: 1.0 / len(active_cols) for c in active_cols} if active_cols else {}
            method = "equal_weight_fallback"
        else:
            ic_mean = (
                hist_ic.groupby("factor")["rank_ic"]
                .mean()
                .reindex(active_cols)
                .fillna(0)
            )
            denom = ic_mean.abs().sum()
            if denom == 0:
                weights = {c: 1.0 / len(active_cols) for c in active_cols} if active_cols else {}
                method = "equal_weight_fallback"
            else:
                weights = (ic_mean / denom).to_dict()
                method = "rolling_ic_weight"

        for col, w in weights.items():
            weight_records.append(
                {"trade_date": dt, "factor": col, "weight": w, "method": method}
            )

        if not active_cols:
            tmp = grp[["trade_date", "ticker"]].copy()
            tmp["score"] = np.nan
            score_frames.append(tmp)
            continue

        score = np.zeros(len(grp))
        for col in active_cols:
            w = weights.get(col, 0)
            score += grp[col].fillna(0).values * w
        tmp = grp[["trade_date", "ticker"]].copy()
        tmp["score"] = score
        score_frames.append(tmp)

    weights_df = pd.DataFrame(weight_records)
    score_df = pd.concat(score_frames, ignore_index=True)
    return score_df, weights_df


class FactorEngine:
    """
    High-level factor construction orchestrator.

    Parameters
    ----------
    config : dict | None
        Parsed config.yaml.
    config_path : str | None
        Path to config file.
    """

    def __init__(self, config: dict | None = None, config_path: str | None = None):
        self.config = config or load_config(config_path)
        self.factor_cfg = self.config.get("factors", {})
        self.backtest_cfg = self.config.get("backtest", {})

    def build(
        self,
        price_df: pd.DataFrame,
        fundamental_df: pd.DataFrame,
        industry_df: pd.DataFrame | None = None,
        trade_calendar: pd.DataFrame | None = None,
    ) -> pd.DataFrame:
        """
        Build raw factor_df using project config.

        Returns
        -------
        pd.DataFrame
            factor_df at rebalance signal dates.
        """
        freq = self.backtest_cfg.get("rebalance_frequency", "monthly")
        return build_factor_df(
            price_df,
            fundamental_df,
            industry_df,
            rebalance_frequency=freq,
            trade_calendar=trade_calendar,
            include_forward_return=True,
        )

    def score(
        self,
        processed_factor_df: pd.DataFrame,
        ic_series_df: pd.DataFrame | None = None,
    ) -> tuple[pd.DataFrame, pd.DataFrame | None]:
        """
        Compute multi-factor scores per config combine method.

        Returns
        -------
        tuple
            score_df and optional factor_weights_df.
        """
        method = self.factor_cfg.get("factor_combine_method", "equal_weight")
        threshold = self.factor_cfg.get("missing_ratio_threshold", 0.6)
        cols = self.factor_cfg.get("use_factors", FACTOR_COLS)

        if method == "rolling_ic_weight" and ic_series_df is not None:
            score_df, weights_df = rolling_ic_weight_score(
                processed_factor_df,
                ic_series_df,
                factor_cols=cols,
                lookback_months=self.factor_cfg.get("ic_weight_lookback_months", 12),
                missing_ratio_threshold=threshold,
            )
            return score_df, weights_df

        score_df = equal_weight_score(
            processed_factor_df,
            factor_cols=cols,
            missing_ratio_threshold=threshold,
        )
        return score_df, None

    def save_outputs(
        self,
        factor_df: pd.DataFrame,
        processed_factor_df: pd.DataFrame,
        score_df: pd.DataFrame,
        output_dir: str | Path,
    ) -> None:
        """Save factor tables to output directory."""
        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)
        save_dataframe(factor_df, out / "factor_df")
        save_dataframe(processed_factor_df, out / "processed_factor_df")
        save_dataframe(score_df, out / "multi_factor_score")
