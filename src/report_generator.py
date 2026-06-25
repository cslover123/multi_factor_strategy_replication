"""
Assemble strategy research report from pipeline outputs.

Reads tables and figures under ``results/`` and writes ``reports/strategy_report.md``.
Optionally exports PDF via pandoc, weasyprint, or xhtml2pdf when available.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd

from src.config import PROJECT_ROOT, load_config, resolve_path
from src.utils import load_dataframe

logger = logging.getLogger(__name__)

PERFORMANCE_LABELS: dict[str, str] = {
    "cumulative_return": "累计收益",
    "annualized_return": "年化收益",
    "annualized_volatility": "年化波动率",
    "sharpe_ratio": "Sharpe 比率",
    "max_drawdown": "最大回撤",
    "calmar_ratio": "Calmar 比率",
    "win_rate": "日胜率",
    "monthly_win_rate": "月胜率",
    "benchmark_cumulative_return": "基准累计收益",
    "benchmark_annualized_return": "基准年化收益",
    "excess_annualized_return": "超额年化收益",
    "tracking_error": "跟踪误差",
    "information_ratio": "信息比率",
    "average_turnover": "平均换手率（单次调仓）",
    "annualized_turnover": "年化换手率",
    "average_turnover_definition": "换手率口径说明",
    "n_trading_days": "回测交易日数",
    "n_rebalances": "调仓次数",
    "risk_free_rate_assumption": "无风险利率假设",
}

IC_DISPLAY_COLS = [
    ("factor", "因子"),
    ("ic_mean", "IC 均值"),
    ("ic_std", "IC 标准差"),
    ("ic_ir", "IC IR"),
    ("rank_ic_mean", "Rank IC 均值"),
    ("rank_ic_std", "Rank IC 标准差"),
    ("rank_ic_ir", "Rank IC IR"),
    ("ic_positive_ratio", "IC>0 占比"),
    ("n_periods", "有效期数"),
]

FACTOR_DEFINITIONS: list[tuple[str, str, str]] = [
    ("EP", "1 / PE(TTM)", "越高越好（价值）"),
    ("BP", "1 / PB", "越高越好（价值）"),
    ("ROE", "净资产收益率", "越高越好（质量）"),
    ("LOW_DEBT", "-资产负债率", "越高越好（低杠杆）"),
    ("MOM_60_5", "adj_close(t-5)/adj_close(t-60)-1", "越高越好（动量）"),
    ("LOW_VOL_20", "-20 日收益波动率", "越高越好（低波动）"),
    ("SIZE", "-log(总市值)", "越高越好（偏小盘）"),
]

PCT_COLUMNS = {
    "cumulative_return",
    "annualized_return",
    "annualized_volatility",
    "max_drawdown",
    "benchmark_cumulative_return",
    "benchmark_annualized_return",
    "excess_annualized_return",
    "tracking_error",
    "win_rate",
    "monthly_win_rate",
    "ic_mean",
    "ic_std",
    "rank_ic_mean",
    "rank_ic_std",
    "ic_positive_ratio",
    "strategy_return",
    "benchmark_return",
    "excess_return",
    "turnover",
    "average_turnover",
    "annualized_turnover",
    "avg_benchmark_year_return",
    "Q1",
    "Q2",
    "Q3",
    "Q4",
    "Q5",
    "Q5-Q1",
}

RATIO_COLUMNS = {
    "sharpe_ratio",
    "calmar_ratio",
    "information_ratio",
    "ic_ir",
    "rank_ic_ir",
    "sharpe",
}


def _resolve_output_dir(config: dict[str, Any], key: str, root: Path) -> Path:
    rel = config.get("output", {}).get(key, f"results/{key.replace('_dir', '')}")
    path = Path(rel)
    return path if path.is_absolute() else root / path


def _format_value(name: str, value: Any) -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return "—"
    if name in RATIO_COLUMNS:
        try:
            return f"{float(value):.4f}"
        except (TypeError, ValueError):
            return str(value)
    if name in PCT_COLUMNS or name.endswith("_return"):
        try:
            return f"{float(value):.2%}"
        except (TypeError, ValueError):
            return str(value)
    if name in {"n_trading_days", "n_periods", "year", "holding_number", "n_rebalances"}:
        try:
            return str(int(value))
        except (TypeError, ValueError):
            return str(value)
    if isinstance(value, float):
        return f"{value:.4f}"
    return str(value)


def df_to_markdown_table(
    df: pd.DataFrame,
    *,
    columns: list[tuple[str, str]] | None = None,
    max_rows: int = 30,
    empty_message: str = "_（暂无数据，请先运行对应 pipeline 脚本）_",
) -> str:
    """Convert DataFrame to a GitHub-flavored markdown table."""
    if df is None or df.empty:
        return empty_message

    work = df.head(max_rows).copy()
    numeric = work.select_dtypes(include="number")
    if not numeric.empty and numeric.isna().all().all():
        return empty_message
    if columns:
        cols = [c for c, _ in columns if c in work.columns]
        headers = [h for c, h in columns if c in work.columns]
        work = work[cols]
    else:
        headers = [str(c) for c in work.columns]

    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join(["---"] * len(headers)) + " |",
    ]
    for _, row in work.iterrows():
        cells = []
        for i, col in enumerate(work.columns):
            col_name = columns[i][0] if columns and i < len(columns) else col
            cells.append(_format_value(str(col_name), row[col]))
        lines.append("| " + " | ".join(cells) + " |")
    if len(df) > max_rows:
        lines.append(f"\n_（仅展示前 {max_rows} 行，共 {len(df)} 行）_")
    return "\n".join(lines)


def _figure_block(
    figures_dir: Path,
    reports_dir: Path,
    filename: str,
    caption: str,
    *,
    figure_id: str | None = None,
    page_break: bool = False,
) -> str:
    path = figures_dir / filename
    label = f"**{figure_id} {caption}**" if figure_id else f"*{caption}*"
    if not path.exists():
        return f"_图：{caption}（文件 `{filename}` 尚未生成）_\n"
    rel = Path("..") / path.relative_to(reports_dir.parent)
    rel_posix = rel.as_posix()
    css_class = "figure-page" if page_break else "figure-block"
    return f'<div class="{css_class}">\n\n![{caption}]({rel_posix})\n\n{label}\n\n</div>\n'


def collect_data_coverage(config: dict[str, Any], root: Path) -> dict[str, Any]:
    """Summarize processed data scope for limitation notes."""
    proc_dir = resolve_path(config, "processed_data_dir")
    price = load_dataframe(proc_dir / "processed_price_df")
    benchmark = load_dataframe(proc_dir / "processed_benchmark_df")
    factor = load_dataframe(proc_dir / "factor_df")
    ic_series = load_dataframe(_resolve_output_dir(config, "tables_dir", root) / "ic_series")

    coverage: dict[str, Any] = {
        "has_price": price is not None and not price.empty,
        "n_tickers": int(price["ticker"].nunique()) if price is not None and not price.empty else 0,
        "price_rows": len(price) if price is not None and not price.empty else 0,
        "start_date": None,
        "end_date": None,
        "n_rebalance_dates": 0,
        "n_ic_periods": 0,
        "has_benchmark": benchmark is not None and not benchmark.empty,
    }
    if coverage["has_price"]:
        dates = pd.to_datetime(price["trade_date"])
        coverage["start_date"] = dates.min().strftime("%Y-%m-%d")
        coverage["end_date"] = dates.max().strftime("%Y-%m-%d")
    if factor is not None and not factor.empty and "trade_date" in factor.columns:
        coverage["n_rebalance_dates"] = int(factor["trade_date"].nunique())
    elif ic_series is not None and not ic_series.empty and "trade_date" in ic_series.columns:
        coverage["n_rebalance_dates"] = int(ic_series["trade_date"].nunique())
    if ic_series is not None and not ic_series.empty:
        coverage["n_ic_periods"] = int(ic_series["trade_date"].nunique())
    return coverage


def _limitation_notes(coverage: dict[str, Any], tables: dict[str, pd.DataFrame | None]) -> list[str]:
    notes = [
        "公开数据源（AkShare / Tushare）存在接口变更、限流与字段缺失风险，批量下载需分批缓存。",
        "当前 sample 股票池来自公开 A 股股票列表，并非历史时点成分股池，可能存在幸存者偏差和样本选择偏差。",
        "财务指标在缺少公告日字段时采用报告期 + 配置滞后天数（默认 90 天）的保守处理，仍可能存在披露滞后。",
        "回测未完全模拟涨跌停、停牌冲击成本与真实成交约束。",
        "SIZE 等小市值暴露可能带来流动性与策略容量限制。",
        "多因子等权合成未做严格样本外验证，可能存在过拟合风险。",
        "回测表现不代表未来收益，仅供研究与求职作品集展示。",
    ]
    if coverage["n_tickers"] > 0 and coverage["n_tickers"] <= 50:
        notes.insert(
            0,
            f"当前为 **sample_mode 小样本**（约 {coverage['n_tickers']} 只股票，"
            f"{coverage.get('start_date', '?')} ~ {coverage.get('end_date', '?')}），"
            "IC、分组、回测与稳健性结果 **仅用于流程验证与框架展示**，不可外推为全市场结论；"
            "正式研究需 `sample_mode=false` 并扩大股票池（如 300+）。",
        )
    if coverage["n_ic_periods"] < 2:
        notes.insert(
            1 if coverage["n_tickers"] >= 50 else 2,
            f"有效 IC 期数仅 **{coverage['n_ic_periods']}**，单因子检验与分组收益结果不可靠或已跳过。",
        )
    if tables.get("performance_summary") is None:
        notes.append("尚未生成回测绩效表，请运行 `scripts/run_backtest.py`。")
    if tables.get("ic_summary") is None:
        notes.append("尚未生成 IC 汇总表，请运行 `scripts/run_factor_test.py`。")
    return notes


def _industry_neutralization_note(project_root: Path) -> str | None:
    """Return limitation text when industry neutralization is disabled at runtime."""
    import json

    meta_path = project_root / "data" / "processed" / "industry_meta.json"
    if not meta_path.exists():
        return None
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if meta.get("neutralize_industry") is False:
        reason = meta.get("reason", "industry labels unavailable")
        return (
            f"由于公开接口行业分类获取不稳定（{reason}），"
            "基础版 **未启用行业中性化**；因子检验与回测在市值中性化（若开启）下进行。"
        )
    return None


def _load_tables(tables_dir: Path) -> dict[str, pd.DataFrame | None]:
    names = [
        "ic_summary",
        "ic_series",
        "quantile_summary",
        "factor_correlation",
        "multi_factor_score",
        "factor_weights",
        "performance_summary",
        "yearly_performance",
        "monthly_returns",
        "daily_returns",
        "turnover",
        "robustness_holding_number",
        "robustness_rebalance_frequency",
        "robustness_transaction_cost",
        "market_regime_performance",
    ]
    return {name: load_dataframe(tables_dir / name) for name in names}


ROBUSTNESS_REPORT_COLS: list[tuple[str, str]] = [
    ("scenario", "场景"),
    ("annualized_return", "年化收益"),
    ("sharpe_ratio", "Sharpe"),
    ("max_drawdown", "最大回撤"),
    ("information_ratio", "信息比率"),
    ("average_turnover", "单次调仓换手"),
    ("annualized_turnover", "年化换手"),
    ("n_rebalances", "调仓次数"),
]

REGIME_REPORT_COLS: list[tuple[str, str]] = [
    ("regime", "市场环境"),
    ("annualized_return", "年化收益"),
    ("sharpe_ratio", "Sharpe"),
    ("max_drawdown", "最大回撤"),
    ("information_ratio", "信息比率"),
    ("average_turnover", "单次调仓换手"),
    ("annualized_turnover", "年化换手"),
    ("n_rebalances", "调仓次数"),
]


def _load_runtime_meta(root: Path) -> dict[str, Any]:
    """Load industry neutralization and download summary runtime metadata."""
    import json

    meta: dict[str, Any] = {}
    industry_path = root / "data" / "processed" / "industry_meta.json"
    if industry_path.exists():
        try:
            meta.update(json.loads(industry_path.read_text(encoding="utf-8")))
        except Exception:
            pass
    summary_path = root / "data" / "processed" / "download_summary.json"
    if summary_path.exists():
        try:
            meta.update(json.loads(summary_path.read_text(encoding="utf-8")))
        except Exception:
            pass
    return meta


def _runtime_settings(config: dict[str, Any], root: Path, coverage: dict[str, Any]) -> dict[str, Any]:
    """Resolve actual runtime flags (may differ from config.yaml)."""
    data = config.get("data", {})
    factors = config.get("factors", {})
    meta = _load_runtime_meta(root)
    industry_on = meta.get("neutralize_industry")
    if industry_on is None:
        industry_on = factors.get("neutralize_industry", True)
    return {
        "sample_mode": bool(data.get("sample_mode", False)),
        "n_tickers": coverage.get("n_tickers", 0),
        "industry_neutralize_config": factors.get("neutralize_industry", True),
        "industry_neutralize_runtime": bool(industry_on),
        "industry_unknown_ratio": meta.get("industry_unknown_ratio"),
        "size_neutralize": factors.get("neutralize_size", True),
    }


def _universe_description(runtime: dict[str, Any]) -> str:
    if runtime.get("sample_mode"):
        n = runtime.get("n_tickers", 50)
        return (
            f"当前为 **sample_mode 小样本**，基于公开 A 股股票列表选取 **{n}** 只股票用于流程验证；"
            "**并非**全 A 股正式回测。"
        )
    return (
        "按 config 中 universe 规则构建正式股票池（all_a_share 等）；"
        "剔除 ST / 新股 / 低流动性。"
    )


def _industry_neutralization_text(runtime: dict[str, Any]) -> str:
    cfg = runtime.get("industry_neutralize_config", True)
    active = runtime.get("industry_neutralize_runtime", cfg)
    if not active:
        return (
            "由于行业分类接口返回主要为 Unknown，本次基础版未启用行业中性化"
            f"（config 中 neutralize_industry={cfg}，运行时自动关闭）"
        )
    return "行业中性化已启用（config 与运行时一致）"


def _neutralization_summary_line(runtime: dict[str, Any]) -> str:
    size = "市值中性化开启" if runtime.get("size_neutralize") else "市值中性化关闭"
    return f"{_industry_neutralization_text(runtime)}；{size}。"


def _industry_neutralization_report_line(runtime: dict[str, Any]) -> str:
    """Backward-compatible alias; returns industry text with trailing period for bullet lists."""
    return f"{_industry_neutralization_text(runtime)}。"


def _sample_mode_disclaimer() -> str:
    return (
        "> **重要说明**：本报告当前基于 `sample_mode=true` 的 **50 只股票小样本**运行，"
        "主要用于验证量化策略复现框架的完整性。"
        "因子检验、组合回测和稳健性分析结果 **不代表全 A 股市场结论**。"
        "正式研究需关闭 sample_mode，并扩展至 **300 只以上**股票或真实指数成分股股票池。"
    )


def _data_processing_summary(config: dict[str, Any], coverage: dict[str, Any], runtime: dict[str, Any]) -> str:
    data = config.get("data", {})
    lines = [
        f"- **数据来源优先级**：{', '.join(data.get('source_priority', []))}",
        f"- **回测区间**：{data.get('start_date', '?')} ~ {data.get('end_date', 'latest')}",
        f"- **股票池**：{_universe_description(runtime)}",
        f"- **基准指数**：{data.get('benchmark', '沪深300')}",
        f"- **复权方式**：前复权（qfq）",
        f"- **财务滞后**：{data.get('financial_lag_days', 90)} 天（无 ann_date 时的保守假设）",
        f"- **sample_mode**：{runtime.get('sample_mode', False)}",
        f"- **行业中性化**：{_industry_neutralization_report_line(runtime)}",
        f"- **市值中性化**：{'开启' if runtime.get('size_neutralize') else '关闭'}",
    ]
    if runtime.get("industry_unknown_ratio") is not None:
        lines.append(f"- **行业 Unknown 占比**：{float(runtime['industry_unknown_ratio']):.1%}")
    return "\n".join(lines)


def _backtest_settings_summary(config: dict[str, Any], runtime: dict[str, Any]) -> str:
    bt = config.get("backtest", {})
    factors = config.get("factors", {})
    cost = bt.get("transaction_cost", {})
    lines = [
        f"- **股票池（实际）**：{_universe_description(runtime)}",
        f"- **调仓频率**：{bt.get('rebalance_frequency', 'monthly')}",
        f"- **信号/执行**：t 日信号，t+1 日执行（收盘价）",
        f"- **持仓数量**：Top {bt.get('holding_number', 50)}，{bt.get('weighting_method', 'equal_weight')}",
        f"- **交易成本**：买佣 {cost.get('buy_commission', 0):.4f} / 卖佣 {cost.get('sell_commission', 0):.4f} / "
        f"印花税 {cost.get('stamp_tax', 0):.4f} / 滑点 {cost.get('slippage', 0):.4f}",
        f"- **因子合成**：{factors.get('factor_combine_method', 'equal_weight')}",
        f"- **预处理**：{factors.get('winsorize_method', 'mad').upper()} 去极值 + "
        f"{factors.get('standardize_method', 'zscore')}；"
        f"{_neutralization_summary_line(runtime)}",
    ]
    return "\n".join(lines)


def _turnover_methodology_note() -> str:
    """Explain turnover metrics used in backtest and robustness tables."""
    return (
        "**换手率口径说明**（见 `src/metrics.py` / `src/backtester.py`）：\n"
        "- 本项目使用 **L1 权重变化口径**："
        "`turnover = sum(|new_weight - old_weight|)`，**未除以 2**。"
        "因此当组合完全换仓时，该指标 **可能超过 100%**。"
        "该口径用于衡量组合权重调整强度；"
        "与部分文献中使用的 `0.5 × sum(|Δweight|)` 口径不同。\n"
        "- **average_turnover（单次调仓换手）**：各次调仓换手率的算术平均，"
        "**不是**日均/月均/年化换手率。\n"
        "- **annualized_turnover（年化换手）**："
        "`sum(turnover) / (n_trading_days/252)`，用于不同调仓频率之间的可比比较。\n"
        "- 完整字段见 `results/tables/` 下 parquet/csv。"
    )


def _robustness_report_table(df: pd.DataFrame | None, scenario_col: str) -> str:
    if df is None or df.empty:
        return "_（暂无稳健性数据，请运行 `scripts/run_robustness.py`）_"
    work = df.copy()
    if scenario_col in work.columns:
        work["scenario"] = work[scenario_col].astype(str)
    elif "scenario" not in work.columns:
        work["scenario"] = "—"
    cols = [(c, h) for c, h in ROBUSTNESS_REPORT_COLS if c in work.columns]
    return df_to_markdown_table(work, columns=cols, max_rows=20)


def _regime_report_table(df: pd.DataFrame | None) -> str:
    if df is None or df.empty:
        return "_（暂无市场环境分组数据）_"
    return df_to_markdown_table(df, columns=REGIME_REPORT_COLS, max_rows=10)


def _quantile_pivot_table(quantile_summary: pd.DataFrame | None) -> str:
    """Pivot quantile summary to factor × Q1..Q5 with Q5-Q1 spread."""
    if quantile_summary is None or quantile_summary.empty:
        return "_（暂无分组收益数据）_"
    df = quantile_summary.copy()
    if "annualized_return" not in df.columns:
        return "_（quantile_summary 缺少 annualized_return 列）_"

    rows: list[dict[str, Any]] = []
    for factor, grp in df.groupby("factor"):
        row: dict[str, Any] = {"factor": factor}
        for q in range(1, 6):
            sub = grp[grp["quantile"] == q]
            row[f"Q{q}"] = float(sub["annualized_return"].iloc[0]) if not sub.empty else float("nan")
        q1 = row.get("Q1", float("nan"))
        q5 = row.get("Q5", float("nan"))
        row["Q5-Q1"] = q5 - q1 if q1 == q1 and q5 == q5 else float("nan")
        rows.append(row)

    pivot = pd.DataFrame(rows)
    col_map = [
        ("factor", "因子"),
        ("Q1", "Q1"),
        ("Q2", "Q2"),
        ("Q3", "Q3"),
        ("Q4", "Q4"),
        ("Q5", "Q5"),
        ("Q5-Q1", "Q5-Q1"),
    ]
    note = (
        "\n\n_完整分组明细见 `results/tables/quantile_summary.parquet` "
        "与 `results/tables/quantile_cumulative.parquet`。_"
    )
    return df_to_markdown_table(pivot, columns=col_map) + note


def _ic_interpretation(ic_summary: pd.DataFrame | None) -> str:
    if ic_summary is None or ic_summary.empty:
        return ""
    lines = [
        "**结果解读（小样本，仅供流程验证）：**",
        "",
    ]
    if "LOW_VOL_20" in ic_summary["factor"].values:
        lv = ic_summary.loc[ic_summary["factor"] == "LOW_VOL_20"].iloc[0]
        lines.append(
            f"- **LOW_VOL_20** 的 Rank IC 均值约为 {_format_value('rank_ic_mean', lv.get('rank_ic_mean'))}，"
            f"Rank IC IR 约为 {_format_value('rank_ic_ir', lv.get('rank_ic_ir'))}，"
            "在本 50 股小样本中相对表现较好。"
        )
    if "MOM_60_5" in ic_summary["factor"].values:
        mom = ic_summary.loc[ic_summary["factor"] == "MOM_60_5"].iloc[0]
        lines.append(
            f"- **MOM_60_5** 的 Rank IC 均值为 {_format_value('rank_ic_mean', mom.get('rank_ic_mean'))}（负向），"
            "可能反映样本期内存在短期反转效应，但样本较小，不宜过度解读。"
        )
    lines.append("- 以上结论 **不能** 外推至全 A 股；正式研究需扩大股票池与样本外验证。")
    return "\n".join(lines)


def _backtest_interpretation(
    summary: pd.DataFrame | None,
    yearly: pd.DataFrame | None,
) -> str:
    if summary is None or summary.empty:
        return ""
    row = summary.iloc[0]
    lines = [
        "**结果解读（小样本，仅供流程验证）：**",
        "",
    ]
    cum = row.get("cumulative_return", float("nan"))
    bench_cum = row.get("benchmark_cumulative_return", float("nan"))
    mdd = row.get("max_drawdown", float("nan"))
    if cum == cum and bench_cum == bench_cum:
        cmp = "高于" if cum > bench_cum else "低于或接近"
        lines.append(f"- 策略累计收益 {_format_value('cumulative_return', cum)}，{cmp} 基准 "
                     f"{_format_value('benchmark_cumulative_return', bench_cum)}。")
    if mdd == mdd:
        lines.append(f"- 最大回撤 {_format_value('max_drawdown', mdd)}，波动与回撤风险仍较显著。")
    if yearly is not None and not yearly.empty and "excess_return" in yearly.columns:
        beat = int((yearly["excess_return"] > 0).sum())
        total = len(yearly)
        lines.append(f"- 分年度超额收益：{beat}/{total} 年跑赢基准，**并非每年稳定跑赢**。")
    lines.append("- 结果受 **sample_mode 小样本** 与股票池选择影响，不可作为实盘依据。")
    return "\n".join(lines)


def _augment_performance_summary(
    summary: pd.DataFrame | None,
    turnover_df: pd.DataFrame | None,
) -> pd.DataFrame | None:
    if summary is None or summary.empty:
        return summary
    from src.metrics import annualized_turnover

    row = summary.iloc[0].copy()
    n_days = int(row.get("n_trading_days", 0) or 0)
    if turnover_df is not None and not turnover_df.empty:
        row["n_rebalances"] = len(turnover_df)
        if "annualized_turnover" not in row.index or pd.isna(row.get("annualized_turnover")):
            row["annualized_turnover"] = annualized_turnover(turnover_df, n_trading_days=n_days)
    return pd.DataFrame([row])


def _performance_section(summary: pd.DataFrame | None, turnover_df: pd.DataFrame | None = None) -> str:
    summary = _augment_performance_summary(summary, turnover_df)
    if summary is None or summary.empty:
        return "_（暂无回测绩效数据）_\n"
    row = summary.iloc[0]
    display_keys = [
        "cumulative_return",
        "annualized_return",
        "annualized_volatility",
        "sharpe_ratio",
        "max_drawdown",
        "calmar_ratio",
        "benchmark_cumulative_return",
        "benchmark_annualized_return",
        "excess_annualized_return",
        "information_ratio",
        "average_turnover",
        "annualized_turnover",
        "n_rebalances",
        "n_trading_days",
    ]
    lines = ["| 指标 | 数值 |", "| --- | --- |"]
    for col in display_keys:
        if col in row.index:
            label = PERFORMANCE_LABELS.get(col, col)
            lines.append(f"| {label} | {_format_value(col, row[col])} |")
    return "\n".join(lines)


def _missing_value_fill_line(runtime: dict[str, Any]) -> str:
    if not runtime.get("industry_neutralize_runtime"):
        return (
            "**缺失值填充**：优先使用行业内中位数；由于本次行业分类不可用，"
            "实际采用调仓日截面中位数填充；缺失比例过高则剔除"
        )
    return "**缺失值填充**：行业内/截面中位数；缺失比例过高则剔除"


def _forward_return_definition_note() -> str:
    return (
        "> **forward_return_1m 定义**：单因子检验中，`forward_return_1m` 定义为从 **t+1 执行日** "
        "至 **下一调仓执行日** 的持有期收益，仅用于 IC、Rank IC 和分组收益检验，"
        "**不参与**多因子打分和选股。"
    )


def _top_factors_from_ic(ic_summary: pd.DataFrame | None, n: int = 3) -> list[str]:
    if ic_summary is None or ic_summary.empty or "rank_ic_ir" not in ic_summary.columns:
        return []
    ranked = ic_summary.reindex(ic_summary["rank_ic_ir"].abs().sort_values(ascending=False).index)
    return ranked["factor"].head(n).tolist()


def _quantile_top3_selection_note() -> str:
    return (
        "_图 6-4 展示 |Rank IC IR| 排名前三因子的分组年化收益"
        "（按单因子检验汇总表中的 Rank IC IR 绝对值降序选取）。_"
    )


def _regenerate_factor_correlation_assets(
    config: dict[str, Any],
    root: Path,
    tables_dir: Path,
    figures_dir: Path,
    tables: dict[str, pd.DataFrame | None],
) -> None:
    """Recompute factor correlation table and heatmap with corrected diagonal."""
    from src.factor_test import factor_correlation_analysis
    from src.plotter import plot_factor_correlation_heatmap
    from src.utils import save_dataframe

    proc_rel = config.get("data", {}).get("processed_dir", "data/processed")
    proc_dir = Path(proc_rel) if Path(proc_rel).is_absolute() else root / proc_rel
    processed = load_dataframe(proc_dir / "processed_factor_df")
    if processed is None or processed.empty:
        return

    factor_cols = config.get("factors", {}).get("use_factors", [])
    test_cols = [c for c in factor_cols if c in processed.columns]
    if not test_cols:
        return

    corr = factor_correlation_analysis(processed, test_cols)
    if corr.empty:
        return

    corr_table = corr.reset_index()
    if corr_table.columns[0] != "index":
        corr_table = corr_table.rename(columns={corr_table.columns[0]: "index"})
    save_dataframe(corr_table, tables_dir / "factor_correlation")
    tables["factor_correlation"] = corr_table
    plot_factor_correlation_heatmap(corr, figures_dir / "factor_correlation_heatmap.png")


def _regenerate_report_quantile_figures(
    figures_dir: Path,
    tables: dict[str, pd.DataFrame | None],
) -> None:
    """Rebuild quantile bar chart with readable layout for PDF (top 3 factors)."""
    from src.plotter import plot_quantile_returns

    focus = _top_factors_from_ic(tables.get("ic_summary"))
    qs = tables.get("quantile_summary")
    if qs is not None and not qs.empty:
        plot_quantile_returns(
            qs,
            figures_dir / "quantile_returns.png",
            title="Factor Quantile Annualized Returns (Top 3)",
            focus_factors=focus or None,
        )


def build_report_markdown(
    config: dict[str, Any],
    *,
    project_root: Path | None = None,
) -> str:
    """
    Build full strategy report markdown from config and saved pipeline outputs.

    Parameters
    ----------
    config : dict
        Parsed config.yaml.
    project_root : Path | None
        Project root; defaults to package PROJECT_ROOT.

    Returns
    -------
    tuple[str, str]
        Markdown document body and report generation date (YYYY-MM-DD).
    """
    root = project_root or PROJECT_ROOT
    tables_dir = _resolve_output_dir(config, "tables_dir", root)
    figures_dir = _resolve_output_dir(config, "figures_dir", root)
    reports_dir = root / "reports"

    tables = _load_tables(tables_dir)
    coverage = collect_data_coverage(config, root)
    runtime = _runtime_settings(config, root, coverage)
    limitations = _limitation_notes(coverage, tables)
    industry_note = _industry_neutralization_note(root)
    if industry_note:
        limitations.insert(1, industry_note)
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M")
    generated_date = generated_at.split()[0]

    _regenerate_factor_correlation_assets(config, root, tables_dir, figures_dir, tables)
    _regenerate_report_quantile_figures(figures_dir, tables)

    preprocess_neutral = _neutralization_summary_line(runtime)
    factor_rows = "\n".join(
        f"| {name} | `{formula}` | {direction} |"
        for name, formula, direction in FACTOR_DEFINITIONS
        if name in config.get("factors", {}).get("use_factors", [])
    )

    combine_method = config.get("factors", {}).get("factor_combine_method", "equal_weight")
    combine_text = (
        "本次报告采用 **等权** 方式合成综合得分；代码框架保留 IC 加权扩展接口。"
        if combine_method == "equal_weight"
        else f"本次报告采用 **{combine_method}** 合成；详见 `docs/FACTOR_DEFINITION.md`。"
    )
    weights_note = ""
    weights_df = tables.get("factor_weights")
    if weights_df is not None and not weights_df.empty:
        weights_note = "\n\n**IC 加权因子权重（最近一次）：**\n\n" + df_to_markdown_table(
            weights_df, max_rows=20
        )

    sections: list[str] = [
        "# A股多因子选股策略复现报告",
        "",
        f"> **A-Share Multi-Factor Equity Strategy Replication**  ",
        f"> 自动生成时间：{generated_at}  ",
        f"> 配置版本：{config.get('project', {}).get('version', '1.0')}",
        "",
        "---",
        "",
        "## 1. 项目背景",
        "",
        "本项目旨在复现经典 **A 股多因子选股** 研究流程，覆盖数据获取、因子构建、单因子检验、",
        "多因子合成、组合回测、绩效评估与稳健性分析，模拟量化策略复现岗的典型工作流。",
        "所有数值均来自本地 pipeline 真实运行输出，**不编造回测结论**。",
        "",
        "研究流程：",
        "",
        "```",
        "数据获取 → 清洗过滤 → 因子构建 → 预处理 → 单因子检验 → 多因子合成",
        "    → Top-N 组合 → 月度调仓回测 → 绩效评估 → 稳健性分析 → 报告输出",
        "```",
        "",
        "## 2. 数据来源与数据处理",
        "",
        _data_processing_summary(config, coverage, runtime),
        "",
        _sample_mode_disclaimer(),
        "",
        "**数据覆盖（当前缓存）：**",
        "",
        f"- 股票数量：{coverage['n_tickers']}  ",
        f"- 行情行数：{coverage['price_rows']}  ",
        f"- 日期范围：{coverage.get('start_date') or '—'} ~ {coverage.get('end_date') or '—'}  ",
        f"- 调仓日数量：{coverage['n_rebalance_dates']}  ",
        f"- 有效 IC 期数：{coverage['n_ic_periods']}  ",
        f"- 基准数据：{'已加载' if coverage['has_benchmark'] else '缺失'}",
        "",
        "详细接口说明与 fallback 方案见 [`docs/DATA_SOURCE_NOTES.md`](../docs/DATA_SOURCE_NOTES.md)。",
        "",
        "## 3. 策略逻辑",
        "",
        "1. 在每月最后一个交易日计算因子并预处理；",
        "2. 本次报告采用等权方式合成综合得分（代码框架保留 IC 加权扩展接口）；",
        "3. 选取 Top-N 股票等权构建组合；",
        "4. **下一交易日** 以收盘价调仓（信号日与执行日分离，避免未来函数）；",
        "5. 扣除佣金、印花税与滑点，统计换手率与绩效指标。",
        "",
        "完整规则见 [`docs/BACKTEST_RULES.md`](../docs/BACKTEST_RULES.md)。",
        "",
        "## 4. 因子定义",
        "",
        "| 因子 | 定义 | 方向 |",
        "| --- | --- | --- |",
        factor_rows,
        "",
        "完整公式与缺失处理见 [`docs/FACTOR_DEFINITION.md`](../docs/FACTOR_DEFINITION.md)。",
        "",
        "## 5. 因子预处理",
        "",
        "调仓日截面上依次执行：",
        "",
        "1. " + _missing_value_fill_line(runtime) + "；",
        f"2. **MAD 去极值**（n={config.get('factors', {}).get('mad_n', 3)}）；",
        "3. **z-score 标准化**；",
        f"4. **中性化**：{preprocess_neutral}",
        "",
        _forward_return_definition_note(),
        "",
        "## 6. 单因子测试结果",
        "",
        "### 6.1 IC 汇总",
        "",
        df_to_markdown_table(tables.get("ic_summary"), columns=IC_DISPLAY_COLS),
        "",
        _ic_interpretation(tables.get("ic_summary")),
        "",
        "### 6.2 分组收益摘要",
        "",
        _quantile_pivot_table(tables.get("quantile_summary")),
        "",
        "### 6.3 因子相关性",
        "",
        df_to_markdown_table(tables.get("factor_correlation"), max_rows=20),
        "",
        "### 6.4 图表",
        "",
        _quantile_top3_selection_note(),
        "",
        _figure_block(
            figures_dir, reports_dir, "factor_ic_timeseries.png", "因子 IC 时间序列", figure_id="图 6-1"
        ),
        _figure_block(
            figures_dir, reports_dir, "factor_rank_ic_timeseries.png", "因子 Rank IC 时间序列", figure_id="图 6-2"
        ),
        _figure_block(
            figures_dir, reports_dir, "factor_ic_distribution.png", "因子 IC 分布", figure_id="图 6-3"
        ),
        _figure_block(
            figures_dir,
            reports_dir,
            "quantile_returns.png",
            "重点因子分组年化收益（Top 3，按 |Rank IC IR| 降序）",
            figure_id="图 6-4",
            page_break=True,
        ),
        _figure_block(
            figures_dir, reports_dir, "factor_correlation_heatmap.png", "因子相关性热力图", figure_id="图 6-5"
        ),
        "",
        "## 7. 多因子合成方法",
        "",
        combine_text + weights_note,
        "",
        "综合得分缓存：`results/tables/multi_factor_score.parquet`。",
        "",
        "## 8. 回测设置",
        "",
        _backtest_settings_summary(config, runtime),
        "",
        _turnover_methodology_note(),
        "",
        "## 9. 回测结果",
        "",
        "### 9.1 绩效摘要",
        "",
        _performance_section(tables.get("performance_summary"), tables.get("turnover")),
        "",
        _backtest_interpretation(tables.get("performance_summary"), tables.get("yearly_performance")),
        "",
        "### 9.2 分年度表现",
        "",
        df_to_markdown_table(tables.get("yearly_performance"), max_rows=30),
        "",
        "### 9.3 图表",
        "",
        _figure_block(
            figures_dir, reports_dir, "strategy_vs_benchmark_nav.png", "策略与基准净值曲线",
            figure_id="图 9-1", page_break=True,
        ),
        _figure_block(figures_dir, reports_dir, "excess_nav.png", "超额净值曲线", figure_id="图 9-2"),
        _figure_block(figures_dir, reports_dir, "drawdown_curve.png", "回撤曲线", figure_id="图 9-3"),
        _figure_block(figures_dir, reports_dir, "yearly_returns.png", "分年度收益", figure_id="图 9-4"),
        _figure_block(figures_dir, reports_dir, "turnover.png", "单次调仓换手率", figure_id="图 9-5"),
        "",
        "## 10. 稳健性分析",
        "",
        "_以下表格为 PDF 友好精简版；完整字段见 `results/tables/robustness_*.parquet`。_",
        "",
        "### 10.1 持仓数量敏感性",
        "",
        _robustness_report_table(tables.get("robustness_holding_number"), "holding_number"),
        "",
        "### 10.2 调仓频率敏感性",
        "",
        _robustness_report_table(tables.get("robustness_rebalance_frequency"), "rebalance_frequency"),
        "",
        "### 10.3 交易成本敏感性",
        "",
        _robustness_report_table(tables.get("robustness_transaction_cost"), "transaction_cost"),
        "",
        _figure_block(
            figures_dir, reports_dir, "robustness_holding_number.png", "不同持仓数量下的稳健性分析",
            figure_id="图 10-1", page_break=True,
        ),
        _figure_block(
            figures_dir, reports_dir, "robustness_rebalance_frequency.png", "不同调仓频率下的稳健性分析",
            figure_id="图 10-2", page_break=True,
        ),
        _figure_block(
            figures_dir, reports_dir, "robustness_transaction_cost.png", "不同交易成本下的稳健性分析",
            figure_id="图 10-3", page_break=True,
        ),
        "",
        "### 10.4 市场环境（牛/熊/震荡）",
        "",
        _regime_report_table(tables.get("market_regime_performance")),
        "",
        "## 11. 风险与限制",
        "",
    ]
    for i, note in enumerate(limitations, 1):
        sections.append(f"{i}. {note}")
    sections.extend(
        [
            "",
            "## 12. 后续改进",
            "",
            "1. 接入 Wind / 聚源等专业数据库，提升字段完整性与历史一致性；",
            "2. 使用真实历史指数成分股构建时点股票池，降低幸存者偏差；",
            "3. 引入 Barra 风格因子模型或风险模型约束；",
            "4. 增加行业与风格暴露监控及归因分析；",
            "5. 使用组合优化（均值-方差、风险平价等）替代简单 Top-N；",
            "6. 样本外滚动回测与 paper trading / forward test；",
            "7. 探索机器学习或非线性因子合成方法。",
            "",
            "---",
            "",
            f"*报告生成日期：{generated_date}*",
            "",
            "*本报告由 `src/report_generator.py` 自动生成。运行 "
            "`python scripts/generate_report_assets.py --config config.yaml` 可更新。*",
        ]
    )
    return "\n".join(sections), generated_date


def _cjk_font_css() -> str:
    """Build @font-face rules for CJK PDF rendering on Windows/Linux."""
    candidates = [
        Path(r"C:\Windows\Fonts\msyh.ttc"),
        Path(r"C:\Windows\Fonts\simhei.ttf"),
        Path(r"C:\Windows\Fonts\simsun.ttc"),
        Path("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc"),
        Path("/System/Library/Fonts/PingFang.ttc"),
    ]
    for font_path in candidates:
        if font_path.exists():
            uri = font_path.as_uri()
            return (
                f'@font-face {{ font-family: "ReportCJK"; src: url("{uri}"); }}\n'
                'body, table, th, td { font-family: "ReportCJK", "Microsoft YaHei", sans-serif; }\n'
            )
    return 'body { font-family: "Microsoft YaHei", "SimHei", sans-serif; }\n'


def _markdown_to_html(
    md_text: str,
    *,
    base_dir: Path | None = None,
    generated_date: str | None = None,
) -> str:
    import markdown

    body = markdown.markdown(md_text, extensions=["tables", "fenced_code"])
    # Keep relative image paths; xhtml2pdf resolves them via CreatePDF(path=base_dir).
    _ = base_dir
    _ = generated_date

    font_css = _cjk_font_css()
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<title>A-Share Multi-Factor Strategy Report</title>
<style>
{font_css}
body {{ margin: 2em; line-height: 1.6; max-width: 960px; }}
h1, h2, h3 {{ page-break-after: avoid; }}
table {{ border-collapse: collapse; width: 100%; margin: 1em 0; font-size: 0.82em; table-layout: auto; }}
th, td {{ border: 1px solid #ccc; padding: 5px 8px; text-align: left; word-wrap: break-word; }}
th {{ background: #f5f5f5; }}
img {{ max-width: 100%; height: auto; page-break-inside: avoid; }}
.figure-page {{ page-break-before: always; margin-top: 1.5em; text-align: center; }}
.figure-page img {{ width: 92%; max-height: 720px; }}
.figure-block {{ margin: 1em 0; text-align: center; }}
code {{ background: #f4f4f4; padding: 2px 4px; }}
blockquote {{ color: #555; border-left: 4px solid #ddd; padding-left: 1em; }}
</style>
</head>
<body>
{body}
</body>
</html>
"""


