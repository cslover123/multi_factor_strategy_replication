#!/usr/bin/env python
"""
Minimal data source connectivity test for AkShare and Tushare Pro.

Tests 1-3 tickers against key interfaces and maps Chinese column names
to project standard English fields. Results are written to results/logs/.

Usage:
    python scripts/check_data_sources.py
    python scripts/check_data_sources.py --tickers 000001 600519
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
import traceback
from datetime import datetime, timedelta
from functools import wraps
from pathlib import Path
from typing import Any, Callable

import pandas as pd

# Project root (parent of scripts/)
PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)

DEFAULT_TICKERS = ["000001", "600519"]
BENCHMARK_CODE = "000300"
START_DATE = (datetime.today() - timedelta(days=365)).strftime("%Y%m%d")
END_DATE = datetime.today().strftime("%Y%m%d")


# ---------------------------------------------------------------------------
# Field mapping helpers
# ---------------------------------------------------------------------------

PRICE_COL_MAP_AK = {
    "日期": "trade_date",
    "股票代码": "ticker",
    "开盘": "open",
    "最高": "high",
    "最低": "low",
    "收盘": "close",
    "成交量": "volume",
    "成交额": "amount",
}

BENCHMARK_COL_MAP_AK = {
    "日期": "trade_date",
    "开盘": "open",
    "最高": "high",
    "最低": "low",
    "收盘": "close",
    "成交量": "volume",
    "成交额": "amount",
}

VALUE_COL_MAP_AK = {
    "数据日期": "trade_date",
    "PE(TTM)": "pe_ttm",
    "市净率": "pb",
    "总市值": "total_mv",
    "流通市值": "circ_mv",
}

FINANCIAL_COL_MAP_AK = {
    "日期": "available_date",
    "净资产收益率(%)": "roe",
    "资产负债率(%)": "debt_to_assets",
    "扣除非经常性损益后的净利润(元)": "net_profit",
}


def rename_columns(df: pd.DataFrame, mapping: dict[str, str]) -> pd.DataFrame:
    """Rename columns present in mapping; leave others unchanged."""
    present = {k: v for k, v in mapping.items() if k in df.columns}
    return df.rename(columns=present)


def df_preview(df: pd.DataFrame, n: int = 3) -> list[dict[str, Any]]:
    """Return JSON-serializable preview rows."""
    if df is None or df.empty:
        return []
    preview = df.head(n).copy()
    for col in preview.columns:
        if pd.api.types.is_datetime64_any_dtype(preview[col]):
            preview[col] = preview[col].astype(str)
    return preview.to_dict(orient="records")


def with_retry(max_attempts: int = 3, delay: float = 2.0) -> Callable:
    """Retry decorator for flaky network APIs."""

    def decorator(func: Callable) -> Callable:
        @wraps(func)
        def wrapper(*args, **kwargs):
            last_exc: Exception | None = None
            for attempt in range(1, max_attempts + 1):
                try:
                    return func(*args, **kwargs)
                except Exception as exc:
                    last_exc = exc
                    if attempt < max_attempts:
                        logger.warning("%s attempt %d failed: %s — retrying", func.__name__, attempt, exc)
                        time.sleep(delay * attempt)
            raise last_exc  # type: ignore[misc]

        return wrapper

    return decorator


def test_result(
    name: str,
    ok: bool,
    detail: str = "",
    preview: list | None = None,
    **extra,
) -> dict:
    """Build a standardized test result dict."""
    row = {
        "test": name,
        "ok": ok,
        "detail": detail,
        "preview": preview or [],
    }
    row.update(extra)
    return row


# ---------------------------------------------------------------------------
# AkShare tests
# ---------------------------------------------------------------------------


def check_akshare_available() -> bool:
    """Return True if akshare is importable."""
    try:
        import akshare  # noqa: F401
        return True
    except ImportError:
        return False


def test_akshare_stock_list() -> dict:
    """Test ak.stock_info_a_code_name()."""
    import akshare as ak

    df = ak.stock_info_a_code_name()
    df = df.rename(columns={"code": "ticker", "name": "name"})
    ok = len(df) > 1000 and "ticker" in df.columns
    return test_result(
        "akshare.stock_info_a_code_name",
        ok,
        f"rows={len(df)}, cols={list(df.columns)}",
        df_preview(df),
    )


@with_retry(max_attempts=2, delay=2.0)
def test_akshare_daily_price_fallbacks(ticker: str) -> list[dict]:
    """Test each AkShare daily price fallback API separately."""
    from src.data_source_akshare import (
        DAILY_PRICE_FETCH_CHAIN,
        PRICE_API_MINUTE_ONLY,
        probe_daily_price_api,
    )

    results: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for api_name, adjust in DAILY_PRICE_FETCH_CHAIN:
        key = (api_name, adjust)
        if key in seen:
            continue
        seen.add(key)
        probe = probe_daily_price_api(ticker, START_DATE, END_DATE, api_name, adjust)
        results.append(
            test_result(
                f"akshare.{api_name}({ticker}, adjust={adjust or 'none'})",
                probe["ok"],
                probe.get("detail") or probe.get("error", ""),
                [{"rows": probe.get("rows", 0), "api": api_name, "adjust": adjust or "none"}],
                category="daily_price",
                ticker=ticker,
                api=api_name,
                adjust=adjust or "none",
            )
        )
        time.sleep(0.5)

    results.append(
        test_result(
            f"akshare.{PRICE_API_MINUTE_ONLY}({ticker})",
            False,
            "skipped — minute-level API, not used for daily OHLCV pipeline",
            category="daily_price",
            ticker=ticker,
            api=PRICE_API_MINUTE_ONLY,
            skipped=True,
        )
    )
    return results


def test_akshare_daily_price_best(ticker: str) -> dict:
    """Summary: at least one daily price fallback succeeded."""
    fallbacks = test_akshare_daily_price_fallbacks(ticker)
    ok_apis = [r for r in fallbacks if r.get("ok")]
    best = ok_apis[0] if ok_apis else None
    return test_result(
        f"akshare.daily_price_best({ticker})",
        bool(ok_apis),
        (
            f"winner={best['api']} adjust={best.get('adjust')} ({best['detail']})"
            if best
            else "all daily price fallbacks failed"
        ),
        category="daily_price_summary",
        ticker=ticker,
        winners=[r["test"] for r in ok_apis],
    )


@with_retry(max_attempts=2, delay=2.0)
def test_akshare_industry_fallbacks(ticker: str) -> list[dict]:
    """Test each industry API separately; Unknown is acceptable fallback."""
    from src.data_source_akshare import INDUSTRY_UNKNOWN, get_industry_for_ticker, probe_industry_apis

    results: list[dict] = []
    for probe in probe_industry_apis(ticker):
        results.append(
            test_result(
                f"akshare.{probe['api']}({ticker})",
                probe["ok"],
                f"industry={probe.get('industry', INDUSTRY_UNKNOWN)}; {probe.get('error', '')}".strip("; "),
                [{"ticker": ticker, "industry": probe.get("industry")}],
                category="industry",
                ticker=ticker,
                api=probe["api"],
            )
        )

    industry, api_used = get_industry_for_ticker(ticker)
    results.append(
        test_result(
            f"akshare.industry_resolved({ticker})",
            True,
            f"industry={industry}, source={api_used}",
            [{"ticker": ticker, "industry": industry, "source": api_used}],
            category="industry_summary",
            ticker=ticker,
            unknown=(industry == INDUSTRY_UNKNOWN),
        )
    )
    return results
def test_akshare_benchmark() -> dict:
    """Test index history; primary index_zh_a_hist, fallback stock_zh_index_daily."""
    import akshare as ak

    errors: list[str] = []
    for attempt, fetch in enumerate(
        [
            lambda: ak.index_zh_a_hist(
                symbol=BENCHMARK_CODE,
                period="daily",
                start_date=START_DATE,
                end_date=END_DATE,
            ),
            lambda: ak.stock_zh_index_daily(symbol=f"sh{BENCHMARK_CODE}"),
        ],
        start=1,
    ):
        api_name = "index_zh_a_hist" if attempt == 1 else "stock_zh_index_daily"
        try:
            raw = fetch()
            if api_name == "stock_zh_index_daily":
                raw = raw.rename(columns={"date": "trade_date"})
                raw["trade_date"] = pd.to_datetime(raw["trade_date"])
                if START_DATE:
                    raw = raw[raw["trade_date"] >= pd.to_datetime(START_DATE)]
            else:
                raw = rename_columns(raw, BENCHMARK_COL_MAP_AK)
            df = raw.copy()
            if "trade_date" not in df.columns and "日期" in df.columns:
                df = rename_columns(df, BENCHMARK_COL_MAP_AK)
            if "close" not in df.columns and "收盘" in df.columns:
                df = rename_columns(df, BENCHMARK_COL_MAP_AK)
            df["benchmark_code"] = BENCHMARK_CODE
            ok = len(df) > 0 and "close" in df.columns
            return test_result(
                f"akshare.{api_name}({BENCHMARK_CODE})",
                ok,
                f"rows={len(df)}, cols={list(df.columns)}",
                df_preview(df[["trade_date", "benchmark_code", "close"]]),
            )
        except Exception as exc:
            errors.append(f"{api_name}: {exc}")
            time.sleep(2 * attempt)

    return test_result(
        f"akshare.benchmark({BENCHMARK_CODE})",
        False,
        "; ".join(errors),
    )


def test_akshare_fundamental_value(ticker: str) -> dict:
    """Test ak.stock_value_em for daily valuation history."""
    import akshare as ak

    raw = ak.stock_value_em(symbol=ticker)
    df = rename_columns(raw, VALUE_COL_MAP_AK)
    ok = len(df) > 0 and any(c in df.columns for c in ["pe_ttm", "pb", "total_mv"])
    cols = [c for c in ["trade_date", "pe_ttm", "pb", "total_mv", "circ_mv"] if c in df.columns]
    return test_result(
        f"akshare.stock_value_em({ticker})",
        ok,
        f"rows={len(df)}, cols={list(df.columns)}",
        df_preview(df[cols]) if cols else [],
    )


def test_akshare_financial_indicator(ticker: str) -> dict:
    """Test ak.stock_financial_analysis_indicator for ROE etc."""
    import akshare as ak

    start_year = str(int(START_DATE[:4]) - 1)
    raw = ak.stock_financial_analysis_indicator(symbol=ticker, start_year=start_year)
    df = rename_columns(raw, FINANCIAL_COL_MAP_AK)
    ok = len(df) > 0
    cols = [c for c in ["available_date", "roe", "debt_to_assets", "net_profit"] if c in df.columns]
    return test_result(
        f"akshare.stock_financial_analysis_indicator({ticker})",
        ok,
        f"rows={len(df)}, cols={list(df.columns)}",
        df_preview(df[cols]) if cols else [],
    )


@with_retry(max_attempts=2, delay=2.0)
def test_akshare_industry(ticker: str) -> dict:
    """Legacy wrapper — use industry_resolved summary."""
    items = test_akshare_industry_fallbacks(ticker)
    resolved = next((r for r in items if r.get("category") == "industry_summary"), items[-1])
    return resolved


def test_akshare_trade_calendar() -> dict:
    """Test ak.tool_trade_date_hist_sina for trading calendar."""
    import akshare as ak

    raw = ak.tool_trade_date_hist_sina()
    col = "trade_date" if "trade_date" in raw.columns else raw.columns[0]
    df = raw.rename(columns={col: "trade_date"})
    ok = len(df) > 200
    return test_result(
        "akshare.tool_trade_date_hist_sina",
        ok,
        f"rows={len(df)}",
        df_preview(df),
    )


# ---------------------------------------------------------------------------
# Tushare tests
# ---------------------------------------------------------------------------


def get_tushare_token() -> str | None:
    """Load TUSHARE_TOKEN from environment or .env file."""
    token = os.environ.get("TUSHARE_TOKEN")
    if token:
        return token
    env_path = PROJECT_ROOT / ".env"
    if env_path.exists():
        try:
            from dotenv import load_dotenv
            load_dotenv(env_path)
            return os.environ.get("TUSHARE_TOKEN")
        except ImportError:
            pass
    return None


def test_tushare_all(ticker: str) -> list[dict]:
    """Run Tushare interface tests if token is available."""
    token = get_tushare_token()
    if not token:
        return [
            test_result(
                "tushare",
                False,
                "TUSHARE_TOKEN not set — skipped (use AkShare fallback)",
            )
        ]

    try:
        import tushare as ts
    except ImportError:
        return [test_result("tushare", False, "tushare package not installed")]

    results: list[dict] = []
    pro = ts.pro_api(token)
    ts_code = f"{ticker}.SH" if ticker.startswith("6") else f"{ticker}.SZ"

    # stock_basic
    try:
        df = pro.stock_basic(
            ts_code=ts_code,
            fields="ts_code,symbol,name,industry,list_date,exchange",
        )
        ok = len(df) > 0
        results.append(test_result("tushare.stock_basic", ok, f"rows={len(df)}", df_preview(df)))
    except Exception as exc:
        results.append(test_result("tushare.stock_basic", False, str(exc)))

    # daily
    try:
        df = pro.daily(ts_code=ts_code, start_date=START_DATE, end_date=END_DATE)
        ok = len(df) > 0
        results.append(test_result("tushare.daily", ok, f"rows={len(df)}", df_preview(df)))
    except Exception as exc:
        results.append(test_result("tushare.daily", False, str(exc)))

    # pro_bar (qfq)
    try:
        df = ts.pro_bar(
            ts_code=ts_code,
            adj="qfq",
            start_date=START_DATE,
            end_date=END_DATE,
        )
        ok = df is not None and len(df) > 0
        results.append(test_result("tushare.pro_bar", ok, f"rows={len(df) if df is not None else 0}", df_preview(df)))
    except Exception as exc:
        results.append(test_result("tushare.pro_bar", False, str(exc)))

    # daily_basic
    try:
        df = pro.daily_basic(
            ts_code=ts_code,
            start_date=START_DATE,
            end_date=END_DATE,
            fields="ts_code,trade_date,pe_ttm,pb,total_mv,circ_mv",
        )
        ok = len(df) > 0
        results.append(test_result("tushare.daily_basic", ok, f"rows={len(df)}", df_preview(df)))
    except Exception as exc:
        results.append(test_result("tushare.daily_basic", False, str(exc)))

    # fina_indicator
    try:
        df = pro.fina_indicator(
            ts_code=ts_code,
            start_date=START_DATE,
            fields="ts_code,ann_date,end_date,roe,debt_to_assets",
        )
        ok = df is not None and len(df) > 0
        results.append(test_result("tushare.fina_indicator", ok, f"rows={len(df) if df is not None else 0}", df_preview(df)))
    except Exception as exc:
        results.append(test_result("tushare.fina_indicator", False, str(exc)))

    # index_daily (CSI 300)
    for idx_code in ["000300.SH", "399300.SZ"]:
        try:
            df = pro.index_daily(ts_code=idx_code, start_date=START_DATE, end_date=END_DATE)
            if df is not None and len(df) > 0:
                results.append(
                    test_result(
                        f"tushare.index_daily({idx_code})",
                        True,
                        f"rows={len(df)}",
                        df_preview(df),
                    )
                )
                break
        except Exception:
            continue
    else:
        results.append(test_result("tushare.index_daily", False, "000300.SH and 399300.SZ both failed"))

    # trade_cal
    try:
        df = pro.trade_cal(exchange="SSE", start_date=START_DATE, end_date=END_DATE, is_open="1")
        ok = len(df) > 0
        results.append(test_result("tushare.trade_cal", ok, f"rows={len(df)}", df_preview(df)))
    except Exception as exc:
        results.append(test_result("tushare.trade_cal", False, str(exc)))

    # suspend_d (optional)
    try:
        df = pro.suspend_d(ts_code=ts_code, start_date=START_DATE, end_date=END_DATE)
        results.append(
            test_result(
                "tushare.suspend_d",
                True,
                f"rows={len(df) if df is not None else 0} (optional)",
                df_preview(df) if df is not None and len(df) else [],
            )
        )
    except Exception as exc:
        results.append(test_result("tushare.suspend_d", False, f"optional: {exc}"))

    return results


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def run_checks(tickers: list[str]) -> dict:
    """Run all data source checks and return summary dict."""
    summary: dict[str, Any] = {
        "timestamp": datetime.now().isoformat(),
        "start_date": START_DATE,
        "end_date": END_DATE,
        "tickers": tickers,
        "benchmark": BENCHMARK_CODE,
        "results": [],
    }

    if not check_akshare_available():
        summary["results"].append(test_result("akshare", False, "akshare not installed"))
        return summary

    import akshare as ak  # noqa: F401

    summary["akshare_version"] = __import__("akshare").__version__

    ak_tests = [
        test_akshare_stock_list,
        test_akshare_benchmark,
        test_akshare_trade_calendar,
    ]
    for fn in ak_tests:
        try:
            summary["results"].append(fn())
        except Exception as exc:
            summary["results"].append(test_result(fn.__name__, False, f"{exc}\n{traceback.format_exc()}"))

    for ticker in tickers:
        if ticker == BENCHMARK_CODE:
            continue
        try:
            summary["results"].extend(test_akshare_daily_price_fallbacks(ticker))
            summary["results"].append(test_akshare_daily_price_best(ticker))
        except Exception as exc:
            summary["results"].append(
                test_result(
                    f"akshare.daily_price_fallbacks({ticker})",
                    False,
                    str(exc),
                    category="daily_price",
                    ticker=ticker,
                )
            )
        for fn in (test_akshare_fundamental_value, test_akshare_financial_indicator):
            try:
                summary["results"].append(fn(ticker))
            except Exception as exc:
                summary["results"].append(
                    test_result(fn.__name__ + f"({ticker})", False, str(exc))
                )
        try:
            summary["results"].extend(test_akshare_industry_fallbacks(ticker))
        except Exception as exc:
            summary["results"].append(
                test_result(
                    f"akshare.industry_fallbacks({ticker})",
                    False,
                    str(exc),
                    category="industry",
                    ticker=ticker,
                )
            )

    # Tushare (first equity ticker only for speed)
    equity_tickers = [t for t in tickers if t != BENCHMARK_CODE]
    if equity_tickers:
        summary["results"].extend(test_tushare_all(equity_tickers[0]))

    passed = sum(1 for r in summary["results"] if r["ok"])
    total = len(summary["results"])
    summary["passed"] = passed
    summary["total"] = total

    equity = [t for t in tickers if t != BENCHMARK_CODE]
    price_ok = all(
        any(r.get("ok") for r in summary["results"] if r.get("category") == "daily_price" and r.get("ticker") == t)
        for t in equity
    )
    summary["phase1_daily_price_ok"] = price_ok
    summary["phase1_pass"] = price_ok and any(
        r["ok"] for r in summary["results"] if "stock_info_a_code_name" in r["test"]
    ) and any(r["ok"] for r in summary["results"] if "tool_trade_date_hist_sina" in r["test"])
    summary["all_ok"] = passed == total
    return summary


def print_summary(summary: dict) -> None:
    """Print human-readable summary to stdout."""
    print("\n" + "=" * 60)
    print("Data Source Check Summary")
    print("=" * 60)
    print(f"Period: {summary['start_date']} ~ {summary['end_date']}")
    print(f"Tickers: {summary['tickers']}")
    if "akshare_version" in summary:
        print(f"AkShare version: {summary['akshare_version']}")
    print("-" * 60)
    for r in summary["results"]:
        status = "PASS" if r["ok"] else "FAIL"
        print(f"  [{status}] {r['test']}: {r['detail']}")
    print("-" * 60)
    print(f"Passed: {summary['passed']}/{summary['total']}")
    if "phase1_daily_price_ok" in summary:
        print(f"Phase 1 daily price (>=1 fallback per ticker): {'PASS' if summary['phase1_daily_price_ok'] else 'FAIL'}")
        print(f"Phase 1 overall: {'PASS' if summary.get('phase1_pass') else 'FAIL'}")
    print("=" * 60 + "\n")


def main() -> int:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description="Check AkShare / Tushare data sources")
    parser.add_argument(
        "--tickers",
        nargs="+",
        default=DEFAULT_TICKERS,
        help="Equity tickers to test (default: 000001 600519)",
    )
    args = parser.parse_args()
    tickers = list(dict.fromkeys(args.tickers))

    log_dir = PROJECT_ROOT / "results" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    out_path = log_dir / f"data_source_check_{datetime.now():%Y%m%d_%H%M%S}.json"

    logger.info("Starting data source checks for tickers: %s", tickers)
    summary = run_checks(tickers)
    print_summary(summary)

    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2, default=str)
    logger.info("Results saved to %s", out_path)

    return 0 if summary.get("phase1_pass") else 1


if __name__ == "__main__":
    sys.exit(main())
