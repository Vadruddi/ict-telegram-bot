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
    tp_mode: int = 3
    stop_basis_ru: str = ""
    regime_ru: str = ""
    pd_zone_ru: str = ""


@dataclass
class RegimeInfo:
    code: str                   # "TREND_UP", "TREND_DOWN", "RANGE", "CHOP", "SQUEEZE"
    label_ru: str
    ema50_slope_pct: float
    er_20: float
    atr_ratio: float
    bb_pct: float
    is_squeeze: bool


@dataclass
class SwingPoint:
    index: int
    confirm_idx: int
    timestamp: int
    price: float
    kind: int                   # +1 = swing high, -1 = swing low


@dataclass
class WaveStructureSetup:
    direction: int              # +1 LONG, -1 SHORT
    setup_code: str             # "WAVE_ABC" или "WAVE_5W"
    title_ru: str
    reason_ru: str
    invalidation: float
    stop_basis_ru: str
    fib_targets: List[float]


@dataclass
class FullICTAnalysis:
    data: ICTAssetData
    # Базовый волновой и канальный блок
    neo_d1: NEoWaveReport
    neo_288m: NEoWaveReport
    neo_h1: NEoWaveReport
    neo_m15: NEoWaveReport
    nrt_h1: NeelyRiverState
    nrt_m15: NeelyRiverState
    moat: MOATProfile
    neely_top_down_dir: int
    neely_top_down_label: str
    # Вспомогательные фильтры (SMT, FVG, Ликвидность)
    smt: SMTResult
    sweeps: List[SweepInfo]
    fvgs_m15: List[FVGZone]
    fvgs_h1: List[FVGZone]
    signal: Optional[ICTTradeSignal]
    watch_hint_ru: str
    regime_code: str = "RANGE"
    regime_ru: str = "Боковик (Range)"
    pd_zone_ru: str = "Баланс 50%"
    closed_m15_ts: int = 0


def _closed_bars(bars: List[Bar], period_sec: int, now_ts: float) -> List[Bar]:
    """Отбрасывает последнюю ещё формирующуюся (незакрытую) свечу, если она не закрылась."""
    if not bars:
        return []
    if len(bars) > 2 and (bars[-1].timestamp + period_sec) > (now_ts - 2.0):
        return bars[:-1]
    return bars


def _ema(values: List[float], period: int) -> List[float]:
    if not values:
        return []
    k = 2.0 / (period + 1)
    out = [values[0]]
    for v in values[1:]:
        out.append(v * k + out[-1] * (1.0 - k))
    return out


def _compute_atr(bars: List[Bar], period: int = 14) -> float:
    if len(bars) < 2:
        return (bars[-1].high - bars[-1].low) if bars else 0.0
    trs: List[float] = []
    start = max(1, len(bars) - period - 1)
    for i in range(start, len(bars)):
        b = bars[i]
        pc = bars[i - 1].close
        trs.append(max(b.high - b.low, abs(b.high - pc), abs(b.low - pc)))
    if not trs:
        return 0.0
    return sum(trs[-period:]) / min(period, len(trs))


