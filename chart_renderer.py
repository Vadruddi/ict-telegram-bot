# -*- coding: utf-8 -*-
"""
Карточка разметки Нили (NEoWave) в стиле второго бота (renderer.js):
- Тёмный холст 1600px: свечи, разметка волн полилинией с подписями у вершин,
  пунктирная линия подтверждения/канала, правая шкала цен с плашками уровней.
- Справа — зона «Условные варианты» с планом сделки (вход/SL/TP1-TP3).
- Под графиком — разметка, подтверждение, контекст ТФ D1/288m/H1/M15, кандидаты.
Единственный рендерер: отдельного «свечного» скрина нет.
"""

from __future__ import annotations

import bisect
import datetime
import math
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageDraw, ImageFont

from config import CHARTS_DIR
from ict_engine import FullICTAnalysis, ICTTradeSignal, price_decimals
from wave_chart import build_wave_chart

# focus_tf -> (поле баров, период сек, поле sub_bars, поле графика, поле отчёта, целевое число моноволн)
_TF_RENDER = {
    "D1": ("bars_d1", 86400, "bars_h1", "chart_d1", "neo_d1", 34),
    "H4": ("bars_h4", 14400, "bars_h1", "chart_h4", "neo_h4", 44),
    "H1": ("bars_h1", 3600, "bars_m5", "chart_h1", "neo_h1", 44),
    "M15": ("bars_m15", 900, "bars_m1", "chart_m15", "neo_m15", 44),
    "M5": ("bars_m5", 300, "bars_m1", "chart_m5", "neo_m5", 44),
    "288m": ("bars_288m", 17280, "bars_m15", "chart_288m", "neo_288m", 38),
}

C = {
    "bg": (10, 17, 27),
    "panel": (16, 28, 42),
    "chart": (11, 20, 32),
    "forecast": (16, 29, 45),
    "grid": (40, 57, 75),
    "muted": (141, 164, 186),
    "text": (230, 237, 245),
    "up": (50, 199, 154),
    "down": (240, 100, 121),
    "amber": (244, 199, 120),
    "wave": (168, 215, 244),
}


def _mix(fg: Tuple[int, int, int], bg: Tuple[int, int, int], alpha: float) -> Tuple[int, int, int]:
    return tuple(int(round(f * alpha + b * (1.0 - alpha))) for f, b in zip(fg, bg))


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    win_fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    candidates = [
        "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf",
        "segoeuib.ttf" if bold else "segoeui.ttf",
        "arialbd.ttf" if bold else "arial.ttf",
    ]
    for name in candidates:
        for base in (Path("/usr/share/fonts/truetype/dejavu"), win_fonts):
            fp = base / name
            if fp.exists():
                try:
                    return ImageFont.truetype(str(fp), size=size)
                except Exception:
                    pass
    return ImageFont.load_default()


def _fmt_p(asset: str, p: float) -> str:
    return f"{p:,.{price_decimals(asset, p)}f}".replace(",", " ")


def _wrap_words(value: Any, max_chars: int) -> List[str]:
    words = str(value or "").strip().split()
    lines: List[str] = []
    cur = ""
    for w in words:
        if cur and len(cur) + len(w) + 1 > max_chars:
            lines.append(cur)
            cur = w
        else:
            cur = (cur + " " + w) if cur else w
    if cur:
        lines.append(cur)
    return lines or [""]


def _nice_step(span: float) -> float:
    span = max(float(span), 1e-12)
    base = 10.0 ** math.floor(math.log10(max(span / 6.0, 1e-14)))
    ratio = span / 6.0 / base
    mult = next((v for v in (1.0, 2.0, 2.5, 5.0, 10.0) if v >= ratio), 10.0)
    return base * mult


def _dashed(draw: ImageDraw.ImageDraw, p1: Tuple[float, float], p2: Tuple[float, float], color: Tuple[int, int, int], width: int = 2, dash: float = 9.0, gap: float = 7.0) -> None:
    x1, y1 = p1
    x2, y2 = p2
    dist = math.hypot(x2 - x1, y2 - y1)
    if dist <= 0:
        return
    ux, uy = (x2 - x1) / dist, (y2 - y1) / dist
    pos = 0.0
    while pos < dist:
        end = min(dist, pos + dash)
        draw.line([(x1 + ux * pos, y1 + uy * pos), (x1 + ux * end, y1 + uy * end)], fill=color, width=width)
        pos += dash + gap


