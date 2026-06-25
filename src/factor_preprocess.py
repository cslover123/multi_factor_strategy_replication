"""
Factor preprocessing: missing fill, MAD winsorize, z-score, neutralization.

Applied cross-sectionally at each trade_date (rebalance signal date).
"""

from __future__ import annotations

import logging
from typing import Iterable

import numpy as np
import pandas as pd
import statsmodels.api as sm

from src.config import load_config
from src.utils import ensure_datetime

logger = logging.getLogger(__name__)

DEFAULT_FACTOR_COLS = ["EP", "BP", "ROE", "LOW_DEBT", "MOM_60_5", "LOW_VOL_20", "SIZE"]


def _mad_clip_series(s: pd.Series, n: float) -> pd.Series:
    """MAD winsorize a single cross-section series."""
    med = s.median()
    mad = (s - med).abs().median()
    if mad == 0 or np.isnan(mad):
        return s
    scale = 1.4826 * mad
    upper = med + n * scale
    lower = med - n * scale
    return s.clip(lower, upper)


def _zscore_series(s: pd.Series, col: str, dt: object) -> pd.Series:
    """Z-score a single cross-section series."""
    mu = s.mean()
    sigma = s.std(ddof=0)
    if sigma == 0 or np.isnan(sigma):
        logger.debug("Zero std for %s on %s — setting z-score to 0", col, dt)
        return pd.Series(0.0, index=s.index)
    return (s - mu) / sigma


def fill_missing_by_industry_median(
    df: pd.DataFrame,
    factor_cols: Iterable[str],
    industry_col: str = "industry",
) -> pd.DataFrame:
    """
    Fill missing factor values by industry median, then market median.

    Applied within each trade_date cross-section.

    Parameters
    ----------
    df : pd.DataFrame
        Must contain trade_date, industry_col, and factor columns.
    factor_cols : Iterable[str]
        Factor column names.
    industry_col : str
        Industry column name.

    Returns
    -------
    pd.DataFrame
        Copy with missing values filled.
    """
    out = df.copy()
    cols = [c for c in factor_cols if c in out.columns]

    if "trade_date" in out.columns:
        for col in cols:
            if industry_col in out.columns and out[industry_col].notna().any():
                ind_median = out.groupby(["trade_date", industry_col], dropna=False)[col].transform(
                    "median"
                )
                out[col] = out[col].fillna(ind_median)
            market_median = out.groupby("trade_date")[col].transform("median")
            out[col] = out[col].fillna(market_median)
    else:
        for col in cols:
            if industry_col in out.columns and out[industry_col].notna().any():
                ind_median = out.groupby(industry_col, dropna=False)[col].transform("median")
                out[col] = out[col].fillna(ind_median)
            out[col] = out[col].fillna(out[col].median())

    return out.reset_index(drop=True)


def winsorize_mad(
    df: pd.DataFrame,
    factor_cols: Iterable[str],
    n: float = 3.0,
    group_col: str = "trade_date",
) -> pd.DataFrame:
    """
    MAD winsorization per cross-section.

    upper = median + n * 1.4826 * MAD
    lower = median - n * 1.4826 * MAD

    Parameters
    ----------
    df : pd.DataFrame
        Input panel.
    factor_cols : Iterable[str]
        Columns to winsorize.
    n : float
        MAD multiplier.
    group_col : str
        Cross-section grouping column.

    Returns
    -------
    pd.DataFrame
        Winsorized copy.
    """
    out = df.copy()
    cols = [c for c in factor_cols if c in out.columns]

    for col in cols:
        if group_col in out.columns:
            out[col] = out.groupby(group_col)[col].transform(lambda s, c=col: _mad_clip_series(s, n))
        else:
            out[col] = _mad_clip_series(out[col], n)

    return out.reset_index(drop=True)


def standardize_zscore(
    df: pd.DataFrame,
    factor_cols: Iterable[str],
    group_col: str = "trade_date",
) -> pd.DataFrame:
    """
    Cross-sectional z-score standardization.

    If std == 0, set standardized values to 0 and log a warning.

    Parameters
    ----------
    df : pd.DataFrame
        Input panel.
    factor_cols : Iterable[str]
        Columns to standardize.
    group_col : str
        Cross-section grouping column.

    Returns
    -------
    pd.DataFrame
        Standardized copy.
    """
    out = df.copy()
    cols = [c for c in factor_cols if c in out.columns]

    for col in cols:
        if group_col in out.columns:
            out[col] = out.groupby(group_col)[col].transform(
                lambda s, c=col: _zscore_series(s, c, s.name)
            )
        else:
            out[col] = _zscore_series(out[col], col, "unknown")

    return out.reset_index(drop=True)


