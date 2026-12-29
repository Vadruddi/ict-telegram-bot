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
    "NEELY_EXTENSION_QA2006": {
        "kind": "rule",
        "source": "Neely Q&A 2006 / QOW 36",
        "title": "Alternative extension standard: the longest actionary wave is >=161.8% of the shortest",
    },
    "NEELY_EXTENSION_THRESHOLD_QA2006": {
        "kind": "heuristic",
        "source": "VahaWave working threshold",
        "title": "Q&A-2006 extension counted at >=1.618 of the shortest actionary wave",
    },
    "NEELY_IMPULSE_ESSENTIALS": {
        "kind": "rule",
        "source": "Neely, Mastering Elliott Wave, ch. 5; OptiNod impulse rules",
        "title": "Impulse essential rules: 5 alternating legs, W2/W4 do not fully retrace W1/W3, W3>W2 and not shortest, W5>=38.2% W4",
    },
    "NEELY_IMPULSE_OVERLAP_W4": {
        "kind": "rule",
        "source": "Neely, Mastering Elliott Wave, ch. 5; OptiNod impulse/terminal rules",
        "title": "Trending impulse: W4 stays outside W1 price range; terminal impulse: W2 and W4 ranges overlap",
    },
    "NEELY_IMPULSE_TIME": {
        "kind": "rule",
        "source": "Neely Q&A 2021 / QOW 3592",
        "title": "Trending impulse: t(2)/t(1) and t(4)/t(3) stay in 100%-300%; terminal time rule does not apply (>500% warning)",
    },
    "NEELY_IMPULSE_FAILURE_5": {
        "kind": "rule",
        "source": "Neely, Mastering Elliott Wave, ch. 5; OptiNod impulse rules",
        "title": "A fifth wave shorter than wave 4 is a failed fifth; a fifth wave not exceeding wave 3 is truncated",
    },
    "NEELY_IMPULSE_SHAPE_1ST": {
        "kind": "rule",
        "source": "Neely, Mastering Elliott Wave, ch. 5; OptiNod impulse rules",
        "title": "First-wave extension: W2 retraces <38.2% of W1 and W5 is the shortest of 1/3/5",
    },
    "NEELY_IMPULSE_SHAPE_5TH": {
        "kind": "rule",
        "source": "Neely, Mastering Elliott Wave, ch. 5; OptiNod impulse rules",
        "title": "Fifth-wave extension: W4 is more complex, longer and deeper than W2",
    },
    "NEELY_TERMINAL_SHAPE": {
        "kind": "rule",
        "source": "Neely, Mastering Elliott Wave, ch. 5, 10; OptiNod terminal impulse",
        "title": "Terminal geometry by the longest wave (W1/W3/W5): contracting/expanding limits and W5 thresholds",
    },
    "NEELY_TERMINAL_HOLD": {
        "kind": "rule",
        "source": "Neely, Mastering Elliott Wave, ch. 10; OptiNod terminal impulse",
        "title": "After terminal confirmation the extreme is not exceeded for at least 2x its formation time",
    },
    "NEELY_ZIGZAG_RULES": {
        "kind": "rule",
        "source": "Neely, Mastering Elliott Wave, ch. 11; Q&A 2008/2021; OptiNod zigzags",
        "title": "Zigzag: B/A 1%-61.8%, C beyond A, t(B)>=t(A), t(C)<=t(A)+t(B), C within the 2021 limit or flagged as conflict",
    },
    "NEELY_ZIGZAG_VARIATION": {
        "kind": "rule",
        "source": "OptiNod zigzags (Neely ch. 11)",
        "title": "Zigzag variation by C/A: truncated <61.8%, normal 61.8%-161.8%, elongated >161.8%",
    },
    "NEELY_FLAT_RULES": {
        "kind": "rule",
        "source": "Neely, Mastering Elliott Wave, ch. 11; Q&A 2007/2008/2021; OptiNod flats",
        "title": "Flat: B/A>=61.8%, C>=38.2% A, t(B)>=t(A), t(C)>t(A), t(C)<=t(A)+t(B), C limitations by B/A",
    },
    "NEELY_FLAT_VARIATION": {
        "kind": "rule",
        "source": "Neely, Mastering Elliott Wave, ch. 11; OptiNod flats",
        "title": "Flat variation by B/A and C/B: weak/normal/strong, C-failure, B-failure, common, elongated, irregular, irregular failure, running",
    },
    "NEELY_TRIANGLE_RULES": {
        "kind": "rule",
        "source": "Neely, Mastering Elliott Wave, ch. 11; QOW 24; OptiNod triangles",
        "title": "Triangle: 5 alternating legs, B/A 38.2%-261.8%, >=3 of 4 legs retrace >=50%, B/D overlap, D does not break A-C, t(E)<=t(B)+t(C)+t(D)",
    },
    "NEELY_TRIANGLE_CLASSIFICATION": {
        "kind": "rule",
        "source": "Neely Q&A (neutral triangle); OptiNod triangles",
        "title": "Triangle type is set only by the longest of A/C/E: A contracting, C neutral, E expanding",
    },
    "NEELY_TRIANGLE_VARIATION": {
        "kind": "rule",
        "source": "Neely, Mastering Elliott Wave, ch. 11; OptiNod triangles",
        "title": "Contracting variations: horizontal, irregular, running; neutral and expanding shapes",
    },
    "NEELY_TRIANGLE_THRUST": {
        "kind": "rule",
        "source": "Neely, Mastering Elliott Wave, ch. 10; Q&A 2007; OptiNod triangles",
        "title": "Triangle thrust: 75%-125% of the longest leg (limiting), up to 161.8%, 261.8% only non-limiting; thrust time 20%-40% is informational",
    },
    "NEELY_DIAMETRIC_RULES": {
        "kind": "rule",
        "source": "Neely Q&A 2009/2022; QOW 3/875; OptiNod diametric and symmetrical",
        "title": "Diametric: 7 alternating legs without X, <=55 monowaves, A not longest in time, D not shortest in price/time, G price<=161.8% E, t(G)<=t(D)+t(E)+t(F)",
    },
    "NEELY_DIAMETRIC_TIME_2009": {
        "kind": "rule",
        "source": "Neely Q&A 2009; OptiNod diametric and symmetrical",
        "title": "Diametric time 2009: adjacent leg time ratio strictly inside 61.8%-161.8%, at most one exception",
    },
    "NEELY_DIAMETRIC_TIME_2022": {
        "kind": "rule",
        "source": "Neely Q&A 2022; OptiNod diametric and symmetrical",
        "title": "Diametric time 2022: adjacent leg time difference 0%-15%",
    },
    "NEELY_DIAMETRIC_SHAPE": {
        "kind": "rule",
        "source": "Neely Q&A 2009; OptiNod diametric and symmetrical",
        "title": "Diametric shape: widening a-d then contracting to g (bow tie), or contracting then widening (diamond)",
    },
    "NEELY_SYMMETRICAL_RULES": {
        "kind": "rule",
        "source": "Neely Q&A; QOW 4029; OptiNod diametric and symmetrical",
        "title": "Symmetrical: 9 alternating legs without X, same-direction legs differ 0%-10% in price and time, E not shortest in price/time, I price<=161.8% G, t(I)<=t(F)+t(G)+t(H)",
    },
    "NEELY_SYMMETRICAL_COMPLEXITY": {
        "kind": "heuristic",
        "source": "OptiNod diametric and symmetrical (2024 BTC example)",
        "title": "Symmetrical working complexity screen: 257 daily monowaves triggers a recount on a ~5x higher timeframe",
    },
    "NEELY_COMBINATION_RULES": {
        "kind": "rule",
        "source": "Neely, Mastering Elliott Wave; Q&A 2020; OptiNod complex corrections",
        "title": "Complex correction W-X-Y or W-X-Y-X-Z: W/Y/Z are standard corrections (compacted legs with >=3 monowaves, :3) of similar degree (>=1/3 by price or time), X is a corrective link; triangle only last and contracting",
    },
    "NEELY_X_WAVE_LIMITS_2020": {
        "kind": "rule",
        "source": "Neely Q&A 2020; OptiNod complex corrections",
        "title": "X-wave 2020 limits vs the immediately prior correction: time <=, monowaves <=, price <=161.8%",
    },
    "NEELY_X_WAVE_SMALL_LARGE": {
        "kind": "rule",
        "source": "Neely, Mastering Elliott Wave; Q&A 2020; OptiNod complex corrections",
        "title": "Small X retraces <61.8% of prior correction; large X >100% (2020) or >=161.8% (book); 61.8%-100% is not a complex correction",
    },
    "NEELY_POWER_RATINGS": {
        "kind": "rule",
        "source": "Neely, Mastering Elliott Wave (Power Ratings, Part 16); OptiNod power ratings",
        "title": "Corrective pattern Power Rating -3..+3 (sign flips when pattern ends down) with next-wave retracement limit or requirement",
    },
    "NEELY_CH3_STRUCTURE_SEQUENCE": {
        "kind": "rule",
        "source": "Neely, Mastering Elliott Wave, ch. 3; OptiNod structure labels",
        "title": "Canonical structure sequences: impulse 5-F3-5-F3-L5 (:5), zigzag 5-F3-L5 (:3), flat F3-c3-L5 (:3), triangle/terminal F3-c3-c3-sL3-L3",
    },
    "NEELY_RETRACEMENT_RULE": {
        "kind": "rule",
        "source": "Neely, Mastering Elliott Wave (Retracement Rules); OptiNod retracement rules",
        "title": "Retracement rule number R1-R7 by m2/m1 (38.2/61.8/100/161.8/261.8 boundaries) with implied :5/:3 candidates",
    },
    "NEELY_CHANNELING_2_4": {
        "kind": "rule",
        "source": "Neely, Mastering Elliott Wave, pp. 5-9-5-10; OptiNod channeling",
        "title": "Waves 3 and 5 do not cross the 2-4 line (except a terminal briefly crossing it)",
    },
    "NEELY_CHANNELING_EXTENSION": {
        "kind": "rule",
        "source": "Neely, Mastering Elliott Wave, pp. 5-9-5-10; OptiNod channeling",
        "title": "Which wave crosses the upper 1-3 line helps locate the extension (1st converges, 3rd parallel, 5th megaphone below 1-3, double crosses)",
    },
    "QOW_6_3855": {
        "kind": "rule",
        "source": "Neely QOW 6 / 3855",
        "title": "B/D alternation in triangles and complex correction pairs by price and time",
    },
    "ADAPTATION_STAGE2_LEVEL_BY_EXTENSION": {
        "kind": "adaptation",
        "source": "VahaWave working assumption (MEW ch. 5 + post-confirmation)",
        "title": "Impulse stage-2 retracement level follows the extension type (1st: end W4; 3rd: W4 zone; 5th: >=61.8% W5; failure: whole impulse)",
    },
    "ADAPTATION_TERMINAL_HOLD_CLOSE": {
        "kind": "adaptation",
        "source": "VahaWave working assumption",
        "title": "Terminal extreme hold for 2x formation time is judged on closed-bar closes",
    },
    "ADAPTATION_ZIGZAG_VARIATION_CONFIRMATION": {
        "kind": "adaptation",
        "source": "VahaWave working assumption",
        "title": "Truncated/elongated zigzag post-confirmation is judged on closed-bar closes",
    },
    "ADAPTATION_POST_G_PROXY": {
        "kind": "adaptation",
        "source": "VahaWave working assumption",
        "title": "Diametric/symmetrical post-G confirmation compares the move after G/I with opposite legs B/D/F(H) in swings",
    },
    "ADAPTATION_COMBINATION_STRUCTURE_UNCHECKED": {
        "kind": "adaptation",
        "source": "VahaWave working assumption",
        "title": "Complex correction W/Y complexity is taken from swing compaction; internal :3/:5 structure of each leg is not verified",
    },
    "ADAPTATION_OVERLAP_BY_PIVOTS": {
        "kind": "adaptation",
        "source": "VahaWave working assumption",
        "title": "W2/W4 overlap in wave_params uses pivot ranges, not intrabar highs/lows",
    },
    "ADAPTATION_COMPLEXITY_LEVEL": {
        "kind": "adaptation",
        "source": "VahaWave working assumption",
        "title": "Working complexity level is estimated from swing children count; formal nested Neely level is not classified",
    },
    "ADAPTATION_STRUCTURE_SEQUENCE_MAPPING": {
        "kind": "adaptation",
        "source": "VahaWave working assumption",
        "title": "Structure sequence is the canonical sequence for the detected family; per-leg labels are not independently verified",
    },
    "ADAPTATION_ALTERNATION_CORRECTION_PAIR": {
        "kind": "adaptation",
        "source": "VahaWave working assumption",
        "title": "For zigzag/flat the displayed alternation pair is A/B; Neely's formal B/D alternation applies to triangles and complex corrections",
    },
    "ADAPTATION_POWER_RATING_MAPPING": {
        "kind": "adaptation",
        "source": "VahaWave working assumption",
        "title": "Power Rating is mapped from the detected family/subtype; double zigzag / double flat / double three are not distinguished at swing level, C-failure includes weak-B double failure",
    },
    "ADAPTATION_RETRACEMENT_RULE_APPLICATION": {
        "kind": "adaptation",
        "source": "VahaWave working assumption",
        "title": "Retracement rule R1-R7 is shown for the last completed pair (m2 = last leg, m1 = previous leg); Neely applies it to the wave m2 after m1 ends",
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
POWER_RATING_LIMITS = {0: "без ограничения (0%–>100%)", 1: "не более <90%", 2: "не более 80%", 3: "около 60–70%"}
STRUCTURE_SEQUENCE = {
    "impulse": (("5", "F3", "5", "F3", "L5"), ":5"),
    "terminal": (("F3", "c3", "c3", "sL3", "L3"), ":5"),
    "zigzag": (("5", "F3", "L5"), ":3"),
    "flat": (("F3", "c3", "L5"), ":3"),
    "triangle": (("F3", "c3", "c3", "sL3", "L3"), ":3"),
    "combination": ((":3", ":3", ":3", ":3", ":3"), ":3"),
    "diametric": ((":3", ":3", ":3", ":3", ":3", ":3", ":3"), ":3"),
    "symmetrical": ((":3", ":3", ":3", ":3", ":3", ":3", ":3", ":3", ":3"), ":3"),
}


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


def _power_rating(family: str, subtype: str, last_dir: int, n_legs: int = 0) -> Optional[Dict[str, Any]]:
    """Power Ratings (MEW, Part 16): таблица для паттернов, закончившихся РОСТОМ; при падении знак инвертируется."""
    if family in ("triangle", "terminal", "diametric", "symmetrical"):
        return None
    sub = (subtype or "").lower()
    name: Optional[str] = None
    base: Optional[int] = None
    requirement: Optional[str] = None
    if family == "zigzag":
        if "elongat" in sub or "удлин" in sub:
            name, base = "Elongated zigzag", 1
        elif "truncat" in sub or "усеч" in sub:
            return None  # truncated zigzag is not one of the 19 rated patterns
        else:
            name, base = "Zigzag", 0
    elif family == "flat":
        if "удлин" in sub or "elongat" in sub:
            name, base = "Elongated flat", 1
        elif "неправильная с неудачей" in sub or "irregular failure" in sub:
            name, base = "Irregular failure", -2
            requirement = "должен быть полностью ретестирован; следующий импульс обычно 161.8% предыдущего"
        elif "бегущая" in sub or "running" in sub:
            name, base = "Running", -3
            requirement = "следующий импульс должен быть не менее 161.8% предыдущего"
        elif "неправильная" in sub or "irregular" in sub:
            name, base = "Irregular", -1
            requirement = "допустима только внутри терминала или треугольника"
        elif "двойная неудача" in sub or "double failure" in sub or "неудача c" in sub or "c-failure" in sub:
            name, base = "C-failure", -1
            requirement = "должен быть полностью ретестирован следующим движением той же степени; если завершает коррекцию, следующий импульс больше предыдущего"
        elif "неудача b" in sub or "b-failure" in sub:
            name, base = "B-failure", 0
        elif "common flat" in sub or "обычная плоскость (" in sub:
            name, base = "Common flat", 0
        else:
            return None
    elif family == "combination":
        if "triple" in sub or n_legs >= 5:
            name, base = "Triple combination", 3
        else:
            name, base = "Double combination", 2
        if "double three" in sub or "triple three" in sub:
            name = "Triple three" if "triple" in sub else "Double three"
            requirement = "следующий импульс не менее 261.8% предыдущего" if "triple" in sub else "следующий импульс не менее 161.8% предыдущего"
    else:
        return None
    rating = int(base) if last_dir > 0 else -int(base)
    sign_matches = (rating > 0 and last_dir > 0) or (rating < 0 and last_dir < 0)
    limit = POWER_RATING_LIMITS.get(abs(rating), POWER_RATING_LIMITS[0]) if sign_matches else None
    if not sign_matches and requirement is None:
        requirement = "требование к следующей волне по таблице Power Ratings для «" + str(name) + "»"
    return {
        "pattern": name,
        "tableRating": int(base),
        "rating": rating,
        "endedDir": "UP" if last_dir > 0 else "DOWN",
        "signMatches": sign_matches,
        "limit": limit,
        "requirement": requirement,
        "applicable": "применять после подтверждения конца следующей волны и компактификации; внутри терминала/треугольника рейтинг не переносится",
    }


def _retracement_rule(prev_amp: float, next_amp: float) -> Optional[Dict[str, Any]]:
    """Номер правила ретейсмента R1-R7 по отношению m2/m1 (OptiNod retracement rules)."""
    if prev_amp <= 0 or next_amp <= 0 or not math.isfinite(prev_amp) or not math.isfinite(next_amp):
        return None
    ratio = next_amp / prev_amp
    if 0.58 <= ratio <= 0.66:
        rule, desc, cands = "R3", "=61.8% (допуск 58–66%)", ":F3 / :c3"
    elif ratio < 0.382:
        rule, desc, cands = "R1", "<38.2%", ":5 / :c3 / x:c3 / :sL3 / :s5"
    elif ratio < 0.618:
        rule, desc, cands = "R2", "38.2–<61.8%", ":5 / :sL3 / :c3 / :s5"
    elif ratio < 1.0:
        rule, desc, cands = "R4", ">61.8–<100%", ":F3 / :c3"
    elif ratio < 1.618:
        rule, desc, cands = "R5", "100–<161.8%", ":F3 / :c3"
    elif ratio <= 2.618:
        rule, desc, cands = "R6", "161.8–261.8%", ":F3 / :c3"
    else:
        rule, desc, cands = "R7", ">261.8%", ":F3 / :c3 / :5"
    return {"ratio": _r3(ratio), "rule": rule, "range": desc, "candidates": cands}


def _complexity_level_of(children: int) -> int:
    c = max(1, int(children or 1))
    if c <= 1:
        return 0
    if c <= 3:
        return 1
    if c <= 7:
        return 2
    return 3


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
    if family == "combination":
        raw_labels = [str(item[2]) for item in (getattr(candidate, "labels", None) or []) if len(item) >= 3]
        wanted = ("W", "X", "Y", "X", "Z")[: 5 if len(raw_labels) >= 5 else 3]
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
            ext, second, shortest = ranked[0], ranked[1], ranked[2]
            ratio_ext = ext["leg"]["amplitude"] / second["leg"]["amplitude"] if second["leg"]["amplitude"] > 0 else None
            ratio_qa = ext["leg"]["amplitude"] / shortest["leg"]["amplitude"] if shortest["leg"]["amplitude"] > 0 else None
            significant = ratio_ext is not None and ratio_ext >= EXTENSION_MIN
            qa_significant = ratio_qa is not None and ratio_qa >= EXTENSION_MIN
            ext_detail = "н/д" if ratio_ext is None else f"{ratio_ext:.2f}× ко второй по длине"
            qa_detail = "н/д" if ratio_qa is None else f"{ratio_qa:.2f}× к кратчайшей"
            add_check(
                n_checks,
                "NEELY_EXTENSION",
                "pass" if significant else "fail",
                f"Удлинение книги: {ext['label']}-я",
                f"{ext_detail} (порог {EXTENSION_MIN}; книга 1990: ≥161.8% второй по длине)",
            )
            add_check(
                n_checks,
                "NEELY_EXTENSION_QA2006",
                "pass" if qa_significant else "fail",
                f"Удлинение Q&A 2006: {ext['label']}-я",
                f"{qa_detail} (порог {EXTENSION_MIN}; Q&A 2006 / QOW 36: ≥161.8% кратчайшей; кандидат при выполнении любого стандарта)",
            )
            rule_ids.add("NEELY_EXTENSION_THRESHOLD")
            rule_ids.add("NEELY_EXTENSION_THRESHOLD_QA2006")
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
            ok = "".join(labels) in ("WXY", "WXYXZ")
            add_check(
                e_checks,
                "ELLIOTT_COMBINATION_SHAPE",
                "pass" if ok else "fail",
                "W–X–Y / W–X–Y–X–Z: X разделяет коррекции",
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

    # ------------------------- Нили: правила семейств (MEW + Q&A) -------------------------
    def _leg_range(leg: Dict[str, Any]) -> Tuple[float, float]:
        return (min(leg["from"]["price"], leg["to"]["price"]), max(leg["from"]["price"], leg["to"]["price"]))

    def _fmt(value: Optional[float]) -> str:
        return "н/д" if value is None else f"{value * 100:.1f}%"

    if family in ("impulse", "terminal") and has5:
        l1, l2, l3, l4, l5 = legs[:5]
        sign = l1["direction"]
        w2_no_full = sign != 0 and (points[2]["price"] - points[0]["price"]) * sign > 0
        w3_beyond = sign != 0 and (points[3]["price"] - points[1]["price"]) * sign > 0
        w3_longer_w2 = l3["amplitude"] > l2["amplitude"] + 1e-12
        w3_not_shortest = l3["amplitude"] > min(l1["amplitude"], l5["amplitude"]) + 1e-12
        w4_no_full = sign != 0 and (points[4]["price"] - points[2]["price"]) * sign > 0
        w5_min = l5["amplitude"] >= 0.382 * l4["amplitude"] - 1e-9
        essentials = {
            "W2 не ретестирует W1 полностью": w2_no_full,
            "W3 за концом W1": w3_beyond,
            "W3 длиннее W2": w3_longer_w2,
            "W3 не кратчайшая из 1/3/5": w3_not_shortest,
            "W4 не ретестирует W3 полностью": w4_no_full,
            "W5 ≥38.2% W4": w5_min,
        }
        add_check(
            n_checks,
            "NEELY_IMPULSE_ESSENTIALS",
            "pass" if all(essentials.values()) else "fail",
            "Essential impulse rules",
            "; ".join(("✓ " if ok else "✗ ") + name for name, ok in essentials.items()),
        )
        w4clear = sign != 0 and (points[4]["price"] - points[1]["price"]) * sign > 0
        if family == "impulse":
            add_check(
                n_checks,
                "NEELY_IMPULSE_OVERLAP_W4",
                "pass" if w4clear else "fail",
                "Trending: W4 вне диапазона W1",
                f"конец W1 {_r3(points[1]['price'])}, конец W4 {_r3(points[4]['price'])}; проверка по фактическому high/low заменена пивотами",
            )
        else:
            lo2, hi2 = sorted((points[1]["price"], points[2]["price"]))
            lo4, hi4 = sorted((points[3]["price"], points[4]["price"]))
            overlap = min(hi2, hi4) > max(lo2, lo4) + 1e-12
            add_check(
                n_checks,
                "NEELY_IMPULSE_OVERLAP_W4",
                "pass" if overlap else "fail",
                "Terminal: диапазоны W2 и W4 перекрываются",
                f"W2 [{_r3(lo2)}; {_r3(hi2)}], W4 [{_r3(lo4)}; {_r3(hi4)}]; проверка по пивотам",
            )
        rule_ids.add("ADAPTATION_OVERLAP_BY_PIVOTS")
        t21 = l2["duration"] / max(1, l1["duration"])
        t43 = l4["duration"] / max(1, l3["duration"])
        if family == "impulse":
            t_ok = 1.0 - 1e-9 <= t21 <= 3.0 + 1e-9 and 1.0 - 1e-9 <= t43 <= 3.0 + 1e-9
            add_check(
                n_checks,
                "NEELY_IMPULSE_TIME",
                "pass" if t_ok else "fail",
                "Время: t(2)/t(1) и t(4)/t(3) в 100–300%",
                f"t(2)/t(1)={t21 * 100:.1f}%, t(4)/t(3)={t43 * 100:.1f}% (2021 Q&A, включительно)",
            )
        else:
            warn = t21 > 5.0 + 1e-9 or t43 > 5.0 + 1e-9
            add_check(
                n_checks,
                "NEELY_IMPULSE_TIME",
                "na",
                "Время терминала: правило Standard не применяется",
                f"t(2)/t(1)={t21 * 100:.1f}%, t(4)/t(3)={t43 * 100:.1f}%"
                + ("; предупреждение: превышение 500% (Q&A 2021)" if warn else "; предупреждений нет"),
            )
        ranked = sorted(
            [("1", l1), ("3", l3), ("5", l5)],
            key=lambda item: item[1]["amplitude"],
            reverse=True,
        )
        longest, shortest = ranked[0][0], ranked[2][0]
        retr2 = l2["amplitude"] / l1["amplitude"] if l1["amplitude"] > 0 else None
        retr4 = l4["amplitude"] / l3["amplitude"] if l3["amplitude"] > 0 else None
        failure = l5["amplitude"] < l4["amplitude"] - 1e-12
        truncation = sign != 0 and (points[5]["price"] - points[3]["price"]) * sign <= 0
        add_check(
            n_checks,
            "NEELY_IMPULSE_FAILURE_5",
            "watch" if (failure or truncation) else "pass",
            "5-я: неудача/усечение",
            ("W5 короче W4 — failed fifth wave; " if failure else "")
            + ("конец W5 не превысил конец W3 — усечение; " if truncation else "")
            + ("вариант допустим" if (failure or truncation) else "W5 длиннее W4 и выходит за конец W3"),
        )
        if family == "impulse" and longest == "1":
            ok_1st = retr2 is not None and retr2 < 0.382 - 1e-9 and shortest == "5"
            add_check(
                n_checks,
                "NEELY_IMPULSE_SHAPE_1ST",
                "pass" if ok_1st else "fail",
                "Форма 1-го растяжения",
                f"W2/W1={_fmt(retr2)} (нужно <38.2%), кратчайшая — W{shortest} (нужна W5)",
            )
        else:
            add_check(n_checks, "NEELY_IMPULSE_SHAPE_1ST", "na", "Форма 1-го растяжения", "растянута не W1")
        if family == "impulse" and longest == "5":
            c2, c4 = l2["children"], l4["children"]
            ok_5th = c4 > c2 and l4["duration"] > l2["duration"] and retr4 is not None and retr2 is not None and retr4 > retr2 + 1e-9
            add_check(
                n_checks,
                "NEELY_IMPULSE_SHAPE_5TH",
                "pass" if ok_5th else "fail",
                "Форма 5-го растяжения: W4 сложнее и глубже W2",
                f"сложность W2/W4 {c2}/{c4}, время {l2['duration']}/{l4['duration']}, ретейсмент {_fmt(retr2)}/{_fmt(retr4)}",
            )
        else:
            add_check(n_checks, "NEELY_IMPULSE_SHAPE_5TH", "na", "Форма 5-го растяжения", "растянута не W5")
        if family == "terminal":
            if longest == "1":
                ok_term = l5["amplitude"] < l3["amplitude"] - 1e-12 and l5["amplitude"] <= 0.618 * l3["amplitude"] + 1e-9
                term_detail = f"W1 длиннейшая; W5/W3={_fmt(l5['amplitude'] / l3['amplitude'] if l3['amplitude'] > 0 else None)} (нужно <W3 и ≤61.8% W3)"
            elif longest == "5":
                span13 = abs(points[3]["price"] - points[0]["price"])
                sum13 = l1["amplitude"] + l3["amplitude"]
                ok_term = (l5["amplitude"] >= span13 - 1e-9 or l5["amplitude"] >= sum13 - 1e-9) and l3["amplitude"] <= 1.618 * l1["amplitude"] + 1e-9
                term_detail = f"W5 длиннейшая; span(W1→W3)={_r3(span13)}, W1+W3={_r3(sum13)}, W5={_r3(l5['amplitude'])}, W3/W1={_fmt(l3['amplitude'] / l1['amplitude'] if l1['amplitude'] > 0 else None)} (≤161.8%)"
            else:
                ok_term = l5["amplitude"] <= 0.618 * l3["amplitude"] + 1e-9
                term_detail = f"W3 длиннейшая; W5/W3={_fmt(l5['amplitude'] / l3['amplitude'] if l3['amplitude'] > 0 else None)} (≤61.8%)"
            add_check(n_checks, "NEELY_TERMINAL_SHAPE", "pass" if ok_term else "fail", "Форма терминала", term_detail)
        else:
            add_check(n_checks, "NEELY_TERMINAL_SHAPE", "na", "Форма терминала", "не терминальный импульс")

    elif family == "zigzag" and len(legs) >= 3:
        a, b, c = legs[:3]
        sign = a["direction"]
        rb = b["amplitude"] / a["amplitude"] if a["amplitude"] > 0 else None
        rc_a = c["amplitude"] / a["amplitude"] if a["amplitude"] > 0 else None
        c_passes = sign != 0 and (points[3]["price"] - points[1]["price"]) * sign > 0
        t_ok = b["duration"] >= a["duration"] and c["duration"] <= a["duration"] + b["duration"]
        z_ok = (
            rb is not None
            and 0.01 - 1e-9 <= rb <= 0.618 + 1e-9
            and rc_a is not None
            and rc_a >= 0.382 - 1e-9
            and c_passes
            and t_ok
        )
        limit21 = 1.618 * max(a["amplitude"], b["amplitude"]) >= c["amplitude"] - 1e-9
        add_check(
            n_checks,
            "NEELY_ZIGZAG_RULES",
            "pass" if z_ok else "fail",
            "Правила зигзага",
            f"B/A={_fmt(rb)} (1–61.8%), C/A={_fmt(rc_a)}, C за концом A: {'да' if c_passes else 'нет'}, "
            f"t(B)={b['duration']}≥t(A)={a['duration']}, t(C)={c['duration']}≤t(A)+t(B)={a['duration'] + b['duration']}; "
            f"2021 Q&A лимит C≤161.8% max(A,B): {'да' if limit21 else 'нет (конфликт стандартов)'}",
        )
        if rc_a is not None and rc_a < 0.618 - 1e-9:
            z_var, z_note = "truncated (усечённый)", "подтверждение: ретейсмент ≥81% всего зигзага до пробоя конца C"
        elif rc_a is not None and rc_a <= 1.618 + 1e-9:
            z_var, z_note = "normal (нормальный)", "подтверждение: 0–B + полный ретейсмент C в срок ≤t(C)"
        else:
            z_var, z_note = "elongated (удлинённый)", "подтверждение: ≥61.8% C до пробоя конца C; сначала исключать импульс 1-2-3; обычно внутри треугольника/терминала"
        add_check(
            n_checks,
            "NEELY_ZIGZAG_VARIATION",
            "pass",
            f"Вариация зигзага: {z_var}",
            f"C/A={_fmt(rc_a)} (truncated <61.8%, normal 61.8–161.8%, elongated >161.8%); {z_note}",
        )

    elif family == "flat" and len(legs) >= 3:
        a, b, c = legs[:3]
        rb = b["amplitude"] / a["amplitude"] if a["amplitude"] > 0 else None
        rc_a = c["amplitude"] / a["amplitude"] if a["amplitude"] > 0 else None
        rc_b = c["amplitude"] / b["amplitude"] if b["amplitude"] > 0 else None
        c_retests_b = rc_b is not None and rc_b >= 1.0 - 1e-9
        f_ok = (
            rb is not None
            and rb >= 0.618 - 1e-9
            and rc_a is not None
            and 0.382 - 1e-9 <= rc_a <= 2.618 + 1e-9
            and b["duration"] >= a["duration"]
            and c["duration"] > a["duration"]
            and c["duration"] <= a["duration"] + b["duration"]
            and not (rb > 1.382 + 1e-9 and c_retests_b)
        )
        add_check(
            n_checks,
            "NEELY_FLAT_RULES",
            "pass" if f_ok else "fail",
            "Правила плоскости",
            f"B/A={_fmt(rb)} (≥61.8%), C/A={_fmt(rc_a)} (38.2–261.8%), C/B={_fmt(rc_b)}, "
            f"t(B)={b['duration']}≥t(A)={a['duration']}, t(C)={c['duration']} (нужно >t(A) и ≤t(A)+t(B)={a['duration'] + b['duration']}); "
            "B/A>138.2% не допускает полного ретеста B",
        )
        if "удлин" in subtype.lower() or "elongat" in subtype.lower() or (rc_a is not None and rc_a > 1.618 + 1e-9):
            var_name = "Удлинённая (Elongated)"
        elif rb is not None and rb > 1.0 + 1e-9:
            if c_retests_b:
                var_name = "Неправильная (Irregular)"
            elif a["to"]["price"] - 1e-12 <= c["to"]["price"] <= a["from"]["price"] + 1e-12 or min(a["from"]["price"], a["to"]["price"]) <= c["to"]["price"] <= max(a["from"]["price"], a["to"]["price"]):
                var_name = "Неправильная с неудачей (Irregular Failure)"
            elif b["amplitude"] > max(a["amplitude"], c["amplitude"]) and (_min_max_ratio(a["amplitude"], c["amplitude"]) or 0) >= 0.618 and (_min_max_ratio(a["duration"], c["duration"]) or 0) >= 0.618:
                var_name = "Бегущая (Running)"
            else:
                var_name = "Сильная B (Strong B)"
        else:
            weak = rb is not None and rb < 0.81 - 1e-9
            if not c_retests_b:
                var_name = "Слабая: двойная неудача / C-failure" if weak else "Обычная: неудача C (C-failure)"
            elif rc_b is not None and rc_b <= 1.382 + 1e-9:
                var_name = "Слабая: неудача B (B-failure)" if weak else "Обычная: общая (Common flat)"
            else:
                var_name = "Удлинённая по C/B (Elongated, C/B>138.2%)"
        add_check(
            n_checks,
            "NEELY_FLAT_VARIATION",
            "pass",
            f"Вариация плоскости: {var_name}",
            f"B/A={_fmt(rb)} (weak <81%, normal 81–100%, strong >100%), C/B={_fmt(rc_b)}; C-failure — C не ретестирует весь B; B-failure — ретестирует B, но не A",
        )

    elif family == "triangle" and len(legs) >= 5:
        a, b, c, d, e = legs[:5]
        b_over_a = b["amplitude"] / a["amplitude"] if a["amplitude"] > 0 else 0.0
        retr4 = [
            b["amplitude"] / a["amplitude"] if a["amplitude"] > 0 else 0.0,
            c["amplitude"] / b["amplitude"] if b["amplitude"] > 0 else 0.0,
            d["amplitude"] / c["amplitude"] if c["amplitude"] > 0 else 0.0,
            e["amplitude"] / d["amplitude"] if d["amplitude"] > 0 else 0.0,
        ]
        retr_count = sum(1 for r in retr4 if r >= 0.5 - 1e-9)
        lo_b, hi_b = sorted((points[1]["price"], points[2]["price"]))
        lo_d, hi_d = sorted((points[3]["price"], points[4]["price"]))
        overlap_bd = min(hi_b, hi_d) > max(lo_b, lo_d) + 1e-12
        u1, u3, u4 = points[1]["unit"], points[3]["unit"], points[4]["unit"]
        if u3 != u1:
            ac_at_d = points[1]["price"] + (points[3]["price"] - points[1]["price"]) * (u4 - u1) / float(u3 - u1)
        else:
            ac_at_d = points[3]["price"]
        sign = a["direction"]
        d_ok = not ((sign == 1 and points[4]["price"] >= ac_at_d) or (sign == -1 and points[4]["price"] <= ac_at_d))
        t_ok = e["duration"] <= b["duration"] + c["duration"] + d["duration"]
        tri_ok = (
            0.382 - 1e-9 <= b_over_a <= 2.618 + 1e-9
            and retr_count >= 3
            and overlap_bd
            and d_ok
            and t_ok
        )
        add_check(
            n_checks,
            "NEELY_TRIANGLE_RULES",
            "pass" if tri_ok else "fail",
            "Правила треугольника",
            f"B/A={_fmt(b_over_a)} (38.2–261.8%), ретейсмент ≥50% у {retr_count} из 4 ног (нужно ≥3), "
            f"B/D перекрытие: {'да' if overlap_bd else 'нет'}, D не пробивает A–C: {'да' if d_ok else 'нет'}, "
            f"t(E)={e['duration']}≤t(B)+t(C)+t(D)={b['duration'] + c['duration'] + d['duration']}",
        )
        odd = [("A", a), ("C", c), ("E", e)]
        longest_tri = max(odd, key=lambda item: item[1]["amplitude"])[0]
        if longest_tri == "A":
            tri_kind = "Contracting (A длиннейшая)"
            constraints = f"E — самая маленькая из 5: {e['amplitude'] <= min(x['amplitude'] for x in (a, b, c, d, e)) + 1e-12}; t(C)≥t(A): {c['duration'] >= a['duration']}"
        elif longest_tri == "C":
            tri_kind = "Neutral (C длиннейшая)"
            constraints = f"A/C={_fmt(a['amplitude'] / c['amplitude'] if c['amplitude'] > 0 else None)} и E/C={_fmt(e['amplitude'] / c['amplitude'] if c['amplitude'] > 0 else None)} (≥38.2%); C/A={_fmt(c['amplitude'] / a['amplitude'] if a['amplitude'] > 0 else None)} (обычно ≤161.8%, до 261.8%)"
        else:
            tri_kind = "Expanding (E длиннейшая)"
            constraints = f"C/A={_fmt(c['amplitude'] / a['amplitude'] if a['amplitude'] > 0 else None)} (101–161.8%, редко до 261.8%); E>C>A: {e['amplitude'] > c['amplitude'] > a['amplitude']}"
        add_check(
            n_checks,
            "NEELY_TRIANGLE_CLASSIFICATION",
            "pass",
            f"Тип треугольника: {tri_kind}",
            f"тип определяется только самой длинной из A/C/E (A → Contracting, C → Neutral, E → Expanding); {constraints}",
        )
        variation = subtype.split("·")[-1].strip() if "·" in subtype else (
            "Horizontal/Irregular/Running (уточнение по B/A и наклону линий)" if longest_tri == "A" else tri_kind.split(" ")[0]
        )
        add_check(
            n_checks,
            "NEELY_TRIANGLE_VARIATION",
            "pass",
            f"Вариация треугольника: {variation}",
            "Contracting: Horizontal (B≤A, D<C, E<D, апельс в 61.8% середины A), Irregular (B>A, каждый следующий меньше), Running (B>A и длиннейшая, D>C, E<D, обе линии в одну сторону); Expanding: A или B — самая маленькая, E почти всегда длиннейшая",
        )
        widest = max(x["amplitude"] for x in (a, b, c, d, e))
        add_check(
            n_checks,
            "NEELY_TRIANGLE_THRUST",
            "pass",
            "Thrust треугольника (информационно)",
            f"ориентир 75% широчайшей ноги = {_r3(0.75 * widest)}; limiting (B/4): 75–125% для Horizontal, до ~161.8% для Running/Irregular/Expanding (2007 Q&A), 261.8% только non-limiting; время thrust 20–40% формирования — для limiting",
        )

    elif family == "diametric" and len(legs) >= 7:
        seg = legs[:7]
        times = [x["duration"] for x in seg]
        amps = [x["amplitude"] for x in seg]
        comp = sum(x["children"] for x in seg)
        a_longest_t = times[0] > max(times[1:]) + 1e-12 or (times[0] >= max(times[1:]) and times.count(times[0]) == 1)
        d_short_t = times[3] < min(times[:3] + times[4:]) - 1e-12 or (times[3] <= min(times[:3] + times[4:]) and times.count(times[3]) == 1)
        d_short_p = amps[3] < min(amps[:3] + amps[4:]) - 1e-12 or (amps[3] <= min(amps[:3] + amps[4:]) and amps.count(amps[3]) == 1)
        g_price_ok = amps[6] <= 1.618 * amps[4] + 1e-9
        g_time_ok = times[6] <= times[3] + times[4] + times[5]
        d_ok = comp <= 55 and not a_longest_t and not d_short_t and not d_short_p and g_price_ok and g_time_ok
        add_check(
            n_checks,
            "NEELY_DIAMETRIC_RULES",
            "pass" if d_ok else "fail",
            "Правила диаметрика",
            f"7 ног без X, сложность {comp}≤55; A не длиннейшая по времени: {'да' if not a_longest_t else 'нет'}; "
            f"D не кратчайшая по времени/цене: {'да' if not d_short_t and not d_short_p else 'нет'}; "
            f"G/E={_fmt(amps[6] / amps[4] if amps[4] > 0 else None)} (≤161.8%); t(G)={times[6]}≤t(D)+t(E)+t(F)={times[3] + times[4] + times[5]}",
        )
        tr = [_min_max_ratio(times[i], times[i + 1]) or 0.0 for i in range(6)]
        bad_09 = sum(1 for r in tr if r <= 0.618 + 1e-9)
        pass_09 = bad_09 <= 1
        add_check(
            n_checks,
            "NEELY_DIAMETRIC_TIME_2009",
            "pass" if pass_09 else "fail",
            "Время диаметрика (2009 Q&A)",
            "соседние отношения времени в (61.8%, 161.8%), ≤1 исключение: "
            + ", ".join(f"{100 * r:.1f}%" for r in tr)
            + f"; исключений {bad_09}",
        )
        pass_22 = all((1.0 - r) <= 0.15 + 1e-9 for r in tr)
        add_check(
            n_checks,
            "NEELY_DIAMETRIC_TIME_2022",
            "pass" if pass_22 else "fail",
            "Время диаметрика (2022 Q&A)",
            "разница времени соседних ног 0–15%: " + ", ".join(f"{100 * (1 - r):.1f}%" for r in tr),
        )
        first_half = (amps[0] + amps[1]) / 2.0
        second_half = (amps[5] + amps[6]) / 2.0
        if amps[3] > first_half and amps[3] > second_half:
            shape, shape_ok = "Bow-Tie (расширение a–d → сжатие к g)", True
        elif amps[3] < first_half and amps[3] < second_half:
            shape, shape_ok = "Diamond (сжатие a–d → расширение к g)", True
        else:
            shape, shape_ok = "частичное соответствие формы", False
        add_check(
            n_checks,
            "NEELY_DIAMETRIC_SHAPE",
            "pass" if shape_ok else "watch",
            "Форма диаметрика",
            shape + "; по цене соседние ноги обычно ретестируют >61.8% предыдущей; b–d и d–f перекрытие не обязательно",
        )

    elif family == "symmetrical" and len(legs) >= 9:
        seg = legs[:9]
        amps = [x["amplitude"] for x in seg]
        times = [x["duration"] for x in seg]
        comp = sum(x["children"] for x in seg)

        def _within_10(values: Sequence[float]) -> bool:
            lo, hi = min(values), max(values)
            return lo > 0 and hi <= 1.10 * lo + 1e-9

        odd_p = [amps[i] for i in (0, 2, 4, 6, 8)]
        even_p = [amps[i] for i in (1, 3, 5, 7)]
        odd_t = [times[i] for i in (0, 2, 4, 6, 8)]
        even_t = [times[i] for i in (1, 3, 5, 7)]
        same_ok = _within_10(odd_p) and _within_10(even_p) and _within_10(odd_t) and _within_10(even_t)
        e_short_p = amps[4] < min(amps) - 1e-12 or (amps[4] <= min(amps) and amps.count(amps[4]) == 1)
        e_short_t = times[4] < min(times) - 1e-12 or (times[4] <= min(times) and times.count(times[4]) == 1)
        i_price_ok = amps[8] <= 1.618 * amps[6] + 1e-9
        i_time_ok = times[8] <= times[5] + times[6] + times[7]
        sym_ok = same_ok and not e_short_p and not e_short_t and i_price_ok and i_time_ok
        add_check(
            n_checks,
            "NEELY_SYMMETRICAL_RULES",
            "pass" if sym_ok else "fail",
            "Правила симметрика",
            f"9 ног без X; однонаправленные ноги 0–10% по цене и времени: {'да' if same_ok else 'нет'} "
            f"(A,C,E,G,I цена {_r3(min(odd_p))}–{_r3(max(odd_p))}, время {min(odd_t)}–{max(odd_t)}; "
            f"B,D,F,H цена {_r3(min(even_p))}–{_r3(max(even_p))}, время {min(even_t)}–{max(even_t)}); "
            f"E не кратчайшая по цене/времени: {'да' if not e_short_p and not e_short_t else 'нет'}; "
            f"I/G={_fmt(amps[8] / amps[6] if amps[6] > 0 else None)} (≤161.8%); t(I)={times[8]}≤t(F)+t(G)+t(H)={times[5] + times[6] + times[7]}",
        )
        add_check(
            n_checks,
            "NEELY_SYMMETRICAL_COMPLEXITY",
            "pass" if comp <= 257 else "watch",
            "Сложность симметрика (рабочий экран)",
            f"{comp} моноволн на текущем ТФ"
            + (" ≤257" if comp <= 257 else " >257: пересчитать на ТФ примерно ×5 (дневной → недельный)"),
        )

    elif family == "combination" and len(legs) >= 3:
        n_combo = 5 if len(legs) >= 5 and len(chosen) >= 5 else 3
        seg = legs[:n_combo]
        labels = [label for _, label in chosen][:n_combo]
        x_positions = [1, 3] if n_combo == 5 else [1]
        x_rows: List[Dict[str, Any]] = []
        x_limits_ok = True
        x_type_ok = True
        for k in x_positions:
            prior, x = seg[k - 1], seg[k]
            p_ratio = x["amplitude"] / prior["amplitude"] if prior["amplitude"] > 0 else None
            t_ratio = x["duration"] / max(1, prior["duration"])
            c_ratio = x["children"] / max(1, prior["children"])
            limits_ok = t_ratio <= 1.0 + 1e-9 and c_ratio <= 1.0 + 1e-9 and p_ratio is not None and p_ratio <= 1.618 + 1e-9
            if p_ratio is None:
                x_type = "none"
            elif p_ratio < 0.618 - 1e-9:
                x_type = "small"
            elif p_ratio > 1.0 + 1e-9:
                x_type = "large"
            else:
                x_type = "none"
            x_limits_ok = x_limits_ok and limits_ok
            x_type_ok = x_type_ok and x_type != "none"
            x_rows.append(
                {
                    "prior": prior["label"],
                    "x": labels[k] if k < len(labels) else "X",
                    "priceRatio": _r3(p_ratio),
                    "timeRatio": _r3(t_ratio),
                    "monowaveRatio": _r3(c_ratio),
                    "limitsOk": limits_ok,
                    "type": x_type,
                }
            )
        add_check(
            n_checks,
            "NEELY_X_WAVE_LIMITS_2020",
            "pass" if x_limits_ok else "fail",
            "Лимиты X-волны (2020 Q&A)",
            "; ".join(
                f"X после {row['prior']}: цена {_fmt(row['priceRatio'])} (≤161.8%), время {_fmt(row['timeRatio'])} (≤100%), моноволн {_fmt(row['monowaveRatio'])} (≤100%)"
                for row in x_rows
            ),
        )
        add_check(
            n_checks,
            "NEELY_X_WAVE_SMALL_LARGE",
            "pass" if x_type_ok else "fail",
            "Тип X-волны (малая/большая)",
            "; ".join(
                f"X после {row['prior']}: {row['priceRatio']} — "
                + ("малая X (<61.8%)" if row["type"] == "small" else ("большая X (2020 >100%…≤161.8%; книга ≥161.8%)" if row["type"] == "large" else "61.8–100%: комплексной коррекции нет"))
                for row in x_rows
            ),
        )
        w_ok = (len(chosen) >= 3 and chosen[0][0].complexity >= 3 and chosen[2][0].complexity >= 3) if family == "combination" else True
        if n_combo == 5 and len(chosen) >= 5:
            w_ok = w_ok and chosen[4][0].complexity >= 3
        shape_ok = len(chosen) == n_combo and "".join(labels) == ("WXY" if n_combo == 3 else "WXYXZ")
        if shape_ok and x_limits_ok and x_type_ok and w_ok:
            combo_status = "pass"
            combo_detail = "W/Y/Z — стандартные коррекции (:3), X — коррекция-связка; треугольник только последний и только contracting"
        elif shape_ok and x_limits_ok and x_type_ok:
            combo_status = "watch"
            combo_detail = "X-лимиты соблюдены, но внутренняя сложность W/Y/Z (<3 моноволн или не проверена) не подтверждает стандартную коррекцию"
        else:
            combo_status = "fail"
            combo_detail = "нарушены X-лимиты, форма или тип X"
        add_check(
            n_checks,
            "NEELY_COMBINATION_RULES",
            combo_status,
            f"Сложная коррекция {'W–X–Y' if n_combo == 3 else 'W–X–Y–X–Z'}",
            combo_detail + "; треугольник в W/Y перед продолжением не допускается; running-комбинации и комбинации с треугольником в конце не заканчиваются на экстремуме",
        )
        rule_ids.add("ADAPTATION_COMBINATION_STRUCTURE_UNCHECKED")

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
    elif family in ("triangle", "diametric", "symmetrical") and len(legs) >= 4:
        alternation = {
            "pair": ["B", "D"],
            "rule": "QOW_6_3855",
            "standardBGreater": family == "triangle" and "expanding" not in subtype.lower() and "расшир" not in subtype.lower(),
            **_alternation_of(legs[1], legs[3]),
        }
    elif family in ("zigzag", "flat") and len(legs) >= 2:
        alternation = {
            "pair": ["A", "B"],
            "adaptation": "ADAPTATION_ALTERNATION_CORRECTION_PAIR",
            **_alternation_of(legs[0], legs[1]),
        }
    elif family == "combination" and len(legs) >= 3:
        alternation = {"pair": ["W", "Y"], **_alternation_of(legs[0], legs[2])}
    alt_detail = _alternation_detail(alternation) if alternation["pair"] else "пара не определена"
    if alternation["pair"]:
        alt_status = "pass" if alternation["alternate"] else "watch"
        alt_text = "Альтернация " + "/".join(alternation["pair"])
        if alternation.get("rule") == "QOW_6_3855":
            alt_detail += "; B/D по цене и времени (QOW 6/3855): Standard — B>D для contracting, B<D для expanding/neutral; Reverse — наоборот"
            rule_ids.add("QOW_6_3855")
        if alternation.get("adaptation"):
            rule_ids.add(alternation["adaptation"])
            alt_detail += "; рабочая пара A/B (адаптация, не формальная пара Нили)"
        add_check(e_checks, "ELLIOTT_ALTERNATION", alt_status, alt_text, alt_detail)
        add_check(n_checks, "NEELY_ALTERNATION", alt_status, alt_text, alt_detail)
        rule_ids.add("NEELY_ALTERNATION_THRESHOLD")
    else:
        add_check(e_checks, "ELLIOTT_ALTERNATION", "na", "Альтернация", "недостаточно волн")
        add_check(n_checks, "NEELY_ALTERNATION", "na", "Альтернация", "недостаточно волн")

    # ------------------------- Нили: Equality -------------------------
    equality: Dict[str, Any] = {"status": "na"}

    def _equality_pair(leg_a: Dict[str, Any], leg_b: Dict[str, Any]) -> Tuple[Optional[float], Optional[float], bool, bool]:
        p = _min_max_ratio(leg_a["amplitude"], leg_b["amplitude"])
        t = _min_max_ratio(leg_a["duration"], leg_b["duration"])
        return (
            p,
            t,
            p is not None and any(_near(p, target) for target in EQUAL_TARGETS),
            t is not None and any(_near(t, target) for target in EQUAL_TARGETS),
        )

    if family == "impulse" and has5:
        actionary = sorted(
            [{"label": "1", "leg": legs[0]}, {"label": "3", "leg": legs[2]}, {"label": "5", "leg": legs[4]}],
            key=lambda item: item["leg"]["amplitude"],
            reverse=True,
        )
        extended, second, shortest_item, pair = actionary[0], actionary[1], actionary[2], actionary[1:]
        book_sig = second["leg"]["amplitude"] > 0 and extended["leg"]["amplitude"] / second["leg"]["amplitude"] >= EXTENSION_MIN
        qa_sig = shortest_item["leg"]["amplitude"] > 0 and extended["leg"]["amplitude"] / shortest_item["leg"]["amplitude"] >= EXTENSION_MIN
        significant = book_sig or qa_sig
        price_ratio, time_ratio, price_related, time_related = _equality_pair(pair[0]["leg"], pair[1]["leg"])
        passed = significant and (price_related or time_related)
        equality = {
            "status": "computed",
            "extended": extended["label"],
            "significant": significant,
            "standard": "book" if book_sig else ("qa2006" if qa_sig else "none"),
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
    elif family in ("zigzag", "flat") and len(legs) >= 3:
        p, t, pr, tr = _equality_pair(legs[0], legs[2])
        passed = pr or tr
        equality = {
            "status": "computed",
            "pair": [legs[0]["label"], legs[2]["label"]],
            "priceRatio": _r3(p),
            "timeRatio": _r3(t),
            "priceRelated": pr,
            "timeRelated": tr,
            "pass": passed,
        }
        eq_text = "Равенство " + "/".join(equality["pair"])
        eq_detail = f"actionary-волны коррекции; цена {_r3(p)}" + (" ✓" if pr else " ✗") + f", время {_r3(t)}" + (" ✓" if tr else " ✗")
    elif family == "combination" and len(legs) >= 3:
        p, t, pr, tr = _equality_pair(legs[0], legs[2])
        passed = pr or tr
        equality = {
            "status": "computed",
            "pair": ["W", "Y"],
            "priceRatio": _r3(p),
            "timeRatio": _r3(t),
            "priceRelated": pr,
            "timeRelated": tr,
            "pass": passed,
        }
        eq_text = "Равенство W/Y"
        eq_detail = f"коррекции W и Y; цена {_r3(p)}" + (" ✓" if pr else " ✗") + f", время {_r3(t)}" + (" ✓" if tr else " ✗")
    elif family == "triangle" and len(legs) >= 5:
        pair_rows = []
        for i, j in ((0, 2), (2, 4), (0, 4)):
            p, t, pr, tr = _equality_pair(legs[i], legs[j])
            pair_rows.append(
                {
                    "pair": [legs[i]["label"], legs[j]["label"]],
                    "priceRatio": _r3(p),
                    "timeRatio": _r3(t),
                    "priceRelated": pr,
                    "timeRelated": tr,
                    "pass": pr or tr,
                }
            )
        best = next((row for row in pair_rows if row["pass"]), pair_rows[0])
        passed = any(row["pass"] for row in pair_rows)
        equality = {"status": "computed", "pairs": pair_rows, **best}
        eq_text = "Равенство " + "/".join(equality["pair"])
        eq_detail = f"actionary-волны треугольника (A/C, C/E, A/E): " + ", ".join(
            "/".join(row["pair"]) + f" цена {row['priceRatio']}, время {row['timeRatio']}" + (" ✓" if row["pass"] else "")
            for row in pair_rows
        )
    else:
        add_check(n_checks, "NEELY_EQUALITY", "na", "Равенство", "правило относится к импульсным и коррекционным actionary-парам; для данного семейства не применяется")
    if equality.get("status") == "computed":
        add_check(n_checks, "NEELY_EQUALITY", "pass" if equality["pass"] else "watch", eq_text, eq_detail)
        rule_ids.add("NEELY_EQUALITY_TOLERANCE")

    # ------------------------- Нили: Power Ratings (информационно) -------------------------
    last_dir = legs[-1]["direction"] if legs else 0
    rating = _power_rating(family, subtype, last_dir, len(legs)) if last_dir else None
    power_rating: Optional[Dict[str, Any]] = None
    if rating is not None:
        power_rating = rating
        rating_detail = (
            f"«{rating['pattern']}»: рейтинг {rating['rating']:+d} "
            f"(таблица +{rating['tableRating']} для окончания ростом; паттерн закончился {rating['endedDir']})"
        )
        if rating.get("limit"):
            rating_detail += f"; лимит ретейсмента следующей волной: {rating['limit']}"
        else:
            rating_detail += f"; требование к следующей волне: {rating.get('requirement')}"
        rating_detail += "; информационно, применять после подтверждения следующей волны и компактификации"
        add_check(n_checks, "NEELY_POWER_RATINGS", "pass", "Power Ratings", rating_detail)
        rule_ids.add("ADAPTATION_POWER_RATING_MAPPING")
    else:
        add_check(
            n_checks,
            "NEELY_POWER_RATINGS",
            "na",
            "Power Ratings",
            "вне 19 паттернов Power Ratings (импульсы, терминалы, треугольники, диаметрики, симметрики, усечённый зигзаг)",
        )
        rule_ids.add("ADAPTATION_POWER_RATING_MAPPING")

    # ------------------------- Нили: структура, ретейсмент, сложность (информационно) -------------------------
    structure_sequence: Optional[Dict[str, Any]] = None
    seq_entry = STRUCTURE_SEQUENCE.get(family)
    if seq_entry:
        seq, seq_group = seq_entry
        structure_sequence = {"legs": list(seq), "group": seq_group, "perLegVerified": False}
        add_check(
            n_checks,
            "NEELY_CH3_STRUCTURE_SEQUENCE",
            "pass",
            "Структурная последовательность",
            f"{'-'.join(seq)} → {seq_group} (каноническая последовательность семейства; метки по ногам независимо не проверены)",
        )
        rule_ids.add("ADAPTATION_STRUCTURE_SEQUENCE_MAPPING")

    retracement_rule: Optional[Dict[str, Any]] = None
    if len(legs) >= 2:
        rr = _retracement_rule(legs[-2]["amplitude"], legs[-1]["amplitude"])
        if rr is not None:
            retracement_rule = {**rr, "m1": legs[-2]["label"], "m2": legs[-1]["label"]}
            add_check(
                n_checks,
                "NEELY_RETRACEMENT_RULE",
                "pass",
                f"Правило ретейсмента: {rr['rule']} ({rr['range']})",
                f"m2/m1 = {legs[-1]['label']}/{legs[-2]['label']} = {rr['ratio']}; кандидаты структуры: {rr['candidates']}; "
                "информационно, m2 — последняя завершённая нога",
            )
            rule_ids.add("ADAPTATION_RETRACEMENT_RULE_APPLICATION")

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
    complexity_level = _complexity_level_of(subdivisions)
    add_check(
        n_checks,
        "NEELY_COMPLEXITY",
        "pass" if len(legs) > 1 else "na",
        "Сложность",
        f"Level-{complexity_level}: {len(legs)} волн ({subdivisions} моноволн с учётом вложенности); "
        "формальный вложенный уровень Нили не классифицирован, оценка по числу моноволн"
        if len(legs) > 1
        else "Level-0: одна моноволна",
    )
    rule_ids.add("ADAPTATION_COMPLEXITY_LEVEL")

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
                "level": complexity_level,
                "formal": False,
            },
            "similarity": {"pairs": similar_pairs, "pass": balance_pass, "complexityPass": complexity_pass},
            "alternation": alternation,
            "equality": equality,
            "powerRating": power_rating,
            "structureSequence": structure_sequence,
            "retracementRule": retracement_rule,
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
    for tf in (focus_tf, "M15", "H1", "H4", "288m", "M5", "D1"):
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
