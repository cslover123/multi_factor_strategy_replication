# A股多因子选股策略复现

**A-Share Multi-Factor Equity Strategy Replication: Factor Testing, Portfolio Backtesting and Robustness Analysis**

基于公开 A 股数据，复现经典多因子选股策略的完整研究框架：从数据获取、因子构建、IC 检验到组合回测与稳健性分析。**项目定位为量化策略复现岗 / 量化研究助理 / 金工实习生求职作品集**，展示从数据到报告的可复现研究流程，**不构成投资建议**。

> **⚠️ 当前运行模式（必读）**  
> 默认 `config.yaml` 中 **`sample_mode=true`**，股票池为公开 A 股列表中选取的 **50 只股票**小样本，用于验证 pipeline 完整性。  
> **IC、回测、稳健性结果不能外推为全 A 股市场结论。** 正式研究需关闭 `sample_mode` 并扩展至 300+ 股票或真实指数成分股。  
> 完整说明见 [`reports/strategy_report.pdf`](reports/strategy_report.pdf) 第 2、11 节。

---

## 项目简介

本项目模拟量化研究岗位的典型工作流：

1. 获取并清洗 A 股公开数据（AkShare 为主，Tushare 可选，local_csv 缓存）
2. 构建价值、质量、动量、低波动、规模等因子
3. 因子预处理（缺失填充、MAD 去极值、标准化、中性化）
4. 单因子检验（IC / Rank IC / 分组收益）
5. 多因子等权合成与 Top-N 等权组合
6. 月度调仓回测（t 日信号、t+1 日执行，含交易成本与换手率）
7. 绩效评估、稳健性分析与研究报告输出

> **重要声明**：回测结果仅来自本地 pipeline 真实运行输出，不代表未来收益，也不代表策略在全 A 股有效。数据与样本局限详见 [`docs/DATA_SOURCE_NOTES.md`](docs/DATA_SOURCE_NOTES.md) 与 [`reports/strategy_report.pdf`](reports/strategy_report.pdf)。

---

## 策略逻辑（概要）

| 因子 | 定义 | 方向 |
|------|------|------|
| EP | 1 / PE(TTM) | 越高越好 |
| BP | 1 / PB | 越高越好 |
| ROE | 净资产收益率 | 越高越好 |
| LOW_DEBT | -资产负债率 | 越高越好 |
| MOM_60_5 | adj_close(t-5)/adj_close(t-60)-1 | 越高越好 |
| LOW_VOL_20 | -20日收益波动率 | 越高越好 |
| SIZE | -log(总市值) | 越高越好（偏小盘） |

**回测规则（当前配置）：**

- **信号与执行**：每月最后一个交易日（t 日）计算因子并生成信号，**下一交易日（t+1）以收盘价调仓**，避免未来函数
- **组合构建**：按综合得分降序选取 **Top-N**（默认 N=10），**等权**持仓
- **因子合成**：本次报告采用 **等权** 合成；代码框架保留 IC 加权扩展接口
- **交易成本**：买入佣金、卖出佣金、印花税、滑点（见 `config.yaml` → `backtest.transaction_cost`）
- **换手率**：`turnover = sum(|new_weight - old_weight|)`（L1 口径，未除以 2）

完整规则见 [`docs/BACKTEST_RULES.md`](docs/BACKTEST_RULES.md)、[`docs/FACTOR_DEFINITION.md`](docs/FACTOR_DEFINITION.md)。

---

## 项目结构

```
multi_factor_strategy_replication/
├── config.yaml              # 全局配置（含 sample_mode、因子、回测参数）
├── requirements.txt
├── docs/                    # 文档（数据源、因子定义、回测规则、面试笔记）
├── scripts/                 # 可执行脚本
├── src/                     # 模块化源码
├── notebooks/               # 可选探索 notebook（主流程见 scripts/）
├── data/                    # raw / interim / processed
├── results/                 # 图表、表格、持仓、交易日志
├── reports/                 # 策略研究报告（md / pdf / html）
└── tests/                   # pytest 单元测试
```

---

## 数据来源

