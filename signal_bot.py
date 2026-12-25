import os
import json
import requests
from datetime import datetime

TOKEN = os.environ.get("TELEGRAM_TOKEN")
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")
IS_MANUAL = os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
STATE_FILE = "state.json"

ASSETS = [
    {"name": "طلا", "type": "yahoo", "symbol": "GC=F", "timeframes": ["15m", "1h", "1d"]},
    {"name": "نقره", "type": "yahoo", "symbol": "SI=F", "timeframes": ["15m", "1h"]},
    {"name": "نفت", "type": "yahoo", "symbol": "CL=F", "timeframes": ["1h"]},
    {"name": "یورو/دلار", "type": "yahoo", "symbol": "EURUSD=X", "timeframes": ["15m", "1h"]},
    {"name": "پوند/دلار", "type": "yahoo", "symbol": "GBPUSD=X", "timeframes": ["15m", "1h"]},
    {"name": "بیت‌کوین", "type": "binance", "symbol": "BTCUSDT", "timeframes": ["15m", "1h", "1d"]},
    {"name": "اتریوم", "type": "binance", "symbol": "ETHUSDT", "timeframes": ["15m", "1h"]},
    {"name": "سولانا", "type": "binance", "symbol": "SOLUSDT", "timeframes": ["15m", "1h"]},
    {"name": "ریپل", "type": "binance", "symbol": "XRPUSDT", "timeframes": ["1h"]},
    {"name": "BNB", "type": "binance", "symbol": "BNBUSDT", "timeframes": ["1h"]},
]

def load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def save_state(state):
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f)
    except Exception as e:
        print("State save error:", e)

def send_telegram(text):
    if not TOKEN or not CHAT_ID:
        print("Missing TELEGRAM_TOKEN or TELEGRAM_CHAT_ID")
        return
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    chunks = [text[i:i + 3900] for i in range(0, len(text), 3900)]
    for ch in chunks:
        payload = {"chat_id": CHAT_ID, "text": ch, "parse_mode": "HTML", "disable_web_page_preview": True}
        try:
            r = requests.post(url, json=payload, timeout=20)
            print("Telegram status:", r.status_code)
        except Exception as e:
            print("Telegram error:", e)

def fetch_yahoo(symbol, interval="1h"):
    ranges = {"1m": "5d", "5m": "1mo", "15m": "1mo", "30m": "1mo", "1h": "3mo", "1d": "2y"}
    rng = ranges.get(interval, "3mo")
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?interval={interval}&range={rng}"
    headers = {"User-Agent": "Mozilla/5.0"}
    r = requests.get(url, headers=headers, timeout=25)
    res = r.json()["chart"]["result"][0]
    q = res["indicators"]["quote"][0]
    times = res.get("timestamp", [])
    out = []
    for i in range(len(q["close"])):
        c, h, l, o, v = q["close"][i], q["high"][i], q["low"][i], q["open"][i], q["volume"][i]
        if c is not None and h is not None and l is not None and o is not None:
            t = times[i] if i < len(times) else 0
            out.append((t, float(o), float(h), float(l), float(c), float(v) if v else 0.0))
    return out

