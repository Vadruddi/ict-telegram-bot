# -*- coding: utf-8 -*-
"""
Волновое ядро бота: только система Гленна Нили (NEoWave) и пост-конструктивные
подтверждения MEW гл. 6/10 на закрытых свечах.

Сигнал создаётся только по подтверждённому паттерну Нили (стадия 1+):
- Паттерны: импульс, терминал, плоскость/зигзаг, треугольник, диаметрик, симметрик,
  сложные коррекции (через терминальную стандартную коррекцию).
- Подтверждение: двухстадийные правила гл. 6/10 (закрытые свечи после финального пивота).
- Старшие ТФ D1/288m/H1/M15 считаются для контекста; вход — по первому подтверждению
  в порядке M15 -> H1 -> 288m -> D1 (стадия 2 важнее стадии 1).
Все числовые допущения зарегистрированы в wave_params.WAVE_RULES.
"""

from __future__ import annotations

import datetime
import math
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from config import load_settings
from data_feed import Bar, ICTAssetData
from neowave_engine import NEoWaveReport, analyze_neowave
from wave_chart import WaveChart, build_wave_chart
from wave_params import WAVE_RULES, wave_parameters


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
    neely_badge: str = "🟡 стадия 1"
    wave_confirmations: List[str] = field(default_factory=list)
    futures_stop_loss: Optional[float] = None
    futures_tp1: Optional[float] = None
    futures_tp2: Optional[float] = None
    futures_tp3: Optional[float] = None
    futures_basis: Optional[float] = None
    futures_source_label: str = ""
    tp_mode: int = 3
    stop_basis_ru: str = ""
    setup_key: str = ""


@dataclass
class FullICTAnalysis:
    data: ICTAssetData
    neo_d1: NEoWaveReport
    neo_288m: NEoWaveReport
    neo_h1: NEoWaveReport
    neo_m15: NEoWaveReport
    signal: Optional[ICTTradeSignal]
    watch_hint_ru: str
    closed_m15_ts: int = 0
    chart_d1: Optional[WaveChart] = None
    chart_288m: Optional[WaveChart] = None
    chart_h1: Optional[WaveChart] = None
    chart_m15: Optional[WaveChart] = None
    wave_params: Optional[Dict[str, Any]] = None
    wave_params_by_tf: Dict[str, Any] = field(default_factory=dict)
    neo_h4: Optional[NEoWaveReport] = None
    neo_m5: Optional[NEoWaveReport] = None
    chart_h4: Optional[WaveChart] = None
    chart_m5: Optional[WaveChart] = None


def _closed_bars(bars: List[Bar], period_sec: int, now_ts: float) -> List[Bar]:
    """Отбрасывает последнюю ещё формирующуюся (незакрытую) свечу, если она не закрылась."""
    if not bars:
        return []
    if len(bars) > 2 and (bars[-1].timestamp + period_sec) > (now_ts - 2.0):
        return bars[:-1]
    return bars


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


def is_gold_forex_weekend(now_utc: Optional[datetime.datetime] = None) -> bool:
    """Форекс-рынок золота (XAUUSD) закрыт с пятницы 22:00 UTC до воскресенья 23:00 UTC."""
    dt = now_utc or datetime.datetime.now(datetime.timezone.utc)
    wd, hr = dt.weekday(), dt.hour
    return (wd == 4 and hr >= 22) or wd == 5 or (wd == 6 and hr < 23)


def price_decimals(asset: str, p: float) -> int:
    """Знаков после запятой для цены: BTC/ETH/XAU — как раньше, другие монеты — по величине цены."""
    if asset in ("XAUUSD", "ETHUSDT"):
        return 2
    if asset == "BTCUSDT":
        return 1
    v = abs(float(p or 0.0))
    if v >= 100:
        return 2
    if v >= 1:
        return 3
    if v >= 0.01:
        return 5
    return 8


def _round_p(asset: str, p: float) -> float:
    return round(p, price_decimals(asset, p))


def _fmt_p(asset: str, p: float) -> str:
    return f"{p:.{price_decimals(asset, p)}f}"


