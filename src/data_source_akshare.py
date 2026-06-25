"""
AkShare data source adapter.

Wraps official AkShare interfaces, maps Chinese columns to project standard fields,
and persists raw/interim snapshots under data/raw/akshare/ and data/interim/.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Iterable

import numpy as np
import pandas as pd

from src.utils import (
    AK_BENCHMARK_MAP,
    AK_FINANCIAL_MAP,
    AK_PRICE_MAP,
    AK_VALUE_MAP,
    BENCHMARK_COLUMNS,
    FUNDAMENTAL_COLUMNS,
    INDUSTRY_COLUMNS,
    PRICE_COLUMNS,
    empty_benchmark_df,
    empty_fundamental_df,
    empty_price_df,
    ensure_datetime,
    normalize_ticker,
    pct_to_ratio,
    rename_present,
    save_dataframe,
    with_retry,
)

logger = logging.getLogger(__name__)

RAW_SUBDIR = "akshare"
REQUEST_SLEEP = 0.6  # seconds between API calls to reduce rate-limit errors
INDUSTRY_UNKNOWN = "Unknown"

# Minute-level API — documented for probe only, not used in daily pipeline
PRICE_API_MINUTE_ONLY = "stock_zh_a_hist_min_em"

SINA_PRICE_MAP = {
    "date": "trade_date",
    "open": "open",
    "high": "high",
    "low": "low",
    "close": "close",
    "volume": "volume",
}

TENCENT_PRICE_MAP = {
    "date": "trade_date",
    "open": "open",
    "high": "high",
    "low": "low",
    "close": "close",
    "amount": "amount",
}


def _sina_symbol(ticker: str) -> str:
    """Sina-style symbol prefix (sh/sz)."""
    t = normalize_ticker(ticker)
    return f"sh{t}" if t.startswith("6") else f"sz{t}"
def _tencent_symbol(ticker: str) -> str:
    """Build Tencent-style symbol prefix (sh/sz)."""
    t = normalize_ticker(ticker)
    return f"sh{t}" if t.startswith("6") else f"sz{t}"


def _fetch_price_eastmoney(ak, ticker: str, start: str, end: str, adjust: str) -> pd.DataFrame:
    """East Money daily history (stock_zh_a_hist)."""
    return ak.stock_zh_a_hist(
        symbol=ticker,
        period="daily",
        start_date=start,
        end_date=end,
        adjust=adjust,
    )


def _fetch_price_sina_daily(ak, ticker: str, start: str, end: str, adjust: str) -> pd.DataFrame:
    """Sina daily history (stock_zh_a_daily)."""
    return ak.stock_zh_a_daily(
        symbol=_sina_symbol(ticker),
        start_date=start,
        end_date=end,
        adjust=adjust,
    )


def _fetch_price_tencent(ak, ticker: str, start: str, end: str, adjust: str) -> pd.DataFrame:
    """Tencent daily history (stock_zh_a_hist_tx; no volume, has amount)."""
    return ak.stock_zh_a_hist_tx(
        symbol=_tencent_symbol(ticker),
        start_date=start,
        end_date=end,
        adjust=adjust or "",
    )


# Ordered fallback chain: (api_name, adjust). qfq attempts first, then unadjusted.
DAILY_PRICE_FETCH_CHAIN: list[tuple[str, str]] = [
    ("stock_zh_a_hist", "qfq"),
    ("stock_zh_a_daily", "qfq"),
    ("stock_zh_a_hist_tx", "qfq"),
    ("stock_zh_a_hist", ""),
    ("stock_zh_a_daily", ""),
    ("stock_zh_a_hist_tx", ""),
]


def _call_price_api(ak, api_name: str, ticker: str, start: str, end: str, adjust: str) -> pd.DataFrame:
    """Invoke a single AkShare daily price API."""
    t = normalize_ticker(ticker)
    if api_name == "stock_zh_a_hist":
        return _fetch_price_eastmoney(ak, t, start, end, adjust)
    if api_name == "stock_zh_a_daily":
        return _fetch_price_sina_daily(ak, t, start, end, adjust)
    if api_name == "stock_zh_a_hist_tx":
        return _fetch_price_tencent(ak, t, start, end, adjust)
    raise ValueError(f"Unsupported price API: {api_name}")


def _normalize_price_raw(raw: pd.DataFrame, api_name: str, ticker: str) -> pd.DataFrame:
    """Map provider-specific OHLCV columns to East Money-style before standardization."""
    if raw is None or raw.empty:
        return raw
    df = raw.copy()
    if api_name == "stock_zh_a_hist":
        return df
    if api_name == "stock_zh_a_daily":
        out = rename_present(df, SINA_PRICE_MAP)
        out["股票代码"] = normalize_ticker(ticker)
        if "amount" not in out.columns and "volume" in out.columns and "close" in out.columns:
            out["amount"] = pd.to_numeric(out["volume"], errors="coerce") * pd.to_numeric(
                out["close"], errors="coerce"
            )
        return out
    if api_name == "stock_zh_a_hist_tx":
        out = rename_present(df, TENCENT_PRICE_MAP)
        out = out.rename(
            columns={
                "trade_date": "日期",
                "open": "开盘",
                "close": "收盘",
                "high": "最高",
                "low": "最低",
                "amount": "成交额",
            }
        )
        out["股票代码"] = normalize_ticker(ticker)
        out["成交量"] = np.nan
        return out
    return df


def probe_daily_price_api(
    ticker: str,
    start_date: str,
    end_date: str,
    api_name: str,
    adjust: str = "qfq",
) -> dict:
    """
    Test one daily price API and return status dict (for check_data_sources.py).

    Returns
    -------
    dict
        keys: api, adjust, ticker, ok, rows, error, detail
    """
    ak = _import_akshare()
    t = normalize_ticker(ticker)
    start = start_date.replace("-", "")
    end = end_date.replace("-", "")
    try:
        raw = _call_price_api(ak, api_name, t, start, end, adjust)
        df = _standardize_price(_normalize_price_raw(raw, api_name, t), t, qfq=(adjust == "qfq"))
        ok = len(df) > 0 and df["close"].notna().any()
        return {
            "api": api_name,
            "adjust": adjust or "none",
            "ticker": t,
            "ok": ok,
            "rows": len(df),
            "error": "",
            "detail": f"rows={len(df)}, api={api_name}, adjust={adjust or 'none'}",
        }
    except Exception as exc:
        return {
            "api": api_name,
            "adjust": adjust or "none",
            "ticker": t,
            "ok": False,
            "rows": 0,
            "error": f"{type(exc).__name__}: {exc}",
            "detail": str(exc),
        }


def probe_all_daily_price_apis(
    ticker: str,
    start_date: str,
    end_date: str,
    preferred_adjust: str = "qfq",
) -> list[dict]:
    """Run all configured daily price APIs for diagnostics."""
    results: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for api_name, adjust in DAILY_PRICE_FETCH_CHAIN:
        key = (api_name, adjust)
        if key in seen:
            continue
        seen.add(key)
        results.append(probe_daily_price_api(ticker, start_date, end_date, api_name, adjust))
        time.sleep(REQUEST_SLEEP)
    return results


def fetch_daily_price_with_fallback(
    ticker: str,
    start_date: str,
    end_date: str,
    adjust: str = "qfq",
) -> tuple[pd.DataFrame, str, str, list[str]]:
    """
    Try daily price APIs in order until one succeeds.

    Returns
    -------
    tuple
        (standard price_df, api_used, adjust_used, warnings)
    """
    ak = _import_akshare()
    t = normalize_ticker(ticker)
    start = start_date.replace("-", "")
    end = end_date.replace("-", "")
    warnings: list[str] = []
    errors: list[str] = []

    chain = list(DAILY_PRICE_FETCH_CHAIN)
    if adjust not in ("", "qfq", "hfq"):
        chain = [(a, adjust) for a in ("stock_zh_a_hist", "stock_zh_a_daily", "stock_zh_a_hist_tx")] + chain

    for api_name, adj in chain:
        try:
            raw = _call_price_api(ak, api_name, t, start, end, adj)
            if raw is None or raw.empty:
                errors.append(f"{api_name}({adj or 'none'}): empty")
                continue
            norm = _normalize_price_raw(raw, api_name, t)
            df = _standardize_price(norm, t, qfq=(adj == "qfq"))
            if df.empty:
                errors.append(f"{api_name}({adj or 'none'}): standardized empty")
                continue
            if adjust == "qfq" and adj != "qfq":
                warnings.append(
                    f"Requested adjust={adjust!r} unavailable; using unadjusted data from {api_name}."
                )
            if api_name != "stock_zh_a_hist":
                warnings.append(f"Primary East Money API failed; using fallback {api_name}.")
            if api_name == "stock_zh_a_hist_tx":
                warnings.append("Tencent API has no volume; tradability uses amount.")
            for w in warnings:
                logger.warning(w)
            return df, api_name, adj, warnings
        except Exception as exc:
            err = f"{api_name}({adj or 'none'}): {type(exc).__name__}: {exc}"
            errors.append(err)
            logger.warning("Price fetch failed — %s", err)
            time.sleep(REQUEST_SLEEP)

    logger.error("All daily price APIs failed for %s. Errors: %s", t, "; ".join(errors))
    return empty_price_df(), "", "", errors


def _import_akshare():
    """Lazy import akshare."""
    import akshare as ak  # noqa: WPS433

    return ak


def _raw_dir(base: Path) -> Path:
    d = base / RAW_SUBDIR
    d.mkdir(parents=True, exist_ok=True)
    return d


def _interim_dir(base: Path) -> Path:
    d = base.parent / "interim" / RAW_SUBDIR
    d.mkdir(parents=True, exist_ok=True)
    return d


def _standardize_price(raw: pd.DataFrame, ticker: str, qfq: bool = True) -> pd.DataFrame:
    """Map AkShare OHLCV output to standard price_df."""
    if raw is None or raw.empty:
        return empty_price_df()
    df = rename_present(raw.copy(), AK_PRICE_MAP)
    df["trade_date"] = ensure_datetime(df["trade_date"])
    df["ticker"] = normalize_ticker(ticker)
    for col in ("open", "high", "low", "close", "volume", "amount"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    if "adj_close" not in df.columns and "close" in df.columns:
        df["adj_close"] = df["close"]

    if "volume" not in df.columns:
        df["volume"] = np.nan
    if "amount" not in df.columns:
        df["amount"] = np.nan

    df["daily_return"] = df.groupby("ticker")["adj_close"].pct_change()
    # Tradable if close exists and (volume>0 or amount>0)
    vol_ok = df["volume"].fillna(0) > 0
    amt_ok = df["amount"].fillna(0) > 0
    df["is_tradable"] = df["close"].notna() & (vol_ok | amt_ok)
    cols = [c for c in PRICE_COLUMNS if c in df.columns]
    return df[cols].sort_values(["ticker", "trade_date"]).reset_index(drop=True)


@with_retry(max_attempts=3, delay=2.0)
def get_stock_list(raw_dir: Path | None = None) -> pd.DataFrame:
    """
    Fetch A-share stock list with ticker, name, exchange, list_date where available.

    Primary: stock_info_a_code_name (code, name).
    list_date / exchange merged from SSE/SZSE listing tables when possible.

    Parameters
    ----------
    raw_dir : Path | None
        Directory to save raw snapshot.

    Returns
    -------
    pd.DataFrame
        Columns: ticker, name, exchange, list_date (may be NaT if unavailable).
    """
    ak = _import_akshare()
    base = ak.stock_info_a_code_name()
    base = base.rename(columns={"code": "ticker", "name": "name"})
    base["ticker"] = base["ticker"].map(normalize_ticker)
    base["exchange"] = base["ticker"].apply(
        lambda t: "SSE" if t.startswith("6") else ("BSE" if t.startswith(("4", "8")) else "SZSE")
    )
    base["list_date"] = pd.NaT

    list_frames: list[pd.DataFrame] = []
    for fn_name, symbol, exch in (
        ("stock_info_sh_name_code", "主板A股", "SSE"),
        ("stock_info_sz_name_code", "A股列表", "SZSE"),
    ):
        try:
            fn = getattr(ak, fn_name)
            part = fn(symbol=symbol)
            code_col = "证券代码" if "证券代码" in part.columns else part.columns[0]
            date_col = "上市日期" if "上市日期" in part.columns else None
            if date_col:
                tmp = part[[code_col, date_col]].copy()
                tmp.columns = ["ticker", "list_date"]
                tmp["ticker"] = tmp["ticker"].map(normalize_ticker)
                tmp["list_date"] = ensure_datetime(tmp["list_date"])
                tmp["exchange"] = exch
                list_frames.append(tmp)
            time.sleep(REQUEST_SLEEP)
        except Exception as exc:
            logger.warning("Could not fetch list_date from %s: %s", fn_name, exc)

    if list_frames:
        listings = pd.concat(list_frames, ignore_index=True).drop_duplicates("ticker")
        base = base.drop(columns=["list_date", "exchange"], errors="ignore")
        base = base.merge(listings[["ticker", "list_date", "exchange"]], on="ticker", how="left")
        base["exchange"] = base["exchange"].fillna(
            base["ticker"].apply(
                lambda t: "SSE" if str(t).startswith("6") else "SZSE"
            )
        )

    if raw_dir:
        save_dataframe(base, _raw_dir(raw_dir) / "stock_list")

    logger.info("AkShare stock list: %d rows", len(base))
    return base


@with_retry(max_attempts=2, delay=2.0)
def get_daily_price(
    ticker: str,
    start_date: str,
    end_date: str,
    adjust: str = "qfq",
    raw_dir: Path | None = None,
) -> pd.DataFrame:
    """
    Download daily OHLCV for one ticker (前复权 by default).

    Fallback chain (see DAILY_PRICE_FETCH_CHAIN):
    1. stock_zh_a_hist (East Money)
    2. stock_zh_a_daily (Sina)
    3. stock_zh_a_hist_tx (Tencent)
    Each with qfq first, then unadjusted if qfq fails.

    Parameters
    ----------
    ticker : str
        Six-digit A-share code.
    start_date, end_date : str
        YYYYMMDD date range.
    adjust : str
        '' | 'qfq' | 'hfq' (hfq uses same chain; East Money supports hfq).
    raw_dir : Path | None
        Save per-ticker raw CSV under raw_dir/akshare/prices/.

    Returns
    -------
    pd.DataFrame
        Standard price_df.
    """
    df, api_used, adj_used, _warnings = fetch_daily_price_with_fallback(
        ticker, start_date, end_date, adjust=adjust
    )

    if raw_dir and api_used and not df.empty:
        save_dataframe(df, _raw_dir(raw_dir) / "prices" / f"{normalize_ticker(ticker)}_{api_used}_{adj_used or 'none'}")
    if raw_dir and not df.empty:
        save_dataframe(df, _interim_dir(raw_dir) / "prices" / f"{normalize_ticker(ticker)}")
    return df


def get_benchmark_price(
    benchmark_code: str,
    start_date: str,
    end_date: str,
    raw_dir: Path | None = None,
) -> pd.DataFrame:
    """
    Download index daily close for benchmark (e.g. CSI 300 = 000300).

    Tries index_zh_a_hist first, falls back to stock_zh_index_daily.

    Parameters
    ----------
    benchmark_code : str
        Index code like '000300' or 'sh000300'.
    start_date, end_date : str
        YYYYMMDD range.
    raw_dir : Path | None
        Optional raw save directory.

    Returns
    -------
    pd.DataFrame
        benchmark_df with trade_date, benchmark_code, close, daily_return.
    """
    ak = _import_akshare()
    code = benchmark_code.replace("sh", "").replace("SH", "").replace(".SH", "")
    start = start_date.replace("-", "")
    end = end_date.replace("-", "")
    raw: pd.DataFrame | None = None
    api_used = ""

    for attempt in range(3):
        try:
            raw = ak.index_zh_a_hist(
                symbol=code,
                period="daily",
                start_date=start,
                end_date=end,
            )
            api_used = "index_zh_a_hist"
            break
        except Exception as exc:
            logger.warning("index_zh_a_hist(%s) attempt %d failed: %s", code, attempt + 1, exc)
            time.sleep(2 * (attempt + 1))

    if raw is None or raw.empty:
        sina_symbol = benchmark_code if benchmark_code.lower().startswith(("sh", "sz")) else f"sh{code}"
        try:
            raw = ak.stock_zh_index_daily(symbol=sina_symbol)
            api_used = "stock_zh_index_daily"
        except Exception as exc:
            logger.error("Benchmark fallback failed for %s: %s", benchmark_code, exc)
            return empty_benchmark_df()

    df = rename_present(raw.copy(), AK_BENCHMARK_MAP)
    df["trade_date"] = ensure_datetime(df["trade_date"])
    df = df[(df["trade_date"] >= pd.to_datetime(start)) & (df["trade_date"] <= pd.to_datetime(end))]
    df["benchmark_code"] = code
    df["close"] = pd.to_numeric(df["close"], errors="coerce")
    df["daily_return"] = df["close"].pct_change()
    out = df[[c for c in BENCHMARK_COLUMNS if c in df.columns]].sort_values("trade_date")

    if raw_dir:
        save_dataframe(raw, _raw_dir(raw_dir) / f"benchmark_{code}_{api_used}_raw")
        save_dataframe(out, _interim_dir(raw_dir) / f"benchmark_{code}")

    logger.info("Benchmark %s via %s: %d rows", code, api_used, len(out))
    return out.reset_index(drop=True)


def _fetch_value_history(ticker: str) -> pd.DataFrame:
    """Fetch daily valuation history via stock_value_em."""
    ak = _import_akshare()
    raw = ak.stock_value_em(symbol=normalize_ticker(ticker))
    return rename_present(raw, AK_VALUE_MAP)


def _fetch_financial_reports(ticker: str, start_year: str) -> pd.DataFrame:
    """Fetch quarterly financial indicators via Sina API."""
    ak = _import_akshare()
    raw = ak.stock_financial_analysis_indicator(
        symbol=normalize_ticker(ticker),
        start_year=start_year,
    )
    return rename_present(raw, AK_FINANCIAL_MAP)


def _financial_to_standard(fin: pd.DataFrame, ticker: str, lag_days: int = 90) -> pd.DataFrame:
    """Convert report-period financial data to fundamental_df with available_date lag."""
    if fin.empty:
        return pd.DataFrame()
    df = fin.copy()
    df["report_date"] = ensure_datetime(df.get("report_date", df.get("日期")))
    df["available_date"] = df["report_date"] + pd.Timedelta(days=lag_days)
    df["ticker"] = normalize_ticker(ticker)
    if "roe" in df.columns:
        df["roe"] = pd.to_numeric(df["roe"], errors="coerce")
        df["roe"] = df["roe"].apply(pct_to_ratio)
    if "debt_to_assets" in df.columns:
        df["debt_to_assets"] = pd.to_numeric(df["debt_to_assets"], errors="coerce")
        df["debt_to_assets"] = df["debt_to_assets"].apply(pct_to_ratio)
    if "net_profit" in df.columns:
        df["net_profit"] = pd.to_numeric(df["net_profit"], errors="coerce")
    if "bps" in df.columns and "total_shares" in df.columns:
        df["book_value"] = pd.to_numeric(df["bps"], errors="coerce") * pd.to_numeric(
            df["total_shares"], errors="coerce"
        )
    elif "total_assets" in df.columns and "debt_to_assets" in df.columns:
        # approximate book_value from assets * (1 - debt_ratio)
        df["book_value"] = pd.to_numeric(df["total_assets"], errors="coerce") * (
            1 - df["debt_to_assets"].fillna(0)
        )
    return df


def get_fundamental_data(
    tickers: str | Iterable[str],
    start_date: str,
    end_date: str,
    raw_dir: Path | None = None,
    lag_days: int = 90,
) -> pd.DataFrame:
    """
    Best-effort fundamental + valuation panel for given tickers.

    Combines:
    - stock_value_em: daily pe_ttm, pb, total_mv, circ_mv
    - stock_financial_analysis_indicator: report-period roe, debt_to_assets, net_profit

    Parameters
    ----------
    tickers : str | Iterable[str]
        One or many tickers.
    start_date, end_date : str
        YYYYMMDD filter on trade_date / available_date.
    raw_dir : Path | None
        Save raw snapshots.
    lag_days : int
        Days after report_date before financial data is usable (no ann_date).

    Returns
    -------
    pd.DataFrame
        fundamental_df; missing fields remain NaN.
    """
    if isinstance(tickers, str):
        ticker_list = [normalize_ticker(tickers)]
    else:
        ticker_list = [normalize_ticker(t) for t in tickers]

    start = pd.to_datetime(start_date.replace("-", ""))
    end = pd.to_datetime(end_date.replace("-", ""))
    start_year = str(start.year - 1)

    value_frames: list[pd.DataFrame] = []
    fin_frames: list[pd.DataFrame] = []

    for i, t in enumerate(ticker_list):
        try:
            val = _fetch_value_history(t)
            val["trade_date"] = ensure_datetime(val["trade_date"])
            val["ticker"] = t
            for col in ("pe_ttm", "pb", "total_mv", "circ_mv"):
                if col in val.columns:
                    val[col] = pd.to_numeric(val[col], errors="coerce")
            val = val[(val["trade_date"] >= start) & (val["trade_date"] <= end)]
            value_frames.append(val)
            if raw_dir:
                save_dataframe(val, _raw_dir(raw_dir) / "fundamental" / f"{t}_value")
        except Exception as exc:
            logger.warning("stock_value_em(%s) failed: %s", t, exc)

        try:
            fin_raw = _fetch_financial_reports(t, start_year)
            fin = _financial_to_standard(fin_raw, t, lag_days=lag_days)
            if not fin.empty:
                fin_frames.append(fin)
                if raw_dir:
                    save_dataframe(fin_raw, _raw_dir(raw_dir) / "fundamental" / f"{t}_financial_raw")
        except Exception as exc:
            logger.warning("financial indicator(%s) failed: %s", t, exc)

        if (i + 1) % 10 == 0:
            logger.info("Fundamental progress: %d/%d", i + 1, len(ticker_list))
        time.sleep(REQUEST_SLEEP)

    if not value_frames:
        return empty_fundamental_df()

    daily = pd.concat(value_frames, ignore_index=True)
    daily = daily.drop_duplicates(subset=["ticker", "trade_date"])

    if fin_frames:
        fin_all = pd.concat(fin_frames, ignore_index=True)
        fin_cols = ["ticker", "available_date", "roe", "debt_to_assets", "net_profit", "book_value"]
        fin_all = fin_all[[c for c in fin_cols if c in fin_all.columns]]
        # as-of merge: for each trade_date attach latest available financial record
        daily = daily.sort_values(["ticker", "trade_date"])
        fin_all = fin_all.sort_values(["ticker", "available_date"])
        merged_parts: list[pd.DataFrame] = []
        for t, grp in daily.groupby("ticker"):
            fsub = fin_all[fin_all["ticker"] == t]
            if fsub.empty:
                merged_parts.append(grp)
                continue
            grp = grp.sort_values("trade_date")
            fsub = fsub.sort_values("available_date")
            m = pd.merge_asof(
                grp,
                fsub.drop(columns=["ticker"], errors="ignore"),
                left_on="trade_date",
                right_on="available_date",
                direction="backward",
            )
            merged_parts.append(m)
        daily = pd.concat(merged_parts, ignore_index=True)
    else:
        daily["available_date"] = pd.NaT

    out_cols = [c for c in FUNDAMENTAL_COLUMNS if c in daily.columns]
    out = daily[out_cols].sort_values(["ticker", "trade_date"]).reset_index(drop=True)

    if raw_dir:
        save_dataframe(out, _interim_dir(raw_dir) / "fundamental_panel")

    logger.info("Fundamental panel: %d rows for %d tickers", len(out), len(ticker_list))
    return out


def industry_neutralization_enabled(industry_df: pd.DataFrame, unknown_threshold: float = 0.5) -> bool:
    """
    Return False when too many tickers lack real industry labels.

    Parameters
    ----------
    industry_df : pd.DataFrame
        Mapping with ``industry`` column.
    unknown_threshold : float
        Disable neutralization if unknown/missing ratio exceeds this.

    Returns
    -------
    bool
    """
    if industry_df is None or industry_df.empty or "industry" not in industry_df.columns:
        return False
    unknown = industry_df["industry"].isna() | industry_df["industry"].astype(str).isin(
        {"", "nan", INDUSTRY_UNKNOWN}
    )
    return float(unknown.mean()) < unknown_threshold


def save_industry_runtime_meta(
    path: Path,
    *,
    neutralize_industry: bool,
    reason: str,
    unknown_ratio: float,
) -> None:
    """Persist industry neutralization runtime decision for downstream modules."""
    import json

    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "neutralize_industry": neutralize_industry,
        "reason": reason,
        "unknown_ratio": unknown_ratio,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def get_industry_for_ticker(ticker: str) -> tuple[str, str]:
    """
    Fetch industry for one ticker with per-source fallback.

    Returns
    -------
    tuple
        (industry, api_used) — industry is INDUSTRY_UNKNOWN if all sources fail.
    """
    ak = _import_akshare()
    t = normalize_ticker(ticker)

    try:
        info = ak.stock_individual_info_em(symbol=t)
        if "item" in info.columns:
            row = info[info["item"] == "行业"]
            if not row.empty and pd.notna(row["value"].iloc[0]):
                return str(row["value"].iloc[0]), "stock_individual_info_em"
    except Exception as exc:
        logger.debug("stock_individual_info_em(%s) failed: %s", t, exc)

    time.sleep(REQUEST_SLEEP)

    try:
        info = ak.stock_individual_basic_info_xq(symbol=t)
        if "item" in info.columns:
            row = info[info["item"].astype(str).str.contains("行业", na=False)]
            if not row.empty and pd.notna(row["value"].iloc[0]):
                return str(row["value"].iloc[0]), "stock_individual_basic_info_xq"
    except Exception as exc:
        logger.debug("stock_individual_basic_info_xq(%s) failed: %s", t, exc)

    return INDUSTRY_UNKNOWN, "fallback_unknown"


def probe_industry_apis(ticker: str) -> list[dict]:
    """Test industry APIs for one ticker (diagnostics)."""
    results: list[dict] = []
    ak = _import_akshare()
    t = normalize_ticker(ticker)

    for api_name, fn in (
        ("stock_individual_info_em", lambda: ak.stock_individual_info_em(symbol=t)),
        ("stock_individual_basic_info_xq", lambda: ak.stock_individual_basic_info_xq(symbol=t)),
    ):
        try:
            raw = fn()
            row = raw[raw["item"].astype(str).str.contains("行业", na=False)] if "item" in raw.columns else pd.DataFrame()
            industry = row["value"].iloc[0] if len(row) else None
            ok = industry is not None and str(industry) not in ("", "nan")
            results.append(
                {
                    "api": api_name,
                    "ticker": t,
                    "ok": ok,
                    "industry": industry if ok else INDUSTRY_UNKNOWN,
                    "error": "",
                }
            )
        except Exception as exc:
            results.append(
                {
                    "api": api_name,
                    "ticker": t,
                    "ok": False,
                    "industry": INDUSTRY_UNKNOWN,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
        time.sleep(REQUEST_SLEEP)

    return results


def get_industry_data(
    raw_dir: Path | None = None,
    tickers: Iterable[str] | None = None,
) -> pd.DataFrame:
    """
    Build ticker -> industry mapping.

    Strategy:
    1. If ``tickers`` provided: per-ticker fallback (fast, for smoke tests).
    2. Else: East Money industry boards (slow, full market).
    3. Failed lookups → industry=INDUSTRY_UNKNOWN.

    Parameters
    ----------
    raw_dir : Path | None
        Save raw industry mapping.
    tickers : Iterable[str] | None
        Optional ticker list for targeted fetch.

    Returns
    -------
    pd.DataFrame
        Columns: ticker, industry, effective_date.
    """
    if tickers is not None:
        ticker_list = [normalize_ticker(t) for t in tickers]
        rows: list[dict] = []
        for t in ticker_list:
            industry, api = get_industry_for_ticker(t)
            rows.append(
                {
                    "ticker": t,
                    "industry": industry,
                    "effective_date": pd.Timestamp.today().normalize(),
                    "source_api": api,
                }
            )
            time.sleep(REQUEST_SLEEP)
        out = pd.DataFrame(rows)
        out = out[[c for c in INDUSTRY_COLUMNS if c in out.columns]]
        if raw_dir and not out.empty:
            save_dataframe(out, _raw_dir(raw_dir) / "industry_mapping")
        logger.info(
            "Industry per-ticker: %d rows, unknown=%d",
            len(out),
            (out["industry"] == INDUSTRY_UNKNOWN).sum() if not out.empty else 0,
        )
        return out.reset_index(drop=True)

    ak = _import_akshare()
    frames: list[pd.DataFrame] = []
    try:
        boards = ak.stock_board_industry_name_em()
        name_col = "板块名称" if "板块名称" in boards.columns else boards.columns[1]
        board_names = boards[name_col].tolist()
        logger.info("Fetching industry constituents for %d boards", len(board_names))

        for i, board in enumerate(board_names):
            try:
                cons = ak.stock_board_industry_cons_em(symbol=board)
                code_col = "代码" if "代码" in cons.columns else cons.columns[1]
                tmp = cons[[code_col]].copy()
                tmp.columns = ["ticker"]
                tmp["ticker"] = tmp["ticker"].map(normalize_ticker)
                tmp["industry"] = board
                tmp["effective_date"] = pd.Timestamp.today().normalize()
                frames.append(tmp)
            except Exception as exc:
                logger.debug("Industry board %s failed: %s", board, exc)
            if (i + 1) % 20 == 0:
                logger.info("Industry boards progress: %d/%d", i + 1, len(board_names))
            time.sleep(REQUEST_SLEEP)

    except Exception as exc:
        logger.warning("stock_board_industry_name_em failed: %s — using per-stock fallback", exc)
        return get_industry_data(raw_dir=raw_dir, tickers=ak.stock_info_a_code_name()["code"].head(100).tolist())

    if not frames:
        return pd.DataFrame(columns=INDUSTRY_COLUMNS)

    out = pd.concat(frames, ignore_index=True)
    out = out.drop_duplicates(subset=["ticker"], keep="first")
    out = out[[c for c in INDUSTRY_COLUMNS if c in out.columns]]

    if raw_dir:
        save_dataframe(out, _raw_dir(raw_dir) / "industry_mapping")
        save_dataframe(out, _interim_dir(raw_dir) / "industry_mapping")

    logger.info("Industry mapping: %d tickers", len(out))
    return out.reset_index(drop=True)


def _industry_fallback_per_stock(raw_dir: Path | None, tickers: list[str] | None = None) -> pd.DataFrame:
    """Deprecated wrapper — use get_industry_data(tickers=...)."""
    return get_industry_data(raw_dir=raw_dir, tickers=tickers)