def _dashed_polyline(draw: ImageDraw.ImageDraw, pts: Sequence[Tuple[float, float]], color: Tuple[int, int, int], width: int = 2, dash: float = 4.0, gap: float = 5.0) -> None:
    for a, b in zip(pts, pts[1:]):
        _dashed(draw, a, b, color, width=width, dash=dash, gap=gap)


def _unit_ts(chart: Any, points_map: Dict[int, int], unit: int) -> Optional[float]:
    ts = points_map.get(unit)
    if ts is not None:
        return float(ts)
    for sw in getattr(chart, "swings", None) or []:
        if sw.start_unit == unit:
            return float(sw.start_ts)
        if sw.end_unit == unit:
            return float(sw.end_ts)
    return None


def _line_price_at_ts(chart: Any, points_map: Dict[int, int], line: Any, at_ts: float) -> Optional[float]:
    t1 = _unit_ts(chart, points_map, int(line.u1))
    t2 = _unit_ts(chart, points_map, int(line.u2))
    if t1 is None or t2 is None:
        return None
    if t2 == t1:
        return float(line.p2)
    return float(line.p1 + (line.p2 - line.p1) * (at_ts - t1) / (t2 - t1))


def _pattern_outlook(
    pat: Any,
    chart: Any,
    points_map: Dict[int, int],
    period_sec: float,
    bars: List[Any],
    pattern_start_price: Optional[float],
    cur_price: float,
) -> Optional[Dict[str, Any]]:
    """Ожидаемый ход паттерна: цель и цена-триггер входа (пробой линии подтверждения / старт терминала)."""
    direction = int(getattr(pat, "expected_next_dir", 0) or 0)
    target = getattr(pat, "projected_target", None)
    if direction not in (1, -1) or target is None:
        return None
    target = float(target)
    if not math.isfinite(target) or target <= 0:
        return None
    trigger: Optional[float] = None
    kind = str(getattr(pat, "code", "") or "").upper()
    if kind == "TERMINAL" and pattern_start_price:
        trigger = float(pattern_start_price)
    else:
        line = getattr(pat, "confirmation_line", None)
        if line is not None and bars:
            trigger = _line_price_at_ts(chart, points_map, line, float(bars[-1].timestamp) + float(period_sec))
    if trigger is None or not math.isfinite(trigger) or trigger <= 0:
        return None
    return {
        "dir": direction,
        "target": target,
        "trigger": trigger,
        "lineName": str(getattr(getattr(pat, "confirmation_line", None), "name", "") or ""),
        "crossed": (direction > 0 and cur_price > trigger) or (direction < 0 and cur_price < trigger),
    }


def _status_of(sig: Optional[ICTTradeSignal], conf: Dict[str, Any], pat: Any) -> Tuple[str, Tuple[int, int, int]]:
    if sig is not None:
        return ("СИГНАЛ " + ("ЛОНГ" if sig.direction > 0 else "ШОРТ"), C["up"])
    st = str(conf.get("status") or "na")
    if st == "pass":
        return ("ПОДТВЕРЖДЁН", C["up"])
    if st == "watch":
        return ("ОЖИДАНИЕ", C["amber"])
    if st == "fail":
        return ("ОТМЕНА", C["down"])
    if pat is None:
        return ("НЕТ ПАТТЕРНА", C["muted"])
    return ("НАБЛЮДЕНИЕ", C["amber"])


