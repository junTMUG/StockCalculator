#!/usr/bin/env python3
"""
raw_stocks.json の基本フィルタ通過候補だけ ROE を取得してファイルを更新する
全件取得より大幅に高速（候補のみ）
"""
import json
import time
import sys
import io
import threading

import curl_cffi.requests as cfreq

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

INPUT_FILE = 'raw_stocks.json'

# 基本フィルタ (ROE以外) — filter_stocks.py と同じ値
MAX_MARKET_CAP_OKU    = 100
MAX_PER               = 15.0
MIN_NET_GROWTH        = 3
MIN_REV_GROWTH        = 3
MAX_PRICE_RANGE_RATIO = 0.30
MAX_PAYOUT_RATIO      = 0.60

BASE_URL_Q2 = "https://query2.finance.yahoo.com"
CRUMB_URL   = "https://query1.finance.yahoo.com/v1/test/getcrumb"

_request_lock      = threading.Lock()
_last_request_time = [0.0]


def throttle(delay=0.4):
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
            time.sleep(0.3)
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


def passes_basic(s):
    if not (0 < s.get('market_cap_oku', 0) <= MAX_MARKET_CAP_OKU):
        return False
    per = s.get('per')
    if not (per and 0 < per <= MAX_PER):
        return False
    if s.get('net_growth', 0) < MIN_NET_GROWTH:
        return False
    if s.get('rev_growth', 0) < MIN_REV_GROWTH:
        return False
    if s.get('is_flat') is False:
        return False
    payout = s.get('payout_ratio')
    if payout is not None and payout > MAX_PAYOUT_RATIO:
        return False
    return True


def fetch_roe(session, code):
    ticker = f"{code}.T"
    url    = f"{BASE_URL_Q2}/v10/finance/quoteSummary/{ticker}"
    data   = session.get(url, params={'modules': 'financialData'})
    if not data:
        return None
    result = data.get('quoteSummary', {}).get('result', [])
    if not result:
        return None
    roe = result[0].get('financialData', {}).get('returnOnEquity', {}).get('raw')
    return roe


def main():
    with open(INPUT_FILE, encoding='utf-8') as f:
        data = json.load(f)

    stocks    = data['stocks']
    index     = {s['code']: i for i, s in enumerate(stocks)}
    candidates = [s for s in stocks if passes_basic(s)]

    print(f"全銘柄: {len(stocks)}件", flush=True)
    print(f"基本フィルタ通過候補: {len(candidates)}件 → この候補のみROEを取得", flush=True)

    session = YFSession()
    if not session.crumb:
        print("Crumb取得失敗")
        return

    fetched = 0
    for s in candidates:
        code = s['code']
        roe  = fetch_roe(session, code)
        idx  = index[code]
        stocks[idx]['roe'] = roe
        roe_s = f"{roe*100:.1f}%" if roe is not None else 'N/A'
        print(f"  {code} {str(s.get('name',''))[:20]} ROE={roe_s}", flush=True)
        fetched += 1

    data['stocks'] = stocks
    with open(INPUT_FILE, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2, default=str)

    print(f"\nROE取得完了: {fetched}件 → {INPUT_FILE} を更新しました", flush=True)


if __name__ == '__main__':
    main()
