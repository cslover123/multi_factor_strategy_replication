# 面试与简历材料 (INTERVIEW_NOTES)

> **用途**：求职「量化策略复现岗 / 量化研究助理 / 金工实习生」  
> **原则**：简历与面试中的数字必须来自真实 pipeline 输出；**当前为 sample_mode 50 股小样本**，必须主动说明局限，**不夸大策略效果、不写“全 A 股有效”或“实盘可盈利”**。

---

## 一、30 秒 / 2 分钟电梯演讲

### 30 秒（中文）

我用 Python 复现了 A 股多因子选股的**完整研究框架**：AkShare 取数、七因子构建与 IC 检验、Top-N 月度调仓回测（t+1 执行、含成本），并做稳健性分析与自动生成 PDF 报告。当前是 **50 股小样本**验证 pipeline，代码模块化、有 pytest，适合展示量化研究基本功，**不是全市场实盘策略**。

### 30 秒（English）

I built a reproducible A-share multi-factor research pipeline—data ingestion, seven factors, IC tests, Top-N monthly backtest with t+1 execution and costs, robustness checks, and auto PDF report. Results today use a **50-stock sample** to validate the workflow, not a full-universe live strategy.

### 2 分钟（中文）

**动机**：模拟量化策略复现岗从数据到报告交付的完整流程，做成可给面试官看的 GitHub 作品集。

**技术**：多层模块化架构（`data_loader` → `data_cleaner` → `factor_engine` → `factor_preprocess` → `factor_test` → `backtester` → `metrics` → `robustness` → `report_generator`），`config.yaml` 统一配置，pytest 覆盖关键逻辑。

**策略**：价值/质量/动量/低波/规模七因子，MAD 去极值 + z-score + 市值中性化（行业分类不可用时自动关闭）；**等权**合成得分，Top-N 等权、月末调仓、**t 日信号 t+1 执行**；计入佣金/印花税/滑点，统计 L1 换手率。

**检验与回测**：IC / Rank IC / 分组收益；对比沪深300；稳健性测试持仓数 5/10/20、调仓频率、成本三档、牛熊震荡。

**局限（必说）**：当前 **sample_mode=true、50 只股票**，结果**不能外推全 A 股**；公开数据、幸存者偏差、未模拟涨跌停；**回测不代表未来收益**。

### 2 分钟（English）

Same structure as above: end-to-end modular pipeline, equal-weight multi-factor Top-N backtest with t+1 execution and costs, robustness suite, auto report. Emphasize the **50-stock sample limitation** and that this is a **research replication portfolio piece**, not proof of full-market alpha or live-trading readiness.

---

## 二、项目亮点（面试可主动提）

1. **完整工作流闭环**：数据下载 → 因子 → 检验 → 回测 → 稳健性 → PDF 报告，贴近策略复现岗日常任务  
2. **工程化**：模块化 `src/` + 脚本化 `scripts/` + `config.yaml` + pytest 覆盖关键逻辑（synthetic data）  
3. **严谨性**：t 日信号 / t+1 执行；`forward_return_1m` 仅用于检验、不参与选股；财务 +90 天滞后；报告披露 sample_mode 与偏差  
4. **可解释输出**：12 节自动报告（[`reports/strategy_report.pdf`](../reports/strategy_report.pdf)），含 IC 解读、换手口径、风险限制  
5. **稳健性**：持仓数 / 调仓频率 / 交易成本 / 市场环境多维度敏感性  
6. **诚实边界**：README 与报告均标注 50 股小样本，不包装成“全 A 股有效策略”

---

## 三、中文简历 Bullet（可直接粘贴）

**A股多因子选股策略复现项目｜Python, pandas, NumPy, statsmodels**

- 基于 AkShare/Tushare 公开数据搭建 A 股多因子选股**复现框架**，构建 EP/BP/ROE/LOW_DEBT/MOM_60_5/LOW_VOL_20/SIZE 七因子，完成 MAD 去极值、标准化、市值中性化与等权合成（当前 50 股小样本流程验证）。
- 搭建月度调仓回测：Top-N 等权、t 日信号 t+1 执行、买卖佣金/印花税/滑点、L1 换手率与基准比较，输出净值曲线与持仓记录。
- 完成 IC/Rank IC/分组收益/因子相关性与分年度表现分析；计算 Sharpe、最大回撤、信息比率；撰写 12 节策略复现 PDF 报告。
- 模块化代码 + pytest 单测 + 自动生成报告，强调数据局限与样本外不可外推，适合量化研究助理/策略复现岗作品集。

