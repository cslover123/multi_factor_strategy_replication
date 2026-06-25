# 回测规则说明 (BACKTEST_RULES)

## 1. 调仓与执行

| 项目 | 规则 |
|------|------|
| 信号日 `rebalance_date` | 每月最后一个交易日（可配置 `monthly` / `bi-monthly` / `quarterly`） |
| 执行日 `execution_date` | 信号日的 **下一个交易日**（t 日信号，t+1 日成交） |
| 信号数据 | 仅使用 `rebalance_date` 及以前的数据 |
| 执行价格 | 默认收盘价（`config.backtest.execution_price: close`） |

## 2. 组合构建

- Top N 按多因子综合得分选取（默认 N=50）
- 默认等权：`target_weight = 1 / 有效持仓数`
- 执行日不可交易的股票剔除，剩余权重重新归一化
- 不可交易判定：`is_tradable=False` 或 volume/amount 均为 0

## 3. 收益计算

- 持仓期：从 `execution_date` 到下一 `execution_date` 前一日
- 日收益：`sum(weight_i * daily_return_i)`，使用 `adj_close` 收益率
- 缺失收益：按 **0** 处理（保守假设，见报告说明）
- 策略 NAV 从 **首次 execution_date** 开始累计
- 基准：沪深300 同区间日收益

## 4. 交易成本

默认（单边）：

| 项目 | 费率 |
|------|------|
| 买入佣金 | 0.03% |
| 卖出佣金 | 0.03% |
| 印花税 | 0.05%（卖出） |
| 滑点 | 0.05% |

调仓日：

```
turnover = sum(|new_weight - old_weight|)
cost = buy_turnover * (buy_commission + slippage)
     + sell_turnover * (sell_commission + stamp_tax + slippage)
```

成本从当日期望组合收益中扣除。

## 5. 未模拟项（须在报告中说明）

- 涨跌停无法成交
- 停牌全日无成交
- 冲击成本与容量约束
- 分红税细节
- Exact 开盘价/收盘价成交差异

## 6. 模块对应

| 功能 | 模块 |
|------|------|
| Top N 选股 | `src/portfolio.py` |
| 回测主循环 | `src/backtester.py` |
| 绩效指标 | `src/metrics.py` |
| 运行入口 | `scripts/run_backtest.py` |
