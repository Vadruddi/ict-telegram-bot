# -*- coding: utf-8 -*-
"""
Генератор тёмных свечных PNG-графиков ICT для Telegram (1360x860):
- Японские свечи M15 или H1.
- Зоны PD Arrays: FVG (зелёный/красный), IFVG, Order Block, Breaker Block, Unicorn Overlap (золотой).
- Сессионные линии: Midnight Open (00:00 NY), Asian High/Low, PDH/PDL, HTF Equilibrium (50%).
- Плашка SMT Divergence (Золото/Серебро или BTC/ETH) и активная Killzone / Silver Bullet.
- Чёткие русские плашки уровней сделки: ВХОД, СТОП, TP1/БУ, TP2, TP3 (с защитой от наложения и Linux-шрифтами DejaVu).
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont

from config import CHARTS_DIR
from ict_engine import FullICTAnalysis, ICTTradeSignal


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
    return f"{p:,.2f}" if asset == "XAUUSD" else f"{p:,.1f}"


def render_ict_chart(
    analysis: FullICTAnalysis,
    focus_tf: str = "M15",
    override_signal: Optional[ICTTradeSignal] = None,
) -> Path:
    bars = analysis.data.bars_h1[-65:] if focus_tf == "H1" else analysis.data.bars_m15[-65:]
    zones = analysis.pd_arrays_h1 if focus_tf == "H1" else analysis.pd_arrays_m15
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

    bias_col = (46, 213, 115) if analysis.htf_range.bias_dir == 1 else (
        (255, 92, 92) if analysis.htf_range.bias_dir == -1 else (245, 195, 68)
    )
    draw.text((24, 15), f"{analysis.data.display_name}  •  ICT Smart Money ({focus_tf})", font=f_title, fill=(242, 246, 252))
    draw.text(
        (24, 48),
        f"Цена: {_fmt_p(asset, cur_p)}   |   Корреляция SMT: {analysis.data.smt_display_name} ({analysis.data.smt_last_price})   |   {analysis.session.ny_time_str}",
        font=f_sub,
        fill=(172, 186, 212),
    )
    kz_line = f"{analysis.session.killzone_ru}  |  HTF: {analysis.htf_range.zone_ru}"
    if len(kz_line) > 96:
        kz_line = kz_line[:95] + "…"
    draw.text((24, 78), kz_line, font=f_sub_b, fill=bias_col)

    # Правая плашка SMT Divergence
    smt_col = (46, 213, 115) if analysis.smt.direction == 1 else (
        (255, 92, 92) if analysis.smt.direction == -1 else (120, 146, 185)
    )
    draw.rounded_rectangle([W - 365, 16, W - 20, 104], radius=10, fill=(26, 34, 52, 255), outline=smt_col, width=2)
    smt_title = analysis.smt.summary_ru
    if len(smt_title) > 28:
        smt_title = smt_title[:27] + "…"
    draw.text((W - 350, 26), f"SMT: {smt_title}", font=f_sub_b, fill=smt_col)
    sb_txt = analysis.session.silver_bullet_name if analysis.session.in_silver_bullet else ("ICT Macro АКТИВНО" if analysis.session.in_macro else "Обычное окно сессии")
    draw.text((W - 350, 54), f"Время: {sb_txt}", font=f_small, fill=(214, 224, 242))
    draw.text((W - 350, 76), f"DOL (Цель): {_fmt_p(asset, analysis.htf_range.dol_target)}", font=f_small, fill=(162, 176, 202))

    # 2. ОБЛАСТЬ ГРАФИКА
    left_x, top_y = 32, 138
    right_x, bot_y = W - 190, H - 64
    plot_w = right_x - left_x
    plot_h = bot_y - top_y

    if not bars:
        out = CHARTS_DIR / f"ICT_{asset}_{focus_tf}_{int(time.time())}.png"
        img.convert("RGB").save(out, "PNG")
        return out

    all_p: List[float] = [cur_p]
    for b in bars:
        all_p.extend([b.low, b.high])
    if sig and sig.asset == asset:
        all_p.extend([sig.entry_price, sig.stop_loss, sig.tp1, sig.tp2, sig.tp3])
    if analysis.session.midnight_open:
        all_p.append(analysis.session.midnight_open)

    p_min = min(all_p)
    p_max = max(all_p)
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

    # 3. ЗОНЫ PD ARRAYS (FVG / IFVG / OB / BREAKER / UNICORN)
    ts_list = [b.timestamp for b in bars]
    for z in zones:
        y1, y2 = y_of(z.high), y_of(z.low)
        if y2 < top_y or y1 > bot_y:
            continue
        y1 = max(top_y, min(bot_y, y1))
        y2 = max(top_y, min(bot_y, y2))
        # Находим стартовый индекс свечи
        sx = left_x + 4
        for idx, bts in enumerate(ts_list):
            if bts >= z.created_ts:
                sx = x_of(idx)
                break
        if z.kind == "UNICORN":
            col = (255, 212, 68, 52)
            bcol = (255, 212, 68, 200)
        elif z.direction == 1:
            col = (46, 213, 115, 36) if z.kind == "FVG" else (56, 182, 255, 34)
            bcol = (46, 213, 115, 160) if z.kind == "FVG" else (56, 182, 255, 160)
        else:
            col = (255, 92, 92, 36) if z.kind == "FVG" else (210, 110, 255, 34)
            bcol = (255, 92, 92, 160) if z.kind == "FVG" else (210, 110, 255, 160)
        odraw.rectangle([sx, y1, right_x - 2, y2], fill=col, outline=bcol, width=1)
        odraw.text((sx + 4, max(top_y + 2, y1 + 2)), f"{z.kind}", font=f_small, fill=bcol)

    # Сессионные линии (Midnight Open, Asian High/Low)
    def _hline_note(p: Optional[float], label: str, col: Tuple[int, int, int, int]):
        if p is None:
            return
        ly = y_of(p)
        if top_y <= ly <= bot_y:
            odraw.line([(left_x, ly), (right_x, ly)], fill=col, width=1)
            odraw.text((left_x + 8, max(top_y + 2, ly - 15)), f"{label}: {_fmt_p(asset, p)}", font=f_small, fill=col)

    _hline_note(analysis.session.midnight_open, "Midnight Open (00:00 NY)", (178, 132, 255, 210))
    _hline_note(analysis.session.asian_high, "Asian High", (255, 177, 66, 165))
    _hline_note(analysis.session.asian_low, "Asian Low", (255, 177, 66, 165))

    clipped = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    clipped.paste(overlay.crop((left_x, top_y, right_x, bot_y)), (left_x, top_y))
    img = Image.alpha_composite(img, clipped)
    draw = ImageDraw.Draw(img)
    draw.rectangle([left_x, top_y, right_x, bot_y], outline=(45, 58, 84, 255), width=1)

    # 4. ЯПОНСКИЕ СВЕЧИ
    body_w = max(3, int(step_x * 0.58))
    for i, b in enumerate(bars):
        cx = x_of(i)
        is_up = b.close >= b.open
        col = (46, 213, 115) if is_up else (255, 92, 92)
        draw.line([(cx, y_of(b.high)), (cx, y_of(b.low))], fill=col, width=1)
        y_o, y_c = y_of(b.open), y_of(b.close)
        top_b, bot_b = min(y_o, y_c), max(y_o, y_c)
        if bot_b - top_b < 2:
            bot_b = top_b + 2
        draw.rectangle([cx - body_w // 2, top_b, cx + body_w // 2, bot_b], fill=col)

    # 5. УРОВНИ СДЕЛКИ (ВХОД, СТОП, TP1/БУ, TP2, TP3)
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
        _draw_level(sig.tp2, "TP2", (64, 218, 128))
        _draw_level(sig.tp3, "TP3", (255, 212, 68))
    else:
        _draw_level(cur_p, "ЦЕНА", (108, 196, 255))

    # 6. НИЖНЯЯ ЛЕГЕНДА
    draw.text(
        (left_x, bot_y + 18),
        "Зоны: Зелёный/Красный = FVG  |  Голубой/Фиолетовый = OB/Breaker  |  Золотой = Unicorn (BB+FVG)  |  Фиолетовая линия = Midnight Open (00:00 NY)",
        font=f_small,
        fill=(146, 162, 192),
    )

    out_path = CHARTS_DIR / f"ICT_{asset}_{focus_tf}_{int(time.time())}.png"
    try:
        old = sorted(CHARTS_DIR.glob("*.png"), key=lambda p: p.stat().st_mtime)
        for p in old[:-40]:
            p.unlink(missing_ok=True)
    except Exception:
        pass
    img.convert("RGB").save(out_path, "PNG")
    return out_path
