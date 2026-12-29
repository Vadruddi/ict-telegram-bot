# -*- coding: utf-8 -*-
"""
Аналитическое ядро NEoWave Гленна Нили:
- Определение психологического тренда через векторную скорость (Extended Wave of the MAIN Trend).
- Проверка Правила Подобия и Баланса (Rule of Similarity & Balance: 1/3 - 3x по цене, времени и сложности).
- Диагностика классических и пост-1990 паттернов NEoWave по жёстким правилам времени и цены:
  * Trending Impulsion (1st / 3rd / 5th Extension, 5th Failure)
  * Terminal Impulsion (3rd-Extension Terminal, 5th-Extension Terminal, 5th-Failure Terminal)
  * Zigzag & Flat (Regular, Irregular/Strong, Running, Elongated)
  * Triangles — все 6 вариаций NEoWave (Contracting, Neutral, Expanding × Standard / Reverse Alternation)
  * NEoWave Diametric (7 волн A-B-C-D-E-F-G: Bow-Tie / Diamond, временная симметрия 5 из 7 ног, без Фибо)
  * NEoWave Symmetrical (9 волн A-B-C-D-E-F-G-H-I: сходство цены однонаправленных ног в наклонном канале)
- Пост-конструктивное подтверждение Type 1 (быстрый пробой линии 2-4 / 0-B / B-D) и Type 2 (пробой крупнейшего контртрендового «эталона»).
- Определение фазы предсказуемости и применение Правила Обратной Логики (Rule of Reverse Logic).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from wave_chart import Monowave, WaveChart, from_log2, to_log2


@dataclass
class TrendlineSpec:
    name: str               # "2-4", "0-B", "B-D", "A-C"
    u1: int
    p1: float
    log1: float
    u2: int
    p2: float
    log2_val: float

    def price_at(self, u: int) -> float:
        if self.u2 == self.u1:
            return self.p2
        slope = (self.log2_val - self.log1) / (self.u2 - self.u1)
        proj_log = self.log1 + slope * (u - self.u1)
        return from_log2(proj_log)


@dataclass
class PatternMatch:
    name_ru: str
    code: str                       # "IMPULSE", "TERMINAL", "ZIGZAG", "FLAT", "TRIANGLE", "DIAMETRIC", "SYMMETRICAL"
    subtype: str                    # Подтип (напр. "Neutral Triangle (Reverse Alternation)")
    direction: int                  # Направление самой фигуры (+1 / -1)
    expected_next_dir: int          # Ожидаемое направление после/в финале фигуры (+1 / -1)
    score: float                    # Степень соответствия жёстким правилам NEoWave (0..100)
    labels: List[Tuple[int, float, str]]  # [(time_unit, price, label_text), ...] для отрисовка на Wave-графике
    invalidation_price: float       # Структурная точка отмены
    projected_target: Optional[float]
    confirmation_line: Optional[TrendlineSpec] = None
    is_final_leg: bool = False      # Находится ли рынок в последней (самой предсказуемой) ноге паттерна
    notes_ru: List[str] = field(default_factory=list)


@dataclass
class NEoWaveReport:
    timeframe: str
    monowave_count: int
    psych_trend_dir: int            # +1 (Бычий психологический тренд) или -1 (Медвежий)
    psych_trend_reason: str
    extended_wave_idx: int
    predictability_phase: str       # "SPECIFIC" (~25%), "GENERAL" (~50%), "MIDDLE_REVERSE_LOGIC" (~25%)
    phase_label_ru: str
    competing_valid_counts: int
    primary_pattern: Optional[PatternMatch]
    all_candidates: List[PatternMatch]
    type1_confirmed_dir: int        # +1 / -1 / 0 (подтверждённый быстрый пробой линии 2-4 / 0-B / B-D)
    type2_confirmed_dir: int        # +1 / -1 / 0 (пробой крупнейшего контртрендового эталона по цене и скорости)
    type1_note: str
    type2_note: str
    fifth_ext_reversal_level: Optional[float] = None


def check_similarity_and_balance(w1: Monowave, w2: Monowave) -> bool:
    """
    Правило Подобия и Баланса (MEW гл. 4; OptiNod «Similarity and Balance and degree»):
    смежные волны — кандидаты одной степени, если хотя бы по цене ИЛИ по времени
    меньшая составляет >= 1/3 большей (1/3 включительно).
    Сложность (число моноволн >= 1/3) проверяется отдельно в wave_params (QOW 32).
    """
    p_ratio = min(w1.abs_log2, w2.abs_log2) / max(w1.abs_log2, w2.abs_log2, 1e-9)
    t_ratio = min(w1.time_units, w2.time_units) / max(w1.time_units, w2.time_units, 1)
    return p_ratio >= (1.0 / 3.0) - 1e-9 or t_ratio >= (1.0 / 3.0) - 1e-9


# =====================================================================
# ПОСТ-КОНСТРУКТИВНОЕ ПОДТВЕРЖДЕНИЕ ПО ЗАКРЫТЫМ СВЕЧАМ (MEW ГЛ. 6, 10)
# =====================================================================

_CONFIRM_KIND = {
    "IMPULSE": 5,
    "TERMINAL": 5,
    "ZIGZAG": 3,
    "FLAT": 3,
    "TRIANGLE": 5,
    "COMBINATION": 3,
    "DIAMETRIC": 7,
    "SYMMETRICAL": 9,
}
_CONFIRM_RULES = {
    "IMPULSE": "NEELY_CH6_IMPULSE_CONFIRMATION",
    "ZIGZAG": "NEELY_CH6_CORRECTION_CONFIRMATION",
    "FLAT": "NEELY_CH6_CORRECTION_CONFIRMATION",
    "TRIANGLE": "NEELY_CH6_TRIANGLE_CONFIRMATION",
    "TERMINAL": "NEELY_CH10_TERMINAL_CONFIRMATION",
    "COMBINATION": "NEELY_CH6_COMPLEX_TERMINAL_CONFIRMATION",
    "DIAMETRIC": "NEELY_CH6_COMPLEX_TERMINAL_CONFIRMATION",
    "SYMMETRICAL": "NEELY_CH6_COMPLEX_TERMINAL_CONFIRMATION",
}


def pattern_kind(candidate: Any) -> Optional[str]:
    """Семейство паттерна по коду кандидата (совместимо с PatternMatch и тестовыми заглушками)."""
    raw = str(getattr(candidate, "code", "") or getattr(candidate, "pattern", "") or "").upper()
    if "DIAMETRIC" in raw:
        return "DIAMETRIC"
    if "SYMMETRICAL" in raw:
        return "SYMMETRICAL"
    if "COMBINATION" in raw or raw.startswith("WX"):
        return "COMBINATION"
    if "TRIANGLE" in raw:
        return "TRIANGLE"
    if raw.startswith("IMPULSE"):
        return "IMPULSE"
    if "TERMINAL" in raw or "DIAGONAL" in raw:
        return "TERMINAL"
    if "ZIGZAG" in raw or raw.startswith("ABC"):
        return "ZIGZAG"
    if "FLAT" in raw:
        return "FLAT"
    return None


def _triangle_kind(candidate: Any) -> Optional[str]:
    text = " ".join(
        str(getattr(candidate, attr, "") or "") for attr in ("name_ru", "subtype", "code", "pattern")
    ).lower()
    if "expanding" in text or "расшир" in text:
        return "expanding"
    if "neutral" in text or "нейтрал" in text:
        return "neutral"
    if "contracting" in text or "сжима" in text:
        return "contracting"
    return None


def _line_value(ts1: float, p1: float, ts2: float, p2: float, at: float) -> float:
    if ts2 == ts1:
        return p2
    return p1 + (p2 - p1) * (at - ts1) / (ts2 - ts1)


def _post_bars(bars: Optional[Sequence[Any]], end_ts: float, period_sec: int) -> List[Tuple[int, float]]:
    """Закрытые свечи после финального пивота: (время закрытия, close)."""
    out: List[Tuple[int, float]] = []
    if not bars or period_sec <= 0:
        return out
    for bar in bars:
        ts = getattr(bar, "timestamp", None)
        close = getattr(bar, "close", None)
        if ts is None or close is None or not math.isfinite(float(close)):
            continue
        at = int(ts) + int(period_sec)
        if at <= end_ts:
            continue
        out.append((at, float(close)))
    out.sort(key=lambda item: item[0])
    return out


def _two_stage(
    post: List[Tuple[int, float]],
    end_ts: float,
    deadline1: float,
    deadline2: float,
    first: Callable[[float, int], bool],
    second: Callable[[float, int], bool],
    strict2: bool = False,
) -> Tuple[int, str, Optional[int], Optional[int]]:
    """Последовательные стадии 1 -> 2 в пределах дедлайнов от конца паттерна."""
    stage = 0
    s1_at: Optional[int] = None
    s2_at: Optional[int] = None
    if not post:
        return 0, "na", None, None
    for at, close in post:
        elapsed = at - end_ts
        second_ok_time = elapsed < deadline2 if strict2 else elapsed <= deadline2
        if stage == 0 and elapsed <= deadline1 and first(close, at):
            stage = 1
            s1_at = at
        if stage == 1 and second_ok_time and second(close, at):
            return 2, "pass", s1_at, at
        if stage == 0 and elapsed > deadline1:
            return 0, "fail", None, None
        if stage == 1 and (elapsed >= deadline2 if strict2 else elapsed > deadline2):
            return 1, "fail", s1_at, None
    return stage, "watch", s1_at, None


def evaluate_confirmation(
    candidate: Any,
    legs: Sequence[Monowave],
    bars: Optional[Sequence[Any]],
    period_sec: int,
) -> Dict[str, Any]:
    """
    Пост-конструктивное подтверждение (Type 1 по MEW гл. 6 и 10) на закрытых свечах
    после финального пивота паттерна. Возвращает status (pass/watch/fail/na),
    stage (0/1/2), direction (expected_next_dir при подтверждении стадии 1+), ruleId,
    detail и adaptationIds.
    """
    kind = pattern_kind(candidate)
    base_rule = _CONFIRM_RULES.get(kind or "", "NEELY_CH6_CORRECTION_CONFIRMATION")
    result: Dict[str, Any] = {
        "status": "na",
        "stage": 0,
        "direction": 0,
        "ruleId": base_rule,
        "detail": "",
        "adaptationIds": ["ADAPTATION_CONFIRMATION_BAR_CLOSE"],
    }
    needed = _CONFIRM_KIND.get(kind or "")
    if kind == "COMBINATION":
        # W-X-Y (3 ноги) или W-X-Y-X-Z (5 ног): терминальная коррекция — последние 3 ноги.
        needed = 5 if len(getattr(candidate, "labels", None) or []) >= 5 else 3
    if not needed or len(legs) < needed or not period_sec:
        result["detail"] = "недостаточно данных для проверки подтверждения"
        return result

    pat = list(legs[-needed:])
    end_ts = pat[-1].end_ts
    post = _post_bars(bars, end_ts, int(period_sec))
    if kind == "TRIANGLE":
        tri_kind = _triangle_kind(candidate)
        if tri_kind == "expanding":
            result["ruleId"] = "NEELY_CH6_EXPANDING_NON_CONFIRMATION"
        elif tri_kind == "neutral":
            result["detail"] = "для нейтрального треугольника правило подтверждения MEW не определено"
            return result
        elif tri_kind != "contracting":
            result["detail"] = "категория треугольника не определена"
            return result

    complex_kind = kind in ("COMBINATION", "DIAMETRIC", "SYMMETRICAL")
    correction = pat
    if complex_kind:
        # Терминальная стандартная коррекция сложного паттерна — последние три чередующиеся ноги.
        correction = pat[-3:]
        if not (correction[0].direction == correction[2].direction and correction[0].direction != correction[1].direction):
            result["detail"] = "терминальная стандартная коррекция не выделяется: последние три ноги не чередуются"
            return result
        result["adaptationIds"].append("ADAPTATION_COMPLEX_TERMINAL_TAIL")

    if not post:
        result["detail"] = "нет закрытых свечей после паттерна"
        return result

    reversal = -pat[-1].direction
    result["direction"] = reversal
    detail = ""
    status = "na"
    stage = 0

    if kind == "IMPULSE":
        line = lambda at: _line_value(pat[1].end_ts, pat[1].end_price, pat[3].end_ts, pat[3].end_price, at)
        w1, w4, w5 = pat[0], pat[3], pat[4]
        sub_l = str(getattr(candidate, "subtype", "") or "").lower()
        # Стадия 2 по уровню ретейсмента зависит от типа растяжения (MEW гл. 5 + post-confirmation).
        if "failure" in sub_l:
            stage2_price = w1.start_price
            stage2_txt = "полный ретрейсмент всего импульса (failed wave 5)"
            result["adaptationIds"].append("ADAPTATION_STAGE2_LEVEL_BY_EXTENSION")
        elif "1st" in sub_l or "1-е" in sub_l:
            stage2_price = w4.end_price
            stage2_txt = "возврат к концу волны 4 (1-е растяжение)"
            result["adaptationIds"].append("ADAPTATION_STAGE2_LEVEL_BY_EXTENSION")
        elif "3rd" in sub_l or "3-е" in sub_l:
            stage2_price = w4.end_price
            stage2_txt = "вход в зону волны 4 / конец волны 4 (3-е растяжение; 61.8% всего = конец старшей волны)"
            result["adaptationIds"].append("ADAPTATION_STAGE2_LEVEL_BY_EXTENSION")
        elif "5th" in sub_l or "5-е" in sub_l:
            stage2_price = w5.start_price + 0.382 * (w5.end_price - w5.start_price)
            stage2_txt = "ретейсмент ≥61.8% волны 5 (5-е растяжение; полный = конец старшего тренда)"
            result["adaptationIds"].append("ADAPTATION_STAGE2_LEVEL_BY_EXTENSION")
        else:
            stage2_price = w5.start_price
            stage2_txt = "полный ретрейсмент волны 5 (2005 Q&A)"
        dur = max(1.0, float(w5.end_ts - w5.start_ts))
        stage, status, s1, s2 = _two_stage(
            post,
            end_ts,
            dur,
            dur,
            lambda c, at: reversal * (c - line(at)) > 0,
            lambda c, at: reversal * (c - stage2_price) >= 0,
        )
        result["stage2Price"] = round(float(stage2_price), 8)
        detail = (
            f"стадия 2: пробой линии 2–4 и {stage2_txt} в срок ≤ t(5)"
            if stage == 2
            else "стадия 1: линия 2–4 пробита в срок ≤ t(5); ждём вторую стадию"
            if stage == 1
            else "дедлайн t(5) истёк без подтверждения"
            if status == "fail"
            else "ожидание пробоя линии 2–4 (срок t(5) ещё не истёк)"
        )
    elif kind in ("ZIGZAG", "FLAT", "COMBINATION", "DIAMETRIC", "SYMMETRICAL"):
        c = correction
        line = lambda at: _line_value(c[0].start_ts, c[0].start_price, c[1].end_ts, c[1].end_price, at)
        c_leg = c[2]
        dur = max(1.0, float(c_leg.end_ts - c_leg.start_ts))
        broke = lambda c_, at: reversal * (c_ - line(at)) > 0
        retraced = lambda c_, at: reversal * (c_ - c_leg.start_price) >= 0
        line_first = c[1].abs_log2 < c[0].abs_log2
        first, second = (broke, retraced) if line_first else (retraced, broke)
        stage, status, s1, s2 = _two_stage(post, end_ts, dur, dur, first, second)
        order_txt = "пробой 0–B → ретрейсмент C" if line_first else "ретрейсмент C → пробой 0–B"
        prefix = "терминальная стандартная коррекция: " if complex_kind else ""
        detail = (
            f"{prefix}стадия 2: {order_txt} в срок ≤ t(C)"
            if stage == 2
            else f"{prefix}стадия 1 ({order_txt.split(' → ')[0]}) в срок ≤ t(C); ждём вторую стадию"
            if stage == 1
            else f"{prefix}дедлайн t(C) истёк без подтверждения"
            if status == "fail"
            else f"{prefix}ожидание стадии 1 ({order_txt.split(' → ')[0]}), срок t(C) ещё не истёк"
        )
    elif kind == "TRIANGLE":
        if tri_kind == "expanding":
            e_leg = pat[4]
            dur = max(1.0, float(e_leg.end_ts - e_leg.start_ts))
            refuted = False
            decided = False
            for at, close in post:
                elapsed = at - end_ts
                if elapsed <= dur and reversal * (close - e_leg.start_price) >= 0:
                    refuted = True
                    break
                if elapsed > dur:
                    decided = True
                    break
            if refuted:
                status, stage = "fail", 0
                detail = "non-confirmation нарушено: волна E полностью ретестирована за время ≤ t(E)"
            elif decided:
                status, stage = "pass", 2
                detail = "non-confirmation: волна E не ретестирована полностью за время t(E)"
            else:
                status, stage = "watch", 0
                detail = "ожидание non-confirmation (время t(E) ещё не истекло)"
        else:
            line = lambda at: _line_value(pat[1].end_ts, pat[1].end_price, pat[3].end_ts, pat[3].end_price, at)
            e_leg = pat[4]
            e_dur = max(1.0, float(e_leg.end_ts - e_leg.start_ts))
            tri_dur = max(1.0, float(pat[-1].end_ts - pat[0].start_ts))
            prices = [pat[0].start_price] + [leg.end_price for leg in pat]
            extreme = max(prices) if reversal > 0 else min(prices)
            result["adaptationIds"].append("ADAPTATION_STAGE_DEADLINE_STRICT")
            stage, status, s1, s2 = _two_stage(
                post,
                end_ts,
                e_dur,
                0.5 * tri_dur,
                lambda c, at: reversal * (c - line(at)) > 0,
                lambda c, at: reversal * (c - extreme) > 0,
                strict2=True,
            )
            detail = (
                "стадия 2: пробой B–D в срок ≤ t(E) и выброс за экстремум < 50% длительности треугольника"
                if stage == 2
                else "стадия 1: линия B–D пробита в срок ≤ t(E); ждём выброс за экстремум"
                if stage == 1
                else "дедлайн истёк без подтверждения треугольника"
                if status == "fail"
                else "ожидание пробоя линии B–D (срок t(E) ещё не истёк)"
            )
    elif kind == "TERMINAL":
        start_price = pat[0].start_price
        formation = max(1.0, float(end_ts - pat[0].start_ts))
        deadline = 0.5 * formation
        status = "watch"
        for at, close in post:
            elapsed = at - end_ts
            if reversal * (close - start_price) >= 0 and elapsed <= deadline:
                status, stage = "pass", 1
                break
            if elapsed > deadline:
                status, stage = "fail", 0
                break
        detail = (
            "полный ретрейсмент терминала к началу за ≤ 50% времени формирования"
            if status == "pass"
            else "50% времени формирования истекли без полного ретрейсмента терминала"
            if status == "fail"
            else "ожидание полного ретрейсмента терминала к началу"
        )
        # Второе окно (MEW гл. 10): экстремум терминала не превышается ≥ 2× времени формирования.
        extreme = pat[-1].end_price
        hold_deadline = end_ts + 2.0 * formation
        exceeded = any((close - extreme) * pat[-1].direction > 0 for at, close in post)
        horizon = post[-1][0] >= hold_deadline if post else False
        if not post:
            hold_status, hold_txt = "na", "нет закрытых свечей после терминала"
        elif exceeded:
            hold_status, hold_txt = "fail", "экстремум терминала превышен до истечения 2× времени формирования"
        elif horizon:
            hold_status, hold_txt = "pass", "экстремум терминала удержан ≥ 2× времени формирования"
        else:
            hold_status, hold_txt = "watch", "ожидание удержания экстремума ≥ 2× времени формирования"
        result["holdStatus"] = hold_status
        result["holdDetail"] = hold_txt
        result["holdDeadlineTs"] = int(hold_deadline)
        result["adaptationIds"].append("ADAPTATION_TERMINAL_HOLD_CLOSE")

    # Вариации зигзага с собственным пост-подтверждением (OptiNod «Zigzags»).
    if kind == "ZIGZAG":
        sub_l = str(getattr(candidate, "subtype", "") or "").lower()
        c_leg = correction[2]
        c_end, c_start = c_leg.end_price, c_leg.start_price
        a_start = correction[0].start_price
        if ("truncat" in sub_l or "усеч" in sub_l) and abs(a_start - c_end) > 1e-12:
            level = c_end + 0.81 * (a_start - c_end)
            side = 1 if a_start > c_end else -1
            hit = broke = False
            for at, close in post:
                if (close - c_end) * c_leg.direction > 0:
                    broke = True
                    break
                if (close - level) * side >= 0:
                    hit = True
            if hit and not broke:
                v_status, v_txt = "pass", "усечённый зигзаг: ретейсмент ≥81% всего зигзага до пробоя конца C"
            elif broke:
                v_status, v_txt = "fail", "усечённый зигзаг: конец C пробит раньше ретейсмента 81% всего зигзага"
            else:
                v_status, v_txt = "watch", "усечённый зигзаг: ждём ретейсмент ≥81% всего зигзага до пробоя конца C"
            result["variationStatus"] = v_status
            result["variationDetail"] = v_txt
            result["adaptationIds"].append("ADAPTATION_ZIGZAG_VARIATION_CONFIRMATION")
        elif ("elongat" in sub_l or "удлин" in sub_l) and abs(c_start - c_end) > 1e-12:
            level = c_end + 0.618 * (c_start - c_end)
            side = 1 if c_start > c_end else -1
            hit = broke = False
            for at, close in post:
                if (close - c_end) * c_leg.direction > 0:
                    broke = True
                    break
                if (close - level) * side >= 0:
                    hit = True
            if hit and not broke:
                v_status, v_txt = "pass", "удлинённый зигзаг: ретейсмент ≥61.8% C до пробоя конца C (импульс 1-2-3 исключён)"
            elif broke:
                v_status, v_txt = "fail", "удлинённый зигзаг: конец C пробит раньше ретейсмента 61.8% C — вероятен импульс 1-2-3"
            else:
                v_status, v_txt = "watch", "удлинённый зигзаг: ждём ретейсмент ≥61.8% C до пробоя конца C"
            result["variationStatus"] = v_status
            result["variationDetail"] = v_txt
            result["adaptationIds"].append("ADAPTATION_ZIGZAG_VARIATION_CONFIRMATION")

    # Пост-подтверждение диаметрика/симметрика после G/I (OptiNod «Diametric and symmetrical»):
    # подструктура последней ноги в свингах недоступна, поэтому сравниваем с противоположными ногами B,D,F(H).
    if kind in ("DIAMETRIC", "SYMMETRICAL") and post:
        last = pat[-1]
        rev = -last.direction
        best_mag = best_speed = 0.0
        for at, close in post:
            if close <= 0:
                continue
            move = rev * math.log2(close / max(last.end_price, 1e-9))
            if move <= 0:
                continue
            dt = max(1.0, float(at - end_ts))
            best_mag = max(best_mag, move)
            best_speed = max(best_speed, move / dt)
        refs = [w for w in pat[:-1] if w.direction == rev]
        legs_mag = max((w.abs_log2 for w in refs), default=0.0)
        legs_speed = max((w.abs_log2 / max(1.0, float(w.end_ts - w.start_ts)) for w in refs), default=0.0)
        bigger = best_mag > legs_mag and best_speed > legs_speed
        result["postG"] = {
            "moveLog2": round(best_mag, 6),
            "biggerThanOppositeLegs": bool(bigger),
            "basisLabels": [lab for (lab, w) in zip([l[2] for l in getattr(candidate, "labels", [])], pat) if w.direction == rev],
        }
        result["adaptationIds"].append("ADAPTATION_POST_G_PROXY")
        detail += (
            "; после G ход больше и быстрее ног B/D/F(H) — паттерн завершил ногу старшего паттерна"
            if bigger
            else "; после G ход не больше/не быстрее ног B/D/F(H) — возможна формирующаяся X-волна"
        )

    result.update(status=status, stage=stage, detail=detail)
    if stage == 0:
        result["direction"] = 0
    return result


# =====================================================================
# ПРОВЕРКА ЖЁСТКИХ ПРАВИЛ ПАТТЕРНОВ NEoWave
# =====================================================================

def _price_range(w: Monowave) -> Tuple[float, float]:
    return (min(w.start_price, w.end_price), max(w.start_price, w.end_price))


def _ranges_overlap(a: Monowave, b: Monowave) -> bool:
    al, ah = _price_range(a)
    bl, bh = _price_range(b)
    return min(ah, bh) > max(al, bl) + 1e-12


def _in_range(price: float, a: Monowave) -> bool:
    lo, hi = _price_range(a)
    return lo - 1e-12 <= price <= hi + 1e-12


def _closer(a: Monowave, b: Monowave) -> Tuple[float, float]:
    """(меньшая/большая по цене, меньшая/большая по времени)."""
    p = min(a.abs_log2, b.abs_log2) / max(a.abs_log2, b.abs_log2, 1e-9)
    t = min(a.time_units, b.time_units) / max(a.time_units, b.time_units, 1)
    return p, t


# ---------------------------------------------------------------------
# Импульсы (MEW гл. 5 + Q&A 2006/2010/2021/2022 + OptiNod impulse/terminal)
# ---------------------------------------------------------------------

def _impulse_essentials(w1: Monowave, w2: Monowave, w3: Monowave, w4: Monowave, w5: Monowave) -> Dict[str, bool]:
    d = w1.direction
    return {
        "w2_no_full_retrace_w1": (w2.end_price - w1.start_price) * d > 0,
        "w3_beyond_w1": (w3.end_price - w1.end_price) * d > 0,
        "w3_longer_w2": w3.abs_log2 > w2.abs_log2 + 1e-12,
        "w3_not_shortest": w3.abs_log2 > min(w1.abs_log2, w5.abs_log2) + 1e-12,
        "w4_no_full_retrace_w3": (w4.end_price - w3.start_price) * d > 0,
        "w5_at_least_382_w4": w5.abs_log2 >= 0.382 * w4.abs_log2 - 1e-9,
    }


def _impulse_ext_stats(w1: Monowave, w3: Monowave, w5: Monowave) -> Dict[str, Any]:
    ranked = sorted([("1", w1), ("3", w3), ("5", w5)], key=lambda item: item[1].abs_log2, reverse=True)
    longest, second, shortest = ranked[0], ranked[1], ranked[2]
    book_ratio = longest[1].abs_log2 / max(second[1].abs_log2, 1e-9)
    qa_ratio = longest[1].abs_log2 / max(shortest[1].abs_log2, 1e-9)
    return {
        "longest": longest[0],
        "second": second[0],
        "shortest": shortest[0],
        "book_ratio": book_ratio,
        "qa_ratio": qa_ratio,
        "book_ok": book_ratio >= 1.618 - 1e-9,
        "qa_ok": qa_ratio >= 1.618 - 1e-9,
        # Кандидат в импульс: книга 1990 ИЛИ 2006 Q&A; оба стандарта показываются раздельно.
        "ok": book_ratio >= 1.618 - 1e-9 or qa_ratio >= 1.618 - 1e-9,
    }


def _impulse_alternation_aspects(w2: Monowave, w4: Monowave, retr2: float, retr4: float) -> Dict[str, Any]:
    price_ratio = min(w2.abs_log2, w4.abs_log2) / max(w2.abs_log2, w4.abs_log2, 1e-9)
    time_ratio = min(w2.time_units, w4.time_units) / max(w2.time_units, w4.time_units, 1)
    depth_ratio = min(retr2, retr4) / max(retr2, retr4, 1e-9)
    # Порог 0.618 — рабочая эвристика VahaWave (WAVE_RULES.NEELY_ALTERNATION_THRESHOLD), не число Нили.
    threshold = 0.618
    aspects = {
        "price": price_ratio < threshold,
        "time": time_ratio < threshold,
        "depth": depth_ratio < threshold,
        "complexity": int(w2.complexity or 1) != int(w4.complexity or 1),
        # Внутренняя конструкция волн в свингах не размечена — не выдумываем.
        "construction": None,
    }
    return {
        "aspects": aspects,
        "alternates": any(v is True for v in aspects.values()),
        "count": sum(1 for v in aspects.values() if v is True),
    }


def _terminal_shape_check(w1: Monowave, w3: Monowave, w5: Monowave, ext: Dict[str, Any]) -> Dict[str, Any]:
    longest = ext["longest"]
    ratio53 = w5.abs_log2 / max(w3.abs_log2, 1e-9)
    ratio31 = w3.abs_log2 / max(w1.abs_log2, 1e-9)
    flags: Dict[str, Any] = {"longest": longest, "w5_vs_w3": ratio53, "w3_vs_w1": ratio31}
    if longest == "5":
        span13 = abs(w3.end_price - w1.start_price)
        sum13 = w1.abs_price + w3.abs_price
        by_span = w5.abs_price >= span13 - 1e-9
        by_sum = w5.abs_price >= sum13 - 1e-9
        by_w3 = w3.abs_log2 <= 1.618 * w1.abs_log2 + 1e-9
        flags.update({"by_span": by_span, "by_sum": by_sum, "w3_le_1618_w1": by_w3, "span13": span13, "sum13": sum13})
        return {"ok": (by_span or by_sum) and by_w3, "label": "5th-Extension Expanding Terminal", "flags": flags}
    if longest == "3":
        flags["w5_le_618_w3"] = ratio53 <= 0.618 + 1e-9
        return {"ok": flags["w5_le_618_w3"], "label": "3rd-Extension Terminal", "flags": flags}
    flags["w5_shorter_w3"] = w5.abs_log2 < w3.abs_log2 - 1e-12
    flags["w5_le_618_w3"] = ratio53 <= 0.618 + 1e-9
    return {"ok": flags["w5_shorter_w3"] and flags["w5_le_618_w3"], "label": "1st-Extension Contracting Terminal", "flags": flags}


def _check_impulses_5(legs: List[Monowave]) -> List[PatternMatch]:
    """Trending Impulsion и Terminal Impulsion по формальным правилам NEoWave (MEW гл. 5, Q&A 2006/2021/2022)."""
    if len(legs) < 5:
        return []
    w1, w2, w3, w4, w5 = legs[-5:]
    if not (w1.direction == w3.direction == w5.direction and w2.direction == w4.direction and w1.direction != w2.direction):
        return []

    d = w1.direction
    essentials = _impulse_essentials(w1, w2, w3, w4, w5)
    if not all(essentials.values()):
        return []

    sim_ok = (
        check_similarity_and_balance(w1, w2)
        and check_similarity_and_balance(w2, w3)
        and check_similarity_and_balance(w3, w4)
        and check_similarity_and_balance(w4, w5)
    )
    if not sim_ok:
        return []

    retr2 = w2.abs_log2 / max(w1.abs_log2, 1e-9)
    retr4 = w4.abs_log2 / max(w3.abs_log2, 1e-9)
    overlap_2_4 = _ranges_overlap(w2, w4)
    ext = _impulse_ext_stats(w1, w3, w5)
    alt = _impulse_alternation_aspects(w2, w4, retr2, retr4)
    if not alt["alternates"]:
        return []

    line_2_4 = TrendlineSpec(
        name="2-4",
        u1=w2.end_unit,
        p1=w2.end_price,
        log1=w2.end_log2,
        u2=w4.end_unit,
        p2=w4.end_price,
        log2_val=w4.end_log2,
    )
    labels = [
        (w1.end_unit, w1.end_price, "1"),
        (w2.end_unit, w2.end_price, "2"),
        (w3.end_unit, w3.end_price, "3"),
        (w4.end_unit, w4.end_price, "4"),
        (w5.end_unit, w5.end_price, "5"),
    ]
    alt_note = "Альтернация 2/4: " + ", ".join(k for k, v in alt["aspects"].items() if v is True)
    ext_note = (
        f"Растяжение: {ext['longest']}-я; книга (≥161.8% второй): {ext['book_ratio'] * 100:.1f}%"
        f" {'✓' if ext['book_ok'] else '✗'}; 2006 Q&A (≥161.8% кратчайшей): {ext['qa_ratio'] * 100:.1f}%"
        f" {'✓' if ext['qa_ok'] else '✗'}."
    )
    failure = w5.abs_log2 < w4.abs_log2 - 1e-12
    truncation = (d == 1 and w5.end_price < w3.end_price) or (d == -1 and w5.end_price > w3.end_price)
    matches: List[PatternMatch] = []

    # 1. TRENDING IMPULSION (5-3-5-3-5; диапазоны W2 и W4 не перекрываются)
    if not overlap_2_4:
        # 2021 Q&A: t(2)/t(1) и t(4)/t(3) в [100%, 300%] включительно.
        time_ok = (
            w1.time_units <= w2.time_units <= 3 * w1.time_units
            and w3.time_units <= w4.time_units <= 3 * w3.time_units
        )
        shape_ok = True
        shape_note = ""
        longest = ext["longest"]
        if longest == "1":
            shape_ok = retr2 < 0.382 and ext["shortest"] == "5"
            shape_note = f"1-е растяжение: ретейсмент W2 {retr2 * 100:.1f}% < 38.2%, W5 — кратчайшая из 1/3/5."
        elif longest == "5":
            shape_ok = (
                int(w4.complexity or 1) > int(w2.complexity or 1)
                and w4.time_units > w2.time_units
                and retr4 > retr2
            )
            shape_note = (
                f"5-е растяжение: W4 сложнее ({w4.complexity}>{w2.complexity}), дольше ({w4.time_units}>{w2.time_units}) "
                f"и глубже (ретейсмент W3 {retr4 * 100:.1f}% > W2 {retr2 * 100:.1f}%)."
            )
        elif longest == "3":
            shape_note = (
                f"3-е растяжение: W1/W3={w1.abs_log2 / max(w3.abs_log2, 1e-9) * 100:.1f}% (обычно <61.8%),"
                f" W5/W3={w5.abs_log2 / max(w3.abs_log2, 1e-9) * 100:.1f}% (обычно <61.8%)."
            )
        if time_ok and ext["ok"] and shape_ok:
            ext_name = f"{longest}-е растяжение ({'1st' if longest == '1' else ('3rd' if longest == '3' else '5th')} Extension)"
            if failure:
                ext_name += " + 5th Failure"
            elif truncation:
                ext_name += " + усечение 5-й"
            score = 81.0 + (4.0 if (w1.time_units * 2 <= w2.time_units <= 3 * w1.time_units and w3.time_units * 2 <= w4.time_units <= 3 * w3.time_units) else 0.0)
            score += 5.0 if alt["count"] >= 2 else 0.0
            score += 5.0 if (ext["book_ok"] and ext["qa_ok"]) else 0.0
            target_corr = from_log2(w5.end_log2 - d * 0.50 * abs(w5.end_log2 - w1.start_log2))
            matches.append(
                PatternMatch(
                    name_ru=f"Трендовый Импульс ({'Бычий' if d == 1 else 'Медвежий'})",
                    code="IMPULSE",
                    subtype=ext_name,
                    direction=d,
                    expected_next_dir=-d,
                    score=min(97.0, score),
                    labels=labels,
                    invalidation_price=w5.end_price,
                    projected_target=target_corr,
                    confirmation_line=line_2_4,
                    is_final_leg=True,
                    notes_ru=[
                        "Essential impulse rules: W2 не ретестирует W1 полностью, W3 длиннее W2 и не кратчайшая, W4 не ретестирует W3 полностью, W5 ≥38.2% W4.",
                        f"W2/W1 {w2.time_units}/{w1.time_units} ед. ({w2.time_units / max(1, w1.time_units) * 100:.0f}%), W4/W3 {w4.time_units}/{w3.time_units} ед. ({w4.time_units / max(1, w3.time_units) * 100:.0f}%): правило 100–300% (2021 Q&A) выполнено.",
                        ext_note,
                        shape_note,
                        alt_note,
                        "Подтверждение Type 1: пробой линии 2–4, затем ретейсмент по типу растяжения в срок ≤ t(5).",
                    ],
                )
            )

    # 2. TERMINAL IMPULSION (3-3-3-3-3; диапазоны W2 и W4 обязательно перекрываются; только финал старшего паттерна)
    if overlap_2_4:
        tri = _terminal_shape_check(w1, w3, w5, ext)
        if tri["ok"]:
            term_type = tri["label"]
            if failure:
                term_type += " (5th-Failure Terminal)"
            elif truncation:
                term_type += " (усечение 5-й)"
            warnings: List[str] = []
            r21 = w2.time_units / max(1, w1.time_units)
            r43 = w4.time_units / max(1, w3.time_units)
            if r21 > 5.0 or r43 > 5.0:
                warnings.append(f"Время W2/W1={r21 * 100:.0f}%, W4/W3={r43 * 100:.0f}%: превышение 500% — предупреждение (Q&A 2021), не отмена.")
            flags = tri["flags"]
            if ext["longest"] == "5":
                shape_note = (
                    f"W5 самая длинная: ≥ span(старт W1 → конец W3) {flags['by_span']}, ≥ W1+W3 {flags['by_sum']};"
                    f" W3 ≤161.8% W1: {flags['w3_le_1618_w1']}."
                )
            elif ext["longest"] == "3":
                shape_note = f"W3 самая длинная; W5/W3={flags['w5_vs_w3'] * 100:.1f}% ≤61.8%."
            else:
                shape_note = f"W1 самая длинная; W5/W3={flags['w5_vs_w3'] * 100:.1f}% ≤61.8%, W5 < W3."
            score = 83.0 + (3.0 if ext["ok"] else 0.0) + (3.0 if alt["count"] >= 2 else 0.0)
            matches.append(
                PatternMatch(
                    name_ru=f"Терминальный Импульс ({'Вершина истощения' if d == 1 else 'Дно истощения'})",
                    code="TERMINAL",
                    subtype=term_type,
                    direction=d,
                    expected_next_dir=-d,
                    score=min(97.0, score),
                    labels=labels,
                    invalidation_price=w5.end_price,
                    projected_target=w1.start_price,
                    confirmation_line=line_2_4,
                    is_final_leg=True,
                    notes_ru=[
                        "Terminal: те же essential impulse rules, но диапазоны W2 и W4 перекрываются (по high/low).",
                        "Терминал допустим только в конце старшего паттерна (W5 импульса или Wc коррекции), не в W1/Wa.",
                        shape_note,
                        ext_note,
                        alt_note,
                        *warnings,
                        "Подтверждение: полный возврат к старту за ≤50% времени формирования и экстремум не превышен ≥2× времени формирования.",
                    ],
                )
            )

    return matches


# ---------------------------------------------------------------------
# Треугольники (MEW гл. 11 + Q&A: нейтральный, 2007 thrust, вариации)
# ---------------------------------------------------------------------

def _bd_alternation(wb: Monowave, wd: Monowave, standard_b_greater: bool) -> Tuple[str, bool]:
    """Альтернация B/D по цене и времени (QOW 6/3855)."""
    cmp_p = 1 if wb.abs_log2 > wd.abs_log2 + 1e-12 else (-1 if wd.abs_log2 > wb.abs_log2 + 1e-12 else 0)
    cmp_t = 1 if wb.time_units > wd.time_units else (-1 if wd.time_units > wb.time_units else 0)
    std_sign = 1 if standard_b_greater else -1
    if cmp_p == std_sign and cmp_t == std_sign:
        return ("Standard Alternation (B > D)" if standard_b_greater else "Standard Alternation (B < D)"), True
    if cmp_p == -std_sign and cmp_t == -std_sign:
        return ("Reverse Alternation (D > B)" if standard_b_greater else "Reverse Alternation (B > D)"), True
    return "смешанная альтернация B/D (цена и время расходятся)", False


def _check_triangles_5(legs: List[Monowave]) -> List[PatternMatch]:
    """
    Пятиногный треугольник NEoWave (все ноги :3 в идеале; движок проверяет цену/время):
    ровно 5 чередующихся ног A–E; B/A в [38.2%, 261.8%]; минимум 3 из B,C,D,E ретестируют ≥50%
    предыдущей ноги; B и D перекрываются по цене; D не пробивает линию A–C; t(E) ≤ t(B)+t(C)+t(D);
    тип — строго по самой длинной из A/C/E: A → Contracting, C → Neutral, E → Expanding.
    """
    if len(legs) < 5:
        return []
    wa, wb, wc, wd, we = legs[-5:]
    if not (wa.direction == wc.direction == we.direction and wb.direction == wd.direction and wa.direction != wb.direction):
        return []

    d = wa.direction
    if wa.abs_log2 <= 0 or wb.abs_log2 <= 0:
        return []
    b_over_a = wb.abs_log2 / wa.abs_log2
    if not (0.382 - 1e-9 <= b_over_a <= 2.618 + 1e-9):
        return []

    legs4 = (wb, wc, wd, we)
    retr = [legs4[i].abs_log2 / max((wa, wb, wc, wd)[i].abs_log2, 1e-9) for i in range(4)]
    retr_count = sum(1 for r in retr if r >= 0.5 - 1e-9)
    if retr_count < 3:
        return []

    if not _ranges_overlap(wb, wd):
        return []

    # D не пробивает линию A–C (граница противоположной стороны треугольника)
    line_ac = TrendlineSpec("A-C", wa.end_unit, wa.end_price, wa.end_log2, wc.end_unit, wc.end_price, wc.end_log2)
    line_bd = TrendlineSpec("B-D", wb.end_unit, wb.end_price, wb.end_log2, wd.end_unit, wd.end_price, wd.end_log2)
    ac_at_d = line_ac.price_at(wd.end_unit)
    if (d == 1 and wd.end_price >= ac_at_d) or (d == -1 and wd.end_price <= ac_at_d):
        return []

    # QOW 24: t(E) <= t(B) + t(C) + t(D), без эвристики +15%
    if we.time_units > wb.time_units + wc.time_units + wd.time_units:
        return []

    if not (
        check_similarity_and_balance(wa, wb)
        and check_similarity_and_balance(wb, wc)
        and check_similarity_and_balance(wc, wd)
        and check_similarity_and_balance(wd, we)
    ):
        return []

    odd = [("A", wa), ("C", wc), ("E", we)]
    longest_odd = max(odd, key=lambda item: item[1].abs_log2)[0]
    widest_log = max(w.abs_log2 for w in (wa, wb, wc, wd, we))
    ac_slope = (wc.end_log2 - wa.end_log2) / max(1, wc.end_unit - wa.end_unit) if wc.end_unit != wa.end_unit else 0.0
    bd_slope = (wd.end_log2 - wb.end_log2) / max(1, wd.end_unit - wb.end_unit) if wd.end_unit != wb.end_unit else 0.0
    opposite_lines = ac_slope * bd_slope < 0
    same_dir_lines = (ac_slope > 0 and bd_slope > 0) or (ac_slope < 0 and bd_slope < 0)
    m = (wa.abs_log2, wb.abs_log2, wc.abs_log2, wd.abs_log2, we.abs_log2)

    if longest_odd == "A":
        # Contracting: A — самая длинная из A/C/E, E — самая маленькая нога по цене, t(C) >= t(A)
        if we.abs_log2 > min(m) + 1e-12:
            return []
        if wc.time_units < wa.time_units:
            return []
        if b_over_a <= 1.0 and opposite_lines and wd.abs_log2 < wc.abs_log2 and we.abs_log2 < wd.abs_log2:
            apex = _line_apex(line_ac, line_bd)
            within = False
            if apex is not None:
                mid_u = (wa.start_unit + wa.end_unit) / 2.0
                within = abs(apex[0] - mid_u) <= 0.618 * max(1, wa.time_units)
            variation = "Horizontal" if within else "Contracting (апекс вне 61.8% середины A)"
        elif b_over_a > 1.0 and b_over_a <= 2.618 + 1e-9 and wc.abs_log2 < wb.abs_log2 and wd.abs_log2 < wc.abs_log2 and we.abs_log2 < wd.abs_log2 and opposite_lines:
            variation = "Irregular"
        elif b_over_a > 1.0 and wb.abs_log2 >= max(m) - 1e-12 and wc.abs_log2 < wb.abs_log2 and wd.abs_log2 > wc.abs_log2 and we.abs_log2 < wd.abs_log2 and same_dir_lines:
            variation = "Running"
        else:
            variation = "Contracting (вариация не выделена)"
        tri_cat = "Сжимающийся Треугольник (Contracting)"
        alt_mode, _alt_ok = _bd_alternation(wb, wd, standard_b_greater=True)
        thrust_dir = -d
        if variation == "Horizontal":
            thrust_mult, thrust_cap = 1.0, "75–125% самой длинной ноги (Chapter 10)"
        elif variation == "Irregular":
            thrust_mult, thrust_cap = 1.618, "до ~161.8% самой длинной ноги (2007 Q&A, firm rule для B/4)"
        elif variation == "Running":
            thrust_mult, thrust_cap = 1.618, "до ~161.8% в B/4 (2007 Q&A); 261.8% только non-limiting"
        else:
            thrust_mult, thrust_cap = 1.0, "75–125% самой длинной ноги"
        base_score = 85.0
    elif longest_odd == "C":
        # Neutral (Q&A, не в книге): A и E >= 38.2% C; C <= 261.8% A; B и D перекрываются (уже проверено)
        if wa.abs_log2 < 0.382 * wc.abs_log2 - 1e-9 or we.abs_log2 < 0.382 * wc.abs_log2 - 1e-9:
            return []
        if wc.abs_log2 > 2.618 * wa.abs_log2 + 1e-9:
            return []
        variation = "Neutral"
        tri_cat = "Нейтральный Треугольник (Neutral Triangle)"
        alt_mode, _alt_ok = _bd_alternation(wb, wd, standard_b_greater=False)
        thrust_dir = -d
        thrust_mult, thrust_cap = 0.75, "около 75% самой длинной ноги (обычно C, но может быть B или D)"
        base_score = 85.0
    elif longest_odd == "E":
        # Expanding: E длиннее C > A; C 101–161.8% A (редко до 261.8%); A или B — самая маленькая нога;
        # реальное расхождение экстремумов C за A, D за B, E за C
        if not (wc.abs_log2 > wa.abs_log2 and we.abs_log2 > wc.abs_log2):
            return []
        if not (1.0 - 1e-9 <= wc.abs_log2 / wa.abs_log2 <= 2.618 + 1e-9):
            return []
        if wb.abs_log2 > max(wa.abs_log2, wc.abs_log2) + 1e-12 and min(wa.abs_log2, wb.abs_log2) > min(m) + 1e-12:
            return []
        c_breaks_a = (d == 1 and wc.end_price > wa.end_price) or (d == -1 and wc.end_price < wa.end_price)
        d_breaks_b = (d == 1 and wd.end_price < wb.end_price) or (d == -1 and wd.end_price > wb.end_price)
        e_breaks_c = (d == 1 and we.end_price > wc.end_price) or (d == -1 and we.end_price < wc.end_price)
        if not (c_breaks_a and d_breaks_b and e_breaks_c):
            return []
        variation = "Expanding"
        tri_cat = "Расширяющийся Треугольник (Expanding)"
        alt_mode, _alt_ok = _bd_alternation(wb, wd, standard_b_greater=False)
        thrust_dir = -d
        thrust_mult, thrust_cap = 0.75, "thrust < E; при превышении E — пересмотр позиции (кроме последней ноги большой коррекции)"
        base_score = 80.0
    else:
        return []

    target_price = from_log2(we.end_log2 + thrust_dir * thrust_mult * widest_log)
    labels = [
        (wa.end_unit, wa.end_price, "A"),
        (wb.end_unit, wb.end_price, "B"),
        (wc.end_unit, wc.end_price, "C"),
        (wd.end_unit, wd.end_price, "D"),
        (we.end_unit, we.end_price, "E"),
    ]
    notes = [
        f"Кандидат: 5 ног (в идеале все :3 — подструктура в свингах не проверяется); B/A={b_over_a * 100:.1f}% в [38.2%, 261.8%]; ретейсмент ≥50% у {retr_count} из 4 ног; B и D перекрываются; D не пробил A–C.",
        f"Тип по самой длинной из A/C/E: {tri_cat}; вариация: {variation}; альтернация B/D: {alt_mode}.",
        f"Время: t(E)={we.time_units} ≤ t(B)+t(C)+t(D)={wb.time_units + wc.time_units + wd.time_units} (QOW 24).",
        f"Ожидаемый thrust ≈ {int(round(thrust_mult * 100))}% широчайшей ноги ({thrust_cap}) к {target_price:.2f}; в limiting-позиции (B/4) — 20–40% времени формирования.",
    ]
    return [
        PatternMatch(
            name_ru=tri_cat,
            code="TRIANGLE",
            subtype=f"{alt_mode} · {variation}",
            direction=d,
            expected_next_dir=thrust_dir,
            score=base_score + (3.0 if variation in ("Horizontal", "Irregular", "Running") else 0.0),
            labels=labels,
            invalidation_price=we.end_price,
            projected_target=target_price,
            confirmation_line=line_bd,
            is_final_leg=True,
            notes_ru=notes,
        )
    ]


def _line_slope_at_end(line: TrendlineSpec) -> float:
    if line.u2 == line.u1:
        return 0.0
    return (line.log2_val - line.log1) / float(line.u2 - line.u1)


def _line_apex(l1: TrendlineSpec, l2: TrendlineSpec) -> Optional[Tuple[float, float]]:
    """Пересечение двух логарифмических линий: (time_unit, price) или None для параллельных."""
    s1, s2 = _line_slope_at_end(l1), _line_slope_at_end(l2)
    if abs(s1 - s2) < 1e-12:
        return None
    u = (l2.log1 - l1.log1 + s1 * l1.u1 - s2 * l2.u1) / (s1 - s2)
    p = from_log2(l1.log1 + s1 * (u - l1.u1))
    if not math.isfinite(p) or p <= 0:
        return None
    return u, p


# ---------------------------------------------------------------------
# Зигзаги и плоскости (MEW гл. 11 + Q&A 2007/2008/2021 + OptiNod)
# ---------------------------------------------------------------------

def _zigzag_variation(ratio_c_a: float) -> Tuple[str, str]:
    if ratio_c_a < 0.618 - 1e-9:
        return "truncated (усечённый)", "подтверждение: ретейсмент ≥81% всего зигзага до пробоя конца C"
    if ratio_c_a <= 1.618 + 1e-9:
        return "normal (нормальный)", "подтверждение: 0–B и полный ретейсмент C в срок ≤ t(C)"
    return (
        "elongated (удлинённый)",
        "подтверждение: ретейсмент ≥61.8% C до пробоя конца C; сначала проверять импульс 1-2-3; "
        "обычно внутри треугольника/терминала; конфликт с лимитом 2021 Q&A ~161.8%",
    )


def _flat_variation(wa: Monowave, wb: Monowave, wc: Monowave, retr_b: float, ratio_c_a: float, ratio_c_b: float) -> Tuple[Optional[str], List[str]]:
    """Вариация плоскости по B/A и C/B (MEW гл. 11, OptiNod «Flats»)."""
    notes: List[str] = []
    c_retests_b = ratio_c_b >= 1.0 - 1e-9
    c_enters_a = _in_range(wc.end_price, wa)
    if retr_b > 1.382 + 1e-9 and c_retests_b:
        return None, ["B/A > 138.2%: волна C не может полностью ретестировать B — это не плоскость"]
    if ratio_c_a > 2.618 + 1e-9:
        return None, ["C/A > 261.8%: за пределом удлинённой плоскости"]
    if ratio_c_a > 1.618 + 1e-9:
        c_biggest = wc.abs_log2 > max(wa.abs_log2, wb.abs_log2) + 1e-12 and wc.time_units > max(wa.time_units, wb.time_units)
        if not c_biggest:
            notes.append("удлинённая плоскость: C должна быть больше A и B и по цене, и по времени (здесь не выполняется)")
        notes.append("удлинённая плоскость допустима только как нога треугольника/диаметрика/симметрика или этап сложной коррекции")
        return "Удлинённая Плоскость (Elongated Flat)", notes
    if retr_b > 1.0 + 1e-9:
        if c_retests_b:
            if retr_b > 1.236 + 1e-9:
                notes.append("B/A > 123.6%: C редко полностью ретестирует B")
            return "Неправильная Плоскость (Irregular Flat)", notes
        if c_enters_a:
            notes.append("Irregular failure: C входит в диапазон A, не ретестируя весь B; следующий импульс обычно 1.618× предыдущего")
            return "Неправильная с неудачей (Irregular Failure Flat)", notes
        p_sim, t_sim = _closer(wa, wc)
        if wb.abs_log2 > max(wa.abs_log2, wc.abs_log2) and p_sim >= 0.618 - 1e-9 and t_sim >= 0.618 - 1e-9:
            notes.append("Running: следующий ход должен быть быстрее и длиннее предыдущего (обычно ≥161.8% предыдущего импульса)")
            return "Бегущая Плоскость (Running Flat)", notes
        notes.append("сильный B, C вне диапазона A, но A и C не похожи по цене и времени — running не подтверждён")
        return "Сильная Плоскость (Strong B Flat)", notes
    weak = retr_b < 0.81 - 1e-9
    if ratio_c_b < 1.0 - 1e-9:
        return ("Слабая Плоскость: двойная неудача (Weak B, Double Failure)" if weak else "Обычная Плоскость: неудача C (Normal B, C-Failure)"), notes
    if ratio_c_b <= 1.382 + 1e-9:
        return ("Слабая Плоскость: неудача B (Weak B, B-Failure)" if weak else "Обычная Плоскость (Normal B, Common Flat)"), notes
    return ("Слабая Плоскость: удлинённая по C/B (Weak B, C/B > 138.2%)" if weak else "Обычная Плоскость: удлинённая по C/B (Normal B, C/B > 138.2%)"), notes


def _check_zigzag_or_flat_3(legs: List[Monowave]) -> List[PatternMatch]:
    """Zigzag (5-3-5) и Flat (3-3-5) по формальным правилам NEoWave (MEW гл. 11 + Q&A 2007/2008/2021)."""
    if len(legs) < 3:
        return []
    wa, wb, wc = legs[-3:]
    if not (wa.direction == wc.direction and wa.direction != wb.direction):
        return []
    if wa.abs_log2 <= 0 or wb.abs_log2 <= 0:
        return []

    # t(B) не может быть меньше t(A) (2008 Q&A) — для зигзагов и плоскостей
    if wb.time_units < wa.time_units:
        return []
    # 2021 Q&A: время C не больше суммы времён A и B (исключения — треугольники/терминалы)
    if wc.time_units > wa.time_units + wb.time_units:
        return []
    if not (check_similarity_and_balance(wa, wb) and check_similarity_and_balance(wb, wc)):
        return []

    d = wa.direction
    retr_b = wb.abs_log2 / max(wa.abs_log2, 1e-9)
    ratio_c_a = wc.abs_log2 / max(wa.abs_log2, 1e-9)
    ratio_c_b = wc.abs_log2 / max(wb.abs_log2, 1e-9)
    line_0b = TrendlineSpec("0-B", wa.start_unit, wa.start_price, wa.start_log2, wb.end_unit, wb.end_price, wb.end_log2)
    labels = [
        (wa.end_unit, wa.end_price, "A"),
        (wb.end_unit, wb.end_price, "B"),
        (wc.end_unit, wc.end_price, "C"),
    ]
    out: List[PatternMatch] = []
    c_passes_a = (wc.end_price - wa.end_price) * d > 0
    # 2021 Q&A: цена C ≤ ~161.8% большего из A и B (кроме треугольников/терминалов)
    price_limit_2021 = 1.618 * max(wa.abs_log2, wb.abs_log2) + 1e-9
    limit_2021_ok = wc.abs_log2 <= price_limit_2021

    # ZIGZAG: B/A ≤ 61.8% (и ≥ 1%), C проходит за конец A, C/A в [38.2%, ...]
    if 0.01 - 1e-9 <= retr_b < 0.618 - 1e-9 and c_passes_a and ratio_c_a >= 0.382 - 1e-9:
        var, var_note = _zigzag_variation(ratio_c_a)
        notes = [
            f"B/A={retr_b * 100:.1f}% (1%–61.8%), C проходит за конец A; C/A={ratio_c_a * 100:.1f}% (по собственной длине C) → {var}.",
            f"Время: t(B)={wb.time_units} ≥ t(A)={wa.time_units}; t(C)={wc.time_units} ≤ t(A)+t(B)={wa.time_units + wb.time_units} (2021 Q&A).",
            f"Вариация {var}: {var_note}.",
        ]
        if not limit_2021_ok:
            notes.append(f"2021 Q&A: C/A={ratio_c_a * 100:.1f}% > 161.8% большего из A и B — конфликт стандартов (elongated допустим по книге/гл. 11).")
        out.append(
            PatternMatch(
                name_ru=f"Зигзаг A-B-C ({'Восходящий' if d == 1 else 'Нисходящий'})",
                code="ZIGZAG",
                subtype=f"{var} · B = {retr_b * 100:.0f}% A, C = {ratio_c_a * 100:.0f}% A",
                direction=d,
                expected_next_dir=-d,
                score=79.0 + (3.0 if var.startswith("normal") else 0.0),
                labels=labels,
                invalidation_price=wc.end_price,
                projected_target=wa.start_price,
                confirmation_line=line_0b,
                is_final_leg=True,
                notes_ru=notes,
            )
        )
    # FLAT: B/A ≥ 61.8%, C ≥ 38.2% A, t(C) > t(A) всегда (2008 Q&A), C/A ≤ 261.8%
    if retr_b >= 0.618 - 1e-9 and ratio_c_a >= 0.382 - 1e-9 and wc.time_units > wa.time_units:
        flat_sub, notes = _flat_variation(wa, wb, wc, retr_b, ratio_c_a, ratio_c_b)
        if flat_sub:
            notes = [
                f"B/A={retr_b * 100:.1f}% (≥61.8%), C/A={ratio_c_a * 100:.1f}%, C/B={ratio_c_b * 100:.1f}% → {flat_sub}.",
                f"Время: t(B)={wb.time_units} ≥ t(A)={wa.time_units}; t(C)={wc.time_units} > t(A) и ≤ t(A)+t(B)={wa.time_units + wb.time_units} (2008/2021 Q&A).",
                f"Цена C: 2007 Q&A — common ≤161.8% A, elongated ≤~261.8% A; 2021 Q&A — ≤~161.8% большего из A и B ({'выполнен' if limit_2021_ok else 'превышен'}).",
                *notes,
            ]
            target = from_log2(wc.end_log2 - d * max(wa.abs_log2, wb.abs_log2) * (1.618 if retr_b > 1.0 else 1.0))
            out.append(
                PatternMatch(
                    name_ru="Плоская коррекция (Flat A-B-C)",
                    code="FLAT",
                    subtype=flat_sub,
                    direction=d,
                    expected_next_dir=-d,
                    score=80.0 + (4.0 if retr_b > 1.02 else 0.0) + (2.0 if flat_sub.startswith("Обычная Плоскость (Normal B, Common") else 0.0),
                    labels=labels,
                    invalidation_price=wc.end_price,
                    projected_target=target,
                    confirmation_line=line_0b,
                    is_final_leg=True,
                    notes_ru=notes,
                )
            )

    return out


# ---------------------------------------------------------------------
# Диаметрик (7 ног A–G) и Симметрик (9 ног A–I) — Q&A Нили, не в книге
# ---------------------------------------------------------------------

def _check_diametric_7(legs: List[Monowave]) -> List[PatternMatch]:
    """
    Диаметрик (Q&A 2009/2022, QOW 3/875):
    - 7 чередующихся ног A–G без X; сложность ≤55 моноволн (свыше — пересчёт на ТФ ~×5);
    - A не длиннейшая по времени из всех 7; D не кратчайшая по времени и по цене;
    - TG ≤ t(D)+t(E)+t(F) и цена G ≤ ~161.8% E;
    - время 2009 Q&A: соседние отношения в (61.8%, 161.8%), максимум одно исключение;
    - время 2022 Q&A: разница времени соседних ног 0–15% (оба стандарта фиксируются раздельно);
    - цена: соседние ноги обычно ретестируют >61.8% предыдущей; форма Bow-Tie/Diamond.
    """
    if len(legs) < 7:
        return []
    seg = legs[-7:]
    for i in range(6):
        if seg[i].direction == seg[i + 1].direction:
            return []

    total_comp = sum(w.complexity for w in seg)
    if total_comp > 55:
        return []

    times = [w.time_units for w in seg]
    prices = [w.abs_log2 for w in seg]
    if times[0] >= max(times[1:]) and times.count(times[0]) == 1:
        return []  # A не длиннейшая по времени из всех 7
    if times[3] <= min(times[:3] + times[4:]) and times.count(times[3]) == 1:
        return []  # D не кратчайшая по времени
    if prices[3] <= min(prices[:3] + prices[4:]) and prices.count(prices[3]) == 1:
        return []  # D не кратчайшая по цене
    if times[6] > times[3] + times[4] + times[5]:
        return []
    if prices[6] > 1.618 * prices[4] + 1e-9:
        return []  # цена G ≤ ~161.8% E

    ratios_t = [min(times[i], times[i + 1]) / max(times[i], times[i + 1]) for i in range(6)]
    bad_09 = sum(1 for r in ratios_t if r <= 0.618 + 1e-9)
    pass_2009 = bad_09 <= 1
    diffs_22 = [1.0 - r for r in ratios_t]
    pass_2022 = all(d <= 0.15 + 1e-9 for d in diffs_22)
    if not (pass_2009 or pass_2022):
        return []

    price_retr = [prices[i + 1] / max(prices[i], 1e-9) for i in range(6)]
    price_retr_count = sum(1 for r in price_retr if r > 0.618 - 1e-9)
    # Price: соседние ноги обычно ретестируют >61.8% предыдущей; как в примере OptiNod допускается
    # максимум одна короткая нога-исключение (f = 51.1% в разборе BTC 2024), иначе это не диаметрик.
    if price_retr_count < 5:
        return []

    first_half = (prices[0] + prices[1]) / 2.0
    mid_d = prices[3]
    second_half = (prices[5] + prices[6]) / 2.0
    if mid_d > first_half and mid_d > second_half:
        shape = "Bow-Tie (расширение a–d → сжатие к g)"
    elif mid_d < first_half and mid_d < second_half:
        shape = "Diamond (сжатие a–d → расширение к g)"
    else:
        shape = "частичная форма (7 ног; расширение/сжатие выражено не полностью)"

    d = seg[0].direction
    letters = ["A", "B", "C", "D", "E", "F", "G"]
    labels = [(w.end_unit, w.end_price, ch) for w, ch in zip(seg, letters)]
    line_df = TrendlineSpec("D-F", seg[3].end_unit, seg[3].end_price, seg[3].end_log2, seg[5].end_unit, seg[5].end_price, seg[5].end_log2)
    target = from_log2(seg[6].end_log2 - d * max(seg[4].abs_log2, seg[5].abs_log2))

    notes = [
        f"7 ног без X; сложность {total_comp} ≤ 55 моноволн; A не длиннейшая по времени, D не кратчайшая по времени и цене.",
        f"Время (2009 Q&A, соседние в (61.8%,161.8%), ≤1 исключение): {'pass' if pass_2009 else 'fail'} (исключений {bad_09}); "
        f"2022 Q&A (разница 0–15%): {'pass' if pass_2022 else 'fail'}; стандарты не заменяют друг друга.",
        f"Цена: ретейсмент >61.8% у {price_retr_count} из 6 соседних пар (нужно ≥5: допускается одна короткая нога-исключение); G/E={prices[6] / max(prices[4], 1e-9) * 100:.1f}% ≤161.8%; "
        f"t(G)={times[6]} ≤ t(D)+t(E)+t(F)={times[3] + times[4] + times[5]}.",
        f"Форма: {shape}. Структура :3; не может быть волнами 1,3,5 трендового импульса или wave c плоскости/зигзага.",
        "После G (шаг 1): ход больше и быстрее любой однонаправленной ноги внутри G; (шаг 2) если также больше и быстрее B, D и F — диаметрик завершил ногу старшего паттерна, иначе возможна X-волна.",
    ]
    return [
        PatternMatch(
            name_ru="Диаметрик (7 волн A-B-C-D-E-F-G)",
            code="DIAMETRIC",
            subtype=shape,
            direction=d,
            expected_next_dir=-d,
            score=84.0 + (3.0 if (pass_2009 and pass_2022) else 0.0),
            labels=labels,
            invalidation_price=seg[6].end_price,
            projected_target=target,
            confirmation_line=line_df,
            is_final_leg=True,
            notes_ru=notes,
        )
    ]


def _check_symmetrical_9(legs: List[Monowave]) -> List[PatternMatch]:
    """
    Симметрик (Q&A, QOW 4029): 9 чередующихся ног A–I без X.
    - Однонаправленные ноги (A,C,E,G,I и B,D,F,H) различаются по цене И времени на 0–10%;
    - E не кратчайшая по цене и времени; цена I ≤ ~161.8% G; t(I) ≤ t(F)+t(G)+t(H);
    - сложность ≤257 моноволн на дневном (свыше — пересчёт на ТФ ~×5; порог помечается, не отбрасывается).
    """
    if len(legs) < 9:
        return []
    seg = legs[-9:]
    for i in range(8):
        if seg[i].direction == seg[i + 1].direction:
            return []

    prices = [w.abs_log2 for w in seg]
    times = [w.time_units for w in seg]
    if prices[4] <= min(prices) and prices.count(prices[4]) == 1:
        return []
    if times[4] <= min(times) and times.count(times[4]) == 1:
        return []
    if prices[8] > 1.618 * prices[6] + 1e-9:
        return []
    if times[8] > times[5] + times[6] + times[7]:
        return []

    def _within_10(vals: Sequence[float]) -> bool:
        lo, hi = min(vals), max(vals)
        return lo > 0 and hi <= 1.10 * lo + 1e-9

    odd_p = [prices[i] for i in (0, 2, 4, 6, 8)]
    even_p = [prices[i] for i in (1, 3, 5, 7)]
    odd_t = [times[i] for i in (0, 2, 4, 6, 8)]
    even_t = [times[i] for i in (1, 3, 5, 7)]
    if not (_within_10(odd_p) and _within_10(even_p) and _within_10(odd_t) and _within_10(even_t)):
        return []

    total_comp = sum(w.complexity for w in seg)
    comp_note = (
        f"сложность {total_comp} моноволн ≤ 257 (дневной порог)"
        if total_comp <= 257
        else f"сложность {total_comp} > 257 моноволн: пересчитать на ТФ ~×5 (не жёсткий отказ)"
    )
    d = seg[0].direction
    letters = ["A", "B", "C", "D", "E", "F", "G", "H", "I"]
    labels = [(w.end_unit, w.end_price, ch) for w, ch in zip(seg, letters)]
    line_fh = TrendlineSpec("F-H", seg[5].end_unit, seg[5].end_price, seg[5].end_log2, seg[7].end_unit, seg[7].end_price, seg[7].end_log2)
    net_tilt = "восходящий уклон" if seg[-1].end_price > seg[0].start_price else "нисходящий уклон"
    target = from_log2(seg[8].end_log2 - d * max(odd_p) * 1.5)

    return [
        PatternMatch(
            name_ru="Симметрик (9 волн A–I)",
            code="SYMMETRICAL",
            subtype=f"Наклонный канал ({net_tilt})",
            direction=d,
            expected_next_dir=-d,
            score=86.0,
            labels=labels,
            invalidation_price=seg[8].end_price,
            projected_target=target,
            confirmation_line=line_fh,
            is_final_leg=True,
            notes_ru=[
                f"9 ног без X; однонаправленные ноги различаются на 0–10% по цене и времени: A/C/E/G/I цена {min(odd_p):.4f}–{max(odd_p):.4f}, "
                f"B/D/F/H цена {min(even_p):.4f}–{max(even_p):.4f} (лог-амплитуды).",
                f"E не кратчайшая по цене и времени; цена I/G={prices[8] / max(prices[6], 1e-9) * 100:.1f}% ≤161.8%; "
                f"t(I)={times[8]} ≤ t(F)+t(G)+t(H)={times[5] + times[6] + times[7]}; {comp_note}.",
                f"Наклонный канал ({net_tilt}); фибоначчи в симметрике — информационно, не правило; пробой линии F–H запускает выход из канала.",
            ],
        )
    ]


# ---------------------------------------------------------------------
# Сложные коррекции W–X–Y и W–X–Y–X–Z (MEW + ревизия X-волн 2020 Q&A)
# ---------------------------------------------------------------------

def _x_wave_check(prior: Monowave, x: Monowave) -> Dict[str, Any]:
    """X-волна относительно непосредственно предшествующей коррекции (2020 Q&A + книга)."""
    t_units_prior = max(1, int(prior.time_units))
    c_prior = max(1, int(prior.complexity or 1))
    c_x = max(1, int(x.complexity or 1))
    p_ratio = x.abs_log2 / max(prior.abs_log2, 1e-9)
    limits_ok = (
        x.time_units <= t_units_prior
        and c_x <= c_prior
        and p_ratio <= 1.618 + 1e-9
    )
    if p_ratio < 0.618 - 1e-9:
        xtype = "small"
    elif p_ratio > 1.0 + 1e-9:
        xtype = "large"
    else:
        xtype = "none"  # 61.8%–100%: по книге комплексной коррекции нет
    return {
        "ok": bool(limits_ok and xtype != "none"),
        "limits_ok": bool(limits_ok),
        "type": xtype,
        "timeRatio": x.time_units / float(t_units_prior),
        "monowaveRatio": c_x / float(c_prior),
        "priceRatio": p_ratio,
    }


def _check_combination(legs: List[Monowave]) -> List[PatternMatch]:
    """
    Сложные коррекции: W–X–Y (2 коррекции) и W–X–Y–X–Z (3 коррекции).
    W, Y, Z — стандартные коррекции (:3), X — коррекция-связка; 2020 Q&A:
    время X ≤ времени непосредственно предшествующей коррекции, число моноволн X ≤ её числа моноволн,
    цена X ≤ 161.8% её диапазона. Малая X: ретейсмент <61.8% W; большая X: >100% W (2020; книга — ≥161.8%).
    """
    if len(legs) < 3:
        return []
    out: List[PatternMatch] = []
    variants = (
        (3, ("W", "X", "Y"), "W–X–Y (double)"),
        (5, ("W", "X", "Y", "X", "Z"), "W–X–Y–X–Z (triple)"),
    )
    for n_legs, letters, name in variants:
        if len(legs) < n_legs:
            continue
        seg = legs[-n_legs:]
        if any(seg[i].direction == seg[i + 1].direction for i in range(n_legs - 1)):
            continue
        d = seg[0].direction
        if any(seg[i].direction != (d if i % 2 == 0 else -d) for i in range(n_legs)):
            continue
        # W, Y, Z — стандартные коррекции (минимум 3 моноволны внутри компактированной ноги):
        # одиночная моноволна не может быть коррекцией и не должна матчиться как W/X/Y.
        if any(int(seg[i].complexity or 1) < 3 for i in range(0, n_legs, 2)):
            continue
        # W, Y, Z — коррекции одной степени: Rule of Similarity & Balance (>=1/3 по цене или времени).
        # X — связка более низкой степени, поэтому с ней сравниваются только лимиты 2020 Q&A.
        if not all(check_similarity_and_balance(seg[i], seg[i + 2]) for i in range(0, n_legs - 2, 2)):
            continue
        x_checks: List[Tuple[str, str, Dict[str, Any]]] = []
        ok = True
        for k in range(1, n_legs - 1, 2):
            chk = _x_wave_check(seg[k - 1], seg[k])
            x_checks.append((letters[k - 1], letters[k + 1], chk))
            if not chk["ok"]:
                ok = False
        if not ok:
            continue

        c0, c1 = seg[-3], seg[-2]
        line_0b = TrendlineSpec("0-B", c0.start_unit, c0.start_price, c0.start_log2, c1.end_unit, c1.end_price, c1.end_log2)
        labels = [(w.end_unit, w.end_price, ch) for w, ch in zip(seg, letters)]
        types = [chk["type"] for _, _, chk in x_checks]
        xtype = "малая X (<61.8%)" if all(t == "small" for t in types) else "смешанные X" if len(set(types)) > 1 else "большая X (2020: >100% и ≤161.8%; книга: ≥161.8%)"
        x_txt = "; ".join(
            f"X({left}–{right}): цена {chk['priceRatio'] * 100:.1f}% {left}, время {chk['timeRatio'] * 100:.0f}%, моноволн {chk['monowaveRatio'] * 100:.0f}%"
            for left, right, chk in x_checks
        )
        notes = [
            f"{name}: 3 чередующиеся ноги для W–X–Y и 5 для W–X–Y–X–Z; X — коррекция-связка, W/Y/Z должны быть стандартными коррекциями (:3) — подструктура в свингах не проверяется.",
            f"2020 Q&A лимиты X (время ≤, моноволн ≤, цена ≤161.8% непосредственно предшествующей коррекции): выполнены. {x_txt}.",
            "Не любой ABC: X меньше 61.8% W (малая X) или больше 100% W (большая X, 2020); диапазон 61.8–100% — комплексной коррекции нет. "
            "Книга: большая X ≥161.8% — расхождение с 2020 фиксируется.",
            "W, Y (и Z) — стандартные коррекции одной степени (Similarity & Balance ≥1/3 по цене или времени); треугольник всегда последний и только contracting; подтверждение — через терминальную стандартную коррекцию (последние 3 ноги).",
        ]
        target = seg[-3].start_price  # полный ретейсмент терминальной коррекции (Y/Z)
        out.append(
            PatternMatch(
                name_ru=f"Сложная коррекция {letters[0]}–{letters[1]}–{letters[2]}" + ("–X–Z" if n_legs == 5 else ""),
                code="COMBINATION",
                subtype=f"{name} · {xtype}",
                direction=seg[-1].direction,
                expected_next_dir=-seg[-1].direction,
                score=77.0 + (2.0 if n_legs == 5 else 0.0),
                labels=labels,
                invalidation_price=seg[-1].end_price,
                projected_target=target,
                confirmation_line=line_0b,
                is_final_leg=True,
                notes_ru=notes,
            )
        )
    return out


# =====================================================================
# ПОСТ-КОНСТРУКТИВНЫЕ ПРАВИЛА ПОДТВЕРЖДЕНИЯ (TYPE 1, TYPE 2, 5TH EXT)
# =====================================================================

def _detect_type1_and_type2_confirmations(
    swings: List[Monowave],
    monos: List[Monowave],
    chart: Optional[WaveChart] = None,
    bars: Optional[Sequence[Any]] = None,
) -> Tuple[int, str, int, str]:
    """
    Проверяет:
    - Type 1 Confirmation (MEW гл. 6, 10): двухстадийное подтверждение предыдущего паттерна
      по закрытым свечам после его финального пивота (импульс, плоскость/зигзаг, треугольник,
      терминал). Без свечей используется прежняя проверка по свингу.
    - Type 2 Confirmation (QOW 1109): последняя волна превысила крупнейший контртрендовый откат (yardstick)
      предшествующей коррекционной структуры одновременно ПО ЦЕНЕ и ПО СКОРОСТИ!
    """
    t1_dir, t1_note = 0, ""
    t2_dir, t2_note = 0, ""
    t1_is_expanding = False
    period_sec = int(getattr(chart, "period_sec", 0) or 0) if chart is not None else 0

    if len(swings) >= 6:
        prev_swings = swings[:-1]
        cur_leg = swings[-1]
        prev_candidates = (
            _check_impulses_5(prev_swings)
            + _check_triangles_5(prev_swings)
            + _check_diametric_7(prev_swings)
            + _check_symmetrical_9(prev_swings)
            + _check_zigzag_or_flat_3(prev_swings)
            + _check_combination(prev_swings)
        )
        prev_candidates.sort(key=lambda m: m.score, reverse=True)
        for cand in prev_candidates:
            t1_is_expanding = "Expanding" in cand.name_ru or "Expanding" in cand.subtype
            kind = pattern_kind(cand)
            if bars and period_sec and kind:
                needed = _CONFIRM_KIND.get(kind, 0)
                if not needed or len(prev_swings) < needed:
                    continue
                res = evaluate_confirmation(cand, prev_swings[-needed:], bars, period_sec)
                if res["status"] in ("pass", "watch") and res["stage"] >= 1:
                    t1_dir = res["direction"] or cand.expected_next_dir
                    stage_txt = "Стадия 2" if res["status"] == "pass" else "Стадия 1"
                    t1_note = f"Type 1 ({stage_txt}): «{cand.name_ru}» — {res['detail']}."
                    break
                continue
            # Фолбэк без свечей: прежняя проверка по текущему свингу.
            if cand.confirmation_line and cur_leg.direction == cand.expected_next_dir:
                final_prior_leg = prev_swings[-1]
                line_val = cand.confirmation_line.price_at(cur_leg.end_unit)
                broke_line = (cur_leg.direction == 1 and cur_leg.end_price > line_val) or (
                    cur_leg.direction == -1 and cur_leg.end_price < line_val
                )
                if broke_line and cur_leg.time_units <= final_prior_leg.time_units:
                    stage2 = cur_leg.abs_log2 >= 0.98 * final_prior_leg.abs_log2
                    t1_dir = cur_leg.direction
                    stage_txt = "Стадия 2 (100% перекрытие финальной волны!)" if stage2 else "Стадия 1 (быстрый пробой трендовой линии)"
                    t1_note = f"Type 1 ({stage_txt}): подтверждено завершение «{cand.name_ru}» пробоем линии {cand.confirmation_line.name}."
                    break

    # Type 2 (Yardstick) по последним 8..14 моноволнам — СТРОГО ЗАПРЕЩЁН при расширяющихся структурах (QOW #1109!)
    if len(monos) >= 9 and not t1_is_expanding:
        cur = monos[-1]
        window = monos[-9:-1]
        same_dir_prior = [w for w in window if w.direction == cur.direction]
        opp_dir_prior = [w for w in window if w.direction != cur.direction]
        if same_dir_prior and opp_dir_prior:
            yardstick_log = max(w.abs_log2 for w in same_dir_prior)
            yardstick_speed = max(w.speed_log2 for w in same_dir_prior)
            # Проверяем отсутствие расширяющегося уклона в ОБЕ стороны (WARNING Нили в QOW #1109!)
            exp_same = len(same_dir_prior) >= 2 and same_dir_prior[-1].abs_log2 > 1.20 * same_dir_prior[0].abs_log2
            exp_opp = len(opp_dir_prior) >= 2 and opp_dir_prior[-1].abs_log2 > 1.20 * opp_dir_prior[0].abs_log2
            if not (exp_same or exp_opp) and cur.abs_log2 > yardstick_log * 1.10 and cur.speed_log2 > yardstick_speed * 1.12:
                t2_dir = cur.direction
                t2_note = (
                    f"Type 2 (Эталон степени): текущая волна превысила крупнейший внутренний откат "
                    f"по амплитуде ({cur.abs_price:.2f}) и векторной скорости — старт нового свинга."
                )

    return t1_dir, t1_note, t2_dir, t2_note


def analyze_neowave(
    chart: WaveChart,
    tick_size: float = 0.01,
    bars: Optional[Sequence[Any]] = None,
) -> NEoWaveReport:
    """Полный анализ одного WaveChart по системе NEoWave Гленна Нили."""
    monos = chart.monowaves
    swings = chart.swings

    if len(monos) < 5 or len(swings) < 3:
        return NEoWaveReport(
            timeframe=chart.timeframe,
            monowave_count=len(monos),
            psych_trend_dir=1,
            psych_trend_reason="Недостаточно данных для выделения моноволн",
            extended_wave_idx=0,
            predictability_phase="MIDDLE_REVERSE_LOGIC",
            phase_label_ru="Недостаточно истории",
            competing_valid_counts=0,
            primary_pattern=None,
            all_candidates=[],
            type1_confirmed_dir=0,
            type2_confirmed_dir=0,
            type1_note="",
            type2_note="",
        )

    # Шаг 4 Нили: Поиск самой крупной и быстрой волны (Extended Wave of the MAIN Trend)
    # Оцениваем комбинацию масштаба и векторной скорости (Price/Time)
    best_w = max(swings, key=lambda w: w.abs_log2 * (w.speed_log2 ** 0.5))
    # Дополнительно сравниваем суммарную среднюю скорость бычьих и медвежьих моноволн в окне
    up_monos = [m for m in monos if m.direction == 1]
    dn_monos = [m for m in monos if m.direction == -1]
    avg_up_speed = sum(m.abs_log2 for m in up_monos) / max(1, sum(m.time_units for m in up_monos))
    avg_dn_speed = sum(m.abs_log2 for m in dn_monos) / max(1, sum(m.time_units for m in dn_monos))

    psych_dir = best_w.direction
    if avg_up_speed > avg_dn_speed * 1.25:
        psych_dir = 1
    elif avg_dn_speed > avg_up_speed * 1.25:
        psych_dir = -1

    psych_reason = (
        f"Быстрее движутся {'растущие' if psych_dir == 1 else 'падающие'} волны "
        f"(крупнейший быстрый импульс {'вверх' if best_w.direction == 1 else 'вниз'}: "
        f"{best_w.abs_price:.2f} за {best_w.time_units} ед. вр.)"
    )

    # Собираем все валидные паттерны на текущем срезе свингов
    candidates: List[PatternMatch] = []
    candidates.extend(_check_symmetrical_9(swings))
    candidates.extend(_check_diametric_7(swings))
    candidates.extend(_check_impulses_5(swings))
    candidates.extend(_check_triangles_5(swings))
    candidates.extend(_check_zigzag_or_flat_3(swings))
    candidates.extend(_check_combination(swings))
    candidates.sort(key=lambda m: m.score, reverse=True)

    t1_dir, t1_note, t2_dir, t2_note = _detect_type1_and_type2_confirmations(swings, monos, chart, bars)

    # Проверка алгоритма QOW #108 для 5th Extension (уровень разворота по крупнейшему внутреннему откату + 1 тик)
    fifth_rev_level: Optional[float] = None
    primary = candidates[0] if candidates else None
    if (
        primary
        and primary.code in ("IMPULSE", "TERMINAL")
        and ("5-е" in primary.subtype or "5th-Extension" in primary.subtype or "5th Extension" in primary.subtype)
        and "Failure" not in primary.subtype
    ):
        last_swing = swings[-1]
        inside_monos = [m for m in monos if m.start_unit >= last_swing.start_unit and m.direction != last_swing.direction]
        if inside_monos:
            max_pullback = max(m.abs_price for m in inside_monos)
            if last_swing.direction == 1:
                fifth_rev_level = round(last_swing.end_price - max_pullback - tick_size, 2)
            else:
                fifth_rev_level = round(last_swing.end_price + max_pullback + tick_size, 2)

    # Определение фазы предсказуемости и Rule of Reverse Logic
    # Если одновременно подходят >= 3 разнонаправленных сценария и нет Type 1 / Type 2 пробоя -> СРЕДИНА ПАТТЕРНА!
    bull_cands = [c for c in candidates if c.expected_next_dir == 1]
    bear_cands = [c for c in candidates if c.expected_next_dir == -1]
    has_conflict = bool(bull_cands and bear_cands)

    if t1_dir != 0 or (primary and primary.score >= 85.0 and not has_conflict):
        phase = "SPECIFIC"
        phase_ru = "Высокая ясность (финал паттерна / подтверждение Type 1)"
    elif len(candidates) >= 3 and has_conflict and t1_dir == 0 and t2_dir == 0:
        phase = "MIDDLE_REVERSE_LOGIC"
        phase_ru = "Средняя фаза (Reverse Logic: середина коррекции, риск снижен вдвое)"
    elif t2_dir != 0 or primary is not None:
        phase = "GENERAL"
        phase_ru = "Рабочая трендовая/коррекционная фаза (управление через канал потока)"
    else:
        # Проверяем, не зажата ли цена в узкой середине диапазона последних свингов
        recent_hi = max(m.end_price for m in monos[-12:])
        recent_lo = min(m.end_price for m in monos[-12:])
        cur_p = monos[-1].end_price
        pos = (cur_p - recent_lo) / max(recent_hi - recent_lo, 1e-9)
        if 0.35 <= pos <= 0.65:
            phase = "MIDDLE_REVERSE_LOGIC"
            phase_ru = "Средняя фаза (центр диапазона, завершённой фигуры нет)"
        else:
            phase = "GENERAL"
            phase_ru = "Общепредсказуемая фаза потока"

    return NEoWaveReport(
        timeframe=chart.timeframe,
        monowave_count=len(monos),
        psych_trend_dir=psych_dir,
        psych_trend_reason=psych_reason,
        extended_wave_idx=best_w.index,
        predictability_phase=phase,
        phase_label_ru=phase_ru,
        competing_valid_counts=len(candidates),
        primary_pattern=primary,
        all_candidates=candidates,
        type1_confirmed_dir=t1_dir,
        type2_confirmed_dir=t2_dir,
        type1_note=t1_note,
        type2_note=t2_note,
        fifth_ext_reversal_level=fifth_rev_level,
    )