def fetch_binance(symbol, interval="1h", limit=300):
    url = f"https://api.binance.com/api/v3/klines?symbol={symbol}&interval={interval}&limit={limit}"
    r = requests.get(url, timeout=25)
    data = r.json()
    out = []
    for row in data:
        out.append((int(row[0]) // 1000, float(row[1]), float(row[2]), float(row[3]), float(row[4]), float(row[5])))
    return out

def get_data(cfg, interval):
    if cfg["type"] == "binance":
        return fetch_binance(cfg["symbol"], interval=interval, limit=300)
    return fetch_yahoo(cfg["symbol"], interval=interval)

def ema(values, period):
    if not values:
        return []
    if len(values) < period:
        return [sum(values) / len(values)] * len(values)
    k = 2.0 / (period + 1)
    out = [sum(values[:period]) / period]
    for p in values[period:]:
        out.append(p * k + out[-1] * (1 - k))
    return out

def rsi(values, period=14):
    if len(values) <= period:
        return [50.0] * len(values)
    gains, losses = [0.0], [0.0]
    for i in range(1, len(values)):
        diff = values[i] - values[i - 1]
        gains.append(max(diff, 0.0))
        losses.append(max(-diff, 0.0))
    avg_g = sum(gains[1:period + 1]) / period
    avg_l = sum(losses[1:period + 1]) / period
    out = [50.0] * period
    for i in range(period, len(values)):
        if i > period:
            avg_g = (avg_g * (period - 1) + gains[i]) / period
            avg_l = (avg_l * (period - 1) + losses[i]) / period
        if avg_l == 0:
            out.append(100.0)
        else:
            rs = avg_g / avg_l
            out.append(100.0 - (100.0 / (1.0 + rs)))
    return out

def macd_hist(values):
    e12 = ema(values, 12)
    e26 = ema(values, 26)
    n = min(len(e12), len(e26))
    macd_line = [e12[-n + i] - e26[-n + i] for i in range(n)]
    sig = ema(macd_line, 9)
    return [macd_line[i] - sig[i] for i in range(len(sig))]

def bollinger(values, period=20, mult=2.0):
    if len(values) < period:
        m = values[-1]
        return m, m, m
    w = values[-period:]
    mid = sum(w) / period
    std = (sum((x - mid) ** 2 for x in w) / period) ** 0.5
    return mid + mult * std, mid, mid - mult * std

def atr(highs, lows, closes, period=14):
    if len(closes) <= period + 1:
        return abs(closes[-1] - closes[-2]) if len(closes) > 1 else 1.0
    trs = []
    for i in range(1, len(closes)):
        trs.append(max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1])))
    return sum(trs[-period:]) / period

def adx(highs, lows, closes, period=14):
    if len(closes) <= period + 2:
        return 20.0
    trs, plus_dm, minus_dm = [], [], []
    for i in range(1, len(closes)):
        up = highs[i] - highs[i - 1]
        down = lows[i - 1] - lows[i]
        plus_dm.append(up if (up > down and up > 0) else 0.0)
        minus_dm.append(down if (down > up and down > 0) else 0.0)
        trs.append(max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1])))
    atr_s = sum(trs[-period:]) / period
    if atr_s == 0:
        return 0.0
    pdi = 100.0 * (sum(plus_dm[-period:]) / period) / atr_s
    mdi = 100.0 * (sum(minus_dm[-period:]) / period) / atr_s
    return 100.0 * abs(pdi - mdi) / (pdi + mdi) if (pdi + mdi) != 0 else 0.0

def find_pivots(highs, lows, left=3, right=3, lookback=90):
    ph, pl = [], []
    start = max(left, len(highs) - lookback)
    end = len(highs) - right
    for i in range(start, end):
        window_h = highs[i - left:i + right + 1]
        window_l = lows[i - left:i + right + 1]
        if highs[i] == max(window_h):
            ph.append((i, highs[i]))
        if lows[i] == min(window_l):
            pl.append((i, lows[i]))
    return ph, pl

def detect_divergence(closes, highs, lows, rsi_vals):
    ph, pl = find_pivots(highs, lows, left=3, right=3, lookback=90)
    bull_div = False
    bear_div = False
    if len(pl) >= 2:
        i1, p1 = pl[-2]
        i2, p2 = pl[-1]
        if i2 - i1 >= 4 and p2 < p1 * 0.999 and rsi_vals[i2] > rsi_vals[i1] + 1.5:
            if min(rsi_vals[i1], rsi_vals[i2]) < 45:
                bull_div = True
    if len(ph) >= 2:
        i1, p1 = ph[-2]
        i2, p2 = ph[-1]
        if i2 - i1 >= 4 and p2 > p1 * 1.001 and rsi_vals[i2] < rsi_vals[i1] - 1.5:
            if max(rsi_vals[i1], rsi_vals[i2]) > 55:
                bear_div = True
    return bull_div, bear_div

def support_resistance(highs, lows, lookback=50):
    sub_h = highs[-lookback - 2:-2]
    sub_l = lows[-lookback - 2:-2]
    if not sub_h or not sub_l:
        return highs[-1], lows[-1]
    return max(sub_h), min(sub_l)

