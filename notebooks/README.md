# Notebooks（探索性分析）

本目录提供 **可选** Jupyter Notebook，用于交互式查看 pipeline 产出。  
**主流程请以 `scripts/` + `src/` 为准**（可复现、可 pytest、适合 GitHub）。

| Notebook | 对应脚本 | 说明 |
|----------|----------|------|
| `01_data_exploration.ipynb` | `check_data_sources.py`, `download_data.py` | 数据源与缓存概览 |
| `02_factor_construction.ipynb` | `run_factor_test.py`（因子构建部分） | 因子截面与预处理 |
| `03_factor_testing.ipynb` | `run_factor_test.py` | IC / 分组收益 |
| `04_backtest_analysis.ipynb` | `run_backtest.py` | 净值、回撤、换手 |
| `05_robustness_analysis.ipynb` | `run_robustness.py` | 稳健性表格 |

运行前请先执行：

```bash
pip install jupyter
python scripts/download_data.py --config config.yaml --max-tickers 50
```
