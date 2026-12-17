# -*- coding: utf-8 -*-
"""
Аналитическое ядро ICT (The Inner Circle Trader — Michael J. Huddleston):
1. Time & Price (NY Time): Midnight Open, Asian Range (AMD), PDH/PDL, Killzones (London/NY AM/NY PM), Silver Bullet, Macros.
2. IPDA Data Ranges (20/40/60 дней) и Dealing Range (Premium > 50% / Discount < 50% / Equilibrium) + Draw on Liquidity (ERL).
3. PD Arrays: Fair Value Gaps (FVG + CE 50%), Inversion FVG (IFVG), Order Blocks (OB + MT 50%), Breaker Blocks (BB), Unicorn Overlap (BB + FVG), OTE (62%–79%).
4. Cross-Asset SMT Divergence (Smart Money Technique): Золото vs Серебро (XAUUSD/XAGUSD) и Биткоин vs Эфир (BTC/ETH) на H1 и M15.
5. Торговые модели ICT: 2022 Mentorship Model, Unicorn Model, Silver Bullet / Judas Swing (AMD), SMT + CISD/IFVG Reversal.
"""

from __future__ import annotations

import datetime
import math
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from config import load_settings
from data_feed import Bar, ICTAssetData


try:
    NY_TZ = ZoneInfo("America/New_York")
except Exception:
    NY_TZ = datetime.timezone(datetime.timedelta(hours=-5))


@dataclass
class SessionContext:
    ny_time_str: str
    killzone_code: str              # "LONDON", "NY_AM", "NY_PM", "NY_LUNCH", "ASIAN", "OFF"
    killzone_ru: str
    in_silver_bullet: bool
    silver_bullet_name: str
    in_macro: bool
    midnight_open: Optional[float]
    asian_high: Optional[float]
    asian_low: Optional[float]
    pdh: Optional[float]            # Previous Day High
    pdl: Optional[float]            # Previous Day Low


@dataclass
class DealingRangeState:
    timeframe: str
    range_high: float
    range_low: float
    equilibrium: float              # 50%
    position_pct: float             # 0% = Discount Low, 100% = Premium High
    zone_code: str                  # "PREMIUM", "DISCOUNT", "EQUILIBRIUM"
    zone_ru: str
    ipda_20_high: float
    ipda_20_low: float
    bias_dir: int                   # +1 (Bullish DOL), -1 (Bearish DOL), 0 (Neutral)
    dol_target: float               # Магнит ликвидности (Draw on Liquidity)
    bias_reason_ru: str


@dataclass
class PDArrayZone:
    kind: str                       # "FVG", "IFVG", "OB", "BREAKER", "UNICORN"
    direction: int                  # +1 (бычья поддержка), -1 (медвежье сопротивление)
    timeframe: str
    low: float
    high: float
    mid: float                      # CE (50% FVG) или Mean Threshold (50% OB)
    created_ts: int
    mitigated: bool = False


@dataclass
class SMTResult:
    direction: int                  # +1 (Бычья SMT -> LONG), -1 (Медвежья SMT -> SHORT), 0 (Нет)
    timeframes: List[str]           # ["H1"], ["M15"], ["H1", "M15"]
    summary_ru: str
    details_ru: str


@dataclass
class LiquiditySweepInfo:
    direction: int                  # +1 (снят лой -> LONG), -1 (снят хай -> SHORT), 0
    timeframe: str
    swept_level: float
    sweep_extreme: float            # Самый крайний фитиль свипа (идеальный стоп ICT!)
    label_ru: str


@dataclass
class ICTTradeSignal:
    signal_id: str
    asset: str
    display_name: str
    direction: int                  # +1 LONG, -1 SHORT
    direction_str: str
    entry_timeframe: str
    created_ts: float
    entry_price: float
    stop_loss: float
    tp1: float                      # 1/3 + Стоп в БУ
    tp2: float                      # 1/3 + Стоп на TP1
    tp3: float                      # Финальная 1/3 (ERL / DOL >= 3:1)
    rr_ratio: float
    confidence_score: float
    risk_percent_used: float
    risk_usd: float
    position_size_label: str
    model_name_ru: str
    reasons_ru: List[str]
    neely_badge: str = "🟡 нейтрал"  # "🟢 тренд", "🔴 тренд" или "🟡 нейтрал"


@dataclass
class FullICTAnalysis:
    data: ICTAssetData
    session: SessionContext
    htf_range: DealingRangeState
    smt: SMTResult
    sweep_h1: Optional[LiquiditySweepInfo]
    sweep_m15: Optional[LiquiditySweepInfo]
    mss_m15_dir: int                # +1 / -1 / 0 (Market Structure Shift + Displacement)
    cisd_m15_dir: int               # +1 / -1 / 0 (Change in State of Delivery)
    ote_zone: Optional[Tuple[float, float]]  # (62%, 79%) последней импульсной ноги
    pd_arrays_m15: List[PDArrayZone]
    pd_arrays_h1: List[PDArrayZone]
    signal: Optional[ICTTradeSignal]
    watch_hint_ru: str
    neely_top_down_dir: int = 0
    neely_top_down_label: str = "🟡 НЕЙТРАЛЬНЫЙ (БАЛАНС)"


