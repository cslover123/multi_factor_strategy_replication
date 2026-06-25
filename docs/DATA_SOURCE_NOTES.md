# 数据源调研说明 (DATA_SOURCE_NOTES)

> 调研日期：2026-06-24  
> 官方文档：  
> - AkShare: https://akshare.akfamily.xyz/  
> - Tushare Pro: https://tushare.pro/document/2  

本项目默认 **AkShare 优先**；若 `.env` 中配置了 `TUSHARE_TOKEN` 且积分满足要求，则启用 Tushare 作为补充/fallback。

---

## 1. 数据源优先级与策略

| 优先级 | 数据源 | 适用场景 | Token |
|--------|--------|----------|-------|
| 1 | AkShare | 默认主数据源，免费、无需注册 | 无 |
| 2 | Tushare Pro | 日频估值、财务公告日、交易日历、停复牌 | `TUSHARE_TOKEN` |
| 3 | local_csv | 离线缓存 / 手工补充 | 无 |

**Fallback 原则：**

- 无 Tushare token → 仅 AkShare + 本地缓存，不中断运行。
- AkShare 某字段历史不稳定 → 保留字段为 `NaN`，文档与日志说明；有 token 时用 Tushare 补齐。
- 全市场批量下载较慢 → 先小样本验证，再分批缓存到 `data/raw/`。

---

## 2. AkShare 接口调研

### 2.1 A 股股票列表

| 项目 | 内容 |
|------|------|
| **接口** | `ak.stock_info_a_code_name()` |
| **官方文档** | https://akshare.akfamily.xyz/data/stock/stock.html （股票列表-A股） |
| **返回字段** | `code`, `name` |
| **映射** | `code` → `ticker`, `name` → `name` |
| **缺失字段** | `exchange`, `list_date` **不在此接口** |
| **替代方案** | 上市日期：`stock_info_sh_name_code` / `stock_info_sz_name_code`（分交易所）；或 Tushare `stock_basic.list_date` |
| **优点** | 免费、一次拉全市场、无需 token |
| **限制** | 无行业、无上市日期；北交所/科创板均含，需后续清洗 |

**补充接口（上市日期）：**

- `ak.stock_info_sh_name_code(symbol="主板A股")` → 证券代码、证券简称、上市日期
- `ak.stock_info_sz_name_code(symbol="A股列表")` → 同上

### 2.2 A 股日行情（OHLCV）

> **更新 2026-06-25**：实测东财 `stock_zh_a_hist` 频繁出现  
> `Connection aborted / RemoteDisconnected('Remote end closed connection without response')`。  
> 本项目已实现 **多接口 fallback**，Phase 1 通过标准：**每个测试 ticker 至少一个日行情接口成功**。

| 优先级 | 接口 | 数据源 | 复权 | 说明 |
|--------|------|--------|------|------|
| 1 | `stock_zh_a_hist` | 东方财富 | qfq/空/hfq | 官方主接口；当前环境易断连 |
| 2 | `stock_zh_a_daily` | 新浪 | qfq/空 | **当前稳定 fallback**；symbol 需 `sh/sz` 前缀 |
| 3 | `stock_zh_a_hist_tx` | 腾讯 | qfq/空 | 稳定；**无 volume**，用 amount 判断可交易 |
| — | `stock_zh_a_hist_min_em` | 东财 | — | **分钟线**，仅记录在 check 脚本，不用于日频 pipeline |

**Fallback 顺序（代码 `DAILY_PRICE_FETCH_CHAIN`）：**

1. 东财 qfq → 新浪 qfq → 腾讯 qfq  
2. 若 qfq 全失败 → 东财不复权 → 新浪不复权 → 腾讯不复权（并 `warning` 记录）

**标准输出字段：** `trade_date, ticker, open, high, low, close, adj_close, volume, amount, daily_return, is_tradable`

