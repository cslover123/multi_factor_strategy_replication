"""
Data cleaning and investable universe construction.

Outputs processed_price_df, processed_fundamental_df, processed_industry_df,
processed_benchmark_df under data/processed/.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

import numpy as np
import pandas as pd

from src.config import load_config, resolve_path
from src.utils import (
    ensure_datetime,
    normalize_ticker,
    save_dataframe,
)

logger = logging.getLogger(__name__)

ST_PATTERN = re.compile(r"ST|退|\*ST", re.IGNORECASE)


class DataCleaner:
    """
    Clean raw panels and build tradable universe flags.

    Parameters
    ----------
    config : dict | None
        Parsed configuration.
    config_path : str | Path | None
        Path to config.yaml.
    """

    def __init__(self, config: dict | None = None, config_path: str | Path | None = None):
        self.config = config or load_config(config_path)
        self.data_cfg = self.config["data"]
        self.universe_cfg = self.data_cfg.get("universe", {})
        self.processed_dir = resolve_path(self.config, "processed_data_dir")
        self.processed_dir.mkdir(parents=True, exist_ok=True)

    def clean_price_df(self, price_df: pd.DataFrame, stock_list: pd.DataFrame | None = None) -> pd.DataFrame:
        """
        Standardize price panel: dates, tickers, returns, tradability flags.

        Parameters
        ----------
        price_df : pd.DataFrame
            Raw price panel.
        stock_list : pd.DataFrame | None
            Optional metadata for ST / list_date filters.

        Returns
        -------
        pd.DataFrame
            Cleaned price_df with is_tradable updated.
        """
        if price_df.empty:
            return price_df

        df = price_df.copy()
        df["trade_date"] = ensure_datetime(df["trade_date"])
        df["ticker"] = df["ticker"].map(normalize_ticker)
        df = df.drop_duplicates(subset=["ticker", "trade_date"])
        df = df.sort_values(["ticker", "trade_date"]).reset_index(drop=True)

        for col in ("open", "high", "low", "close", "adj_close", "volume", "amount"):
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce")

        if "adj_close" not in df.columns and "close" in df.columns:
            df["adj_close"] = df["close"]

        df["daily_return"] = df.groupby("ticker")["adj_close"].pct_change()

        # Base tradability: has close and (volume or amount)
        vol_ok = df["volume"].fillna(0) > 0
        amt_ok = df["amount"].fillna(0) > 0
        df["is_tradable"] = df["close"].notna() & (vol_ok | amt_ok)

        if stock_list is not None and not stock_list.empty:
            df = self._apply_universe_filters(df, stock_list)

        return df

    def _apply_universe_filters(self, price_df: pd.DataFrame, stock_list: pd.DataFrame) -> pd.DataFrame:
        """Apply ST, new listing, and liquidity filters per config."""
        df = price_df.copy()
        meta = stock_list.copy()
        meta["ticker"] = meta["ticker"].map(normalize_ticker)

        exclude_st = self.universe_cfg.get("exclude_st", True)
        exclude_new_days = self.universe_cfg.get("exclude_new_listed_days", 180)
        min_avg_amount = self.universe_cfg.get("min_avg_amount_20d", 0)
        exclude_suspended = self.universe_cfg.get("exclude_suspended", True)

        st_tickers: set[str] = set()
        if exclude_st and "name" in meta.columns:
            st_tickers = set(
                meta.loc[meta["name"].astype(str).str.contains(ST_PATTERN, na=False), "ticker"]
            )

        list_dates = {}
        if "list_date" in meta.columns:
            for _, row in meta.iterrows():
                if pd.notna(row.get("list_date")):
                    list_dates[row["ticker"]] = pd.to_datetime(row["list_date"])

        # Rolling 20d avg amount per ticker
        if min_avg_amount > 0 and "amount" in df.columns:
            df["_avg_amt_20"] = df.groupby("ticker")["amount"].transform(
                lambda s: s.rolling(20, min_periods=10).mean()
            )
        else:
            df["_avg_amt_20"] = np.inf

        def row_tradable(row: pd.Series) -> bool:
            if not row.get("is_tradable", True):
                return False
            t = row["ticker"]
            if exclude_st and t in st_tickers:
                return False
            if exclude_suspended and (
                (pd.isna(row.get("volume")) or row.get("volume", 0) <= 0)
                and (pd.isna(row.get("amount")) or row.get("amount", 0) <= 0)
            ):
                return False
            if t in list_dates and exclude_new_days > 0:
                days_listed = (row["trade_date"] - list_dates[t]).days
                if days_listed < exclude_new_days:
                    return False
            if min_avg_amount > 0 and row.get("_avg_amt_20", 0) < min_avg_amount:
                return False
            return True

        df["is_tradable"] = df.apply(row_tradable, axis=1)
        df = df.drop(columns=["_avg_amt_20"], errors="ignore")
        return df

    def clean_fundamental_df(self, fundamental_df: pd.DataFrame) -> pd.DataFrame:
        """
        Clean fundamental panel: dates, numeric fields, dedup.

        Parameters
        ----------
        fundamental_df : pd.DataFrame
            Raw fundamental data.

        Returns
        -------
        pd.DataFrame
            Cleaned fundamental_df.
        """
        if fundamental_df.empty:
            return fundamental_df

        df = fundamental_df.copy()
        for col in ("trade_date", "available_date"):
            if col in df.columns:
                df[col] = ensure_datetime(df[col])
        df["ticker"] = df["ticker"].map(normalize_ticker)

        numeric_cols = [
            "pe_ttm", "pb", "roe", "debt_to_assets",
            "net_profit", "book_value", "total_mv", "circ_mv",
        ]
        for col in numeric_cols:
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce")

        # Invalid valuation -> NaN
        if "pe_ttm" in df.columns:
            df.loc[df["pe_ttm"] <= 0, "pe_ttm"] = np.nan
        if "pb" in df.columns:
            df.loc[df["pb"] <= 0, "pb"] = np.nan
        if "total_mv" in df.columns:
            df.loc[df["total_mv"] <= 0, "total_mv"] = np.nan

        df = df.drop_duplicates(subset=["ticker", "trade_date"])
        return df.sort_values(["ticker", "trade_date"]).reset_index(drop=True)

    def clean_industry_df(self, industry_df: pd.DataFrame) -> pd.DataFrame:
        """
        Clean industry mapping.

        Parameters
        ----------
        industry_df : pd.DataFrame
            Raw industry data.

        Returns
        -------
        pd.DataFrame
            Cleaned industry_df.
        """
        if industry_df.empty:
            return industry_df

        df = industry_df.copy()
        df["ticker"] = df["ticker"].map(normalize_ticker)
        if "effective_date" in df.columns:
            df["effective_date"] = ensure_datetime(df["effective_date"])
        df = df.drop_duplicates(subset=["ticker"], keep="first")
        return df.reset_index(drop=True)

    def clean_benchmark_df(self, benchmark_df: pd.DataFrame) -> pd.DataFrame:
        """
        Clean benchmark index panel.

        Parameters
        ----------
        benchmark_df : pd.DataFrame
            Raw benchmark data.

        Returns
        -------
        pd.DataFrame
            Cleaned benchmark_df.
        """
        if benchmark_df.empty:
            return benchmark_df

        df = benchmark_df.copy()
        df["trade_date"] = ensure_datetime(df["trade_date"])
        df["close"] = pd.to_numeric(df["close"], errors="coerce")
        df = df.drop_duplicates(subset=["trade_date"])
        df = df.sort_values("trade_date").reset_index(drop=True)
        df["daily_return"] = df["close"].pct_change()
        return df

    def process_all(
        self,
        price_df: pd.DataFrame,
        fundamental_df: pd.DataFrame,
        industry_df: pd.DataFrame,
        benchmark_df: pd.DataFrame,
        stock_list: pd.DataFrame | None = None,
        save: bool = True,
    ) -> dict[str, pd.DataFrame]:
        """
        Run full cleaning pipeline and optionally save processed outputs.

        Parameters
        ----------
        price_df, fundamental_df, industry_df, benchmark_df : pd.DataFrame
            Raw input panels.
        stock_list : pd.DataFrame | None
            Metadata for universe filters.
        save : bool
            Write parquet/csv to processed_dir.

        Returns
        -------
        dict
            Keys: processed_price_df, processed_fundamental_df,
            processed_industry_df, processed_benchmark_df.
        """
        out = {
            "processed_price_df": self.clean_price_df(price_df, stock_list),
            "processed_fundamental_df": self.clean_fundamental_df(fundamental_df),
            "processed_industry_df": self.clean_industry_df(industry_df),
            "processed_benchmark_df": self.clean_benchmark_df(benchmark_df),
        }

        if save:
            for name, df in out.items():
                save_dataframe(df, self.processed_dir / name)
                logger.info("Saved %s: %d rows", name, len(df))

        return out


def process_all(
    price_df: pd.DataFrame,
    fundamental_df: pd.DataFrame,
    industry_df: pd.DataFrame,
    benchmark_df: pd.DataFrame,
    stock_list: pd.DataFrame | None = None,
    config_path: str | Path | None = None,
    save: bool = True,
) -> dict[str, pd.DataFrame]:
    """Module-level convenience wrapper for DataCleaner.process_all."""
    cleaner = DataCleaner(config_path=config_path)
    return cleaner.process_all(
        price_df, fundamental_df, industry_df, benchmark_df, stock_list, save=save
    )
