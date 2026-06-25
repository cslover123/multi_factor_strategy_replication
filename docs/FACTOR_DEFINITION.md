# 因子定义说明 (FACTOR_DEFINITION)

> 本项目在调仓信号日构建横截面因子，所有计算仅使用 `trade_date` 当日及以前可获得的数据。

## 因子一览

| 因子 | 公式 | 数据来源 | 方向 | 说明 |
|------|------|----------|------|------|
| **EP** | `1 / pe_ttm` | fundamental (daily) | 越高越好 | pe_ttm ≤ 0 或缺失 → NaN |
| **BP** | `1 / pb` | fundamental (daily) | 越高越好 | pb ≤ 0 或缺失 → NaN |
| **ROE** | `roe` | fundamental (报告期 asof) | 越高越好 | 质量因子 |
| **LOW_DEBT** | `- debt_to_assets` | fundamental (报告期 asof) | 越高越好 | 低杠杆 |
| **MOM_60_5** | `adj_close(t-5)/adj_close(t-60) - 1` | price (按 ticker) | 越高越好 | 排除近 5 日，降低短期反转 |
| **LOW_VOL_20** | `- rolling_std(daily_return, 20)` | price (按 ticker) | 越高越好 | 低波动 |
| **SIZE** | `- log(total_mv)` | fundamental (daily) | 越高越好 | 偏小市值；total_mv 缺失 → NaN |

## forward_return_1m

- **用途**：仅用于因子检验（IC、分组收益），**不得**参与因子构建或综合打分。
- **定义**：信号日收盘价至下一调仓周期信号日收盘价的收益率。
- **实现**：`factor_engine.compute_forward_return_1m`

## 财务数据对齐

- 有 `ann_date`（Tushare）时：以 `available_date = ann_date` 对齐。
- 无公告日时（AkShare）：`available_date = report_date + 90 天`（保守假设，见 config `financial_lag_days`）。

## 预处理流程

见 `src/factor_preprocess.py`：

1. 缺失值：行业 median → 全市场 median
2. MAD 去极值（默认 n=3）
3. 横截面 z-score
4. 行业 + 市值 OLS 中性化（可选）
5. 中性化后再次 z-score

## 多因子合成

| 方法 | 函数 | 说明 |
|------|------|------|
| 等权 | `equal_weight_score` | 各可用因子简单平均（默认） |
| 滚动 IC 加权 | `rolling_ic_weight_score` | 过去 12 个月 Rank IC 均值加权；历史不足时回退等权 |

配置项：`config.yaml` → `factors.factor_combine_method`