# Круговая комиссия BingX (0.05% вход + 0.05% выход) уже заложена в объём.
# Минимальный риск — 6 комиссий (0.60% цены): комиссия не больше ~0.17R,
# иначе даже верный вход на узком стопе почти ничего не приносит после издержек.
_BINGX_ROUND_TRIP_FEE = 0.0010
_MIN_RISK_TO_FEE = 6.0
# Вход только по живой цене и не дальше 0.30 ATR(M15) от закрытия сигнальной свечи M15:
# иначе цена уже ушла и сигнал исполняется «мёртвым» (стоп ближе рынка/уже пробит).
_ENTRY_MAX_DRIFT_ATR = 0.30
# Стадия 1 (watch) — ранний вход: риск вдвое меньше, чем у подтверждённой стадии 2 (pass).
_STAGE1_RISK_MULT = 0.5
# Буфер стопа за экстремумом паттерна для H1+: не меньше 0.30 ATR своего ТФ,
# но не больше половины расстояния от входа до инвалидации (защита от фитилей).
_STOP_BUFFER_ATR_TF = 0.30
_STOP_BUFFER_MAX_INVAL_FRAC = 0.50


def _fee_safe_risk(entry: float, stop_loss: float) -> bool:
    risk_d = abs(entry - stop_loss)
    return risk_d > 0 and risk_d >= _MIN_RISK_TO_FEE * _BINGX_ROUND_TRIP_FEE * entry - 1e-12


def _entry_price_ok(live_p: float, cur_p: float, atr_m15: float) -> bool:
    """Живая цена не ушла от закрытия последней закрытой M15-свечи дальше допуска."""
    if atr_m15 <= 0:
        return True
    return abs(float(live_p) - float(cur_p)) <= atr_m15 * _ENTRY_MAX_DRIFT_ATR


def _neely_stop_loss(
    asset: str,
    entry: float,
    inval: float,
    direction: int,
    tf: str,
    atr_m15: float,
    atr_tf: Optional[float] = None,
    tick: float = 0.0,
) -> Tuple[float, float]:
    """Стоп за экстремумом паттерна + буфер; для H1+ буфер масштабируется по ATR своего ТФ."""
    buffer = max(0.15 * atr_m15, 2.0 * tick)
    if tf != "M15" and atr_tf and atr_tf > 0:
        extra = min(_STOP_BUFFER_ATR_TF * atr_tf, _STOP_BUFFER_MAX_INVAL_FRAC * abs(entry - inval))
        buffer = max(buffer, extra)
    stop_loss = _round_p(asset, inval - direction * buffer)
    return stop_loss, buffer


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
    # Круговая комиссия BingX (0.05% вход + 0.05% стоп = 0.10%), чтобы минус по стопу был ровно risk_usd.
    eff_dist = dist + entry * _BINGX_ROUND_TRIP_FEE
    action_ru = "КУПИТЬ" if direction == 1 else "ПРОДАТЬ"
    if asset == "ETHUSDT":
        eth_qty = risk_usd / eff_dist
        notional = eth_qty * entry
        return risk_usd, f"{action_ru} {eth_qty:.3f} ETH (~${notional:.0f} на BingX, с учётом ком.)"
    ticker = asset[:-4] if asset.endswith("USDT") else asset
    qty = risk_usd / eff_dist
    notional = qty * entry
    return risk_usd, f"{action_ru} {qty:.4f} {ticker} (~${notional:.0f} на BingX, с учётом ком.)"


# M5 оставлен только для разметки и графиков: сигналы по нему отключены (шум и минус по нетто).
_SIGNAL_TF_ORDER = ("M15", "H1", "H4", "288m", "D1")

# Нарушение канала 0–2 сдвигает вывод о конце волны 2 (MEW 5-9/5-10), но не отменяет
# уже сформированный паттерн; это информационная проверка, а не гейт для сигнала.
_CHANNELING_SHIFT_RULES = {"NEELY_CHANNELING", "ELLIOTT_CHANNELING"}

_ADAPTATION_NOTES_RU = {
    "ADAPTATION_CONFIRMATION_BAR_CLOSE": "стадии подтверждения оцениваются по закрытию свечей после финального пивота",
    "ADAPTATION_COMPLEX_TERMINAL_TAIL": "терминальная стандартная коррекция сложного паттерна представлена последними тремя чередующимися ногами; внутренняя структура стандартной коррекции не проверена",
    "ADAPTATION_STAGE2_LEVEL_BY_EXTENSION": "уровень стадии 2 выбран по типу растяжения импульса",
    "ADAPTATION_STAGE_DEADLINE_STRICT": "стадия 2 треугольника: строгий дедлайн <50% длительности треугольника",
    "ADAPTATION_POST_G_PROXY": "пост-подтверждение диаметрика/симметрика оценено по свингам (прокси)",
    "ADAPTATION_ZIGZAG_VARIATION_CONFIRMATION": "подтверждение вариации зигзага (усечённый/удлинённый)",
    "ADAPTATION_TERMINAL_HOLD_CLOSE": "удержание экстремума терминала оценено по закрытиям свечей",
}


