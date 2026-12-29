# -*- coding: utf-8 -*-
"""
Единый расчёт параметров выбранной волновой разметки одновременно по Эллиотту и по Нили.

Вход — только выбранный кандидат (его пивоты) и закрытые свечи. Никаких будущих баров
и никаких переписываний уже найденной структуры. Все числовые пороги и допущения
зарегистрированы в WAVE_RULES со статусом rule / adaptation / heuristic.
"""

from __future__ import annotations

import html
import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

from neowave_engine import PatternMatch, evaluate_confirmation
from wave_chart import Monowave, WaveChart

# ---------------------------------------------------------------------------
# Реестр правил: не добавлять порог без записи здесь.
# ---------------------------------------------------------------------------

WAVE_RULES: Dict[str, Dict[str, str]] = {
    "QOW_3": {"kind": "rule", "source": "Neely QOW 3", "title": "Diametric similarity features"},
    "QOW_24": {"kind": "rule", "source": "Neely QOW 24", "title": "Triangle comparisons and short B"},
    "QOW_36": {"kind": "rule", "source": "Neely QOW 36", "title": "Extension relative to the shortest trending leg"},
    "QOW_3592": {"kind": "rule", "source": "Neely QOW 3592", "title": "Duration of waves 2 and 4 and their alternation"},
    "NEELY_CH3_NEUTRALITY": {
        "kind": "rule",
        "source": "Neely, Mastering Elliott Wave, ch. 3 (fig. 3-13–3-17)",
        "title": "Local neutrality alternatives",
    },
    "NEELY_CH3_PROPORTION_618": {
        "kind": "rule",
        "source": "Neely, Mastering Elliott Wave, ch. 3 (Rule of Proportion)",
        "title": "First monowave retraced <=61.8% is directional; >61.8% non-directional",
    },
    "NEELY_ALTERNATION": {
        "kind": "rule",
        "source": "Neely, Mastering Elliott Wave, ch. 5 (Rule of Alternation)",
        "title": "Compared waves differ in price, time, severity, intricacy or construction",
    },
    "NEELY_ALTERNATION_THRESHOLD": {
        "kind": "heuristic",
        "source": "VahaWave working threshold",
        "title": "An aspect alternates when the smaller/larger ratio is below 0.618; not a Neely number",
    },
    "NEELY_EQUALITY": {
        "kind": "rule",
        "source": "Neely, Mastering Elliott Wave, ch. 5 (Rule of Equality)",
        "title": "Two unextended actionary waves tend to equality or 61.8% in price and/or time",
    },
    "NEELY_EQUALITY_TOLERANCE": {
        "kind": "heuristic",
        "source": "VahaWave working threshold",
        "title": "Equality/61.8%/38.2% relation accepted within ±0.05",
    },
    "NEELY_EXTENSION": {
        "kind": "rule",
        "source": "Neely, Mastering Elliott Wave, ch. 5 (Extension Rule)",
        "title": "One actionary wave of an impulse is significantly longer than the others",
    },
    "NEELY_EXTENSION_THRESHOLD": {
        "kind": "heuristic",
        "source": "VahaWave working threshold",
        "title": "Extension counted when the longest actionary wave is >=1.618 times the next longest",
    },
    "NEELY_SIMILARITY_BALANCE": {
        "kind": "rule",
        "source": "Neely, Mastering Elliott Wave, ch. 4, pp. 4-3–4-5; QOW 78",
        "title": "Same-degree adjacent waves: smaller >=1/3 of larger in price or time",
    },
    "NEELY_SIMILARITY_COMPLEXITY": {
        "kind": "rule",
        "source": "Neely QOW 32",
        "title": "Same-degree groups: fewer monowaves >=1/3 of the more complex group",
    },
    "NEELY_COMPLEXITY": {
        "kind": "rule",
        "source": "Neely, Mastering Elliott Wave, ch. 7 (Complexity Rule)",
        "title": "Monowave is level 0; polywave is level 1 or higher; only same/adjacent levels combine",
    },
    "NEELY_CHANNELING": {
        "kind": "rule",
        "source": "Neely, Mastering Elliott Wave, pp. 5-9–5-10; QOW 273",
        "title": "0-2 base line with parallel through wave 1; break before 61.8% of wave 1 shifts wave-2 conclusion",
    },
    "NEELY_TERMINAL_IMPULSE": {
        "kind": "rule",
        "source": "Neely, Mastering Elliott Wave, ch. 5; QOW 3782",
        "title": "Terminal impulse (diagonal) allows wave-4 overlap and contracting legs",
    },
    "NEELY_CH6_IMPULSE_CONFIRMATION": {
        "kind": "rule",
        "source": "Neely, Mastering Elliott Wave, ch. 6 (Basic Rules of Logic 6-1, 6-2); QOW 18",
        "title": "Impulse confirms in two stages within wave-5 time: 2-4 line break, then full retracement of wave 5",
    },
    "NEELY_CH6_CORRECTION_CONFIRMATION": {
        "kind": "rule",
        "source": "Neely, Mastering Elliott Wave, ch. 6 (Basic Rules of Logic 6-3, 6-4)",
        "title": "Flat/zigzag confirms in two stages within wave-C time: 0-B line break and full retracement of wave C; order follows B vs A in price",
    },
    "NEELY_CH6_TRIANGLE_CONFIRMATION": {
        "kind": "rule",
        "source": "Neely, Mastering Elliott Wave, ch. 6 (Basic Rules of Logic 6-4, 6-5)",
        "title": "Contracting triangle confirms sequentially: B-D line break inside wave-e time, then thrust beyond the triangle extreme within <50% of triangle duration",
    },
    "NEELY_CH6_EXPANDING_NON_CONFIRMATION": {
        "kind": "rule",
        "source": "Neely, Mastering Elliott Wave, ch. 6 (Basic Rules of Logic 6-4)",
        "title": "Expanding triangle is confirmed by non-confirmation: wave E is not fully retraced within wave-e time",
    },
    "NEELY_CH10_TERMINAL_CONFIRMATION": {
        "kind": "rule",
        "source": "Neely, Mastering Elliott Wave, ch. 10 (Advanced Logic Rules, Terminal)",
        "title": "The whole terminal impulse must be retraced to its start within 50% of its formation time",
    },
    "NEELY_CH6_COMPLEX_TERMINAL_CONFIRMATION": {
        "kind": "rule",
        "source": "Neely, Mastering Elliott Wave, ch. 6 (Requirements for Pattern Confirmation)",
        "title": "A complex correction is confirmed only by confirming the standard correction that terminates it",
    },
    "ADAPTATION_COMPLEX_TERMINAL_TAIL": {
        "kind": "adaptation",
        "source": "VahaWave working assumption",
        "title": "The terminal standard correction of a complex pattern is represented by its last three alternating monowaves",
    },
    "ADAPTATION_CONFIRMATION_BAR_CLOSE": {
        "kind": "adaptation",
        "source": "VahaWave working assumption",
        "title": "Post-constructive confirmation stages are judged on closed-bar closes after the final pivot",
    },
    "ADAPTATION_STAGE_DEADLINE_STRICT": {
        "kind": "adaptation",
        "source": "VahaWave working assumption",
        "title": "Triangle stage-2 deadline uses strict less-than 50% of triangle duration on the closed-bar clock",
    },
    "ADAPTATION_SIGNAL_CONFIRMATION_ENTRY": {
        "kind": "adaptation",
        "source": "VahaWave working assumption",
        "title": "Trading signal requires post-constructive Neely ch.6/10 confirmation stage 1+ on closed bars",
    },
    "ADAPTATION_SIGNAL_TF_PRIORITY": {
        "kind": "adaptation",
        "source": "VahaWave working assumption",
        "title": "Completed confirmation outranks in-progress; ties resolve M15 -> H1 -> 288m -> D1",
    },
    "ADAPTATION_ENTRY_NEAR_CLOSE": {
        "kind": "adaptation",
        "source": "VahaWave working assumption",
        "title": "Entry uses live price when within 0.45 ATR(M15) of the closed M15 close, otherwise the close",
    },
    "ADAPTATION_STOP_PATTERN_EXTREME": {
        "kind": "adaptation",
        "source": "VahaWave working assumption",
        "title": "Stop is placed 0.15 ATR(M15) beyond the pattern invalidation extreme (minimum two ticks)",
    },
    "ADAPTATION_TARGET_R_MULTIPLES": {
        "kind": "adaptation",
        "source": "VahaWave working assumption",
        "title": "Targets are fixed at 1R, 2R and 3R from entry",
    },
    "ELLIOTT_W2_NO_BREAK": {
        "kind": "rule",
        "source": "Elliott Wave Principle (Frost & Prechter); Neely, Mastering Elliott Wave, ch. 5",
        "title": "Wave 2 cannot retrace beyond the start of wave 1",
    },
    "ELLIOTT_W3_NOT_SHORTEST": {
        "kind": "rule",
        "source": "Elliott Wave Principle (Frost & Prechter); Neely, Mastering Elliott Wave, ch. 5",
        "title": "Wave 3 cannot be the shortest of waves 1, 3 and 5",
    },
    "ELLIOTT_W4_NO_OVERLAP": {
        "kind": "rule",
        "source": "Elliott Wave Principle (Frost & Prechter); Neely, Mastering Elliott Wave, ch. 5",
        "title": "Wave 4 cannot enter wave-1 price territory (except in a diagonal)",
    },
    "ELLIOTT_DIAGONAL_OVERLAP": {
        "kind": "rule",
        "source": "Elliott Wave Principle (Frost & Prechter), diagonal triangles",
        "title": "In a diagonal wave 4 overlaps wave 1 territory",
    },
    "ELLIOTT_ZIGZAG_SHAPE": {
        "kind": "rule",
        "source": "Elliott Wave Principle (Frost & Prechter), zigzag",
        "title": "B stays inside A and C moves beyond B",
    },
    "ELLIOTT_FLAT_PROPORTION": {
        "kind": "heuristic",
        "source": "VahaWave patterns.js flat screen",
        "title": "Flat B/A 0.90–1.382 and C/A 0.85–1.68, a project screen not a Neely rule",
    },
    "ELLIOTT_TRIANGLE_CONTRACTION": {
        "kind": "rule",
        "source": "Elliott Wave Principle (Frost & Prechter), triangle",
        "title": "Contracting triangle highs do not rise and lows do not fall",
    },
    "ELLIOTT_COMBINATION_SHAPE": {
        "kind": "rule",
        "source": "Elliott Wave Principle (Frost & Prechter), combination",
        "title": "W and Y corrections are separated by X",
    },
    "ELLIOTT_ALTERNATION": {
        "kind": "heuristic",
        "source": "Elliott Wave Principle (Frost & Prechter), guideline of alternation",
        "title": "Compared waves should differ in at least one measurable aspect",
    },
    "ELLIOTT_FIBONACCI": {
        "kind": "heuristic",
        "source": "Elliott Wave Principle (Frost & Prechter), Fibonacci guidelines",
        "title": "Typical 0.382/0.5/0.618/0.786 retracements and 1.272/1.618/2.618 extensions",
    },
    "ELLIOTT_CHANNELING": {
        "kind": "heuristic",
        "source": "Elliott Wave Principle (Frost & Prechter), channeling guideline",
        "title": "Price stays on the wave-1 side of the 0-2 base line",
    },
    "ADAPTATION_DEGREE_LABEL": {
        "kind": "adaptation",
        "source": "VahaWave research assumption",
        "title": "Degree label is the working chart timeframe, not formal Neely/Elliott degree",
    },
    "ADAPTATION_PARAM_FROM_GEOMETRY": {
        "kind": "adaptation",
        "source": "VahaWave research assumption",
        "title": "Wave parameters are measured only from the chosen candidate pivots and closed bars",
    },
    "ADAPTATION_NEUTRALITY_SCALE": {
        "kind": "adaptation",
        "source": "VahaWave research assumption",
        "title": "Neutrality scale uses the latest completed monowave known no later than pivot B",
    },
    "ASSUMPTION_BA_0618": {
        "kind": "heuristic",
        "source": "VahaWave working threshold",
        "title": "B/A 0.618 separates zigzag from flat; not a Neely rule",
    },
}

