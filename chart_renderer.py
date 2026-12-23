# -*- coding: utf-8 -*-
"""
Генератор тёмных свечных PNG-графиков для ГИБРИДНОГО бота (Нили + ICT SMT/Свипы/FVG):
- Японские свечи M15 или H1.
- Зоны имбалансов FVG (зелёный = бычий имбаланс, красный = медвежий имбаланс).
- Плашка Top-Down Вектора Нили (🟢/🔴/🟡), поток H1 Neely River, MOAT и SMT (Серебро/Эфир).
- Чёткие русские плашки уровней сделки: ВХОД, СТОП, TP1/БУ, TP2, TP3 (без запятых в ценах).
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
    """
    1-й скрин (1-в-1 как в первом волновом боте):
    Хронологический Wave Chart в шкале Base-2 Log, моноволны High/Low, компактированные волны (:5/:3),
    кружки волновой разметки, линия подтверждения, наклонный канал (25% Event Horizon), зоны MOAT и уровни сделки.
    """
    if focus_tf == "H1":
        chart = analysis.chart_h1 or build_wave_chart(analysis.data.bars_h1, "H1", 3600, sub_bars=analysis.data.bars_m5, target_monowaves=44)
        neo = analysis.neo_h1
        nrt = analysis.nrt_h1
    else:
        chart = analysis.chart_m15 or build_wave_chart(analysis.data.bars_m15, "M15", 900, sub_bars=analysis.data.bars_m1, target_monowaves=44)
        neo = analysis.neo_m15
        nrt = analysis.nrt_m15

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

    bias_color = (46, 213, 115) if analysis.neely_top_down_dir == 1 else (
        (255, 92, 92) if analysis.neely_top_down_dir == -1 else (245, 195, 68)
    )
    draw.text((24, 16), f"{analysis.data.display_name}  •  Wave Chart ({chart.timeframe})", font=f_title, fill=(242, 246, 252))
    draw.text(
        (24, 50),
        f"Цена: {_fmt_p(asset, cur_price)}   |   Источник: {analysis.data.source_label}   |   Моноволн в окне: {len(chart.monowaves)} (шкала Base-2 Log)",
        font=f_sub,
        fill=(172, 186, 212),
    )

    pat_txt = (
        f"{neo.primary_pattern.name_ru} [{neo.primary_pattern.subtype}]"
        if neo.primary_pattern
        else neo.phase_label_ru
    )
    if len(pat_txt) > 52:
        pat_txt = pat_txt[:51] + "…"
    grp_short = nrt.dominant_group_ru.split("(")[0].strip()
    status_line = f"Волны: {pat_txt}  |  Поток: {grp_short} (Speed {nrt.river.river_speed_pct:.0f}%)"
    if len(status_line) > 96:
        status_line = status_line[:95] + "…"
    draw.text((24, 80), status_line, font=f_sub_b, fill=bias_color)

    moat_col = (255, 107, 107) if analysis.moat.oscillator >= 76 else (
        (46, 213, 115) if analysis.moat.oscillator <= 24 else (94, 172, 255)
    )
    draw.rounded_rectangle([W - 335, 16, W - 20, 104], radius=10, fill=(26, 34, 52, 255), outline=moat_col, width=2)
    draw.text((W - 318, 26), f"Индекс M.O.A.T.: {analysis.moat.oscillator:.0f} / 100", font=f_sub_b, fill=moat_col)
    d1_arrow = "▲ D1" if analysis.neo_d1.psych_trend_dir == 1 else "▼ D1"
    m288_arrow = "▲ 288m" if analysis.neo_288m.psych_trend_dir == 1 else "▼ 288m"
    h1_arrow = "▲ H1" if analysis.nrt_h1.motion_line_dir == 1 else "▼ H1"
    m15_arrow = "▲ M15" if analysis.nrt_m15.motion_line_dir == 1 else "▼ M15"
    draw.text((W - 318, 54), f"Top-Down: {d1_arrow} | {m288_arrow} | {h1_arrow} | {m15_arrow}", font=f_small, fill=(214, 224, 242))
    env_short = analysis.nrt_h1.river.environment_ru.split("(")[0].strip()
    draw.text((W - 318, 76), f"Поток H1: {env_short} ({analysis.nrt_h1.river.position_in_river_pct:.0f}% русла)", font=f_small, fill=(162, 176, 202))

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
    all_prices.extend([nrt.river.north_bank, nrt.river.south_bank])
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

    # 3. ЗОНЫ ОРДЕРОВ M.O.A.T.
    for z_lo, z_hi, intensity in getattr(analysis.moat, "dense_zones", []):
        y1, y2 = y_of_p(z_hi), y_of_p(z_lo)
        if y2 < top_y or y1 > bot_y:
            continue
        y1 = max(top_y, min(bot_y, y1))
        y2 = max(top_y, min(bot_y, y2))
        if y2 - y1 >= 3:
            alpha = int(18 + 26 * intensity)
            odraw.rectangle([left_x + 1, y1, right_x - 1, y2], fill=(116, 92, 235, alpha))

    # 4. НАКЛОННЫЙ КАНАЛ (Берега 25% + Event Horizon + Центр)
    rv = nrt.river
    ru0 = max(u_min, rv.u_start)
    ru1 = u_proj_max
    s0, leh0, c0, ueh0, n0 = rv.bounds_at_unit(ru0)
    s1, leh1, c1, ueh1, n1 = rv.bounds_at_unit(ru1)
    rx0, rx1 = x_of(ru0), x_of(ru1)

    odraw.polygon([(rx0, y_of_p(n0)), (rx1, y_of_p(n1)), (rx1, y_of_p(ueh1)), (rx0, y_of_p(ueh0))], fill=(235, 87, 87, 26))
    odraw.polygon([(rx0, y_of_p(leh0)), (rx1, y_of_p(leh1)), (rx1, y_of_p(s1)), (rx0, y_of_p(s0))], fill=(46, 213, 115, 26))
    odraw.polygon([(rx0, y_of_p(ueh0)), (rx1, y_of_p(ueh1)), (rx1, y_of_p(leh1)), (rx0, y_of_p(leh0))], fill=(56, 152, 255, 16))

    odraw.line([(rx0, y_of_p(n0)), (rx1, y_of_p(n1))], fill=(235, 105, 105, 185), width=2)
    odraw.line([(rx0, y_of_p(s0)), (rx1, y_of_p(s1))], fill=(62, 218, 132, 185), width=2)
    odraw.line([(rx0, y_of_p(c0)), (rx1, y_of_p(c1))], fill=(90, 168, 255, 130), width=1)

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

    _dashed_line(odraw, (rx0, y_of_p(ueh0)), (rx1, y_of_p(ueh1)), (255, 177, 66, 155), width=1)
    _dashed_line(odraw, (rx0, y_of_p(leh0)), (rx1, y_of_p(leh1)), (255, 177, 66, 155), width=1)

    clipped_overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    clipped_overlay.paste(overlay.crop((left_x, top_y, right_x, bot_y)), (left_x, top_y))
    img = Image.alpha_composite(img, clipped_overlay)
    draw = ImageDraw.Draw(img)
    draw.rectangle([left_x, top_y, right_x, bot_y], outline=(45, 58, 84, 255), width=1)

    # 5. ЛИНИЯ ПОДТВЕРЖДЕНИЯ ПАТТЕРНА (2-4 / 0-B / B-D)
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

    # 6. МОНОВОЛНЫ И КОМПАКТИРОВАННЫЕ СТРУКТУРНЫЕ СВИНГИ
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

    # 7. УРОВНИ СДЕЛКИ (с поддержкой 2 TP и 3 TP)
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
        if abs(sig.tp3 - sig.tp2) < 1e-8:
            _draw_price_level(sig.tp2, "TP2", (255, 212, 68), anchor_u)
        else:
            _draw_price_level(sig.tp2, "TP2", (64, 218, 128), anchor_u)
            _draw_price_level(sig.tp3, "TP3", (255, 212, 68), anchor_u)
    else:
        _draw_price_level(cur_price, "ЦЕНА", (108, 196, 255), max(u_min, u_max - 4))
        _draw_price_level(nrt.motion_stop_price, "ML-Контроль", (255, 145, 95), max(u_min, u_max - 6))

    f_leg = _load_font(12, bold=False)
    draw.text(
        (left_x, bot_y + 18),
        "Голубая линия: моноволны High/Low  |  Белая: структурные волны (:5 импульс, :3 коррекция)  |  "
        "Красный/Зелёный края: берега канала (25% Event Horizon)  |  Фиолетовые зоны: ордера MOAT",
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


def render_ict_chart(
    analysis: FullICTAnalysis,
    focus_tf: str = "M15",
    override_signal: Optional[ICTTradeSignal] = None,
) -> Path:
    bars = analysis.data.bars_h1[-65:] if focus_tf == "H1" else analysis.data.bars_m15[-65:]
    fvgs = analysis.fvgs_h1 if focus_tf == "H1" else analysis.fvgs_m15
    sig = override_signal or analysis.signal
    asset = analysis.data.asset
    cur_p = analysis.data.last_price

    W, H = 1360, 860
    img = Image.new("RGBA", (W, H), (13, 17, 26, 255))
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    odraw = ImageDraw.Draw(overlay)

    f_title = _load_font(22, bold=True)
    f_sub = _load_font(14, bold=False)
    f_sub_b = _load_font(15, bold=True)
    f_small = _load_font(12, bold=False)
    f_mono = _load_font(13, bold=True, mono=True)

    # 1. ВЕРХНЯЯ ПАНЕЛЬ
    draw.rectangle([0, 0, W, 118], fill=(19, 25, 38, 255))
    draw.line([(0, 118), (W, 118)], fill=(45, 58, 84, 255), width=2)

    bias_col = (46, 213, 115) if analysis.neely_top_down_dir == 1 else (
        (255, 92, 92) if analysis.neely_top_down_dir == -1 else (245, 195, 68)
    )
    draw.text((24, 15), f"{analysis.data.display_name}  •  Гибридный анализ ({focus_tf})", font=f_title, fill=(242, 246, 252))
    draw.text(
        (24, 48),
        f"Цена: {_fmt_p(asset, cur_p)}   |   SMT пара: {analysis.data.smt_display_name} ({analysis.data.smt_last_price})   |   MOAT: {analysis.moat.oscillator:.0f}/100",
        font=f_sub,
        fill=(172, 186, 212),
    )
    rv = analysis.nrt_h1.river
    td_clean = analysis.neely_top_down_label.replace("🟢 ", "").replace("🔴 ", "").replace("🟡 ", "")
    info_line = f"Top-Down Вектор: {td_clean}  |  H1: {rv.environment_ru} ({rv.position_in_river_pct:.0f}% русла)"
    if len(info_line) > 92:
        info_line = info_line[:91] + "…"
    draw.text((24, 78), info_line, font=f_sub_b, fill=bias_col)

    # Правая плашка SMT + FVG
    smt_col = (46, 213, 115) if analysis.smt.direction == 1 else (
        (255, 92, 92) if analysis.smt.direction == -1 else (120, 146, 185)
    )
    draw.rounded_rectangle([W - 365, 16, W - 20, 104], radius=10, fill=(26, 34, 52, 255), outline=smt_col, width=2)
    smt_clean = analysis.smt.summary_ru.replace("🟢 ", "").replace("🔴 ", "")
    if len(smt_clean) > 30:
        smt_clean = smt_clean[:29] + "…"
    draw.text((W - 350, 26), f"SMT: {smt_clean}", font=f_sub_b, fill=smt_col)
    bull_fvg_n = sum(1 for z in fvgs if z.direction == 1)
    bear_fvg_n = sum(1 for z in fvgs if z.direction == -1)
    draw.text((W - 350, 54), f"FVG ({focus_tf}): Бычьих {bull_fvg_n} | Медвежьих {bear_fvg_n}", font=f_small, fill=(214, 224, 242))
    draw.text((W - 350, 76), "Фильтр: Щит SMT + Щит от встречн. FVG", font=f_small, fill=(162, 176, 202))

    # 2. ОБЛАСТЬ ГРАФИКА
    left_x, top_y = 32, 138
    right_x, bot_y = W - 190, H - 64
    plot_w = right_x - left_x
    plot_h = bot_y - top_y

    if not bars:
        out = CHARTS_DIR / f"HYB_{asset}_{focus_tf}_{int(time.time())}.png"
        img.convert("RGB").save(out, "PNG")
        return out

    all_p: List[float] = [cur_p]
    for b in bars:
        all_p.extend([b.low, b.high])
    if sig and sig.asset == asset:
        all_p.extend([sig.entry_price, sig.stop_loss, sig.tp1, sig.tp2, sig.tp3])

    p_min, p_max = min(all_p), max(all_p)
    pad = max((p_max - p_min) * 0.08, cur_p * 0.001)
    p_min -= pad
    p_max += pad

    n_bars = len(bars)
    step_x = plot_w / max(1, n_bars + 4)

    def x_of(idx: int) -> int:
        return int(left_x + (idx + 1) * step_x)

    def y_of(p: float) -> int:
        return int(bot_y - ((p - p_min) / max(1e-9, p_max - p_min)) * plot_h)

    odraw.rectangle([left_x, top_y, right_x, bot_y], fill=(16, 21, 33, 255), outline=(40, 52, 76, 255), width=1)
    for g in range(9):
        gp = p_min + (g / 8.0) * (p_max - p_min)
        gy = y_of(gp)
        odraw.line([(left_x, gy), (right_x, gy)], fill=(30, 39, 58, 190), width=1)
        draw.text((right_x + 10, gy - 8), _fmt_p(asset, gp), font=f_mono, fill=(138, 154, 184))

    # 3. ЗОНЫ ИМБАЛАНСОВ FVG
    ts_list = [b.timestamp for b in bars]
    for z in fvgs:
        y1, y2 = y_of(z.high), y_of(z.low)
        if y2 < top_y or y1 > bot_y:
            continue
        y1 = max(top_y, min(bot_y, y1))
        y2 = max(top_y, min(bot_y, y2))
        sx = left_x + 4
        for idx, bts in enumerate(ts_list):
            if bts >= z.created_ts:
                sx = x_of(idx)
                break
        col = (46, 213, 115, 42) if z.direction == 1 else (255, 92, 92, 42)
        bcol = (46, 213, 115, 175) if z.direction == 1 else (255, 92, 92, 175)
        odraw.rectangle([sx, y1, right_x - 2, y2], fill=col, outline=bcol, width=1)
        odraw.text((sx + 4, max(top_y + 2, y1 + 2)), "FVG", font=f_small, fill=bcol)

    clipped = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    clipped.paste(overlay.crop((left_x, top_y, right_x, bot_y)), (left_x, top_y))
    img = Image.alpha_composite(img, clipped)
    draw = ImageDraw.Draw(img)
    draw.rectangle([left_x, top_y, right_x, bot_y], outline=(45, 58, 84, 255), width=1)

    # 4. ЯПОНСКИЕ СВЕЧИ
    body_w = max(3, int(step_x * 0.58))
    for i, b in enumerate(bars):
        cx = x_of(i)
        col = (46, 213, 115) if b.close >= b.open else (255, 92, 92)
        draw.line([(cx, y_of(b.high)), (cx, y_of(b.low))], fill=col, width=1)
        y_o, y_c = y_of(b.open), y_of(b.close)
        top_b, bot_b = min(y_o, y_c), max(y_o, y_c)
        if bot_b - top_b < 2:
            bot_b = top_b + 2
        draw.rectangle([cx - body_w // 2, top_b, cx + body_w // 2, bot_b], fill=col)

    # 5. УРОВНИ СДЕЛКИ
    used_ys: List[int] = []

    def _draw_level(price: float, title: str, col: Tuple[int, int, int]):
        ly = y_of(price)
        if not (top_y <= ly <= bot_y):
            return
        sx = x_of(max(0, n_bars - 10))
        draw.line([(sx, ly), (right_x, ly)], fill=col, width=2)
        by = ly
        for py in used_ys:
            if abs(by - py) < 23:
                by = py + 23 if by >= py else py - 23
        by = max(top_y + 12, min(bot_y - 12, by))
        used_ys.append(by)
        draw.rounded_rectangle([right_x + 4, by - 11, W - 8, by + 11], radius=5, fill=col)
        draw.text((right_x + 9, by - 8), f"{title} {_fmt_p(asset, price)}", font=f_mono, fill=(12, 16, 24))

    if sig and sig.asset == asset:
        _draw_level(sig.entry_price, "ВХОД", (88, 178, 255))
        _draw_level(sig.stop_loss, "СТОП", (255, 92, 92))
        _draw_level(sig.tp1, "TP1/БУ", (130, 232, 158))
        if abs(sig.tp3 - sig.tp2) < 1e-8:
            _draw_level(sig.tp2, "TP2", (255, 212, 68))
        else:
            _draw_level(sig.tp2, "TP2", (64, 218, 128))
            _draw_level(sig.tp3, "TP3", (255, 212, 68))
    else:
        _draw_level(cur_p, "ЦЕНА", (108, 196, 255))

    draw.text(
        (left_x, bot_y + 18),
        "Свечной график + зоны имбалансов FVG (Зелёный = бычий FVG, Красный = медвежий FVG)  |  Волновой анализ + SMT / FVG",
        font=f_small,
        fill=(146, 162, 192),
    )

    out_path = CHARTS_DIR / f"HYB_{asset}_{focus_tf}_{int(time.time())}.png"
    try:
        old = sorted(CHARTS_DIR.glob("*.png"), key=lambda p: p.stat().st_mtime)
        for p in old[:-40]:
            p.unlink(missing_ok=True)
    except Exception:
        pass
    img.convert("RGB").save(out_path, "PNG")
    return out_path
