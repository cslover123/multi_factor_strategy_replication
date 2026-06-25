"""
Portfolio construction: Top-N selection and weight assignment.

Signal is generated on rebalance_date; execution occurs on the next trading day.
"""

from __future__ import annotations

import logging
from typing import Iterable

import numpy as np
import pandas as pd

from src.utils import ensure_datetime, normalize_ticker

logger = logging.getLogger(__name__)


def next_trading_day(
    signal_date: pd.Timestamp,
    trade_dates: pd.DatetimeIndex | Iterable[pd.Timestamp],
) -> pd.Timestamp | None:
    """
    Return the first trading day strictly after signal_date.

    Parameters
    ----------
    signal_date : pd.Timestamp
        Rebalance signal date.
    trade_dates : DatetimeIndex | Iterable
        Sorted trading calendar.

    Returns
    -------
    pd.Timestamp | None
        Next trading day or None if not found.
    """
    dates = pd.DatetimeIndex(sorted(pd.to_datetime(list(trade_dates))))
    signal_date = pd.Timestamp(signal_date)
    future = dates[dates > signal_date]
    return future[0] if len(future) else None


def select_top_n_stocks(
    score_df: pd.DataFrame,
    n: int = 50,
    score_col: str = "score",
) -> pd.DataFrame:
    """
    Select Top N stocks by score at each rebalance date.

    Parameters
    ----------
    score_df : pd.DataFrame
        Columns: trade_date, ticker, score.
    n : int
        Number of stocks to hold.
    score_col : str
        Score column name.

    Returns
    -------
    pd.DataFrame
        Selected rows with rank column.
    """
    df = score_df.copy()
    df["trade_date"] = ensure_datetime(df["trade_date"])
    df["ticker"] = df["ticker"].map(normalize_ticker)
    df = df.dropna(subset=[score_col])

    selected: list[pd.DataFrame] = []
    for dt, grp in df.groupby("trade_date"):
        top = grp.nlargest(n, score_col).copy()
        top["rank"] = range(1, len(top) + 1)
        selected.append(top)

    if not selected:
        return pd.DataFrame(columns=["trade_date", "ticker", score_col, "rank"])

    return pd.concat(selected, ignore_index=True)


def generate_equal_weight_portfolio(selected_df: pd.DataFrame) -> pd.DataFrame:
    """
    Assign equal weight to each selected stock per rebalance date.

    Parameters
    ----------
    selected_df : pd.DataFrame
        Output of select_top_n_stocks.

    Returns
    -------
    pd.DataFrame
        Adds target_weight = 1 / n_stocks.
    """
    df = selected_df.copy()
    counts = df.groupby("trade_date")["ticker"].transform("count")
    df["target_weight"] = 1.0 / counts.replace(0, np.nan)
    return df


def generate_score_weighted_portfolio(
    selected_df: pd.DataFrame,
    score_col: str = "score",
    max_weight: float = 0.05,
) -> pd.DataFrame:
    """
    Score-weighted portfolio with per-name weight cap.

    Parameters
    ----------
    selected_df : pd.DataFrame
        Selected stocks with scores.
    score_col : str
        Score column.
    max_weight : float
        Maximum weight per stock (default 5%).

    Returns
    -------
    pd.DataFrame
        With target_weight column summing to 1 per date.
    """
    df = selected_df.copy()
    weights: list[pd.Series] = []

    for _, grp in df.groupby("trade_date"):
        scores = grp[score_col].clip(lower=0).fillna(0)
        if scores.sum() <= 0:
            w = pd.Series(1.0 / len(grp), index=grp.index)
        else:
            w = scores / scores.sum()
        # Apply cap and renormalize iteratively
        w = w.clip(upper=max_weight)
        for _ in range(10):
            excess = 1.0 - w.sum()
            if abs(excess) < 1e-8:
                break
            uncapped = w < max_weight - 1e-10
            if not uncapped.any():
                w = w / w.sum()
                break
            w.loc[uncapped] += excess * (w.loc[uncapped] / w.loc[uncapped].sum())
            w = w.clip(upper=max_weight)
        weights.append(w)

    df["target_weight"] = pd.concat(weights).sort_index()
    df["target_weight"] = df["target_weight"] / df.groupby("trade_date")["target_weight"].transform("sum")
    return df


