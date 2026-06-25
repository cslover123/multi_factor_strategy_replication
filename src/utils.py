"""Shared utilities: field mapping, I/O, retry, ticker normalization."""

from __future__ import annotations

import logging
import time
from functools import wraps
from pathlib import Path
from typing import Any, Callable, TypeVar

import pandas as pd

logger = logging.getLogger(__name__)

F = TypeVar("F", bound=Callable[..., Any])

# ---------------------------------------------------------------------------
# Standard column schemas
# ---------------------------------------------------------------------------

PRICE_COLUMNS = [
    "trade_date",
    "ticker",
    "open",
    "high",
    "low",
    "close",
    "adj_close",
    "volume",
    "amount",
    "daily_return",
    "is_tradable",
]

FUNDAMENTAL_COLUMNS = [
    "trade_date",
    "available_date",
    "ticker",
    "pe_ttm",
    "pb",
    "roe",
    "debt_to_assets",
    "net_profit",
    "book_value",
    "total_mv",
    "circ_mv",
]

INDUSTRY_COLUMNS = ["ticker", "industry", "effective_date"]

BENCHMARK_COLUMNS = ["trade_date", "benchmark_code", "close", "daily_return"]

# AkShare Chinese -> English mappings
AK_PRICE_MAP = {
    "日期": "trade_date",
    "股票代码": "ticker",
    "开盘": "open",
    "最高": "high",
    "最低": "low",
    "收盘": "close",
    "成交量": "volume",
    "成交额": "amount",
}

AK_BENCHMARK_MAP = {
    "日期": "trade_date",
    "date": "trade_date",
    "开盘": "open",
    "open": "open",
    "最高": "high",
    "high": "high",
    "最低": "low",
    "low": "low",
    "收盘": "close",
    "close": "close",
    "成交量": "volume",
    "volume": "volume",
    "成交额": "amount",
    "amount": "amount",
}

AK_VALUE_MAP = {
    "数据日期": "trade_date",
    "PE(TTM)": "pe_ttm",
    "市净率": "pb",
    "总市值": "total_mv",
    "流通市值": "circ_mv",
    "总股本": "total_shares",
    "每股净资产_调整后(元)": "bps",
}

AK_FINANCIAL_MAP = {
    "日期": "report_date",
    "净资产收益率(%)": "roe",
    "资产负债率(%)": "debt_to_assets",
    "扣除非经常性损益后的净利润(元)": "net_profit",
    "每股净资产_调整后(元)": "bps",
    "总资产(元)": "total_assets",
}


def normalize_ticker(ticker: str | int) -> str:
    """
    Normalize A-share ticker to 6-digit zero-padded string.

    Parameters
    ----------
    ticker : str | int
        Raw ticker code, possibly with exchange suffix.

    Returns
    -------
    str
        Six-digit ticker string.
    """
    s = str(ticker).strip().upper()
    for suffix in (".SH", ".SZ", ".BJ"):
        s = s.replace(suffix, "")
    if s.startswith(("SH", "SZ", "BJ")) and len(s) > 6:
        s = s[2:]
    return s.zfill(6)


def to_ts_code(ticker: str) -> str:
    """
    Convert 6-digit ticker to Tushare ts_code format.

    Parameters
    ----------
    ticker : str
        Six-digit A-share code.

    Returns
    -------
    str
        Tushare code like '000001.SZ'.
    """
    t = normalize_ticker(ticker)
    if t.startswith("6"):
        return f"{t}.SH"
    if t.startswith(("4", "8", "9")):
        return f"{t}.BJ"
    return f"{t}.SZ"


def rename_present(df: pd.DataFrame, mapping: dict[str, str]) -> pd.DataFrame:
    """Rename columns that exist in mapping; leave others unchanged."""
    present = {k: v for k, v in mapping.items() if k in df.columns}
    return df.rename(columns=present)


def ensure_datetime(series: pd.Series) -> pd.Series:
    """Parse series to datetime64."""
    return pd.to_datetime(series, errors="coerce")