def _register_xhtml2pdf_cjk_font() -> None:
    """Register a system CJK font with reportlab for xhtml2pdf."""
    try:
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
    except ImportError:
        return

    for path in (
        Path(r"C:\Windows\Fonts\msyh.ttc"),
        Path(r"C:\Windows\Fonts\simhei.ttf"),
        Path(r"C:\Windows\Fonts\simsun.ttc"),
    ):
        if not path.exists():
            continue
        try:
            pdfmetrics.registerFont(TTFont("ReportCJK", str(path)))
            return
        except Exception:  # noqa: BLE001
            try:
                pdfmetrics.registerFont(TTFont("ReportCJK", str(path), subfontIndex=0))
                return
            except Exception:  # noqa: BLE001
                continue


def export_pdf(
    md_path: Path,
    pdf_path: Path,
    html_path: Path | None = None,
    *,
    generated_date: str | None = None,
) -> bool:
    """
    Try exporting markdown report to PDF.

    Attempts pandoc, weasyprint, then xhtml2pdf. Writes HTML fallback when PDF fails.

    Returns
    -------
    bool
        True if PDF was written successfully.
    """
    md_text = md_path.read_text(encoding="utf-8")
    html = _markdown_to_html(md_text, base_dir=md_path.parent, generated_date=generated_date)
    if html_path:
        html_path.write_text(html, encoding="utf-8")
        logger.info("Wrote HTML: %s", html_path)

    pandoc = shutil.which("pandoc")
    if pandoc:
        try:
            subprocess.run(
                [pandoc, str(md_path), "-o", str(pdf_path), "--pdf-engine=xelatex"],
                check=True,
                capture_output=True,
                text=True,
            )
            logger.info("PDF exported via pandoc: %s", pdf_path)
            return True
        except subprocess.CalledProcessError as exc:
            logger.warning("pandoc PDF export failed: %s", exc.stderr or exc)

    try:
        from weasyprint import HTML  # type: ignore[import-untyped]

        HTML(string=html, base_url=str(md_path.parent)).write_pdf(str(pdf_path))
        logger.info("PDF exported via weasyprint: %s", pdf_path)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.debug("weasyprint unavailable or failed: %s", exc)

    try:
        from xhtml2pdf import pisa  # type: ignore[import-untyped]

        _register_xhtml2pdf_cjk_font()
        with open(pdf_path, "wb") as out_f:
            status = pisa.CreatePDF(
                html,
                dest=out_f,
                encoding="utf-8",
                path=str(md_path.parent.resolve()),
            )
        if not status.err and pdf_path.exists() and pdf_path.stat().st_size > 0:
            logger.info("PDF exported via xhtml2pdf: %s", pdf_path)
            return True
        logger.warning("xhtml2pdf export failed: %s", getattr(status, "err", "empty file"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("xhtml2pdf unavailable or failed: %s", exc)

    return False


def generate_strategy_report(
    config_path: str | Path = "config.yaml",
    *,
    project_root: Path | None = None,
    export_pdf_file: bool = True,
) -> dict[str, Path | None]:
    """
    Write ``reports/strategy_report.md`` and optionally PDF.

    Parameters
    ----------
    config_path : str | Path
        Path to config.yaml.
    project_root : Path | None
        Project root directory.
    export_pdf_file : bool
        Whether to attempt PDF export.

    Returns
    -------
    dict
        Keys: ``markdown``, ``pdf``, ``html`` with output paths (or None).
    """
    root = project_root or PROJECT_ROOT
    config = load_config(config_path)
    reports_dir = root / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)

    md_text, generated_date = build_report_markdown(config, project_root=root)
    md_path = reports_dir / "strategy_report.md"
    md_path.write_text(md_text, encoding="utf-8")
    logger.info("Wrote report: %s", md_path)

    pdf_path: Path | None = reports_dir / "strategy_report.pdf"
    html_path: Path | None = reports_dir / "strategy_report.html"
    pdf_ok = False
    if export_pdf_file:
        pdf_ok = export_pdf(md_path, pdf_path, html_path=html_path, generated_date=generated_date)
    if not pdf_ok:
        pdf_path = None
        logger.warning(
            "PDF export skipped. Install pandoc+LaTeX, weasyprint, or xhtml2pdf; "
            "HTML fallback at %s",
            html_path,
        )

    return {"markdown": md_path, "pdf": pdf_path, "html": html_path}