def detect_market_regime(bars_h1: List[Bar]) -> RegimeInfo:
    """Классификация режима рынка по закрытым свечам H1 (отсекает пилу CHOP и сжатие SQUEEZE)."""
    if len(bars_h1) < 60:
        return RegimeInfo("RANGE", "Боковик (мало баров)", 0.0, 0.25, 1.0, 50.0, False)

    closes = [b.close for b in bars_h1]
    ema20 = _ema(closes, 20)
    ema50 = _ema(closes, 50)
    slope50 = (ema50[-1] - ema50[-11]) / max(ema50[-11], 1e-9) * 100.0

    net_move = abs(closes[-1] - closes[-21])
    sum_path = sum(abs(closes[i] - closes[i - 1]) for i in range(len(closes) - 20, len(closes)))
    er_20 = net_move / max(sum_path, 1e-9)

    atr14 = _compute_atr(bars_h1, 14)
    atr50 = _compute_atr(bars_h1, 50)
    atr_ratio = atr14 / max(atr50, 1e-9)

    def _bb_at(idx: int) -> Tuple[float, float, float]:
        win = closes[idx - 19 : idx + 1]
        mean = sum(win) / 20.0
        var = sum((x - mean) ** 2 for x in win) / 20.0
        std = math.sqrt(max(var, 0.0))
        hi, lo = mean + 2.0 * std, mean - 2.0 * std
        return (hi - lo) / max(mean, 1e-9), hi, lo

    cur_bbw, bb_hi, bb_lo = _bb_at(len(closes) - 1)
    hist_bbw = [_bb_at(i)[0] for i in range(max(20, len(closes) - 100), len(closes))]
    bb_pct = sum(1 for x in hist_bbw if x <= cur_bbw) / max(len(hist_bbw), 1) * 100.0

    atr20 = _compute_atr(bars_h1, 20)
    kc_hi = ema20[-1] + 1.5 * atr20
    kc_lo = ema20[-1] - 1.5 * atr20
    is_squeeze = (bb_hi < kc_hi and bb_lo > kc_lo) and bb_pct < 25.0

    crosses = 0
    for i in range(len(closes) - 19, len(closes)):
        if (closes[i - 1] - ema20[i - 1]) * (closes[i] - ema20[i]) < 0:
            crosses += 1

    if is_squeeze:
        return RegimeInfo("SQUEEZE", "Сжатие (Squeeze)", slope50, er_20, atr_ratio, bb_pct, True)
    if (crosses >= 6 and er_20 < 0.24) or (atr_ratio >= 1.35 and er_20 < 0.18):
        return RegimeInfo("CHOP", "Пила / Хаос (Chop)", slope50, er_20, atr_ratio, bb_pct, False)
    if er_20 >= 0.22 and slope50 > 0.15 and closes[-1] > ema50[-1]:
        return RegimeInfo("TREND_UP", "Восходящий тренд", slope50, er_20, atr_ratio, bb_pct, False)
    if er_20 >= 0.22 and slope50 < -0.15 and closes[-1] < ema50[-1]:
        return RegimeInfo("TREND_DOWN", "Нисходящий тренд", slope50, er_20, atr_ratio, bb_pct, False)
    return RegimeInfo("RANGE", "Боковик (Range)", slope50, er_20, atr_ratio, bb_pct, False)


def detect_causal_swings(bars: List[Bar], window: int = 4) -> List[SwingPoint]:
    """Каузальные свинги без перерисовки: свинг известен только после закрытия `window` баров справа."""
    n = len(bars)
    if n < 2 * window + 3:
        return []
    raw: List[SwingPoint] = []
    for i in range(window, n - window):
        h, l = bars[i].high, bars[i].low
        is_hi = all(bars[j].high <= h for j in range(i - window, i + window + 1) if j != i)
        is_lo = all(bars[j].low >= l for j in range(i - window, i + window + 1) if j != i)
        if is_hi and not is_lo:
            raw.append(SwingPoint(i, i + window, bars[i].timestamp, h, +1))
        elif is_lo and not is_hi:
            raw.append(SwingPoint(i, i + window, bars[i].timestamp, l, -1))
    alt: List[SwingPoint] = []
    for sp in raw:
        if not alt:
            alt.append(sp)
        elif alt[-1].kind == sp.kind:
            if (sp.kind == 1 and sp.price >= alt[-1].price) or (sp.kind == -1 and sp.price <= alt[-1].price):
                alt[-1] = sp
        else:
            alt.append(sp)
    return alt


