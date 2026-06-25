"""
Tushare Pro data source adapter.

Enabled only when TUSHARE_TOKEN is set in environment or .env file.
Without token, functions log a warning and return empty DataFrames — never crash.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Iterable

import pandas as pd

from src.utils import (
    BENCHMARK_COLUMNS,
    FUNDAMENTAL_COLUMNS,
    PRICE_COLUMNS,
    empty_benchmark_df,
    empty_fundamental_df,
    empty_price_df,
    ensure_datetime,
    normalize_ticker,
    save_dataframe,
    to_ts_code,
    with_retry,
)

logger = logging.getLogger(__name__)

RAW_SUBDIR = "tushare"


def _get_token(token_env_name: str = "TUSHARE_TOKEN") -> str | None:
    """Load Tushare token from env or .env."""
    token = os.environ.get(token_env_name)
    if token:
        return token
    try:
        from dotenv import load_dotenv
        from src.config import PROJECT_ROOT

        load_dotenv(PROJECT_ROOT / ".env")
        return os.environ.get(token_env_name)
    except ImportError:
        return None


def _get_pro(token_env_name: str = "TUSHARE_TOKEN"):
    """
    Return tushare pro_api instance or None if unavailable.

    Parameters
    ----------
    token_env_name : str
        Environment variable name for token.

    Returns
    -------
    pro API object or None
    """
    token = _get_token(token_env_name)
    if not token:
        logger.warning(
            "TUSHARE_TOKEN not set — Tushare adapter disabled. Using AkShare fallback."
        )
        return None
    try:
        import tushare as ts

        return ts.pro_api(token)
    except ImportError:
        logger.warning("tushare package not installed — adapter disabled.")
        return None


def is_available(token_env_name: str = "TUSHARE_TOKEN") -> bool:
    """Return True if Tushare token and package are available."""
    return _get_pro(token_env_name) is not None


def _raw_dir(base: Path) -> Path:
    d = base / RAW_SUBDIR
    d.mkdir(parents=True, exist_ok=True)
    return d


@with_retry(max_attempts=2, delay=1.0)
def get_stock_basic(pro=None, raw_dir: Path | None = None) -> pd.DataFrame:
    """
    Fetch stock basic info: ts_code, ticker, name, industry, list_date, exchange.

    Parameters
    ----------
    pro : optional
        Tushare pro API; created if None.
    raw_dir : Path | None
        Save raw snapshot.

    Returns
    -------
    pd.DataFrame
        Standardized stock list or empty DataFrame.
    """
    pro = pro or _get_pro()
    if pro is None:
        return pd.DataFrame(columns=["ticker", "name", "industry", "list_date", "exchange"])

    df = pro.stock_basic(
        exchange="",
        list_status="L",
        fields="ts_code,symbol,name,area,industry,list_date,exchange",
    )
    df = df.rename(columns={"symbol": "ticker"})
    df["ticker"] = df["ticker"].map(normalize_ticker)
    df["list_date"] = ensure_datetime(df["list_date"])

    if raw_dir:
        save_dataframe(df, _raw_dir(raw_dir) / "stock_basic")
    logger.info("Tushare stock_basic: %d rows", len(df))
    return df


@with_retry(max_attempts=2, delay=1.0)
def get_trade_calendar(
    start_date: str,
    end_date: str,
    pro=None,
    raw_dir: Path | None = None,
) -> pd.DataFrame:
    """
    Fetch trading calendar (open days only).

    Parameters
    ----------
    start_date, end_date : str
        YYYYMMDD range.
    pro : optional
        Tushare pro API.
    raw_dir : Path | None
        Save raw snapshot.

    Returns
    -------
    pd.DataFrame
        Columns: trade_date, is_open, pretrade_date.
    """
    pro = pro or _get_pro()
    if pro is None:
        return pd.DataFrame(columns=["trade_date", "is_open", "pretrade_date"])

    start = start_date.replace("-", "")
    end = end_date.replace("-", "")
    df = pro.trade_cal(exchange="SSE", start_date=start, end_date=end, is_open="1")
    df = df.rename(columns={"cal_date": "trade_date"})
    df["trade_date"] = ensure_datetime(df["trade_date"])
    if "pretrade_date" in df.columns:
        df["pretrade_date"] = ensure_datetime(df["pretrade_date"])

    if raw_dir:
        save_dataframe(df, _raw_dir(raw_dir) / "trade_cal")
    return df.sort_values("trade_date").reset_index(drop=True)


@with_retry(max_attempts=2, delay=1.0)
def get_daily_price(
    ticker: str,
    start_date: str,
    end_date: str,
    pro=None,
    raw_dir: Path | None = None,
) -> pd.DataFrame:
    """
    Fetch unadjusted daily OHLCV for one ticker.

    Parameters
    ----------
    ticker : str
        Six-digit code.
    start_date, end_date : str
        YYYYMMDD range.
    pro : optional
        Tushare pro API.
    raw_dir : Path | None
        Save raw snapshot.

    Returns
    -------
    pd.DataFrame
        Standard price_df (adj_close filled via pro_bar if possible).
    """
    pro = pro or _get_pro()
    if pro is None:
        return empty_price_df()

    ts_code = to_ts_code(ticker)
    start = start_date.replace("-", "")
    end = end_date.replace("-", "")

    try:
        import tushare as ts

        adj_df = ts.pro_bar(ts_code=ts_code, adj="qfq", start_date=start, end_date=end)
        if adj_df is not None and not adj_df.empty:
            df = adj_df.rename(
                columns={
                    "trade_date": "trade_date",
                    "vol": "volume",
                }
            )
            df["trade_date"] = ensure_datetime(df["trade_date"])
            df["ticker"] = normalize_ticker(ticker)
            df["adj_close"] = pd.to_numeric(df["close"], errors="coerce")
            df["amount"] = pd.to_numeric(df.get("amount", 0), errors="coerce") * 1000  # 千元→元
            df["volume"] = pd.to_numeric(df["volume"], errors="coerce")
            for c in ("open", "high", "low", "close"):
                df[c] = pd.to_numeric(df[c], errors="coerce")
            df["daily_return"] = df["adj_close"].pct_change()
            df["is_tradable"] = (df["volume"].fillna(0) > 0) & df["close"].notna()
            out = df[[c for c in PRICE_COLUMNS if c in df.columns]]
            if raw_dir:
                save_dataframe(out, _raw_dir(raw_dir) / "prices" / normalize_ticker(ticker))
            return out.sort_values("trade_date").reset_index(drop=True)
    except Exception as exc:
        logger.warning("pro_bar(%s) failed: %s — using daily", ticker, exc)

    df = pro.daily(ts_code=ts_code, start_date=start, end_date=end)
    df = df.rename(columns={"vol": "volume"})
    df["trade_date"] = ensure_datetime(df["trade_date"])
    df["ticker"] = normalize_ticker(ticker)
    df["adj_close"] = pd.to_numeric(df["close"], errors="coerce")
    df["amount"] = pd.to_numeric(df["amount"], errors="coerce") * 1000
    df["volume"] = pd.to_numeric(df["volume"], errors="coerce")
    for c in ("open", "high", "low", "close"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df["daily_return"] = df["adj_close"].pct_change()
    df["is_tradable"] = (df["volume"].fillna(0) > 0) & df["close"].notna()
    out = df[[c for c in PRICE_COLUMNS if c in df.columns]]
    if raw_dir:
        save_dataframe(out, _raw_dir(raw_dir) / "prices" / normalize_ticker(ticker))
    return out.sort_values("trade_date").reset_index(drop=True)


@with_retry(max_attempts=2, delay=1.0)
def get_daily_basic(
    ticker: str,
    start_date: str,
    end_date: str,
    pro=None,
    raw_dir: Path | None = None,
) -> pd.DataFrame:
    """
    Fetch daily valuation metrics: pe_ttm, pb, total_mv, circ_mv.

    Requires >=2000 Tushare credits.

    Parameters
    ----------
    ticker : str
        Six-digit code.
    start_date, end_date : str
        YYYYMMDD range.
    pro : optional
        Tushare pro API.
    raw_dir : Path | None
        Save raw snapshot.

    Returns
    -------
    pd.DataFrame
        Partial fundamental_df with daily valuation fields.
    """
    pro = pro or _get_pro()
    if pro is None:
        return empty_fundamental_df()

    ts_code = to_ts_code(ticker)
    start = start_date.replace("-", "")
    end = end_date.replace("-", "")
    df = pro.daily_basic(
        ts_code=ts_code,
        start_date=start,
        end_date=end,
        fields="ts_code,trade_date,pe_ttm,pb,total_mv,circ_mv",
    )
    df = df.rename(columns={"trade_date": "trade_date"})
    df["trade_date"] = ensure_datetime(df["trade_date"])
    df["ticker"] = normalize_ticker(ticker)
    for col in ("pe_ttm", "pb"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    for col in ("total_mv", "circ_mv"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce") * 10000  # 万元→元

    out = df[[c for c in FUNDAMENTAL_COLUMNS if c in df.columns]]
    if raw_dir:
        save_dataframe(out, _raw_dir(raw_dir) / "daily_basic" / normalize_ticker(ticker))
    return out.sort_values("trade_date").reset_index(drop=True)


@with_retry(max_attempts=2, delay=1.0)
def get_fina_indicator(
    ticker: str,
    start_date: str,
    end_date: str | None = None,
    pro=None,
    raw_dir: Path | None = None,
) -> pd.DataFrame:
    """
    Fetch financial indicators with ann_date for point-in-time alignment.

    Parameters
    ----------
    ticker : str
        Six-digit code.
    start_date : str
        Report period start YYYYMMDD.
    end_date : str | None
        Report period end YYYYMMDD.
    pro : optional
        Tushare pro API.
    raw_dir : Path | None
        Save raw snapshot.

    Returns
    -------
    pd.DataFrame
        Columns include available_date (=ann_date), roe, debt_to_assets, etc.
    """
    pro = pro or _get_pro()
    if pro is None:
        return empty_fundamental_df()

    ts_code = to_ts_code(ticker)
    kwargs: dict = {"ts_code": ts_code, "start_date": start_date.replace("-", "")}
    if end_date:
        kwargs["end_date"] = end_date.replace("-", "")

    df = pro.fina_indicator(
        **kwargs,
        fields="ts_code,ann_date,end_date,roe,debt_to_assets,netprofit_margin,bps",
    )
    if df is None or df.empty:
        return empty_fundamental_df()

    df["ticker"] = normalize_ticker(ticker)
    df["available_date"] = ensure_datetime(df["ann_date"])
    df["report_date"] = ensure_datetime(df["end_date"])
    for col in ("roe", "debt_to_assets"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")

    if raw_dir:
        save_dataframe(df, _raw_dir(raw_dir) / "fina_indicator" / normalize_ticker(ticker))
    return df.sort_values("available_date").reset_index(drop=True)


@with_retry(max_attempts=2, delay=1.0)
def get_index_daily(
    benchmark_code: str,
    start_date: str,
    end_date: str,
    pro=None,
    raw_dir: Path | None = None,
) -> pd.DataFrame:
    """
    Fetch index daily bars for benchmark.

    Parameters
    ----------
    benchmark_code : str
        e.g. '000300.SH' or '000300'.
    start_date, end_date : str
        YYYYMMDD range.
    pro : optional
        Tushare pro API.
    raw_dir : Path | None
        Save raw snapshot.

    Returns
    -------
    pd.DataFrame
        benchmark_df.
    """
    pro = pro or _get_pro()
    if pro is None:
        return empty_benchmark_df()

    code = benchmark_code.upper()
    if "." not in code:
        code = f"{normalize_ticker(code)}.SH"
    start = start_date.replace("-", "")
    end = end_date.replace("-", "")

    df = pro.index_daily(ts_code=code, start_date=start, end_date=end)
    if df is None or df.empty and code.endswith(".SH"):
        alt = code.replace(".SH", ".SZ")
        df = pro.index_daily(ts_code=alt, start_date=start, end_date=end)
        code = alt

    if df is None or df.empty:
        return empty_benchmark_df()

    df["trade_date"] = ensure_datetime(df["trade_date"])
    df["benchmark_code"] = normalize_ticker(code.split(".")[0])
    df["close"] = pd.to_numeric(df["close"], errors="coerce")
    df["daily_return"] = df["close"].pct_change()
    out = df[[c for c in BENCHMARK_COLUMNS if c in df.columns]]

    if raw_dir:
        save_dataframe(out, _raw_dir(raw_dir) / f"index_daily_{code}")
    return out.sort_values("trade_date").reset_index(drop=True)


@with_retry(max_attempts=2, delay=1.0)
def get_suspend_info(
    start_date: str,
    end_date: str,
    tickers: Iterable[str] | None = None,
    pro=None,
    raw_dir: Path | None = None,
) -> pd.DataFrame:
    """
    Fetch daily suspend/resume records.

    Parameters
    ----------
    start_date, end_date : str
        YYYYMMDD range.
    tickers : Iterable[str] | None
        Optional filter; if None fetches by date range.
    pro : optional
        Tushare pro API.
    raw_dir : Path | None
        Save raw snapshot.

    Returns
    -------
    pd.DataFrame
        Columns: ticker, trade_date, suspend_type.
    """
    pro = pro or _get_pro()
    if pro is None:
        return pd.DataFrame(columns=["ticker", "trade_date", "suspend_type"])

    start = start_date.replace("-", "")
    end = end_date.replace("-", "")
    frames: list[pd.DataFrame] = []

    if tickers:
        for t in tickers:
            ts_code = to_ts_code(t)
            try:
                part = pro.suspend_d(ts_code=ts_code, start_date=start, end_date=end)
                if part is not None and not part.empty:
                    part["ticker"] = normalize_ticker(t)
                    part["trade_date"] = ensure_datetime(part["trade_date"])
                    frames.append(part)
            except Exception as exc:
                logger.debug("suspend_d(%s): %s", t, exc)
    else:
        part = pro.suspend_d(start_date=start, end_date=end, suspend_type="S")
        if part is not None and not part.empty:
            part["ticker"] = part["ts_code"].str.split(".").str[0].map(normalize_ticker)
            part["trade_date"] = ensure_datetime(part["trade_date"])
            frames.append(part)

    if not frames:
        return pd.DataFrame(columns=["ticker", "trade_date", "suspend_type"])

    out = pd.concat(frames, ignore_index=True)
    if raw_dir:
        save_dataframe(out, _raw_dir(raw_dir) / "suspend_d")
    return out.drop_duplicates(subset=["ticker", "trade_date"]).reset_index(drop=True)


@with_retry(max_attempts=2, delay=1.0)
def get_limit_info(
    trade_date: str,
    pro=None,
    raw_dir: Path | None = None,
) -> pd.DataFrame:
    """
    Fetch daily up/down limit prices for all stocks on one date.

    Parameters
    ----------
    trade_date : str
        YYYYMMDD.
    pro : optional
        Tushare pro API.
    raw_dir : Path | None
        Save raw snapshot.

    Returns
    -------
    pd.DataFrame
        Columns: ticker, trade_date, up_limit, down_limit, pre_close.
    """
    pro = pro or _get_pro()
    if pro is None:
        return pd.DataFrame(columns=["ticker", "trade_date", "up_limit", "down_limit"])

    td = trade_date.replace("-", "")
    df = pro.stk_limit(trade_date=td)
    if df is None or df.empty:
        return pd.DataFrame(columns=["ticker", "trade_date", "up_limit", "down_limit"])

    df["ticker"] = df["ts_code"].str.split(".").str[0].map(normalize_ticker)
    df["trade_date"] = ensure_datetime(df["trade_date"])
    if raw_dir:
        save_dataframe(df, _raw_dir(raw_dir) / f"stk_limit_{td}")
    return df.reset_index(drop=True)
