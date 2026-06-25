#!/usr/bin/env python
"""
Run robustness analysis and generate report-ready tables.

Usage:
    python scripts/run_robustness.py --config config.yaml
    python scripts/run_robustness.py --config config.yaml --refresh-data
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from src.config import load_config, resolve_path  # noqa: E402
from src.data_loader import DataLoader  # noqa: E402
from src.robustness import (  # noqa: E402
    run_all_robustness_tests,
    save_robustness_figures,
    save_robustness_tables,
)
from src.utils import load_dataframe, setup_logging  # noqa: E402


def load_market_data(config: dict, force_download: bool, max_tickers: int | None):
    """Load processed cache by default; download only when forced."""
    proc_dir = resolve_path(config, "processed_data_dir")
    tables_dir = PROJECT_ROOT / config["output"]["tables_dir"]

    if not force_download:
        loader = DataLoader(config=config)
        data = loader.load_processed_market_data()
        score_df = load_dataframe(tables_dir / "multi_factor_score")
        daily_df = load_dataframe(tables_dir / "daily_returns")
        turnover_df = load_dataframe(tables_dir / "turnover")
        return (
            data["price"],
            data["fundamental"],
            data["industry"],
            data["benchmark"],
            score_df,
            daily_df,
            turnover_df,
        )

    loader = DataLoader(config=config)
    planned, _ = loader.resolve_planned_tickers(cli_max_tickers=max_tickers)
    price = loader.load_price_data(tickers=planned, refresh=True)
    fundamental = loader.load_fundamental_data(
        tickers=price["ticker"].unique().tolist() if not price.empty else planned,
        refresh=True,
    )
    industry = loader.load_industry_data(refresh=True)
    benchmark = loader.load_benchmark_data(refresh=True)
    score_df = load_dataframe(tables_dir / "multi_factor_score")
    daily_df = load_dataframe(tables_dir / "daily_returns")
    turnover_df = load_dataframe(tables_dir / "turnover")
    return price, fundamental, industry, benchmark, score_df, daily_df, turnover_df


def parse_args() -> argparse.Namespace:
    """CLI arguments."""
    parser = argparse.ArgumentParser(description="Robustness analysis")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument(
        "--refresh-data",
        action="store_true",
        help="Re-download market data (overrides data.force_download=false)",
    )
    parser.add_argument("--max-tickers", type=int, default=None)
    return parser.parse_args()


def run_robustness(
    config_path: str = "config.yaml",
    refresh_data: bool = False,
    max_tickers: int | None = None,
) -> int:
    """Run robustness suite programmatically."""
    config = load_config(config_path)
    setup_logging(PROJECT_ROOT / "results" / "logs")
    tables_dir = PROJECT_ROOT / config["output"]["tables_dir"]
    figures_dir = PROJECT_ROOT / config["output"]["figures_dir"]
    tables_dir.mkdir(parents=True, exist_ok=True)
    figures_dir.mkdir(parents=True, exist_ok=True)

    force_download = bool(config.get("data", {}).get("force_download", False)) or refresh_data
    sample_mode = bool(config.get("data", {}).get("sample_mode", False))
    bt_cfg = config.get("backtest", {})

    print("=" * 60)
    print("Robustness Analysis")
    print(f"  Data source: {'network download' if force_download else 'processed cache'}")
    print(f"  Holding N candidates: {bt_cfg.get('holding_number_candidates', [5, 10, 20])}")
    print(f"  Cost sensitivity: {bt_cfg.get('cost_sensitivity', [0.0005, 0.001, 0.002])}")
    print(f"  Rebalance frequencies: monthly, bi-monthly, quarterly")
    if sample_mode:
        print("  NOTE: sample_mode=true — results are for pipeline demo only, not full-market inference.")
    print("=" * 60)

    try:
        price, fundamental, industry, benchmark, score_df, daily_df, turnover_df = load_market_data(
            config, force_download, max_tickers
        )
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}")
        return 1

    n_tickers = price["ticker"].nunique()
    print(f"\nData: {n_tickers} tickers")

    results = run_all_robustness_tests(
        price,
        fundamental,
        industry,
        benchmark,
        config,
        score_df=score_df,
        base_daily_df=daily_df,
        base_turnover_df=turnover_df,
    )
    save_robustness_tables(results, tables_dir)

    if config.get("output", {}).get("save_figures", True):
        fig_paths = save_robustness_figures(results, figures_dir)
        for name, path in fig_paths.items():
            if path:
                print(f"  figure: {path.name}")

    def _print_table(title: str, df) -> None:
        print(f"\n--- {title} ---")
        if df is None or df.empty:
            print("  (empty)")
            return
        cols = [
            c
            for c in [
                "holding_number",
                "transaction_cost",
                "rebalance_frequency",
                "regime",
                "cumulative_return",
                "annualized_return",
                "sharpe_ratio",
                "max_drawdown",
                "information_ratio",
                "average_turnover",
                "annualized_turnover",
            ]
            if c in df.columns
        ]
        print(df[cols].to_string(index=False))

    _print_table("Holding Number", results["robustness_holding_number"])
    _print_table("Rebalance Frequency", results["robustness_rebalance_frequency"])
    _print_table("Transaction Cost", results["robustness_transaction_cost"])
    _print_table("Market Regime", results["market_regime_performance"])

    print("\n" + "=" * 60)
    print(f"Tables saved to {tables_dir}")
    print(f"Figures saved to {figures_dir}")
    print("=" * 60)
    return 0


def main() -> int:
    """CLI entry point."""
    args = parse_args()
    return run_robustness(
        config_path=args.config,
        refresh_data=args.refresh_data,
        max_tickers=args.max_tickers,
    )


if __name__ == "__main__":
    sys.exit(main())