def _compute_neely_top_down_vector(data: ICTAssetData) -> Tuple[int, str]:
    """
    Вычисляет точный Top-Down Вектор Гленна Нили (D1 + 288m векторная скорость Base-2 Log
    + H1 канал Neely River + H1 MotionLine) для показа под сигналами ICT-бота.
    """
    from data_feed import aggregate_bars

    def _log2(p: float) -> float:
        return math.log2(max(p, 1e-9))

    def _psych_dir(bars: List[Bar]) -> int:
        sl = bars[-60:] if len(bars) > 60 else bars
        if len(sl) < 6:
            return 0
        # Хронологические точки High/Low и скорость моноволн в Base-2 Log
        pts: List[Tuple[int, float]] = []
        u = 0
        for b in sl:
            pair = (b.low, b.high) if b.close >= b.open else (b.high, b.low)
            for p in pair:
                pts.append((u, _log2(p)))
                u += 1
        pivs = [pts[0]]
        cur_d = 0
        for pt in pts[1:]:
            diff = pt[1] - pivs[-1][1]
            if abs(diff) <= 1e-10:
                continue
            sd = 1 if diff > 0 else -1
            if cur_d == 0:
                cur_d = sd
                pivs.append(pt)
            elif sd == cur_d:
                pivs[-1] = pt
            else:
                cur_d = sd
                pivs.append(pt)
        if len(pivs) < 4:
            return 1 if sl[-1].close >= sl[0].open else -1
        up_log, up_t, dn_log, dn_t = 0.0, 0, 0.0, 0
        best_score, best_dir = -1.0, 1
        for i in range(len(pivs) - 1):
            dt = max(1, pivs[i + 1][0] - pivs[i][0])
            dl = pivs[i + 1][1] - pivs[i][1]
            ad = abs(dl)
            d = 1 if dl >= 0 else -1
            if d == 1:
                up_log += ad
                up_t += dt
            else:
                dn_log += ad
                dn_t += dt
            sc = ad * ((ad / dt) ** 0.5)
            if sc > best_score:
                best_score, best_dir = sc, d
        avg_up = up_log / max(1, up_t)
        avg_dn = dn_log / max(1, dn_t)
        if avg_up > avg_dn * 1.25:
            return 1
        if avg_dn > avg_up * 1.25:
            return -1
        return best_dir

    # D1 и фирменный 288m (17280 сек)
    d1_dir = _psych_dir(data.bars_d1)
    b288 = aggregate_bars(data.bars_h1, 17280)
    m288_dir = _psych_dir(b288)

    # H1 Neely River (Озеро vs Река) и H1 MotionLine
    h1_sl = data.bars_h1[-44:] if len(data.bars_h1) > 44 else data.bars_h1
    river_vote = 0.0
    ml_dir = 0
    if len(h1_sl) >= 10:
        xs = [float(i) for i in range(len(h1_sl))]
        ys = [_log2(b.close) for b in h1_sl]
        n = len(xs)
        mx, my = sum(xs) / n, sum(ys) / n
        den = sum((x - mx) ** 2 for x in xs) or 1.0
        slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den
        inter = my - slope * mx
        res = sorted(y - (slope * x + inter) for x, y in zip(xs, ys))
        width = max(res[min(n - 1, int(0.96 * (n - 1)))] - res[max(0, int(0.04 * (n - 1)))], 1e-5)
        drift = slope * max(1, n - 1)
        if abs(drift) >= 0.38 * width:
            river_vote = 1.6 if drift > 0 else -1.6
        # H1 MotionLine по последним локальным экстремумам
        prev_hi = max(b.high for b in h1_sl[-14:-4])
        prev_lo = min(b.low for b in h1_sl[-14:-4])
        if h1_sl[-1].close > prev_hi:
            ml_dir = 1
        elif h1_sl[-1].close < prev_lo:
            ml_dir = -1
        else:
            ml_dir = 1 if h1_sl[-1].close >= h1_sl[-6].close else -1

    votes = 1.0 * d1_dir + 1.3 * m288_dir + river_vote + 0.9 * ml_dir
    if votes >= 1.2:
        return 1, "🟢 БЫЧИЙ"
    if votes <= -1.2:
        return -1, "🔴 МЕДВЕЖИЙ"
    return 0, "🟡 НЕЙТРАЛЬНЫЙ (БАЛАНС)"


def _round_p(asset: str, p: float) -> float:
    return round(p, 2) if asset == "XAUUSD" else round(p, 1)


def _fmt_p(asset: str, p: float) -> str:
    return f"{p:.2f}" if asset == "XAUUSD" else f"{p:.1f}"


# =====================================================================
# 1. ВРЕМЯ И СЕССИИ ICT (NY TIME: KILLZONES, SILVER BULLET, MACROS, AMD)
# =====================================================================

def compute_session_context(data: ICTAssetData) -> SessionContext:
    ts = int(data.fetched_at)
    ny_dt = datetime.datetime.fromtimestamp(ts, tz=NY_TZ)
    ny_min = ny_dt.hour * 60 + ny_dt.minute
    ny_str = ny_dt.strftime("%H:%M NY")

    # Killzones (NY Time)
    if 120 <= ny_min < 300:          # 02:00 - 05:00 NY
        kz, kz_ru = "LONDON", "London Open Killzone (02:00–05:00 NY)"
    elif 420 <= ny_min < 660:        # 07:00 - 11:00 NY
        kz, kz_ru = "NY_AM", "New York AM Killzone (07:00–11:00 NY)"
    elif 720 <= ny_min < 810:        # 12:00 - 13:30 NY
        kz, kz_ru = "NY_LUNCH", "NY Lunch (12:00–13:30 NY — повышенный риск пилы)"
    elif 810 <= ny_min < 960:        # 13:30 - 16:00 NY
        kz, kz_ru = "NY_PM", "New York PM Killzone (13:30–16:00 NY)"
    elif ny_min >= 1200 or ny_min < 120:  # 20:00 - 02:00 NY
        kz, kz_ru = "ASIAN", "Азиатская сессия (накопление AMD)"
    else:
        kz, kz_ru = "OFF", "Межсессионное окно"

    # Silver Bullet 60-minute windows
    sb_active = False
    sb_name = ""
    if 180 <= ny_min < 240:
        sb_active, sb_name = True, "London Silver Bullet (03:00–04:00 NY)"
    elif 600 <= ny_min < 660:
        sb_active, sb_name = True, "NY AM Silver Bullet (10:00–11:00 NY)"
    elif 840 <= ny_min < 900:
        sb_active, sb_name = True, "NY PM Silver Bullet (14:00–15:00 NY)"

    # ICT Macros (20-min algorithmic bursts)
    macro_windows = [
        (153, 180), (243, 270), (530, 550), (590, 610),
        (650, 670), (710, 730), (790, 820), (890, 910), (915, 945),
    ]
    in_macro = any(a <= ny_min <= b for a, b in macro_windows)

    # Midnight Open (00:00 NY), Asian Range (20:00–00:00 NY), PDH/PDL
    midnight_ny = ny_dt.replace(hour=0, minute=0, second=0, microsecond=0)
    midnight_ts = int(midnight_ny.timestamp())
    asian_start_ts = midnight_ts - 4 * 3600  # 20:00 NY предыдущего дня

    midnight_open: Optional[float] = None
    asian_bars: List[Bar] = []
    for b in data.bars_m15:
        if b.timestamp >= midnight_ts and midnight_open is None:
            midnight_open = b.open
        if asian_start_ts <= b.timestamp < midnight_ts:
            asian_bars.append(b)

    asian_high = max(b.high for b in asian_bars) if asian_bars else None
    asian_low = min(b.low for b in asian_bars) if asian_bars else None

    pdh = data.bars_d1[-2].high if len(data.bars_d1) >= 2 else None
    pdl = data.bars_d1[-2].low if len(data.bars_d1) >= 2 else None

    return SessionContext(
        ny_time_str=ny_str,
        killzone_code=kz,
        killzone_ru=kz_ru,
        in_silver_bullet=sb_active,
        silver_bullet_name=sb_name,
        in_macro=in_macro,
        midnight_open=midnight_open,
        asian_high=asian_high,
        asian_low=asian_low,
        pdh=pdh,
        pdl=pdl,
    )