---

## 四、英文简历 Bullet（可直接粘贴）

**A-Share Multi-Factor Equity Strategy Replication | Python, pandas, NumPy, statsmodels**

- Built a reproducible multi-factor equity research pipeline on public A-share data (seven factors: value, quality, momentum, low-vol, size) with MAD winsorization, z-score, size neutralization, and equal-weight score combination; validated on a **50-stock sample** for workflow demonstration.
- Implemented monthly Top-N equal-weight backtest with **t-day signal / t+1 execution**, transaction costs, L1 turnover, and benchmark comparison; exported NAV curves and holdings.
- Conducted IC, Rank IC, quantile returns, factor correlation, and yearly attribution; computed Sharpe, max drawdown, and information ratio; delivered an auto-generated PDF research report.
- Modular codebase with pytest; explicitly documents sample limitations—**not a full-universe or live-trading claim**.

---

## 五、GitHub / 作品集一句话

**中文**：基于 AkShare 的 A 股多因子选股**复现框架**（因子检验 + 月度调仓回测 + 稳健性 + 自动 PDF 报告），当前 50 股小样本验证 pipeline，模块化 Python + pytest。

**English**: Reproducible A-share multi-factor research pipeline (factor tests, monthly backtest, robustness, PDF report) on a 50-stock sample; modular Python with pytest.

---

## 六、面试讲解稿（中文 · 5 点 · 约 3–5 分钟）

### 1. 项目动机

模拟量化策略复现岗真实工作流：多因子选股覆盖数据处理、因子构建、回测、绩效评估和报告输出。

### 2. 策略逻辑

七因子 → MAD + z-score + 中性化 → IC/分组检验 → **等权**合成 → Top-N 等权 → 月末调仓、t+1 执行。

### 3. 技术实现

多层模块化架构 + yaml 配置 + pytest；`report_generator` 自动组装 12 节报告。

### 4. 风控意识

t/t+1 分离；`forward_return_1m` 仅检验；成本与 L1 换手；sample_mode 与幸存者偏差写入报告。

### 5. 项目局限

50 股小样本、公开数据、行业分类缺失、未模拟涨跌停；**不代表未来收益**。

---

## 七、Interview Script（English · ~3 min）

1. **Motivation**: Mirror a quant strategy replication workflow on public A-share data.  
2. **Strategy**: Seven factors, preprocessing, IC/quantile tests, equal-weight combination, Top-N monthly rebalance, t+1 execution.  
3. **Implementation**: Modular layers, YAML config, pytest, auto PDF report.  
4. **Risk controls**: No look-ahead; costs and turnover; documented 50-stock sample limit.  
5. **Limitations**: Not full-universe; research demo only, not investment advice.

---

## 八、高频 Q&A

### 8.1 数据相关

| 问题 | 回答要点 |
|------|----------|
| 数据从哪来？ | AkShare 优先，Tushare 可选（需 token），local_csv 缓存；见 `docs/DATA_SOURCE_NOTES.md` |
| 当前股票池多大？ | **sample_mode=true，50 只**，来自公开 A 股列表，**非**历史时点成分股 |
| 基准是什么？ | 沪深300（`config.yaml` → `data.benchmark`） |
| 财务数据如何避免未来函数？ | 有 `ann_date` 用公告日；否则报告期 + **90 天**保守滞后 |
| 行业数据问题？ | 公开接口 industry 多为 Unknown，**行业中性化运行时自动关闭** |
| 数据源挂了怎么办？ | AkShare 限流 + fallback；Tushare token；本地 parquet 缓存 |

### 8.2 因子相关