| 项目 | 内容 |
|------|------|
| **主接口** | `ak.stock_zh_a_hist(symbol, period="daily", adjust="qfq")` |
| **Fallback 1** | `ak.stock_zh_a_daily(symbol="sh600519", adjust="qfq")` |
| **Fallback 2** | `ak.stock_zh_a_hist_tx(symbol="sh600519", adjust="qfq")` |
| **映射** | 见 [字段映射表](#5-字段映射表)；新浪/腾讯英文字段在 `data_source_akshare.py` 内转换 |
| **单位** | 成交量：**手**（东财/新浪）；成交额：**元** |
| **限制** | 腾讯无 volume；东财限流时需降级新浪/腾讯 |

**Fallback：** 见上表；`scripts/check_data_sources.py` 会 **逐个接口** 打印 PASS/FAIL。

### 2.3 指数行情（沪深300等）

| 项目 | 内容 |
|------|------|
| **主接口** | `ak.index_zh_a_hist(symbol="000300", period="daily", start_date, end_date)` |
| **官方文档** | https://akshare.akfamily.xyz/data/index/index.html |
| **返回字段** | 日期、开盘、收盘、最高、最低、成交量、成交额、振幅、涨跌幅、涨跌额、换手率 |
| **映射** | → `benchmark_df` |
| **优点** | 东财指数，支持日/周/月；沪深300 代码 `000300`（无需市场前缀） |
| **限制** | 部分旧版本曾报 `stock_zh_a_hist` 误用于指数；本项目统一用 `index_zh_a_hist` |

**Fallback：**

- `ak.stock_zh_index_daily(symbol="sh000300")`（新浪，字段为英文 date/open/close/high/low/volume/amount）
- Tushare `index_daily(ts_code='000300.SH')`（需 token，2000 积分）

### 2.4 估值指标（PE/PB/市值）

| 项目 | 内容 |
|------|------|
| **历史日频接口** | `ak.stock_value_em(symbol="000001")` |
| **官方文档** | https://akshare.akfamily.xyz/data/stock/stock.html （个股估值） |
| **返回字段** | 数据日期、当日收盘价、当日涨跌幅、总市值、流通市值、总股本、流通股本、PE(TTM)、PE(静)、市净率、PEG值、市现率、市销率 |
| **映射** | PE(TTM)→`pe_ttm`, 市净率→`pb`, 总市值→`total_mv`, 流通市值→`circ_mv` |
| **优点** | **单股历史日频** PE/PB/市值，适合 EP/BP/SIZE 因子 |
| **限制** | 按股循环，全市场慢；起始日期因上市而异；无 `ann_date` |

**实时截面（非历史）：**

- `ak.stock_zh_a_spot_em()` → 含 市盈率-动态、市净率、总市值、流通市值（**仅当前时点**）

**Fallback：** Tushare `daily_basic`（全市场日频，需 2000 积分）。

### 2.5 财务指标（ROE、资产负债率、净利润、净资产）

| 接口 | 字段 | 频率 | 说明 |
|------|------|------|------|
| `stock_financial_analysis_indicator(symbol, start_year)` | 净资产收益率(%)、资产负债率(%)、扣除非经常性损益后的净利润(元)、总资产(元) 等 | 报告期（季/年） | 新浪；**无公告日** |
| `stock_financial_analysis_indicator_em(symbol, indicator="按报告期")` | ROEJQ、ZCFZL(资产负债率)、PARENTNETPROFIT、BPS 等 | 报告期 | 东财；字段更规范 |
| `stock_financial_abstract(symbol)` | 归母净利润、净利润、每股净资产 等 | 报告期 | 新浪宽表，需 pivot |

| 映射目标 | AkShare 来源 | 备注 |
|----------|--------------|------|
| `roe` | 净资产收益率(%) / ROEJQ | 报告期 |
| `debt_to_assets` | 资产负债率(%) / ZCFZL | 需 /100 若为百分比 |
| `net_profit` | 扣除非经常性损益后的净利润 / PARENTNETPROFIT | 报告期 |
| `book_value` | 每股净资产 × 总股本，或 `stock_financial_report_sina` 资产负债表 | **无直接日频净资产** |

**披露滞后处理（保守假设）：**

- AkShare 财务接口多数 **无 `ann_date`** → 报告期 `end_date` + **90 自然日** 后才可用于交易信号。
- 有 Tushare token 时优先用 `fina_indicator.ann_date` 对齐。

### 2.6 行业分类

> **更新 2026-06-25**：`stock_individual_info_em` 与东财板块接口均可能因网络/限流失败。  
> 失败时写入 `industry="Unknown"`，并自动关闭 **行业中性化**（见 `data/processed/industry_meta.json`）。

| 优先级 | 接口 | 说明 | 限制 |
|--------|------|------|------|
| 1 | `stock_individual_info_em(symbol)` | 单股行业（东财） | 易断连；冒烟测试优先 |
| 2 | `stock_individual_basic_info_xq(symbol)` | 雪球个股信息 | 备选 |
| 3 | `stock_board_industry_name_em` + `stock_board_industry_cons_em` | 全市场板块映射 | 慢，适合批量缓存 |
| fallback | 常量 `Unknown` | 占位行业 | 触发关闭 `neutralize_industry` |

**推荐实现：**

- 冒烟/小样本：`get_industry_data(tickers=[...])` 逐股 fallback。
- 全市场：板块成分映射一次性缓存。
- Tushare：`stock_basic.industry`（静态，需 token）。

### 2.7 交易日历

| 接口 | 说明 |
|------|------|
| `ak.tool_trade_date_hist_sina()` | 新浪财经历史交易日；返回 `trade_date` 列 |
| **Fallback** | 从 `stock_zh_a_hist` / 指数行情的 `trade_date` 去重推导 |
| **Tushare** | `trade_cal`（2000 积分，含 `is_open`, `pretrade_date`） |

---

## 3. Tushare Pro 接口调研

> 注册：https://tushare.pro/register  
> 积分说明：https://tushare.pro/document/1?doc_id=13  

### 3.1 接口可用性与积分要求

| 接口 | 功能 | 积分要求 | 关键输出字段 |
|------|------|----------|--------------|
| `stock_basic` | 股票列表 | 2000+（文档写 2000 起） | ts_code, symbol, name, area, **industry**, list_date, list_status |
| `trade_cal` | 交易日历 | 2000 | exchange, cal_date, is_open, pretrade_date |
| `daily` | 未复权日线 | 基础（120+） | ts_code, trade_date, open, high, low, close, vol(手), amount(千元) |
| `pro_bar` | 复权行情 | 基础+ | 同 daily + adj=qfq/hfq；**仅 SDK，非 HTTP** |
| `daily_basic` | 每日估值 | **2000** | **pe_ttm, pb, total_mv, circ_mv**（万元） |
| `fina_indicator` | 财务指标 | **2000** | **roe, debt_to_assets, ann_date, end_date**；每次最多 100 条 |
| `index_daily` | 指数日线 | 2000 | ts_code, trade_date, open, high, low, close, pct_chg |
| `suspend_d` | 停复牌 | 2000 | ts_code, trade_date, suspend_type |
| `stk_limit` | 涨跌停价 | **2000** | ts_code, trade_date, up_limit, down_limit |

**注意：**

- `daily.amount` 单位为 **千元**；`daily_basic.total_mv/circ_mv` 为 **万元** → 入库需统一为 **元**。
- `fina_indicator` 单次最多 100 条，需按 `ts_code` + 日期循环。
- 无 token 或积分不足时，适配器应 `warn` 并返回空 DataFrame，不抛致命错误。

### 3.2 沪深300 代码对照

| 来源 | 代码 |
|------|------|
| AkShare `index_zh_a_hist` | `000300` |
| AkShare 新浪指数 | `sh000300` |
| Tushare | `000300.SH` 或文档示例 `399300.SZ`（以 `index_basic` 为准，项目 config 提供 candidates） |

---

## 4. 字段可用性汇总

| 标准字段 | AkShare | Tushare | 备注 |
|----------|---------|---------|------|
| trade_date | ✅ | ✅ | |
| ticker | ✅ | ✅ | Tushare 需从 ts_code 解析 |
| open/high/low/close | ✅ | ✅ | |
| adj_close (qfq) | ✅ stock_zh_a_hist | ✅ pro_bar | |
| volume/amount | ✅ | ✅ | 注意单位换算 |
| daily_return | 计算 | 计算 | |
| is_tradable | 推导 | suspend_d 辅助 | |
| pe_ttm | ✅ stock_value_em | ✅ daily_basic | AkShare 需逐股 |
| pb | ✅ | ✅ | |
| roe | ✅ 报告期 | ✅ fina_indicator | 需披露滞后 |
| debt_to_assets | ✅ 报告期 | ✅ | |
| net_profit | ✅ 报告期 | 需 income 表 | |
| book_value | ⚠️ 间接 | balancesheet | 非日频 |
| total_mv / circ_mv | ✅ stock_value_em | ✅ daily_basic | |
| industry | ⚠️ 板块映射 | ✅ stock_basic | 静态 |
| benchmark | ✅ index_zh_a_hist | ✅ index_daily | |

**图例：** ✅ 可直接获取 | ⚠️ 需替代方案或间接计算

---

## 5. 字段映射表

### 5.1 price_df（AkShare `stock_zh_a_hist`）

| 原始字段 | 标准字段 | 转换 |
|----------|----------|------|
| 日期 | trade_date | `pd.to_datetime` |
| 股票代码 | ticker | `str.zfill(6)` |
| 开盘 | open | float |
| 最高 | high | float |
| 最低 | low | float |
| 收盘 | close | float |
| 收盘 (qfq) | adj_close | adjust="qfq" 时 close 即 adj_close |
| 成交量 | volume | float，单位：手 |
| 成交额 | amount | float，单位：元 |
| — | daily_return | `adj_close.groupby(ticker).pct_change()` |
| — | is_tradable | volume>0 且 close 非空 |

### 5.2 fundamental_df（AkShare `stock_value_em`）

| 原始字段 | 标准字段 |
|----------|----------|
| 数据日期 | trade_date |
| PE(TTM) | pe_ttm |
| 市净率 | pb |
| 总市值 | total_mv |
| 流通市值 | circ_mv |

### 5.3 fundamental_df（AkShare 财务 `stock_financial_analysis_indicator`）

| 原始字段 | 标准字段 |
|----------|----------|
| 日期 | available_date（报告期，+90天滞后） |
| 净资产收益率(%) | roe |
| 资产负债率(%) | debt_to_assets（/100 若 >1） |
| 扣除非经常性损益后的净利润(元) | net_profit |

### 5.4 benchmark_df（AkShare `index_zh_a_hist`）

| 原始字段 | 标准字段 |
|----------|----------|
| 日期 | trade_date |
| — | benchmark_code（来自 config） |
| 收盘 | close |
| — | daily_return | pct_change |

### 5.5 Tushare 单位换算

```python
# daily.amount: 千元 → 元
amount_yuan = amount * 1000

# daily_basic.total_mv / circ_mv: 万元 → 元
total_mv_yuan = total_mv * 10000
```

---

## 6. 已知数据局限（须在报告中说明）

1. **幸存者偏差**：使用当前全 A 列表回测历史，未使用历史时点成分股/退市股完整清单。
2. **财务披露滞后**：AkShare 多数财务接口无公告日，采用报告期 +90 天保守假设。
3. **估值历史**：`stock_value_em` 覆盖深度因个股而异，早期缺失较多。
4. **行业分类**：东财板块行业与申万/证监会分类不一致；Tushare industry 为静态字段。
5. **停牌/涨跌停**：AkShare 无统一历史停复牌接口；基础版用 volume=0 近似；进阶用 Tushare `suspend_d`/`stk_limit`。
6. **接口稳定性**：AkShare 依赖第三方网页，接口可能变更；需 pin 版本并做 `check_data_sources.py` 冒烟测试。
7. **速率限制**：全市场逐股下载耗时长，务必启用 `local_cache`。

---

## 7. 冒烟测试

运行：

```bash
python scripts/check_data_sources.py
python scripts/check_data_sources.py --tickers 000001 600519 000300
```

测试股票默认：`000001`（平安银行）、`600519`（贵州茅台）、`000300`（沪深300 指数）。

输出：`results/logs/data_source_check_*.json` 与各接口 sample 预览。

---

## 8. 参考链接

- AkShare GitHub: https://github.com/akfamily/akshare
- AkShare 股票数据: https://akshare.akfamily.xyz/data/stock/stock.html
- AkShare 指数数据: https://akshare.akfamily.xyz/data/index/index.html
- Tushare 股票列表: https://tushare.pro/document/2?doc_id=25
- Tushare 日线行情: https://tushare.pro/document/2?doc_id=27
- Tushare 每日指标: https://tushare.pro/document/2?doc_id=32
- Tushare 财务指标: https://tushare.pro/document/2?doc_id=79
- Tushare 指数日线: https://tushare.pro/document/2?doc_id=95
- Tushare 交易日历: https://tushare.pro/document/2?doc_id=26
- Tushare 停复牌: https://tushare.pro/document/2?doc_id=214
- Tushare 涨跌停: https://tushare.pro/document/2?doc_id=183