# =====================================================================
# 2. IPDA DATA RANGES (20/40/60 ДНЕЙ), PREMIUM/DISCOUNT И DRAW ON LIQUIDITY
# =====================================================================

def compute_htf_dealing_range(data: ICTAssetData) -> DealingRangeState:
    cur_p = data.last_price
    d1 = data.bars_d1
    h4 = data.bars_h4

    ipda_slice = d1[-20:] if len(d1) >= 20 else d1
    ipda_20_hi = max(b.high for b in ipda_slice) if ipda_slice else cur_p * 1.02
    ipda_20_lo = min(b.low for b in ipda_slice) if ipda_slice else cur_p * 0.98

    # Рабочий Dealing Range по H4 (последние ~48 свечей = 8 суток)
    dr_bars = h4[-48:] if len(h4) >= 16 else (data.bars_h1[-96:] if data.bars_h1 else d1[-10:])
    r_hi = max(b.high for b in dr_bars) if dr_bars else cur_p * 1.01
    r_lo = min(b.low for b in dr_bars) if dr_bars else cur_p * 0.99
    eq = (r_hi + r_lo) / 2.0
    pos_pct = ((cur_p - r_lo) / max(r_hi - r_lo, 1e-9)) * 100.0
    pos_pct = max(0.0, min(100.0, pos_pct))

    if pos_pct >= 55.0:
        z_code, z_ru = "PREMIUM", f"Premium ({pos_pct:.0f}% — зона продаж выше Equilibrium)"
    elif pos_pct <= 45.0:
        z_code, z_ru = "DISCOUNT", f"Discount ({pos_pct:.0f}% — зона покупок ниже Equilibrium)"
    else:
        z_code, z_ru = "EQUILIBRIUM", f"Equilibrium ({pos_pct:.0f}% — равновесие диапазона)"

    # Старший Bias (D1 + H4 + H1 структура и EMA-поток — Шаг 1 модели ICT 2022!)
    def _ema(vals: List[float], period: int) -> float:
        if not vals:
            return 0.0
        k = 2.0 / (period + 1)
        e = vals[0]
        for v in vals[1:]:
            e = v * k + e * (1.0 - k)
        return e

    votes = 0
    if len(d1) >= 4:
        if d1[-1].close > d1[-3].close:
            votes += 1
        elif d1[-1].close < d1[-3].close:
            votes -= 1
    if len(h4) >= 12:
        h4_c = [b.close for b in h4[-24:]]
        if h4_c[-1] > _ema(h4_c, 10):
            votes += 2
        else:
            votes -= 2
    if len(data.bars_h1) >= 30:
        h1_c = [b.close for b in data.bars_h1[-50:]]
        e10, e25 = _ema(h1_c, 10), _ema(h1_c, 25)
        if e10 > e25:
            votes += 2
        elif e10 < e25:
            votes -= 2

    if votes >= 2:
        bias = 1
        dol = r_hi if r_hi > cur_p * 1.001 else ipda_20_hi
        reason = f"Бычий Order Flow (D1/H4/H1) → магнит ликвидности BSL: {_fmt_p(data.asset, dol)}"
    elif votes <= -2:
        bias = -1
        dol = r_lo if r_lo < cur_p * 0.999 else ipda_20_lo
        reason = f"Медвежий Order Flow (D1/H4/H1) → магнит ликвидности SSL: {_fmt_p(data.asset, dol)}"
    else:
        bias = 0
        dol = r_hi if pos_pct < 50 else r_lo
        reason = "Нейтральный баланс HTF — работа строго от границ Premium/Discount"

    return DealingRangeState(
        timeframe="H4 / D1",
        range_high=r_hi,
        range_low=r_lo,
        equilibrium=eq,
        position_pct=round(pos_pct, 1),
        zone_code=z_code,
        zone_ru=z_ru,
        ipda_20_high=ipda_20_hi,
        ipda_20_low=ipda_20_lo,
        bias_dir=bias,
        dol_target=dol,
        bias_reason_ru=reason,
    )


# =====================================================================
# 3. CROSS-ASSET SMT DIVERGENCE (ЗОЛОТО/СЕРЕБРО И БИТКОИН/ЭФИР)
# =====================================================================

def _find_recent_pivots(bars: List[Bar], wing: int = 2) -> Tuple[List[Tuple[int, int, float]], List[Tuple[int, int, float]]]:
    """Возвращает (swing_highs, swing_lows) в формате [(idx, timestamp, price), ...]."""
    highs: List[Tuple[int, int, float]] = []
    lows: List[Tuple[int, int, float]] = []
    n = len(bars)
    for i in range(wing, n - wing):
        h = bars[i].high
        l = bars[i].low
        if all(h >= bars[j].high for j in range(i - wing, i + wing + 1) if j != i):
            highs.append((i, bars[i].timestamp, h))
        if all(l <= bars[j].low for j in range(i - wing, i + wing + 1) if j != i):
            lows.append((i, bars[i].timestamp, l))
    return highs, lows