def build_holdings(
    score_df: pd.DataFrame,
    price_df: pd.DataFrame,
    n: int = 50,
    weighting_method: str = "equal_weight",
    max_weight: float = 0.05,
) -> pd.DataFrame:
    """
    Build holdings table with rebalance_date, execution_date, and target weights.

    Non-tradable names on execution_date are dropped and weights renormalized.

    Parameters
    ----------
    score_df : pd.DataFrame
        Multi-factor scores (trade_date = signal date).
    price_df : pd.DataFrame
        Daily price with is_tradable flag.
    n : int
        Top N stocks.
    weighting_method : str
        'equal_weight' or 'score_weight'.
    max_weight : float
        Cap for score-weighted method.

    Returns
    -------
    pd.DataFrame
        rebalance_date, execution_date, ticker, score, target_weight.
    """
    selected = select_top_n_stocks(score_df, n=n)
    if selected.empty:
        return pd.DataFrame(
            columns=["rebalance_date", "execution_date", "ticker", "score", "target_weight"]
        )

    if weighting_method == "score_weight":
        selected = generate_score_weighted_portfolio(selected, max_weight=max_weight)
    else:
        selected = generate_equal_weight_portfolio(selected)

    price = price_df.copy()
    price["trade_date"] = ensure_datetime(price["trade_date"])
    price["ticker"] = price["ticker"].map(normalize_ticker)
    trade_dates = pd.DatetimeIndex(price["trade_date"].unique())

    tradable_lookup = price.set_index(["trade_date", "ticker"])["is_tradable"].to_dict()
    price_lookup = price.set_index(["trade_date", "ticker"])

    records: list[dict] = []
    for rebalance_date, grp in selected.groupby("trade_date"):
        exec_date = next_trading_day(rebalance_date, trade_dates)
        if exec_date is None:
            logger.warning("No execution date after %s — skip rebalance", rebalance_date)
            continue

        valid_rows: list[dict] = []
        for _, row in grp.iterrows():
            ticker = row["ticker"]
            key = (exec_date, ticker)
            is_tradable = tradable_lookup.get(key, False)
            if not is_tradable:
                # fallback: has price row with positive amount/close
                if key in price_lookup.index:
                    pr = price_lookup.loc[key]
                    vol_ok = pd.notna(pr.get("volume", 0)) and pr.get("volume", 0) > 0
                    amt_ok = pd.notna(pr.get("amount", 0)) and pr.get("amount", 0) > 0
                    is_tradable = pd.notna(pr.get("close")) and (vol_ok or amt_ok)
            if is_tradable:
                valid_rows.append(
                    {
                        "rebalance_date": rebalance_date,
                        "execution_date": exec_date,
                        "ticker": ticker,
                        "score": row.get("score", np.nan),
                        "target_weight": row["target_weight"],
                    }
                )

        if not valid_rows:
            logger.warning("No tradable names on %s for signal %s", exec_date, rebalance_date)
            continue

        # Renormalize weights
        total_w = sum(r["target_weight"] for r in valid_rows)
        for r in valid_rows:
            r["target_weight"] = r["target_weight"] / total_w if total_w > 0 else 0
            records.append(r)

    holdings = pd.DataFrame(records)
    if not holdings.empty:
        holdings = holdings.sort_values(["execution_date", "ticker"]).reset_index(drop=True)
    logger.info("Built holdings: %d rows, %d rebalance events", len(holdings), holdings["execution_date"].nunique())
    return holdings
