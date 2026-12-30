import json, os, time
from datetime import datetime, timezone, date, timedelta
from pathlib import Path
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

BASE = "https://stockchartbd.com/api/v1.php"
OUT = Path("public/data")
OUT.mkdir(parents=True, exist_ok=True)
MAX = int(os.getenv("MAX_SYMBOLS_PER_RUN", "90"))
SCAN_ALL_BATCHES = os.getenv("SCAN_ALL_BATCHES", "false").lower() == "true"
DELAY = float(os.getenv("REQUEST_DELAY", "2.5"))
S = requests.Session()
S.headers["User-Agent"] = "DSE-Smart-Money-Trade-Hub/2.1 (+https://github.com/samiul14787-rgb/DSE-Smart-Money-Trade)"
retry = Retry(total=4, connect=3, read=3, status=4, backoff_factor=3,
              status_forcelist=(429, 500, 502, 503, 504),
              allowed_methods=frozenset(["GET"]),
              respect_retry_after_header=True)
adapter = HTTPAdapter(max_retries=retry)
S.mount("https://", adapter)
S.mount("http://", adapter)

def get(params):
    r = S.get(BASE, params=params, timeout=35)
    r.raise_for_status()
    return r.json()

def pick(o, *keys):
    for k in keys:
        if isinstance(o, dict) and o.get(k) not in (None, ""):
            return o[k]
    return None

def num(o, *keys):
    try:
        return float(pick(o, *keys))
    except (TypeError, ValueError):
        return None

def rows(payload):
    raw = payload if isinstance(payload, list) else next(
        (payload.get(k) for k in ("history", "data", "prices", "rows")
         if isinstance(payload.get(k), list)), [])
    out = []
    for x in raw:
        d = str(pick(x, "date", "trading_date", "trade_date", "Date") or "")[:10]
        v = [num(x, *ks) for ks in (
            ("open", "Open"), ("high", "High"), ("low", "Low"),
            ("close", "ltp", "Close"), ("volume", "Volume"))]
        if len(d) == 10 and all(z is not None and z >= 0 for z in v):
            if v[1] >= v[2] and v[1] >= max(v[0], v[3]) and v[2] <= min(v[0], v[3]):
                out.append(dict(date=d, open=v[0], high=v[1], low=v[2],
                                close=v[3], volume=v[4]))
    return sorted({x["date"]: x for x in out}.values(), key=lambda x: x["date"])

def ema(a, p):
    out = [None] * len(a)
    if len(a) < p:
        return out
    k = 2 / (p + 1)
    v = sum(a[:p]) / p
    out[p - 1] = v
    for i in range(p, len(a)):
        v = a[i] * k + v * (1 - k)
        out[i] = v
    return out

def rsi(a, p=14):
    if len(a) <= p:
        return None
    ds = [a[i] - a[i-1] for i in range(1, len(a))]
    g = sum(max(x, 0) for x in ds[:p]) / p
    l = sum(max(-x, 0) for x in ds[:p]) / p
    for x in ds[p:]:
        g = (g * (p-1) + max(x, 0)) / p
        l = (l * (p-1) + max(-x, 0)) / p
    return 100.0 if l == 0 else 100 - 100 / (1 + g/l)

def mfi(a, p=14):
    if len(a) <= p:
        return None
    pos = neg = 0.0
    for i in range(len(a)-p, len(a)):
        x, y = a[i], a[i-1]
        t = (x["high"] + x["low"] + x["close"]) / 3
        pt = (y["high"] + y["low"] + y["close"]) / 3
        flow = t * x["volume"]
        if t > pt: pos += flow
        elif t < pt: neg += flow
    return 100.0 if neg == 0 else 100 - 100 / (1 + pos/neg)

def macd_hist(a):
    e12, e26 = ema(a, 12), ema(a, 26)
    line = [None if x is None or y is None else x-y for x, y in zip(e12, e26)]
    valid = [x for x in line if x is not None]
    sig = ema(valid, 9)
    if not valid or sig[-1] is None:
        return None
    return valid[-1] - sig[-1]

