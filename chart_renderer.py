# -*- coding: utf-8 -*-
"""
Генератор тёмного волнового PNG-графика (Нили / NEoWave):
- Японские свечи/моноволны в шкале Base-2 Log, компактированные волны (:5/:3).
- Кружки волновой разметки, линия подтверждения паттерна, уровни сделки.
- Никаких ICT-фильтров (SMT/FVG/MOAT/River) — только волны Нили.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont

from config import CHARTS_DIR
from ict_engine import FullICTAnalysis, ICTTradeSignal
from wave_chart import build_wave_chart, from_log2, to_log2


def _load_font(size: int, bold: bool = False, mono: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    win_fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    if mono:
        candidates = [
            "consolab.ttf" if bold else "consola.ttf",
            "DejaVuSansMono-Bold.ttf" if bold else "DejaVuSansMono.ttf",
            "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf",
        ]
    else:
        candidates = [
            "segoeuib.ttf" if bold else "segoeui.ttf",
            "arialbd.ttf" if bold else "arial.ttf",
            "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf",
        ]
    for name in candidates:
        for base in (win_fonts, Path("/usr/share/fonts/truetype/dejavu")):
            fp = base / name
            if fp.exists():
                try:
                    return ImageFont.truetype(str(fp), size=size)
                except Exception:
                    pass
    return ImageFont.load_default()


def _fmt_p(asset: str, p: float) -> str:
    return f"{p:.2f}" if asset in ("XAUUSD", "ETHUSDT") else f"{p:.1f}"


def render_wave_chart(
    analysis: FullICTAnalysis,
    focus_tf: str = "M15",
    override_signal: Optional[ICTTradeSignal] = None,
) -> Path:
    """Волновой график Нили: моноволны, разметка паттерна, линия подтверждения и уровни сделки."""
    if focus_tf == "H1":
        chart = analysis.chart_h1 or build_wave_chart(analysis.data.bars_h1, "H1", 3600, sub_bars=analysis.data.bars_m5, target_monowaves=44)
        neo = analysis.neo_h1
    else:
        chart = analysis.chart_m15 or build_wave_chart(analysis.data.bars_m15, "M15", 900, sub_bars=analysis.data.bars_m1, target_monowaves=44)
        neo = analysis.neo_m15

    sig = override_signal or analysis.signal
    asset = analysis.data.asset
    cur_price = analysis.data.last_price

    W, H = 1360, 860
    img = Image.new("RGBA", (W, H), (13, 17, 26, 255))
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    odraw = ImageDraw.Draw(overlay)

    f_title = _load_font(23, bold=True)
    f_sub = _load_font(15, bold=False)
    f_sub_b = _load_font(15, bold=True)
    f_small = _load_font(13, bold=False)
    f_mono = _load_font(13, bold=True, mono=True)
    f_badge = _load_font(14, bold=True)

    # 1. ВЕРХНЯЯ ИНФОРМАЦИОННАЯ ПАНЕЛЬ
    draw.rectangle([0, 0, W, 118], fill=(19, 25, 38, 255))
    draw.line([(0, 118), (W, 118)], fill=(45, 58, 84, 255), width=2)

    bias_dir = neo.primary_pattern.expected_next_dir if neo.primary_pattern else neo.psych_trend_dir
    bias_color = (46, 213, 115) if bias_dir == 1 else (
        (255, 92, 92) if bias_dir == -1 else (245, 195, 68)
    )
    draw.text((24, 16), f"{analysis.data.display_name}  •  Wave Chart ({chart.timeframe})", font=f_title, fill=(242, 246, 252))
    draw.text(
        (24, 50),
        f"Цена: {_fmt_p(asset, cur_price)}   |   Источник: {analysis.data.source_label}   |   Моноволн в окне: {len(chart.monowaves)} (шкала Base-2 Log)",
        font=f_sub,
        fill=(172, 186, 212),
    )

    pat = neo.primary_pattern
    pat_txt = (f"{pat.name_ru} [{pat.subtype}]" if pat else neo.phase_label_ru)
    if len(pat_txt) > 96:
        pat_txt = pat_txt[:95] + "…"
    draw.text((24, 80), f"Волны: {pat_txt}", font=f_sub_b, fill=bias_color)

    params = (getattr(analysis, "wave_params_by_tf", None) or {}).get(chart.timeframe) or {}
    conf = (params.get("neely") or {}).get("confirmation") or {}
    conf_col = (46, 213, 115) if conf.get("status") == "pass" else (
        (245, 195, 68) if conf.get("status") == "watch" else (120, 146, 185)
    )
    draw.rounded_rectangle([W - 365, 16, W - 20, 104], radius=10, fill=(26, 34, 52, 255), outline=conf_col, width=2)
    conf_txt = f"Подтверждение: {conf.get('status', 'na')} (стадия {int(conf.get('stage') or 0)})"
    draw.text((W - 350, 26), conf_txt, font=f_sub_b, fill=conf_col)
    d1_arrow = "▲ D1" if analysis.neo_d1.psych_trend_dir == 1 else "▼ D1"
    m288_arrow = "▲ 288m" if analysis.neo_288m.psych_trend_dir == 1 else "▼ 288m"
    h1_arrow = "▲ H1" if analysis.neo_h1.psych_trend_dir == 1 else "▼ H1"
    m15_arrow = "▲ M15" if analysis.neo_m15.psych_trend_dir == 1 else "▼ M15"
    draw.text((W - 350, 54), f"Тренд Нили: {d1_arrow} | {m288_arrow} | {h1_arrow} | {m15_arrow}", font=f_small, fill=(214, 224, 242))
    phase_txt = str(neo.phase_label_ru)
    if len(phase_txt) > 38:
        phase_txt = phase_txt[:37] + "…"
    draw.text((W - 350, 76), f"Фаза: {phase_txt}", font=f_small, fill=(162, 176, 202))

    # 2. ОБЛАСТЬ ПОСТРОЕНИЯ WAVE CHART (Base-2 Log Y)
    left_x, top_y = 32, 138
    right_x, bot_y = W - 190, H - 64
    plot_w = right_x - left_x
    plot_h = bot_y - top_y

    monos = chart.monowaves
    if not monos:
        out_path = CHARTS_DIR / f"WAVE_{asset}_{focus_tf}_{int(time.time())}.png"
        img.convert("RGB").save(out_path, "PNG")
        return out_path

    u_min = monos[0].start_unit
    u_max = monos[-1].end_unit
    u_span = max(4, u_max - u_min)
    u_proj_max = u_max + max(3, int(u_span * 0.14))

    all_prices: List[float] = [cur_price]
    for m in monos:
        all_prices.extend([m.start_price, m.end_price])
    if pat is not None:
        for value in (getattr(pat, "invalidation_price", None), getattr(pat, "projected_target", None)):
            if value is not None and value > 0:
                all_prices.append(float(value))
    if sig and sig.asset == asset:
        all_prices.extend([sig.entry_price, sig.stop_loss, sig.tp1, sig.tp2, sig.tp3])

    p_min = min(all_prices)
    p_max = max(all_prices)
    log_min = to_log2(p_min)
    log_max = to_log2(p_max)
    pad = max((log_max - log_min) * 0.08, 0.0012)
    log_min -= pad
    log_max += pad

    def x_of(u: float) -> int:
        return int(left_x + ((u - u_min) / max(1.0, float(u_proj_max - u_min))) * plot_w)

    def y_of_log(lg: float) -> int:
        return int(bot_y - ((lg - log_min) / max(1e-8, log_max - log_min)) * plot_h)

    def y_of_p(p: float) -> int:
        return y_of_log(to_log2(p))

    odraw.rectangle([left_x, top_y, right_x, bot_y], fill=(16, 21, 33, 255), outline=(40, 52, 76, 255), width=1)
    for g in range(9):
        lg = log_min + (g / 8.0) * (log_max - log_min)
        gy = y_of_log(lg)
        gp = from_log2(lg)
        odraw.line([(left_x, gy), (right_x, gy)], fill=(30, 39, 58, 190), width=1)
        draw.text((right_x + 10, gy - 8), _fmt_p(asset, gp), font=f_mono, fill=(138, 154, 184))

    def _dashed_line(target_draw: ImageDraw.ImageDraw, p_a: Tuple[int, int], p_b: Tuple[int, int], color: Tuple[int, int, int, int], width: int = 1, dash: int = 9):
        x1, y1 = p_a
        x2, y2 = p_b
        dist = max(1.0, ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5)
        steps = int(dist // dash)
        for s in range(0, max(1, steps), 2):
            t_a = s / max(1, steps)
            t_b = min(1.0, (s + 1) / max(1, steps))
            xa, ya = int(x1 + (x2 - x1) * t_a), int(y1 + (y2 - y1) * t_a)
            xb, yb = int(x1 + (x2 - x1) * t_b), int(y1 + (y2 - y1) * t_b)
            target_draw.line([(xa, ya), (xb, yb)], fill=color, width=width)

    clipped_overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    clipped_overlay.paste(overlay.crop((left_x, top_y, right_x, bot_y)), (left_x, top_y))
    img = Image.alpha_composite(img, clipped_overlay)
    draw = ImageDraw.Draw(img)
    draw.rectangle([left_x, top_y, right_x, bot_y], outline=(45, 58, 84, 255), width=1)

    # 3. ЛИНИЯ ПОДТВЕРЖДЕНИЯ ПАТТЕРНА (2-4 / 0-B / B-D)
    if neo.primary_pattern and neo.primary_pattern.confirmation_line:
        cl = neo.primary_pattern.confirmation_line
        cu1 = max(u_min, cl.u1)
        cu2 = min(u_proj_max, u_max + 4)
        cp1 = cl.price_at(cu1)
        cp2 = cl.price_at(cu2)
        overlay2 = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        odraw2 = ImageDraw.Draw(overlay2)
        _dashed_line(odraw2, (x_of(cu1), y_of_p(cp1)), (x_of(cu2), y_of_p(cp2)), (255, 215, 0, 230), width=2, dash=10)
        clipped2 = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        clipped2.paste(overlay2.crop((left_x, top_y, right_x, bot_y)), (left_x, top_y))
        img = Image.alpha_composite(img, clipped2)
        draw = ImageDraw.Draw(img)
        lbl_y = max(top_y + 6, min(bot_y - 20, y_of_p(cp2) - 18))
        draw.text((x_of(cu2) - 72, lbl_y), f"Линия {cl.name}", font=f_small, fill=(255, 215, 0))

    # 4. МОНОВОЛНЫ И КОМПАКТИРОВАННЫЕ СТРУКТУРНЫЕ СВИНГИ
    mono_xy: List[Tuple[int, int]] = [(x_of(monos[0].start_unit), y_of_p(monos[0].start_price))]
    for m in monos:
        mono_xy.append((x_of(m.end_unit), y_of_p(m.end_price)))
    if len(mono_xy) >= 2:
        draw.line(mono_xy, fill=(108, 196, 255), width=2)
        for px, py in mono_xy:
            draw.ellipse([px - 2, py - 2, px + 2, py + 2], fill=(168, 224, 255))

    vis_swings = [s for s in chart.swings if s.end_unit >= u_min]
    if vis_swings:
        sw_xy: List[Tuple[int, int]] = []
        first_u = max(u_min, vis_swings[0].start_unit)
        if vis_swings[0].start_unit >= u_min:
            sw_xy.append((x_of(first_u), y_of_p(vis_swings[0].start_price)))
        for s in vis_swings:
            sw_xy.append((x_of(s.end_unit), y_of_p(s.end_price)))
        if len(sw_xy) >= 2:
            draw.line(sw_xy, fill=(248, 250, 255), width=3)

        for s in vis_swings[-7:]:
            if s.position_tag:
                sx, sy = x_of(s.end_unit), y_of_p(s.end_price)
                offset_y = -18 if s.direction == 1 else 6
                tag_col = (120, 240, 170) if s.position_tag == ":5" else (255, 200, 110)
                draw.text((sx - 8, sy + offset_y), s.position_tag, font=f_small, fill=tag_col)

    if neo.primary_pattern:
        for lu, lp, ltxt in neo.primary_pattern.labels:
            if lu < u_min:
                continue
            lx, ly = x_of(lu), y_of_p(lp)
            by = ly - 24 if lp >= cur_price else ly + 24
            by = max(top_y + 16, min(bot_y - 16, by))
            draw.ellipse([lx - 13, by - 13, lx + 13, by + 13], fill=(255, 196, 45), outline=(20, 24, 34), width=2)
            draw.text((lx - 5, by - 9), ltxt, font=f_badge, fill=(15, 18, 26))

    # 5. УРОВНИ СДЕЛКИ
    used_badge_ys: List[int] = []

    def _draw_price_level(price: float, title: str, color: Tuple[int, int, int], start_u: int):
        ly = y_of_p(price)
        if not (top_y <= ly <= bot_y):
            return
        sx = x_of(max(u_min, start_u))
        draw.line([(sx, ly), (right_x, ly)], fill=color, width=2)
        by = ly
        for prev_y in used_badge_ys:
            if abs(by - prev_y) < 23:
                by = prev_y + 23 if by >= prev_y else prev_y - 23
        by = max(top_y + 12, min(bot_y - 12, by))
        used_badge_ys.append(by)
        draw.rounded_rectangle([right_x + 4, by - 11, W - 8, by + 11], radius=5, fill=color)
        draw.text((right_x + 9, by - 8), f"{title} {_fmt_p(asset, price)}", font=f_mono, fill=(12, 16, 24))

    if sig and sig.asset == asset:
        anchor_u = max(u_min, u_max - 8)
        _draw_price_level(sig.entry_price, "ВХОД", (88, 178, 255), anchor_u)
        _draw_price_level(sig.stop_loss, "СТОП", (255, 92, 92), anchor_u)
        _draw_price_level(sig.tp1, "TP1/БУ", (130, 232, 158), anchor_u)
        _draw_price_level(sig.tp2, "TP2", (64, 218, 128), anchor_u)
        _draw_price_level(sig.tp3, "TP3", (255, 212, 68), anchor_u)
    else:
        _draw_price_level(cur_price, "ЦЕНА", (108, 196, 255), max(u_min, u_max - 4))
        if pat is not None:
            inval = getattr(pat, "invalidation_price", None)
            if inval is not None and inval > 0:
                _draw_price_level(float(inval), "ОТМЕНА", (255, 145, 95), max(u_min, u_max - 6))

    f_leg = _load_font(12, bold=False)
    draw.text(
        (left_x, bot_y + 18),
        "Голубая линия: моноволны High/Low  |  Белая: структурные волны (:5 импульс, :3 коррекция)  |  "
        "Жёлтая: линия подтверждения  |  Оранжевая: отмена паттерна",
        font=f_leg,
        fill=(146, 162, 192),
    )

    out_path = CHARTS_DIR / f"WAVE_{asset}_{focus_tf}_{int(time.time())}.png"
    try:
        old = sorted(CHARTS_DIR.glob("*.png"), key=lambda p: p.stat().st_mtime)
        for p in old[:-40]:
            p.unlink(missing_ok=True)
    except Exception:
        pass
    img.convert("RGB").save(out_path, "PNG")
    return out_path


def render_candle_chart(
    analysis: FullICTAnalysis,
    focus_tf: str = "M15",
    override_signal: Optional[ICTTradeSignal] = None,
) -> Path:
    """Свечной график с разметкой Нили, линией отмены/цели и уровнями сделки."""
    import datetime

    if focus_tf == "H1":
        bars = list(analysis.data.bars_h1 or [])
        chart = analysis.chart_h1 or build_wave_chart(analysis.data.bars_h1, "H1", 3600, sub_bars=analysis.data.bars_m5, target_monowaves=44)
        neo = analysis.neo_h1
    else:
        bars = list(analysis.data.bars_m15 or [])
        chart = analysis.chart_m15 or build_wave_chart(analysis.data.bars_m15, "M15", 900, sub_bars=analysis.data.bars_m1, target_monowaves=44)
        neo = analysis.neo_m15

    bars = [b for b in bars if b.close > 0 and b.high > 0 and b.low > 0][-90:]
    sig = override_signal or analysis.signal
    asset = analysis.data.asset
    cur_price = analysis.data.last_price
    tf = chart.timeframe if chart.timeframe in ("H1", "M15") else focus_tf

    W, H = 1360, 860
    img = Image.new("RGBA", (W, H), (13, 17, 26, 255))
    draw = ImageDraw.Draw(img)
    f_title = _load_font(23, bold=True)
    f_sub = _load_font(15, bold=False)
    f_sub_b = _load_font(15, bold=True)
    f_small = _load_font(13, bold=False)
    f_mono = _load_font(13, bold=True, mono=True)
    f_badge = _load_font(13, bold=True)

    draw.rectangle([0, 0, W, 118], fill=(19, 25, 38, 255))
    draw.line([(0, 118), (W, 118)], fill=(45, 58, 84, 255), width=2)
    draw.text((24, 16), f"{analysis.data.display_name}  •  Свечи ({tf})", font=f_title, fill=(242, 246, 252))
    draw.text(
        (24, 50),
        f"Цена: {_fmt_p(asset, cur_price)}   |   Источник: {analysis.data.source_label}   |   Свечей: {len(bars)}   |   Шкала Log2",
        font=f_sub,
        fill=(172, 186, 212),
    )

    pat = neo.primary_pattern
    bias_dir = pat.expected_next_dir if pat else neo.psych_trend_dir
    bias_color = (46, 213, 115) if bias_dir == 1 else ((255, 92, 92) if bias_dir == -1 else (245, 195, 68))
    pat_txt = (f"{pat.name_ru} [{pat.subtype}]" if pat else neo.phase_label_ru)
    draw.text((24, 80), f"Волны: {str(pat_txt)[:96]}", font=f_sub_b, fill=bias_color)

    params = (getattr(analysis, "wave_params_by_tf", None) or {}).get(tf) or {}
    conf = (params.get("neely") or {}).get("confirmation") or {}
    conf_col = (46, 213, 115) if conf.get("status") == "pass" else ((245, 195, 68) if conf.get("status") == "watch" else (120, 146, 185))
    draw.rounded_rectangle([W - 365, 16, W - 20, 104], radius=10, fill=(26, 34, 52, 255), outline=conf_col, width=2)
    draw.text((W - 350, 26), f"Подтверждение: {conf.get('status', 'na')} (стадия {int(conf.get('stage') or 0)})", font=f_sub_b, fill=conf_col)
    arrows = " | ".join(
        ("▲ " if getattr(neo_x, "psych_trend_dir", 0) == 1 else "▼ ") + name
        for name, neo_x in (("D1", analysis.neo_d1), ("288m", analysis.neo_288m), ("H1", analysis.neo_h1), ("M15", analysis.neo_m15))
    )
    draw.text((W - 350, 54), f"Тренд Нили: {arrows}", font=f_small, fill=(214, 224, 242))
    draw.text((W - 350, 76), f"Фаза: {str(neo.phase_label_ru)[:38]}", font=f_small, fill=(162, 176, 202))

    if not bars:
        draw.text((80, 380), "Нет свечных данных для графика", font=f_title, fill=(200, 210, 230))
        out_path = CHARTS_DIR / f"CANDLE_{asset}_{tf}_{int(time.time())}.png"
        img.convert("RGB").save(out_path, "PNG")
        return out_path

    left_x, top_y = 32, 138
    right_x, bot_y = W - 190, H - 64
    plot_w, plot_h = right_x - left_x, bot_y - top_y

    all_prices = [b.high for b in bars] + [b.low for b in bars] + [cur_price]
    if pat is not None:
        for value in (getattr(pat, "invalidation_price", None), getattr(pat, "projected_target", None)):
            if value is not None and value > 0:
                all_prices.append(float(value))
    if sig and sig.asset == asset:
        all_prices.extend([sig.entry_price, sig.stop_loss, sig.tp1, sig.tp2, sig.tp3])
    p_min, p_max = min(all_prices), max(all_prices)
    log_min, log_max = to_log2(p_min), to_log2(p_max)
    pad = max((log_max - log_min) * 0.08, 0.0012)
    log_min -= pad
    log_max += pad

    def y_of_log(lg: float) -> int:
        return int(bot_y - ((lg - log_min) / max(1e-8, log_max - log_min)) * plot_h)

    def y_of_p(pp: float) -> int:
        return y_of_log(to_log2(pp))

    draw.rectangle([left_x, top_y, right_x, bot_y], fill=(16, 21, 33), outline=(40, 52, 76), width=1)
    for g in range(9):
        lg = log_min + (g / 8.0) * (log_max - log_min)
        gy = y_of_log(lg)
        draw.line([(left_x, gy), (right_x, gy)], fill=(30, 39, 58), width=1)
        draw.text((right_x + 10, gy - 8), _fmt_p(asset, from_log2(lg)), font=f_mono, fill=(138, 154, 184))

    n = len(bars)
    step = plot_w / max(1, n)
    def x_of_idx(idx: float) -> int:
        return int(left_x + (idx + 0.5) * step)

    first_ts, last_ts = bars[0].timestamp, bars[-1].timestamp
    ts_span = max(1.0, float(last_ts - first_ts))
    def x_of_ts(ts: float) -> Optional[int]:
        if ts < first_ts or ts > last_ts:
            return None
        return int(left_x + ((ts - first_ts) / ts_span) * plot_w)

    # Сетка времени
    tick_idx = sorted(set(round(i * (n - 1) / 5) for i in range(6)))
    for i in tick_idx:
        xx = x_of_idx(i)
        draw.line([(xx, top_y), (xx, bot_y)], fill=(30, 39, 58), width=1)
        dt = datetime.datetime.fromtimestamp(bars[i].timestamp, tz=datetime.timezone.utc)
        draw.text((xx, bot_y + 10), dt.strftime("%d.%m %H:%M"), font=f_small, fill=(138, 154, 184), anchor="mt")

    # Свечи
    bw = max(3, int(step * 0.62))
    for i, b in enumerate(bars):
        xx = x_of_idx(i)
        up = b.close >= b.open
        col = (46, 213, 115) if up else (255, 92, 92)
        draw.line([(xx, y_of_p(b.high)), (xx, y_of_p(b.low))], fill=col, width=2)
        y_open, y_close = y_of_p(b.open), y_of_p(b.close)
        top_b, bot_b = min(y_open, y_close), max(y_open, y_close)
        if bot_b - top_b < 2:
            bot_b = top_b + 2
        draw.rectangle([xx - bw // 2, top_b, xx + bw // 2, bot_b], fill=col)

    # Моноволны поверх свечей
    if chart.monowaves:
        pts: List[Tuple[int, int]] = []
        for m in chart.monowaves:
            x1 = x_of_ts(m.start_ts)
            x2 = x_of_ts(m.end_ts)
            if x1 is not None and x2 is not None:
                pts.extend([(x1, y_of_p(m.start_price)), (x2, y_of_p(m.end_price))])
        if len(pts) >= 2:
            draw.line(pts, fill=(108, 196, 255), width=2)

    # Метки паттерна
    if pat is not None:
        pmap = {pt.time_unit: pt.timestamp for pt in chart.points}
        for unit, price, label in pat.labels:
            ts = pmap.get(unit)
            if ts is None:
                continue
            lx = x_of_ts(ts)
            if lx is None or not (top_y <= y_of_p(price) <= bot_y):
                continue
            ly = y_of_p(price)
            by = max(top_y + 14, min(bot_y - 14, ly - 22 if price >= cur_price else ly + 22))
            draw.ellipse([lx - 12, by - 12, lx + 12, by + 12], fill=(255, 196, 45), outline=(20, 24, 34), width=2)
            draw.text((lx - 5, by - 8), str(label), font=f_badge, fill=(15, 18, 26))

    # Горизонтальные уровни
    used_ys: List[int] = []
    def _level(price: float, title: str, color: Tuple[int, int, int]):
        ly = y_of_p(price)
        if not (top_y <= ly <= bot_y):
            return
        draw.line([(left_x, ly), (right_x, ly)], fill=color, width=2)
        by = ly
        for prev in used_ys:
            if abs(by - prev) < 23:
                by = prev + 23 if by >= prev else prev - 23
        by = max(top_y + 12, min(bot_y - 12, by))
        used_ys.append(by)
        draw.rounded_rectangle([right_x + 4, by - 11, W - 8, by + 11], radius=5, fill=color)
        draw.text((right_x + 9, by - 8), f"{title} {_fmt_p(asset, price)}", font=f_mono, fill=(12, 16, 24))

    if sig and sig.asset == asset:
        _level(sig.entry_price, "ВХОД", (88, 178, 255))
        _level(sig.stop_loss, "СТОП", (255, 92, 92))
        _level(sig.tp1, "TP1/БУ", (130, 232, 158))
        _level(sig.tp2, "TP2", (64, 218, 128))
        _level(sig.tp3, "TP3", (255, 212, 68))
    else:
        _level(cur_price, "ЦЕНА", (108, 196, 255))
        if pat is not None:
            inval = getattr(pat, "invalidation_price", None)
            if inval is not None and inval > 0:
                _level(float(inval), "ОТМЕНА", (255, 145, 95))
            target = getattr(pat, "projected_target", None)
            if target is not None and target > 0:
                _level(float(target), "ЦЕЛЬ", (130, 232, 158))

    draw.text(
        (left_x, bot_y + 22),
        "Зелёные/красные: свечи  |  Голубая линия: моноволны Нили  |  Жёлтые метки: разметка паттерна  |  Оранжевая: отмена",
        font=_load_font(12, bold=False),
        fill=(146, 162, 192),
    )

    out_path = CHARTS_DIR / f"CANDLE_{asset}_{tf}_{int(time.time())}.png"
    try:
        old = sorted(CHARTS_DIR.glob("*.png"), key=lambda q: q.stat().st_mtime)
        for q in old[:-40]:
            q.unlink(missing_ok=True)
    except Exception:
        pass
    img.convert("RGB").save(out_path, "PNG")
    return out_path
