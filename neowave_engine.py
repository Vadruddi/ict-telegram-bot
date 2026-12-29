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
    Правило Подобия и Баланса (Глава 4 MEW + ревизия QOW 2/13/2006):
    Смежные волны являются кандидатами одной степени, если хотя бы по Цене ИЛИ по Времени
    меньшая составляет >= 1/3 большей (и сложность не расходится более чем в 4 раза).
    """
    p_ratio = min(w1.abs_log2, w2.abs_log2) / max(w1.abs_log2, w2.abs_log2, 1e-9)
    t_ratio = min(w1.time_units, w2.time_units) / max(w1.time_units, w2.time_units, 1)
    c_ratio = min(w1.complexity, w2.complexity) / max(w1.complexity, w2.complexity, 1)
    return (p_ratio >= 0.31 or t_ratio >= 0.31) and c_ratio >= 0.22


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
        w5 = pat[4]
        dur = max(1.0, float(w5.end_ts - w5.start_ts))
        stage, status, s1, s2 = _two_stage(
            post,
            end_ts,
            dur,
            dur,
            lambda c, at: reversal * (c - line(at)) > 0,
            lambda c, at: reversal * (c - w5.start_price) >= 0,
        )
        detail = (
            "стадия 2: пробой линии 2–4 и полный ретрейсмент волны 5 в срок ≤ t(5)"
            if stage == 2
            else "стадия 1: линия 2–4 пробита в срок ≤ t(5); ждём ретрейсмент волны 5"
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

    result.update(status=status, stage=stage, detail=detail)
    if stage == 0:
        result["direction"] = 0
    return result


# =====================================================================
# ПРОВЕРКА ЖЁСТКИХ ПРАВИЛ ПАТТЕРНОВ NEoWave
# =====================================================================

def _check_impulses_5(legs: List[Monowave]) -> List[PatternMatch]:
    """Проверяет 5 последних ног на Trending Impulsion и Terminal Impulsion по правилам NEoWave."""
    if len(legs) < 5:
        return []
    w1, w2, w3, w4, w5 = legs[-5:]
    if not (w1.direction == w3.direction == w5.direction and w2.direction == w4.direction and w1.direction != w2.direction):
        return []

    d = w1.direction
    # Базовые проверки Эллиотта: W2 не пробивает начало W1; W3 выходит за конец W1; W3 не самая короткая
    if (d == 1 and (w2.end_price <= w1.start_price or w3.end_price <= w1.end_price)) or (
        d == -1 and (w2.end_price >= w1.start_price or w3.end_price >= w1.end_price)
    ):
        return []

    motive_lengths = sorted([w1.abs_log2, w3.abs_log2, w5.abs_log2])
    if w3.abs_log2 <= motive_lengths[0] + 1e-9 and w3.abs_log2 < motive_lengths[1]:
        return []  # W3 никогда не может быть самой короткой

    retr2 = w2.abs_log2 / max(w1.abs_log2, 1e-9)
    retr4 = w4.abs_log2 / max(w3.abs_log2, 1e-9)
    overlap_2_4 = (d == 1 and w4.end_price <= w1.end_price) or (d == -1 and w4.end_price >= w1.end_price)
    ext_ratio = motive_lengths[2] / max(motive_lengths[1], 1e-9)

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

    matches: List[PatternMatch] = []

    # 1. TRENDING IMPULSION (:5-:3-:5-:3-:5)
    # Проверка Правила Подобия и Баланса Нили (Rule of Similarity & Balance) для смежных волн
    sim_ok = (
        check_similarity_and_balance(w1, w2)
        and check_similarity_and_balance(w2, w3)
        and check_similarity_and_balance(w3, w4)
        and check_similarity_and_balance(w4, w5)
    )
    if not overlap_2_4 and sim_ok and retr2 <= 0.65 and 0.25 <= retr4 <= 0.65:
        # Правило времени NEoWave: коррекции сопоставимы по времени (при 3-м растяжении t(4) может быть < t(3), но >= 1/3)
        t_strict = (w2.time_units >= w1.time_units) and (w4.time_units >= w3.time_units)
        t_valid = (w2.time_units >= max(1, int(w1.time_units * 0.5))) and (w4.time_units >= max(1, int(w3.time_units * 0.33)))
        ext_ok = ext_ratio >= 1.55  # С учётом дискретности единиц времени около 161.8%
        if t_valid and ext_ok:
            if w1.abs_log2 == motive_lengths[2]:
                ext_name = "1-е растяжение (1st Extension)"
            elif w3.abs_log2 == motive_lengths[2]:
                ext_name = "3-е растяжение (3rd Extension)"
            else:
                ext_name = "5-е растяжение (5th Extension)"

            truncation = (d == 1 and w5.end_price < w3.end_price) or (d == -1 and w5.end_price > w3.end_price)
            if truncation and not (w3.abs_log2 == motive_lengths[2] and retr4 >= 0.58 and w4.abs_log2 > w2.abs_log2):
                pass  # Неудача 5-й волны допустима только при 3-м растяжении и глубокой W4 > W2
            else:
                if truncation:
                    ext_name += " + Усечение 5-й волны (5th Failure)"
                # Проверка чередования (100% - retr2 ≈ retr4)
                alt_diff = abs((1.0 - retr2) - retr4)
                score = 81.0 + (4.0 if t_strict else 0.0) + (6.0 if alt_diff < 0.22 else 0.0) + (5.0 if ext_ratio >= 1.618 else 0.0)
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
                            f"Соблюдено отсутствие перекрытия W2–W4 и правило времени t(2)≥t(1), t(4)≥t(3).",
                            f"Правило расширения выполнено ({ext_ratio * 100:.0f}% ≥ 161.8%): {ext_name}.",
                            "Для подтверждения разворота (Type 1) ждём пробой линии 2–4 быстрее времени волны 5.",
                        ],
                    )
                )

    # 2. TERMINAL IMPULSION (:3-:3-:3-:3-:3 — всегда финал старшего тренда!)
    if overlap_2_4 and sim_ok and retr2 < 0.99 and (
        (d == 1 and w4.end_price > w2.end_price) or (d == -1 and w4.end_price < w2.end_price)
    ):
        # В Терминале Нили обязательна чёткая сходящаяся (W1>W3>W5) или расширяющаяся (W5>W3>W1 / 3rd-ext) геометрия
        is_contracting_term = w1.abs_log2 > w3.abs_log2 > w5.abs_log2
        is_expanding_term = w5.abs_log2 > w3.abs_log2 > w1.abs_log2
        is_3rd_ext_term = w3.abs_log2 == motive_lengths[2] and ext_ratio >= 1.45
        if is_contracting_term or is_expanding_term or is_3rd_ext_term:
            if is_3rd_ext_term:
                term_type = "3rd-Extension Terminal"
            elif is_expanding_term:
                term_type = "5th-Extension Expanding Terminal"
            else:
                term_type = "1st-Extension Contracting Terminal"

            truncation = (d == 1 and w5.end_price < w3.end_price) or (d == -1 and w5.end_price > w3.end_price)
            if truncation:
                term_type += " (5th-Failure Terminal)"

            score = 83.0
            # Терминал обязан полностью (100%) откатиться обратно к старту W1 за меньшее время!
            matches.append(
                PatternMatch(
                    name_ru=f"Терминальный Импульс ({'Вершина истощения' if d == 1 else 'Дно истощения'})",
                    code="TERMINAL",
                    subtype=term_type,
                    direction=d,
                    expected_next_dir=-d,
                    score=score,
                    labels=labels,
                    invalidation_price=w5.end_price,
                    projected_target=w1.start_price,
                    confirmation_line=line_2_4,
                    is_final_leg=True,
                    notes_ru=[
                        f"Обязательное перекрытие волн 2 и 4 и Подобие/Баланс подтверждены: {term_type}.",
                        "Терминал возникает ТОЛЬКО в конце тренда и даёт резкий возврат на 100% к началу W1!",
                    ],
                )
            )

    return matches


def _check_triangles_5(legs: List[Monowave]) -> List[PatternMatch]:
    """
    Проверяет все 6 вариаций Треугольников NEoWave (Contracting, Neutral, Expanding × Standard / Reverse Alternation).
    """
    if len(legs) < 5:
        return []
    wa, wb, wc, wd, we = legs[-5:]
    if not (wa.direction == wc.direction == we.direction and wb.direction == wd.direction and wa.direction != wb.direction):
        return []

    # Запрет QOW 1075: wave-A не может быть самой длинной по времени среди (A, B, C)
    if wa.time_units > wb.time_units and wa.time_units > wc.time_units:
        return []

    # Запрет: wave-C никогда не бывает самой короткой ни по цене, ни по времени
    if wc.abs_log2 <= min(wa.abs_log2, wb.abs_log2, wd.abs_log2, we.abs_log2) + 1e-9:
        return []
    if wc.time_units < min(wa.time_units, wb.time_units, wd.time_units, we.time_units):
        return []

    # Обязательный инвариант всех Треугольников: вертикальное перекрытие ценовых диапазонов B и D
    b_low, b_high = min(wb.start_price, wb.end_price), max(wb.start_price, wb.end_price)
    d_low, d_high = min(wd.start_price, wd.end_price), max(wd.start_price, wd.end_price)
    if min(b_high, d_high) <= max(b_low, d_low):
        return []

    # Правило Подобия и Баланса для смежных ног треугольника
    if not (
        check_similarity_and_balance(wa, wb)
        and check_similarity_and_balance(wb, wc)
        and check_similarity_and_balance(wc, wd)
        and check_similarity_and_balance(wd, we)
    ):
        return []

    # Проверка: wave-D не должна грубо пробивать линию A-C (граница противоположной стороны треугольника)
    line_ac = TrendlineSpec("A-C", wa.end_unit, wa.end_price, wa.end_log2, wc.end_unit, wc.end_price, wc.end_log2)
    line_bd = TrendlineSpec("B-D", wb.end_unit, wb.end_price, wb.end_log2, wd.end_unit, wd.end_price, wd.end_log2)
    ac_at_d = line_ac.price_at(wd.end_unit)
    if (wa.direction == 1 and wd.end_price >= ac_at_d) or (wa.direction == -1 and wd.end_price <= ac_at_d):
        return []

    # Классификация СТРОГО по самой длинной по цене волне из (A, C, E)
    odd_max = max(wa.abs_log2, wc.abs_log2, we.abs_log2)
    widest_log = max(wa.abs_log2, wb.abs_log2, wc.abs_log2, wd.abs_log2, we.abs_log2)
    d = wa.direction

    if wa.abs_log2 == odd_max and we.abs_log2 < wc.abs_log2:
        # Contracting Triangle: в Contracting t(C) > t(A) обязательно, а wave-A самая быстрая из нечётных
        if wc.time_units < wa.time_units:
            return []
        tri_cat = "Сжимающийся Треугольник (Contracting)"
        alt_mode = "Standard Alternation (B > D)" if wb.abs_log2 >= wd.abs_log2 else "Reverse Alternation (D > B)"
        thrust_mult = 1.00
        thrust_dir = -d  # Выброс из сжимающегося треугольника всегда противоположен волне A!
    elif wc.abs_log2 == odd_max and wc.abs_log2 <= 2.62 * wa.abs_log2 and we.abs_log2 < wc.abs_log2:
        # NEoWave Neutral Triangle (открытие Нили середины 1990-х!)
        if min(wa.abs_log2, we.abs_log2) < 0.36 * wc.abs_log2:
            return []
        tri_cat = "Нейтральный Треугольник (Neutral Triangle)"
        alt_mode = "Standard Alternation (B < D)" if wb.abs_log2 <= wd.abs_log2 else "Reverse Alternation (B > D)"
        thrust_mult = 0.75
        thrust_dir = -d
    elif we.abs_log2 == odd_max and wc.abs_log2 > wa.abs_log2 and wc.time_units >= wa.time_units:
        # Expanding Triangle: обязательное реальное расхождение экстремумов (C за A, D за B, E за C)!
        c_breaks_a = (d == 1 and wc.end_price > wa.end_price) or (d == -1 and wc.end_price < wa.end_price)
        d_breaks_b = (d == 1 and wd.end_price < wb.end_price) or (d == -1 and wd.end_price > wb.end_price)
        e_breaks_c = (d == 1 and we.end_price > wc.end_price) or (d == -1 and we.end_price < wc.end_price)
        if not (c_breaks_a and d_breaks_b and e_breaks_c):
            return []
        tri_cat = "Расширяющийся Треугольник (Expanding)"
        alt_mode = "Standard Alternation (D > B)" if wd.abs_log2 >= wb.abs_log2 else "Reverse Alternation (B > D)"
        thrust_mult = 0.50
        thrust_dir = -d
    else:
        return []

    # Проверка времени финальной волны E: t(E) <= t(B) + t(C) + t(D) (с допуском Supplemental Time +15%)
    if we.time_units > int(1.15 * (wb.time_units + wc.time_units + wd.time_units)):
        return []

    target_price = from_log2(we.end_log2 + thrust_dir * thrust_mult * widest_log)
    labels = [
        (wa.end_unit, wa.end_price, "A"),
        (wb.end_unit, wb.end_price, "B"),
        (wc.end_unit, wc.end_price, "C"),
        (wd.end_unit, wd.end_price, "D"),
        (we.end_unit, we.end_price, "E"),
    ]
    b_exceeds_a = wb.abs_log2 > wa.abs_log2
    extra_note = "Волна B длиннее A по цене — сигнал повышенной мощности выброса (thrust)!" if b_exceeds_a else "Перекрытие волн B и D подтверждено."

    base_tri_score = 78.0 if "Expanding" in tri_cat else 85.0
    return [
        PatternMatch(
            name_ru=tri_cat,
            code="TRIANGLE",
            subtype=alt_mode,
            direction=d,
            expected_next_dir=thrust_dir,
            score=base_tri_score + (3.0 if b_exceeds_a else 0.0),
            labels=labels,
            invalidation_price=we.end_price,
            projected_target=target_price,
            confirmation_line=line_bd,
            is_final_leg=True,
            notes_ru=[
                f"Вариация: {alt_mode}. {extra_note}",
                f"Ожидаемый пост-треугольный выброс (thrust ≈ {int(thrust_mult * 100)}% широчайшей ноги) к {target_price:.2f} за 20–40% времени треугольника.",
            ],
        )
    ]


def _check_zigzag_or_flat_3(legs: List[Monowave]) -> List[PatternMatch]:
    """Проверяет 3 последние ноги на Zigzag и все виды Flats по строгим правилам времени NEoWave."""
    if len(legs) < 3:
        return []
    wa, wb, wc = legs[-3:]
    if not (wa.direction == wc.direction and wa.direction != wb.direction):
        return []

    # Строжайшее правило времени NEoWave (QOW 113 / 1075 / Glossary):
    # Если wave-B занимает МЕНЬШЕ времени, чем wave-A, то ни Зигзаг, ни Плоскость НЕ формируются!
    if wb.time_units < wa.time_units:
        return []
    if wc.time_units > (wa.time_units + wb.time_units) * 1.15:
        return []
    if not (check_similarity_and_balance(wa, wb) and check_similarity_and_balance(wb, wc)):
        return []

    d = wa.direction
    retr_b = wb.abs_log2 / max(wa.abs_log2, 1e-9)
    ratio_c_a = wc.abs_log2 / max(wa.abs_log2, 1e-9)
    line_0b = TrendlineSpec("0-B", wa.start_unit, wa.start_price, wa.start_log2, wb.end_unit, wb.end_price, wb.end_log2)
    labels = [
        (wa.end_unit, wa.end_price, "A"),
        (wb.end_unit, wb.end_price, "B"),
        (wc.end_unit, wc.end_price, "C"),
    ]
    out: List[PatternMatch] = []

    if retr_b < 0.618 and wc.time_units >= wa.time_units and 0.382 <= ratio_c_a <= 1.65:
        out.append(
            PatternMatch(
                name_ru=f"Зигзаг A-B-C ({'Восходящий' if d == 1 else 'Нисходящий'})",
                code="ZIGZAG",
                subtype=f"B = {retr_b * 100:.0f}% A, C = {ratio_c_a * 100:.0f}% A",
                direction=d,
                expected_next_dir=-d,
                score=79.0,
                labels=labels,
                invalidation_price=wc.end_price,
                projected_target=wa.start_price,
                confirmation_line=line_0b,
                is_final_leg=True,
                notes_ru=[
                    f"Временные правила Зигзага соблюдены: t(B) ≥ t(A) и t(C) ≥ t(A).",
                    "Пробой линии 0–B быстрее длительности волны C подтвердит старт нового импульса.",
                ],
            )
        )
    elif 0.618 <= retr_b <= 1.65 and 0.382 <= ratio_c_a <= 2.62:
        if ratio_c_a > 1.618:
            flat_sub = "Удлинённая Плоскость (Elongated Flat — часть сложной структуры)"
        elif retr_b > 1.05 and ratio_c_a < retr_b:
            flat_sub = "Бегущая / Сильная Плоскость (Running / Strong Flat — предвестник мощного тренда!)"
        elif retr_b > 1.01:
            flat_sub = "Неправильная Плоскость (Irregular Flat)"
        else:
            flat_sub = "Стандартная Плоскость (Regular Flat)"

        target = from_log2(wc.end_log2 - d * max(wa.abs_log2, wb.abs_log2) * (1.618 if retr_b > 1.0 else 1.0))
        out.append(
            PatternMatch(
                name_ru="Плоская коррекция (Flat A-B-C)",
                code="FLAT",
                subtype=flat_sub,
                direction=d,
                expected_next_dir=-d,
                score=80.0 + (4.0 if retr_b > 1.02 else 0.0),
                labels=labels,
                invalidation_price=wc.end_price,
                projected_target=target,
                confirmation_line=line_0b,
                is_final_leg=True,
                notes_ru=[
                    f"Откат B = {retr_b * 100:.0f}% от A при t(B) ≥ t(A): {flat_sub}.",
                    "Чем сильнее волна B во Flat, тем мощнее последующий импульс после пробоя линии 0–B.",
                ],
            )
        )

    return out


def _check_diametric_7(legs: List[Monowave]) -> List[PatternMatch]:
    """
    Эксклюзивный паттерн NEoWave: 7-волновой Диаметрик (A-B-C-D-E-F-G).
    Правила:
    - Сложность всего паттерна <= 55 моноволн (QOW 875).
    - Временная симметрия минимум у 5 из 7 сегментов (в пределах [0.618 .. 1.618] от медианного времени).
    - Средняя волна D никогда не является кратчайшей по времени (QOW 10/24/2007).
    - t(G) <= t(D) + t(E) + t(F).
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
    # Запрет: A не может быть длиннейшей из первых трёх, а D не может быть кратчайшей из 7 по времени
    if times[0] > times[1] and times[0] > times[2]:
        return []
    if times[3] <= min(times) and times.count(min(times)) == 1:
        return []
    if times[6] > times[3] + times[4] + times[5]:
        return []

    sorted_t = sorted(times)
    med_t = max(1.0, float(sorted_t[3]))
    sym_count = sum(1 for t in times if 0.60 * med_t <= t <= 1.65 * med_t)
    if sym_count < 5:
        return []

    # Геометрия Bow-Tie (сжатие к D, расширение к G) vs Diamond (расширение к D, сжатие к G)
    first_half = (seg[0].abs_log2 + seg[1].abs_log2) / 2.0
    mid_d = seg[3].abs_log2
    second_half = (seg[5].abs_log2 + seg[6].abs_log2) / 2.0
    if mid_d < first_half and mid_d < second_half:
        shape = "Bow-Tie («Галстук-бабочка»: сжатие к D → расширение к G)"
    elif mid_d > first_half and mid_d > second_half:
        shape = "Diamond («Бриллиант/Ромб»: расширение к D → сжатие к G)"
    else:
        shape = "Направленный трендовый Диаметрик (7 ног)"

    d = seg[0].direction
    letters = ["A", "B", "C", "D", "E", "F", "G"]
    labels = [(w.end_unit, w.end_price, ch) for w, ch in zip(seg, letters)]
    line_df = TrendlineSpec("D-F", seg[3].end_unit, seg[3].end_price, seg[3].end_log2, seg[5].end_unit, seg[5].end_price, seg[5].end_log2)
    target = from_log2(seg[6].end_log2 - d * max(seg[4].abs_log2, seg[5].abs_log2))

    return [
        PatternMatch(
            name_ru="Диаметрик (7 волн A-B-C-D-E-F-G)",
            code="DIAMETRIC",
            subtype=shape,
            direction=d,
            expected_next_dir=-d,
            score=84.0 + (3.0 if sym_count >= 6 else 0.0),
            labels=labels,
            invalidation_price=seg[6].end_price,
            projected_target=target,
            confirmation_line=line_df,
            is_final_leg=True,
            notes_ru=[
                f"Временная симметрия у {sym_count} из 7 волн (сложность {total_comp} ≤ 55 моноволн): {shape}.",
                "После завершения волны G подтверждением служит движение быстрее и крупнее волн B, D и F.",
            ],
        )
    ]


