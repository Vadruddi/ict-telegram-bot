# -*- coding: utf-8 -*-
"""Walk-forward бэктест ICT-бота на окне не меньше 60 дней.

Запуск: python backtest_60days.py [days] [normal|strict]
По умолчанию 60 дней и normal. История BingX: золото/серебро — swap,
BTC/ETH — spot. Сигналы считаются только по закрытым барам на каждом M15,
сделки ведутся по M1 (TP1 +1.25R -> БУ, TP2 +2.20R -> стоп на TP1, TP3 >= +3.2R).
Настройки пишутся в отдельный временный файл, settings.json репозитория не меняется.
"""

from __future__ import annotations

import datetime
import json
import os
import pathlib
import pickle
import sys
import tempfile
import time
from dataclasses import asdict
from typing import Dict, List, Tuple

import config
import backtest_7days as bt
from data_feed import Bar, _fetch_swissquote_mid, _shift_bars, aggregate_bars

MIN_DAYS = 60


def _align_m1(spot_m15: List[Bar], swap_m1: List[Bar]) -> List[Bar]:
    """Пересчитать M1 свопа в уровни спота: сдвиг по закрытию M15-бакета.

    Спотовый M1 на BingX доступен только за 7 дней, поэтому для окна 60+ дней
    исполнение BTC считается по M1 свопа. Сдвиг на каждом 15-минутном бакете
    берётся как spot_m15.close - swap_m15.close, чтобы уровни входа/TP/SL
    совпадали со спотовыми сигналами.
    """
    swap_m15 = {b.timestamp: b for b in aggregate_bars(swap_m1, 900)}
    spot_close = {b.timestamp: b.close for b in spot_m15}
    out: List[Bar] = []
    last_offset = 0.0
    for b in swap_m1:
        bucket = (b.timestamp // 900) * 900
        sw = swap_m15.get(bucket)
        sp = spot_close.get(bucket)
        if sw is not None and sp is not None:
            last_offset = sp - sw.close
        o = last_offset
        out.append(Bar(b.timestamp, b.open + o, b.high + o, b.low + o, b.close + o, b.volume))
    return out


def fetch(days: int) -> Dict[str, List[Bar]]:
    m1n = days * 1440 + 3000
    m15n = days * 96 + 200
    h1n = days * 24 + 360
    h4n = days * 6 + 240
    d1n = days + 120

    print("1/4 Загрузка истории Золота (XAUUSD)...", flush=True)
    g_d1 = bt.fetch_bingx_swap_paginated("NCCOGOLD2USD-USDT", "1d", d1n, 86400)
    g_h4 = bt.fetch_bingx_swap_paginated("NCCOGOLD2USD-USDT", "4h", h4n, 14400)
    g_h1 = bt.fetch_bingx_swap_paginated("NCCOGOLD2USD-USDT", "1h", h1n, 3600)
    g_m15 = bt.fetch_bingx_swap_paginated("NCCOGOLD2USD-USDT", "15m", m15n, 900)
    g_m1 = bt.fetch_bingx_swap_paginated("NCCOGOLD2USD-USDT", "1m", m1n, 60)

    shift = None
    sq = _fetch_swissquote_mid("XAU/USD")
    if sq and g_m1 and abs(sq - g_m1[-1].close) < 80.0:
        dlt = sq - g_m1[-1].close
        shift = round(dlt, 4)
        g_d1, g_h4, g_h1, g_m15, g_m1 = (_shift_bars(x, dlt, 2) for x in (g_d1, g_h4, g_h1, g_m15, g_m1))
    print(f"    золото: D1={len(g_d1)} H4={len(g_h4)} H1={len(g_h1)} M15={len(g_m15)} M1={len(g_m1)} shift={shift}", flush=True)

    print("2/4 Загрузка истории Серебра (XAGUSD) для SMT...", flush=True)
    s_h1 = bt.fetch_bingx_swap_paginated("NCCOXAG2USD-USDT", "1h", h1n, 3600)
    s_m15 = bt.fetch_bingx_swap_paginated("NCCOXAG2USD-USDT", "15m", m15n, 900)

    print("3/4 Загрузка истории Биткоина (BTC-USDT)...", flush=True)
    b_d1 = bt.fetch_bingx_spot_paginated("BTC-USDT", "1d", d1n, 86400)
    b_h4 = bt.fetch_bingx_spot_paginated("BTC-USDT", "4h", h4n, 14400)
    b_h1 = bt.fetch_bingx_spot_paginated("BTC-USDT", "1h", h1n, 3600)
    b_m15 = bt.fetch_bingx_spot_paginated("BTC-USDT", "15m", m15n, 900)
    b_swap_m1 = bt.fetch_bingx_swap_paginated("BTC-USDT", "1m", m1n, 60)
    b_m1 = _align_m1(b_m15, b_swap_m1)
    print(f"    BTC: D1={len(b_d1)} H4={len(b_h4)} H1={len(b_h1)} M15={len(b_m15)} M1={len(b_m1)} (swap M1, aligned to spot)", flush=True)

    print("4/4 Загрузка истории Эфира (ETH-USDT) для SMT...", flush=True)
    e_h1 = bt.fetch_bingx_spot_paginated("ETH-USDT", "1h", h1n, 3600)
    e_m15 = bt.fetch_bingx_spot_paginated("ETH-USDT", "15m", m15n, 900)

    return {
        "g_d1": g_d1, "g_h4": g_h4, "g_h1": g_h1, "g_m15": g_m15, "g_m1": g_m1,
        "s_h1": s_h1, "s_m15": s_m15,
        "b_d1": b_d1, "b_h4": b_h4, "b_h1": b_h1, "b_m15": b_m15, "b_m1": b_m1,
        "e_h1": e_h1, "e_m15": e_m15,
    }


def cache_path(days: int) -> pathlib.Path:
    today = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d")
    return pathlib.Path(tempfile.gettempdir()) / f"ict_backtest_{days}d_data_{today}.pkl"


def load_or_fetch(days: int) -> Dict[str, List[Bar]]:
    path = cache_path(days)
    if path.exists():
        print(f"Кэш данных: {path}", flush=True)
        return pickle.loads(path.read_bytes())
    data = fetch(days)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(pickle.dumps(data))
    tmp.replace(path)
    print(f"Данные сохранены в кэш: {path}", flush=True)
    return data


def _iso(ts: int) -> str:
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _summary(trades: List[bt.SimTrade]) -> Dict[str, object]:
    wins = [t for t in trades if t.realized_r > 0]
    losses = [t for t in trades if t.realized_r <= 0]
    equity = peak = drawdown = 0.0
    gross_win = gross_loss = 0.0
    for t in trades:
        equity += t.realized_r
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
        if t.realized_r > 0:
            gross_win += t.realized_r
        else:
            gross_loss -= t.realized_r
    total_r = round(sum(t.realized_r for t in trades), 2)
    return {
        "closed": len(trades), "wins": len(wins), "losses": len(losses),
        "wr": round(100.0 * len(wins) / len(trades), 1) if trades else 0.0,
        "total_r": total_r, "total_usd": round(sum(t.realized_usd for t in trades), 2),
        "profit_factor": round(gross_win / gross_loss, 2) if gross_loss > 0 else None,
        "max_realized_drawdown_r": round(drawdown, 2),
    }


def run_frame(days: int, sens: str, data: Dict[str, List[Bar]]) -> Dict[str, object]:
    tmp_settings = pathlib.Path(tempfile.gettempdir()) / f"ict_backtest_{os.getpid()}_settings.json"
    config.SETTINGS_PATH = tmp_settings
    config.save_settings({"signal_sensitivity": sens})

    g_m15, b_m15 = data["g_m15"], data["b_m15"]
    out: Dict[str, object] = {
        "days": days, "sensitivity": sens, "fetched_at": _iso(int(time.time())),
        "window": {
            "XAUUSD": {"from": _iso(g_m15[-1].timestamp - days * 86400), "to": _iso(g_m15[-1].timestamp)},
            "BTCUSDT": {"from": _iso(b_m15[-1].timestamp - days * 86400), "to": _iso(b_m15[-1].timestamp)},
        },
        "limits": "Closed virtual R on M1; open trades at window end excluded; constant gold shift to spot; BTC M1 from BingX swap aligned to spot per closed M15 bucket (spot M1 API only keeps 7 days); no funding/liquidation/fees beyond bot TP/SL model.",
    }
    for day_only, label in ((False, "full_24_7"), (True, "daytime_8_23")):
        t0 = time.time()
        g_stats: Dict[str, int] = {}
        b_stats: Dict[str, int] = {}
        gt = bt.simulate_asset(
            "XAUUSD", "Золото", "XAGUSD", "Серебро",
            data["g_d1"], data["g_h4"], data["g_h1"], g_m15, data["g_m1"],
            data["s_h1"], data["s_m15"], day_only, days=days, stats=g_stats,
        )
        bt_list = bt.simulate_asset(
            "BTCUSDT", "Биткоин", "ETHUSDT", "Эфир",
            data["b_d1"], data["b_h4"], data["b_h1"], b_m15, data["b_m1"],
            data["e_h1"], data["e_m15"], day_only, days=days, stats=b_stats,
        )
        all_t = gt + bt_list
        total = _summary(all_t)
        gold = _summary(gt)
        btc = _summary(bt_list)
        print(
            f"[{sens} {label}] closed={total['closed']} WR={total['wr']}% R={total['total_r']:+} "
            f"PF={total['profit_factor']} DD={total['max_realized_drawdown_r']} | "
            f"XAU {gold['closed']} {gold['total_r']:+}R | BTC {btc['closed']} {btc['total_r']:+}R "
            f"({round(time.time() - t0, 1)}s)",
            flush=True,
        )
        out[label] = {
            "all": total, "XAUUSD": gold, "BTCUSDT": btc,
            "stats": {"XAUUSD": g_stats, "BTCUSDT": b_stats},
            "gold_trades": [asdict(t) for t in gt],
            "btc_trades": [asdict(t) for t in bt_list],
        }
    return out


def main() -> None:
    args = sys.argv[1:]
    days = int(args[0]) if args else MIN_DAYS
    senses = args[1:] or ["normal", "strict"]
    if days < MIN_DAYS:
        raise SystemExit(f"Минимальное окно бэктеста — {MIN_DAYS} дней, запрошено {days}")
    prefetch = senses == ["prefetch"]
    if not prefetch and any(s not in ("normal", "strict") for s in senses):
        raise SystemExit("Чувствительность: normal или strict")
    data = load_or_fetch(days)
    if prefetch:
        return
    for sens in senses:
        result = run_frame(days, sens, data)
        path = pathlib.Path(tempfile.gettempdir()) / f"ict_backtest_{days}d_{sens}.json"
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Отчёт: {path}", flush=True)


if __name__ == "__main__":
    main()