def higher_trend(cfg, tf):
    if tf == "15m":
        htf = "1h"
    elif tf == "1h":
        htf = "1d"
    else:
        return True, False, "روزانه (بدون فیلتر بالاتر)"
    try:
        h = get_data(cfg, htf)[:-1]
        if len(h) < 55:
            return True, False, f"داده {htf} کم"
        cl = [x[4] for x in h]
        e20 = ema(cl, 20)[-1]
        e50 = ema(cl, 50)[-1]
        up = cl[-1] > e50 and e20 >= e50
        down = cl[-1] < e50 and e20 <= e50
        return up, down, htf
    except Exception as e:
        print("HTF error:", e)
        return True, False, "خطا"

def analyze(cfg, tf, state):
    name = cfg["name"]
    data = get_data(cfg, tf)
    if len(data) < 210:
        return None

    closed = data[:-1]
    live_price = data[-1][4]
    candle_time = closed[-1][0]

    closes = [x[4] for x in closed]
    highs = [x[2] for x in closed]
    lows = [x[3] for x in closed]
    vols = [x[5] for x in closed]

    e20 = ema(closes, 20)
    e50 = ema(closes, 50)
    e200 = ema(closes, 200)
    rsi14 = rsi(closes, 14)
    hist = macd_hist(closes)
    bb_up, bb_mid, bb_low = bollinger(closes, 20, 2.0)
    atr14 = atr(highs, lows, closes, 14)
    adx14 = adx(highs, lows, closes, 14)

    resistance, support = support_resistance(highs, lows, lookback=50)
    bull_div, bear_div = detect_divergence(closes, highs, lows, rsi14)

    daily_up, daily_down, htf_label = higher_trend(cfg, tf)

    price = closes[-1]
    prev_close = closes[-2]
    ma20, ma50, ma200 = e20[-1], e50[-1], e200[-1]
    r = rsi14[-1]
    h0, h1_prev = hist[-1], hist[-2]
    avg_vol = sum(vols[-20:]) / 20 if len(vols) >= 20 else 0
    vol_ok = vols[-1] > avg_vol if avg_vol > 0 else True

    breakout_up = price > resistance and prev_close <= resistance and vol_ok
    breakdown_down = price < support and prev_close >= support and vol_ok

    buy_score = 0
    buy_reasons = []
    if price > ma200 and ma50 > ma200:
        buy_score += 20
        buy_reasons.append("روند صعودی ✅")
    if daily_up:
        buy_score += 15
        buy_reasons.append(f"تأیید {htf_label} ✅")
    if price <= ma20 or price <= bb_low or breakout_up:
        buy_score += 20
        buy_reasons.append("اصلاح/شکست ✅")
    if r > 50:
        buy_score += 10
        buy_reasons.append(f"RSI={r:.1f} ✅")
    if h0 > 0:
        buy_score += 10
        buy_reasons.append("MACD+ ✅")
    if vol_ok:
        buy_score += 10
        buy_reasons.append("حجم بالا ✅")
    if adx14 >= 20:
        buy_score += 5
        buy_reasons.append(f"ADX={adx14:.1f} ✅")
    if bull_div:
        buy_score += 10
        buy_reasons.append("واگرایی مثبت 🔄")

    sell_score = 0
    sell_reasons = []
    if price < ma200 and ma50 < ma200:
        sell_score += 20
        sell_reasons.append("روند نزولی ✅")
    if daily_down:
        sell_score += 15
        sell_reasons.append(f"تأیید {htf_label} ✅")
    if price >= ma20 or price >= bb_up or breakdown_down:
        sell_score += 20
        sell_reasons.append("برگشت/شکست ✅")
    if r < 50:
        sell_score += 10
        sell_reasons.append(f"RSI={r:.1f} ✅")
    if h0 < 0:
        sell_score += 10
        sell_reasons.append("MACD- ✅")
    if vol_ok:
        sell_score += 10
        sell_reasons.append("حجم بالا ✅")
    if adx14 >= 20:
        sell_score += 5
        sell_reasons.append(f"ADX={adx14:.1f} ✅")
    if bear_div:
        sell_score += 10
        sell_reasons.append("واگرایی منفی 🔄")

    key = f"{cfg['symbol']}|{tf}"
    last_sent = state.get(key, {})

    if IS_MANUAL:
        return (
            f"🔔 <b>{name} | {tf}</b>\n"
            f"قیمت: <b>{live_price:.2f}</b> (بسته: {price:.2f})\n"
            f"حمایت: {support:.2f} | مقاومت: {resistance:.2f}\n"
            f"RSI: {r:.1f} | MACD: {h0:.3f} | ADX: {adx14:.1f}\n"
            f"امتیاز خرید: {buy_score}/100 | فروش: {sell_score}/100\n"
            f"واگرایی: {'مثبت 🔄' if bull_div else 'منفی 🔄' if bear_div else 'ندارد'}"
        )

    setup_buy_pullback = (
        buy_score >= 80 and (price > ma200 and ma50 > ma200)
        and (price <= ma20 or price <= bb_low) and h0 > 0
    )
    setup_buy_breakout = (
        buy_score >= 75 and breakout_up and (price > ma200 or h0 > 0)
    )
    setup_buy_div = (
        bull_div and r < 45 and (price <= bb_low * 1.01 or price <= ma20 * 0.995)
    )

    if setup_buy_pullback or setup_buy_breakout or setup_buy_div:
        if last_sent.get("type") == "BUY" and last_sent.get("candle") == candle_time:
            return None
        state[key] = {"type": "BUY", "candle": candle_time, "time": datetime.utcnow().isoformat()}
        setup_name = "اصلاحی" if setup_buy_pullback else "شکست مقاومت 🚀" if setup_buy_breakout else "واگرایی مثبت 🔄"
        sl = min(price - 1.5 * atr14, support * 0.998) if setup_buy_div else price - 1.5 * atr14
        tp = price + 2.25 * atr14
        return (
            f"🟢 <b>خرید ({setup_name}) - {name} | {tf}</b>\n"
            f"امتیاز: <b>{buy_score}/100</b>\n"
            f"ورود: <b>{price:.2f}</b>\nحد ضرر: <b>{sl:.2f}</b>\nحد سود: <b>{tp:.2f}</b>\n"
            f"حمایت/مقاومت: {support:.2f} / {resistance:.2f}\n"
            f"{' | '.join(buy_reasons)}\n"
            f"⚠️ ریسک هر معامله حداکثر ۱٪ حساب سنت."
        )

    setup_sell_pullback = (
        sell_score >= 80 and (price < ma200 and ma50 < ma200)
        and (price >= ma20 or price >= bb_up) and h0 < 0
    )
    setup_sell_breakdown = (
        sell_score >= 75 and breakdown_down and (price < ma200 or h0 < 0)
    )
    setup_sell_div = (
        bear_div and r > 55 and (price >= bb_up * 0.99 or price >= ma20 * 1.005)
    )

    if setup_sell_pullback or setup_sell_breakdown or setup_sell_div:
        if last_sent.get("type") == "SELL" and last_sent.get("candle") == candle_time:
            return None
        state[key] = {"type": "SELL", "candle": candle_time, "time": datetime.utcnow().isoformat()}
        setup_name = "اصلاحی" if setup_sell_pullback else "شکست حمایت 🚀" if setup_sell_breakdown else "واگرایی منفی 🔄"
        sl = max(price + 1.5 * atr14, resistance * 1.002) if setup_sell_div else price + 1.5 * atr14
        tp = price - 2.25 * atr14
        return (
            f"🔴 <b>فروش ({setup_name}) - {name} | {tf}</b>\n"
            f"امتیاز: <b>{sell_score}/100</b>\n"
            f"ورود: <b>{price:.2f}</b>\nحد ضرر: <b>{sl:.2f}</b>\nحد سود: <b>{tp:.2f}</b>\n"
            f"حمایت/مقاومت: {support:.2f} / {resistance:.2f}\n"
            f"{' | '.join(sell_reasons)}\n"
            f"⚠️ ریسک هر معامله حداکثر ۱٪ حساب سنت."
        )

    return None

def main():
    state = load_state()
    messages = []
    for cfg in ASSETS:
        for tf in cfg.get("timeframes", []):
            try:
                res = analyze(cfg, tf, state)
                if res:
                    messages.append(res)
            except Exception as e:
                print("Error on", cfg["name"], tf, e)
                if IS_MANUAL:
                    messages.append(f"⚠️ خطا {cfg['name']} {tf}: {e}")

    if IS_MANUAL and not messages:
        messages.append("✅ ربات فعال است اما سیگنال جدیدی نیست.")
    save_state(state)
    if messages:
        send_telegram("\n\n────────────\n\n".join(messages))
    else:
        print("No signal this run.")

if __name__ == "__main__":
    main()
