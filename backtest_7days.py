# -*- coding: utf-8 -*-
"""
Честный пошаговый (Walk-Forward, БЕЗ заглядывания в будущее) 7-дневный бэктест ICT-бота:
- Золото (XAUUSD) с реальным историческим SMT по Серебру (XAGUSD).
- Биткоин (BTC-USDT) с реальным историческим SMT по Эфиру (ETH-USDT).
- Проверка TP1 (+1.25R -> перевод стопа в БУ), TP2 (+2.20R -> стоп на TP1), TP3 (>= +3.2R) и Стоп-лосса по минутным свечам M1.
"""

from __future__ import annotations

import datetime
import json
import time
from dataclasses import asdict, dataclass
from typing import Dict, List, Optional, Tuple

import requests

from config import BASE_DIR, load_settings, update_setting
from data_feed import Bar, ICTAssetData, _fetch_swissquote_mid, _shift_bars, aggregate_bars
from ict_engine import analyze_ict_full

_S = requests.Session()
_S.headers.update({"User-Agent": "ICTBacktest/1.0"})


def fetch_bingx_spot_paginated(symbol: str, interval: str, total_bars: int, period_sec: int) -> List[Bar]:
    url = "https://open-api.bingx.com/openApi/spot/v1/market/kline"
    collected: Dict[int, Bar] = {}
    end_ms: Optional[int] = None
    for _ in range((total_bars // 450) + 5):
        params: Dict[str, object] = {"symbol": symbol, "interval": interval, "limit": 500}
        if end_ms is not None:
            params["endTime"] = end_ms
        r = _S.get(url, params=params, timeout=15)
        r.raise_for_status()
        rows = r.json().get("data") or []
        if not rows:
            break
        batch = []
        for row in rows:
            b = Bar(int(row[0]) // 1000, float(row[1]), float(row[2]), float(row[3]), float(row[4]), float(row[5]))
            collected[b.timestamp] = b
            batch.append(b)
        oldest = min(x.timestamp for x in batch)
        if len(collected) >= total_bars:
            break
        nxt = (oldest - period_sec) * 1000
        if end_ms is not None and nxt >= end_ms:
            break
        end_ms = nxt
        time.sleep(0.06)
    out = [collected[k] for k in sorted(collected.keys())]
    return out[-total_bars:] if len(out) > total_bars else out


def fetch_bingx_swap_paginated(symbol: str, interval: str, total_bars: int, period_sec: int) -> List[Bar]:
    url = "https://open-api.bingx.com/openApi/swap/v3/quote/klines"
    collected: Dict[int, Bar] = {}
    end_ms: Optional[int] = None
    for _ in range((total_bars // 450) + 5):
        params: Dict[str, object] = {"symbol": symbol, "interval": interval, "limit": 1000}
        if end_ms is not None:
            params["endTime"] = end_ms
        rows = []
        for attempt in range(3):
            try:
                r = _S.get(url, params=params, timeout=15)
                r.raise_for_status()
                rows = r.json().get("data") or []
                if rows:
                    break
            except Exception:
                pass
            time.sleep(0.8 * (attempt + 1))
        if not rows:
            break
        batch = []
        for row in rows:
            b = Bar(int(row["time"]) // 1000, float(row["open"]), float(row["high"]), float(row["low"]), float(row["close"]), float(row.get("volume", 0.0)))
            collected[b.timestamp] = b
            batch.append(b)
        oldest = min(x.timestamp for x in batch)
        if len(collected) >= total_bars:
            break
        nxt = (oldest - period_sec) * 1000
        if end_ms is not None and nxt >= end_ms:
            break
        end_ms = nxt
        time.sleep(0.18)
    out = [collected[k] for k in sorted(collected.keys())]
    return out[-total_bars:] if len(out) > total_bars else out


@dataclass
class SimTrade:
    asset: str
    direction: int
    direction_str: str
    model: str
    entry_time: str
    exit_time: str
    entry_price: float
    initial_stop: float
    current_stop: float
    tp1: float
    tp2: float
    tp3: float
    status: str         # "OPEN", "TP1_BE", "TP2_LOCKED", "CLOSED"
    exit_reason: str
    realized_r: float
    realized_usd: float


def _build_pit(higher_bars: List[Bar], m15_slice: List[Bar], period_sec: int, upto_ts: int) -> List[Bar]:
    closed = [b for b in higher_bars if (b.timestamp + period_sec) <= upto_ts]
    cur_bucket = ((upto_ts - 1) // period_sec) * period_sec
    in_cur = [b for b in m15_slice if b.timestamp >= cur_bucket and (b.timestamp + 900) <= upto_ts]
    if in_cur:
        closed.append(
            Bar(cur_bucket, in_cur[0].open, max(x.high for x in in_cur), min(x.low for x in in_cur), in_cur[-1].close, sum(x.volume for x in in_cur))
        )
    return closed[-120:]


def _step_trade(tr: SimTrade, m1_bars: List[Bar]) -> bool:
    d = tr.direction
    risk_d = max(abs(tr.entry_price - tr.initial_stop), 1e-8)
    tz3 = datetime.timezone(datetime.timedelta(hours=3))
    for b in m1_bars:
        pts = [b.low, b.high] if b.close >= b.open else [b.high, b.low]
        for p in pts:
            if (d == 1 and p <= tr.current_stop) or (d == -1 and p >= tr.current_stop):
                if tr.status == "OPEN":
                    tr.realized_r = -1.0
                    tr.exit_reason = "Стоп-лосс NRT (-1.0R)"
                elif tr.status == "TP1_BE":
                    tr.realized_r = round((1.0 / 3.0) * 1.25, 2)
                    tr.exit_reason = "TP1 + Безубыток остатка (+0.42R)"
                else:
                    tr.realized_r = round((1.0 / 3.0) * 1.25 + (1.0 / 3.0) * 2.20 + (1.0 / 3.0) * 1.25, 2)
                    tr.exit_reason = "TP1 + TP2 + Трейлинг на TP1 (+1.57R)"
                tr.realized_usd = round(tr.realized_r * 10.0, 2)
                tr.status = "CLOSED"
                tr.exit_time = datetime.datetime.fromtimestamp(b.timestamp, tz3).strftime("%Y-%m-%d %H:%M")
                return True
            if (d == 1 and p >= tr.tp3) or (d == -1 and p <= tr.tp3):
                r3 = abs(tr.tp3 - tr.entry_price) / risk_d
                tr.realized_r = round((1.25 + 2.20 + r3) / 3.0, 2)
                tr.realized_usd = round(tr.realized_r * 10.0, 2)
                tr.status = "CLOSED"
                tr.exit_reason = f"Полный тейк TP1+TP2+TP3 (+{tr.realized_r:.2f}R)"
                tr.exit_time = datetime.datetime.fromtimestamp(b.timestamp, tz3).strftime("%Y-%m-%d %H:%M")
                return True
            if ((d == 1 and p >= tr.tp2) or (d == -1 and p <= tr.tp2)) and tr.status in ("OPEN", "TP1_BE"):
                tr.status = "TP2_LOCKED"
                tr.current_stop = tr.tp1
            elif ((d == 1 and p >= tr.tp1) or (d == -1 and p <= tr.tp1)) and tr.status == "OPEN":
                tr.status = "TP1_BE"
                tr.current_stop = tr.entry_price
    return False


def simulate_asset(
    asset: str,
    disp: str,
    smt_asset: str,
    smt_disp: str,
    d1: List[Bar],
    h4: List[Bar],
    h1: List[Bar],
    m15: List[Bar],
    m1: List[Bar],
    smt_h1: List[Bar],
    smt_m15: List[Bar],
    daytime_only: bool,
    days: int = 7,
    stats: Optional[Dict[str, int]] = None,
) -> List[SimTrade]:
    tz3 = datetime.timezone(datetime.timedelta(hours=3))
    window_start = m15[-1].timestamp - days * 86400
    m1_map: Dict[int, List[Bar]] = {}
    for b in m1:
        m1_map.setdefault((b.timestamp // 900) * 900, []).append(b)

    closed: List[SimTrade] = []
    active: Optional[SimTrade] = None
    last_sig_dir: Dict[int, int] = {1: 0, -1: 0}

    # Ускорение индексации smt_m15, 288m, m5 и m1 (100% соответствие боевому боту!)
    all_288m = aggregate_bars(h1, 17280)
    m5_all = aggregate_bars(m1, 300)
    smt_idx = 0
    m1_ptr = 0
    m5_ptr = 0
    for idx, bm15 in enumerate(m15):
        if bm15.timestamp < window_start:
            continue
        if idx == len(m15) - 1:
            break
        close_ts = bm15.timestamp + 900

        if active is not None:
            intrabar = m1_map.get(bm15.timestamp) or [bm15]
            if _step_trade(active, intrabar):
                closed.append(active)
                active = None

        while smt_idx < len(smt_m15) and smt_m15[smt_idx].timestamp <= bm15.timestamp:
            smt_idx += 1
        while m1_ptr < len(m1) and m1[m1_ptr].timestamp < close_ts:
            m1_ptr += 1
        while m5_ptr < len(m5_all) and m5_all[m5_ptr].timestamp < close_ts:
            m5_ptr += 1

        m15_sl = m15[max(0, idx - 120) : idx + 1]
        smt_m15_sl = smt_m15[max(0, smt_idx - 120) : smt_idx]
        h1_sl = _build_pit(h1, m15_sl, 3600, close_ts)
        h4_sl = _build_pit(h4, m15_sl, 14400, close_ts)
        b288_sl = _build_pit(all_288m, m15_sl, 17280, close_ts)
        d1_sl = _build_pit(d1, m15_sl, 86400, close_ts)
        smt_h1_sl = _build_pit(smt_h1, smt_m15_sl, 3600, close_ts)
        m1_sl = m1[max(0, m1_ptr - 400) : m1_ptr]
        m5_sl = m5_all[max(0, m5_ptr - 400) : m5_ptr]

        snap = ICTAssetData(
            asset=asset,
            display_name=disp,
            source_label="Historical Hybrid Walk-Forward",
            last_price=bm15.close,
            bars_d1=d1_sl,
            bars_288m=b288_sl,
            bars_h4=h4_sl,
            bars_h1=h1_sl,
            bars_m15=m15_sl,
            bars_m5=m5_sl,
            bars_m1=m1_sl,
            smt_asset=smt_asset,
            smt_display_name=smt_disp,
            smt_last_price=smt_m15_sl[-1].close if smt_m15_sl else 0.0,
            smt_bars_h1=smt_h1_sl,
            smt_bars_m15=smt_m15_sl,
            fetched_at=float(close_ts),
        )
        analysis = analyze_ict_full(snap)
        if stats is not None:
            stats["analyses"] = stats.get("analyses", 0) + 1
            wp = analysis.wave_params_by_tf or {}
            if any(v is not None for v in wp.values()):
                stats["with_wave_params"] = stats.get("with_wave_params", 0) + 1
            for tf, val in wp.items():
                key = f"wave_params_{tf}"
                stats[key] = stats.get(key, 0) + (1 if val is not None else 0)
        sig = analysis.signal
        if sig is not None:
            if daytime_only:
                hr = datetime.datetime.fromtimestamp(close_ts, tz3).hour
                if not (8 <= hr < 23):
                    continue
            if active is not None:
                continue  # Не дёргаем и не закрываем открытую сделку ICT раньше времени!
            if (close_ts - last_sig_dir[sig.direction]) < 2700:
                continue

            active = SimTrade(
                asset=asset,
                direction=sig.direction,
                direction_str="LONG" if sig.direction == 1 else "SHORT",
                model=sig.model_name_ru,
                entry_time=datetime.datetime.fromtimestamp(close_ts, tz3).strftime("%Y-%m-%d %H:%M"),
                exit_time="",
                entry_price=sig.entry_price,
                initial_stop=sig.stop_loss,
                current_stop=sig.stop_loss,
                tp1=sig.tp1,
                tp2=sig.tp2,
                tp3=sig.tp3,
                status="OPEN",
                exit_reason="",
                realized_r=0.0,
                realized_usd=0.0,
            )
            last_sig_dir[sig.direction] = close_ts
    return closed


def main() -> None:
    print("1/4 Загрузка истории Золота (XAUUSD) за 7+ суток...", flush=True)
    g_d1 = fetch_bingx_swap_paginated("NCCOGOLD2USD-USDT", "1d", 90, 86400)
    g_h4 = fetch_bingx_swap_paginated("NCCOGOLD2USD-USDT", "4h", 200, 14400)
    g_h1 = fetch_bingx_swap_paginated("NCCOGOLD2USD-USDT", "1h", 400, 3600)
    g_m15 = fetch_bingx_swap_paginated("NCCOGOLD2USD-USDT", "15m", 900, 900)
    g_m1 = fetch_bingx_swap_paginated("NCCOGOLD2USD-USDT", "1m", 10500, 60)

    sq = _fetch_swissquote_mid("XAU/USD")
    if sq and g_m1 and abs(sq - g_m1[-1].close) < 80.0:
        dlt = sq - g_m1[-1].close
        g_d1, g_h4, g_h1, g_m15, g_m1 = (_shift_bars(x, dlt, 2) for x in (g_d1, g_h4, g_h1, g_m15, g_m1))

    print("2/4 Загрузка истории Серебра (XAGUSD) для исторического SMT...", flush=True)
    s_h1 = fetch_bingx_swap_paginated("NCCOXAG2USD-USDT", "1h", 400, 3600)
    s_m15 = fetch_bingx_swap_paginated("NCCOXAG2USD-USDT", "15m", 900, 900)

    print("3/4 Загрузка истории Биткоина (BTC-USDT) за 7+ суток...", flush=True)
    b_d1 = fetch_bingx_spot_paginated("BTC-USDT", "1d", 90, 86400)
    b_h4 = fetch_bingx_spot_paginated("BTC-USDT", "4h", 200, 14400)
    b_h1 = fetch_bingx_spot_paginated("BTC-USDT", "1h", 400, 3600)
    b_m15 = fetch_bingx_spot_paginated("BTC-USDT", "15m", 900, 900)
    b_m1 = fetch_bingx_spot_paginated("BTC-USDT", "1m", 10500, 60)

    print("4/4 Загрузка истории Эфира (ETH-USDT) для исторического SMT...", flush=True)
    e_h1 = fetch_bingx_spot_paginated("ETH-USDT", "1h", 400, 3600)
    e_m15 = fetch_bingx_spot_paginated("ETH-USDT", "15m", 900, 900)

    out_report = {}
    for sens in ("normal", "strict"):
        update_setting("signal_sensitivity", sens)
        print(f"\n=== РЕЖИМ ФИЛЬТРА ICT: {sens.upper()} ===", flush=True)
        for day_only, lbl in ((True, "daytime_8_23"), (False, "full_24_7")):
            gt = simulate_asset("XAUUSD", "Золото", "XAGUSD", "Серебро", g_d1, g_h4, g_h1, g_m15, g_m1, s_h1, s_m15, day_only)
            bt_list = simulate_asset("BTCUSDT", "Биткоин", "ETHUSDT", "Эфир", b_d1, b_h4, b_h1, b_m15, b_m1, e_h1, e_m15, day_only)
            all_t = gt + bt_list
            w = sum(1 for t in all_t if t.realized_r > 0)
            l = sum(1 for t in all_t if t.realized_r <= 0)
            wr = round(100.0 * w / len(all_t), 1) if all_t else 0.0
            tot_r = round(sum(t.realized_r for t in all_t), 2)
            tot_u = round(sum(t.realized_usd for t in all_t), 2)
            gr = round(sum(t.realized_r for t in gt), 2)
            gw = sum(1 for t in gt if t.realized_r > 0)
            br = round(sum(t.realized_r for t in bt_list), 2)
            bw = sum(1 for t in bt_list if t.realized_r > 0)
            print(
                f"  [{lbl:12s}] Сделок: {len(all_t):2d} (W:{w:2d} / L:{l:2d}) | WR: {wr:5.1f}% | "
                f"Итог: {tot_r:+6.2f}R (${tot_u:+6.2f}) | XAU: {gr:+5.2f}R ({gw}/{len(gt)}) | BTC: {br:+5.2f}R ({bw}/{len(bt_list)})",
                flush=True,
            )
            out_report[f"{sens}_{lbl}"] = {
                "closed": len(all_t), "wins": w, "losses": l, "wr": wr, "total_r": tot_r, "total_usd": tot_u,
                "gold_trades": [asdict(t) for t in gt], "btc_trades": [asdict(t) for t in bt_list],
            }

    update_setting("signal_sensitivity", "normal")
    (BASE_DIR / "backtest_7days_result.json").write_text(json.dumps(out_report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\nОтчёт сохранён в backtest_7days_result.json", flush=True)


if __name__ == "__main__":
    main()