CORE_LABELS: Dict[str, Tuple[str, ...]] = {
    "impulse": ("1", "2", "3", "4", "5"),
    "terminal": ("1", "2", "3", "4", "5"),
    "zigzag": ("A", "B", "C"),
    "flat": ("A", "B", "C"),
    "triangle": ("A", "B", "C", "D", "E"),
    "combination": ("W", "X", "Y"),
    "diametric": ("A", "B", "C", "D", "E", "F", "G"),
    "symmetrical": ("A", "B", "C", "D", "E", "F", "G", "H", "I"),
}
FAMILY_LABEL = {
    "impulse": "импульс",
    "terminal": "диагональ (терминальный импульс)",
    "zigzag": "зигзаг",
    "flat": "плоскость",
    "triangle": "треугольник",
    "combination": "сочетание W–X–Y",
    "diametric": "диаметрик (структура Нили, 7 волн)",
    "symmetrical": "симметрик (структура Нили, 9 волн)",
}
NEELY_GROUP = {
    "impulse": "импульс (:5)",
    "terminal": "терминальный импульс (диагональ)",
    "zigzag": "зигзаг (:3)",
    "flat": "плоскость (:3)",
    "triangle": "треугольник (:3)",
    "combination": "сложная коррекция W–X–Y",
    "diametric": "диаметрик (7 волн A–G)",
    "symmetrical": "симметрик (9 волн A–I)",
}
ALT_NAMES = {
    "price": "цена",
    "time": "время",
    "severity": "глубина",
    "intricacy": "сложность",
    "construction": "конструкция",
}
NEUTRALITY_LABEL = {
    "keep": "сохранить",
    "right": "сдвинуть волну вправо",
    "alternatives": "варианты",
    "steep": "крутая волна",
    "unscaled": "нет масштаба",
    "ambiguous": "неоднозначно",
    "pending": "ожидание",
    "insufficient": "мало точек",
}

