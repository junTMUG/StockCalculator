#!/usr/bin/env python3
"""
日本株 生データスクレイピング - フィルタなしで全銘柄の生データを保存
curl_cffi使用 (Chrome TLSフィンガープリント偽装)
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

MAX_WORKERS = 5
REQUEST_DELAY = 0.3

BASE_URL_Q2 = "https://query2.finance.yahoo.com"
CRUMB_URL = "https://query1.finance.yahoo.com/v1/test/getcrumb"

_request_lock = threading.Lock()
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
        self.crumb = None
        self._lock = threading.Lock()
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


def fetch_stock(session, code):
    """銘柄の生データを取得してdictで返す。取得失敗はNone。"""
    ticker = f"{code}.T"

    url = f"{BASE_URL_Q2}/v10/finance/quoteSummary/{ticker}"
    data = session.get(url, params={
        'modules': 'price,defaultKeyStatistics,summaryDetail,incomeStatementHistory'
    })
    if not data:
        return None

    result = data.get('quoteSummary', {}).get('result', [])
    if not result:
        return None
    r = result[0]

    price = r.get('price', {})
    stats = r.get('defaultKeyStatistics', {})
    summary = r.get('summaryDetail', {})

    if price.get('currency', 'JPY') != 'JPY':
        return None

    market_cap = price.get('marketCap', {}).get('raw', 0) or 0
    market_cap_oku = market_cap / 1e8

    per = summary.get('trailingPE', {}).get('raw')
    if not per:
        per = stats.get('forwardPE', {}).get('raw')

    payout = summary.get('payoutRatio', {}).get('raw')
    dividend_yield = summary.get('dividendYield', {}).get('raw')
    name = price.get('longName') or price.get('shortName') or code

    inc_hist = r.get('incomeStatementHistory', {}).get('incomeStatementHistory', [])
    inc_sorted = sorted(inc_hist, key=lambda x: x.get('endDate', {}).get('raw', 0))

    def get_vals(key):
        return [item.get(key, {}).get('raw') for item in inc_sorted
                if item.get(key, {}).get('raw') is not None]

    op = get_vals('operatingIncome')
    net = get_vals('netIncome')
    rev = get_vals('totalRevenue')

    op_g = consecutive_growth_count(op)
    net_g = consecutive_growth_count(net)
    rev_g = consecutive_growth_count(rev)

    # チャートデータ
    chart_url = f"{BASE_URL_Q2}/v8/finance/chart/{ticker}"
    chart_data = session.get(chart_url, params={'range': '1y', 'interval': '1mo'})

    year_high = year_low = range_ratio = is_flat = None
    if chart_data:
        try:
            cr = chart_data.get('chart', {}).get('result', [])
            if cr:
                indicators = cr[0].get('indicators', {})
                highs = [h for h in indicators.get('quote', [{}])[0].get('high', []) if h]
                lows = [l for l in indicators.get('quote', [{}])[0].get('low', []) if l]
                if highs and lows:
                    year_high = max(highs)
                    year_low = min(lows)
                    if year_low > 0:
                        range_ratio = (year_high - year_low) / year_low
                        is_flat = range_ratio <= 0.30
        except Exception:
            pass

    return {
        'code': code,
        'name': name,
        'market_cap_oku': market_cap_oku,
        'per': per,
        'payout_ratio': payout,
        'dividend_yield': dividend_yield,
        'op_growth': op_g + 1,
        'net_growth': net_g + 1,
        'rev_growth': rev_g + 1,
        'op_values': [round(v / 1e8) for v in op[-5:]],
        'net_values': [round(v / 1e8) for v in net[-5:]],
        'rev_values': [round(v / 1e8) for v in rev[-5:]],
        'year_high': round(year_high) if year_high else None,
        'year_low': round(year_low) if year_low else None,
        'range_ratio': range_ratio,
        'is_flat': is_flat,
    }


def worker_main(codes, worker_id, counter, counter_lock, results, results_lock):
    session = YFSession()
    if not session.crumb:
        print(f"  Worker{worker_id}: Crumb取得失敗、スキップ", flush=True)
        return

    for code in codes:
        try:
            rec = fetch_stock(session, code)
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
    print(f"並列数: {MAX_WORKERS} / リクエスト間隔: {REQUEST_DELAY}秒", flush=True)
    print(f"処理開始: {datetime.now().strftime('%H:%M:%S')}", flush=True)

    chunk_size = (total + MAX_WORKERS - 1) // MAX_WORKERS
    chunks = [codes[i:i+chunk_size] for i in range(0, total, chunk_size)]

    all_results = []
    results_lock = threading.Lock()
    counter = [0, total]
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
        'generated_at': datetime.now().isoformat(),
        'total_codes': total,
        'total_fetched': len(all_results),
        'stocks': all_results,
    }

    with open('raw_stocks.json', 'w', encoding='utf-8') as f:
        json.dump(output, f, ensure_ascii=False, indent=2, default=str)

    print(f"生データ保存: raw_stocks.json ({len(all_results)}件)", flush=True)


if __name__ == '__main__':
    main()
