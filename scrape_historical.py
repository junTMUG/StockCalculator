#!/usr/bin/env python3
"""
日本株 歴史的データスクレイピング - 2025年4月1日時点の近似データを取得
出力フォーマットは raw_stocks.json と同じ → filter_stocks.py をそのまま使える

近似の内容:
  - 時価総額: 2025年4月株価 × 現在の発行済株数
  - PER: 2025年4月株価 ÷ (直近期純利益 / 発行済株数)
  - 52週レンジ: 2024年4月〜2025年4月の範囲
  - 財務データ: 2025年4月より前に終了した決算期のみ
  - 配当利率: 取得不可のため N/A (null)
  - 配当性向: 現在値を近似として使用
"""
import json
import time
import sys
import io
import re
import threading
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed

import curl_cffi.requests as cfreq

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

# ---- 歴史的データの対象日 ----
HIST_LABEL       = "2025-04-01"
HIST_TIMESTAMP   = 1743465600   # 2025-04-01 00:00:00 UTC
RANGE_START      = 1711929600   # 2024-04-01 00:00:00 UTC (52週前)
OUTPUT_FILE      = "raw_stocks_2025apr.json"
# --------------------------------

MAX_WORKERS    = 5
REQUEST_DELAY  = 0.3

BASE_URL_Q2 = "https://query2.finance.yahoo.com"
CRUMB_URL   = "https://query1.finance.yahoo.com/v1/test/getcrumb"

_request_lock     = threading.Lock()
_last_request_time = [0.0]


def throttle():
    with _request_lock:
        now = time.monotonic()
        elapsed = now - _last_request_time[0]
        if elapsed < REQUEST_DELAY:
            time.sleep(REQUEST_DELAY - elapsed)
        _last_request_time[0] = time.monotonic()


class YFSession:
    def __init__(self):
        self.session = cfreq.Session(impersonate='chrome124')
        self.crumb   = None
        self._lock   = threading.Lock()
        self._init()

    def _init(self):
        try:
            self.session.get('https://fc.yahoo.com', timeout=15, allow_redirects=True)
            time.sleep(0.3)
            r = self.session.get(CRUMB_URL, timeout=15)
            if r.status_code == 200 and r.text and '<html>' not in r.text:
                self.crumb = r.text.strip()
            else:
                print(f"  Crumb失敗: {r.status_code} {r.text[:50]}", flush=True)
        except Exception as e:
            print(f"  Session初期化エラー: {e}", flush=True)

    def _refresh(self):
        with self._lock:
            self._init()

    def get(self, url, params=None, timeout=15):
        if not self.crumb:
            return None
        if params is None:
            params = {}
        params['crumb'] = self.crumb
        throttle()
        try:
            r = self.session.get(url, params=params, timeout=timeout)
            if r.status_code == 401:
                self._refresh()
                if not self.crumb:
                    return None
                params['crumb'] = self.crumb
                throttle()
                r = self.session.get(url, params=params, timeout=timeout)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
        return None


def load_codes(filepath):
    codes = []
    with open(filepath, encoding='utf-8') as f:
        for line in f:
            parts = line.strip().split()
            if parts:
                code = parts[-1].strip()
                if code and re.match(r'^[0-9][0-9A-Za-z]{3}$', code):
                    codes.append(code)
    return codes


def consecutive_growth_count(values):
    if not values or len(values) < 2:
        return 0
    count = 0
    for i in range(len(values) - 1, 0, -1):
        if values[i] is not None and values[i-1] is not None and values[i] > values[i-1]:
            count += 1
        else:
            break
    return count