def detect_wave_structure_m15(bars: List[Bar], swing_window: int = 4, fib_tol: float = 0.20) -> Optional[WaveStructureSetup]:
    """
    Детектор 5-волновых импульсов (3 железных правила + Фибо) и 3-волновых коррекций A-B-C
    строго по закрытым свечам M15 без перерисовки правого края.
    """
    sl = bars[-120:]
    swings = detect_causal_swings(sl, window=swing_window)
    if len(swings) < 5:
        return None

    last_bar = sl[-1]
    prev_bar = sl[-2]
    n = len(sl)

    # 1. Завершение 3-волновой коррекции A-B-C по тренду
    p0, p1, pa, pb, pc = swings[-5:]
    if (n - 1) - pc.confirm_idx <= 8:
        if p0.kind == -1 and p1.kind == 1 and pa.kind == -1 and pb.kind == 1 and pc.kind == -1:
            imp = p1.price - p0.price
            if imp > 0 and pc.price > p0.price:
                retr = (p1.price - pc.price) / imp
                wa = p1.price - pa.price
                wb_retr = (pb.price - pa.price) / max(wa, 1e-9)
                wc_ratio = (pb.price - pc.price) / max(wa, 1e-9)
                if (
                    0.35 <= retr <= 0.82
                    and pb.price < p1.price
                    and 0.25 <= wb_retr <= 0.88
                    and (0.55 - fib_tol) <= wc_ratio <= (1.618 + fib_tol)
                ):
                    if last_bar.close > last_bar.open and last_bar.close > prev_bar.high and last_bar.close < p1.price:
                        t1 = min(max(pc.price + 0.618 * imp, p1.price), p1.price)
                        t2 = max(pc.price + 1.000 * imp, t1 * 1.001)
                        t3 = max(pc.price + 1.618 * imp, t2 * 1.001)
                        return WaveStructureSetup(
                            direction=1,
                            setup_code="WAVE_ABC",
                            title_ru="Гибрид: Волновая коррекция A-B-C (M15) + SMT/FVG",
                            reason_ru=f"Завершена коррекция A-B-C на M15 (откат {retr*100:.0f}% импульса, старт волны не нарушен) с подтверждённым закрытым пробоем вверх.",
                            invalidation=pc.price,
                            stop_basis_ru="за минимумом волны C (M15)",
                            fib_targets=[t1, t2, t3],
                        )

        if p0.kind == 1 and p1.kind == -1 and pa.kind == 1 and pb.kind == -1 and pc.kind == 1:
            imp = p0.price - p1.price
            if imp > 0 and pc.price < p0.price:
                retr = (pc.price - p1.price) / imp
                wa = pa.price - p1.price
                wb_retr = (pa.price - pb.price) / max(wa, 1e-9)
                wc_ratio = (pc.price - pb.price) / max(wa, 1e-9)
                if (
                    0.35 <= retr <= 0.82
                    and pb.price > p1.price
                    and 0.25 <= wb_retr <= 0.88
                    and (0.55 - fib_tol) <= wc_ratio <= (1.618 + fib_tol)
                ):
                    if last_bar.close < last_bar.open and last_bar.close < prev_bar.low and last_bar.close > p1.price:
                        t1 = max(p1.price, pc.price - 0.618 * imp)
                        t2 = min(pc.price - 1.000 * imp, t1 * 0.999)
                        t3 = min(pc.price - 1.618 * imp, t2 * 0.999)
                        return WaveStructureSetup(
                            direction=-1,
                            setup_code="WAVE_ABC",
                            title_ru="Гибрид: Волновая коррекция A-B-C (M15) + SMT/FVG",
                            reason_ru=f"Завершена коррекция A-B-C на M15 (откат {retr*100:.0f}% импульса, старт волны не нарушен) с подтверждённым закрытым пробоем вниз.",
                            invalidation=pc.price,
                            stop_basis_ru="за максимумом волны C (M15)",
                            fib_targets=[t1, t2, t3],
                        )

    # 2. Завершение 5-волнового импульса (3 железных правила)
    if len(swings) >= 6:
        w0, w1, w2, w3, w4, w5 = swings[-6:]
        if (n - 1) - w5.confirm_idx <= 8:
            if w0.kind == -1 and w1.kind == 1 and w2.kind == -1 and w3.kind == 1 and w4.kind == -1 and w5.kind == 1:
                l1, l3, l5 = w1.price - w0.price, w3.price - w2.price, w5.price - w4.price
                total = w5.price - w0.price
                if w2.price > w0.price and not (l3 < l1 and l3 < l5) and w4.price > w1.price and l1 > 0 and l3 > 0 and l5 > 0 and total > 0:
                    if last_bar.close < last_bar.open and last_bar.close < prev_bar.low and last_bar.close < w5.price:
                        return WaveStructureSetup(
                            direction=-1,
                            setup_code="WAVE_5W",
                            title_ru="Гибрид: Завершение 5-волнового импульса (M15) + SMT/FVG",
                            reason_ru="Завершён 5-волновой импульс вверх на M15 (соблюдены все 3 правила структуры) с закрытым пробоем вниз на коррекцию.",
                            invalidation=w5.price,
                            stop_basis_ru="за максимумом 5-й волны (M15)",
                            fib_targets=[w5.price - 0.382 * total, w5.price - 0.500 * total, w5.price - 0.618 * total],
                        )

            if w0.kind == 1 and w1.kind == -1 and w2.kind == 1 and w3.kind == -1 and w4.kind == 1 and w5.kind == -1:
                l1, l3, l5 = w0.price - w1.price, w2.price - w3.price, w4.price - w5.price
                total = w0.price - w5.price
                if w2.price < w0.price and not (l3 < l1 and l3 < l5) and w4.price < w1.price and l1 > 0 and l3 > 0 and l5 > 0 and total > 0:
                    if last_bar.close > last_bar.open and last_bar.close > prev_bar.high and last_bar.close > w5.price:
                        return WaveStructureSetup(
                            direction=1,
                            setup_code="WAVE_5W",
                            title_ru="Гибрид: Завершение 5-волнового импульса (M15) + SMT/FVG",
                            reason_ru="Завершён 5-волновой импульс вниз на M15 (соблюдены все 3 правила структуры) с закрытым пробоем вверх на коррекцию.",
                            invalidation=w5.price,
                            stop_basis_ru="за минимумом 5-й волны (M15)",
                            fib_targets=[w5.price + 0.382 * total, w5.price + 0.500 * total, w5.price + 0.618 * total],
                        )
    return None