def neutralize_industry_size(
    df: pd.DataFrame,
    factor_cols: Iterable[str],
    industry_col: str = "industry",
    size_col: str = "total_mv",
    group_col: str = "trade_date",
    min_samples: int = 30,
    neutralize_industry: bool = True,
    neutralize_size: bool = True,
) -> pd.DataFrame:
    """
    Neutralize factors against industry dummies and log(size) via OLS residuals.

    Regression: factor ~ industry_dummies + log(total_mv)
    Residuals replace factor values.

    Parameters
    ----------
    df : pd.DataFrame
        Input panel with industry and total_mv.
    factor_cols : Iterable[str]
        Factor columns to neutralize.
    industry_col : str
        Industry column.
    size_col : str
        Market cap column for size neutralization.
    group_col : str
        Cross-section date column.
    min_samples : int
        Minimum observations to run regression; skip if fewer.
    neutralize_industry : bool
        Include industry dummies in regression.
    neutralize_size : bool
        Include log(total_mv) in regression.

    Returns
    -------
    pd.DataFrame
        Copy with neutralized factor values.
    """
    out = df.copy()
    cols = [c for c in factor_cols if c in out.columns]

    if not neutralize_industry and not neutralize_size:
        return out

    def _neutralize_group(grp: pd.DataFrame, dt: object) -> pd.DataFrame:
        g = grp.copy()

        x_parts: list[pd.DataFrame] = []

        if neutralize_industry and industry_col in g.columns and g[industry_col].notna().sum() > 0:
            dummies = pd.get_dummies(g[industry_col].fillna("Unknown"), prefix="ind", drop_first=True)
            if not dummies.empty:
                x_parts.append(dummies.astype(float))

        if neutralize_size and size_col in g.columns and g[size_col].notna().sum() > 0:
            log_mv = np.log(g[size_col].clip(lower=1))
            x_parts.append(log_mv.rename("log_mv").to_frame())

        if not x_parts:
            logger.debug("Skip neutralization on %s: no industry/size data", dt)
            return g

        X = pd.concat(x_parts, axis=1)
        X = sm.add_constant(X, has_constant="add")

        for col in cols:
            valid = g[col].notna() & X.notna().all(axis=1)
            if valid.sum() < min_samples:
                logger.debug(
                    "Skip neutralization for %s on %s: n=%d < %d",
                    col, dt, valid.sum(), min_samples,
                )
                continue
            y = g.loc[valid, col]
            X_sub = X.loc[valid]
            try:
                model = sm.OLS(y, X_sub, missing="drop").fit()
                g.loc[valid, col] = model.resid
            except Exception as exc:
                logger.warning("Neutralization failed for %s on %s: %s", col, dt, exc)
        return g

    if group_col in out.columns:
        pieces: list[pd.DataFrame] = []
        for dt, idx in out.groupby(group_col).groups.items():
            pieces.append(_neutralize_group(out.loc[idx], dt))
        out = pd.concat(pieces, ignore_index=True)
    else:
        out = _neutralize_group(out, "unknown")

    return out.reset_index(drop=True)


def preprocess_factors(
    df: pd.DataFrame,
    factor_cols: Iterable[str] | None = None,
    config: dict | None = None,
) -> pd.DataFrame:
    """
    Full preprocessing pipeline for factor_df.

    Steps:
    1. Copy raw factors to *_raw columns
    2. Mark factors with missing ratio > threshold as NaN for that date
    3. Missing fill (industry median -> market median)
    4. MAD winsorize
    5. z-score standardize
    6. Optional industry/size neutralization
    7. Re-standardize after neutralization

    Parameters
    ----------
    df : pd.DataFrame
        Raw factor_df from factor_engine.build_factor_df.
    factor_cols : Iterable[str] | None
        Factor names; defaults to config or DEFAULT_FACTOR_COLS.
    config : dict | None
        Project config; loaded from default path if None.

    Returns
    -------
    pd.DataFrame
        processed_factor_df with both *_raw and processed factor columns.
    """
    if config is None:
        config = load_config()

    fcfg = config.get("factors", {})
    cols = list(factor_cols) if factor_cols else fcfg.get("use_factors", DEFAULT_FACTOR_COLS)
    cols = [c for c in cols if c in df.columns]

    out = df.copy()
    out["trade_date"] = ensure_datetime(out["trade_date"])

    for col in cols:
        out[f"{col}_raw"] = out[col]

    missing_threshold = fcfg.get("missing_ratio_threshold", 0.6)
    mad_n = fcfg.get("mad_n", 3)
    do_industry = fcfg.get("neutralize_industry", True)
    do_size = fcfg.get("neutralize_size", True)
    runtime = config.get("_runtime", {})
    if runtime.get("neutralize_industry") is False:
        do_industry = False
        logger.warning(
            "Industry neutralization disabled at runtime (%s)",
            runtime.get("reason", "see data/processed/industry_meta.json"),
        )
    elif runtime.get("neutralize_industry") is True:
        do_industry = True
    else:
        from src.config import PROJECT_ROOT

        meta_path = PROJECT_ROOT / "data" / "processed" / "industry_meta.json"
        if meta_path.exists():
            import json

            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if meta.get("neutralize_industry") is False:
                do_industry = False
                logger.warning("Industry neutralization disabled (%s)", meta.get("reason", ""))

    for dt, idx in out.groupby("trade_date").groups.items():
        for col in cols:
            miss = out.loc[idx, col].isna().mean()
            if miss > missing_threshold:
                logger.debug("Excluding %s on %s: missing ratio %.1f%%", col, dt, miss * 100)
                out.loc[idx, col] = np.nan

    out = fill_missing_by_industry_median(out, cols)

    if fcfg.get("winsorize_method", "mad") == "mad":
        out = winsorize_mad(out, cols, n=mad_n)

    if fcfg.get("standardize_method", "zscore") == "zscore":
        out = standardize_zscore(out, cols)

    if do_industry or do_size:
        out = neutralize_industry_size(
            out,
            cols,
            neutralize_industry=do_industry,
            neutralize_size=do_size,
        )
        out = standardize_zscore(out, cols)

    return out.sort_values(["trade_date", "ticker"]).reset_index(drop=True)