| 问题 | 回答要点 |
|------|----------|
| 有哪些因子？ | EP、BP、ROE、LOW_DEBT、MOM_60_5、LOW_VOL_20、SIZE；见 `docs/FACTOR_DEFINITION.md` |
| 为什么 MOM 用 t-60 到 t-5？ | 排除最近 5 日，降低短期反转对中期动量的干扰 |
| IC 和 Rank IC 区别？ | Pearson 线性 vs Spearman 秩相关；Rank IC 对极端值更稳健 |
| 中性化做了什么？ | 横截面 OLS 对行业哑变量 + log(市值) 回归取残差；行业不可用则仅市值或跳过行业 |
| **`forward_return_1m` 是什么？** | **从 t+1 执行日到下一调仓执行日的持有期收益**；**仅用于** IC、Rank IC、分组收益检验，**不参与**多因子打分和选股 |
| 图 6-4 Top 3 怎么选？ | 按 \|Rank IC IR\| 降序取前三因子 |

### 8.3 回测相关

| 问题 | 回答要点 |
|------|----------|
| **t 日信号、t+1 交易怎么理解？** | 月末 t 日收盘后算因子、生成目标权重；**下一交易日** t+1 按收盘价调仓，t 日不可用 t+1 价格 |
| Top-N 和权重？ | 默认 Top-10（可配置），**等权**；本次报告用等权合成，非 IC 加权 |
| 交易成本？ | 买/卖佣金、印花税、滑点，分方向计入（见 `config.yaml`） |
| **换手率口径？** | **L1**：`turnover = sum(|new_weight - old_weight|)`，**未除以 2**；完全换仓可 >100%；与文献中 `0.5×sum(|Δw|)` 不同；报告同时给单次平均与年化换手 |
| 如何避免未来函数？ | 信号日只用历史数据；t+1 执行；检验标签 `forward_return_1m` 与选股得分分离 |
| 稳健性测了什么？ | 持仓 5/10/20；月/双月/季；成本 5/10/20 bps；牛/熊/震荡 |

### 8.4 结果相关

| 问题 | 回答要点 |
|------|----------|
| 当前回测表现如何？ | 50 股小样本：年化约 7.16%、最大回撤约 -35%、Sharpe 约 0.33；**仅框架验证** |
| 能否说跑赢全市场？ | **不能**。小样本、非成分股池、未样本外验证 |
| 分年度稳定吗？ | 并非每年稳定跑赢基准；报告 §9.2 有分年表 |
| LOW_VOL / MOM 表现？ | 小样本中 LOW_VOL Rank IC 相对较好，MOM 负向可能含反转；**不宜过度解读** |
| 数字从哪引用？ | `results/tables/performance_summary.csv`（或同目录 parquet）、`results/tables/ic_summary.csv`、`reports/strategy_report.pdf` |
| pytest 测了什么？ | 因子边界、预处理、IC、相关矩阵对角线、t+1 回测、换手指标；**synthetic data** |

---

## 九、关键概念详解（口述版）

### forward_return_1m

单因子检验标签：从**本次调仓的执行日（t+1）**到**下次调仓的执行日**的持有期收益率。  
用途：计算 IC、Rank IC、分组收益。**不参与** `multi_factor_score` 合成，避免标签泄漏到选股。

### t 日信号、t+1 日交易

- **t 日（信号日）**：月末最后一个交易日，用截至 t 日已知信息计算因子、预处理、合成得分、确定 Top-N。  
- **t+1 日（执行日）**：下一交易日按收盘价调仓；回测收益从执行日开始计。  
- 配置项：`backtest.signal_timing = use_t_day_signal_execute_t_plus_1`

### 换手率（L1 口径）

- 每次调仓：`turnover = Σ|w_new - w_old|`，**不除以 2**  
- `average_turnover`：各次调仓算术平均（如 59% 表示单次调仓权重变化强度）  
- `annualized_turnover`：`sum(turnover) / (n_trading_days/252)`，用于不同频率对比  
- 与部分研报 `0.5×Σ|Δw|` 不同，面试时应主动说明口径

---

## 十、绩效数字引用模板（务必注明样本范围）

> ⚠️ **当前本地结果为 sample_mode 50 股小样本，不可作为全 A 股策略有效性结论。**