FIB_RETRACE = (0.382, 0.5, 0.618, 0.786)
FIB_EXT = (1.272, 1.618, 2.618)
EQUAL_TARGETS = (1.0, 0.618, 0.382)
ALT_MAX_RATIO = 0.618
EQUAL_TOL = 0.05
EXTENSION_MIN = 1.618
ECHO_RETRACE = 0.618
SAME_DEGREE_MIN = 1.0 / 3.0


def _r3(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return round(number, 3)


def _sign(value: float) -> int:
    return 1 if value > 0 else (-1 if value < 0 else 0)


def _min_max_ratio(a: Optional[float], b: Optional[float]) -> Optional[float]:
    if a is None or b is None or not math.isfinite(a) or not math.isfinite(b) or a <= 0 or b <= 0:
        return None
    return min(a, b) / max(a, b)


def _near(value: Optional[float], target: float, tol: float = EQUAL_TOL) -> bool:
    return value is not None and math.isfinite(value) and abs(value - target) <= tol


def _fib_near(value: Optional[float], targets: Sequence[float]) -> bool:
    return any(_near(value, target) for target in targets)


def family_of(pattern: Any) -> Optional[str]:
    code = str(pattern or "").strip().upper()
    aliases = {
        "IMPULSE": "impulse",
        "TERMINAL": "terminal",
        "ZIGZAG": "zigzag",
        "ABC": "zigzag",
        "FLAT": "flat",
        "TRIANGLE": "triangle",
        "DIAMETRIC": "diametric",
        "SYMMETRICAL": "symmetrical",
        "WXY": "combination",
        "COMBINATION": "combination",
    }
    if code in aliases:
        return aliases[code]
    for prefix, family in (
        ("IMPULSE_", "impulse"),
        ("DIAGONAL_", "terminal"),
        ("TERMINAL_", "terminal"),
        ("ABC_", "zigzag"),
        ("ZIGZAG_", "zigzag"),
        ("FLAT_", "flat"),
        ("TRIANGLE_", "triangle"),
        ("WXY_", "combination"),
        ("DIAMETRIC_", "diametric"),
        ("SYMMETRICAL_", "symmetrical"),
    ):
        if code.startswith(prefix):
            return family
    return None


def _degree_label(tf: Optional[str]) -> Optional[str]:
    if not tf:
        return None
    labels = {
        "1m": "M1",
        "5m": "M5",
        "15m": "M15",
        "30m": "M30",
        "1h": "H1",
        "4h": "H4",
        "1d": "D1",
    }
    return labels.get(str(tf), str(tf).upper())


def _bar_span(bars: Sequence[Any], chart: Any) -> int:
    if bars and len(bars) > 1:
        for i in range(1, len(bars)):
            delta = getattr(bars[i], "timestamp", 0) - getattr(bars[i - 1], "timestamp", 0)
            if delta > 0:
                return int(delta)
    period = int(getattr(chart, "period_sec", 0) or 0)
    return period if period > 0 else 60


def _legs_for_candidate(candidate: PatternMatch, chart: WaveChart) -> List[Tuple[Monowave, str]]:
    labels = list(getattr(candidate, "labels", None) or [])
    swings = list(getattr(chart, "swings", None) or [])
    if not labels or len(swings) < len(labels):
        return []

    def matches(seg: Sequence[Monowave]) -> bool:
        for leg, (unit, price, _text) in zip(seg, labels):
            if abs(leg.end_unit - unit) > 1e-9:
                return False
            if abs(leg.end_price - price) > max(1e-9, abs(price) * 1e-8):
                return False
        return True

    n = len(labels)
    for start in range(len(swings) - n + 1):
        seg = swings[start : start + n]
        if matches(seg):
            return [(leg, str(labels[i][2])) for i, leg in enumerate(seg)]
    return []


def _alternation_of(
    a: Dict[str, Any],
    b: Dict[str, Any],
    severity_a: Optional[float] = None,
    severity_b: Optional[float] = None,
) -> Dict[str, Any]:
    price = _min_max_ratio(a["amplitude"], b["amplitude"])
    time = _min_max_ratio(a["duration"], b["duration"])
    aspects: Dict[str, Any] = {
        "price": {"value": _r3(price), "alternates": price is not None and price < ALT_MAX_RATIO},
        "time": {"value": _r3(time), "alternates": time is not None and time < ALT_MAX_RATIO},
    }
    if (
        severity_a is not None
        and severity_b is not None
        and math.isfinite(severity_a)
        and math.isfinite(severity_b)
        and severity_a > 0
        and severity_b > 0
    ):
        ratio = _min_max_ratio(severity_a, severity_b)
        aspects["severity"] = {
            "a": _r3(severity_a),
            "b": _r3(severity_b),
            "alternates": ratio is not None and ratio < ALT_MAX_RATIO,
        }
    ia = a.get("children", 1) or 1
    ib = b.get("children", 1) or 1
    aspects["intricacy"] = {"a": ia, "b": ib, "alternates": ia != ib}
    # Внутренняя конструкция волн не размечена — не выдумываем её.
    aspects["construction"] = {"alternates": None}
    names = [key for key, value in aspects.items() if value.get("alternates") is True]
    return {"aspects": aspects, "names": names, "alternate": bool(names), "count": len(names)}


def _alternation_detail(alt: Dict[str, Any]) -> str:
    different = [ALT_NAMES[key] for key in alt["names"]]
    similar = [
        ALT_NAMES[key]
        for key in ("price", "time", "severity")
        if key in alt["aspects"] and not alt["aspects"][key].get("alternates")
    ]
    left = "отличия: " + ", ".join(different) if different else "измеримых отличий нет"
    right = " · похожи: " + ", ".join(similar) if similar else ""
    return left + right + " · конструкция не размечена"


def _classify_neutrality(points: Sequence[Dict[str, Any]], scale: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    a, b, c, d = points[0], points[1], points[2], points[3]
    before = b["price"] - a["price"]
    middle = c["price"] - b["price"]
    after = d["price"] - c["price"]
    dt = c["time"] - b["time"]
    if not before or not after or not (dt > 0):
        return {"status": "ambiguous"}
    at = d["known"]
    if middle:
        if (
            not scale
            or not math.isfinite(scale.get("pricePerMinute", 0.0))
            or scale.get("pricePerMinute", 0.0) <= 0
            or scale.get("knownAt", 0) > b["known"]
        ):
            return {"status": "unscaled", "at": at}
        if abs(middle) >= dt * scale["pricePerMinute"]:
            return {"status": "steep", "at": at}
    if _sign(before) == _sign(after):
        return {"status": "alternatives", "at": at, "aspect": 2}
    retracement = max(0.0, -middle / before)
    boundary = b["price"] - before * 0.382
    if (c["price"] < boundary) if before > 0 else (c["price"] > boundary):
        return {"status": "keep", "at": at, "aspect": 1, "retracement": retracement}
    return {"status": "right", "at": at, "aspect": 1, "retracement": retracement}


def _qow_screen(legs: Sequence[Dict[str, Any]]) -> List[str]:
    """Повторяет необходимые ценовые экраны research_patterns.screen на тех же ногах."""
    if not legs:
        return []
    for i, wave in enumerate(legs):
        if not math.isfinite(wave["delta"]) or not wave["delta"] or not math.isfinite(wave["duration"]) or wave["duration"] <= 0:
            return []
        if i:
            prev = legs[i - 1]
            if (
                prev["to"]["unit"] != wave["from"]["unit"]
                or abs(prev["to"]["price"] - wave["from"]["price"]) > 1e-9
                or prev["delta"] * wave["delta"] >= 0
            ):
                return []
    amplitudes = [wave["amplitude"] for wave in legs]
    matches: List[str] = []
    if len(legs) == 3:
        a, b, c = amplitudes
        if c > b and legs[1]["duration"] >= legs[0]["duration"] and legs[2]["duration"] > legs[0]["duration"]:
            if b < 0.618 * a:
                matches.append("zigzag")
            else:
                matches.append("expanded-flat" if b > a else "flat")
    if len(legs) == 5:
        a, b, c, d, e = amplitudes
        if b < a and c > b and d < c and e > d and c >= min(a, e):
            one, two, three, four = legs[:4]

            def standard(x: Dict[str, Any], y: Dict[str, Any]) -> bool:
                return y["duration"] >= x["duration"] and y["duration"] <= 3 * x["duration"]

            if (
                c - d > b
                and max(a, c, e) >= 1.618 * min(a, c, e)
                and standard(one, two)
                and standard(three, four)
                and (
                    b != d
                    or two["duration"] != four["duration"]
                    or two.get("children", 1) != four.get("children", 1)
                )
            ):
                matches.append("impulse")
            if c - d < b:
                matches.append("terminal")
        if b >= a and legs[1]["duration"] < legs[0]["duration"]:
            return matches
        if a > max(b, c, d, e) and 0.382 * c <= e <= 0.99 * c:
            matches.append("contracting")
        if c > max(a, b, d, e) and min(a, e) >= 0.382 * c:
            matches.append("neutral")
        if a < min(b, c, d, e) and 1.01 * a <= c <= 1.618 * a and e > c:
            matches.append("expanding")
    return matches


def wave_parameters(
    candidate: Optional[PatternMatch],
    chart: Optional[WaveChart],
    bars: Optional[Sequence[Any]] = None,
) -> Optional[Dict[str, Any]]:
    if candidate is None or chart is None:
        return None
    family = family_of(getattr(candidate, "code", "") or getattr(candidate, "pattern", ""))
    if not family:
        return None
    wanted = CORE_LABELS[family]
    pairs = _legs_for_candidate(candidate, chart)
    if not pairs:
        return None

    chosen: List[Tuple[Monowave, str]] = []
    for label in wanted:
        for leg, text in pairs:
            if text == label and all(leg is not existing[0] for existing in chosen):
                chosen.append((leg, label))
                break
    if len(chosen) < 3:
        chosen = [(leg, wanted[i] if i < len(wanted) else text) for i, (leg, text) in enumerate(pairs[: len(wanted)])]
    if len(chosen) < 2:
        return None

    bar_span = _bar_span(bars or [], chart)
    first_leg = chosen[0][0]
    points: List[Dict[str, Any]] = [
        {
            "label": "0",
            "unit": first_leg.start_unit,
            "price": first_leg.start_price,
            "ts": first_leg.start_ts,
            "children": 1,
        }
    ]
    for leg, label in chosen:
        points.append(
            {
                "label": label,
                "unit": leg.end_unit,
                "price": leg.end_price,
                "ts": leg.end_ts,
                "children": max(1, int(leg.complexity or 1)),
            }
        )
    for point in points:
        point["known"] = point["ts"] + bar_span
        point["time"] = point["ts"] / 60.0

    legs: List[Dict[str, Any]] = []
    for i in range(len(points) - 1):
        frm = points[i]
        to = points[i + 1]
        delta = to["price"] - frm["price"]
        duration = max(1, to["unit"] - frm["unit"])
        span_sec = max(1.0, float(to["ts"] - frm["ts"]))
        minutes = span_sec / 60.0
        if not (to["ts"] > frm["ts"]):
            minutes = max(1.0, float(duration) * max(1, bar_span // 2)) / 60.0
        legs.append(
            {
                "from": frm,
                "to": to,
                "label": to["label"],
                "delta": delta,
                "amplitude": abs(delta),
                "direction": _sign(delta),
                "duration": duration,
                "minutes": minutes,
                "children": to["children"],
            }
        )
    if len(legs) < 2:
        return None

    code = str(getattr(candidate, "code", "") or getattr(candidate, "pattern", ""))
    subtype = str(getattr(candidate, "subtype", "") or "")

    rule_ids = {"ADAPTATION_PARAM_FROM_GEOMETRY", "ADAPTATION_DEGREE_LABEL"}
    e_checks: List[Dict[str, Any]] = []
    n_checks: List[Dict[str, Any]] = []

    def add_check(target: List[Dict[str, Any]], rule_id: str, status: str, text: str, detail: str) -> None:
        reg = WAVE_RULES[rule_id]
        target.append(
            {
                "id": rule_id,
                "status": status,
                "hard": reg["kind"] == "rule",
                "text": text,
                "detail": detail,
            }
        )
        rule_ids.add(rule_id)

    ratios = [
        {
            "pair": f"{legs[i + 1]['label']}/{legs[i]['label']}",
            "price": _r3(legs[i + 1]["amplitude"] / legs[i]["amplitude"]) if legs[i]["amplitude"] > 0 else None,
            "time": _r3(legs[i + 1]["duration"] / legs[i]["duration"]) if legs[i]["duration"] > 0 else None,
        }
        for i in range(len(legs) - 1)
    ]

    # ------------------------- Elliott: жёсткие правила и гиды -------------------------
    has5 = len(legs) >= 5
    if family in ("impulse", "terminal"):
        if has5:
            l1, l2, l3, l4, l5 = legs[:5]
            sign = l1["direction"]
            w2ok = sign != 0 and (points[2]["price"] - points[0]["price"]) * sign > 0
            add_check(
                e_checks,
                "ELLIOTT_W2_NO_BREAK",
                "pass" if w2ok else "fail",
                "2-я не заходит за старт 1-й",
                f"старт {_r3(points[0]['price'])}, конец 2-й {_r3(points[2]['price'])}",
            )
            w3ok = l3["amplitude"] >= min(l1["amplitude"], l5["amplitude"])
            add_check(
                e_checks,
                "ELLIOTT_W3_NOT_SHORTEST",
                "pass" if w3ok else "fail",
                "3-я не самая короткая",
                f"1={_r3(l1['amplitude'])}, 3={_r3(l3['amplitude'])}, 5={_r3(l5['amplitude'])}",
            )
            w4clear = sign != 0 and (points[4]["price"] - points[1]["price"]) * sign > 0
            if family == "impulse":
                add_check(
                    e_checks,
                    "ELLIOTT_W4_NO_OVERLAP",
                    "pass" if w4clear else "fail",
                    "4-я не входит в территорию 1-й",
                    f"конец 1-й {_r3(points[1]['price'])}, конец 4-й {_r3(points[4]['price'])}",
                )
            else:
                add_check(
                    e_checks,
                    "ELLIOTT_DIAGONAL_OVERLAP",
                    "pass" if not w4clear else "fail",
                    "4-я перекрывает 1-ю (диагональ)",
                    f"конец 1-й {_r3(points[1]['price'])}, конец 4-й {_r3(points[4]['price'])}",
                )
                add_check(
                    e_checks,
                    "ELLIOTT_W4_NO_OVERLAP",
                    "na",
                    "4-я не входит в территорию 1-й",
                    "для диагонали перекрытие обязательно",
                )
                add_check(
                    n_checks,
                    "NEELY_TERMINAL_IMPULSE",
                    "pass" if not w4clear else "fail",
                    "Терминальный импульс (диагональ)",
                    "4-я перекрывает 1-ю; структура подтверждена движком",
                )
            ranked = sorted(
                [{"label": "1", "leg": l1}, {"label": "3", "leg": l3}, {"label": "5", "leg": l5}],
                key=lambda item: item["leg"]["amplitude"],
                reverse=True,
            )
            ext, second = ranked[0], ranked[1]
            ratio_ext = ext["leg"]["amplitude"] / second["leg"]["amplitude"] if second["leg"]["amplitude"] > 0 else None
            significant = ratio_ext is not None and ratio_ext >= EXTENSION_MIN
            ext_detail = "н/д" if ratio_ext is None else f"{ratio_ext:.2f}× ко второй по длине"
            add_check(
                n_checks,
                "NEELY_EXTENSION",
                "pass" if significant else "fail",
                f"Удлинение: {ext['label']}-я",
                f"{ext_detail} (порог {EXTENSION_MIN})",
            )
            rule_ids.add("NEELY_EXTENSION_THRESHOLD")
            r2 = l2["amplitude"] / l1["amplitude"] if l1["amplitude"] > 0 else None
            r4 = l4["amplitude"] / l3["amplitude"] if l3["amplitude"] > 0 else None
            e3 = l3["amplitude"] / l1["amplitude"] if l1["amplitude"] > 0 else None
            e5 = l5["amplitude"] / l1["amplitude"] if l1["amplitude"] > 0 else None
            hits: List[str] = []
            if _fib_near(r2, FIB_RETRACE) and r2 is not None:
                hits.append(f"2/1 {r2:.3f}")
            if _fib_near(r4, FIB_RETRACE) and r4 is not None:
                hits.append(f"4/3 {r4:.3f}")
            if _fib_near(e3, FIB_EXT) and e3 is not None:
                hits.append(f"3/1 {e3:.3f}")
            if _fib_near(e5, FIB_EXT) and e5 is not None:
                hits.append(f"5/1 {e5:.3f}")
            add_check(
                e_checks,
                "ELLIOTT_FIBONACCI",
                "pass" if hits else "fail",
                "Фибоначчи",
                ", ".join(hits) if hits else f"2/1 {_r3(r2)}, 4/3 {_r3(r4)}, 3/1 {_r3(e3)}, 5/1 {_r3(e5)}",
            )
        else:
            add_check(e_checks, "ELLIOTT_W2_NO_BREAK", "na", "2-я не заходит за старт 1-й", "нужны волны 1–5")
    elif len(legs) >= 3:
        a, b, c = legs[0], legs[1], legs[2]
        if family == "zigzag":
            sign = a["direction"]
            b_inside = (
                sign != 0
                and (points[1]["price"] - points[2]["price"]) * sign > 0
                and (points[2]["price"] - points[0]["price"]) * sign > 0
            )
            c_beyond_b = sign != 0 and (points[3]["price"] - points[2]["price"]) * sign > 0
            add_check(
                e_checks,
                "ELLIOTT_ZIGZAG_SHAPE",
                "pass" if b_inside and c_beyond_b else "fail",
                "B внутри A, C за B",
                f"A={_r3(a['amplitude'])}, B={_r3(b['amplitude'])}, C={_r3(c['amplitude'])}",
            )
        if family == "flat":
            rb = b["amplitude"] / a["amplitude"] if a["amplitude"] > 0 else None
            rc = c["amplitude"] / a["amplitude"] if a["amplitude"] > 0 else None
            ok = rb is not None and rc is not None and 0.9 <= rb <= 1.382 and 0.85 <= rc <= 1.68
            add_check(
                e_checks,
                "ELLIOTT_FLAT_PROPORTION",
                "pass" if ok else "fail",
                "Плоскость: B/A 0.90–1.382, C/A 0.85–1.68",
                f"B/A {_r3(rb)}, C/A {_r3(rc)}",
            )
        if family == "triangle" and len(chosen) == 5:
            highs = [leg.end_price for leg, _ in chosen if leg.direction > 0]
            lows = [leg.end_price for leg, _ in chosen if leg.direction < 0]
            hi_ok = all(not i or price <= highs[i - 1] + 1e-9 for i, price in enumerate(highs))
            lo_ok = all(not i or price >= lows[i - 1] - 1e-9 for i, price in enumerate(lows))
            add_check(
                e_checks,
                "ELLIOTT_TRIANGLE_CONTRACTION",
                "pass" if hi_ok and lo_ok else "fail",
                "Сжатие границ треугольника",
                "вершины " + " ≤ ".join(str(_r3(p)) for p in highs) + " · низы " + " ≥ ".join(str(_r3(p)) for p in lows),
            )
        if family == "combination":
            labels = [label for _, label in chosen]
            ok = len(chosen) == 3 and "".join(labels) == "WXY"
            add_check(
                e_checks,
                "ELLIOTT_COMBINATION_SHAPE",
                "pass" if ok else "fail",
                "W–X–Y: X разделяет W и Y",
                "–".join(labels),
            )
        if family in ("zigzag", "flat", "combination"):
            rb = b["amplitude"] / a["amplitude"] if a["amplitude"] > 0 else None
            rc = c["amplitude"] / a["amplitude"] if a["amplitude"] > 0 else None
            targets = (*FIB_RETRACE, 1.0, 1.272, 1.618)
            hits = []
            if _fib_near(rb, targets) and rb is not None:
                hits.append(f"B/A {rb:.3f}")
            if _fib_near(rc, targets) and rc is not None:
                hits.append(f"C/A {rc:.3f}")
            add_check(
                e_checks,
                "ELLIOTT_FIBONACCI",
                "pass" if hits else "fail",
                "Фибоначчи",
                ", ".join(hits) if hits else f"B/A {_r3(rb)}, C/A {_r3(rc)}",
            )

    # ------------------------- Нили: Alternation -------------------------
    alternation: Dict[str, Any] = {"pair": [], "aspects": {}, "names": [], "alternate": False, "count": 0}
    if family in ("impulse", "terminal") and has5:
        l1, l2, l3, l4 = legs[:4]
        alternation = {
            "pair": ["2", "4"],
            **_alternation_of(
                l2,
                l4,
                l2["amplitude"] / l1["amplitude"] if l1["amplitude"] > 0 else None,
                l4["amplitude"] / l3["amplitude"] if l3["amplitude"] > 0 else None,
            ),
        }
    elif family in ("zigzag", "flat", "triangle", "diametric", "symmetrical") and len(legs) >= 2:
        alternation = {"pair": ["A", "B"], **_alternation_of(legs[0], legs[1])}
    elif family == "combination" and len(legs) >= 3:
        alternation = {"pair": ["W", "Y"], **_alternation_of(legs[0], legs[2])}
    alt_detail = _alternation_detail(alternation) if alternation["pair"] else "пара не определена"
    if alternation["pair"]:
        alt_status = "pass" if alternation["alternate"] else "watch"
        alt_text = "Альтернация " + "/".join(alternation["pair"])
        add_check(e_checks, "ELLIOTT_ALTERNATION", alt_status, alt_text, alt_detail)
        add_check(n_checks, "NEELY_ALTERNATION", alt_status, alt_text, alt_detail)
        rule_ids.add("NEELY_ALTERNATION_THRESHOLD")
    else:
        add_check(e_checks, "ELLIOTT_ALTERNATION", "na", "Альтернация", "недостаточно волн")
        add_check(n_checks, "NEELY_ALTERNATION", "na", "Альтернация", "недостаточно волн")

    # ------------------------- Нили: Equality -------------------------
    equality: Dict[str, Any] = {"status": "na"}
    if family == "impulse" and has5:
        actionary = sorted(
            [{"label": "1", "leg": legs[0]}, {"label": "3", "leg": legs[2]}, {"label": "5", "leg": legs[4]}],
            key=lambda item: item["leg"]["amplitude"],
            reverse=True,
        )
        extended, second, pair = actionary[0], actionary[1], actionary[1:]
        significant = second["leg"]["amplitude"] > 0 and extended["leg"]["amplitude"] / second["leg"]["amplitude"] >= EXTENSION_MIN
        price_ratio = _min_max_ratio(pair[0]["leg"]["amplitude"], pair[1]["leg"]["amplitude"])
        time_ratio = _min_max_ratio(pair[0]["leg"]["duration"], pair[1]["leg"]["duration"])
        price_related = price_ratio is not None and any(_near(price_ratio, target) for target in EQUAL_TARGETS)
        time_related = time_ratio is not None and any(_near(time_ratio, target) for target in EQUAL_TARGETS)
        passed = significant and (price_related or time_related)
        equality = {
            "status": "computed",
            "extended": extended["label"],
            "significant": significant,
            "pair": [item["label"] for item in pair],
            "priceRatio": _r3(price_ratio),
            "timeRatio": _r3(time_ratio),
            "priceRelated": price_related,
            "timeRelated": time_related,
            "pass": passed,
        }
        eq_text = "Равенство " + "/".join(equality["pair"])
        eq_detail = (
            f"удлинённая {extended['label']}-я"
            + ("" if significant else " (слабое удлинение)")
            + f"; цена {_r3(price_ratio)}" + (" ✓" if price_related else " ✗")
            + f", время {_r3(time_ratio)}" + (" ✓" if time_related else " ✗")
        )
        add_check(n_checks, "NEELY_EQUALITY", "pass" if passed else "fail", eq_text, eq_detail)
        rule_ids.add("NEELY_EQUALITY_TOLERANCE")
    else:
        add_check(n_checks, "NEELY_EQUALITY", "na", "Равенство", "правило относится к импульсным моделям")

    # ------------------------- Нили: Similarity & Balance -------------------------
    similar_pairs: List[Dict[str, Any]] = []
    for i in range(len(legs) - 1):
        a, b = legs[i], legs[i + 1]
        price = _min_max_ratio(a["amplitude"], b["amplitude"])
        time = _min_max_ratio(a["duration"], b["duration"])
        cx = _min_max_ratio(a.get("children", 1) or 1, b.get("children", 1) or 1)
        price_similar = price is not None and price >= SAME_DEGREE_MIN
        time_similar = time is not None and time >= SAME_DEGREE_MIN
        complexity_similar = cx is not None and cx >= SAME_DEGREE_MIN
        similar_pairs.append(
            {
                "pair": [a["label"], b["label"]],
                "price": _r3(price),
                "time": _r3(time),
                "complexity": _r3(cx),
                "priceSimilar": price_similar,
                "timeSimilar": time_similar,
                "complexitySimilar": complexity_similar,
                "sameDegree": price_similar or time_similar,
            }
        )
    bad_balance = [p for p in similar_pairs if not p["sameDegree"]]
    bad_complexity = [p for p in similar_pairs if not p["complexitySimilar"]]
    balance_pass = bool(similar_pairs) and not bad_balance
    complexity_pass = bool(similar_pairs) and not bad_complexity
    add_check(
        n_checks,
        "NEELY_SIMILARITY_BALANCE",
        "pass" if balance_pass else "fail",
        "Similarity & Balance (соседние волны)",
        "меньше 1/3 по цене и времени: " + ", ".join("/".join(p["pair"]) for p in bad_balance)
        if bad_balance
        else "все пары ≥ 1/3 хотя бы по цене или времени",
    )
    add_check(
        n_checks,
        "NEELY_SIMILARITY_COMPLEXITY",
        "pass" if complexity_pass else "fail",
        "Similarity по сложности (QOW 32)",
        "меньше 1/3 моноволн: " + ", ".join("/".join(p["pair"]) for p in bad_complexity)
        if bad_complexity
        else "все пары ≥ 1/3 по числу моноволн",
    )

    # ------------------------- Нили: Complexity Level -------------------------
    subdivisions = sum((leg.get("children", 1) or 1) for leg in legs)
    add_check(
        n_checks,
        "NEELY_COMPLEXITY",
        "pass" if len(legs) > 1 else "na",
        "Сложность",
        f"Level-1: {len(legs)} моноволн ({subdivisions} с учётом вложенности), вложенные :5/:3 не классифицированы"
        if len(legs) > 1
        else "Level-0: одна моноволна",
    )

    # ------------------------- Нили: Rule of Proportion -------------------------
    proportion: Dict[str, Any] = {"status": "na"}
    if len(legs) >= 2:
        if legs[0]["delta"] != 0:
            raw = -legs[1]["delta"] / legs[0]["delta"]
            retracement = max(0.0, raw) if math.isfinite(raw) else None
        else:
            retracement = None
        directional = retracement is not None and retracement <= ECHO_RETRACE
        proportion = {
            "status": "computed",
            "retracement": _r3(retracement),
            "directional": directional,
            "period": "Directional" if directional else "Non-Directional",
        }
        add_check(
            n_checks,
            "NEELY_CH3_PROPORTION_618",
            "pass",
            "Пропорция: " + proportion["period"],
            f"первая моноволна ретестирована на {_r3((retracement or 0.0) * 100)}% "
            + ("(≤ 61.8%)" if directional else "(> 61.8%)"),
        )

    # ------------------------- Нили: Channeling 0–2 -------------------------
    channeling: Optional[Dict[str, Any]] = None
    if points and bars and len(points) >= 3 and points[2]["ts"] > points[0]["ts"]:
        p0, p1, p2 = points[0], points[1], points[2]
        slope = (p2["price"] - p0["price"]) / (p2["ts"] - p0["ts"])

        def line_at(ts: float) -> float:
            return p0["price"] + slope * (ts - p0["ts"])

        side = _sign(p1["price"] - line_at(p1["ts"]))
        last_ts = points[-1]["ts"]
        broken = False
        break_bars = 0
        first_break: Optional[int] = None
        for bar in bars:
            ts = getattr(bar, "timestamp", 0)
            if ts <= p2["ts"] or ts > last_ts + max(1, bar_span):
                continue
            close = getattr(bar, "close", None)
            if close is None or not math.isfinite(close):
                continue
            if side != 0 and (close - line_at(ts)) * side < 0:
                broken = True
                if first_break is None:
                    first_break = int(ts)
                break_bars += 1
        thrust = legs[2]["amplitude"] / legs[0]["amplitude"] if has5 and legs[0]["amplitude"] > 0 else None
        confirms = (not broken) or (thrust is not None and thrust >= ECHO_RETRACE)
        channeling = {
            "base": [p0["label"], p2["label"]],
            "parallelThrough": p1["label"],
            "broken": broken,
            "breakBars": break_bars,
            "firstBreak": first_break,
            "wave3Ratio": _r3(thrust),
            "confirmsWave2": confirms,
        }
        base_text = f"Канал 0–{p2['label']} (через {p1['label']})"
        add_check(
            e_checks,
            "ELLIOTT_CHANNELING",
            "fail" if broken else "pass",
            base_text,
            f"цена вышла за базовую линию на {break_bars} барах"
            if broken
            else f"цена держится на стороне {p1['label']}-й",
        )
        detail = ("пробита на " + str(break_bars) + " барах" if broken else "не пробита")
        if thrust is not None:
            detail += f", 3-я/1-я {_r3(thrust)}"
        if not confirms:
            detail += f" → вывод о конце {p2['label']}-й сдвигается вправо"
        add_check(n_checks, "NEELY_CHANNELING", "pass" if confirms else "fail", base_text, detail)
    else:
        add_check(e_checks, "ELLIOTT_CHANNELING", "na", "Канал 0–2", "недостаточно закрытых свечей для линии")
        add_check(n_checks, "NEELY_CHANNELING", "na", "Канал 0–2", "недостаточно закрытых свечей для линии")

    # ------------------------- Нили: Neutrality (каузально) -------------------------
    neutrality: Dict[str, Any] = {"status": "insufficient"}
    if len(points) >= 4:
        window = [dict(point) for point in points[-4:]]
        b_at = window[1]["known"]
        scale: Optional[Dict[str, Any]] = None
        for leg in reversed(legs):
            if leg["to"]["known"] > b_at:
                continue
            minutes = leg["minutes"]
            if minutes > 0 and leg["amplitude"] > 0 and math.isfinite(leg["amplitude"] / minutes):
                scale = {"pricePerMinute": leg["amplitude"] / minutes, "knownAt": leg["to"]["known"]}
                break
        result = _classify_neutrality(window, scale)
        neutrality = {
            "status": result.get("status"),
            "aspect": result.get("aspect"),
            "retracement": _r3(result["retracement"]) if "retracement" in result else None,
            "scaled": bool(scale),
        }
        add_check(
            n_checks,
            "NEELY_CH3_NEUTRALITY",
            "pass" if result.get("status") in ("keep", "right", "alternatives", "steep") else "na",
            "Нейтральность",
            NEUTRALITY_LABEL.get(str(result.get("status")), str(result.get("status"))),
        )
        rule_ids.add("NEELY_CH3_NEUTRALITY")
        rule_ids.add("ADAPTATION_NEUTRALITY_SCALE")
    else:
        add_check(n_checks, "NEELY_CH3_NEUTRALITY", "na", "Нейтральность", f"мало точек: {len(points)}")
        rule_ids.add("NEELY_CH3_NEUTRALITY")

    # ------------------------- Нили: пост-конструктивное подтверждение (MEW гл. 6, 10) -------------------------
    confirmation = evaluate_confirmation(candidate, [leg for leg, _ in chosen], bars, bar_span)
    add_check(
        n_checks,
        confirmation["ruleId"],
        confirmation["status"],
        "Подтверждение после паттерна",
        confirmation["detail"],
    )
    for rule_id in confirmation.get("adaptationIds", []):
        rule_ids.add(rule_id)

    # ------------------------- QOW-экраны как перекрёстная проверка -------------------------
    qow_models = _qow_screen(legs)

    tf = getattr(chart, "timeframe", None)
    degree = _degree_label(tf)
    degree_name = f"рабочая степень {degree}" if degree else "степень по ТФ не определена"

    return {
        "pattern": code,
        "subtype": subtype,
        "timeframe": tf,
        "ruleIds": sorted(rule_ids),
        "elliott": {
            "system": "Elliott",
            "family": family,
            "label": FAMILY_LABEL[family],
            "pattern": code,
            "direction": "UP" if legs[0]["direction"] > 0 else "DOWN",
            "degree": {"timeframe": degree, "name": degree_name, "formal": False},
            "ratios": ratios,
            "checks": e_checks,
        },
        "neely": {
            "system": "Neely",
            "group": NEELY_GROUP[family],
            "pattern": code,
            "complexity": {
                "monowaves": len(legs),
                "subdivisions": subdivisions,
                "level": 1 if len(legs) > 1 else 0,
                "formal": False,
            },
            "similarity": {"pairs": similar_pairs, "pass": balance_pass, "complexityPass": complexity_pass},
            "alternation": alternation,
            "equality": equality,
            "proportion": proportion,
            "channeling": channeling,
            "neutrality": neutrality,
            "confirmation": {
                "status": confirmation["status"],
                "stage": confirmation["stage"],
                "direction": confirmation["direction"],
                "ruleId": confirmation["ruleId"],
                "detail": confirmation["detail"],
                "adaptationIds": confirmation.get("adaptationIds", []),
            },
            "qow": {"models": qow_models},
            "checks": n_checks,
        },
    }


def wave_params_for(analysis: Any, focus_tf: str = "M15") -> Optional[Dict[str, Any]]:
    if analysis is None:
        return None
    by_tf = getattr(analysis, "wave_params_by_tf", None) or {}
    for tf in (focus_tf, "M15", "H1", "288m", "D1"):
        if by_tf.get(tf):
            return by_tf[tf]
    return getattr(analysis, "wave_params", None)


_MARK = {"pass": "✓", "fail": "✗", "watch": "?", "na": "—"}


def _check_line_html(check: Dict[str, Any]) -> str:
    status = check.get("status", "na")
    if check.get("hard"):
        mark = _MARK.get(status, "—")
    else:
        mark = "✓" if status == "pass" else ("—" if status == "na" else "~")
    return f"  {mark} {html.escape(str(check.get('text', '')))}: {html.escape(str(check.get('detail', '')))}"


def format_wave_params_html(params: Optional[Dict[str, Any]], max_len: int = 4000) -> str:
    if not params:
        return ""
    e = params.get("elliott") or {}
    n = params.get("neely") or {}
    arrow = "↑" if e.get("direction") == "UP" else "↓"
    degree = e.get("degree") or {}
    tf = params.get("timeframe") or degree.get("timeframe")
    lines = [
        "🧩 <b>Параметры волн · Эллиотт + Нили</b>" + (f" · {html.escape(str(tf))}" if tf else ""),
        f"Эллиотт: <b>{html.escape(str(e.get('label', '')))}</b> {arrow} · {html.escape(str(params.get('pattern', '')))}"
        + (f" · {html.escape(str(params.get('subtype')))}" if params.get("subtype") else "")
        + f" · {html.escape(str(degree.get('name', '')))} (не формальная степень)",
    ]
    if e.get("checks"):
        lines.extend(_check_line_html(c) for c in e["checks"])
    else:
        lines.append("  — классических правил Эллиотта для этой фигуры Нили нет")
    complexity = n.get("complexity") or {}
    lines.append(f"Нили: <b>{html.escape(str(n.get('group', '')))}</b> · сложность Level-{complexity.get('level', 0)}")
    lines.extend(_check_line_html(c) for c in (n.get("checks") or []))
    models = (n.get("qow") or {}).get("models") or []
    if models:
        lines.append("  QOW-экраны: " + ", ".join(html.escape(str(m)) for m in models))
    out: List[str] = []
    used = 0
    for line in lines:
        piece = line if not out else "\n" + line
        if used + len(piece) > max_len:
            if len(out) == 0:
                return line[:max_len]
            out.append("\n…")
            break
        out.append(piece)
        used += len(piece)
    return "".join(out)


def wave_params_summary(params: Optional[Dict[str, Any]]) -> str:
    if not params:
        return ""
    e = params.get("elliott") or {}
    n = params.get("neely") or {}
    all_checks = list(e.get("checks") or []) + list(n.get("checks") or [])
    bad = [c.get("text", "") for c in all_checks if c.get("status") == "fail" and c.get("hard")]
    soft = [c.get("text", "") for c in all_checks if (c.get("status") == "fail" and not c.get("hard")) or c.get("status") == "watch"]
    degree = (e.get("degree") or {}).get("name", "")
    return (
        f"Эллиотт: {e.get('label', '')} {params.get('pattern', '')} ({degree}); Нили: {n.get('group', '')}"
        + ("; нарушения правил: " + ", ".join(bad) if bad else "; жёстких нарушений нет")
        + ("; наблюдения: " + ", ".join(soft) if soft else "")
    )
