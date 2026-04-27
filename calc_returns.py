#!/usr/bin/env python3
"""
各銘柄の売買益と配当を計算する
買い: 2025年4月第2月曜日 (2025-04-14) の日中平均 (high+low)/2
売り: 2026年4月第2月曜日 (2026-04-13) の日中平均 (high+low)/2
"""
import csv
import time
import sys
import io
import threading
from datetime import datetime, timezone

import curl_cffi.requests as cfreq

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

BUY_DATE     = "2025-04-14"   # 第2月曜
SELL_DATE    = "2026-04-13"   # 第2月曜
BUY2026_DATE = "2026-04-24"   # 2026年版買いリスト基準日
BUY_TS       = 1744588800     # 2025-04-14 00:00 UTC
SELL_TS      = 1776038400     # 2026-04-13 00:00 UTC
BUY2026_TS   = 1776988800     # 2026-04-24 00:00 UTC
UNIT        = 100            # 単位取引株数 (多くの銘柄で100株)
INPUT_CSV   = "filtered_results.csv"
RAW_CURRENT = "raw_stocks.json"  # 配当利率はこちらから取得

BASE_URL_Q2 = "https://query2.finance.yahoo.com"
CRUMB_URL   = "https://query1.finance.yahoo.com/v1/test/getcrumb"

_request_lock      = threading.Lock()
_last_request_time = [0.0]


def throttle(delay=0.5):
    with _request_lock:
        now = time.monotonic()
        elapsed = now - _last_request_time[0]
        if elapsed < delay:
            time.sleep(delay - elapsed)
        _last_request_time[0] = time.monotonic()


class YFSession:
    def __init__(self):
        self.session = cfreq.Session(impersonate='chrome124')
        self.crumb   = None
        self._init()

    def _init(self):
        try:
            self.session.get('https://fc.yahoo.com', timeout=15, allow_redirects=True)
            time.sleep(0.5)
            r = self.session.get(CRUMB_URL, timeout=15)
            if r.status_code == 200 and r.text and '<html>' not in r.text:
                self.crumb = r.text.strip()
            else:
                print(f"Crumb失敗: {r.status_code}", flush=True)
        except Exception as e:
            print(f"Session初期化エラー: {e}", flush=True)

    def get(self, url, params=None, timeout=15):
        if not self.crumb:
            return None
        if params is None:
            params = {}
        params['crumb'] = self.crumb
        throttle()
        try:
            r = self.session.get(url, params=params, timeout=timeout)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
        return None


def get_day_avg(session, ticker, target_ts, window_days=5):
    """指定日付近辺の最近傍取引日の日中平均 (high+low)/2 を返す"""
    chart_url = f"{BASE_URL_Q2}/v8/finance/chart/{ticker}"
    data = session.get(chart_url, params={
        'period1':  str(target_ts - window_days * 86400),
        'period2':  str(target_ts + window_days * 86400),
        'interval': '1d',
    })
    if not data:
        return None, None

    try:
        cr = data.get('chart', {}).get('result', [])
        if not cr:
            return None, None

        timestamps = cr[0].get('timestamp', [])
        quote      = cr[0].get('indicators', {}).get('quote', [{}])[0]
        highs      = quote.get('high',  [])
        lows       = quote.get('low',   [])

        best_idx, best_diff = None, float('inf')
        for i, ts in enumerate(timestamps):
            diff = abs(ts - target_ts)
            if diff < best_diff:
                best_diff = diff
                best_idx  = i

        if best_idx is None:
            return None, None

        h = highs[best_idx] if best_idx < len(highs) else None
        l = lows[best_idx]  if best_idx < len(lows)  else None
        actual_ts = timestamps[best_idx]

        if h and l:
            return round((h + l) / 2), actual_ts
    except Exception:
        pass
    return None, None


def get_dividends(session, ticker, from_ts, to_ts):
    """期間中の配当金合計と明細を返す (1株あたり円)"""
    chart_url = f"{BASE_URL_Q2}/v8/finance/chart/{ticker}"
    data = session.get(chart_url, params={
        'period1':  str(from_ts),
        'period2':  str(to_ts),
        'interval': '1mo',
        'events':   'div',
    })
    if not data:
        return 0.0, []

    try:
        cr = data.get('chart', {}).get('result', [])
        if not cr:
            return 0.0, []

        divs      = cr[0].get('events', {}).get('dividends', {})
        total     = 0.0
        div_list  = []
        for ts_str, info in divs.items():
            ts  = int(ts_str)
            amt = info.get('amount', 0) or 0
            total += amt
            div_list.append({
                'date':   datetime.fromtimestamp(ts, tz=timezone.utc).strftime('%Y-%m-%d'),
                'amount': amt,
            })
        return total, sorted(div_list, key=lambda x: x['date'])
    except Exception:
        pass
    return 0.0, []


def load_stocks(filepath):
    stocks = []
    with open(filepath, encoding='utf-8-sig') as f:
        for row in csv.DictReader(f):
            code = row.get('コード', '').strip()
            name = row.get('会社名', '').strip()
            if code:
                stocks.append({'code': code, 'name': name})
    return stocks