def weekly(a):
    b = {}
    for x in a:
        d = date.fromisoformat(x["date"])
        key = (d - timedelta(days=d.weekday())).isoformat()
        if key not in b:
            b[key] = dict(x, date=key)
        else:
            y = b[key]
            y["high"] = max(y["high"], x["high"])
            y["low"] = min(y["low"], x["low"])
            y["close"] = x["close"]
            y["volume"] += x["volume"]
    return [b[k] for k in sorted(b)]

def obv_series(a):
    out, v = [], 0.0
    for i, x in enumerate(a):
        if i:
            if x["close"] > a[i-1]["close"]: v += x["volume"]
            elif x["close"] < a[i-1]["close"]: v -= x["volume"]
        out.append(v)
    return out

def adl_series(a):
    out, v = [], 0.0
    for x in a:
        spread = x["high"] - x["low"]
        mfm = 0.0 if spread == 0 else ((x["close"]-x["low"])-(x["high"]-x["close"])) / spread
        v += mfm * x["volume"]
        out.append(v)
    return out

def atr(a, p=14):
    if len(a) <= p: return None
    tr = []
    for i, x in enumerate(a):
        prev = a[i-1]["close"] if i else x["close"]
        tr.append(max(x["high"]-x["low"], abs(x["high"]-prev), abs(x["low"]-prev)))
    v = sum(tr[1:p+1]) / p
    for x in tr[p+1:]: v = (v*(p-1)+x)/p
    return v

def volume_profile(a, lookback=60, bins=24):
    sample = a[-lookback:]
    if not sample: return None
    lo = min(x["low"] for x in sample)
    hi = max(x["high"] for x in sample)
    if hi <= lo: return lo
    step = (hi-lo)/bins
    bucket = [0.0]*bins
    for x in sample:
        typical = (x["high"]+x["low"]+x["close"])/3
        idx = min(bins-1, max(0, int((typical-lo)/step)))
        bucket[idx] += x["volume"]
    idx = bucket.index(max(bucket))
    return lo + (idx+0.5)*step