def _hard_pattern_failures(params: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Жёсткие (rule) нарушения правил паттерна по wave_params; каналирование только сдвигает вывод."""
    out: List[Dict[str, Any]] = []
    for grp in ("elliott", "neely"):
        for check in ((params or {}).get(grp) or {}).get("checks") or []:
            if (
                check.get("status") == "fail"
                and check.get("hard")
                and check.get("id") not in _CHANNELING_SHIFT_RULES
            ):
                out.append(check)
    return out


def _select_confirmed_setup(
    neo_by_tf: Dict[str, Optional[NEoWaveReport]],
    wp_by_tf: Dict[str, Any],
    accept: Optional[Callable[[str, Any, str, int, int], bool]] = None,
) -> Optional[Tuple[str, Any, Dict[str, Any], str, int, int]]:
    """Первый подтверждённый паттерн: стадия pass выше watch, затем порядок M15 -> H1 -> H4 -> 288m -> D1 (M5 — только разметка).

    Паттерн с жёстким нарушением правил Нили/Эллиотта (wave_params) сигнал не даёт.
    accept(tf, pattern, status, stage, direction) отсеивает непригодные для входа сетапы.
    """
    ranked: List[Tuple[Tuple[int, int], str, Any, Dict[str, Any], str, int, int]] = []
    for idx, tf in enumerate(_SIGNAL_TF_ORDER):
        neo = neo_by_tf.get(tf)
        pat = getattr(neo, "primary_pattern", None) if neo is not None else None
        params = wp_by_tf.get(tf) or {}
        conf = ((params.get("neely") or {}).get("confirmation")) or {}
        status = conf.get("status")
        stage = int(conf.get("stage") or 0)
        if pat is None or status not in ("pass", "watch") or stage < 1:
            continue
        if _hard_pattern_failures(params):
            continue
        direction = int(conf.get("direction") or 0) or int(getattr(pat, "expected_next_dir", 0) or 0)
        if direction not in (1, -1):
            continue
        if accept is not None and not accept(tf, pat, status, stage, direction):
            continue
        ranked.append(((0 if status == "pass" else 1, idx), tf, pat, conf, status, stage, direction))
    if not ranked:
        return None
    ranked.sort(key=lambda item: item[0])
    _, tf, pat, conf, status, stage, direction = ranked[0]
    return tf, pat, conf, status, stage, direction


def _build_neely_signal(
    data: ICTAssetData,
    cfg: Dict[str, Any],
    tf: str,
    pattern: Any,
    conf: Dict[str, Any],
    status: str,
    stage: int,
    direction: int,
    entry: float,
    atr: float,
    tick: float,
    atr_tf: Optional[float] = None,
) -> Optional[ICTTradeSignal]:
    """Уровни сигнала от экстремума паттерна Нили; цели 1R/2R/3R. None — если вход уже за отменой."""
    asset = data.asset
    entry = _round_p(asset, entry)
    try:
        inval = float(pattern.invalidation_price)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(inval) or inval <= 0:
        return None
    if (direction == 1 and inval >= entry) or (direction == -1 and inval <= entry):
        return None
    stop_loss, buffer = _neely_stop_loss(asset, entry, inval, direction, tf, atr, atr_tf, tick)
    buffer_txt = f"{buffer:.{price_decimals(asset, inval)}f}"
    risk_d = abs(entry - stop_loss)
    if risk_d <= 0 or not _fee_safe_risk(entry, stop_loss):
        return None
    tp1 = _round_p(asset, entry + direction * risk_d)
    tp2 = _round_p(asset, entry + direction * 2.0 * risk_d)
    tp3 = _round_p(asset, entry + direction * 3.0 * risk_d)
    if direction == 1 and not (stop_loss < entry < tp1 < tp2 < tp3):
        return None
    if direction == -1 and not (stop_loss > entry > tp1 > tp2 > tp3):
        return None

    used_risk = float(cfg.get("risk_percent", 1.0))
    fixed_usd = max(1.0, float(cfg.get("crypto_risk_usd", 30.0)))
    stage1 = status != "pass"
    if stage1:
        fixed_usd = max(1.0, round(fixed_usd * _STAGE1_RISK_MULT, 2))
        used_risk = used_risk * _STAGE1_RISK_MULT
    dep = float(
        cfg.get("gold_deposit_usd", 1000.0) if asset == "XAUUSD"
        else (cfg.get("eth_deposit_usd", 1000.0) if asset == "ETHUSDT" else cfg.get("btc_deposit_usd", 1000.0))
    )
    risk_usd, pos_lbl = _format_position_size(asset, entry, stop_loss, dep, used_risk, direction=direction, fixed_risk_usd=fixed_usd)

    fut_sl: Optional[float] = None
    fut_tp1: Optional[float] = None
    fut_tp2: Optional[float] = None
    fut_tp3: Optional[float] = None
    fut_basis: Optional[float] = None
    fut_src = ""
    if data.futures_price is not None and data.futures_price > 0:
        raw_basis = data.futures_price - data.last_price
        fut_basis = _round_p(asset, raw_basis)
        fut_sl = _round_p(asset, stop_loss + raw_basis)
        fut_tp1 = _round_p(asset, tp1 + raw_basis)
        fut_tp2 = _round_p(asset, tp2 + raw_basis)
        fut_tp3 = _round_p(asset, tp3 + raw_basis)
        fut_src = data.futures_source_label or "фьючерс"

    score = float(getattr(pattern, "score", 0.0) or 0.0)
    badge = "🟢 подтверждён" if status == "pass" else "🟡 стадия 1"
    rule_id = str(conf.get("ruleId") or "")
    detail = str(conf.get("detail") or "")
    name_ru = str(getattr(pattern, "name_ru", "") or getattr(pattern, "code", "паттерн"))
    subtype = str(getattr(pattern, "subtype", "") or "")
    dir_txt = "вверх" if direction == 1 else "вниз"
    reasons = [
        f"Подтверждение Нили ({tf}, стадия {stage}, {rule_id}): {detail}",
        f"Паттерн {tf}: «{name_ru}»" + (f" [{subtype}]" if subtype else "") + f"; ожидаемое движение {dir_txt}.",
        f"Стоп за экстремумом паттерна ({_fmt_p(asset, inval)}) с буфером {buffer_txt}.",
        "Цели: 1R / 2R / 3R от входа.",
    ]
    confirmations = [
        f"Правило: {rule_id} — {detail}",
        f"Паттерн {tf}: {name_ru} (оценка {score:.0f}/100)",
        f"Стадия подтверждения: {stage} ({'завершено' if status == 'pass' else 'в процессе, ждём вторую стадию'})",
    ]
    for aid in conf.get("adaptationIds") or []:
        note = _ADAPTATION_NOTES_RU.get(aid) or (WAVE_RULES.get(aid) or {}).get("title") or aid
        confirmations.append(f"Адаптация {aid} (не формальное правило Нили): {note}.")
    if stage1:
        confirmations.append("Стадия 1 (watch): риск снижен вдвое (0.5×) до подтверждения стадии 2.")
    sig_id = f"NEELY_{asset}_{'L' if direction == 1 else 'S'}_{int(time.time())}"
    labels_key = ",".join(str(x) for x in (getattr(pattern, "labels", None) or []))
    raw_setup = "|".join([
        asset, tf, str(direction), str(getattr(pattern, "code", "")), name_ru, subtype,
        labels_key, f"{inval:.10g}", rule_id, status, str(stage), str(conf.get("stage2Price", "")),
    ])
    import hashlib
    setup_key = hashlib.sha1(raw_setup.encode("utf-8")).hexdigest()[:20]
    return ICTTradeSignal(
        signal_id=sig_id,
        asset=asset,
        display_name=data.display_name,
        direction=direction,
        direction_str="LONG (ПОКУПКА)" if direction == 1 else "SHORT (ПРОДАЖА)",
        entry_timeframe=f"{tf} (закрытая свеча, подтверждение Нили)",
        created_ts=time.time(),
        entry_price=entry,
        stop_loss=stop_loss,
        tp1=tp1,
        tp2=tp2,
        tp3=tp3,
        rr_ratio=round(abs(tp3 - entry) / max(risk_d, 1e-9), 2),
        confidence_score=min(98.0, max(0.0, round(score, 0))),
        risk_percent_used=used_risk,
        risk_usd=risk_usd,
        position_size_label=pos_lbl,
        model_name_ru=f"Нили: {name_ru} ({tf})",
        reasons_ru=reasons,
        neely_badge=badge,
        wave_confirmations=confirmations,
        futures_stop_loss=fut_sl,
        futures_tp1=fut_tp1,
        futures_tp2=fut_tp2,
        futures_tp3=fut_tp3,
        futures_basis=fut_basis,
        futures_source_label=fut_src,
        tp_mode=3,
        stop_basis_ru=f"за экстремумом паттерна ({tf}) + буфер {buffer_txt}",
        setup_key=setup_key,
    )


def _tf_wave_line(tf: str, neo: Optional[NEoWaveReport], params: Optional[Dict[str, Any]]) -> str:
    if neo is None:
        return f"{tf}: нет данных"
    pat = neo.primary_pattern
    if pat is None:
        return f"{tf}: {neo.phase_label_ru}"
    conf = ((params or {}).get("neely") or {}).get("confirmation") or {}
    status = conf.get("status", "na")
    stage = int(conf.get("stage") or 0)
    st = {"pass": f"подтверждён (стадия {stage})", "watch": f"ожидание (стадия {stage})"}.get(status, "без подтверждения")
    return f"{tf}: {pat.name_ru} — {st}"


def analyze_ict_full(data: ICTAssetData, btc_top_down_dir: Optional[int] = None) -> FullICTAnalysis:
    _ = btc_top_down_dir  # параметр оставлен для совместимости вызовов; межрыночные гейты удалены
    cfg = load_settings()
    asset = data.asset
    if asset in ("XAUUSD", "BTCUSDT", "ETHUSDT"):
        tick = 0.05 if asset == "XAUUSD" else (0.1 if asset == "ETHUSDT" else 1.0)
    else:
        tick = 10.0 ** -price_decimals(asset, data.last_price)
    now_ts = float(data.fetched_at or time.time())

    bars_d1 = _closed_bars(data.bars_d1, 86400, now_ts) or data.bars_d1
    bars_288m = _closed_bars(data.bars_288m, 17280, now_ts) or data.bars_288m
    bars_h4 = _closed_bars(data.bars_h4, 14400, now_ts) or data.bars_h4
    bars_h1 = _closed_bars(data.bars_h1, 3600, now_ts) or data.bars_h1
    bars_m15 = _closed_bars(data.bars_m15, 900, now_ts) or data.bars_m15
    bars_m5 = _closed_bars(data.bars_m5, 300, now_ts) or data.bars_m5

    closed_m15_ts = bars_m15[-1].timestamp if bars_m15 else 0
    cur_p = bars_m15[-1].close if bars_m15 else data.last_price

    chart_d1 = build_wave_chart(bars_d1, "D1", 86400, sub_bars=bars_h1, target_monowaves=34)
    chart_288m = build_wave_chart(bars_288m, "288m", 17280, sub_bars=bars_m15, target_monowaves=38)
    chart_h4 = build_wave_chart(bars_h4, "H4", 14400, sub_bars=bars_h1, target_monowaves=44)
    chart_h1 = build_wave_chart(bars_h1, "H1", 3600, sub_bars=data.bars_m5, target_monowaves=44)
    chart_m15 = build_wave_chart(bars_m15, "M15", 900, sub_bars=data.bars_m1, target_monowaves=44)
    chart_m5 = build_wave_chart(bars_m5, "M5", 300, sub_bars=data.bars_m1, target_monowaves=44)

    neo_d1 = analyze_neowave(chart_d1, tick_size=tick, bars=bars_d1)
    neo_288m = analyze_neowave(chart_288m, tick_size=tick, bars=bars_288m)
    neo_h4 = analyze_neowave(chart_h4, tick_size=tick, bars=bars_h4)
    neo_h1 = analyze_neowave(chart_h1, tick_size=tick, bars=bars_h1)
    neo_m15 = analyze_neowave(chart_m15, tick_size=tick, bars=bars_m15)
    neo_m5 = analyze_neowave(chart_m5, tick_size=tick, bars=bars_m5)

    wave_params_by_tf = {
        "D1": wave_parameters(neo_d1.primary_pattern, chart_d1, bars_d1),
        "288m": wave_parameters(neo_288m.primary_pattern, chart_288m, bars_288m),
        "H4": wave_parameters(neo_h4.primary_pattern, chart_h4, bars_h4),
        "H1": wave_parameters(neo_h1.primary_pattern, chart_h1, bars_h1),
        "M15": wave_parameters(neo_m15.primary_pattern, chart_m15, bars_m15),
        "M5": wave_parameters(neo_m5.primary_pattern, chart_m5, bars_m5),
    }
    focus_wave_params = next(
        (wave_params_by_tf.get(tf) for tf in ("M15", "H1", "H4", "288m", "M5", "D1") if wave_params_by_tf.get(tf)),
        None,
    )

    neo_by_tf = {"D1": neo_d1, "288m": neo_288m, "H4": neo_h4, "H1": neo_h1, "M15": neo_m15, "M5": neo_m5}
    atr_by_tf = {
        "D1": _compute_atr(bars_d1, 14),
        "288m": _compute_atr(bars_288m, 14),
        "H4": _compute_atr(bars_h4, 14),
        "H1": _compute_atr(bars_h1, 14),
        "M15": _compute_atr(bars_m15, 14),
        "M5": _compute_atr(bars_m5, 14),
    }
    setup = None
    atr = 0.0
    entry = 0.0
    trade_signal: Optional[ICTTradeSignal] = None
    block_reason_ru = ""
    if bars_m15:
        atr = _compute_atr(bars_m15, 14) or (cur_p * 0.002)
        live_p = _round_p(asset, data.last_price)
        entry = live_p
        if not _entry_price_ok(live_p, cur_p, atr):
            block_reason_ru = "цена уже ушла от закрытия свечи — вход пропущен"
        else:
            def _risk_ok(_tf, pattern, _status, _stage, direction):
                try:
                    inval = float(pattern.invalidation_price)
                except (TypeError, ValueError):
                    return False
                if not math.isfinite(inval) or inval <= 0:
                    return False
                stop, _buf = _neely_stop_loss(
                    asset, entry, inval, direction, _tf, atr, atr_by_tf.get(_tf), tick
                )
                if (direction == 1 and stop >= entry) or (direction == -1 and stop <= entry):
                    return False
                return _fee_safe_risk(entry, stop)

            setup = _select_confirmed_setup(neo_by_tf, wave_params_by_tf, accept=_risk_ok)

    if setup is not None and bars_m15:
        tf, pattern, conf, status, stage, direction = setup
        trade_signal = _build_neely_signal(
            data, cfg, tf, pattern, conf, status, stage, direction, entry, atr, tick,
            atr_tf=atr_by_tf.get(tf),
        )
        if trade_signal is None:
            block_reason_ru = "цена уже за экстремумом отмены паттерна — сигнал не открывается"

    if trade_signal is not None:
        watch_hint = (
            f"Подтверждён сигнал Нили по {trade_signal.entry_timeframe}: "
            f"{trade_signal.model_name_ru}, стоп {trade_signal.stop_basis_ru}."
        )
    else:
        tf_lines = "; ".join(
            _tf_wave_line(tf, neo_by_tf.get(tf), wave_params_by_tf.get(tf))
            for tf in ("M5", "M15", "H1", "H4", "288m", "D1")
        )
        blk = f" ({block_reason_ru})" if block_reason_ru else ""
        watch_hint = f"Волны Нили: {tf_lines}{blk}. Ждём подтверждение паттерна по закрытым свечам (гл. 6/10)."

    return FullICTAnalysis(
        data=data,
        neo_d1=neo_d1,
        neo_288m=neo_288m,
        neo_h1=neo_h1,
        neo_m15=neo_m15,
        signal=trade_signal,
        watch_hint_ru=watch_hint,
        closed_m15_ts=closed_m15_ts,
        chart_d1=chart_d1,
        chart_288m=chart_288m,
        chart_h1=chart_h1,
        chart_m15=chart_m15,
        wave_params=focus_wave_params,
        wave_params_by_tf=wave_params_by_tf,
        neo_h4=neo_h4,
        neo_m5=neo_m5,
        chart_h4=chart_h4,
        chart_m5=chart_m5,
    )
