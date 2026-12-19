# -*- coding: utf-8 -*-
"""
ГИБРИДНОЕ ЯДРО v2.1: Полная система Гленна Нили (NEoWave + Neely River + M.O.A.T.)
+ 2 проверенных 30-дневным тестом инструмента ICT (Свипы и запоздалый H1 Type 1 удалены):
  1. SMT Divergence (Золото vs Серебро XAGUSD и Биткоин vs Эфир ETH-USDT на H1 и M15) — щит от ложных пробоев.
  2. Имбалансы FVG (H1 и M15) — подтверждение реального импульса + щит от входа в стену встречного FVG.

Правила гибрида:
- Полное совпадение Top-Down кружочка Нили (🟢 БЫЧИЙ / 🔴 МЕДВЕЖИЙ / 🟡 НЕЙТРАЛЬНЫЙ) с первым ботом 1-в-1.
- Строгий запрет входа против цвета кружочка Нили (на 🟢 только LONG, на 🔴 только SHORT, на 🟡 можно в обе стороны).
- Щит SMT: встречная SMT-дивергенция против сигнала жёстко блокирует вход.
- Щит FVG: запрещён вход прямо в встречный имбаланс FVG в пределах 1.0 ATR перед ценой.
- Сетапы входа: поток H1 Neely River (Bargain Hunters / Ускорение) + M15 NEoWave Type 1 (с обязательным свежим/близким FVG).
- В режиме «Строгий A+» свежий/близкий попутный FVG обязателен для ВСЕХ входов.
"""

from __future__ import annotations

import datetime
import math
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from config import load_settings
from data_feed import Bar, ICTAssetData
from neowave_engine import NEoWaveReport, analyze_neowave
from wave_chart import WaveChart, build_wave_chart, from_log2, to_log2


@dataclass
class RiverChannel:
    environment: str            # "RIVER_UP", "RIVER_DOWN", "LAKE"
    environment_ru: str
    slope_log2_per_unit: float
    width_log2: float
    river_speed_pct: float
    north_bank: float
    upper_horizon: float
    center_line: float
    lower_horizon: float
    south_bank: float
    position_in_river_pct: float
    zone_ru: str


@dataclass
class MOATProfile:
    oscillator: float
    state_ru: str
    nearest_support_zone: Optional[Tuple[float, float]]
    nearest_resistance_zone: Optional[Tuple[float, float]]
    in_fast_vacuum: bool


@dataclass
class NeelyRiverState:
    timeframe: str
    river: RiverChannel
    motion_line_dir: int
    motion_stop_price: float
    dominant_group_code: str
    dominant_group_ru: str
    pullback_retracement_pct: float


@dataclass
class FVGZone:
    direction: int              # +1 бычий имбаланс (поддержка), -1 медвежий имбаланс (сопротивление)
    timeframe: str              # "M15" или "H1"
    low: float
    high: float
    mid: float
    created_ts: int


@dataclass
class SMTResult:
    direction: int              # +1 бычья SMT, -1 медвежья SMT, 0 нет
    timeframes: List[str]
    summary_ru: str
    details_ru: str


@dataclass
class SweepInfo:
    direction: int              # +1 снят лой (бычий свип), -1 снят хай (медвежий свип)
    timeframe: str
    level: float
    extreme: float
    label_ru: str


@dataclass
class ICTTradeSignal:
    signal_id: str
    asset: str
    display_name: str
    direction: int
    direction_str: str
    entry_timeframe: str
    created_ts: float
    entry_price: float
    stop_loss: float
    tp1: float
    tp2: float
    tp3: float
    rr_ratio: float
    confidence_score: float
    risk_percent_used: float
    risk_usd: float
    position_size_label: str
    model_name_ru: str
    reasons_ru: List[str]
    neely_badge: str = "🟡 нейтрал"
    ict_confirmations: List[str] = field(default_factory=list)
    futures_stop_loss: Optional[float] = None
    futures_basis: Optional[float] = None
    futures_source_label: str = ""


@dataclass
class FullICTAnalysis:
    data: ICTAssetData
    # Полный блок Гленна Нили (1-в-1 с первым ботом)
    neo_d1: NEoWaveReport
    neo_288m: NEoWaveReport
    neo_h1: NEoWaveReport
    neo_m15: NEoWaveReport
    nrt_h1: NeelyRiverState
    nrt_m15: NeelyRiverState
    moat: MOATProfile
    neely_top_down_dir: int
    neely_top_down_label: str
    # 3 инструмента ICT (SMT, Свипы, Имбалансы FVG)
    smt: SMTResult
    sweeps: List[SweepInfo]
    fvgs_m15: List[FVGZone]
    fvgs_h1: List[FVGZone]
    signal: Optional[ICTTradeSignal]
    watch_hint_ru: str


def is_gold_forex_weekend(now_utc: Optional[datetime.datetime] = None) -> bool:
    """Форекс-рынок золота (XAUUSD) закрыт с пятницы 22:00 UTC до воскресенья 23:00 UTC."""
    dt = now_utc or datetime.datetime.now(datetime.timezone.utc)
    wd, hr = dt.weekday(), dt.hour
    return (wd == 4 and hr >= 22) or wd == 5 or (wd == 6 and hr < 23)


