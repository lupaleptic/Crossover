#!/usr/bin/env python3
"""Hourly EMA 5 × BB mid (SMA 20) cross check on KuCoin USDT perpetuals, 1h candles.

Reports the pairs whose last *closed* 1h candle flipped sides: EMA 5 crossing above
the Bollinger middle line (bullish) or below it (bearish). Stateless: run it a couple
of minutes after each hour closes and it reports that hour's crosses.

Binance blocks US servers, so this uses KuCoin futures as a stand-in for Binance.
"""
import json, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor

API = 'https://api-futures.kucoin.com'
HOUR = 3600_000


def get(path, tries=4):
    for i in range(tries):
        try:
            with urllib.request.urlopen(API + path, timeout=20) as r:
                d = json.load(r)
            if d.get('code') == '200000':
                return d['data']
            if d.get('code') == '429000':  # rate limited
                time.sleep(1.5 * (i + 1)); continue
            return None
        except Exception:
            time.sleep(1 + i)
    return None


def ema(v, n):
    k, out, e = 2 / (n + 1), [], None
    for x in v:
        e = x if e is None else e + (x - e) * k
        out.append(e)
    return out


def sma(v, n):
    return [None if i < n - 1 else sum(v[i - n + 1:i + 1]) / n for i in range(len(v))]


def check(c, now):
    # 190 hours of history (KuCoin returns at most 200 candles, counted from `from`); keep only closed candles
    k = get(f"/api/v1/kline/query?symbol={c['symbol']}&granularity=60&from={now - 190 * HOUR}&to={now}")
    if not k:
        return None
    k = [x for x in k if x[0] + HOUR <= now]
    # the last closed candle must be the hour that just ended (skips pairs that stopped trading)
    if len(k) < 26 or k[-1][0] != now - HOUR:
        return None
    close = [float(x[4]) for x in k]
    a, b = ema(close, 5), sma(close, 20)
    prev, last = a[-2] > b[-2], a[-1] > b[-1]
    if prev == last:
        return None
    base = 'BTC' if c['baseCurrency'] == 'XBT' else c['baseCurrency']
    chg = (close[-1] - close[-25]) / close[-25] * 100 if len(close) >= 25 else 0
    hi, lo, vol = [float(x[2]) for x in k], [float(x[3]) for x in k], [float(x[5]) for x in k]
    atr = sum(hi[i] - lo[i] for i in range(-14, 0)) / 14 or 1e-12
    sd = (sum((x - b[-1]) ** 2 for x in close[-20:]) / 20) ** .5 or 1e-12
    n = min(48, len(a) - 21)
    return {'coin': base, 'dir': 'up' if last else 'down', 'price': close[-1], 'chg24h': round(chg, 2),
            'vol': float(c.get('turnoverOf24h') or 0), 'at': time.strftime('%H:%M Dubai', time.gmtime((k[-1][0] + HOUR) / 1000 + 4 * 3600)),
            # extras used to pick: cross strength in ATRs, BB mid slope, where price sits in the band (0 = mid, ±1 = band),
            # whether the previous close was on the other side of the mid, side flips in 48h, cross-candle volume vs 20h average
            'gap': round((a[-1] - b[-1]) / atr, 3), 'slope': round((b[-1] - b[-4]) / atr, 3),
            'band': round((close[-1] - b[-1]) / (2 * sd), 3), 'fresh': (close[-2] > b[-2]) != (close[-1] > b[-1]),
            'flips': sum((a[i] > b[i]) != (a[i - 1] > b[i - 1]) for i in range(-n, -1)),
            'volx': round(vol[-1] / (sum(vol[-21:-1]) / 20 or 1e-12), 2)}


def picks(hits, n=5):
    """Five picks among low-cap pairs whose price has just entered the band zone on the side of the cross.
    KuCoin gives no market cap, so 24h turnover stands in for it: $150k to $8M. When fewer than five pass,
    the rest are filled from the other crosses that sit inside the band on their side, best score first."""
    strict, loose = [], []
    for h in hits:
        sgn = 1 if h['dir'] == 'up' else -1
        z = h['band'] * sgn
        if not (h['vol'] >= 100e3 and 0 < z <= 1):
            continue
        sc = h['gap'] * sgn + .25 * min(h['volx'], 3) - .35 * h['flips'] + .5 * h['slope'] * sgn
        ok = 150e3 <= h['vol'] <= 8e6 and h['fresh'] and z <= .7 and h['flips'] <= 2
        (strict if ok else loose).append({'coin': h['coin'], 'side': 'Long' if sgn > 0 else 'Short', 'score': round(sc, 2),
                    'call': 'Strong' if sc >= .9 else 'Moderate' if sc >= .45 else 'Weak'})
    best = lambda l: sorted(l, key=lambda p: -p['score'])
    return (best(strict) + best(loose))[:n]


def main():
    cs = get('/api/v1/contracts/active') or []
    cs = [c for c in cs if c.get('quoteCurrency') == 'USDT' and not c.get('isInverse') and c.get('status') == 'Open'
          and c.get('assetClass', 'CRYPTO') == 'CRYPTO' and c.get('marketStage', 'NORMAL') == 'NORMAL']
    now = int(time.time() * 1000) // HOUR * HOUR  # start of the current hour = close of the last candle
    with ThreadPoolExecutor(8) as ex:
        hits = [h for h in ex.map(lambda c: check(c, now), cs) if h]
    hits.sort(key=lambda h: -h['vol'])
    json.dump({'checked': len(cs), 'candle_close': time.strftime('%Y-%m-%d %H:%M Dubai', time.gmtime(now / 1000 + 4 * 3600)), 'picks': picks(hits), 'crosses': hits}, sys.stdout, indent=1)


if __name__ == '__main__':
    main()