def fetch_stock_historical(session, code):
    ticker = f"{code}.T"

    # 基本情報・財務データ取得 (現在のAPIだが財務履歴は過去データを含む)
    url  = f"{BASE_URL_Q2}/v10/finance/quoteSummary/{ticker}"
    data = session.get(url, params={
        'modules': 'price,defaultKeyStatistics,summaryDetail,incomeStatementHistory'
    })
    if not data:
        return None

    result = data.get('quoteSummary', {}).get('result', [])
    if not result:
        return None
    r = result[0]

    price_data = r.get('price', {})
    stats      = r.get('defaultKeyStatistics', {})
    summary    = r.get('summaryDetail', {})

    if price_data.get('currency', 'JPY') != 'JPY':
        return None

    name   = price_data.get('longName') or price_data.get('shortName') or code
    shares = stats.get('sharesOutstanding', {}).get('raw', 0) or 0
    payout = summary.get('payoutRatio', {}).get('raw')  # 現在値で近似

    # 財務データ: 2025年4月より前に終了した決算期のみ使用
    inc_hist = r.get('incomeStatementHistory', {}).get('incomeStatementHistory', [])
    hist_inc = [item for item in inc_hist
                if item.get('endDate', {}).get('raw', 0) < HIST_TIMESTAMP]
    if not hist_inc:
        return None

    hist_inc_sorted = sorted(hist_inc, key=lambda x: x.get('endDate', {}).get('raw', 0))

    def get_vals(key):
        return [item.get(key, {}).get('raw') for item in hist_inc_sorted
                if item.get(key, {}).get('raw') is not None]

    op  = get_vals('operatingIncome')
    net = get_vals('netIncome')
    rev = get_vals('totalRevenue')

    recent_net = net[-1] if net else None

    # チャートデータ: 2024年4月〜2025年4月
    chart_url  = f"{BASE_URL_Q2}/v8/finance/chart/{ticker}"
    chart_data = session.get(chart_url, params={
        'period1':  str(RANGE_START),
        'period2':  str(HIST_TIMESTAMP),
        'interval': '1mo',
    })

    hist_price = year_high = year_low = range_ratio = is_flat = None
    market_cap_oku = 0.0
    per = None

    if chart_data:
        try:
            cr = chart_data.get('chart', {}).get('result', [])
            if cr:
                indicators = cr[0].get('indicators', {})
                quote_obj  = indicators.get('quote', [{}])[0]
                closes = [c for c in quote_obj.get('close', []) if c]
                highs  = [h for h in quote_obj.get('high',  []) if h]
                lows   = [l for l in quote_obj.get('low',   []) if l]

                if closes:
                    hist_price = closes[-1]

                if highs and lows:
                    year_high  = max(highs)
                    year_low   = min(lows)
                    if year_low > 0:
                        range_ratio = (year_high - year_low) / year_low
                        is_flat     = range_ratio <= 0.30

                if hist_price and shares:
                    market_cap_oku = (hist_price * shares) / 1e8

                if hist_price and shares and recent_net and recent_net > 0:
                    eps = recent_net / shares
                    if eps > 0:
                        per = hist_price / eps
        except Exception:
            pass

    op_g  = consecutive_growth_count(op)
    net_g = consecutive_growth_count(net)
    rev_g = consecutive_growth_count(rev)

    return {
        'code':           code,
        'name':           name,
        'market_cap_oku': market_cap_oku,
        'per':            per,
        'payout_ratio':   payout,
        'dividend_yield': None,   # 歴史的配当利率は取得不可
        'op_growth':      op_g  + 1,
        'net_growth':     net_g + 1,
        'rev_growth':     rev_g + 1,
        'op_values':      [round(v / 1e8) for v in op[-5:]],
        'net_values':     [round(v / 1e8) for v in net[-5:]],
        'rev_values':     [round(v / 1e8) for v in rev[-5:]],
        'year_high':      round(year_high)  if year_high  else None,
        'year_low':       round(year_low)   if year_low   else None,
        'range_ratio':    range_ratio,
        'is_flat':        is_flat,
        'hist_price':     round(hist_price) if hist_price else None,
    }


def worker_main(codes, worker_id, counter, counter_lock, results, results_lock):
    session = YFSession()
    if not session.crumb:
        print(f"  Worker{worker_id}: Crumb取得失敗、スキップ", flush=True)
        return

    for code in codes:
        try:
            rec = fetch_stock_historical(session, code)
            if rec:
                with results_lock:
                    results.append(rec)
        except Exception:
            pass

        with counter_lock:
            counter[0] += 1
            cnt = counter[0]
            if cnt % 200 == 0:
                with results_lock:
                    saved = len(results)
                print(f"  進捗: {cnt}/{counter[1]}銘柄処理済 ({cnt/counter[1]*100:.1f}%) 取得成功: {saved}件", flush=True)


def main():
    codes = load_codes('銘柄コード.txt')
    total = len(codes)
    print(f"対象銘柄数: {total}", flush=True)
    print(f"基準日: {HIST_LABEL} (近似データ)", flush=True)
    print(f"52週レンジ期間: 2024-04-01 〜 2025-04-01", flush=True)
    print(f"並列数: {MAX_WORKERS} / リクエスト間隔: {REQUEST_DELAY}秒", flush=True)
    print(f"処理開始: {datetime.now().strftime('%H:%M:%S')}", flush=True)

    chunk_size = (total + MAX_WORKERS - 1) // MAX_WORKERS
    chunks     = [codes[i:i+chunk_size] for i in range(0, total, chunk_size)]

    all_results  = []
    results_lock = threading.Lock()
    counter      = [0, total]
    counter_lock = threading.Lock()

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as exe:
        futures = [
            exe.submit(worker_main, chunk, i+1, counter, counter_lock, all_results, results_lock)
            for i, chunk in enumerate(chunks)
        ]
        for fut in as_completed(futures):
            try:
                fut.result()
            except Exception as e:
                print(f"  Worker error: {e}", flush=True)

    print(f"\n処理完了: {datetime.now().strftime('%H:%M:%S')}", flush=True)
    print(f"取得成功: {len(all_results)} 銘柄 / {total} 銘柄", flush=True)

    output = {
        'generated_at':   datetime.now().isoformat(),
        'hist_date':      HIST_LABEL,
        'total_codes':    total,
        'total_fetched':  len(all_results),
        'stocks':         all_results,
    }

    with open(OUTPUT_FILE, 'w', encoding='utf-8') as f:
        json.dump(output, f, ensure_ascii=False, indent=2, default=str)

    print(f"歴史データ保存: {OUTPUT_FILE} ({len(all_results)}件)", flush=True)


if __name__ == '__main__':
    main()
