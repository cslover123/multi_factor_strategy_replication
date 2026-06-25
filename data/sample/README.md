# Sample data

本目录可用于存放 **脱敏小样本** CSV/Parquet，便于他人快速 smoke test（可选）。

默认流程仍建议运行：

```bash
python scripts/download_data.py --config config.yaml --max-tickers 10
```

不要将含 token 或大体积 raw 数据提交到 GitHub。
