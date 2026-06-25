"""
Unified data loader with source priority, local cache, and field standardization.

Priority (from config): akshare -> tushare -> local_csv
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any, Iterable

import pandas as pd

from src import data_source_akshare as ak_src
from src import data_source_tushare as ts_src
from src.config import PROJECT_ROOT, load_config, resolve_path
from src.utils import (
    empty_benchmark_df,
    empty_fundamental_df,
    empty_price_df,
    load_dataframe,
    normalize_ticker,
    resolve_end_date,
    save_dataframe,
)

logger = logging.getLogger(__name__)


class DataLoader:
    """
    Load market data according to config source_priority with parquet caching.

    Parameters
    ----------
    config : dict | None
        Parsed config.yaml; loaded from default path if None.
    config_path : str | Path | None
        Path to config file when config is None.
    """

    def __init__(self, config: dict | None = None, config_path: str | Path | None = None):
        self.config = config or load_config(config_path)
        self.data_cfg = self.config["data"]
        self.source_priority: list[str] = self.data_cfg.get(
            "source_priority", ["akshare", "tushare", "local_csv"]
        )
        self.start_date = self.data_cfg["start_date"].replace("-", "")
        self.end_date = resolve_end_date(self.data_cfg.get("end_date", "latest_available"))
        self.raw_dir = resolve_path(self.config, "raw_data_dir")
        self.processed_dir = resolve_path(self.config, "processed_data_dir")
        self.local_cache = self.data_cfg.get("local_cache", True)
        self.financial_lag_days = self.data_cfg.get("financial_lag_days", 90)
        self.token_env = self.config.get("tushare", {}).get("token_env_name", "TUSHARE_TOKEN")
        self.processed_dir.mkdir(parents=True, exist_ok=True)
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.last_download_stats: dict[str, Any] = {}

    def resolve_planned_tickers(
        self,
        explicit_tickers: Iterable[str] | None = None,
        cli_max_tickers: int | None = None,
    ) -> tuple[list[str], dict[str, Any]]:
        """
        Resolve ticker list for download according to config sample/formal mode.

        sample_mode=true:
            Prefer ``sample_tickers``; if fewer than ``max_tickers``, pad from universe.
        sample_mode=false:
            Use universe rules; apply ``max_tickers`` cap (default 100 if unset).

        Parameters
        ----------
        explicit_tickers : Iterable[str] | None
            CLI ``--tickers`` override.
        cli_max_tickers : int | None
            CLI ``--max-tickers`` override.

        Returns
        -------
        tuple[list[str], dict]
            Planned tickers and metadata (sample_mode, max_tickers, source, ...).
        """
        data_cfg = self.data_cfg
        sample_mode = bool(data_cfg.get("sample_mode", False))
        config_max = data_cfg.get("max_tickers")
        max_tickers = cli_max_tickers if cli_max_tickers is not None else config_max

        meta: dict[str, Any] = {
            "sample_mode": sample_mode,
            "max_tickers": max_tickers,
            "source": "unknown",
        }

        if explicit_tickers:
            planned = [normalize_ticker(t) for t in explicit_tickers]
            if max_tickers:
                planned = planned[: int(max_tickers)]
            meta["source"] = "cli_tickers"
            meta["planned_count"] = len(planned)
            return planned, meta

        if sample_mode:
            sample_list = data_cfg.get("sample_tickers") or []
            planned: list[str] = []
            seen: set[str] = set()
            for t in sample_list:
                nt = normalize_ticker(t)
                if nt not in seen:
                    planned.append(nt)
                    seen.add(nt)

            target = int(max_tickers) if max_tickers else max(len(planned), 50)
            meta["max_tickers"] = target

            if len(planned) < target:
                universe = self.get_universe_tickers(max_tickers=None)
                for t in universe:
                    if t not in seen:
                        planned.append(t)
                        seen.add(t)
                    if len(planned) >= target:
                        break
            elif target and len(planned) > target:
                planned = planned[:target]

            meta["source"] = "sample_mode"
            meta["planned_count"] = len(planned)
            logger.info(
                "Sample mode: plan to download %d tickers (sample_tickers=%d, target=%d)",
                len(planned),
                len(sample_list),
                target,
            )
            return planned, meta

        universe = self.get_universe_tickers(max_tickers=None)
        cap = int(max_tickers) if max_tickers else 100
        meta["max_tickers"] = cap
        planned = universe[:cap]
        meta["source"] = "universe"
        meta["planned_count"] = len(planned)

        if len(planned) < 10:
            logger.warning(
                "Formal mode resolved only %d tickers (cap=%d); check universe source",
                len(planned),
                cap,
            )
        else:
            logger.info(
                "Formal mode: plan to download %d tickers from universe (cap=%d, universe=%d)",
                len(planned),
                cap,
                len(universe),
            )
        return planned, meta

    def _cache_path(self, name: str) -> Path:
        """Return processed cache path for a dataset name."""
        return self.processed_dir / name

    def _load_cache(self, name: str) -> pd.DataFrame | None:
        """Load from processed cache if local_cache enabled."""
        if not self.local_cache:
            return None
        return load_dataframe(self._cache_path(name))

    def _save_cache(self, df: pd.DataFrame, name: str) -> None:
        """Save to processed cache."""
        if self.local_cache and df is not None and not df.empty:
            save_dataframe(df, self._cache_path(name))

    def get_universe_tickers(self, max_tickers: int | None = None) -> list[str]:
        """
        Return ticker list for the configured universe.

        Parameters
        ----------
        max_tickers : int | None
            Limit count for testing.

        Returns
        -------
        list[str]
            Normalized ticker codes.
        """
        cached = self._load_cache("universe_tickers")
        if cached is not None and not cached.empty:
            tickers = cached["ticker"].tolist()
        else:
            tickers = self._fetch_stock_list_tickers()
            self._save_cache(pd.DataFrame({"ticker": tickers}), "universe_tickers")

        if max_tickers:
            tickers = tickers[:max_tickers]
        return tickers

    def _fetch_stock_list_tickers(self) -> list[str]:
        """Fetch tickers using source priority."""
        for source in self.source_priority:
            if source == "akshare":
                df = ak_src.get_stock_list(raw_dir=self.raw_dir)
                if not df.empty:
                    return df["ticker"].map(normalize_ticker).tolist()
            elif source == "tushare" and ts_src.is_available(self.token_env):
                df = ts_src.get_stock_basic(raw_dir=self.raw_dir)
                if not df.empty:
                    return df["ticker"].map(normalize_ticker).tolist()
            elif source == "local_csv":
                df = load_dataframe(self.processed_dir / "stock_list")
                if df is not None and not df.empty:
                    return df["ticker"].map(normalize_ticker).tolist()
        raise RuntimeError("Could not load stock list from any configured source.")

    def load_stock_list(self, refresh: bool = False) -> pd.DataFrame:
        """
        Load full stock list metadata.

        Parameters
        ----------
        refresh : bool
            Force re-download ignoring cache.

        Returns
        -------
        pd.DataFrame
            Stock list with ticker, name, exchange, list_date, industry (if available).
        """
        if not refresh:
            cached = self._load_cache("stock_list")
            if cached is not None and not cached.empty:
                return cached

        df = ak_src.get_stock_list(raw_dir=self.raw_dir)
        if ts_src.is_available(self.token_env):
            ts_df = ts_src.get_stock_basic(raw_dir=self.raw_dir)
            if not ts_df.empty and "industry" in ts_df.columns:
                merge_cols = ["ticker", "industry", "list_date"]
                ts_sub = ts_df[[c for c in merge_cols if c in ts_df.columns]]
                df = df.merge(ts_sub, on="ticker", how="left", suffixes=("", "_ts"))
                if "list_date_ts" in df.columns:
                    df["list_date"] = df["list_date"].fillna(df["list_date_ts"])
                    df = df.drop(columns=["list_date_ts"])
                if "industry_ts" in df.columns:
                    df["industry"] = df.get("industry", df["industry_ts"])

        self._save_cache(df, "stock_list")
        return df

    def load_price_data(
        self,
        tickers: Iterable[str] | None = None,
        refresh: bool = False,
        max_tickers: int | None = None,
    ) -> pd.DataFrame:
        """
        Load daily price panel for tickers.

        Parameters
        ----------
        tickers : Iterable[str] | None
            Tickers to load; resolved from config universe/sample rules if None.
        refresh : bool
            Force re-download.
        max_tickers : int | None
            CLI override for max tickers when resolving from config.

        Returns
        -------
        pd.DataFrame
            Combined price_df.
        """
        if tickers is not None:
            ticker_list = [normalize_ticker(t) for t in tickers]
            planned_meta = {"source": "explicit", "sample_mode": self.data_cfg.get("sample_mode", False)}
        else:
            ticker_list, planned_meta = self.resolve_planned_tickers(cli_max_tickers=max_tickers)

        planned_set = set(ticker_list)
        successful: list[str] = []
        failed: list[str] = []
        frames: list[pd.DataFrame] = []

        cached_panel = self._load_cache("price_panel") if not refresh else None
        cached_tickers: set[str] = set()
        if cached_panel is not None and not cached_panel.empty:
            cached_tickers = set(cached_panel["ticker"].map(normalize_ticker).unique())

        for i, t in enumerate(ticker_list):
            t = normalize_ticker(t)
            df = empty_price_df()

            if not refresh:
                if cached_panel is not None and t in cached_tickers:
                    sub = cached_panel[cached_panel["ticker"].map(normalize_ticker) == t]
                    if not sub.empty:
                        df = sub.copy()
                if df.empty:
                    per_ticker = load_dataframe(self.processed_dir / "prices" / t)
                    if per_ticker is not None and not per_ticker.empty:
                        df = per_ticker

            if refresh or df.empty:
                df = self._load_single_price(t, force_refresh=refresh)

            if not df.empty:
                frames.append(df)
                successful.append(t)
            else:
                failed.append(t)

            if (i + 1) % 50 == 0:
                logger.info("Price download progress: %d/%d", i + 1, len(ticker_list))

        self.last_download_stats["price"] = {
            **planned_meta,
            "planned_tickers": ticker_list,
            "successful_price_tickers": successful,
            "failed_price_tickers": failed,
        }

        logger.info(
            "Price download: planned=%d, successful=%d, failed=%d",
            len(ticker_list),
            len(successful),
            len(failed),
        )
        if failed:
            logger.warning("Failed price tickers (%d): %s", len(failed), failed[:20])

        if not frames:
            return empty_price_df()

        panel = pd.concat(frames, ignore_index=True)
        panel = panel.drop_duplicates(subset=["ticker", "trade_date"])
        panel = panel[panel["ticker"].map(normalize_ticker).isin(set(successful))]

        if cached_panel is not None and not cached_panel.empty:
            keep = cached_panel[~cached_panel["ticker"].map(normalize_ticker).isin(planned_set)]
            merged = pd.concat([keep, panel], ignore_index=True)
            merged = merged.drop_duplicates(subset=["ticker", "trade_date"])
            self._save_cache(merged.sort_values(["ticker", "trade_date"]).reset_index(drop=True), "price_panel")
        else:
            self._save_cache(panel, "price_panel")

        return panel.sort_values(["ticker", "trade_date"]).reset_index(drop=True)

    def _load_single_price(self, ticker: str, force_refresh: bool = False) -> pd.DataFrame:
        """Load one ticker price using source priority."""
        per_ticker_cache = self.processed_dir / "prices" / normalize_ticker(ticker)
        if not force_refresh:
            cached = load_dataframe(per_ticker_cache)
            if cached is not None and not cached.empty and self.local_cache:
                return cached

        for source in self.source_priority:
            try:
                if source == "akshare":
                    df = ak_src.get_daily_price(
                        ticker,
                        self.start_date,
                        self.end_date,
                        adjust="qfq",
                        raw_dir=self.raw_dir,
                    )
                elif source == "tushare" and ts_src.is_available(self.token_env):
                    df = ts_src.get_daily_price(
                        ticker,
                        self.start_date,
                        self.end_date,
                        raw_dir=self.raw_dir,
                    )
                elif source == "local_csv":
                    df = load_dataframe(per_ticker_cache) or empty_price_df()
                else:
                    continue

                if df is not None and not df.empty:
                    save_dataframe(df, per_ticker_cache)
                    time.sleep(0.5)
                    return df
            except Exception as exc:
                logger.warning("Price %s from %s failed: %s", ticker, source, exc)

        return empty_price_df()

    def load_fundamental_data(
        self,
        tickers: Iterable[str] | None = None,
        refresh: bool = False,
        max_tickers: int | None = None,
    ) -> pd.DataFrame:
        """
        Load fundamental / valuation panel.

        Parameters
        ----------
        tickers : Iterable[str] | None
            Tickers to load; resolved from config if None.
        refresh : bool
            Force re-download.
        max_tickers : int | None
            CLI override when resolving from config.

        Returns
        -------
        pd.DataFrame
            fundamental_df.
        """
        if tickers is not None:
            ticker_list = [normalize_ticker(t) for t in tickers]
        else:
            ticker_list, _ = self.resolve_planned_tickers(cli_max_tickers=max_tickers)

        if not refresh:
            cached = self._load_cache("fundamental_panel")
            if cached is not None and not cached.empty:
                tset = set(ticker_list)
                subset = cached[cached["ticker"].map(normalize_ticker).isin(tset)].copy()
                cached_tickers = set(subset["ticker"].map(normalize_ticker).unique())
                if tset <= cached_tickers:
                    self.last_download_stats.setdefault("fundamental", {})["from_cache"] = True
                    return subset.sort_values(["ticker", "trade_date"]).reset_index(drop=True)

        # Try AkShare batch first
        panel = ak_src.get_fundamental_data(
            ticker_list,
            self.start_date,
            self.end_date,
            raw_dir=self.raw_dir,
            lag_days=self.financial_lag_days,
        )

        # Enrich with Tushare daily_basic / fina_indicator if available
        if ts_src.is_available(self.token_env) and ticker_list:
            ts_frames: list[pd.DataFrame] = []
            for t in ticker_list[: min(len(ticker_list), 100)]:  # cap per-run for rate limits
                try:
                    db = ts_src.get_daily_basic(t, self.start_date, self.end_date, raw_dir=self.raw_dir)
                    fi = ts_src.get_fina_indicator(
                        t,
                        self.start_date.replace("-", "")[:4] + "0101",
                        raw_dir=self.raw_dir,
                    )
                    if not db.empty:
                        if not fi.empty:
                            fi_sub = fi.sort_values("available_date")
                            db = db.sort_values("trade_date")
                            db = pd.merge_asof(
                                db,
                                fi_sub.drop(columns=["ticker"], errors="ignore"),
                                left_on="trade_date",
                                right_on="available_date",
                                direction="backward",
                            )
                        ts_frames.append(db)
                except Exception as exc:
                    logger.debug("Tushare fundamental enrich %s: %s", t, exc)

            if ts_frames and panel.empty:
                panel = pd.concat(ts_frames, ignore_index=True)
            elif ts_frames and not panel.empty:
                ts_panel = pd.concat(ts_frames, ignore_index=True)
                panel = panel.merge(
                    ts_panel,
                    on=["ticker", "trade_date"],
                    how="outer",
                    suffixes=("", "_ts"),
                )
                for col in ("pe_ttm", "pb", "total_mv", "circ_mv", "roe", "debt_to_assets"):
                    ts_col = f"{col}_ts"
                    if ts_col in panel.columns:
                        panel[col] = panel[col].fillna(panel[ts_col])
                drop_ts = [c for c in panel.columns if c.endswith("_ts")]
                panel = panel.drop(columns=drop_ts)

        self._save_cache(panel, "fundamental_panel")
        self.last_download_stats.setdefault("fundamental", {})["ticker_count"] = (
            panel["ticker"].nunique() if not panel.empty else 0
        )
        return panel

    def get_industry_runtime_meta(self) -> dict[str, Any]:
        """Load industry neutralization runtime metadata written by load_industry_data."""
        import json

        meta_path = self.processed_dir / "industry_meta.json"
        if not meta_path.exists():
            return {}
        try:
            return json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.debug("Could not read industry_meta.json: %s", exc)
            return {}

    def industry_unknown_ratio(self, industry_df: pd.DataFrame, tickers: Iterable[str] | None = None) -> float:
        """Compute unknown industry ratio for downloaded tickers (or full mapping)."""
        if industry_df is None or industry_df.empty or "industry" not in industry_df.columns:
            return 1.0
        df = industry_df.copy()
        df["ticker"] = df["ticker"].map(normalize_ticker)
        if tickers is not None:
            tset = {normalize_ticker(t) for t in tickers}
            df = df[df["ticker"].isin(tset)]
        if df.empty:
            return 1.0
        unknown = df["industry"].isna() | df["industry"].astype(str).isin(
            {"", "nan", ak_src.INDUSTRY_UNKNOWN}
        )
        return float(unknown.mean())

    def load_processed_market_data(
        self,
        *,
        require_price: bool = True,
    ) -> dict[str, pd.DataFrame]:
        """
        Load cleaned panels from data/processed (no network I/O).

        Parameters
        ----------
        require_price : bool
            Raise FileNotFoundError if processed_price_df is missing.

        Returns
        -------
        dict
            Keys: price, fundamental, industry, benchmark.
        """
        proc = self.processed_dir
        price = load_dataframe(proc / "processed_price_df")
        fundamental = load_dataframe(proc / "processed_fundamental_df")
        industry = load_dataframe(proc / "processed_industry_df")
        benchmark = load_dataframe(proc / "processed_benchmark_df")

        if require_price and (price is None or price.empty):
            raise FileNotFoundError(
                f"No processed price data at {proc / 'processed_price_df'}. "
                "Run scripts/download_data.py first."
            )

        import pandas as pd
        from src.utils import FUNDAMENTAL_COLUMNS, INDUSTRY_COLUMNS, empty_benchmark_df

        if fundamental is None:
            fundamental = pd.DataFrame(columns=FUNDAMENTAL_COLUMNS)
        if industry is None:
            industry = pd.DataFrame(columns=INDUSTRY_COLUMNS)
        if benchmark is None:
            benchmark = empty_benchmark_df()

        return {
            "price": price,
            "fundamental": fundamental,
            "industry": industry,
            "benchmark": benchmark,
        }

    def load_industry_data(self, refresh: bool = False) -> pd.DataFrame:
        """
        Load industry classification mapping.

        Parameters
        ----------
        refresh : bool
            Force re-download.

        Returns
        -------
        pd.DataFrame
            industry_df with ticker, industry, effective_date.
        """
        if not refresh:
            cached = self._load_cache("industry_mapping")
            if cached is not None and not cached.empty:
                return cached

        df = pd.DataFrame()
        for source in self.source_priority:
            if source == "akshare":
                df = ak_src.get_industry_data(raw_dir=self.raw_dir)
            elif source == "tushare" and ts_src.is_available(self.token_env):
                basic = ts_src.get_stock_basic(raw_dir=self.raw_dir)
                if not basic.empty:
                    df = basic[["ticker", "industry"]].copy()
                    df["effective_date"] = pd.Timestamp.today().normalize()
            elif source == "local_csv":
                df = load_dataframe(self._cache_path("industry_mapping")) or pd.DataFrame()

            if df is not None and not df.empty:
                break

        self._save_cache(df, "industry_mapping")

        enabled = ak_src.industry_neutralization_enabled(df)
        unknown_ratio = 0.0
        if not df.empty and "industry" in df.columns:
            unknown_ratio = float(
                (df["industry"].isna() | df["industry"].astype(str).eq(ak_src.INDUSTRY_UNKNOWN)).mean()
            )
        reason = (
            "industry labels available"
            if enabled
            else f"industry mostly Unknown/missing (ratio={unknown_ratio:.1%}); disable industry neutralization"
        )
        if not enabled:
            logger.warning(reason)
            self.config.setdefault("_runtime", {})["neutralize_industry"] = False
        else:
            self.config.setdefault("_runtime", {})["neutralize_industry"] = True

        meta_path = self.processed_dir / "industry_meta.json"
        ak_src.save_industry_runtime_meta(
            meta_path,
            neutralize_industry=enabled,
            reason=reason,
            unknown_ratio=unknown_ratio,
        )
        return df

    def load_benchmark_data(self, refresh: bool = False) -> pd.DataFrame:
        """
        Load benchmark index daily returns.

        Parameters
        ----------
        refresh : bool
            Force re-download.

        Returns
        -------
        pd.DataFrame
            benchmark_df.
        """
        if not refresh:
            cached = self._load_cache("benchmark")
            if cached is not None and not cached.empty:
                return cached

        candidates = self.data_cfg.get("benchmark_code_candidates", ["000300"])
        df = empty_benchmark_df()

        for code in candidates:
            for source in self.source_priority:
                try:
                    if source == "akshare":
                        plain = code.replace("sh", "").replace(".SH", "")
                        df = ak_src.get_benchmark_price(
                            plain,
                            self.start_date,
                            self.end_date,
                            raw_dir=self.raw_dir,
                        )
                    elif source == "tushare" and ts_src.is_available(self.token_env):
                        df = ts_src.get_index_daily(
                            code,
                            self.start_date,
                            self.end_date,
                            raw_dir=self.raw_dir,
                        )
                    elif source == "local_csv":
                        df = load_dataframe(self._cache_path("benchmark")) or empty_benchmark_df()

                    if df is not None and not df.empty:
                        break
                except Exception as exc:
                    logger.warning("Benchmark %s via %s failed: %s", code, source, exc)
            if not df.empty:
                break

        self._save_cache(df, "benchmark")
        return df

    def load_trade_calendar(self, refresh: bool = False) -> pd.DataFrame:
        """
        Load trading calendar open days.

        Parameters
        ----------
        refresh : bool
            Force re-download.

        Returns
        -------
        pd.DataFrame
            trade_date column.
        """
        if not refresh:
            cached = self._load_cache("trade_calendar")
            if cached is not None and not cached.empty:
                return cached

        df = pd.DataFrame()
        if ts_src.is_available(self.token_env):
            df = ts_src.get_trade_calendar(self.start_date, self.end_date, raw_dir=self.raw_dir)
        if df.empty:
            import akshare as ak

            raw = ak.tool_trade_date_hist_sina()
            col = "trade_date" if "trade_date" in raw.columns else raw.columns[0]
            df = raw.rename(columns={col: "trade_date"})
            df["trade_date"] = pd.to_datetime(df["trade_date"])
            start = pd.to_datetime(self.start_date)
            end = pd.to_datetime(self.end_date)
            df = df[(df["trade_date"] >= start) & (df["trade_date"] <= end)]

        self._save_cache(df, "trade_calendar")
        return df.sort_values("trade_date").reset_index(drop=True)


def load_price_data(config_path: str | Path | None = None, **kwargs) -> pd.DataFrame:
    """Convenience wrapper for DataLoader.load_price_data."""
    return DataLoader(config_path=config_path).load_price_data(**kwargs)


def load_fundamental_data(config_path: str | Path | None = None, **kwargs) -> pd.DataFrame:
    """Convenience wrapper for DataLoader.load_fundamental_data."""
    return DataLoader(config_path=config_path).load_fundamental_data(**kwargs)


def load_industry_data(config_path: str | Path | None = None, **kwargs) -> pd.DataFrame:
    """Convenience wrapper for DataLoader.load_industry_data."""
    return DataLoader(config_path=config_path).load_industry_data(**kwargs)


def load_benchmark_data(config_path: str | Path | None = None, **kwargs) -> pd.DataFrame:
    """Convenience wrapper for DataLoader.load_benchmark_data."""
    return DataLoader(config_path=config_path).load_benchmark_data(**kwargs)
