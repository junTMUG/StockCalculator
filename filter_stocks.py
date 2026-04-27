#!/usr/bin/env python3
"""
raw_stocks.json からフィルタ・ソートして結果を出力する

フィルタ条件 (変数で調整可能):
  1. 時価総額 ≤ MAX_MARKET_CAP_OKU 億円
  2. PER ≤ MAX_PER 倍
  3. 純利益連続成長 ≥ MIN_NET_GROWTH 期 AND 売上連続成長 ≥ MIN_REV_GROWTH 期
  4. 52週レンジ ≤ MAX_PRICE_RANGE_RATIO (横ばい)
  5. 配当性向 ≤ MAX_PAYOUT_RATIO
"""
import json
import sys
import io

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

# ---- フィルタ条件 (ここを変えるだけ) ----
MAX_MARKET_CAP_OKU  = 100
MAX_PER             = 15.0
MIN_NET_GROWTH      = 3       # 純利益連続成長期数
MIN_REV_GROWTH      = 3       # 売上連続成長期数
MAX_PRICE_RANGE_RATIO = 0.30  # 52週レンジ上限 (None で無効化)
MAX_PAYOUT_RATIO    = 0.60    # None で無効化
MIN_ROE             = 0.10    # ROE下限 (None で無効化 / 歴史データはNoneを推奨)
TOP_N               = 100
SORT_BY             = 'per'   # 'per' | 'market_cap_oku' | 'net_growth' | 'rev_growth'
# INPUT_FILE          = 'raw_stocks_2025apr.json'  # 'raw_stocks.json' で現在データに切り替え
INPUT_FILE          = 'raw_stocks.json'
# -----------------------------------------

with open(INPUT_FILE, encoding='utf-8') as f:
    data = json.load(f)

stocks = data['stocks']
print(f"読み込み: {len(stocks)}件 (生成日時: {data.get('generated_at', '不明')})")
print(f"\nフィルタ条件:")
print(f"  1. 時価総額 ≤ {MAX_MARKET_CAP_OKU}億円")
print(f"  2. PER ≤ {MAX_PER}倍")
print(f"  3. 純利益連続成長 ≥ {MIN_NET_GROWTH}期 AND 売上連続成長 ≥ {MIN_REV_GROWTH}期")
print(f"  4. 52週レンジ ≤ {int(MAX_PRICE_RANGE_RATIO*100)}%" if MAX_PRICE_RANGE_RATIO else "  4. 52週レンジ: 無効")
print(f"  5. 配当性向 ≤ {int(MAX_PAYOUT_RATIO*100)}%" if MAX_PAYOUT_RATIO else "  5. 配当性向: 無効")
print(f"  6. ROE ≥ {int(MIN_ROE*100)}%" if MIN_ROE else "  6. ROE: 無効")


def passes(s):
    # 1. 時価総額
    cap = s.get('market_cap_oku', 0)
    if not (0 < cap <= MAX_MARKET_CAP_OKU):
        return False
    # 2. PER
    per = s.get('per')
    if not (per and 0 < per <= MAX_PER):
        return False
    # 3. 純利益・売上連続成長 (AND条件)
    if s.get('net_growth', 0) < MIN_NET_GROWTH:
        return False
    if s.get('rev_growth', 0) < MIN_REV_GROWTH:
        return False
    # 4. 横ばい (is_flat=False のみ除外、None=データなしは通す)
    if MAX_PRICE_RANGE_RATIO is not None and s.get('is_flat') is False:
        return False
    # 5. 配当性向
    payout = s.get('payout_ratio')
    if MAX_PAYOUT_RATIO is not None and payout is not None and payout > MAX_PAYOUT_RATIO:
        return False
    # 6. ROE (データがある場合のみ適用)
    roe = s.get('roe')
    if MIN_ROE is not None and roe is not None and roe < MIN_ROE:
        return False
    return True


filtered = [s for s in stocks if passes(s)]
print(f"\n通過: {len(filtered)}件")

filtered.sort(key=lambda x: x.get(SORT_BY, 999) or 999)
top = filtered[:TOP_N]

print("\n" + "="*135)
print(f"■ 条件に合う銘柄 TOP{TOP_N} ({SORT_BY}低い順)")
print("="*135)
print(f"{'順':>3} {'コード':>6} {'会社名':<24} {'時価総額':>9} {'PER':>5} {'配当利率':>8} {'配当性向':>8} "
      f"{'純成長':>6} {'売成長':>6} {'営成長':>6} {'52週レンジ':>10} {'横ばい'}")
print("-"*135)

for i, s in enumerate(top, 1):
    flat      = '○横ばい' if s.get('is_flat') else ('?' if s.get('is_flat') is None else '×変動')
    payout    = f"{s.get('payout_ratio',0)*100:.0f}%" if s.get('payout_ratio') is not None else 'N/A'
    div_yield = f"{s.get('dividend_yield',0)*100:.1f}%" if s.get('dividend_yield') is not None else 'N/A'
    cap       = f"{s.get('market_cap_oku',0):.1f}億"
    rng       = f"{s.get('range_ratio',0)*100:.0f}%" if s.get('range_ratio') is not None else 'N/A'
    name      = str(s.get('name', ''))[:24]
    per_str   = f"{s.get('per',0):.1f}"
    print(f"{i:>3} {s['code']:>6} {name:<24} {cap:>9} {per_str:>5} {div_yield:>8} {payout:>8}"
          f" {str(s.get('net_growth','?')):>6}期 {str(s.get('rev_growth','?')):>6}期"
          f" {str(s.get('op_growth','?')):>6}期 {rng:>10} {flat}")

# CSV出力
csv_path = 'filtered_results.csv'
with open(csv_path, 'w', encoding='utf-8-sig') as f:
    f.write("順位,コード,会社名,時価総額(億円),PER(倍),配当利率(%),配当性向(%),"
            "純利益連続成長期数,売上連続成長期数,営業利益連続成長期数,"
            "52週高値,52週安値,52週レンジ(%),横ばい判定\n")
    for i, s in enumerate(top, 1):
        flat      = '○横ばい' if s.get('is_flat') else ('?' if s.get('is_flat') is None else '×変動大')
        payout    = f"{s.get('payout_ratio',0)*100:.1f}" if s.get('payout_ratio') is not None else ''
        div_yield = f"{s.get('dividend_yield',0)*100:.2f}" if s.get('dividend_yield') is not None else ''
        rng       = f"{s.get('range_ratio',0)*100:.1f}" if s.get('range_ratio') is not None else ''
        name      = str(s.get('name', '')).replace(',', '、')
        f.write(f"{i},{s['code']},{name},{s.get('market_cap_oku',0):.1f},{s.get('per',0):.1f},"
                f"{div_yield},{payout},{s.get('net_growth','')},{s.get('rev_growth','')},"
                f"{s.get('op_growth','')},{s.get('year_high','')},{s.get('year_low','')},"
                f"{rng},{flat}\n")

print(f"\n結果: {csv_path} に保存しました ({len(top)}件)")