def render_wave_chart(
    analysis: FullICTAnalysis,
    focus_tf: str = "M15",
    override_signal: Optional[ICTTradeSignal] = None,
) -> Path:
    """Карточка разметки Нили: свечи + волны + подтверждение + уровни + контекст ТФ."""
    focus = focus_tf if focus_tf in _TF_RENDER else "M15"
    bars_attr, period, sub_attr, chart_attr, neo_attr, target = _TF_RENDER[focus]
    bars_src = list(getattr(analysis.data, bars_attr, None) or [])
    sub_bars = getattr(analysis.data, sub_attr, None)
    chart = getattr(analysis, chart_attr, None) or build_wave_chart(bars_src, focus, period, sub_bars=sub_bars, target_monowaves=target)
    neo = getattr(analysis, neo_attr, None)
    if neo is None:
        from neowave_engine import analyze_neowave
        neo = analyze_neowave(chart, bars=bars_src)

    asset = analysis.data.asset
    tf = chart.timeframe
    sig = override_signal or analysis.signal
    if sig is not None and (sig.asset != asset or not str(sig.entry_timeframe).startswith(f"{tf} ")):
        sig = None
    period_sec = max(1, int(chart.period_sec or 900))
    cur_price = float(analysis.data.last_price)
    bars = [b for b in bars_src if b.close > 0 and b.high > 0 and b.low > 0][-100:]
    pat = neo.primary_pattern

    params = (getattr(analysis, "wave_params_by_tf", None) or {}).get(tf) or {}
    conf = (params.get("neely") or {}).get("confirmation") or {}
    if not conf and pat is not None:
        conf = {"status": "na", "stage": 0}

    points_map = {pt.time_unit: pt.timestamp for pt in chart.points}
    pattern_start_price: Optional[float] = None
    if pat is not None and pat.labels:
        first_unit = pat.labels[0][0]
        prev_swing = next((s for s in reversed(chart.swings) if s.end_unit == first_unit), None)
        if prev_swing is not None:
            pattern_start_price = float(prev_swing.start_price)
    # План без подтверждённого сигнала: пунктир «куда ждём цену» + триггер.
    # Если сигнал уже есть на другом ТФ — на этом ТФ пунктир не рисуем, чтобы не путать вход.
    has_any_signal = analysis.signal is not None or override_signal is not None
    outlook = None if has_any_signal or pat is None else _pattern_outlook(
        pat, chart, points_map, period_sec, bars, pattern_start_price, cur_price
    )

    W = 1600
    L, T, R, B = 28, 116, 1395, 722
    has_forecast = sig is not None or outlook is not None
    history_end = 1145 if has_forecast else R

    bar_prices: List[float] = []
    for b in bars:
        bar_prices.extend([b.high, b.low])
    if bars:
        bar_prices.append(bars[-1].close)
    bar_prices.append(cur_price)
    levels_for_bounds: List[float] = []
    if pat is not None:
        for value in (getattr(pat, "invalidation_price", None), getattr(pat, "projected_target", None)):
            if value is not None and value > 0:
                levels_for_bounds.append(float(value))
    if sig is not None:
        levels_for_bounds.extend([sig.entry_price, sig.stop_loss, sig.tp1, sig.tp2, sig.tp3])
    if outlook is not None:
        levels_for_bounds.append(outlook["trigger"])
    all_prices = [p for p in bar_prices + levels_for_bounds if p and math.isfinite(p) and p > 0]
    if not all_prices:
        all_prices = [cur_price if cur_price > 0 else 100.0]
    p_min, p_max = min(all_prices), max(all_prices)
    # Слишком далёкие цели не должны сплющивать свечи: ограничиваем диапазон вокруг цены.
    span_raw = max(p_max - p_min, cur_price * 0.002)
    if sig is not None:
        cap_lo, cap_hi = cur_price - span_raw * 1.5, cur_price + span_raw * 1.5
        p_min, p_max = max(p_min, cap_lo), min(p_max, cap_hi)
    pad = max((p_max - p_min) * 0.06, 1e-6)
    p_min -= pad
    p_max += pad

    fonts: Dict[Tuple[int, bool], Any] = {}

    def font(size: int, bold: bool = False):
        key = (size, bold)
        if key not in fonts:
            fonts[key] = _load_font(size, bold=bold)
        return fonts[key]

    def y_of(price: float) -> float:
        return T + (p_max - price) / (p_max - p_min) * (B - T)

    n = len(bars)
    step_x = (history_end - L - 16) / max(1, n)

    def x_at(idx: float) -> float:
        return L + 8 + (idx + 0.5) * step_x

    t_first = bars[0].timestamp if bars else 0
    t_last = (bars[-1].timestamp if bars else 0)
    t_end = t_last + period_sec
    bar_centers = [b.timestamp + period_sec / 2.0 for b in bars]

    def x_of_ts(ts: float) -> float:
        if len(bar_centers) < 2 or t_end <= t_first:
            return L + 8
        idx = (float(ts) - bar_centers[0]) / max(1.0, (bar_centers[-1] - bar_centers[0])) * (n - 1)
        idx = max(0.0, min(float(n - 1), idx))
        return x_at(idx)

    # ---- Первый проход: собираем точки разметки, уровни и уровни цен для правой шкалы ----
    points_map = {pt.time_unit: pt.timestamp for pt in chart.points}
    wave_pts: List[Tuple[float, float, str]] = []  # (ts, price, label)
    if pat is not None and pat.labels:
        first_unit = pat.labels[0][0]
        prev_swing = next((s for s in reversed(chart.swings) if s.end_unit == first_unit), None)
        if prev_swing is not None:
            wave_pts.append((float(prev_swing.start_ts), float(prev_swing.start_price), "0"))
        for u, price, lab in pat.labels:
            ts = points_map.get(u)
            if ts is not None and math.isfinite(price):
                wave_pts.append((float(ts), float(price), str(lab)))

    price_marks: List[Dict[str, Any]] = []

    def add_mark(p: float, caption: str, color: Tuple[int, int, int], x_start: float = L) -> None:
        if not (math.isfinite(p) and p_min <= p <= p_max):
            return
        price_marks.append({"p": float(p), "caption": caption, "color": color, "x": float(x_start)})

    if sig is not None:
        add_mark(sig.entry_price, "Вход", C["up"] if sig.direction > 0 else C["down"], L)
        add_mark(sig.stop_loss, "Стоп", C["down"], L)
        add_mark(sig.tp1, "TP1", C["up"], L)
        add_mark(sig.tp2, "TP2", C["up"], L)
        add_mark(sig.tp3, "TP3", C["up"], L)
    else:
        if pat is not None:
            inval = getattr(pat, "invalidation_price", None)
            if inval is not None and inval > 0:
                add_mark(float(inval), "Отмена", C["amber"], L)
            target = getattr(pat, "projected_target", None)
            if target is not None and target > 0:
                add_mark(float(target), "Цель", C["up"], L)
            if outlook is not None:
                add_mark(outlook["trigger"], "Триггер", C["up"] if outlook["dir"] > 0 else C["down"], L)
    add_mark(cur_price, "Цена", C["text"], L)

    # ---- Предварительная оценка высоты по текстовым блокам ----
    status_text, status_color = _status_of(sig, conf, pat)
    conf_status = str(conf.get("status") or "na")
    conf_stage = int(conf.get("stage") or 0)
    conf_detail = str(conf.get("detail") or "").strip()
    conf_color = C["up"] if conf_status == "pass" else (C["down"] if conf_status == "fail" else (C["amber"] if conf_status == "watch" else C["muted"]))

    if pat is not None:
        pattern_line = f"Разметка: {pat.name_ru} [{pat.subtype}] · направление {'▲' if pat.expected_next_dir >= 0 else '▼'} · соответствие {pat.score:.0f}%"
    else:
        pattern_line = f"Разметка: {neo.phase_label_ru}"
    pattern_wrapped = _wrap_words(pattern_line, 96)
    conf_line = f"Подтверждение: {conf_status} (стадия {conf_stage})" + (f" · {conf_detail}" if conf_detail else "")
    conf_wrapped = _wrap_words(conf_line, 100)
    candidates_names = []
    for c in neo.all_candidates:
        nm = f"{c.name_ru} [{c.subtype}]"
        if nm not in candidates_names:
            candidates_names.append(nm)
    candidates_line = "Разметки-кандидаты: " + " · ".join(candidates_names[:4]) if candidates_names else ""
    cand_wrapped = _wrap_words(candidates_line, 105) if candidates_line else []

    has_sig_card = sig is not None
    sig_card_h = 98 if has_sig_card else 0
    tf_cards_h = 104 + 34
    info_start = B + 80
    est_conf_lines = len(conf_wrapped)
    est_pat_lines = len(pattern_wrapped)
    est_cand_lines = len(cand_wrapped)
    row_est = info_start
    row_est += est_pat_lines * (24 + 9) + 8
    row_est += est_conf_lines * (20 + 9) + 10
    if has_sig_card:
        row_est += sig_card_h + 14
    row_est += 34 + tf_cards_h + 18
    if est_cand_lines:
        row_est += est_cand_lines * (20 + 9) + 8
    row_est += 34 + 18
    H = max(B + 160, row_est + 18)

    img = Image.new("RGB", (W, H), C["bg"])
    draw = ImageDraw.Draw(img)

    # ================= HEADER =================
    draw.text((28, 48), f"{asset}  /  {tf}", font=font(37, True), fill=C["text"], anchor="ls")
    subtitle = f"{analysis.data.source_label} · {analysis.data.display_name} · {len(bars)} свечей · {len(chart.monowaves)} моноволн"
    while draw.textlength(subtitle, font=font(21)) > 1250 and len(subtitle) > 10:
        subtitle = subtitle[:-2]
    draw.text((28, 85), subtitle, font=font(21), fill=C["muted"], anchor="ls")

    draw.rounded_rectangle([1300, 19, 1572, 64], radius=10, fill=C["panel"])
    st_font = font(23, True)
    while draw.textlength(status_text, font=st_font) > 250:
        st_font = font(getattr(st_font, "size", 23) - 1, True)
    draw.text((1436, 42), status_text, font=st_font, fill=status_color, anchor="mm")
    unit = "USD" if asset == "XAUUSD" else "USDT"
    draw.text((1572, 88), f"{_fmt_p(asset, cur_price)} {unit}", font=font(23, True), fill=C["text"], anchor="rs")

    # ================= PLOT BACKGROUND =================
    draw.rounded_rectangle([L, T, W - 28, B], radius=12, fill=C["chart"])
    if has_forecast:
        draw.rounded_rectangle([x_at(n - 1), T, R, B], radius=12, fill=C["forecast"])

    # Grid & price ticks
    step = _nice_step(p_max - p_min)
    ticks: List[float] = []
    tick = math.ceil(p_min / step) * step
    while tick <= p_max + step * 1e-8 and len(ticks) < 14:
        ticks.append(tick)
        tick += step
    grid_col = _mix(C["grid"], C["chart"], 0.55)
    for tk in ticks:
        ty = y_of(tk)
        draw.line([(L, ty), (R, ty)], fill=grid_col, width=1)
    time_idx = sorted(set(round((n - 1) * f) for f in (0, 0.2, 0.4, 0.6, 0.8, 1.0)))
    for i in time_idx:
        if 0 <= i < n:
            draw.line([(x_at(i), T), (x_at(i), B)], fill=_mix(C["grid"], C["chart"], 0.4), width=1)

    # Candles
    if n:
        bw = max(1.0, step_x * 0.68)
        for i, b in enumerate(bars):
            x = x_at(i)
            col = C["up"] if b.close >= b.open else C["down"]
            draw.line([(x, y_of(b.high)), (x, y_of(b.low))], fill=col, width=1)
            top = min(y_of(b.open), y_of(b.close))
            bot = max(y_of(b.open), y_of(b.close))
            draw.rectangle([x - bw / 2, top, x + bw / 2, max(top + 1.7, bot)], fill=col)
    else:
        draw.text((L + 40, T + 220), "Нет свечных данных для графика", font=font(24, True), fill=C["muted"])

    # Confirmation / channel line (amber dashed) with anchor dots
    if pat is not None and pat.confirmation_line is not None and points_map:
        cl = pat.confirmation_line
        units_sorted = sorted(points_map.keys())
        if len(units_sorted) >= 2:
            u0, u1 = units_sorted[0], units_sorted[-1]
            t0 = points_map[u0]
            t1 = points_map[u1]
            slope_ts = (t1 - t0) / max(1, u1 - u0)

            def x_of_unit(u: float) -> float:
                ts = t0 + (u - u0) * slope_ts
                return x_of_ts(ts)

            ua = max(u0, cl.u1 - 2)
            ub = max(ua + 1, min(u1 + 4, int(cl.u2 + max(3, (u1 - u0) * 0.12))))
            a = (x_of_unit(ua), y_of(cl.price_at(int(round(ua)))))
            b_pt = (x_of_unit(ub), y_of(cl.price_at(int(round(ub)))))
            # clip line to plot box
            draw_dash_col = _mix(C["amber"], C["chart"], 0.85)
            _dashed(draw, a, b_pt, draw_dash_col, width=2, dash=8, gap=6)
            for u_anc, p_anc in ((cl.u1, cl.price_at(cl.u1)), (cl.u2, cl.price_at(cl.u2))):
                ax, ay = x_of_unit(u_anc), y_of(p_anc)
                if L <= ax <= history_end and T <= ay <= B:
                    draw.ellipse([ax - 4, ay - 4, ax + 4, ay + 4], fill=C["amber"], outline=C["chart"], width=1)
            lx, ly = b_pt
            if T + 10 <= ly <= B - 20 and L <= lx <= R - 150:
                draw.text((min(lx, R - 150), ly - 26), f"Линия {cl.name}", font=font(18, True), fill=C["amber"], anchor="la")

    # Wave markup: polyline + dots + labels with dark stroke (second-bot style)
    if wave_pts:
        draw_pts: List[Tuple[float, float, float, str]] = []
        for ts, price, lab in wave_pts:
            if ts < t_first - period_sec * 2:
                continue
            px, py = x_of_ts(ts), y_of(price)
            px = max(L + 8, min(history_end - 8, px))
            if T + 8 <= py <= B - 8:
                draw_pts.append((px, py, price, lab))
        if len(draw_pts) >= 2:
            poly_col = _mix(C["wave"], C["chart"], 0.62)
            draw.line([(p[0], p[1]) for p in draw_pts], fill=poly_col, width=2)
            for k, (px, py, price, lab) in enumerate(draw_pts):
                prev_p = draw_pts[k - 1][2] if k > 0 else None
                next_p = draw_pts[k + 1][2] if k + 1 < len(draw_pts) else None
                is_high = (prev_p is None or price >= prev_p) and (next_p is None or price >= next_p)
                draw.ellipse([px - 3, py - 3, px + 3, py + 3], fill=C["wave"])
                if is_high:
                    draw.text((px, py - 12), lab, font=font(23, True), fill=C["wave"], anchor="mb", stroke_width=3, stroke_fill=C["chart"])
                else:
                    draw.text((px, py + 12), lab, font=font(23, True), fill=C["wave"], anchor="mt", stroke_width=3, stroke_fill=C["chart"])
    elif chart.swings:
        sw_pts: List[Tuple[float, float]] = []
        for s in chart.swings:
            if s.end_ts < t_first - period_sec * 2:
                continue
            px = max(L + 8, min(history_end - 8, x_of_ts(s.end_ts)))
            py = y_of(s.end_price)
            if T + 8 <= py <= B - 8:
                sw_pts.append((px, py))
        if len(sw_pts) >= 2:
            _dashed_polyline(draw, sw_pts, _mix(C["wave"], C["chart"], 0.55), width=2, dash=4, gap=5)

    # Observational horizontal levels (no plan) — amber dashed from L to R
    if sig is None and pat is not None:
        for mk in price_marks:
            if mk["caption"] in ("Отмена", "Цель"):
                _dashed(draw, (L, y_of(mk["p"])), (R, y_of(mk["p"])), _mix(mk["color"], C["chart"], 0.8), width=2, dash=5, gap=6)

    # Forecast zone for confirmed signal (dashed path, shaded risk/reward, entry badge)
    if has_forecast and sig is not None:
        last_x = x_at(n - 1)
        last_y = y_of(cur_price)
        _dashed(draw, (last_x, T), (last_x, B), _mix(C["muted"], C["chart"], 0.55), width=2, dash=5, gap=7)
        draw.text((last_x + 16, T + 29), "Условные варианты", font=font(19, True), fill=C["muted"], anchor="ls")
        future_span = R - last_x - 22
        entry_x = last_x + future_span * 0.28
        end_x = last_x + future_span * 0.9
        entry_y, stop_y, tp_y = y_of(sig.entry_price), y_of(sig.stop_loss), y_of(sig.tp3)
        color = C["up"] if sig.direction > 0 else C["down"]
        # shaded risk / reward areas
        risk_lo, risk_hi = (min(entry_y, stop_y), max(entry_y, stop_y))
        rew_lo, rew_hi = (min(entry_y, tp_y), max(entry_y, tp_y))
        draw.rectangle([entry_x, risk_lo, end_x, risk_hi], fill=_mix(C["down"], C["forecast"], 0.12))
        draw.rectangle([entry_x, rew_lo, end_x, rew_hi], fill=_mix(C["up"], C["forecast"], 0.13))
        # dashed trajectory: last close -> entry -> TP3
        path_pts = [(last_x, last_y), (entry_x, entry_y), (end_x, tp_y)]
        _dashed_polyline(draw, path_pts, color, width=3, dash=9, gap=7)
        # arrowhead
        p_prev, p_end = path_pts[-2], path_pts[-1]
        ang = math.atan2(p_end[1] - p_prev[1], p_end[0] - p_prev[0])
        for da in (-0.45, 0.45):
            ax = p_end[0] - 16 * math.cos(ang + da)
            ay = p_end[1] - 16 * math.sin(ang + da)
            draw.line([p_end, (ax, ay)], fill=color, width=3)
        # entry badge
        draw.ellipse([entry_x - 13, entry_y - 13, entry_x + 13, entry_y + 13], fill=C["chart"], outline=color, width=2)
        draw.text((entry_x, entry_y + 1), "L" if sig.direction > 0 else "S", font=font(16, True), fill=color, anchor="mm")
        # signal level lines from L to end_x
        for mk in price_marks:
            if mk["caption"] in ("Вход", "Стоп", "TP1", "TP2", "TP3"):
                _dashed(draw, (L, y_of(mk["p"])), (end_x, y_of(mk["p"])), _mix(mk["color"], C["forecast"], 0.55), width=2, dash=5, gap=6)

    # Pattern outlook without signal: dashed expected path + entry trigger price
    if outlook is not None:
        last_x = x_at(n - 1) if n else history_end
        last_y = y_of(cur_price)
        _dashed(draw, (last_x, T), (last_x, B), _mix(C["muted"], C["chart"], 0.55), width=2, dash=5, gap=7)
        draw.text((last_x + 16, T + 29), "Ожидаемый ход", font=font(19, True), fill=C["muted"], anchor="ls")
        future_span = R - last_x - 22
        color = C["up"] if outlook["dir"] > 0 else C["down"]
        trig_y = y_of(outlook["trigger"])
        target_y = y_of(outlook["target"])
        end_x = last_x + future_span * 0.78
        _dashed(draw, (last_x, trig_y), (end_x, trig_y), _mix(color, C["forecast"], 0.6), width=2, dash=5, gap=6)
        if outlook["crossed"]:
            path_pts = [(last_x, last_y), (end_x, target_y)]
            trig_x = last_x
            trigger_txt = f"Триггер {_fmt_p(asset, outlook['trigger'])} (пересечён)"
        else:
            trig_x = last_x + future_span * 0.34
            path_pts = [(last_x, last_y), (trig_x, trig_y), (end_x, target_y)]
            trigger_txt = f"Триггер после {_fmt_p(asset, outlook['trigger'])}"
        draw.ellipse([trig_x - 12, trig_y - 12, trig_x + 12, trig_y + 12], fill=C["chart"], outline=color, width=2)
        draw.text((trig_x, trig_y + 1), "Т", font=font(14, True), fill=color, anchor="mm")
        above = trig_y - T > 40
        draw.text(
            (last_x + 14, trig_y - 12 if above else trig_y + 12),
            trigger_txt,
            font=font(17, True), fill=color, anchor="ls" if above else "lt",
            stroke_width=2, stroke_fill=C["forecast"],
        )
        _dashed_polyline(draw, path_pts, color, width=3, dash=9, gap=7)
        p_prev, p_end = path_pts[-2], path_pts[-1]
        ang = math.atan2(p_end[1] - p_prev[1], p_end[0] - p_prev[0])
        for da in (-0.45, 0.45):
            ax = p_end[0] - 16 * math.cos(ang + da)
            ay = p_end[1] - 16 * math.sin(ang + da)
            draw.line([p_end, (ax, ay)], fill=color, width=3)
        above_t = target_y - T > 40
        draw.text(
            (end_x, target_y - 12 if above_t else target_y + 12),
            f"Цель {_fmt_p(asset, outlook['target'])}",
            font=font(17, True), fill=color, anchor="ms",
            stroke_width=2, stroke_fill=C["forecast"],
        )

    # Current price horizontal line + dot on last candle
    _dashed(draw, (L, y_of(cur_price)), (R, y_of(cur_price)), _mix(C["text"], C["chart"], 0.35), width=1, dash=4, gap=5)
    if n:
        draw.ellipse([x_at(n - 1) - 4, y_of(cur_price) - 4, x_at(n - 1) + 4, y_of(cur_price) + 4], fill=C["text"])

    # ---- Right price axis: ticks + packed level pills with leader lines ----
    draw.line([(R, T), (R, B)], fill=C["grid"], width=1)
    price_marks.sort(key=lambda m: y_of(m["p"]))
    prev_ly = T - 11.0
    for mk in price_marks:
        ly = max(y_of(mk["p"]), prev_ly + 26.0, T + 15.0)
        mk["ly"] = ly
        prev_ly = ly
    next_ly = B + 13.0
    for mk in reversed(price_marks):
        mk["ly"] = min(mk["ly"], next_ly - 26.0, B - 13.0)
        next_ly = mk["ly"]
    for tk in ticks:
        ty = y_of(tk)
        if any(abs(mk["ly"] - ty) < 25.0 for mk in price_marks):
            continue
        draw.line([(R, ty), (R + 5, ty)], fill=C["muted"], width=1)
        draw.text((R + 12, ty), _fmt_p(asset, tk), font=font(18), fill=C["muted"], anchor="lm")
    for mk in price_marks:
        ly = mk["ly"]
        draw.line([(R, y_of(mk["p"])), (R + 9, ly)], fill=mk["color"], width=1)
        draw.rounded_rectangle([R + 10, ly - 12, R + 176, ly + 13], radius=4, fill=C["panel"])
        txt = f"{mk['caption']} • {_fmt_p(asset, mk['p'])}"
        size = 17
        while draw.textlength(txt, font=font(size, True)) > 158 and size > 11:
            size -= 1
        draw.text((R + 16, ly + 1), txt, font=font(size, True), fill=mk["color"], anchor="lm")

    # ---- Time axis ----
    draw.line([(L, B), (R, B)], fill=C["grid"], width=1)
    long_span = n > 1 and (bars[-1].timestamp - bars[0].timestamp) >= 86400
    for i in time_idx:
        if not (0 <= i < n):
            continue
        dt = datetime.datetime.fromtimestamp(bars[i].timestamp, tz=datetime.timezone.utc)
        lbl = dt.strftime("%m-%d %H:%M") if long_span else dt.strftime("%H:%M")
        anchor = "ls" if i == 0 else ("rs" if i == n - 1 else "ms")
        draw.text((x_at(i), B + 31), lbl, font=font(18), fill=C["muted"], anchor=anchor)
    draw.text((R + 12, B + 31), "UTC", font=font(17), fill=C["muted"], anchor="ls")

    # ================= INFO BLOCKS BELOW PLOT =================
    row = info_start
    for line in pattern_wrapped:
        draw.text((28, row), line, font=font(24, True), fill=C["text"] if pat is not None else C["amber"], anchor="ls")
        row += 24 + 9
    row += 8
    for line in conf_wrapped:
        draw.text((28, row), line, font=font(20, True), fill=conf_color, anchor="ls")
        row += 20 + 9
    row += 10

    # Signal panel (like second-bot scenario card)
    if has_sig_card and sig is not None:
        color = C["up"] if sig.direction > 0 else C["down"]
        h_card = sig_card_h
        draw.rounded_rectangle([28, row, 1572, row + h_card - 14], radius=12, fill=C["panel"])
        head = f"{'LONG' if sig.direction > 0 else 'SHORT'} · {sig.model_name_ru} · {sig.entry_timeframe}"
        draw.text((48, row + 32), head, font=font(25, True), fill=color, anchor="ls")
        draw.text((1552, row + 32), f"RR {sig.rr_ratio:.2f}", font=font(25, True), fill=color, anchor="rs")
        lv = (
            f"Вход {_fmt_p(asset, sig.entry_price)}    SL {_fmt_p(asset, sig.stop_loss)}    "
            f"TP1 {_fmt_p(asset, sig.tp1)}    TP2 {_fmt_p(asset, sig.tp2)}    TP3 {_fmt_p(asset, sig.tp3)}"
        )
        draw.text((48, row + 67), lv, font=font(22, True), fill=C["text"], anchor="ls")
        row += h_card + 14

    # Timeframe context cards D1 / H4 / H1 / M15 / M5
    draw.text((28, row), "Контекст таймфреймов · Нили / NEoWave", font=font(23, True), fill=C["text"], anchor="ls")
    row += 16
    tf_items = tuple(
        (tf_name, getattr(analysis, "neo_" + tf_name.lower(), None))
        for tf_name in ("D1", "H4", "H1", "M15", "M5")
    )
    card_gap = 10.0
    card_w = (1544 - card_gap * 4) / 5.0
    for i, (tf_name, rep) in enumerate(tf_items):
        if rep is None:
            continue
        x = 28 + i * (card_w + card_gap)
        y0 = row
        draw.rounded_rectangle([x, y0, x + card_w, y0 + 104], radius=10, fill=C["panel"])
        draw.text((x + 16, y0 + 26), tf_name, font=font(19, True), fill=C["wave"] if tf_name == tf else C["muted"], anchor="ls")
        arrow = "▲" if rep.psych_trend_dir >= 0 else "▼"
        rpat = rep.primary_pattern
        if rpat is not None:
            nm = f"{rpat.name_ru}"
            col = C["wave"]
            sub = f"{arrow} {nm} · {rpat.score:.0f}%"
        else:
            col = C["muted"]
            sub = f"{arrow} {rep.phase_label_ru}"
        max_w = card_w - 32
        size = 20
        while draw.textlength(sub, font=font(size, True)) > max_w and size > 12:
            size -= 1
        draw.text((x + 16, y0 + 58), sub, font=font(size, True), fill=col, anchor="ls")
        draw.text((x + 16, y0 + 86), f"моноволн: {rep.monowave_count}", font=font(16), fill=C["muted"], anchor="ls")
        row = y0
    row += 104 + 24

    for line in cand_wrapped:
        draw.text((28, row), line, font=font(20), fill=C["muted"], anchor="ls")
        row += 20 + 9
    if cand_wrapped:
        row += 8

    footer = "Пунктир справа — условный план по подтверждённой разметке, не прогноз времени. Числовые допущения — адаптации VahaWave, не формальные правила Нили."
    for line in _wrap_words(footer, 110):
        draw.text((28, row), line, font=font(19), fill=C["muted"], anchor="ls")
        row += 19 + 9

    out_path = CHARTS_DIR / f"WAVE_{asset}_{tf}_{int(time.time())}.png"
    try:
        old = sorted(CHARTS_DIR.glob("*.png"), key=lambda p: p.stat().st_mtime)
        for q in old[:-40]:
            q.unlink(missing_ok=True)
    except Exception:
        pass
    img.save(out_path, "PNG")
    return out_path
