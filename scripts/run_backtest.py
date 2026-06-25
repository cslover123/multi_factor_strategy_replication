#!/usr/bin/env python
"""
Run multi-factor strategy backtest.

Usage:
    python scripts/run_backtest.py --config config.yaml
    python scripts/run_backtest.py --config config.yaml --refresh-data
    python scripts/run_backtest.py --holding-number 20
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from src.backtester import run_backtest  # noqa: E402
from src.config import load_config, resolve_path  # noqa: E402
from src.data_loader import DataLoader  # noqa: E402
from src.factor_engine import FactorEngine, FACTOR_COLS  # noqa: E402
from src.factor_preprocess import preprocess_factors  # noqa: E402
from src.metrics import save_performance_outputs  # noqa: E402
from src.plotter import (  # noqa: E402
    plot_drawdown_curve,
    plot_excess_nav,
    plot_strategy_vs_benchmark_nav,
    plot_turnover,
    plot_yearly_returns,
)
from src.portfolio import build_holdings  # noqa: E402
from src.utils import load_dataframe, save_dataframe, setup_logging  # noqa: E402


def parse_args() -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(description="Run multi-factor backtest")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument(
        "--refresh-data",
        action="store_true",
        help="Re-download data (overrides data.force_download=false)",
    )
    parser.add_argument("--max-tickers", type=int, default=None)
    parser.add_argument("--holding-number", type=int, default=None, help="Override config holding_number")
    return parser.parse_args()


def main() -> int:
    """End-to-end backtest pipeline."""
    args = parse_args()
    config = load_config(args.config)
    setup_logging(PROJECT_ROOT / "results" / "logs")

    bt_cfg = config["backtest"]
    holding_n = args.holding_number or bt_cfg.get("holding_number", 50)
    weight_method = bt_cfg.get("weighting_method", "equal_weight")
    force_download = bool(config.get("data", {}).get("force_download", False)) or args.refresh_data

    proc_dir = resolve_path(config, "processed_data_dir")
    tables_dir = PROJECT_ROOT / config["output"]["tables_dir"]
    figures_dir = PROJECT_ROOT / config["output"]["figures_dir"]
    holdings_dir = PROJECT_ROOT / "results" / "holdings"
    trades_dir = PROJECT_ROOT / "results" / "trades"
    for d in (tables_dir, figures_dir, holdings_dir, trades_dir):
        d.mkdir(parents=True, exist_ok=True)

    print("=" * 60)
    print("Multi-Factor Backtest")
    print(f"  Top N: {holding_n}  |  Weighting: {weight_method}")
    print(f"  Data source: {'network download' if force_download else 'processed cache'}")
    print("=" * 60)

    loader = DataLoader(config=config)
    try:
        if force_download:
            print("\n[1/5] Downloading data...")
            planned, _ = loader.resolve_planned_tickers(cli_max_tickers=args.max_tickers)
            price = loader.load_price_data(tickers=planned, refresh=True)
            fundamental = loader.load_fundamental_data(
                tickers=price["ticker"].unique().tolist() if not price.empty else planned,
                refresh=True,
            )
            industry = loader.load_industry_data(refresh=True)
            benchmark = loader.load_benchmark_data(refresh=True)
        else:
            print("\n[1/5] Loading processed data...")
            data = loader.load_processed_market_data()
            price = data["price"]
            fundamental = data["fundamental"]
            industry = data["industry"]
            benchmark = data["benchmark"]
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}")
        return 1

    universe_size = price["ticker"].nunique()
    print(f"  {universe_size} tickers, {len(benchmark)} benchmark rows")
    if holding_n >= universe_size:
        print(
            f"  WARNING: Top N ({holding_n}) >= universe size ({universe_size}), "
            "factor selection effect is weak."
        )

    # Scores: prefer cached multi_factor_score
    print("\n[2/5] Loading / building factor scores...")
    score_df = load_dataframe(tables_dir / "multi_factor_score")
    if score_df is None or score_df.empty:
        engine = FactorEngine(config=config)
        factor_df = engine.build(price, fundamental, industry)
        processed = preprocess_factors(factor_df, config=config)
        score_df, _ = engine.score(processed)
        save_dataframe(score_df, tables_dir / "multi_factor_score")

    # Holdings
    print("\n[3/5] Building portfolio holdings...")
    holdings = build_holdings(
        score_df,
        price,
        n=min(holding_n, score_df.groupby("trade_date").size().max() if not score_df.empty else holding_n),
        weighting_method=weight_method,
    )
    save_dataframe(holdings, holdings_dir / "holdings")

    if holdings.empty:
        print("WARNING: No holdings generated — insufficient rebalance dates or scores.")
        return 1

    print(f"  Holdings per rebalance: up to {holding_n} (actual max {holdings.groupby('execution_date').size().max()})")

    # Backtest
    print("\n[4/5] Running backtest...")
    daily_df, trade_log, turnover_df = run_backtest(price, holdings, benchmark, config)
    save_dataframe(daily_df, tables_dir / "daily_returns")
    save_dataframe(trade_log, trades_dir / "trade_log")
    save_dataframe(turnover_df, tables_dir / "turnover")

    # Metrics
    print("\n[5/5] Computing performance metrics...")
    perf = save_performance_outputs(daily_df, turnover_df, tables_dir)
    summary = perf["summary"]
    print(summary.T.to_string())

    if config["output"].get("save_figures", True):
        plot_strategy_vs_benchmark_nav(daily_df, figures_dir / "strategy_vs_benchmark_nav.png")
        plot_drawdown_curve(daily_df, figures_dir / "drawdown_curve.png")
        plot_excess_nav(daily_df, figures_dir / "excess_nav.png")
        plot_yearly_returns(perf["yearly"].reset_index(), figures_dir / "yearly_returns.png")
        plot_turnover(turnover_df, figures_dir / "turnover.png")
        print(f"  Figures saved to {figures_dir}")

    print("\n" + "=" * 60)
    print("Backtest complete")
    print(f"  Holdings: {holdings_dir / 'holdings.parquet'}")
    print(f"  Performance: {tables_dir / 'performance_summary.parquet'}")
    print("=" * 60)
    return 0


if __name__ == "__main__":
    sys.exit(main())