def _detect_smt_on_tf(
    primary_bars: List[Bar],
    corr_bars: List[Bar],
    tf_label: str,
    primary_name: str,
    corr_name: str,
) -> Tuple[int, str]:
    """
    Сравнивает синхронизированные свечи основного актива и коррелирующего (XAU/XAG или BTC/ETH).
    - Бычья SMT (+1): один актив обновил Low (LL), а второй удержал Higher Low (HL).
    - Медвежья SMT (-1): один актив обновил High (HH), а второй сделал Lower High (LH).
    """
    if len(primary_bars) < 25 or len(corr_bars) < 25:
        return 0, ""

    # Синхронизация по точным timestamp
    corr_map = {b.timestamp: b for b in corr_bars}
    paired_p: List[Bar] = []
    paired_c: List[Bar] = []
    for b in primary_bars[-60:]:
        if b.timestamp in corr_map:
            paired_p.append(b)
            paired_c.append(corr_map[b.timestamp])

    if len(paired_p) < 20:
        return 0, ""

    # Сравниваем последние 2 окна (предыдущий свинг vs текущий крайний участок)
    prev_p = paired_p[-22:-6]
    rec_p = paired_p[-6:]
    prev_c = paired_c[-22:-6]
    rec_c = paired_c[-6:]

    p_prev_lo, p_rec_lo = min(b.low for b in prev_p), min(b.low for b in rec_p)
    c_prev_lo, c_rec_lo = min(b.low for b in prev_c), min(b.low for b in rec_c)

    p_prev_hi, p_rec_hi = max(b.high for b in prev_p), max(b.high for b in rec_p)
    c_prev_hi, c_rec_hi = max(b.high for b in prev_c), max(b.high for b in rec_c)

    # Бычья SMT (дивергенция на минимумах — один реально пробил лой, второй удержал!)
    thr = 0.0008 if primary_name == "Золото" else 0.0015
    p_ll = p_rec_lo < p_prev_lo * (1.0 - thr)
    c_ll = c_rec_lo < c_prev_lo * (1.0 - thr)
    if p_ll != c_ll:
        if p_ll and not c_ll:
            return 1, f"{tf_label}: {primary_name} снял Low (LL), а {corr_name} удержал Higher Low (бычья SMT!)"
        else:
            return 1, f"{tf_label}: {corr_name} снял Low (LL), а {primary_name} удержал Higher Low (бычья SMT!)"

    # Медвежья SMT (дивергенция на максимумах — один реально пробил хай, второй не подтвердил!)
    p_hh = p_rec_hi > p_prev_hi * (1.0 + thr)
    c_hh = c_rec_hi > c_prev_hi * (1.0 + thr)
    if p_hh != c_hh:
        if p_hh and not c_hh:
            return -1, f"{tf_label}: {primary_name} снял High (HH), а {corr_name} сделал Lower High (медвежья SMT!)"
        else:
            return -1, f"{tf_label}: {corr_name} снял High (HH), а {primary_name} сделал Lower High (медвежья SMT!)"

    return 0, ""


def compute_smt_divergence(data: ICTAssetData) -> SMTResult:
    p_short = "Золото" if data.asset == "XAUUSD" else "BTC"
    c_short = "Серебро" if data.asset == "XAUUSD" else "ETH"

    d_h1, txt_h1 = _detect_smt_on_tf(data.bars_h1, data.smt_bars_h1, "H1", p_short, c_short)
    d_m15, txt_m15 = _detect_smt_on_tf(data.bars_m15, data.smt_bars_m15, "M15", p_short, c_short)

    tfs: List[str] = []
    details: List[str] = []
    final_dir = 0

    if d_h1 != 0:
        final_dir = d_h1
        tfs.append("H1")
        details.append(txt_h1)
    if d_m15 != 0:
        if final_dir == 0 or final_dir == d_m15:
            final_dir = d_m15
            tfs.append("M15")
            details.append(txt_m15)

    if final_dir == 1:
        summary = f"🟢 БЫЧЬЯ SMT ({p_short}/{c_short} на {'+'.join(tfs)})"
    elif final_dir == -1:
        summary = f"🔴 МЕДВЕЖЬЯ SMT ({p_short}/{c_short} на {'+'.join(tfs)})"
    else:
        summary = f"Нет раскорреляции ({p_short} и {c_short} движутся синхронно)"

    return SMTResult(
        direction=final_dir,
        timeframes=tfs,
        summary_ru=summary,
        details_ru=" | ".join(details) if details else summary,
    )


# =====================================================================
# 4. PD ARRAYS (FVG, IFVG, ORDER BLOCK, BREAKER, UNICORN) + SWEEP + MSS
# =====================================================================

def detect_liquidity_sweep(
    bars: List[Bar],
    tf: str,
    session: SessionContext,
    lookback: int = 24,
) -> Optional[LiquiditySweepInfo]:
    if len(bars) < lookback + 4:
        return None
    hist = bars[-(lookback + 4):-4]
    recent = bars[-4:]
    last_b = recent[-1]

    pool_hi = max(b.high for b in hist)
    pool_lo = min(b.low for b in hist)

    # Проверяем также ключевые сессионные пулы (Asian H/L, PDH/PDL)
    ext_highs = [("Swing High", pool_hi)]
    ext_lows = [("Swing Low", pool_lo)]
    if session.asian_high:
        ext_highs.append(("Asian High", session.asian_high))
    if session.pdh:
        ext_highs.append(("PDH (хай вчера)", session.pdh))
    if session.asian_low:
        ext_lows.append(("Asian Low", session.asian_low))
    if session.pdl:
        ext_lows.append(("PDL (лой вчера)", session.pdl))

    # Бычий свип (снятие SSL + возврат выше)
    for name, lvl in ext_lows:
        if any(b.low < lvl for b in recent) and last_b.close > lvl:
            min_wick = min(b.low for b in recent)
            if (lvl - min_wick) > 0:
                return LiquiditySweepInfo(1, tf, lvl, min_wick, f"Снята нижняя ликвидность ({name} на {tf})")

    # Медвежий свип (снятие BSL + возврат ниже)
    for name, lvl in ext_highs:
        if any(b.high > lvl for b in recent) and last_b.close < lvl:
            max_wick = max(b.high for b in recent)
            if (max_wick - lvl) > 0:
                return LiquiditySweepInfo(-1, tf, lvl, max_wick, f"Снята верхняя ликвидность ({name} на {tf})")

    return None