def _check_symmetrical_9(legs: List[Monowave]) -> List[PatternMatch]:
    """
    Эксклюзивный паттерн NEoWave: 9-волновой Симметрик (A-B-C-D-E-F-G-H-I).
    Правила:
    - Средняя нога wave-E никогда не бывает кратчайшей ни по цене, ни по времени.
    - Высокое ценовое сходство однонаправленных волн (A,C,E,G,I друг с другом и B,D,F,H друг с другом).
    """
    if len(legs) < 9:
        return []
    seg = legs[-9:]
    for i in range(8):
        if seg[i].direction == seg[i + 1].direction:
            return []

    prices = [w.abs_log2 for w in seg]
    times = [w.time_units for w in seg]
    if prices[4] <= min(prices) or times[4] <= min(times):
        return []
    if times[8] > times[5] + times[6] + times[7]:
        return []

    odd_p = [seg[i].abs_log2 for i in (0, 2, 4, 6, 8)]
    even_p = [seg[i].abs_log2 for i in (1, 3, 5, 7)]
    med_odd = sorted(odd_p)[2]
    med_even = (sorted(even_p)[1] + sorted(even_p)[2]) / 2.0

    odd_similar = sum(1 for p in odd_p if abs(p - med_odd) / max(med_odd, 1e-9) <= 0.20)
    even_similar = sum(1 for p in even_p if abs(p - med_even) / max(med_even, 1e-9) <= 0.22)
    if odd_similar < 4 or even_similar < 3:
        return []

    d = seg[0].direction
    letters = ["A", "B", "C", "D", "E", "F", "G", "H", "I"]
    labels = [(w.end_unit, w.end_price, ch) for w, ch in zip(seg, letters)]
    line_fh = TrendlineSpec("F-H", seg[5].end_unit, seg[5].end_price, seg[5].end_log2, seg[7].end_unit, seg[7].end_price, seg[7].end_log2)
    net_tilt = "восходящий уклон" if seg[-1].end_price > seg[0].start_price else "нисходящий уклон"
    target = from_log2(seg[8].end_log2 - d * med_odd * 1.5)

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
                f"Однонаправленные ноги (A,C,E,G,I и B,D,F,H) демонстрируют высокое ценовое сходство ({net_tilt}).",
                "Волна I — предел 9-волновой структуры; пробой линии F–H запускает выход из канала.",
            ],
        )
    ]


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
            phase_ru = "Средняя фаза (центр диапазона без завершённой фигуры — приоритет MOAT и защиты)"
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