def _find_liquidity_pools(bars: List[Bar], direction: int, entry: float, window: int = 3) -> List[float]:
    swings = detect_causal_swings(bars[-120:], window=window)
    pools: List[float] = []
    if direction == 1:
        for s in swings:
            if s.kind == 1 and s.price > entry * 1.001:
                pools.append(s.price)
        pools.sort()
    else:
        for s in swings:
            if s.kind == -1 and s.price < entry * 0.999:
                pools.append(s.price)
        pools.sort(reverse=True)
    return pools


def _pick_structural_stop_m15(
    asset: str,
    bars_m15: List[Bar],
    direction: int,
    entry: float,
    wave_inval: Optional[float],
    default_basis: str,
    is_river_pullback: bool,
) -> Optional[Tuple[float, str]]:
    """
    Настоящий структурный стоп-лосс на M15 (за реальным свингом / точкой отмены волны + буфер ATR).
    НЕ поджимает широкий стоп искусственно внутрь волны — если стоп выходит за лимит, сигнал пропускается.
    """
    atr = _compute_atr(bars_m15, 14)
    if atr <= 0:
        return None

    if is_river_pullback:
        buf = atr * 0.30
        last8 = bars_m15[-8:]
        if direction == 1:
            lvl = min(wave_inval if (wave_inval is not None and wave_inval < entry) else entry, min(b.low for b in last8))
            sl = lvl - buf
            pct = (entry - sl) / entry
        else:
            lvl = max(wave_inval if (wave_inval is not None and wave_inval > entry) else entry, max(b.high for b in last8))
            sl = lvl + buf
            pct = (sl - entry) / entry
        min_p = 0.0065 if asset == "ETHUSDT" else (0.0050 if asset == "BTCUSDT" else 0.0022)
        max_p = 0.020 if asset == "ETHUSDT" else (0.016 if asset == "BTCUSDT" else 0.011)
        if min_p <= pct <= max_p:
            return sl, default_basis
        return None

    # Для волновых сетапов (ABC / 5W): ставим за точкой отмены волны или ближайшим валидным свингом M15
    buf = atr * 0.25
    if asset == "ETHUSDT":
        min_p, max_p = max(0.0065, 1.3 * atr / entry), 0.025
    elif asset == "BTCUSDT":
        min_p, max_p = max(0.0050, 1.2 * atr / entry), 0.022
    else:
        min_p, max_p = max(0.0022, 1.2 * atr / entry), 0.014

    swings = detect_causal_swings(bars_m15[-80:], window=3)
    cands: List[Tuple[float, str]] = []
    if direction == 1:
        if wave_inval is not None and wave_inval < entry:
            cands.append((wave_inval, default_basis))
        for s in reversed(swings):
            if s.kind == -1 and s.price < entry:
                cands.append((s.price, "за минимумом свинга (M15)"))
                if len(cands) >= 5:
                    break
        loc_lo = min(b.low for b in bars_m15[-6:])
        if loc_lo < entry:
            cands.append((loc_lo, "за локальным минимумом (M15)"))
        cands.sort(key=lambda x: entry - x[0])
        for lvl, basis in cands:
            sl = lvl - buf
            pct = (entry - sl) / entry
            if min_p <= pct <= max_p:
                return sl, basis
    else:
        if wave_inval is not None and wave_inval > entry:
            cands.append((wave_inval, default_basis))
        for s in reversed(swings):
            if s.kind == 1 and s.price > entry:
                cands.append((s.price, "за максимумом свинга (M15)"))
                if len(cands) >= 5:
                    break
        loc_hi = max(b.high for b in bars_m15[-6:])
        if loc_hi > entry:
            cands.append((loc_hi, "за локальным максимумом (M15)"))
        cands.sort(key=lambda x: x[0] - entry)
        for lvl, basis in cands:
            sl = lvl + buf
            pct = (sl - entry) / entry
            if min_p <= pct <= max_p:
                return sl, basis
    return None