def detect_pd_arrays_and_structure(
    bars: List[Bar],
    tf: str,
) -> Tuple[List[PDArrayZone], int, int, Optional[Tuple[float, float]]]:
    """
    Находит активные PD Arrays (FVG, IFVG, Order Block, Breaker Block, Unicorn Overlap),
    плюс проверяет Market Structure Shift (MSS + Displacement), CISD и зону OTE (62%–79%).
    """
    if len(bars) < 25:
        return [], 0, 0, None

    window = bars[-45:]
    n = len(window)
    avg_body = sum(abs(b.close - b.open) for b in window[-20:]) / 20.0
    avg_range = sum(b.high - b.low for b in window[-20:]) / 20.0

    zones: List[PDArrayZone] = []

    # 1. FVG (BISI / SIBI) и IFVG (Inversion FVG)
    for i in range(2, n):
        b0, b1, b2 = window[i - 2], window[i - 1], window[i]
        # Бычий FVG (BISI): low 3-й свечи > high 1-й свечи + выраженное тело средней свечи (Displacement)
        if b2.low > b0.high and (b2.low - b0.high) >= avg_range * 0.12 and (b1.close - b1.open) >= avg_body * 0.9:
            fvg_lo, fvg_hi = b0.high, b2.low
            # Проверяем, не пробит ли этот FVG вниз (тогда он становится Bearish IFVG!)
            later = window[i + 1:]
            inverted = any(lb.close < fvg_lo for lb in later)
            if inverted:
                # Проверяем, не сломали ли и IFVG обратно вверх
                inv_idx = next(k for k, lb in enumerate(later) if lb.close < fvg_lo)
                still_valid = not any(lb.close > fvg_hi for lb in later[inv_idx + 1:])
                if still_valid:
                    zones.append(PDArrayZone("IFVG", -1, tf, fvg_lo, fvg_hi, (fvg_lo + fvg_hi) / 2.0, b1.timestamp))
            else:
                mitigated = any(lb.low <= (fvg_lo + fvg_hi) / 2.0 for lb in later)
                zones.append(PDArrayZone("FVG", 1, tf, fvg_lo, fvg_hi, (fvg_lo + fvg_hi) / 2.0, b1.timestamp, mitigated))

        # Медвежий FVG (SIBI): high 3-й свечи < low 1-й свечи
        if b2.high < b0.low and (b0.low - b2.high) >= avg_range * 0.12 and (b1.open - b1.close) >= avg_body * 0.9:
            fvg_lo, fvg_hi = b2.high, b0.low
            later = window[i + 1:]
            inverted = any(lb.close > fvg_hi for lb in later)
            if inverted:
                inv_idx = next(k for k, lb in enumerate(later) if lb.close > fvg_hi)
                still_valid = not any(lb.close < fvg_lo for lb in later[inv_idx + 1:])
                if still_valid:
                    zones.append(PDArrayZone("IFVG", 1, tf, fvg_lo, fvg_hi, (fvg_lo + fvg_hi) / 2.0, b1.timestamp))
            else:
                mitigated = any(lb.high >= (fvg_lo + fvg_hi) / 2.0 for lb in later)
                zones.append(PDArrayZone("FVG", -1, tf, fvg_lo, fvg_hi, (fvg_lo + fvg_hi) / 2.0, b1.timestamp, mitigated))

    # 2. Order Blocks (последняя противоположная свеча перед Displacement) + Breaker Blocks
    for i in range(1, n - 2):
        b_prev = window[i]
        b_imp = window[i + 1]
        body_imp = abs(b_imp.close - b_imp.open)
        if body_imp < avg_body * 1.35:
            continue
        # Бычий OB (последняя медвежья свеча перед мощной бычьей свечой)
        if b_imp.close > b_imp.open and b_prev.close < b_prev.open:
            ob_lo, ob_hi = min(b_prev.open, b_prev.close), max(b_prev.open, b_prev.close)
            later = window[i + 2:]
            broken_down = any(lb.close < b_prev.low for lb in later)
            if broken_down:
                zones.append(PDArrayZone("BREAKER", -1, tf, ob_lo, ob_hi, (ob_lo + ob_hi) / 2.0, b_prev.timestamp))
            else:
                zones.append(PDArrayZone("OB", 1, tf, ob_lo, ob_hi, (ob_lo + ob_hi) / 2.0, b_prev.timestamp))
        # Медвежий OB (последняя бычья свеча перед мощной медвежьей свечой)
        elif b_imp.close < b_imp.open and b_prev.close > b_prev.open:
            ob_lo, ob_hi = min(b_prev.open, b_prev.close), max(b_prev.open, b_prev.close)
            later = window[i + 2:]
            broken_up = any(lb.close > b_prev.high for lb in later)
            if broken_up:
                zones.append(PDArrayZone("BREAKER", 1, tf, ob_lo, ob_hi, (ob_lo + ob_hi) / 2.0, b_prev.timestamp))
            else:
                zones.append(PDArrayZone("OB", -1, tf, ob_lo, ob_hi, (ob_lo + ob_hi) / 2.0, b_prev.timestamp))

    # 3. Проверка ICT Unicorn Overlap (совпадение Breaker Block + FVG в одном направлении!)
    breakers = [z for z in zones if z.kind == "BREAKER"]
    fvgs = [z for z in zones if z.kind == "FVG"]
    for bb in breakers:
        for fvg in fvgs:
            if bb.direction == fvg.direction:
                ov_lo = max(bb.low, fvg.low)
                ov_hi = min(bb.high, fvg.high)
                if ov_hi > ov_lo:
                    zones.append(PDArrayZone("UNICORN", bb.direction, tf, ov_lo, ov_hi, (ov_lo + ov_hi) / 2.0, max(bb.created_ts, fvg.created_ts)))

    # 4. MSS (Market Structure Shift + Displacement) и CISD на последних свечах
    highs, lows = _find_recent_pivots(window[:-1], wing=2)
    mss_dir = 0
    last_close = window[-1].close
    recent_disp_up = any((b.close - b.open) >= avg_body * 1.25 for b in window[-5:])
    recent_disp_dn = any((b.open - b.close) >= avg_body * 1.25 for b in window[-5:])

    if highs and last_close > highs[-1][2] and recent_disp_up:
        mss_dir = 1
    elif lows and last_close < lows[-1][2] and recent_disp_dn:
        mss_dir = -1

    # CISD: закрытие последней/предпоследней свечи за открытием последней противоположной серии
    cisd_dir = 0
    if len(window) >= 6:
        b_cur = window[-1]
        # Ищем последнюю медвежью свечу перед текущим ростом
        dn_bars = [b for b in window[-6:-1] if b.close < b.open]
        up_bars = [b for b in window[-6:-1] if b.close > b.open]
        if dn_bars and b_cur.close > dn_bars[-1].open and b_cur.close > b_cur.open:
            cisd_dir = 1
        elif up_bars and b_cur.close < up_bars[-1].open and b_cur.close < b_cur.open:
            cisd_dir = -1

    # 5. OTE (Optimal Trade Entry 62%–79%) последней импульсной ноги
    ote_zone: Optional[Tuple[float, float]] = None
    if mss_dir == 1 and lows:
        leg_lo = min(b.low for b in window[-10:])
        leg_hi = max(b.high for b in window[-6:])
        if leg_hi > leg_lo:
            ote_zone = (leg_hi - 0.79 * (leg_hi - leg_lo), leg_hi - 0.62 * (leg_hi - leg_lo))
    elif mss_dir == -1 and highs:
        leg_hi = max(b.high for b in window[-10:])
        leg_lo = min(b.low for b in window[-6:])
        if leg_hi > leg_lo:
            ote_zone = (leg_lo + 0.62 * (leg_hi - leg_lo), leg_lo + 0.79 * (leg_hi - leg_lo))

    # Оставляем только самые свежие и актуальные зоны (до 8 штук)
    zones.sort(key=lambda z: z.created_ts)
    return zones[-8:], mss_dir, cisd_dir, ote_zone