def load_current_data(filepath):
    """raw_stocks.json から銘柄コード→{dividend_yield, roe} の辞書を返す"""
    import json
    with open(filepath, encoding='utf-8') as f:
        data = json.load(f)
    return {s['code']: {'dividend_yield': s.get('dividend_yield'), 'roe': s.get('roe')}
            for s in data.get('stocks', [])}


def main():
    stocks       = load_stocks(INPUT_CSV)
    current_map  = load_current_data(RAW_CURRENT)

    print(f"対象銘柄: {len(stocks)}件", flush=True)
    print(f"買い: {BUY_DATE} (第2月曜) の日中平均", flush=True)
    print(f"売り: {SELL_DATE} (第2月曜) の日中平均", flush=True)
    print(f"単位取引株数: {UNIT}株", flush=True)
    print(f"配当利率: {RAW_CURRENT} の dividend_yield を使用\n", flush=True)

    session = YFSession()
    if not session.crumb:
        print("Crumb取得失敗")
        return

    results = []
    for s in stocks:
        code   = s['code']
        name   = s['name']
        ticker = f"{code}.T"
        print(f"  取得中: {code} {name}", flush=True)

        buy_price,  buy_actual_ts  = get_day_avg(session, ticker, BUY_TS)
        sell_price, sell_actual_ts = get_day_avg(session, ticker, SELL_TS)

        # 配当収入: dividend_yield × 買値 × 単位株数 (約1年保有)
        cur           = current_map.get(code, {})
        div_yield     = cur.get('dividend_yield')
        roe           = cur.get('roe')
        div_income    = round(div_yield * buy_price * UNIT) if (div_yield and buy_price) else 0
        div_yield_pct = f"{div_yield*100:.2f}%" if div_yield else 'N/A'
        roe_pct       = f"{roe*100:.1f}%"       if roe       else 'N/A'

        if buy_price and sell_price:
            capital_gain = (sell_price - buy_price) * UNIT
            total_return = capital_gain + div_income
            return_pct   = total_return / (buy_price * UNIT) * 100
        else:
            capital_gain = total_return = return_pct = None

        results.append({
            'code':          code,
            'name':          name,
            'buy_date':      datetime.fromtimestamp(buy_actual_ts,  tz=timezone.utc).strftime('%Y-%m-%d') if buy_actual_ts  else '—',
            'sell_date':     datetime.fromtimestamp(sell_actual_ts, tz=timezone.utc).strftime('%Y-%m-%d') if sell_actual_ts else '—',
            'buy_price':     buy_price,
            'sell_price':    sell_price,
            'capital_gain':  capital_gain,
            'div_yield_pct': div_yield_pct,
            'div_income':    div_income,
            'total_return':  total_return,
            'return_pct':    round(return_pct, 2) if return_pct is not None else None,
            'roe_pct':       roe_pct,
        })

    # ---- 表示 ----
    print("\n" + "=" * 158)
    print(f"■ 売買シミュレーション  買い:{BUY_DATE}  売り:{SELL_DATE}  単位:{UNIT}株")
    print(f"  ※配当収入 = 配当利率(2026年現在) × 買値 × {UNIT}株 で近似")
    print("=" * 158)
    print(f"{'コード':>6} {'会社名':<22} {'買い日':>12} {'買値':>7} {'売り日':>12} {'売値':>7}"
          f" {'売買益':>10} {'配当利率':>8} {'配当収入':>9} {'合計損益':>10} {'損益率':>7} {'ROE':>7}")
    print("-" * 158)

    sum_cap = sum_div = sum_tot = 0

    for r in results:
        if r['capital_gain'] is not None:
            cap_s  = f"{r['capital_gain']:+,.0f}円"
            div_s  = f"{r['div_income']:,.0f}円"
            tot_s  = f"{r['total_return']:+,.0f}円"
            pct_s  = f"{r['return_pct']:+.1f}%"
            sum_cap += r['capital_gain']
            sum_div += r['div_income'] or 0
            sum_tot += r['total_return']
        else:
            cap_s = div_s = tot_s = pct_s = 'データなし'

        buy_p  = f"{r['buy_price']:,}"  if r['buy_price']  else '—'
        sell_p = f"{r['sell_price']:,}" if r['sell_price'] else '—'

        print(f"{r['code']:>6} {str(r['name'])[:22]:<22} {r['buy_date']:>12} {buy_p:>7}円"
              f" {r['sell_date']:>12} {sell_p:>7}円"
              f" {cap_s:>10} {r['div_yield_pct']:>8} {div_s:>9} {tot_s:>10} {pct_s:>7} {r['roe_pct']:>7}")

    sum_buy  = sum(r['buy_price']  * UNIT for r in results if r['buy_price'])
    sum_sell = sum(r['sell_price'] * UNIT for r in results if r['sell_price'])

    print("-" * 158)
    print(f"{'合計':>6} {'':<22} {'':<12} {'買い総額':>7} {'':<12} {'売り総額':>7}"
          f" {sum_cap:>+,.0f}円 {'':>8} {sum_div:>,.0f}円 {sum_tot:>+,.0f}円")
    print(f"{'':>6} {'':<22} {'':<12} {sum_buy:>7,.0f}円 {'':<12} {sum_sell:>7,.0f}円")

    # ---- CSV保存 ----
    with open('returns_simulation.csv', 'w', encoding='utf-8-sig') as f:
        f.write("コード,会社名,買い日,買値(円),売り日,売値(円),単位株数,"
                "売買益(円),配当利率(%),配当収入(円),合計損益(円),損益率(%),ROE(%)\n")
        for r in results:
            f.write(f"{r['code']},{r['name']},{r['buy_date']},{r['buy_price'] or ''},"
                    f"{r['sell_date']},{r['sell_price'] or ''},{UNIT},"
                    f"{r['capital_gain'] or ''},{r['div_yield_pct']},"
                    f"{r['div_income'] or ''},{r['total_return'] or ''},{r['return_pct'] or ''},"
                    f"{r['roe_pct']}\n")

    print(f"\n結果: returns_simulation.csv に保存しました")

    # ========================================================
    # 2026年版 買いリスト (raw_stocks.json をフィルタして買値を取得)
    # ========================================================
    print_2026_buy_list(session, current_map)


