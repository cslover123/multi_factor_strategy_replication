#!/usr/bin/env python
"""
Run single-factor tests: IC, quantile returns, correlation analysis.

Usage:
    python scripts/run_factor_test.py --config config.yaml
    python scripts/run_factor_test.py --config config.yaml --refresh-data
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from src.config import load_config, resolve_path  # noqa: E402
from src.factor_engine import FactorEngine, FACTOR_COLS  # noqa: E402
from src.factor_preprocess import preprocess_factors  # noqa: E402
from src.factor_test import run_factor_tests  # noqa: E402
from src.data_loader import DataLoader  # noqa: E402
from src.plotter import generate_factor_test_figures  # noqa: E402
from src.utils import load_dataframe, save_dataframe, setup_logging  # noqa: E402


def parse_args() -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(description="Run single-factor IC and quantile tests")
    parser.add_argument("--config", default="config.yaml", help="Path to config.yaml")
    parser.add_argument(
        "--max-tickers",
        type=int,
        default=None,
        help="Limit tickers when re-downloading data",
    )
    parser.add_argument(
        "--refresh-data",
        action="store_true",
        help="Re-download price/fundamental data (overrides force_download=false)",
    )
    return parser.parse_args()


def main() -> int:
    """Build factors, run tests, save tables and figures."""
    args = parse_args()
    config = load_config(args.config)
    setup_logging(resolve_path(config, "processed_data_dir").parent.parent / "results" / "logs")

    figures_dir = Path(config["output"]["figures_dir"])
    tables_dir = Path(config["output"]["tables_dir"])
    if not figures_dir.is_absolute():
        figures_dir = PROJECT_ROOT / figures_dir
    if not tables_dir.is_absolute():
        tables_dir = PROJECT_ROOT / tables_dir
    figures_dir.mkdir(parents=True, exist_ok=True)
    tables_dir.mkdir(parents=True, exist_ok=True)

    proc_dir = resolve_path(config, "processed_data_dir")
    factor_cols = config.get("factors", {}).get("use_factors", FACTOR_COLS)
    force_download = bool(config.get("data", {}).get("force_download", False)) or args.refresh_data

    print("=" * 60)
    print("Single-Factor Test Pipeline")
    print(f"  Data source: {'network download' if force_download else 'processed cache'}")
    print("=" * 60)

    loader = DataLoader(config=config)
    try:
        if force_download:
            print("\n[1/4] Downloading market data...")
            planned, _ = loader.resolve_planned_tickers(cli_max_tickers=args.max_tickers)
            price = loader.load_price_data(tickers=planned, refresh=True)
            fundamental = loader.load_fundamental_data(
                tickers=price["ticker"].unique().tolist() if not price.empty else planned,
                refresh=True,
            )
            industry = loader.load_industry_data(refresh=True)
        else:
            print("\n[1/4] Loading processed market data...")
            data = loader.load_processed_market_data()
            price = data["price"]
            fundamental = data["fundamental"]
            industry = data["industry"]
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}")
        return 1

    print(f"  price: {len(price)} rows, {price['ticker'].nunique()} tickers")

    # Build factors
    print("\n[2/4] Building and preprocessing factors...")
    engine = FactorEngine(config=config)
    factor_df = engine.build(price, fundamental, industry)
    processed_factor_df = preprocess_factors(factor_df, factor_cols=factor_cols, config=config)

    if "forward_return_1m" in factor_df.columns:
        valid_fwd = factor_df["forward_return_1m"].notna().sum()
        print(f"  forward_return_1m: {valid_fwd} non-null rows in factor_df")
    else:
        print("  WARNING: forward_return_1m missing from factor_df")

    print(
        f"  factor_df: {len(factor_df)} rows, "
        f"{factor_df['trade_date'].nunique()} rebalance dates, "
        f"{factor_df['ticker'].nunique()} tickers"
    )

    save_dataframe(factor_df, proc_dir / "factor_df")
    save_dataframe(processed_factor_df, proc_dir / "processed_factor_df")

    # Factor tests
    print("\n[3/4] Running factor tests...")
    results = run_factor_tests(
        factor_df,
        processed_factor_df,
        factor_cols=factor_cols,
    )

    if results["ic_summary"].empty:
        print("  WARNING: IC summary empty — check forward_return_1m and rebalance dates.")
    else:
        print(results["ic_summary"][["factor", "ic_mean", "rank_ic_mean", "rank_ic_ir"]].to_string(index=False))

    if results["quantile_summary"].empty:
        print("  WARNING: Quantile tests empty — insufficient rebalance periods or forward returns.")
    else:
        print(f"  Quantile summary: {len(results['quantile_summary'])} rows")

    # Save tables
    print("\n[4/4] Saving tables and figures...")
    save_dataframe(results["ic_series"], tables_dir / "ic_series")
    save_dataframe(results["ic_summary"], tables_dir / "ic_summary")
    save_dataframe(results["corr_matrix"].reset_index(), tables_dir / "factor_correlation")
    save_dataframe(results["quantile_summary"], tables_dir / "quantile_summary")
    save_dataframe(results["quantile_cumulative"], tables_dir / "quantile_cumulative")

    # Multi-factor score (for later backtest; excludes forward_return_1m)
    score_df, weights_df = engine.score(processed_factor_df, results.get("ic_series"))
    save_dataframe(score_df, tables_dir / "multi_factor_score")
    if weights_df is not None:
        save_dataframe(weights_df, tables_dir / "factor_weights")

    if config["output"].get("save_figures", True):
        fig_paths = generate_factor_test_figures(results, figures_dir)
        for name, p in fig_paths.items():
            if p:
                print(f"  figure: {p.name}")

    print("\n" + "=" * 60)
    print("Factor test complete")
    print(f"  Tables: {tables_dir}")
    print(f"  Figures: {figures_dir}")
    print("=" * 60)
    return 0


if __name__ == "__main__":
    sys.exit(main())