# =====================================================================
# 5. ГЕНЕРАТОР СИГНАЛОВ ICT (ТОЛЬКО ПО ЗОЛОТУ И БИТКОИНУ!)
# =====================================================================

def _format_position_size(asset: str, entry: float, stop: float, deposit_usd: float, risk_pct: float) -> Tuple[float, str]:
    risk_usd = round(deposit_usd * (risk_pct / 100.0), 2)
    dist = abs(entry - stop)
    if dist <= 1e-8:
        return risk_usd, "—"
    if asset == "XAUUSD":
        raw_lots = risk_usd / (dist * 100.0)
        lots = max(0.01, math.floor(raw_lots * 100.0) / 100.0)
        actual_risk = round(lots * dist * 100.0, 2)
        if raw_lots < 0.01:
            return risk_usd, f"0.01 лота MT5 (мин. лот даст риск ~${actual_risk:.2f} при целевом ${risk_usd:.2f})"
        return risk_usd, f"{lots:.2f} лота MT5 (риск ${actual_risk:.2f} = {risk_pct:.1f}% от ${deposit_usd:.0f})"
    else:
        btc_qty = risk_usd / dist
        notional = btc_qty * entry
        return risk_usd, f"{btc_qty:.4f} BTC (~${notional:,.0f} объём на BingX, риск ${risk_usd:.2f})"