| 优先级 | 来源 | 说明 |
|--------|------|------|
| 1 | [AkShare](https://akshare.akfamily.xyz/) | 默认，免费，无需 token |
| 2 | [Tushare Pro](https://tushare.pro/) | 可选，需 `TUSHARE_TOKEN`；部分接口可能受权限或积分限制 |
| 3 | local_csv | 本地缓存 parquet/csv |

详见 [`docs/DATA_SOURCE_NOTES.md`](docs/DATA_SOURCE_NOTES.md)。

---

## 安装

```bash
cd multi_factor_strategy_replication
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux/Mac: source .venv/bin/activate
pip install -r requirements.txt
```

可选：复制 `.env.example` 为 `.env` 并填入 Tushare token。

```bash
copy .env.example .env   # Windows
```

---

## 运行方式

```bash
# 1. 数据源冒烟测试（建议首先运行）
python scripts/check_data_sources.py

# 2. 下载数据
python scripts/download_data.py --config config.yaml

# 3. 单因子检验
python scripts/run_factor_test.py --config config.yaml

# 4. 回测
python scripts/run_backtest.py --config config.yaml

# 5. 稳健性分析 + 生成研究报告（推荐完整 pipeline 后运行）
python scripts/generate_report_assets.py --config config.yaml --skip-download

# 仅根据已有 results/ 重新组装报告（跳过稳健性重跑）
python scripts/generate_report_assets.py --config config.yaml --report-only

# 6. 单元测试
python -m pytest -v
```

**一键顺序（首次完整跑通，含稳健性分析）：**

```bash
python scripts/download_data.py --config config.yaml
python scripts/run_factor_test.py --config config.yaml
python scripts/run_backtest.py --config config.yaml
python scripts/generate_report_assets.py --config config.yaml --skip-download
python -m pytest -v
```

等价写法（稳健性与报告分步）：

```bash
python scripts/run_robustness.py --config config.yaml
python scripts/generate_report_assets.py --config config.yaml --report-only
```

---

## 主要结果摘要

> 以下数字来自 **`sample_mode=true`、50 只股票** 的本地 pipeline 真实输出（2018-01 ~ 2026-06），**仅用于展示框架可产出完整研究结论，不可外推全 A 股，不可作为实盘依据**。  
> 更新数字：重跑 pipeline 后查看 `results/tables/performance_summary.csv` 与 [`reports/strategy_report.pdf`](reports/strategy_report.pdf)。

| 指标 | 当前小样本值 | 说明 |
|------|-------------|------|
| 股票池 | 50 只（sample_mode） | 非历史时点成分股 |
| 回测区间 | 2018-01-02 ~ 2026-06-24 | 以本地缓存为准 |
| 策略年化收益 | 7.16% | Top-10 等权，月度调仓 |
| 基准年化收益（沪深300） | 2.30% | |
| 超额年化收益 | 4.87% | |
| 最大回撤 | -35.35% | |
| Sharpe | 0.33 | |
| 信息比率 | 0.33 | |
| 平均换手率（单次调仓） | 59.01% | L1 口径 |
| 年化换手率 | 731.22% | |

**主要产出：**

- [`reports/strategy_report.pdf`](reports/strategy_report.pdf) — **完整策略复现报告（推荐面试官阅读）**
- [`reports/strategy_report.md`](reports/strategy_report.md) — Markdown 版报告
- `results/figures/` — 净值、回撤、IC、分组收益、稳健性图表
- `results/tables/` — IC 汇总（如 `ic_summary.csv` / `.parquet`）、绩效指标、稳健性分析表
- `results/holdings/holdings.csv` — 调仓持仓记录（另有 `results/trades/trade_log.csv` 交易日志）

**PDF 导出：** `pip install xhtml2pdf` 已写入 `requirements.txt`。生成报告时会依次尝试 pandoc → weasyprint → xhtml2pdf。

---

## 图表示例

> 以下图表来自本地 pipeline 真实输出。若目录为空，请先运行上述脚本。  
> **注意：** 小样本下部分因子 IC 波动较大，图表用于流程展示，非全市场结论。

### 回测绩效

| 图表 | 说明 |
|------|------|
| [策略 vs 基准净值](results/figures/strategy_vs_benchmark_nav.png) | 策略与沪深300净值对比 |
| [超额净值](results/figures/excess_nav.png) | 策略相对基准的超额曲线 |
| [回撤曲线](results/figures/drawdown_curve.png) | 策略最大回撤路径 |
| [分年度收益](results/figures/yearly_returns.png) | 策略/基准/超额年度柱状图 |
| [换手率](results/figures/turnover.png) | 各调仓期换手率 |

### 单因子检验

| 图表 | 说明 |
|------|------|
| [因子 IC 时序](results/figures/factor_ic_timeseries.png) | 各因子 Pearson IC |
| [Rank IC 时序](results/figures/factor_rank_ic_timeseries.png) | 各因子 Spearman Rank IC |
| [IC 分布](results/figures/factor_ic_distribution.png) | IC 截面分布直方图 |
| [分组收益 Top 3](results/figures/quantile_returns.png) | 按 \|Rank IC IR\| 选取的重点因子五分组年化收益 |
| [因子相关性](results/figures/factor_correlation_heatmap.png) | 因子横截面相关热力图 |

---

## 风险与限制

1. **当前为 sample_mode 小样本（50 股）**，IC、回测与稳健性结果仅用于框架验证，**不可外推为全 A 股结论**
2. 股票池来自公开 A 股列表，**并非历史时点成分股池**，可能存在幸存者偏差与样本选择偏差
3. 公开接口行业分类不稳定（当前 industry Unknown 占比高），**行业中性化运行时自动关闭**
4. 公开数据（AkShare / Tushare）存在接口变更、限流与字段缺失风险
5. 财务数据披露日期不完整时，采用报告期 +90 天保守滞后
6. 回测未完全模拟涨跌停、停牌冲击成本与真实成交约束
7. SIZE 等小市值暴露可能带来流动性与策略容量限制
8. 多因子等权合成未做严格样本外验证，可能存在过拟合风险
9. **回测表现不代表未来收益**，本项目为研究/作品集展示，不构成投资建议

---

## 简历写法（示例）

完整中英文 bullet、Q&A 与演示顺序见 [`docs/INTERVIEW_NOTES.md`](docs/INTERVIEW_NOTES.md)。

**中文（精简版）：**

- 基于 AkShare/Tushare 公开数据搭建 A 股多因子选股**复现框架**，覆盖价值/质量/动量/低波动/规模因子构建、IC 检验与 Top-N 月度调仓回测（当前为 50 股小样本流程验证）。
- 实现 t 日信号 / t+1 执行、L1 换手率与交易成本统计，输出净值、回撤、Sharpe、信息比率及稳健性分析表与自动报告。
- 模块化 `src/` 架构 + pytest + 12 节策略研究报告（PDF），代码可复现、可上 GitHub。

**English (short):**

- Built a reproducible A-share multi-factor research pipeline (factor construction, IC tests, Top-N monthly backtest with costs and robustness); current results use a 50-stock sample for workflow validation, not full-universe claims.
- Modular Python codebase with pytest and auto-generated research report; documents data limitations and no look-ahead bias (t signal / t+1 execution).

---

## 面试讲解要点

1. **动机**：模拟量化策略复现岗完整工作流——数据 → 因子 → 检验 → 回测 → 报告。
2. **策略**：七因子预处理后**等权**合成，Top-N 等权、月末调仓、t+1 执行；当前为 sample_mode 小样本验证。
3. **实现**：分层模块（`data_loader` / `factor_engine` / `backtester` / `metrics` / `report_generator`），`config.yaml` 统一配置。
4. **严谨性**：避免未来函数；财务 +90 天滞后；分买卖方向计成本；报告披露 sample_mode 与幸存者偏差限制。
5. **局限**：小样本不可外推；公开数据质量有限；不代表未来收益。

详细 30 秒 / 2 分钟讲稿、Q&A 与追问准备见 [`docs/INTERVIEW_NOTES.md`](docs/INTERVIEW_NOTES.md)。

---

## License

MIT — 仅供学术研究与求职作品集使用，不构成投资建议。

---

## 开发进度

- [x] Phase 1–10：数据层 → 因子层 → 单因子检验 → 回测 → 稳健性 → 报告 → pytest → 面试材料

**建议下一步：** 关闭 `sample_mode` → 扩大股票池至 300+ → 重跑 pipeline → 更新报告与简历数字。
