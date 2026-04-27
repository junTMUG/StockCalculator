# StockCalculator

日本株スクリーニング・売買シミュレーションツール

Yahoo Finance API（curl_cffi による Chrome TLS フィンガープリント偽装）を使用して、条件に合う銘柄を効率的に絞り込む。

---

## スクリプト構成

| スクリプト | 役割 |
|---|---|
| `scrape_raw.py` | 全銘柄の生データを取得し `raw_stocks.json` に保存 |
| `scrape_historical.py` | 指定日時点の近似データを取得し `raw_stocks_YYYY*.json` に保存 |
| `fetch_roe.py` | フィルタ候補銘柄のみ ROE を取得して `raw_stocks.json` を更新 |
| `filter_stocks.py` | 保存済み JSON をフィルタ・ソートして `filtered_results.csv` を出力 |
| `calc_returns.py` | 買い・売りシミュレーションと 2026 年版買いリストを出力 |

---

## ワークフロー

```
1. スクレイピング（約30分、再実行不要）
   python scrape_raw.py            → raw_stocks.json

2. ROE取得（フィルタ候補のみ、数分）
   python fetch_roe.py             → raw_stocks.json を更新

3. フィルタ実行（数秒）
   python filter_stocks.py         → filtered_results.csv

4. 売買シミュレーション
   python calc_returns.py          → returns_simulation.csv
                                      buy_list_2026.csv
```

歴史データを使う場合:
```
python scrape_historical.py        → raw_stocks_2025apr.json
# filter_stocks.py の INPUT_FILE を変更して実行
```

---

## スクリーニング条件（filter_stocks.py）

| 条件 | デフォルト値 | 変数名 |
|---|---|---|
| 時価総額 | ≤ 100億円 | `MAX_MARKET_CAP_OKU` |
| PER | ≤ 15倍 | `MAX_PER` |
| 純利益連続成長 | ≥ 3期 | `MIN_NET_GROWTH` |
| 売上連続成長 | ≥ 3期 | `MIN_REV_GROWTH` |
| 52週株価レンジ | ≤ 30% | `MAX_PRICE_RANGE_RATIO` |
| 配当性向 | ≤ 60% | `MAX_PAYOUT_RATIO` |
| ROE | ≥ 10% | `MIN_ROE` |

条件はすべてファイル先頭の変数を変更するだけで調整可能。

---

## シミュレーション条件（calc_returns.py）

- **買い日**: 2025年4月14日（第2月曜）の日中平均（高値＋安値）÷ 2
- **売り日**: 2026年4月13日（第2月曜）の日中平均
- **2026年版買いリスト**: 2026年4月24日の日中平均
- **単位取引株数**: 100株
- **配当収入**: `配当利率（2026年現在）× 買値 × 100株` で近似

---

## 依存ライブラリ

```bash
pip install curl_cffi
```

---

## データソース

Yahoo Finance API（非公式）
- `https://query2.finance.yahoo.com/v10/finance/quoteSummary/{ticker}`
- `https://query2.finance.yahoo.com/v8/finance/chart/{ticker}`