def analyze_ict_full(data: ICTAssetData) -> FullICTAnalysis:
    cfg = load_settings()
    cur_p = data.last_price

    session = compute_session_context(data)
    htf = compute_htf_dealing_range(data)
    smt = compute_smt_divergence(data)
    neely_dir, neely_lbl = _compute_neely_top_down_vector(data)

    sweep_h1 = detect_liquidity_sweep(data.bars_h1, "H1", session, lookback=24)
    sweep_m15 = detect_liquidity_sweep(data.bars_m15, "M15", session, lookback=24)

    pd_h1, mss_h1, _, _ = detect_pd_arrays_and_structure(data.bars_h1, "H1")
    pd_m15, mss_m15, cisd_m15, ote_m15 = detect_pd_arrays_and_structure(data.bars_m15, "M15")

    # Проверяем РЕАЛЬНУЮ двухфазную механику ICT (2022 Model / Unicorn / Silver Bullet):
    # Фаза 1 (2..18 свечей назад): Sweep / MSS + Displacement создал свежий несломанный FVG / OB / Unicorn.
    # Фаза 2 (ПРЯМО СЕЙЧАС на текущей свече): цена ОТКАТИЛАСЬ в эту зону (ретест) и показала РЕАКЦИЮ от неё (не пробив телом)!
    m15_bars = data.bars_m15
    if not m15_bars:
        return FullICTAnalysis(
            data=data, session=session, htf_range=htf, smt=smt,
            sweep_h1=sweep_h1, sweep_m15=sweep_m15, mss_m15_dir=0, cisd_m15_dir=0,
            ote_zone=None, pd_arrays_m15=[], pd_arrays_h1=pd_h1,
            signal=None, watch_hint_ru="Ожидание загрузки 15-минутных свечей...",
        )
    atr_m15 = sum(b.high - b.low for b in m15_bars[-14:]) / max(1, len(m15_bars[-14:]))
    cur_b = m15_bars[-1]
    prev_b = m15_bars[-2] if len(m15_bars) >= 2 else cur_b

    # Ищем свежие зоны PD Arrays, созданные 2..18 свечей назад (чтобы это был именно откат, а не погоня за пробоем)
    min_age_ts = m15_bars[-2].timestamp if len(m15_bars) >= 2 else 0
    max_age_ts = m15_bars[-20].timestamp if len(m15_bars) >= 20 else 0

    def _find_retest_zone(direction: int, kinds: Tuple[str, ...]) -> Optional[PDArrayZone]:
        tol = atr_m15 * 0.15
        for z in reversed(pd_m15):
            if z.direction != direction or z.kind not in kinds:
                continue
            if not (max_age_ts <= z.created_ts <= min_age_ts):
                continue
            if direction == 1:
                # Откат вниз в бычью зону (фитиль коснулся зоны) + текущая свеча закрылась ВЫШЕ низа зоны и бычьей реакцией!
                touched = (cur_b.low <= z.high + tol) or (prev_b.low <= z.high + tol)
                respected = cur_b.close >= z.low - tol * 0.5 and cur_b.close > cur_b.open
                not_chased = cur_b.close <= z.high + atr_m15 * 1.1
                if touched and respected and not_chased:
                    return z
            else:
                # Откат вверх в медвежью зону (фитиль коснулся зоны) + текущая свеча закрылась НИЖЕ верха зоны и медвежьей реакцией!
                touched = (cur_b.high >= z.low - tol) or (prev_b.high >= z.low - tol)
                respected = cur_b.close <= z.high + tol * 0.5 and cur_b.close < cur_b.open
                not_chased = cur_b.close >= z.low - atr_m15 * 1.1
                if touched and respected and not_chased:
                    return z
        return None

    # Проверяем, был ли недавний свип ликвидности в последние 14 свечей M15 (Фаза 1 перед откатом!)
    def _recent_sweep_dir(direction: int) -> Optional[Tuple[float, float]]:
        if len(m15_bars) < 34:
            return None
        hist_s = m15_bars[-34:-12]
        rec_s = m15_bars[-12:-1]
        if direction == 1:
            pl = min(b.low for b in hist_s)
            if any(b.low < pl for b in rec_s) and cur_b.close > pl:
                return pl, min(b.low for b in rec_s)
        else:
            ph = max(b.high for b in hist_s)
            if any(b.high > ph for b in rec_s) and cur_b.close < ph:
                return ph, max(b.high for b in rec_s)
        return None

    candidate_dir = 0
    score = 0.0
    model_name = ""
    reasons: List[str] = []
    sweep_stop_ref: Optional[float] = None
    chosen_zone: Optional[PDArrayZone] = None

    # ШАГ 1 ICT 2022 MENTORSHIP: торгуем СТРОГО в направлении старшего HTF Bias (D1/H4/H1)!
    # Не ловим «падающие ножи» против тренда (контртренд разрешён только при нейтральном HTF Bias = 0).
    allowed_dirs = (htf.bias_dir,) if htf.bias_dir != 0 else (1, -1)

    for d in allowed_dirs:
        uni = _find_retest_zone(d, ("UNICORN",))
        fvg_ob = _find_retest_zone(d, ("FVG", "OB", "IFVG"))
        sw_info = _recent_sweep_dir(d)
        if sw_info is None and sweep_h1 and sweep_h1.direction == d:
            sw_info = (sweep_h1.swept_level, sweep_h1.sweep_extreme)

        if uni is not None and sw_info is not None:
            candidate_dir = d
            chosen_zone = uni
            sweep_stop_ref = sw_info[1]
            score += 56.0
            model_name = "ICT Unicorn Model (Sweep + Ретест Breaker/FVG)"
            reasons.append(f"Фаза 1: снята ликвидность за {_fmt_p(data.asset, sw_info[0])}.")
            reasons.append(f"Фаза 2: откат и отбой от зоны Unicorn ({_fmt_p(data.asset, uni.low)} – {_fmt_p(data.asset, uni.high)}).")
            break

        if fvg_ob is not None and sw_info is not None:
            candidate_dir = d
            chosen_zone = fvg_ob
            sweep_stop_ref = sw_info[1]
            if session.in_silver_bullet:
                score += 56.0
                model_name = f"ICT Silver Bullet ({session.silver_bullet_name})"
            else:
                score += 52.0
                model_name = "ICT 2022 Model (Sweep → Displacement → Ретест FVG/OB)"
            reasons.append(f"Фаза 1: снята ликвидность за уровнем {_fmt_p(data.asset, sw_info[0])}.")
            reasons.append(
                f"Фаза 2: откат в свежую зону {fvg_ob.kind} M15 ({_fmt_p(data.asset, fvg_ob.low)} – {_fmt_p(data.asset, fvg_ob.high)}) с подтверждённой свечой отбоя."
            )
            break

    # ЖЁСТКИЙ ФИЛЬТР ПО ИНДИКАТОРУ НИЛИ:
    # Если Нили 🔴 МЕДВЕЖИЙ -> LONG запрещён; если 🟢 БЫЧИЙ -> SHORT запрещён; если 🟡 НЕЙТРАЛЬНЫЙ -> можно в любую сторону!
    if candidate_dir != 0 and neely_dir != 0 and candidate_dir == -neely_dir:
        candidate_dir = 0
        score = 0.0
        reasons = []

    # --- СИСТЕМА БАЛЛОВ CONFLUENCE (SMT, HTF BIAS, H1 ORDER FLOW, KILLZONES, MIDNIGHT OPEN, OTE) ---
    if candidate_dir != 0:
        # 1. SMT Divergence (Золото/Серебро или BTC/ETH)
        if smt.direction == candidate_dir:
            bonus = 18.0 if "H1" in smt.timeframes else 13.0
            score += bonus
            reasons.append(f"🔥 Подтверждение SMT Divergence: {smt.details_ru}.")
        elif smt.direction == -candidate_dir:
            score -= 20.0

        # 2. HTF Bias (D1/H4) + H1 Order Flow
        if htf.bias_dir == candidate_dir:
            score += 14.0
            reasons.append(htf.bias_reason_ru + ".")
        elif htf.bias_dir == -candidate_dir:
            score -= (8.0 if (smt.direction == candidate_dir and "H1" in smt.timeframes) else 18.0)

        h1_flow = 1 if (len(data.bars_h1) >= 6 and data.bars_h1[-1].close > data.bars_h1[-6].close) else -1
        if h1_flow == candidate_dir or mss_h1 == candidate_dir:
            score += 8.0
        else:
            score -= 8.0

        if (candidate_dir == 1 and htf.zone_code == "DISCOUNT") or (candidate_dir == -1 and htf.zone_code == "PREMIUM"):
            score += 8.0
        elif (candidate_dir == 1 and htf.position_pct >= 84.0) or (candidate_dir == -1 and htf.position_pct <= 16.0):
            score -= 20.0

        # 3. Время ICT: Killzone, Silver Bullet, Macro, NY Lunch
        if session.killzone_code in ("LONDON", "NY_AM", "NY_PM"):
            score += 8.0
            reasons.append(f"Активное время: {session.killzone_ru}.")
        elif session.killzone_code == "NY_LUNCH":
            score -= 12.0

        if session.in_macro:
            score += 6.0
            reasons.append("Совпадение с 20-минутным окном ICT Macro.")

        # 4. Midnight Open (Power of 3 / AMD): покупка ниже Midnight Open, продажа выше
        if session.midnight_open is not None:
            if (candidate_dir == 1 and cur_p <= session.midnight_open) or (candidate_dir == -1 and cur_p >= session.midnight_open):
                score += 6.0
                reasons.append(f"Правило Power of 3 (AMD): цена в выгодной зоне относительно Midnight Open ({_fmt_p(data.asset, session.midnight_open)}).")

        # 5. OTE (62%–79%) по последней импульсной ноге (работает именно на откате в Фазе 2!)
        if ote_m15 is None and len(m15_bars) >= 16:
            leg_slice = m15_bars[-16:]
            l_hi = max(b.high for b in leg_slice)
            l_lo = min(b.low for b in leg_slice)
            if l_hi > l_lo:
                if candidate_dir == 1:
                    ote_m15 = (l_hi - 0.79 * (l_hi - l_lo), l_hi - 0.62 * (l_hi - l_lo))
                else:
                    ote_m15 = (l_lo + 0.62 * (l_hi - l_lo), l_lo + 0.79 * (l_hi - l_lo))
        if ote_m15 and ote_m15[0] <= cur_p <= ote_m15[1]:
            score += 8.0
            reasons.append("Точка входа идеально попала в зону OTE (62%–79% Фибоначчи).")

    min_threshold = 72.0 if cfg.get("signal_sensitivity") == "strict" else 62.0
    trade_signal: Optional[ICTTradeSignal] = None

    if candidate_dir != 0 and score >= min_threshold:
        tick = 0.05 if data.asset == "XAUUSD" else 1.0
        buf = max(tick * 3, atr_m15 * 0.30)
        if data.asset == "BTCUSDT":
            min_d = max(atr_m15 * 1.45, cur_p * 0.0055)
            max_d = max(atr_m15 * 4.2, cur_p * 0.015)
        else:
            min_d = max(atr_m15 * 1.25, cur_p * 0.0025)
            max_d = max(atr_m15 * 4.0, cur_p * 0.012)

        if candidate_dir == 1:
            base_sl = min(b.low for b in data.bars_m15[-6:])
            if sweep_stop_ref is not None:
                base_sl = min(base_sl, sweep_stop_ref)
            raw_sl = base_sl - buf
            sl_dist = min(max(cur_p - raw_sl, min_d), max_d)
            stop_loss = _round_p(data.asset, cur_p - sl_dist)
        else:
            base_sl = max(b.high for b in data.bars_m15[-6:])
            if sweep_stop_ref is not None:
                base_sl = max(base_sl, sweep_stop_ref)
            raw_sl = base_sl + buf
            sl_dist = min(max(raw_sl - cur_p, min_d), max_d)
            stop_loss = _round_p(data.asset, cur_p + sl_dist)

        risk_d = abs(cur_p - stop_loss)
        tp1 = _round_p(data.asset, cur_p + candidate_dir * (1.00 * risk_d))
        tp2 = _round_p(data.asset, cur_p + candidate_dir * (2.00 * risk_d))

        # TP3 — к противоположной внешней ликвидности (DOL), но не меньше 3.1R и не дальше 5.5R
        base_tp3 = cur_p + candidate_dir * (3.20 * risk_d)
        if (htf.dol_target - cur_p) * candidate_dir > 3.1 * risk_d and abs(htf.dol_target - cur_p) <= 5.5 * risk_d:
            base_tp3 = htf.dol_target
        tp3 = _round_p(data.asset, base_tp3)
        rr = round(abs(tp3 - cur_p) / max(risk_d, 1e-9), 2)

        risk_pct = float(cfg.get("risk_percent", 1.0))
        dep = float(cfg.get("gold_deposit_usd", 1000.0) if data.asset == "XAUUSD" else cfg.get("btc_deposit_usd", 1000.0))
        risk_usd, pos_label = _format_position_size(data.asset, cur_p, stop_loss, dep, risk_pct)

        bucket = int(time.time() // 1800)
        sig_id = f"ICT_{data.asset}_{'L' if candidate_dir == 1 else 'S'}_{bucket}"
        if neely_dir == 1:
            n_badge = "🟢 тренд"
        elif neely_dir == -1:
            n_badge = "🔴 тренд"
        else:
            n_badge = "🟡 нейтрал"

        trade_signal = ICTTradeSignal(
            signal_id=sig_id,
            asset=data.asset,
            display_name=data.display_name,
            direction=candidate_dir,
            direction_str="LONG (ПОКУПКА)" if candidate_dir == 1 else "SHORT (ПРОДАЖА)",
            entry_timeframe="M15 (контекст D1 / H4 / H1 + SMT)",
            created_ts=time.time(),
            entry_price=_round_p(data.asset, cur_p),
            stop_loss=stop_loss,
            tp1=tp1,
            tp2=tp2,
            tp3=tp3,
            rr_ratio=rr,
            confidence_score=min(98.0, round(score, 0)),
            risk_percent_used=risk_pct,
            risk_usd=risk_usd,
            position_size_label=pos_label,
            model_name_ru=model_name,
            reasons_ru=reasons,
            neely_badge=n_badge,
        )
        watch_hint = "Сформирован активный сигнал ICT!"
    else:
        if htf.bias_dir == 1:
            watch_hint = (
                f"HTF контекст БЫЧИЙ (цель BSL: {_fmt_p(data.asset, htf.dol_target)}). "
                f"Ждём снятия локального минимума (или бычьей SMT с {data.smt_display_name}) + MSS и ретеста бычьего FVG/OB в зоне Discount."
            )
        elif htf.bias_dir == -1:
            watch_hint = (
                f"HTF контекст МЕДВЕЖИЙ (цель SSL: {_fmt_p(data.asset, htf.dol_target)}). "
                f"Ждём снятия локального максимума (или медвежьей SMT с {data.smt_display_name}) + MSS и ретеста медвежьего FVG/OB в зоне Premium."
            )
        else:
            watch_hint = (
                f"Старший диапазон в балансе ({htf.zone_ru}). Ждём выхода к границам "
                f"{_fmt_p(data.asset, htf.range_low)} – {_fmt_p(data.asset, htf.range_high)}, свипа ликвидности и подтверждения SMT."
            )

    return FullICTAnalysis(
        data=data,
        session=session,
        htf_range=htf,
        smt=smt,
        sweep_h1=sweep_h1,
        sweep_m15=sweep_m15,
        mss_m15_dir=mss_m15,
        cisd_m15_dir=cisd_m15,
        ote_zone=ote_m15,
        pd_arrays_m15=pd_m15,
        pd_arrays_h1=pd_h1,
        signal=trade_signal,
        watch_hint_ru=watch_hint,
        neely_top_down_dir=neely_dir,
        neely_top_down_label=neely_lbl,
    )