def analyze(a):
    if len(a) < 205:
        return {"signal":"UNVERIFIED","score":None,
                "reason":"Need at least 205 daily candles","observations":len(a)}
    c = [x["close"] for x in a]
    e20, e50, e200 = ema(c,20), ema(c,50), ema(c,200)
    w = weekly(a)
    wc = [x["close"] for x in w]
    we20, we50 = ema(wc,20), ema(wc,50)
    rd, rw, md, mw = rsi(c), rsi(wc), mfi(a), mfi(w)
    mh, wmh = macd_hist(c), macd_hist(wc)

    rv_base = sum(x["volume"] for x in a[-21:-1])/20
    rv = a[-1]["volume"]/rv_base if rv_base > 0 else None
    obv, adl = obv_series(a), adl_series(a)
    # Compare the latest cumulative flow with its value five sessions earlier.
    obv_rising = len(obv) > 5 and obv[-1] > obv[-6]
    adl_rising = len(adl) > 5 and adl[-1] > adl[-6]
    mfv = []
    for x in a[-20:]:
        spread = x["high"]-x["low"]
        mfm = 0 if spread == 0 else ((x["close"]-x["low"])-(x["high"]-x["close"]))/spread
        mfv.append(mfm*x["volume"])
    vol20 = sum(x["volume"] for x in a[-20:])
    cmf = sum(mfv)/vol20 if vol20 > 0 else None
    atr14 = atr(a)
    last = a[-1]
    prev20 = a[-21:-1]
    support = min(x["low"] for x in prev20)
    resistance = max(x["high"] for x in prev20)
    demand_low = min(x["low"] for x in a[-60:])
    demand_high = demand_low + max(atr14 or 0, demand_low*0.02)
    supply_high = max(x["high"] for x in a[-60:])
    supply_low = supply_high - max(atr14 or 0, supply_high*0.02)
    near_support = last["close"] <= support + max(atr14 or 0, support*0.03)
    in_demand = demand_low <= last["close"] <= demand_high
    poc = volume_profile(a)
    ema_distance = None if not e20[-1] or not e50[-1] else (e20[-1]-e50[-1])/e50[-1]*100
    golden = len(c) >= 51 and e20[-2] is not None and e50[-2] is not None and e20[-1] > e50[-1] and e20[-2] <= e50[-2]
    golden_recent = False
    golden_date = None
    for i in range(max(1,len(c)-20),len(c)):
        if e20[i] is not None and e50[i] is not None and e20[i-1] is not None and e50[i-1] is not None:
            if e20[i] > e50[i] and e20[i-1] <= e50[i-1]:
                golden_recent = True
                golden_date = a[i]["date"]
    breakout = last["close"] > resistance
    breakdown = last["close"] < support
    prev_close = a[-2]["close"]
    prev_volume = a[-2]["volume"]
    volume_vs_previous = last["volume"]/prev_volume if prev_volume > 0 else None
    change_pct = (last["close"]-prev_close)/prev_close*100 if prev_close else None
    sma20, sma50 = e20[-1], e50[-1]
    macd_cross = False
    if len(c) > 2:
        old_hist = macd_hist(c[:-1])
        macd_cross = mh is not None and old_hist is not None and mh > 0 and old_hist <= 0
    upper_bb = None
    if len(c) >= 20:
        mean20 = sum(c[-20:])/20
        sd20 = (sum((z-mean20)**2 for z in c[-20:])/20)**0.5
        upper_bb = mean20 + 2*sd20
    volume_spike = bool(rv is not None and rv >= 1.5)
    events = []
    if golden_recent: events.append("Golden Cross")
    if macd_cross: events.append("MACD Bull Cross")
    if volume_spike: events.append("Volume Spike")
    if upper_bb is not None and last["close"] > upper_bb: events.append("Above Upper BB")
    trend_strong = bool(e20[-1] and e50[-1] and e200[-1] and last["close"] > e20[-1] > e50[-1] > e200[-1])
    screener_signal = "STRONG BULLISH" if trend_strong and mh is not None and mh > 0 else "BULLISH" if e20[-1] and e50[-1] and last["close"] > e20[-1] > e50[-1] else "BEARISH" if e20[-1] and e50[-1] and last["close"] < e20[-1] < e50[-1] else "NEUTRAL"
    screener_score = (2 if trend_strong else 0) + (1 if mh is not None and mh > 0 else 0) + (1 if rv is not None and rv >= 1.5 else 0) + (1 if rd is not None and rd >= 55 else 0)
    false_breakout = any(
        a[i]["high"] > max(x["high"] for x in a[max(0,i-20):i])
        and a[i]["close"] < max(x["high"] for x in a[max(0,i-20):i])
        for i in range(max(20,len(a)-5),len(a))
    )
    # Heuristic VSA/structure tags: OHLCV cannot reveal actual institutional orders.
    spread = last["high"]-last["low"]
    avg_spread = sum(x["high"]-x["low"] for x in a[-21:-1])/20
    avg_vol = rv_base
    no_demand = (last["close"] > last["open"] and last["volume"] < avg_vol*0.7
                 and spread < avg_spread*0.8) if avg_vol and avg_spread else False
    stopping_volume = (last["volume"] > avg_vol*1.5 and last["close"] > last["low"]+spread*0.55
                       and last["close"] < last["open"]) if avg_vol and spread else False
    buying_climax = bool(rv and rv > 2.5 and spread > avg_spread*1.5 and last["close"] > last["low"]+spread*0.8)
    distribution_risk = bool((cmf is not None and cmf < 0) and not adl_rising and (no_demand or buying_climax))
    # Wyckoff phase is a conservative OHLCV proxy, not a confirmed institutional classification.
    trend_up = bool(e20[-1] and e50[-1] and e20[-1] > e50[-1] and last["close"] > e50[-1])
    trend_down = bool(e20[-1] and e50[-1] and e20[-1] < e50[-1] and last["close"] < e50[-1])
    if stopping_volume and near_support: wyckoff = "Possible Phase C / Spring candidate"
    elif trend_up and obv_rising and (cmf or 0) > 0: wyckoff = "Possible Phase D / Markup"
    elif trend_down and (cmf or 0) < 0: wyckoff = "Possible Phase E / Markdown"
    elif near_support and (cmf or 0) > 0: wyckoff = "Possible Phase B accumulation"
    else: wyckoff = "Phase unclear"
    accumulation = bool(obv_rising and adl_rising and cmf is not None and cmf > 0)
    # Explicitly include the new confirmations in strict BUY; descriptive tags remain visible.
    checks = [
        rd is not None and rd > 50,
        rw is not None and rw > 50,
        md is not None and md > 50,
        mw is not None and mw > 50,
        last["close"] > e20[-1] > e50[-1] > e200[-1],
        bool(we20[-1] and we50[-1] and wc[-1] > we20[-1] > we50[-1]),
        mh is not None and mh > 0,
        wmh is not None and wmh > 0,
        rv is not None and rv >= 1.5,
        obv_rising,
        cmf is not None and cmf > 0,
        adl_rising,
        not distribution_risk,
        not false_breakout,
    ]
    labels = [
        "Daily RSI > 50","Weekly RSI > 50","Daily MFI > 50","Weekly MFI > 50",
        "Daily Close > EMA20 > EMA50 > EMA200","Weekly Close > EMA20 > EMA50",
        "Daily MACD histogram positive","Weekly MACD histogram positive",
        "RVOL >= 1.5","OBV rising (5 sessions)","CMF > 0","ADL rising (5 sessions)",
        "No VSA distribution-risk flag","No recent false breakout"
    ]
    score = round(100*sum(checks)/len(checks))
    early = bool(rd is not None and 45 <= rd <= 60 and md is not None and md > 50
                 and rv is not None and rv >= 1.1 and e20[-1] and e50[-1]
                 and e20[-1] >= e50[-1] and last["close"] >= e50[-1]
                 and accumulation and not distribution_risk)
    signal = "CONFIRMED BUY" if all(checks) else "WATCH" if early else "AVOID"
    return {
        "signal":signal,"score":score,"score_definition":"14-rule technical pass percentage; not probability",
        "close":last["close"],"change_pct":change_pct,"volume_vs_previous":volume_vs_previous,"screener_signal":screener_signal,"screener_score":screener_score,"sector":None,"events":events,"upper_bb":upper_bb,"macd_bull_cross":macd_cross,"volume_spike":volume_spike,"sma20":sma20,"sma50":sma50,"rsi":rd,"weekly_rsi":rw,"mfi":md,"weekly_mfi":mw,
        "ema20":e20[-1],"ema50":e50[-1],"ema200":e200[-1],"weekly_ema20":we20[-1],
        "weekly_ema50":we50[-1],"macd_hist":mh,"weekly_macd_hist":wmh,"rvol":rv,
        "obv":obv[-1],"obv_rising":obv_rising,"cmf":cmf,"adl":adl[-1],
        "adl_rising":adl_rising,"atr14":atr14,"atr_stop_reference":last["close"]-2*(atr14 or 0),
        "support_20d":support,"resistance_20d":resistance,"near_support":near_support,
        "demand_zone":{"low":demand_low,"high":demand_high},"supply_zone":{"low":supply_low,"high":supply_high},
        "volume_profile_poc_60d":poc,"ema20_ema50_distance_pct":ema_distance,
        "golden_cross_today":golden,"golden_cross_within_20d":golden_recent,"golden_cross_date":golden_date,
        "range_20d":{"low":min(x["low"] for x in a[-20:]),"high":max(x["high"] for x in a[-20:])},
        "breakout_20d":breakout,"breakdown_20d":breakdown,"false_breakout_recent":false_breakout,
        "vsa":{"no_demand":no_demand,"stopping_volume":stopping_volume,"buying_climax":buying_climax,
               "distribution_risk":distribution_risk},
        "wyckoff_proxy":wyckoff,"accumulation_proxy":accumulation,
        "failed_conditions":[z for z,ok in zip(labels,checks) if not ok],
        "observations":len(a),"weekly_observations":len(w),"latest_date":last["date"],"history":a
    }