def passes_filter(s):
    """filter_stocks.py と同じ条件 (2026年版: ROE >= 10% を含む)"""
    if not (0 < s.get('market_cap_oku', 0) <= 100):
        return False
    per = s.get('per')
    if not (per and 0 < per <= 15.0):
        return False
    if s.get('net_growth', 0) < 3:
        return False
    if s.get('rev_growth', 0) < 3:
        return False
    if s.get('is_flat') is False:
        return False
    payout = s.get('payout_ratio')
    if payout is not None and payout > 0.60:
        return False
    roe = s.get('roe')
    if roe is not None and roe < 0.10:
        return False
    return True


def print_2026_buy_list(session, current_map):
    import json

    with open(RAW_CURRENT, encoding='utf-8') as f:
        data = json.load(f)

    stocks_2026 = [s for s in data['stocks'] if passes_filter(s)]
    stocks_2026.sort(key=lambda x: x.get('per', 999) or 999)

    print("\n" + "=" * 110)
    print(f"■ 2026年版 買いリスト ({BUY2026_DATE} 買い、{UNIT}株)  — {len(stocks_2026)}銘柄")
    print("=" * 110)
    print(f"{'コード':>6} {'会社名':<24} {'PER':>5} {'時価総額':>9} {'買い日':>12} {'買値':>8} {'投資額':>12} {'配当利率':>8} {'ROE':>7}")
    print("-" * 120)

    buy_list_results = []
    for s in stocks_2026:
        code   = s['code']
        name   = s['name']
        ticker = f"{code}.T"

        buy_price, buy_ts = get_day_avg(session, ticker, BUY2026_TS)  # 2026-04-24

        roe           = s.get('roe')
        div_yield     = s.get('dividend_yield')
        div_yield_pct = f"{div_yield*100:.2f}%" if div_yield else 'N/A'
        roe_pct       = f"{roe*100:.1f}%"       if roe       else 'N/A'
        invest        = buy_price * UNIT if buy_price else None
        buy_date_str  = datetime.fromtimestamp(buy_ts, tz=timezone.utc).strftime('%Y-%m-%d') if buy_ts else '—'
        buy_p         = f"{buy_price:,}" if buy_price else '—'
        invest_s      = f"{invest:,.0f}円" if invest else '—'
        cap           = f"{s.get('market_cap_oku', 0):.1f}億"
        per_s         = f"{s.get('per', 0):.1f}"

        print(f"{code:>6} {str(name)[:24]:<24} {per_s:>5} {cap:>9} {buy_date_str:>12} {buy_p:>8}円 {invest_s:>12} {div_yield_pct:>8} {roe_pct:>7}")

        buy_list_results.append({
            'code': code, 'name': name,
            'buy_date': buy_date_str, 'buy_price': buy_price, 'invest': invest,
            'div_yield_pct': div_yield_pct, 'roe_pct': roe_pct,
        })

    total_invest = sum(r['invest'] for r in buy_list_results if r['invest'])
    print("-" * 120)
    print(f"{'買い総額':>6} {'':<24} {'':<5} {'':<9} {'':<12} {'':<9} {total_invest:>12,.0f}円")

    # CSV保存
    with open('buy_list_2026.csv', 'w', encoding='utf-8-sig') as f:
        f.write("コード,会社名,買い日,買値(円),単位株数,投資額(円),配当利率(%),ROE(%)\n")
        for r in buy_list_results:
            f.write(f"{r['code']},{r['name']},{r['buy_date']},{r['buy_price'] or ''},"
                    f"{UNIT},{r['invest'] or ''},{r['div_yield_pct']},{r['roe_pct']}\n")
    print(f"結果: buy_list_2026.csv に保存しました")


if __name__ == '__main__':
    main()