def pct_to_ratio(value: float | None) -> float | None:
    """Convert percentage (e.g. 15.5) to ratio (0.155) if value > 1."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    v = float(value)
    return v / 100.0 if abs(v) > 1.0 else v


def with_retry(max_attempts: int = 3, delay: float = 1.5) -> Callable[[F], F]:
    """
    Decorator that retries a function on exception with exponential backoff.

    Parameters
    ----------
    max_attempts : int
        Maximum number of attempts.
    delay : float
        Base delay in seconds between retries.
    """

    def decorator(func: F) -> F:
        @wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            last_exc: Exception | None = None
            for attempt in range(1, max_attempts + 1):
                try:
                    return func(*args, **kwargs)
                except Exception as exc:
                    last_exc = exc
                    if attempt < max_attempts:
                        wait = delay * attempt
                        logger.warning(
                            "%s failed (attempt %d/%d): %s — retry in %.1fs",
                            func.__name__,
                            attempt,
                            max_attempts,
                            exc,
                            wait,
                        )
                        time.sleep(wait)
            raise last_exc  # type: ignore[misc]

        return wrapper  # type: ignore[return-value]

    return decorator


def save_dataframe(df: pd.DataFrame, path: Path, *, also_csv: bool = True) -> Path:
    """
    Save DataFrame as parquet; fall back to csv if parquet unavailable.

    When ``also_csv`` is True (default), also writes a sibling ``.csv`` file
    for tables under ``results/`` (spec: report-friendly csv output).

    Parameters
    ----------
    df : pd.DataFrame
        Data to save.
    path : Path
        Target path without extension or with .parquet/.csv.
    also_csv : bool
        Write an additional UTF-8 CSV copy when primary format is parquet.

    Returns
    -------
    Path
        Actual file path written.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix == ".csv":
        df.to_csv(path, index=False, encoding="utf-8-sig")
        return path

    out = path.with_suffix(".parquet") if path.suffix != ".parquet" else path
    try:
        df.to_parquet(out, index=False)
        if also_csv:
            csv_path = out.with_suffix(".csv")
            df.to_csv(csv_path, index=False, encoding="utf-8-sig")
        return out
    except Exception as exc:
        logger.warning("Parquet save failed (%s), falling back to csv", exc)
        out = out.with_suffix(".csv")
        df.to_csv(out, index=False, encoding="utf-8-sig")
        return out


def load_dataframe(path: Path) -> pd.DataFrame | None:
    """
    Load DataFrame from parquet or csv.

    Parameters
    ----------
    path : Path
        Base path; tries .parquet then .csv.

    Returns
    -------
    pd.DataFrame | None
        Loaded data or None if file not found.
    """
    candidates = [path]
    if path.suffix not in (".parquet", ".csv"):
        candidates = [path.with_suffix(".parquet"), path.with_suffix(".csv")]
    for p in candidates:
        if p.exists():
            if p.suffix == ".parquet":
                return pd.read_parquet(p)
            try:
                return pd.read_csv(
                    p,
                    parse_dates=["trade_date", "available_date", "effective_date"],
                    infer_datetime_format=True,
                )
            except ValueError:
                return pd.read_csv(p)
    return None


def empty_price_df() -> pd.DataFrame:
    """Return empty price DataFrame with standard columns."""
    return pd.DataFrame(columns=PRICE_COLUMNS)


def empty_fundamental_df() -> pd.DataFrame:
    """Return empty fundamental DataFrame with standard columns."""
    return pd.DataFrame(columns=FUNDAMENTAL_COLUMNS)


def empty_benchmark_df() -> pd.DataFrame:
    """Return empty benchmark DataFrame with standard columns."""
    return pd.DataFrame(columns=BENCHMARK_COLUMNS)


def resolve_end_date(end_date: str) -> str:
    """
    Resolve 'latest_available' to today's YYYYMMDD string.

    Parameters
    ----------
    end_date : str
        End date or 'latest_available'.

    Returns
    -------
    str
        YYYYMMDD formatted date string.
    """
    if end_date == "latest_available":
        return pd.Timestamp.today().strftime("%Y%m%d")
    return end_date.replace("-", "")


def setup_logging(log_dir: Path | None = None, level: int = logging.INFO) -> None:
    """Configure root logger with console and optional file handler."""
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if log_dir:
        log_dir.mkdir(parents=True, exist_ok=True)
        fh = logging.FileHandler(log_dir / "download.log", encoding="utf-8")
        handlers.append(fh)
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=handlers,
        force=True,
    )