def _build_targets_2_or_3_tp(
    asset: str,
    direction: int,
    entry: float,
    sl: float,
    bars_m15: List[Bar],
    bars_h1: List[Bar],
    fib_targets: Optional[List[float]],
    opp_fvgs: List[FVGZone],
) -> Optional[Tuple[int, float, float, float]]:
    """
    Проверенная Walk-Forward адаптивная сетка тейков (Вариант 1):
    - До ближайшей старшей стены/цели < 1.5R -> ПРОПУСК (зажатые 1-TP сделки убыточны на дистанции).
    - 1.5R .. 2.0R -> 2 TP (50% + БУ, 50% финальный; tp3 == tp2 для 100% совместимости).
    - >= 2.0R -> 3 TP (1/3 + БУ на ~1.25R, 1/3 + стоп на TP1 на ~2.20R, 1/3 финал до 3.25R / Фибо / H1 FVG).
    """
    risk_d = abs(entry - sl)
    if risk_d <= 0:
        return None
    atr_m15 = _compute_atr(bars_m15, 14)

    # Определяем свободную дальнюю цель (учитываем Фибо, пулы ликвидности и стены старшего H1 FVG)
    far_r = 3.25
    if fib_targets and len(fib_targets) == 3:
        r3_fib = (direction * (fib_targets[2] - entry)) / risk_d
        if r3_fib >= 1.5:
            far_r = min(3.40, max(2.20, r3_fib))

    # Проверяем, не ограничивает ли путь мощный встречный H1 FVG
    for fz in opp_fvgs:
        if fz.timeframe != "H1":
            continue
        wall_edge = fz.low if direction == 1 else fz.high
        r_wall = (direction * (wall_edge - direction * (atr_m15 * 0.1) - entry)) / risk_d
        if 0.0 < r_wall < far_r:
            far_r = r_wall
            break

    # Зажатый потенциал < 1.5R -> пропускаем сделку!
    if far_r < 1.50:
        return None

    if far_r < 2.00:
        # 2 TP режим (50% + БУ -> 50% финальный)
        tp1_r = max(1.05, far_r * 0.55)
        tp1 = _round_p(asset, entry + direction * tp1_r * risk_d)
        tp_fin = _round_p(asset, entry + direction * far_r * risk_d)
        return 2, tp1, tp_fin, tp_fin

    # 3 TP режим (1/3 + БУ -> 1/3 + стоп на TP1 -> 1/3 финал)
    tp1_r = min(1.25, far_r * 0.42)
    tp2_r = min(2.20, far_r * 0.70)
    if tp2_r <= tp1_r + 0.30:
        tp2_r = (tp1_r + far_r) * 0.52
    tp1 = _round_p(asset, entry + direction * tp1_r * risk_d)
    tp2 = _round_p(asset, entry + direction * tp2_r * risk_d)
    tp3 = _round_p(asset, entry + direction * far_r * risk_d)
    return 3, tp1, tp2, tp3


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
    now_ts = float(data.fetched_at or time.time())

    # СТРОГО ЗАКРЫТЫЕ СВЕЧИ (никаких ложных пробоев на незакрытой формирующейся свече!)
    bars_d1 = _closed_bars(data.bars_d1, 86400, now_ts) or data.bars_d1
    bars_288m = _closed_bars(data.bars_288m, 17280, now_ts) or data.bars_288m
    bars_h1 = _closed_bars(data.bars_h1, 3600, now_ts) or data.bars_h1
    bars_m15 = _closed_bars(data.bars_m15, 900, now_ts) or data.bars_m15
    smt_h1 = _closed_bars(data.smt_bars_h1, 3600, now_ts) or data.smt_bars_h1
    smt_m15 = _closed_bars(data.smt_bars_m15, 900, now_ts) or data.smt_bars_m15

    closed_m15_ts = bars_m15[-1].timestamp if bars_m15 else 0
    cur_p = bars_m15[-1].close if bars_m15 else data.last_price

    closed_data = ICTAssetData(
        asset=data.asset,
        display_name=data.display_name,
        source_label=data.source_label,
        last_price=cur_p,
        bars_d1=bars_d1,
        bars_288m=bars_288m,
        bars_h4=data.bars_h4,
        bars_h1=bars_h1,
        bars_m15=bars_m15,
        bars_m5=data.bars_m5,
        bars_m1=data.bars_m1,
        smt_asset=data.smt_asset,
        smt_display_name=data.smt_display_name,
        smt_last_price=data.smt_last_price,
        smt_bars_h1=smt_h1,
        smt_bars_m15=smt_m15,
        fetched_at=now_ts,
        futures_price=data.futures_price,
        futures_source_label=data.futures_source_label,
    )

    # 1. РЕЖИМ РЫНКА (отсекает хаотичную пилу CHOP и сжатие SQUEEZE)
    regime = detect_market_regime(bars_h1)

    # 2. БАЗОВЫЙ ВОЛНОВОЙ И КАНАЛЬНЫЙ БЛОК (Top-Down Вектор, Поток канала H1, MOAT)
    chart_d1 = build_wave_chart(bars_d1, "D1", 86400, sub_bars=bars_h1, target_monowaves=34)
    chart_288m = build_wave_chart(bars_288m, "288m", 17280, sub_bars=bars_m15, target_monowaves=38)
    chart_h1 = build_wave_chart(bars_h1, "H1", 3600, sub_bars=data.bars_m5, target_monowaves=44)
    chart_m15 = build_wave_chart(bars_m15, "M15", 900, sub_bars=data.bars_m1, target_monowaves=44)

    neo_d1 = analyze_neowave(chart_d1, tick_size=tick)
    neo_288m = analyze_neowave(chart_288m, tick_size=tick)
    neo_h1 = analyze_neowave(chart_h1, tick_size=tick)
    neo_m15 = analyze_neowave(chart_m15, tick_size=tick)

    moat = _compute_moat(closed_data)
    river_h1 = _compute_river_channel(chart_h1, cur_p)
    river_m15 = _compute_river_channel(chart_m15, cur_p)
    nrt_h1 = _compute_motion_line(chart_h1, river_h1, moat)
    nrt_m15 = _compute_motion_line(chart_m15, river_m15, moat)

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

    # Зона Premium / Discount по 48-часовому диапазону H1 (информационные метаданные для статистики)
    if len(bars_h1) >= 12:
        h1_hi = max(b.high for b in bars_h1[-48:])
        h1_lo = min(b.low for b in bars_h1[-48:])
        pd_pct = (cur_p - h1_lo) / max(h1_hi - h1_lo, 1e-9) * 100.0
    else:
        pd_pct = 50.0
    pd_zone_ru = f"Discount {pd_pct:.0f}%" if pd_pct <= 50.0 else f"Premium {pd_pct:.0f}%"

    # 3. ВСПОМОГАТЕЛЬНЫЕ ФИЛЬТРЫ (ТОЛЬКО SMT + ИМБАЛАНСЫ FVG + ЗОНЫ ЛИКВИДНОСТИ)
    smt = compute_smt(closed_data)
    sweeps: List[SweepInfo] = []
    fvgs_h1 = detect_fvgs(bars_h1, "H1")
    fvgs_m15 = detect_fvgs(bars_m15, "M15")

    # 4. ГЛАВНОЕ ЯДРО (Вариант 1, проверен 60-дневным Walk-Forward):
    #    Приоритет 1: Подтверждённые волновые структуры M15 (коррекция A-B-C и 5-волновой импульс, без перерисовки)
    #    Приоритет 2: Поток канала H1 (откат Bargain Hunters по тренду на закрытой M15)
    #    (Убыточный M15 Type 1 удалён по итогам 60-дневного теста!)
    candidate_dir = 0
    setup_code = ""
    score = 0.0
    reasons: List[str] = []
    setup_title = ""
    raw_inval: Optional[float] = None
    default_stop_basis = "за свингом структуры (M15)"
    fib_targets: Optional[List[float]] = None
    block_reason_ru = ""

    if regime.code in ("CHOP", "SQUEEZE"):
        block_reason_ru = f"пауза по режиму рынка: {regime.label_ru} (ER {regime.er_20:.2f})"
    else:
        wave_setup = detect_wave_structure_m15(bars_m15, swing_window=4)
        if wave_setup is not None:
            candidate_dir = wave_setup.direction
            setup_code = wave_setup.setup_code
            setup_title = wave_setup.title_ru
            raw_inval = wave_setup.invalidation
            default_stop_basis = wave_setup.stop_basis_ru
            fib_targets = wave_setup.fib_targets
            score = 62.0
            reasons.append(wave_setup.reason_ru)

        m15_last_mono = chart_m15.monowaves[-1] if chart_m15.monowaves else None
        if candidate_dir == 0 and river_h1.environment in ("RIVER_UP", "RIVER_DOWN"):
            r_dir = 1 if river_h1.environment == "RIVER_UP" else -1
            in_good_zone = (r_dir == 1 and 18.0 <= river_h1.position_in_river_pct <= 58.0) or (
                r_dir == -1 and 42.0 <= river_h1.position_in_river_pct <= 82.0
            )
            m15_turned = (
                m15_last_mono is not None
                and m15_last_mono.direction == r_dir
                and nrt_m15.motion_line_dir == r_dir
            )
            if in_good_zone and m15_turned and (
                nrt_h1.dominant_group_code == "BARGAIN_HUNTERS"
                or (25.0 <= nrt_m15.pullback_retracement_pct <= 72.0)
            ):
                candidate_dir = r_dir
                setup_code = "RIVER_PULLBACK"
                setup_title = "Гибрид: Поток канала (откат по тренду) + SMT/FVG"
                raw_inval = nrt_m15.motion_stop_price
                default_stop_basis = "за минимумом отката (M15)" if r_dir == 1 else "за максимумом отката (M15)"
                score = 44.0
                reasons.append(
                    f"H1 «{river_h1.environment_ru}», подтверждённый откат на закрытой M15 в зоне {river_h1.position_in_river_pct:.0f}% русла."
                )

    # 5. ЖЁСТКИЕ ЗАЩИТНЫЕ ФИЛЬТРЫ (Top-Down Вектор, BTC-гейт для ETH, перегрев MOAT)
    if candidate_dir != 0 and td_dir != 0 and candidate_dir == -td_dir:
        block_reason_ru = f"сигнал против старшего Top-Down Вектора ({td_lbl})"
        candidate_dir = 0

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

    if candidate_dir == 1 and moat.oscillator > 70.0:
        block_reason_ru = f"вход LONG заблокирован перегревом MOAT ({moat.oscillator:.0f}/100 > 70)"
        candidate_dir = 0
    elif candidate_dir == -1 and moat.oscillator < 30.0:
        block_reason_ru = f"вход SHORT заблокирован перепроданностью MOAT ({moat.oscillator:.0f}/100 < 30)"
        candidate_dir = 0

    # Оценка согласия и структуры
    if candidate_dir != 0:
        if td_dir == candidate_dir:
            score += 16.0
            reasons.append(f"Согласие с Top-Down Вектором: {td_lbl}.")
        if neo_m15.primary_pattern and neo_m15.primary_pattern.expected_next_dir == candidate_dir:
            score += 14.0
            reasons.append(f"Волновая структура M15: «{neo_m15.primary_pattern.name_ru}».")
        elif neo_h1.primary_pattern and neo_h1.primary_pattern.expected_next_dir == candidate_dir:
            score += 10.0
            reasons.append(f"Волновая структура H1: «{neo_h1.primary_pattern.name_ru}».")
        if moat.in_fast_vacuum:
            score += 5.0
        if setup_code == "RIVER_PULLBACK" and score < 58.0:
            block_reason_ru = f"недостаточное подтверждение старшим вектором (оценка {score:.0f} < 58)"
            candidate_dir = 0

    # 6. ВСПОМОГАТЕЛЬНЫЕ ЩИТЫ (SMT + FVG)
    ict_confirms: List[str] = []
    strict_mode = cfg.get("signal_sensitivity") == "strict"
    now_bar_ts = (bars_m15[-1].timestamp + 900) if bars_m15 else int(now_ts)
    opp_fvgs = [z for z in (fvgs_m15 + fvgs_h1) if z.direction == -candidate_dir] if candidate_dir != 0 else []

    if candidate_dir != 0:
        atr_m15 = _compute_atr(bars_m15, 14) or (cur_p * 0.002)
        same_fvgs = [z for z in (fvgs_m15 + fvgs_h1) if z.direction == candidate_dir]
        near_fvg = [z for z in same_fvgs if (z.low - atr_m15 * 0.9) <= cur_p <= (z.high + atr_m15 * 0.9)]
        fresh_fvg = [z for z in fvgs_m15 if z.direction == candidate_dir and (now_bar_ts - z.created_ts) <= 6 * 900]
        opp_wall = [
            z for z in opp_fvgs
            if (candidate_dir == 1 and cur_p < z.high and (z.low - cur_p) <= atr_m15 * 0.9)
            or (candidate_dir == -1 and cur_p > z.low and (cur_p - z.high) <= atr_m15 * 0.9)
        ]

        if smt.direction == -candidate_dir:
            block_reason_ru = f"вход заблокирован встречной SMT ({smt.summary_ru})"
            candidate_dir = 0
        elif opp_wall:
            wz = opp_wall[-1]
            block_reason_ru = f"вход заблокирован встречным FVG ({wz.timeframe}: {_fmt_p(data.asset, wz.low)}–{_fmt_p(data.asset, wz.high)})"
            candidate_dir = 0
        elif strict_mode and not (near_fvg or fresh_fvg):
            block_reason_ru = "строгий режим A+: ждём свежий или близкий попутный FVG"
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

    # 7. СТРУКТУРНЫЙ СТОП-ЛОСС (M15) + АДАПТИВНАЯ СЕТКА 2 TP / 3 TP
    if candidate_dir != 0 and bars_m15:
        sl_res = _pick_structural_stop_m15(
            asset=data.asset,
            bars_m15=bars_m15,
            direction=candidate_dir,
            entry=cur_p,
            wave_inval=raw_inval,
            default_basis=default_stop_basis,
            is_river_pullback=(setup_code == "RIVER_PULLBACK"),
        )
        if sl_res is None:
            block_reason_ru = "структурный стоп за свингом/волной вне допустимого диапазона (без искусственного поджатия)"
            candidate_dir = 0
        else:
            raw_sl, stop_basis_ru = sl_res
            stop_loss = _round_p(data.asset, raw_sl)
            tp_res = _build_targets_2_or_3_tp(
                asset=data.asset,
                direction=candidate_dir,
                entry=cur_p,
                sl=stop_loss,
                bars_m15=bars_m15,
                bars_h1=bars_h1,
                fib_targets=fib_targets,
                opp_fvgs=opp_fvgs,
            )
            if tp_res is None:
                block_reason_ru = "потенциал хода до ближайшей старшей стены < 1.5R — сделка пропущена"
                candidate_dir = 0
            else:
                tp_mode, tp1, tp2, tp3 = tp_res
                # Используем актуальную рыночную цену входа, если она не сломала стоп и не ушла за TP1
                entry_live = _round_p(data.asset, data.last_price)
                if (entry_live - stop_loss) * candidate_dir <= 0 or (tp1 - entry_live) * candidate_dir <= 0:
                    entry_live = _round_p(data.asset, cur_p)

                risk_d = abs(entry_live - stop_loss)
                rr = round(abs(tp3 - entry_live) / max(risk_d, 1e-9), 2)

                # Метаданные для журнала Yonote и наглядности в Telegram
                reasons.append(f"Контекст: M15 | Режим: {regime.label_ru} | Зона: {pd_zone_ru} | Стоп: {stop_basis_ru}.")

                used_risk = float(cfg.get("risk_percent", 1.0))
                fixed_usd = max(1.0, float(cfg.get("crypto_risk_usd", 30.0)))
                dep = float(
                    cfg.get("gold_deposit_usd", 1000.0) if data.asset == "XAUUSD"
                    else (cfg.get("eth_deposit_usd", 1000.0) if data.asset == "ETHUSDT" else cfg.get("btc_deposit_usd", 1000.0))
                )
                risk_usd, pos_lbl = _format_position_size(
                    data.asset, entry_live, stop_loss, dep, used_risk, direction=candidate_dir, fixed_risk_usd=fixed_usd
                )

                n_badge = "🟢 тренд" if td_dir == 1 else ("🔴 тренд" if td_dir == -1 else "🟡 нейтрал")
                sig_id = f"HYB_{data.asset}_{'L' if candidate_dir == 1 else 'S'}_{int(time.time())}"

                fut_sl: Optional[float] = None
                fut_basis: Optional[float] = None
                fut_src = ""
                if data.futures_price is not None and data.futures_price > 0:
                    raw_basis = data.futures_price - data.last_price
                    fut_basis = _round_p(data.asset, raw_basis)
                    fut_sl = _round_p(data.asset, stop_loss + raw_basis)
                    fut_src = data.futures_source_label or "фьючерс"

                trade_signal = ICTTradeSignal(
                    signal_id=sig_id,
                    asset=data.asset,
                    display_name=data.display_name,
                    direction=candidate_dir,
                    direction_str="LONG (ПОКУПКА)" if candidate_dir == 1 else "SHORT (ПРОДАЖА)",
                    entry_timeframe="M15 (закрытая свеча, D1/288m/H1 + SMT/FVG)",
                    created_ts=time.time(),
                    entry_price=entry_live,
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
                    tp_mode=tp_mode,
                    stop_basis_ru=stop_basis_ru,
                    regime_ru=regime.label_ru,
                    pd_zone_ru=pd_zone_ru,
                )

    if trade_signal is not None:
        watch_hint = f"Сформирован подтверждённый сигнал по закрытой M15 ({trade_signal.tp_mode} TP, стоп {trade_signal.stop_basis_ru})!"
    elif gold_weekend_closed:
        watch_hint = (
            "⏸ Выходной день: Форекс-рынок золота закрыт (Пт 22:00 – Вс 23:00 UTC). "
            "Новые сигналы по золоту отключены до открытия рынка в понедельник."
        )
    else:
        blk = f" ({block_reason_ru})" if block_reason_ru else ""
        watch_hint = (
            f"Режим H1: {regime.label_ru} | Top-Down: {td_lbl} | Канал H1: {river_h1.environment_ru} "
            f"({river_h1.position_in_river_pct:.0f}% русла) | Зона: {pd_zone_ru} | SMT: {smt.summary_ru}{blk}. "
            f"Ждём чистый вход по закрытой свече M15."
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
        regime_code=regime.code,
        regime_ru=regime.label_ru,
        pd_zone_ru=pd_zone_ru,
        closed_m15_ts=closed_m15_ts,
    )