def _round_p(asset: str, p: float) -> float:
    return round(p, 2) if asset in ("XAUUSD", "ETHUSDT") else round(p, 1)


def _fmt_p(asset: str, p: float) -> str:
    return f"{p:.2f}" if asset in ("XAUUSD", "ETHUSDT") else f"{p:.1f}"


# =====================================================================
# 1. ПОЛНОЕ ЯДРО NEELY RIVER + MOAT (1-В-1 С ПЕРВЫМ БОТОМ НИЛИ)
# =====================================================================

def _compute_river_channel(chart: WaveChart, current_price: float) -> RiverChannel:
    if chart.monowaves:
        u0 = chart.monowaves[0].start_unit
        pts = [pt for pt in chart.points if pt.time_unit >= u0]
    else:
        pts = chart.points[-46:] if len(chart.points) > 46 else chart.points
    if len(pts) < 6:
        p = current_price
        return RiverChannel("LAKE", "Озеро (боковой баланс)", 0.0, 0.01, 100.0, p * 1.01, p * 1.005, p, p * 0.995, p * 0.99, 50.0, "Середина")

    xs = [float(pt.time_unit) for pt in pts]
    ys = [pt.log2_price for pt in pts]
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    den = sum((x - mx) ** 2 for x in xs) or 1.0
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den
    inter = my - slope * mx
    sres = sorted(y - (slope * x + inter) for x, y in zip(xs, ys))
    lo_r = sres[max(0, int(0.04 * (n - 1)))]
    hi_r = sres[min(n - 1, int(0.96 * (n - 1)))]
    width = max(hi_r - lo_r, 1e-5)

    u_start, u_end = pts[0].time_unit, pts[-1].time_unit
    south_end = (slope * u_end + inter) + lo_r
    pos_pct = ((to_log2(current_price) - south_end) / width) * 100.0

    drift = slope * max(1, u_end - u_start)
    if abs(drift) < 0.38 * width:
        env, env_ru = "LAKE", "Озеро (боковой баланс)"
    elif drift > 0:
        env, env_ru = "RIVER_UP", "Восходящая Река (приток вверх)"
    else:
        env, env_ru = "RIVER_DOWN", "Нисходящая Река (отток вниз)"

    monos = chart.monowaves
    if len(monos) >= 6:
        med_spd = sorted(m.speed_log2 for m in monos)[len(monos) // 2] or 1e-6
        rec_spd = monos[-1].speed_log2 * 0.6 + monos[-2].speed_log2 * 0.4
        speed_pct = round(min(350.0, max(20.0, (rec_spd / med_spd) * 100.0)), 0)
    else:
        speed_pct = 100.0

    zone_ru = "Северный берег" if pos_pct >= 75.0 else ("Южный берег" if pos_pct <= 25.0 else "Середина реки")
    return RiverChannel(
        env, env_ru, slope, width, speed_pct,
        from_log2(south_end + width), from_log2(south_end + 0.75 * width),
        from_log2(south_end + 0.50 * width), from_log2(south_end + 0.25 * width),
        from_log2(south_end), round(pos_pct, 1), zone_ru,
    )


def _compute_motion_line(chart: WaveChart, river: RiverChannel, moat: MOATProfile) -> NeelyRiverState:
    monos, swings = chart.monowaves, chart.swings
    if len(monos) < 4:
        return NeelyRiverState(chart.timeframe, river, 1, river.south_bank, "TOP_BOTTOM_PICKERS", "Ловцы вершин и доньев", 0.0)

    ml_dir = 1
    ref = swings if len(swings) >= 4 else monos
    for i in range(1, len(ref)):
        pw, cw = ref[i - 1], ref[i]
        l_hi = pw.end_price if pw.direction == 1 else pw.start_price
        l_lo = pw.start_price if pw.direction == 1 else pw.end_price
        if cw.direction == 1 and cw.end_price > l_hi:
            ml_dir = 1
        elif cw.direction == -1 and cw.end_price < l_lo:
            ml_dir = -1

    m_stop = min(min(m.start_price, m.end_price) for m in monos[-4:]) if ml_dir == 1 else max(max(m.start_price, m.end_price) for m in monos[-4:])
    w_prev, w_cur = ref[-2], ref[-1]
    retr = (w_cur.abs_log2 / max(w_prev.abs_log2, 1e-9)) * 100.0 if w_cur.direction != w_prev.direction else 0.0

    pos = river.position_in_river_pct
    if river.environment == "LAKE" or pos >= 82.0 or pos <= 18.0 or moat.oscillator >= 80 or moat.oscillator <= 20:
        if river.environment != "LAKE" and river.river_speed_pct >= 135.0 and (
            (river.environment == "RIVER_UP" and ml_dir == 1 and pos > 55)
            or (river.environment == "RIVER_DOWN" and ml_dir == -1 and pos < 45)
        ):
            grp, grp_ru = "TREND_FOLLOWERS", "Трендовики (Trend Followers)"
        else:
            grp, grp_ru = "TOP_BOTTOM_PICKERS", "Ловцы вершин и доньев"
    elif 28.0 <= retr <= 70.0 and w_cur.speed_log2 <= w_prev.speed_log2 * 0.95:
        grp, grp_ru = "BARGAIN_HUNTERS", "Охотники за скидками (Bargain Hunters)"
    elif 25.0 < pos < 75.0 and river.river_speed_pct >= 95.0:
        grp, grp_ru = "TREND_FOLLOWERS", "Трендовики (Trend Followers)"
    else:
        grp, grp_ru = "BARGAIN_HUNTERS", "Охотники за скидками (Bargain Hunters)"

    return NeelyRiverState(chart.timeframe, river, ml_dir, m_stop, grp, grp_ru, round(retr, 1))


def _compute_moat(data: ICTAssetData) -> MOATProfile:
    cur_p = data.last_price
    sample = (data.bars_m15[-120:] if data.bars_m15 else []) + (data.bars_h1[-100:] if data.bars_h1 else []) + (data.bars_288m[-45:] if data.bars_288m else [])
    if len(sample) < 20:
        return MOATProfile(50.0, "Нейтрально (50/100)", None, None, False)

    min_log, max_log = to_log2(min(b.low for b in sample)), to_log2(max(b.high for b in sample))
    span = max(max_log - min_log, 1e-5)
    bins = 36
    step = span / bins
    weights = [0.0] * bins
    for bset, mult in ((data.bars_m15[-120:], 1.0), (data.bars_h1[-100:], 2.0), (data.bars_288m[-45:], 3.0)):
        for b in bset:
            lo_i = max(0, min(bins - 1, int((to_log2(b.low) - min_log) / step)))
            hi_i = max(0, min(bins - 1, int((to_log2(b.high) - min_log) / step)))
            d = mult / (max(1, hi_i - lo_i + 1) ** 0.5)
            for idx in range(lo_i, hi_i + 1):
                weights[idx] += d
    max_w = max(weights) or 1.0
    nw = [w / max_w for w in weights]
    cur_b = max(0, min(bins - 1, int((to_log2(cur_p) - min_log) / step)))
    in_vac = nw[cur_b] <= 0.35

    dense: List[Tuple[float, float]] = []
    i = 0
    while i < bins:
        if nw[i] >= 0.62:
            j = i
            while j + 1 < bins and nw[j + 1] >= 0.58:
                j += 1
            dense.append((from_log2(min_log + i * step), from_log2(min_log + (j + 1) * step)))
            i = j + 1
        else:
            i += 1
    sups = [z for z in dense if z[1] < cur_p * 0.9995]
    ress = [z for z in dense if z[0] > cur_p * 1.0005]

    def _tf_pos(bars: List[Bar], lb: int) -> float:
        sl = bars[-lb:] if len(bars) >= lb else bars
        if not sl:
            return 50.0
        lo, hi = min(b.low for b in sl), max(b.high for b in sl)
        if hi <= lo:
            return 50.0
        raw = ((cur_p - lo) / (hi - lo)) * 100.0
        g = sum(max(0.0, sl[k].close - sl[k - 1].close) for k in range(1, len(sl)))
        l = sum(max(0.0, sl[k - 1].close - sl[k].close) for k in range(1, len(sl)))
        return 0.55 * raw + 0.45 * (100.0 * g / max(g + l, 1e-9))

    osc = round(0.45 * _tf_pos(data.bars_m15, 28) + 0.35 * _tf_pos(data.bars_h1, 24) + 0.20 * _tf_pos(data.bars_288m, 14), 1)
    if osc >= 77.0:
        st = f"Перекупленность MOAT ({osc:.0f}/100)"
    elif osc <= 23.0:
        st = f"Перепроданность MOAT ({osc:.0f}/100)"
    elif in_vac:
        st = f"Вакуум ордеров ({osc:.0f}/100)"
    else:
        st = f"Баланс внутри зоны ордеров ({osc:.0f}/100)"
    return MOATProfile(osc, st, sups[-1] if sups else None, ress[0] if ress else None, in_vac)


# =====================================================================
# 2. ТРИ ИНСТРУМЕНТА ICT: SMT (XAG/ETH) + СВИПЫ + ИМБАЛАНСЫ FVG
# =====================================================================

def _detect_smt_tf(p_bars: List[Bar], c_bars: List[Bar], tf: str, p_name: str, c_name: str) -> Tuple[int, str]:
    if len(p_bars) < 25 or len(c_bars) < 25:
        return 0, ""
    cmap = {b.timestamp: b for b in c_bars}
    pp, pc = [], []
    for b in p_bars[-60:]:
        if b.timestamp in cmap:
            pp.append(b)
            pc.append(cmap[b.timestamp])
    if len(pp) < 20:
        return 0, ""

    prev_p, rec_p = pp[-22:-6], pp[-6:]
    prev_c, rec_c = pc[-22:-6], pc[-6:]
    thr = 0.0008 if p_name == "Золото" else 0.0015

    p_ll = min(b.low for b in rec_p) < min(b.low for b in prev_p) * (1.0 - thr)
    c_ll = min(b.low for b in rec_c) < min(b.low for b in prev_c) * (1.0 - thr)
    if p_ll != c_ll:
        txt = f"{tf}: {p_name} снял Low, {c_name} удержал HL (бычья SMT)" if p_ll else f"{tf}: {c_name} снял Low, {p_name} удержал HL (бычья SMT)"
        return 1, txt

    p_hh = max(b.high for b in rec_p) > max(b.high for b in prev_p) * (1.0 + thr)
    c_hh = max(b.high for b in rec_c) > max(b.high for b in prev_c) * (1.0 + thr)
    if p_hh != c_hh:
        txt = f"{tf}: {p_name} снял High, {c_name} сделал LH (медвежья SMT)" if p_hh else f"{tf}: {c_name} снял High, {p_name} сделал LH (медвежья SMT)"
        return -1, txt

    return 0, ""


def compute_smt(data: ICTAssetData) -> SMTResult:
    if data.asset == "XAUUSD":
        p_s, c_s = "Золото", "Серебро"
    elif data.asset == "ETHUSDT":
        p_s, c_s = "ETH", "BTC"
    else:
        p_s, c_s = "BTC", "ETH"
    d_h1, t_h1 = _detect_smt_tf(data.bars_h1, data.smt_bars_h1, "H1", p_s, c_s)
    d_m15, t_m15 = _detect_smt_tf(data.bars_m15, data.smt_bars_m15, "M15", p_s, c_s)
    tfs, dets, fdir = [], [], 0
    if d_h1 != 0:
        fdir = d_h1
        tfs.append("H1")
        dets.append(t_h1)
    if d_m15 != 0 and (fdir == 0 or fdir == d_m15):
        fdir = d_m15
        tfs.append("M15")
        dets.append(t_m15)
    if fdir == 1:
        summ = f"🟢 БЫЧЬЯ SMT ({p_s}/{c_s} {'+'.join(tfs)})"
    elif fdir == -1:
        summ = f"🔴 МЕДВЕЖЬЯ SMT ({p_s}/{c_s} {'+'.join(tfs)})"
    else:
        summ = f"Нет раскорреляции ({p_s}/{c_s})"
    return SMTResult(fdir, tfs, summ, " | ".join(dets) if dets else summ)


def detect_sweeps(bars: List[Bar], tf: str, lookback: int = 24, recent_n: int = 4) -> Optional[SweepInfo]:
    if len(bars) < lookback + recent_n + 2:
        return None
    hist = bars[-(lookback + recent_n):-recent_n]
    rec = bars[-recent_n:]
    last_b = rec[-1]
    pool_lo = min(b.low for b in hist)
    pool_hi = max(b.high for b in hist)

    if any(b.low < pool_lo for b in rec) and last_b.close > pool_lo:
        ext = min(b.low for b in rec)
        return SweepInfo(1, tf, pool_lo, ext, f"Свип нижней ликвидности {tf} ({pool_lo:.2f})")
    if any(b.high > pool_hi for b in rec) and last_b.close < pool_hi:
        ext = max(b.high for b in rec)
        return SweepInfo(-1, tf, pool_hi, ext, f"Свип верхней ликвидности {tf} ({pool_hi:.2f})")
    return None


def detect_fvgs(bars: List[Bar], tf: str) -> List[FVGZone]:
    """
    Находит ТОЛЬКО свежие, НЕоттестированные и НЕперекрытые 3-свечные имбалансы FVG (BISI / SIBI):
    - Если любая последующая закрытая свеча оттестировала зону хотя бы до середины 50% (CE)
      ИЛИ текущая свеча прошила зону тенью насквозь — такой FVG считается отработанным и удаляется!
    """
    if len(bars) < 20:
        return []
    win = bars[-42:]
    avg_rng = sum(b.high - b.low for b in win[-20:]) / 20.0
    out: List[FVGZone] = []
    for i in range(2, len(win)):
        b0, b1, b2 = win[i - 2], win[i - 1], win[i]
        later = win[i + 1:]
        closed_later = later[:-1] if later else []
        last_b = later[-1] if later else None

        # Бычий FVG [b0.high .. b2.low]
        if b2.low > b0.high and (b2.low - b0.high) >= avg_rng * 0.12:
            mid = (b0.high + b2.low) / 2.0
            mitigated = any(lb.low <= mid for lb in closed_later) or (last_b is not None and last_b.low <= b0.high)
            if not mitigated:
                out.append(FVGZone(1, tf, b0.high, b2.low, mid, b1.timestamp))

        # Медвежий FVG [b2.high .. b0.low]
        if b2.high < b0.low and (b0.low - b2.high) >= avg_rng * 0.12:
            mid = (b2.high + b0.low) / 2.0
            mitigated = any(lb.high >= mid for lb in closed_later) or (last_b is not None and last_b.high >= b0.low)
            if not mitigated:
                out.append(FVGZone(-1, tf, b2.high, b0.low, mid, b1.timestamp))
    return out[-6:]


# =====================================================================
# 3. ГИБРИДНЫЙ АНАЛИЗ: ЯДРО НИЛИ + «УМНЫЙ СНАЙПЕР» ICT (SMT/SWEEP/FVG)
# =====================================================================

def _format_position_size(
    asset: str,
    entry: float,
    stop: float,
    deposit_usd: float,
    risk_pct: float,
    direction: int = 1,
    fixed_risk_usd: Optional[float] = None,
) -> Tuple[float, str]:
    risk_usd = round(float(fixed_risk_usd), 2) if fixed_risk_usd is not None else round(deposit_usd * (risk_pct / 100.0), 2)
    dist = abs(entry - stop)
    if dist <= 1e-8:
        return risk_usd, "—"
    # Учитываем круговую комиссию BingX (0.05% вход + 0.05% стоп = 0.10%), чтобы реальный минус по стопу был ровно risk_usd!
    eff_dist = dist + entry * 0.0010
    action_ru = "КУПИТЬ" if direction == 1 else "ПРОДАТЬ"
    if asset == "XAUUSD":
        gold_qty = risk_usd / eff_dist
        notional = gold_qty * entry
        return risk_usd, f"{action_ru} {gold_qty:.4f} GOLD (~${notional:.0f} на BingX, с учётом ком.)"
    if asset == "ETHUSDT":
        eth_qty = risk_usd / eff_dist
        notional = eth_qty * entry
        return risk_usd, f"{action_ru} {eth_qty:.3f} ETH (~${notional:.0f} на BingX, с учётом ком.)"
    btc_qty = risk_usd / eff_dist
    notional = btc_qty * entry
    return risk_usd, f"{action_ru} {btc_qty:.4f} BTC (~${notional:.0f} на BingX, с учётом ком.)"


def analyze_ict_full(data: ICTAssetData, btc_top_down_dir: Optional[int] = None) -> FullICTAnalysis:
    cfg = load_settings()
    tick = 0.05 if data.asset == "XAUUSD" else (0.1 if data.asset == "ETHUSDT" else 1.0)
    cur_p = data.last_price

    # 1. ПОЛНЫЙ АНАЛИЗ ГЛЕННА НИЛИ (1-В-1 С ПЕРВЫМ БОТОМ!)
    chart_d1 = build_wave_chart(data.bars_d1, "D1", 86400, sub_bars=data.bars_h1, target_monowaves=34)
    chart_288m = build_wave_chart(data.bars_288m, "288m", 17280, sub_bars=data.bars_m15, target_monowaves=38)
    chart_h1 = build_wave_chart(data.bars_h1, "H1", 3600, sub_bars=data.bars_m5, target_monowaves=44)
    chart_m15 = build_wave_chart(data.bars_m15, "M15", 900, sub_bars=data.bars_m1, target_monowaves=44)

    neo_d1 = analyze_neowave(chart_d1, tick_size=tick)
    neo_288m = analyze_neowave(chart_288m, tick_size=tick)
    neo_h1 = analyze_neowave(chart_h1, tick_size=tick)
    neo_m15 = analyze_neowave(chart_m15, tick_size=tick)

    moat = _compute_moat(data)
    river_h1 = _compute_river_channel(chart_h1, cur_p)
    river_m15 = _compute_river_channel(chart_m15, cur_p)
    nrt_h1 = _compute_motion_line(chart_h1, river_h1, moat)
    nrt_m15 = _compute_motion_line(chart_m15, river_m15, moat)

    # Точный Top-Down Вектор Гленна Нили (идентичен кружочку в первом боте!)
    votes = 1.0 * neo_d1.psych_trend_dir + 1.3 * neo_288m.psych_trend_dir + 0.9 * nrt_h1.motion_line_dir
    if river_h1.environment == "RIVER_UP":
        votes += 1.6
    elif river_h1.environment == "RIVER_DOWN":
        votes -= 1.6

    if votes >= 1.2:
        td_dir, td_lbl = 1, "🟢 БЫЧИЙ"
    elif votes <= -1.2:
        td_dir, td_lbl = -1, "🔴 МЕДВЕЖИЙ"
    else:
        td_dir, td_lbl = 0, "🟡 НЕЙТРАЛЬНЫЙ (БАЛАНС)"

    # 2. ИНСТРУМЕНТЫ ICT: SMT + ИМБАЛАНСЫ FVG (Свипы удалены — 30-дневный тест показал, что они снижают WR!)
    smt = compute_smt(data)
    sweeps: List[SweepInfo] = []
    fvgs_h1 = detect_fvgs(data.bars_h1, "H1")
    fvgs_m15 = detect_fvgs(data.bars_m15, "M15")

    # 3. ПОИСК БАЗОВОГО СИГНАЛА ПО ЯДРУ НИЛИ
    #    (Запоздалый H1 Type 1 и контртрендовый MOAT_BANK убраны — на 30-дневном тесте они давали убыток;
    #     оставлены сильнейшие импульсные сетапы: H1 Neely River Bargain Hunters / Ускорение и M15 NEoWave Type 1.)
    candidate_dir = 0
    setup_code = ""
    score = 0.0
    reasons: List[str] = []
    setup_title = ""
    m15_last_mono = chart_m15.monowaves[-1] if chart_m15.monowaves else None

    if neo_m15.type1_confirmed_dir != 0 and nrt_m15.motion_line_dir == neo_m15.type1_confirmed_dir:
        candidate_dir = neo_m15.type1_confirmed_dir
        setup_code = "TYPE1_M15"
        score += 48.0
        setup_title = "Гибрид: M15 Type 1 + FVG + SMT"
        reasons.append(neo_m15.type1_note)

    if candidate_dir == 0 and river_h1.environment in ("RIVER_UP", "RIVER_DOWN"):
        r_dir = 1 if river_h1.environment == "RIVER_UP" else -1
        in_good_zone = (r_dir == 1 and 18.0 <= river_h1.position_in_river_pct <= 58.0) or (
            r_dir == -1 and 42.0 <= river_h1.position_in_river_pct <= 82.0
        )
        m15_turned = m15_last_mono is not None and m15_last_mono.direction == r_dir and nrt_m15.motion_line_dir == r_dir
        if in_good_zone and m15_turned:
            if nrt_h1.dominant_group_code == "BARGAIN_HUNTERS" or (25.0 <= nrt_m15.pullback_retracement_pct <= 72.0):
                candidate_dir = r_dir
                setup_code = "BARGAIN_HUNTERS"
                score += 44.0
                setup_title = "Гибрид: Поток Реки Bargain Hunters + SMT/FVG"
                reasons.append(f"H1 «{river_h1.environment_ru}», откат в зоне {river_h1.position_in_river_pct:.0f}% русла.")
            elif 25.0 < river_h1.position_in_river_pct < 75.0 and river_m15.river_speed_pct >= 110.0:
                candidate_dir = r_dir
                setup_code = "RIVER_SPEED"
                score += 42.0
                setup_title = "Гибрид: Поток Реки Ускорение + SMT/FVG"
                reasons.append(f"Ускорение потока (River Speed {river_m15.river_speed_pct:.0f}%) в середине реки.")

    # 4. ПРАВИЛО #1: СТРОГО НЕ ИДТИ ПРОТИВ TOP-DOWN ВЕКТОРА (🟢 только LONG, 🔴 только SHORT, 🟡 можно оба)
    block_reason_ru = ""
    if candidate_dir != 0 and td_dir != 0 and candidate_dir == -td_dir:
        candidate_dir = 0

    # 4б. ПРАВИЛО ПО ЭФИРУ: НЕ ДАВАТЬ СИГНАЛ ПО ETH ПРОТИВ TOP-DOWN ВЕКТОРА BTC (BTC на ETH не смотрит!)
    if (
        data.asset == "ETHUSDT"
        and candidate_dir != 0
        and btc_top_down_dir is not None
        and btc_top_down_dir != 0
        and candidate_dir == -btc_top_down_dir
    ):
        btc_lbl = "🟢 БЫЧИЙ" if btc_top_down_dir == 1 else "🔴 МЕДВЕЖИЙ"
        block_reason_ru = f"вход по Эфиру заблокирован встречным Top-Down Вектором BTC ({btc_lbl})"
        candidate_dir = 0

    # 4в. ПРАВИЛО ПЕРЕГРЕВА MOAT (30-дн. тест: WR 62.2% -> 72.7%, почти вдвое меньше стопов!):
    # Не покупаем на перегретом рынке (MOAT > 70) и не продаём на перепроданном (MOAT < 30).
    if candidate_dir == 1 and moat.oscillator > 70.0:
        block_reason_ru = f"вход LONG заблокирован перегревом MOAT ({moat.oscillator:.0f}/100 > 70)"
        candidate_dir = 0
    elif candidate_dir == -1 and moat.oscillator < 30.0:
        block_reason_ru = f"вход SHORT заблокирован перепроданностью MOAT ({moat.oscillator:.0f}/100 < 30)"
        candidate_dir = 0

    # 5. ПРАВИЛО #2 (SMT-ЩИТ + ДВОЙНОЙ FVG-ФИЛЬТР):
    ict_confirms: List[str] = []
    strict_mode = cfg.get("signal_sensitivity") == "strict"
    now_bar_ts = (data.bars_m15[-1].timestamp + 900) if data.bars_m15 else int(time.time())

    if candidate_dir != 0:
        if td_dir == candidate_dir:
            score += 16.0
            reasons.append(f"Согласие с Top-Down Вектором: {td_lbl}.")
        if neo_m15.type2_confirmed_dir == candidate_dir:
            score += 14.0
            reasons.append(neo_m15.type2_note)
        elif neo_h1.type2_confirmed_dir == candidate_dir:
            score += 15.0
            reasons.append(neo_h1.type2_note)
        for rep in (neo_h1, neo_m15):
            if rep.primary_pattern and rep.primary_pattern.expected_next_dir == candidate_dir:
                score += 14.0
                reasons.append(f"Волновая структура {rep.timeframe}: «{rep.primary_pattern.name_ru}».")
                break
        if candidate_dir == 1 and (moat.oscillator >= 83.0 or river_h1.position_in_river_pct >= 90.0):
            score -= 25.0
        elif candidate_dir == -1 and (moat.oscillator <= 17.0 or river_h1.position_in_river_pct <= 10.0):
            score -= 25.0
        if river_h1.environment == "LAKE" and 35.0 <= river_h1.position_in_river_pct <= 65.0 and 35.0 <= moat.oscillator <= 65.0:
            score -= 22.0
        if moat.in_fast_vacuum:
            score += 6.0

        # Базовая оценка Нили должна быть >= 58 (до бонусов ICT, чтобы слабые сетапы не протаскивались)
        if score < 58.0:
            candidate_dir = 0

    if candidate_dir != 0:
        atr_m15 = (
            sum(b.high - b.low for b in data.bars_m15[-16:]) / max(1, len(data.bars_m15[-16:]))
            if data.bars_m15
            else cur_p * 0.002
        )
        same_fvgs = [z for z in (fvgs_m15 + fvgs_h1) if z.direction == candidate_dir]
        opp_fvgs = [z for z in (fvgs_m15 + fvgs_h1) if z.direction == -candidate_dir]

        near_fvg = [z for z in same_fvgs if (z.low - atr_m15 * 0.9) <= cur_p <= (z.high + atr_m15 * 0.9)]
        fresh_fvg = [z for z in fvgs_m15 if z.direction == candidate_dir and (now_bar_ts - z.created_ts) <= 6 * 900]
        opp_wall = [
            z for z in opp_fvgs
            if (candidate_dir == 1 and cur_p < z.high and (z.low - cur_p) <= atr_m15 * 1.0)
            or (candidate_dir == -1 and cur_p > z.low and (cur_p - z.high) <= atr_m15 * 1.0)
        ]

        # А) Щит от встречной SMT
        if smt.direction == -candidate_dir:
            block_reason_ru = f"вход заблокирован встречной SMT ({smt.summary_ru})"
            candidate_dir = 0
        # Б) Щит от стены встречного FVG прямо перед ценой
        elif opp_wall:
            wz = opp_wall[-1]
            block_reason_ru = f"вход заблокирован встречным FVG ({wz.timeframe}: {_fmt_p(data.asset, wz.low)}–{_fmt_p(data.asset, wz.high)})"
            candidate_dir = 0
        else:
            has_real_fvg = bool(near_fvg or fresh_fvg)
            # Для M15 Type 1 (и для всех сетапов в Строгом режиме A+) свежий/близкий FVG ОБЯЗАТЕЛЕН!
            if (setup_code == "TYPE1_M15" or strict_mode) and not has_real_fvg:
                block_reason_ru = "ждём свежий или близкий попутный имбаланс FVG"
                candidate_dir = 0
            else:
                if smt.direction == candidate_dir:
                    ict_confirms.append(f"⚡ Попутная SMT: {smt.details_ru}")
                    score += 10.0 if "H1" in smt.timeframes else 7.0
                else:
                    ict_confirms.append("🛡 Щит SMT чист: встречной дивергенции нет")

                if fresh_fvg:
                    fz = fresh_fvg[-1]
                    ict_confirms.append(f"🟪 Свежий импульсный FVG (M15): {_fmt_p(data.asset, fz.low)}–{_fmt_p(data.asset, fz.high)}")
                    score += 8.0
                elif near_fvg:
                    fz = near_fvg[-1]
                    ict_confirms.append(f"🟪 Опора на FVG ({fz.timeframe}): {_fmt_p(data.asset, fz.low)}–{_fmt_p(data.asset, fz.high)}")
                    score += 6.0

                ict_confirms.append("🛡 Путь чист: встречных FVG-стен перед входом нет")

    trade_signal: Optional[ICTTradeSignal] = None
    gold_weekend_closed = (data.asset == "XAUUSD") and is_gold_forex_weekend()
    if gold_weekend_closed:
        candidate_dir = 0

    if candidate_dir != 0 and data.bars_m15:
        recent_b = data.bars_m15[-16:]
        atr_m15 = sum(b.high - b.low for b in recent_b) / max(1, len(recent_b))
        buf = max(tick * 3, atr_m15 * 0.35)
        if data.asset == "ETHUSDT":
            # Эфир волатильнее BTC: минимальный стоп 0.75% защищает от обычных M15-шпилек и лишней комиссии
            min_d, max_d = max(atr_m15 * 1.60, cur_p * 0.0075), max(atr_m15 * 4.5, cur_p * 0.018)
        elif data.asset == "BTCUSDT":
            min_d, max_d = max(atr_m15 * 1.45, cur_p * 0.0055), max(atr_m15 * 4.2, cur_p * 0.015)
        else:
            min_d, max_d = max(atr_m15 * 1.25, cur_p * 0.0025), max(atr_m15 * 4.0, cur_p * 0.012)

        if candidate_dir == 1:
            s_lo = min(nrt_m15.motion_stop_price, min(b.low for b in data.bars_m15[-5:]))
            if neo_m15.primary_pattern and neo_m15.primary_pattern.expected_next_dir == 1:
                s_lo = min(s_lo, neo_m15.primary_pattern.invalidation_price)
            stop_dist = min(max(cur_p - (s_lo - buf), min_d), max_d)
            stop_loss = _round_p(data.asset, cur_p - stop_dist)
        else:
            s_hi = max(nrt_m15.motion_stop_price, max(b.high for b in data.bars_m15[-5:]))
            if neo_m15.primary_pattern and neo_m15.primary_pattern.expected_next_dir == -1:
                s_hi = max(s_hi, neo_m15.primary_pattern.invalidation_price)
            stop_dist = min(max((s_hi + buf) - cur_p, min_d), max_d)
            stop_loss = _round_p(data.asset, cur_p + stop_dist)

        risk_d = abs(cur_p - stop_loss)
        tp1 = _round_p(data.asset, cur_p + candidate_dir * (1.25 * risk_d))
        tp2 = _round_p(data.asset, cur_p + candidate_dir * (2.20 * risk_d))
        tp3 = _round_p(data.asset, cur_p + candidate_dir * (3.25 * risk_d))
        rr = round(abs(tp3 - cur_p) / max(risk_d, 1e-9), 2)

        # Для всех 3 пар BingX (Золото GOLD, BTC и ETH) — единая полная фиксированная сумма стопа в $ (crypto_risk_usd), без снижения!
        used_risk = float(cfg.get("risk_percent", 1.0))
        fixed_usd = max(1.0, float(cfg.get("crypto_risk_usd", 30.0)))
        dep = float(
            cfg.get("gold_deposit_usd", 1000.0) if data.asset == "XAUUSD"
            else (cfg.get("eth_deposit_usd", 1000.0) if data.asset == "ETHUSDT" else cfg.get("btc_deposit_usd", 1000.0))
        )
        risk_usd, pos_lbl = _format_position_size(
            data.asset, cur_p, stop_loss, dep, used_risk, direction=candidate_dir, fixed_risk_usd=fixed_usd
        )

        n_badge = "🟢 тренд" if td_dir == 1 else ("🔴 тренд" if td_dir == -1 else "🟡 нейтрал")
        sig_id = f"HYB_{data.asset}_{'L' if candidate_dir == 1 else 'S'}_{int(time.time())}"

        # Для всех 3 пар (BTC, ETH, Золото) рассчитываем цену стоп-лосса на фьючерсах BingX с учётом живой разницы со спотом
        fut_sl: Optional[float] = None
        fut_basis: Optional[float] = None
        fut_src = ""
        if data.futures_price is not None and data.futures_price > 0:
            raw_basis = data.futures_price - cur_p
            fut_basis = _round_p(data.asset, raw_basis)
            fut_sl = _round_p(data.asset, stop_loss + raw_basis)
            fut_src = data.futures_source_label or "фьючерс"

        trade_signal = ICTTradeSignal(
            signal_id=sig_id,
            asset=data.asset,
            display_name=data.display_name,
            direction=candidate_dir,
            direction_str="LONG (ПОКУПКА)" if candidate_dir == 1 else "SHORT (ПРОДАЖА)",
            entry_timeframe="M15 (Гибрид D1/288m/H1 + Щит SMT/FVG)",
            created_ts=time.time(),
            entry_price=_round_p(data.asset, cur_p),
            stop_loss=stop_loss,
            tp1=tp1,
            tp2=tp2,
            tp3=tp3,
            rr_ratio=rr,
            confidence_score=min(98.0, round(score, 0)),
            risk_percent_used=used_risk,
            risk_usd=risk_usd,
            position_size_label=pos_lbl,
            model_name_ru=setup_title,
            reasons_ru=reasons,
            neely_badge=n_badge,
            ict_confirmations=ict_confirms,
            futures_stop_loss=fut_sl,
            futures_basis=fut_basis,
            futures_source_label=fut_src,
        )
        watch_hint = "Сформирован снайперский гибридный сигнал (+ SMT/FVG)!"
    else:
        if gold_weekend_closed:
            watch_hint = (
                "⏸ Выходной день: Форекс-рынок золота закрыт (Пт 22:00 – Вс 23:00 UTC). "
                "Новые сигналы по золоту отключены до открытия рынка в понедельник."
            )
        else:
            blk = f" ({block_reason_ru})" if block_reason_ru else ""
            watch_hint = (
                f"Top-Down Вектор: {td_lbl} | H1: {river_h1.environment_ru} ({river_h1.position_in_river_pct:.0f}% русла) | "
                f"SMT: {smt.summary_ru}{blk}. Ждём чистый вход без встречного SMT и FVG-стены."
            )

    return FullICTAnalysis(
        data=data,
        neo_d1=neo_d1,
        neo_288m=neo_288m,
        neo_h1=neo_h1,
        neo_m15=neo_m15,
        nrt_h1=nrt_h1,
        nrt_m15=nrt_m15,
        moat=moat,
        neely_top_down_dir=td_dir,
        neely_top_down_label=td_lbl,
        smt=smt,
        sweeps=sweeps,
        fvgs_m15=fvgs_m15,
        fvgs_h1=fvgs_h1,
        signal=trade_signal,
        watch_hint_ru=watch_hint,
    )