def main():
    p = get({"endpoint":"companies"})
    companies = p if isinstance(p,list) else next(
        (p.get(k) for k in ("companies","data","results") if isinstance(p.get(k),list)), [])
    meta = {}
    symbols = []
    for x in companies:
        s = str(pick(x,"symbol","trading_code","code") or "").strip()
        if s and s not in symbols:
            symbols.append(s)
            meta[s] = {"sector": pick(x,"sector","sector_name","industry","category")}
    if not symbols: raise RuntimeError("No symbols in companies response")
    statefile = OUT/"rotation.json"
    state = json.loads(statefile.read_text()) if statefile.exists() else {"offset":0}
    off = int(state.get("offset",0)) % len(symbols)
    total_batches = (len(symbols)+MAX-1)//MAX if SCAN_ALL_BATCHES else 1
    scanfile = OUT/"scan.json"
    previous = json.loads(scanfile.read_text()) if scanfile.exists() else {}
    cached = {x.get("symbol"): x for x in previous.get("results", [])
              if isinstance(x, dict) and x.get("symbol")}
    requested, fresh_result, errors, seen = [], [], [], set()
    for batch_no in range(total_batches):
        batch_start = (off + batch_no*MAX) % len(symbols)
        batch = [symbols[(batch_start+i)%len(symbols)] for i in range(min(MAX,len(symbols)-batch_no*MAX))]
        print(f"Starting batch {batch_no+1}/{total_batches}: {len(batch)} symbols")
        for i,s in enumerate(batch):
            if s in seen: continue
            seen.add(s)
            requested.append(s)
            try:
                h = get({"endpoint":"history","symbol":s,"limit":1000})
                a = rows(h)
                if a:
                    item = {"symbol":s,**analyze(a)}
                    item["sector"] = meta.get(s,{}).get("sector")
                    item["fetched_at"] = datetime.now(timezone.utc).isoformat()
                    item["fetch_status"] = "FRESH"
                    fresh_result.append(item)
                else: errors.append({"symbol":s,"error":"No valid OHLCV"})
            except Exception as e: errors.append({"symbol":s,"error":str(e)[:160]})
            if i+1 < len(batch): time.sleep(DELAY)
    nxt = (off+len(requested)) % len(symbols)
    last_full = state.get("last_full_scan_at")
    if nxt < off:
        last_full = datetime.now(timezone.utc).isoformat()
    statefile.write_text(json.dumps({"offset":nxt,"universe":len(symbols),
                                     "last_full_scan_at":last_full},indent=2))
    combined = dict(cached)
    combined.update({x["symbol"]: x for x in fresh_result})
    result = list(combined.values())
    data = {
        "source":"StockChartBD public API","generated_at":datetime.now(timezone.utc).isoformat(),
        "universe_count":len(symbols),"requested_this_run":len(requested),
        "fresh_history_count":len(fresh_result),
        "fresh_coverage_percent":round(100*len(fresh_result)/len(symbols),1),
        "batches_completed":total_batches,"batch_size":MAX,
        "valid_history_count":len(result),"coverage_percent":round(100*len(result)/len(symbols),1),
        "cache_policy":"Previous valid history retained until refreshed; each symbol has fetched_at timestamp",
        "errors":errors,"results":sorted(result,key=lambda x:x.get("score") if x.get("score") is not None else -1,reverse=True),
        "data_limitations":{
            "dsex_regime":"UNAVAILABLE: separate verified DSEX index history feed not configured",
            "sector_ranking":"UNAVAILABLE: verified sector membership and sector OHLCV mapping not configured; sector shown only when returned by companies API",
            "holding_disclosure":"UNAVAILABLE: sponsor/director/institutional/foreign holding disclosure feed not configured",
            "company_news":"UNAVAILABLE: verified company news feed not configured",
            "smart_money_footprint":"OHLCV proxy only; actual order-book/footprint data is not supplied by this feed",
            "wyckoff_vsa":"OHLCV heuristic tags only; not proof of institutional activity"
        }
    }
    (OUT/"scan.json").write_text(json.dumps(data,separators=(",",":")))
    print(json.dumps({k:v for k,v in data.items() if k!="results"},indent=2))
    if not fresh_result:
        raise RuntimeError("No fresh OHLCV fetched in this run; previous published cache was not advanced")

if __name__ == "__main__":
    main()