| 指标 | 当前本地值（50 股 sample） | 全量回测后填写 |
|------|---------------------------|----------------|
| 回测区间 | 2018-01-02 ~ 2026-06-24 | |
| 股票池规模 | **50 只（sample_mode）** | 300+ / 成分股 |
| 策略年化收益 | 7.16% | |
| 基准年化收益 | 2.30% | |
| 超额年化 | 4.87% | |
| 最大回撤 | -35.35% | |
| Sharpe | 0.33 | |
| 信息比率 | 0.33 | |
| 单次调仓换手 | 59.01% | |

**面试怎么说（诚实版）**：  
「仓库里是完整 pipeline，当前配置为 50 股小样本做流程验证。数字说明框架能产出 IC、净值和 PDF 报告；**正式结论需要关闭 sample_mode、扩大股票池后重跑**。」

---

## 十一、项目不足（面试主动承认）

1. **样本小**：50 股，不能代表全 A 股  
2. **股票池**：非历史时点成分股，幸存者偏差 + 样本选择偏差  
3. **行业数据**：公开接口不稳定，行业中性化未启用  
4. **数据质量**：AkShare/Tushare 字段缺失、接口变更风险  
5. **回测简化**：未模拟涨跌停、停牌冲击、真实成交  
6. **合成方式**：等权合成，未做样本外与 ML 扩展  
7. **容量**：SIZE 暴露下小市值流动性约束未建模  

---

## 十二、后续改进（面试展示成长空间）

1. 关闭 `sample_mode`，扩展至 300+ 或真实指数成分股时点池  
2. 接入 Wind / 聚源等专业数据库，完善行业与财务公告日  
3. Barra 风格因子或风险模型约束；行业/风格暴露监控  
4. 组合优化（均值-方差、风险平价）替代简单 Top-N  
5. 样本外滚动回测、paper trading  
6. IC 加权 / 动态因子权重与更严格过拟合控制  

---

## 十三、STAR 行为面试示例（可选）

**Situation**：需要展示完整量化研究能力，但仅有免费公开数据。  
**Task**：在有限数据下复现多因子选股框架，输出可审查的代码与报告。  
**Action**：调研数据源 → 模块化 pipeline → pytest → 自动 PDF 报告 → **明确标注 50 股 sample 局限**。  
**Result**：可一键复现的 GitHub 项目；面试官可对照 `scripts/` 与 `reports/strategy_report.pdf`。

---

## 十四、现场演示顺序（5–8 分钟）

1. **README.md** — 30 秒：sample_mode 声明 + 项目结构  
2. **`docs/FACTOR_DEFINITION.md`** — 1 分钟：七因子公式  
3. **`config.yaml`** — 30 秒：sample_mode、Top-N、成本、t+1  
4. **`reports/strategy_report.pdf`** — 2 分钟：IC 解读 + 绩效 + **§11 风险限制**  
5. **`results/tables/ic_summary.csv`**（或 `results/tables/` 下 IC 汇总表）— 单因子检验（强调小样本）  
6. **`python -m pytest -v`**（可选）— 工程化  

**推荐命令（演示前，含稳健性）：**

```bash
python scripts/generate_report_assets.py --config config.yaml --skip-download
python -m pytest -v
```

若 `results/tables/robustness_*.csv` 已存在、仅需刷新报告：

```bash
python scripts/generate_report_assets.py --config config.yaml --report-only
python -m pytest -v
```

---

## 十五、上传 GitHub 前检查清单

- [ ] `.env` 未提交  
- [ ] README / 报告未写“全 A 股有效”“实盘可盈利”  
- [ ] 已说明 **sample_mode 50 股**  
- [ ] `reports/strategy_report.pdf` 已生成且含风险与限制  
- [ ] `python -m pytest -v` 通过  
- [ ] 大体积 `data/raw/` 可选不上传，README 说明 `download_data.py`  

---

## 十六、与 spec 对齐的面试讲法（精简备份）

1. **动机**：策略复现岗工作流。  
2. **策略**：七因子 → 预处理 → IC/分组 → 等权合成 → Top-N 月度回测。  
3. **实现**：模块化 + yaml + pytest + 自动报告。  
4. **风控**：t/t+1、forward_return 仅检验、成本换手、sample_mode 披露。  
5. **局限**：小样本、公开数据、偏差；不代表未来收益。

---

*最后更新：与 `README.md`、`reports/strategy_report.pdf` 互为补充。数字以本地 pipeline 最新输出为准。*
