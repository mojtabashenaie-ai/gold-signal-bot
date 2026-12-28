import os
import json
import re
import time
import requests
from datetime import datetime

_raw = os.environ.get("TELEGRAM_TOKEN") or ""
_m = re.search(r"\d{6,12}:[A-Za-z0-9_-]{20,}", _raw)
TOKEN = _m.group(0) if _m else _raw.strip()
if TOKEN.startswith("bot"):
    TOKEN = TOKEN[3:]
CHAT_ID = (os.environ.get("TELEGRAM_CHAT_ID") or "").strip()
IS_MANUAL = False
STATE_FILE = "state.json"
COOLDOWN_SECONDS = 6 * 3600  # قفل ۶ ساعته برای جلوگیری از سیگنال تکراری

# فقط ۳ دارایی: انس طلا، بیت‌کوین، اتریوم | فقط تایم ۱ ساعته و روزانه
ASSETS = [
    {"name": "انس طلا جهانی", "type": "yahoo", "symbol": "GC=F", "timeframes": ["1h", "1d"]},
    {"name": "بیت‌کوین", "type": "yahoo", "symbol": "BTC-USD", "timeframes": ["1h", "1d"]},
    {"name": "اتریوم", "type": "yahoo", "symbol": "ETH-USD", "timeframes": ["1h", "1d"]},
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

def fmt_price(v):
    if abs(v) >= 1000:
        return f"{v:.2f}"
    elif abs(v) >= 10:
        return f"{v:.3f}"
    else:
        return f"{v:.5f}"

def send_telegram(text):
    if not TOKEN or not CHAT_ID:
        print("Missing TELEGRAM_TOKEN or TELEGRAM_CHAT_ID")
        return
    try:
        chat_id_int = int(CHAT_ID)
    except ValueError:
        print("Chat ID is not valid integer:", CHAT_ID)
        return
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    chunks = [text[i:i + 3900] for i in range(0, len(text), 3900)]
    for ch in chunks:
        payload = {"chat_id": chat_id_int, "text": ch, "parse_mode": "HTML", "disable_web_page_preview": True}
        try:
            r = requests.post(url, json=payload, timeout=20)
            print("Telegram status:", r.status_code)
        except Exception as e:
            print("Telegram error:", e)

def fetch_yahoo(symbol, interval="1h"):
    ranges = {"1h": "3mo", "1d": "2y"}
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

def support_resistance(highs, lows, lookback=50):
    sub_h = highs[-lookback - 2:-2]
    sub_l = lows[-lookback - 2:-2]
    if not sub_h or not sub_l:
        return highs[-1], lows[-1]
    return max(sub_h), min(sub_l)

def higher_trend(cfg, tf):
    if tf == "1h":
        htf = "1d"
    else:
        return True, False, "روزانه"
    try:
        h = fetch_yahoo(cfg["symbol"], interval=htf)[:-1]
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
    data = fetch_yahoo(cfg["symbol"], interval=tf)
    if len(data) < 210:
        return None

    # فقط کندل بسته‌شده
    closed = data[:-1]
    live_price = data[-1][4]

    opens = [x[1] for x in closed]
    highs = [x[2] for x in closed]
    lows = [x[3] for x in closed]
    closes = [x[4] for x in closed]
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
    daily_up, daily_down, htf_label = higher_trend(cfg, tf)

    price = closes[-1]
    prev_close = closes[-2]
    ma20, ma50, ma200 = e20[-1], e50[-1], e200[-1]
    r = rsi14[-1]
    h0, h1_prev = hist[-1], hist[-2]
    avg_vol = sum(vols[-20:]) / 20 if len(vols) >= 20 else 0
    vol_ok = (avg_vol > 0 and vols[-1] > avg_vol)
    bull_candle = closes[-1] > opens[-1]
    bear_candle = closes[-1] < opens[-1]
    macd_rising = h0 > h1_prev
    macd_falling = h0 < h1_prev

    # بافر 0.3 درصدی برای شکست معتبر
    breakout_up = price > resistance * 1.003 and prev_close <= resistance and vol_ok and bull_candle
    breakdown_down = price < support * 0.997 and prev_close >= support and vol_ok and bear_candle

    buy_score = 0
    buy_reasons = []
    if price > ma200 and ma50 > ma200:
        buy_score += 25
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
    if h0 > 0 and macd_rising:
        buy_score += 15
        buy_reasons.append("MACD+ صعودی ✅")
    if vol_ok:
        buy_score += 10
        buy_reasons.append("حجم بالا ✅")
    if adx14 >= 20:
        buy_score += 5
        buy_reasons.append(f"ADX={adx14:.1f} ✅")

    sell_score = 0
    sell_reasons = []
    if price < ma200 and ma50 < ma200:
        sell_score += 25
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
    if h0 < 0 and macd_falling:
        sell_score += 15
        sell_reasons.append("MACD- نزولی ✅")
    if vol_ok:
        sell_score += 10
        sell_reasons.append("حجم بالا ✅")
    if adx14 >= 20:
        sell_score += 5
        sell_reasons.append(f"ADX={adx14:.1f} ✅")

    key = f"{cfg['symbol']}|{tf}|"
    now_ts = time.time()

    if IS_MANUAL:
        return (
            f"🔔 <b>{name} | {tf}</b>\n"
            f"قیمت: <b>{fmt_price(live_price)}</b> (بسته: {fmt_price(price)})\n"
            f"حمایت: {fmt_price(support)} | مقاومت: {fmt_price(resistance)}\n"
            f"RSI: {r:.1f} | MACD: {h0:.3f} | ADX: {adx14:.1f}\n"
            f"امتیاز خرید: {buy_score}/100 | فروش: {sell_score}/100"
        )

    # شرط خرید مطمئن
    setup_buy = (
        buy_score >= 80
        and (price > ma200 and ma50 > ma200)
        and (price <= ma20 or price <= bb_low or breakout_up)
        and h0 > 0 and macd_rising
        and (bull_candle or breakout_up)
    )
    if setup_buy:
        last = state.get(key + "BUY", 0)
        if now_ts - last < COOLDOWN_SECONDS:
            print(f"Cooldown active for {name} {tf} BUY")
        else:
            state[key + "BUY"] = now_ts
            sl = price - 1.5 * atr14
            tp = price + 2.25 * atr14
            setup_name = "شکست مقاومت 🚀" if breakout_up else "اصلاحی"
            return (
                f"🟢 <b>خرید ({setup_name}) - {name} | {tf}</b>\n"
                f"امتیاز: <b>{buy_score}/100</b>\n"
                f"ورود: <b>{fmt_price(price)}</b>\n"
                f"حد ضرر: <b>{fmt_price(sl)}</b>\n"
                f"حد سود: <b>{fmt_price(tp)}</b>\n"
                f"حمایت/مقاومت: {fmt_price(support)} / {fmt_price(resistance)}\n"
                f"{' | '.join(buy_reasons)}\n"
                f"⚠️ ریسک هر معامله حداکثر ۱٪ حساب سنت."
            )

    # شرط فروش مطمئن
    setup_sell = (
        sell_score >= 80
        and (price < ma200 and ma50 < ma200)
        and (price >= ma20 or price >= bb_up or breakdown_down)
        and h0 < 0 and macd_falling
        and (bear_candle or breakdown_down)
    )
    if setup_sell:
        last = state.get(key + "SELL", 0)
        if now_ts - last < COOLDOWN_SECONDS:
            print(f"Cooldown active for {name} {tf} SELL")
        else:
            state[key + "SELL"] = now_ts
            sl = price + 1.5 * atr14
            tp = price - 2.25 * atr14
            setup_name = "شکست حمایت 🚀" if breakdown_down else "اصلاحی"
            return (
                f"🔴 <b>فروش ({setup_name}) - {name} | {tf}</b>\n"
                f"امتیاز: <b>{sell_score}/100</b>\n"
                f"ورود: <b>{fmt_price(price)}</b>\n"
                f"حد ضرر: <b>{fmt_price(sl)}</b>\n"
                f"حد سود: <b>{fmt_price(tp)}</b>\n"
                f"حمایت/مقاومت: {fmt_price(support)} / {fmt_price(resistance)}\n"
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

    save_state(state)
    if messages:
        send_telegram("\n\n────────────\n\n".join(messages))
    else:
        print("No signal this run.")

if __name__ == "__main__":
    main()
