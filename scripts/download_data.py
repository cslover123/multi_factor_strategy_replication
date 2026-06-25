#!/usr/bin/env python
"""
Download and process A-share market data.

Usage:
    python scripts/download_data.py --config config.yaml
    python scripts/download_data.py --config config.yaml --max-tickers 10 --refresh
    python scripts/download_data.py --tickers 000001 600519 --skip-industry
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from src.config import PROJECT_ROOT as SRC_ROOT  # noqa: E402
from src.data_cleaner import DataCleaner  # noqa: E402
from src.data_loader import DataLoader  # noqa: E402
from src.utils import setup_logging  # noqa: E402


def parse_args() -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(description="Download and clean A-share data")
    parser.add_argument("--config", default="config.yaml", help="Path to config.yaml")
    parser.add_argument(
        "--max-tickers",
        type=int,
        default=None,
        help="Override config data.max_tickers",
    )
    parser.add_argument(
        "--tickers",
        nargs="+",
        default=None,
        help="Explicit ticker list; overrides universe/sample_tickers",
    )
    parser.add_argument("--refresh", action="store_true", help="Ignore cache and re-download")
    parser.add_argument(
        "--skip-industry",
        action="store_true",
        help="Skip industry board download (slow)",
    )
    parser.add_argument(
        "--skip-fundamental",
        action="store_true",
        help="Skip fundamental download (slow for full universe)",
    )
    return parser.parse_args()


def main() -> int:
    """Download, clean, and save processed datasets."""
    args = parse_args()
    log_dir = SRC_ROOT / "results" / "logs"
    setup_logging(log_dir)

    loader = DataLoader(config_path=args.config)
    cleaner = DataCleaner(config_path=args.config)

    planned_tickers, plan_meta = loader.resolve_planned_tickers(
        explicit_tickers=args.tickers,
        cli_max_tickers=args.max_tickers,
    )
    sample_mode = plan_meta.get("sample_mode", False)
    max_tickers = plan_meta.get("max_tickers")

    print("=" * 60)
    print("A-Share Data Download")
    print(f"  Period: {loader.start_date} ~ {loader.end_date}")
    print(f"  Sources: {loader.source_priority}")
    mode_label = "SAMPLE (flow test)" if sample_mode else "FORMAL (universe)"
    print(f"  Mode: {mode_label}")
    print(f"  Planned tickers: {len(planned_tickers)} (max_tickers={max_tickers})")
    if args.tickers:
        print(f"  CLI tickers override: {args.tickers}")
    elif sample_mode:
        print(f"  sample_tickers in config: {len(loader.data_cfg.get('sample_tickers') or [])}")
    print("=" * 60)

    # 1. Stock list
    print("\n[1/5] Loading stock list...")
    stock_list = loader.load_stock_list(refresh=args.refresh)
    print(f"  -> {len(stock_list)} stocks")

    # 2. Benchmark
    print("\n[2/5] Loading benchmark...")
    benchmark_df = loader.load_benchmark_data(refresh=args.refresh)
    print(f"  -> {len(benchmark_df)} rows")

    # 3. Price
    print("\n[3/5] Loading price data...")
    if sample_mode:
        print(f"  -> SAMPLE MODE: downloading {len(planned_tickers)} tickers")
    price_df = loader.load_price_data(
        tickers=planned_tickers,
        refresh=args.refresh,
    )
    price_stats = loader.last_download_stats.get("price", {})
    successful_price = price_stats.get("successful_price_tickers", [])
    failed_price = price_stats.get("failed_price_tickers", [])
    print(
        f"  -> {len(price_df)} rows, "
        f"{price_df['ticker'].nunique() if not price_df.empty else 0} tickers "
        f"(successful={len(successful_price)}, failed={len(failed_price)})"
    )

    # 4. Fundamental
    fundamental_df = None
    price_tickers = (
        price_df["ticker"].unique().tolist() if not price_df.empty else planned_tickers
    )
    if not args.skip_fundamental:
        print("\n[4/5] Loading fundamental data...")
        fundamental_df = loader.load_fundamental_data(
            tickers=price_tickers,
            refresh=args.refresh,
        )
        print(
            f"  -> {len(fundamental_df)} rows, "
            f"{fundamental_df['ticker'].nunique() if not fundamental_df.empty else 0} tickers"
        )
    else:
        print("\n[4/5] Skipping fundamental data")
        import pandas as pd
        from src.utils import FUNDAMENTAL_COLUMNS

        fundamental_df = pd.DataFrame(columns=FUNDAMENTAL_COLUMNS)

    # 5. Industry
    industry_df = None
    if not args.skip_industry:
        print("\n[5/5] Loading industry data...")
        industry_df = loader.load_industry_data(refresh=args.refresh)
        print(f"  -> {len(industry_df)} tickers mapped")
    else:
        print("\n[5/5] Skipping industry data")
        import pandas as pd
        from src.utils import INDUSTRY_COLUMNS

        industry_df = pd.DataFrame(columns=INDUSTRY_COLUMNS)

    # Clean & save
    print("\nCleaning and saving processed data...")
    processed = cleaner.process_all(
        price_df=price_df,
        fundamental_df=fundamental_df,
        industry_df=industry_df,
        benchmark_df=benchmark_df,
        stock_list=stock_list,
        save=True,
    )

    industry_meta = loader.get_industry_runtime_meta()
    industry_unknown_ratio = loader.industry_unknown_ratio(industry_df, tickers=price_tickers)
    neutralize_industry = industry_meta.get("neutralize_industry")
    if neutralize_industry is None:
        neutralize_industry = not (industry_unknown_ratio >= 0.5)
    industry_neutralization_disabled = not bool(neutralize_industry)

    summary = {
        "sample_mode": sample_mode,
        "max_tickers": max_tickers,
        "planned_tickers": len(planned_tickers),
        "planned_ticker_list": planned_tickers,
        "successful_price_tickers": len(successful_price),
        "failed_price_tickers": len(failed_price),
        "successful_price_ticker_list": successful_price,
        "failed_price_ticker_list": failed_price,
        "processed_price_df_rows": len(processed["processed_price_df"]),
        "processed_fundamental_df_rows": len(processed["processed_fundamental_df"]),
        "industry_unknown_ratio": round(industry_unknown_ratio, 4),
        "industry_neutralization_disabled": industry_neutralization_disabled,
    }
    summary_path = loader.processed_dir / "download_summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n" + "=" * 60)
    print("Download complete — summary")
    print(f"  sample_mode: {sample_mode}")
    print(f"  planned_tickers: {len(planned_tickers)}")
    print(f"  successful_price_tickers: {len(successful_price)}")
    print(f"  failed_price_tickers: {len(failed_price)}")
    if failed_price:
        print(f"    failed list (first 10): {failed_price[:10]}")
    print(f"  processed_price_df rows: {len(processed['processed_price_df'])}")
    print(f"  processed_fundamental_df rows: {len(processed['processed_fundamental_df'])}")
    print(f"  industry_unknown_ratio: {industry_unknown_ratio:.1%}")
    print(f"  industry_neutralization_disabled: {industry_neutralization_disabled}")
    print(f"  Output dir: {loader.processed_dir}")
    print(f"  Summary saved: {summary_path}")
    print("=" * 60)

    if not sample_mode and len(successful_price) < 10:
        print(
            "\nWARNING: Formal mode downloaded fewer than 10 tickers. "
            "Check universe source or increase data.max_tickers.",
            file=sys.stderr,
        )
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
