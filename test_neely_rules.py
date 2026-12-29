# -*- coding: utf-8 -*-
import math
import unittest
from types import SimpleNamespace as N

import wave_params as wp
from neowave_engine import (
    _check_combination,
    _check_diametric_7,
    _check_impulses_5,
    _check_symmetrical_9,
    _check_zigzag_or_flat_3,
    check_similarity_and_balance,
)
from wave_chart import Monowave, WaveChart

BASE = 1767225600
PERIOD = 60


def _mw(index, unit_a, price_a, unit_b, price_b, complexity=1):
    da = price_b - price_a
    t = max(1, unit_b - unit_a)
    dlog = math.log2(price_b / price_a)
    return Monowave(
        index=index,
        start_unit=unit_a,
        end_unit=unit_b,
        start_ts=BASE + unit_a * PERIOD,
        end_ts=BASE + unit_b * PERIOD,
        start_price=price_a,
        end_price=price_b,
        start_log2=math.log2(price_a),
        end_log2=math.log2(price_b),
        direction=1 if da > 0 else -1,
        time_units=t,
        price_change=da,
        abs_price=abs(da),
        log2_change=dlog,
        abs_log2=abs(dlog),
        speed_log2=abs(dlog) / t,
        complexity=complexity,
    )


def _legs(anchors, complexities=None):
    out = []
    for i in range(len(anchors) - 1):
        cx = (complexities[i] if complexities else 1)
        out.append(_mw(i, anchors[i][0], anchors[i][1], anchors[i + 1][0], anchors[i + 1][1], cx))
    return out


def _log_legs(spec, start_price=100.0):
    """spec: [(direction, log2_amplitude, time_units, complexity), ...] — цепочка чередующихся ног."""
    out = []
    unit = 0
    price = start_price
    for i, (d, amp, t, cx) in enumerate(spec):
        nxt = price * (2.0 ** (d * amp))
        out.append(_mw(i, unit, price, unit + t, nxt, cx))
        unit += t
        price = nxt
    return out


class DetectorTests(unittest.TestCase):
    def test_similarity_and_balance_boundary_is_one_third(self):
        a = _mw(0, 0, 100.0, 10, 110.0)  # log2-амплитуда 0.1375
        third = 110.0 * (2.0 ** (math.log2(1.1) / 3.0))  # ровно 1/3 по log2-цене
        b = _mw(1, 10, 110.0, 20, third)  # ровно 1/3 по цене и времени
        self.assertTrue(check_similarity_and_balance(a, b))
        short = _mw(1, 10, 110.0, 20, 113.0)  # цена 30%, время 100% -> проходит по времени
        self.assertTrue(check_similarity_and_balance(a, short))
        fast = _mw(1, 10, 110.0, 12, third)  # цена ровно 1/3 -> проходит
        self.assertTrue(check_similarity_and_balance(a, fast))
        tiny = _mw(1, 10, 110.0, 12, 113.0)  # <1/3 и по цене, и по времени
        self.assertFalse(check_similarity_and_balance(a, tiny))

    def test_impulse_detector_valid_five_legs_and_failed_third_rejected(self):
        good = _legs([(0, 100), (10, 110), (20, 104), (40, 131), (65, 122), (85, 132)])
        res = _check_impulses_5(good)
        self.assertEqual([m.code for m in res], ["IMPULSE"])
        self.assertIn("3-е растяжение", res[0].subtype)
        self.assertEqual([l[2] for l in res[0].labels], ["1", "2", "3", "4", "5"])

        bad = _legs([(0, 100), (10, 110), (20, 104), (40, 109), (65, 106), (85, 108)])
        self.assertEqual(_check_impulses_5(bad), [])

    def test_terminal_detector_requires_overlap_and_longest_fifth_shape(self):
        # W2 [110,120] и W4 [116,135] перекрываются; W5 >= span(W1 start -> W3 end) и >= W1+W3; W3 <= 161.8% W1
        anchors = [(0, 100), (10, 120), (30, 110), (45, 135), (55, 116), (85, 170)]
        res = _check_impulses_5(_legs(anchors, [1, 1, 1, 2, 1]))
        self.assertEqual([m.code for m in res], ["TERMINAL"])
        self.assertIn("5th-Extension", res[0].subtype.replace("5-е", "5th"))
        # Без перекрытия W2/W4 и с W3 <= 161.8% W1 это был бы не терминал, а (при выполнении времени) импульс.
        no_overlap = _legs([(0, 100), (10, 130), (20, 120), (40, 140), (50, 139), (70, 145)])
        codes = [m.code for m in _check_impulses_5(no_overlap)]
        self.assertNotIn("TERMINAL", codes)

    def test_zigzag_and_flat_detectors(self):
        zig = _legs([(0, 100), (10, 120), (20, 110), (30, 130)])
        zres = _check_zigzag_or_flat_3(zig)
        self.assertEqual([m.code for m in zres], ["ZIGZAG"])
        self.assertIn("normal", zres[0].subtype)

        # t(C)=15 > t(A)=10 и <= t(A)+t(B)=20; B/A=110%, C/A=120%, C ретестирует B -> Irregular Flat
        flat = _legs([(0, 100), (10, 90), (20, 101), (35, 89)])
        fres = _check_zigzag_or_flat_3(flat)
        self.assertEqual([m.code for m in fres], ["FLAT"])
        self.assertIn("Irregular", fres[0].subtype)

        # B длиннее по времени A, но C по времени не длиннее A -> не плоскость
        no_flat = _legs([(0, 100), (10, 90), (20, 101), (30, 79)])
        self.assertEqual([m.code for m in _check_zigzag_or_flat_3(no_flat)], [])

    def test_combination_detector_requires_three_leg_corrections_and_valid_x(self):
        w = (-1, 0.30, 10, 5)
        x_small = (1, 0.12, 5, 2)   # 40% W, быстрее и проще W -> малая X
        y = (-1, 0.40, 12, 5)
        res = _check_combination(_log_legs([w, x_small, y]))
        self.assertEqual([m.code for m in res], ["COMBINATION"])
        self.assertIn("W–X–Y", res[0].subtype)
        self.assertIn("малая X", res[0].subtype)

        # W — одиночная моноволна (complexity 1) не может быть стандартной коррекцией
        self.assertEqual(_check_combination(_log_legs([(-1, 0.30, 10, 1), x_small, y])), [])
        # Y — коррекция на порядок мельче W (<1/3 и по цене, и по времени) -> нарушено Similarity & Balance W/Y
        self.assertEqual(_check_combination(_log_legs([w, x_small, (-1, 0.08, 3, 3)])), [])
        # X ретестирует 61.8–100% W -> по книге комплексной коррекции нет
        self.assertEqual(_check_combination(_log_legs([w, (1, 0.24, 5, 2), y])), [])
        # X дольше W -> нарушен лимит 2020 Q&A
        self.assertEqual(_check_combination(_log_legs([w, (1, 0.12, 11, 2), y])), [])

        # W-X-Y-X-Z: оба X малые, Y и Z — коррекции >=3 моноволн
        triple = _log_legs([w, x_small, y, (1, 0.15, 4, 3), (-1, 0.35, 15, 6)])
        ttypes = [m.subtype for m in _check_combination(triple) if "X–Z" in m.subtype]
        self.assertEqual(len(ttypes), 1)
        self.assertIn("малая X", ttypes[0])

    def test_diametric_detector_shape_limits_and_price_retracements(self):
        spec = [
            (-1, 0.30, 10, 2), (1, 0.27, 10, 2), (-1, 0.24, 10, 2), (1, 0.28, 10, 2),
            (-1, 0.23, 10, 2), (1, 0.20, 10, 2), (-1, 0.19, 10, 2),
        ]
        res = _check_diametric_7(_log_legs(spec))
        self.assertEqual([m.code for m in res], ["DIAMETRIC"])
        self.assertEqual([l[2] for l in res[0].labels], list("ABCDEFG"))
        self.assertIn("6 из 6", res[0].notes_ru[2])

        # Три коротких ретейсмента (<61.8%) -> не диаметрик
        weak = [
            (-1, 0.30, 10, 2), (1, 0.18, 10, 2), (-1, 0.28, 10, 2), (1, 0.17, 10, 2),
            (-1, 0.26, 10, 2), (1, 0.15, 10, 2), (-1, 0.24, 10, 2),
        ]
        self.assertEqual(_check_diametric_7(_log_legs(weak)), [])

        # Сложность > 55 моноволн -> пересчёт на старший ТФ
        heavy = [(d, a, t, 9) for d, a, t, _ in spec]
        self.assertEqual(_check_diametric_7(_log_legs(heavy)), [])

        # Несогласованное время соседних ног (не проходит ни 2009, ни 2022)
        times = [10, 30, 10, 30, 10, 30, 10]
        bad_time = [(d, a, times[i], 2) for i, (d, a, _, _) in enumerate(spec)]
        self.assertEqual(_check_diametric_7(_log_legs(bad_time)), [])

    def test_symmetrical_detector_same_direction_legs_within_ten_percent(self):
        spec = [
            (-1, 0.300, 10, 3), (1, 0.160, 15, 3), (-1, 0.290, 10, 3), (1, 0.165, 15, 3),
            (-1, 0.310, 10, 3), (1, 0.160, 15, 3), (-1, 0.300, 10, 3), (1, 0.162, 15, 3),
            (-1, 0.295, 10, 3),
        ]
        res = _check_symmetrical_9(_log_legs(spec))
        self.assertEqual([m.code for m in res], ["SYMMETRICAL"])
        self.assertEqual([l[2] for l in res[0].labels], list("ABCDEFGHI"))

        spread = list(spec)
        spread[2] = (-1, 0.200, 10, 3)  # C отличается от A/E/G/I более чем на 10%
        self.assertEqual(_check_symmetrical_9(_log_legs(spread)), [])


class InfoLayerTests(unittest.TestCase):
    def _case(self, code, anchors, labels, subtype=""):
        legs = _legs(anchors)
        chart = WaveChart("M15", PERIOD, [], legs, legs, legs)
        candidate = N(
            code=code,
            pattern=code,
            subtype=subtype,
            labels=[(anchors[i + 1][0], anchors[i + 1][1], labels[i]) for i in range(len(labels))],
        )
        return wp.wave_parameters(candidate, chart, None)

    def test_impulse_info_layer_structure_retracement_and_na_power_rating(self):
        anchors = [(0, 100), (10, 110), (20, 104), (40, 131), (65, 122), (85, 132)]
        params = self._case("IMPULSE_UP", anchors, ["1", "2", "3", "4", "5"])
        self.assertEqual(params["neely"]["structureSequence"]["legs"], ["5", "F3", "5", "F3", "L5"])
        self.assertEqual(params["neely"]["structureSequence"]["group"], ":5")
        self.assertIsNone(params["neely"]["powerRating"])
        self.assertEqual(params["neely"]["retracementRule"]["m2"], "5")
        self.assertEqual(params["neely"]["retracementRule"]["rule"], "R5")
        self.assertEqual(params["neely"]["complexity"]["level"], 2)
        self.assertIn("NEELY_CH3_STRUCTURE_SEQUENCE", params["ruleIds"])
        self.assertIn("NEELY_RETRACEMENT_RULE", params["ruleIds"])
        self.assertIn("ADAPTATION_POWER_RATING_MAPPING", params["ruleIds"])
        for rule_id in params["ruleIds"]:
            self.assertIn(rule_id, wp.WAVE_RULES)

    def test_corrective_info_layer_power_ratings(self):
        zig = self._case("ZIGZAG_UP", [(0, 100), (10, 120), (20, 110), (30, 130)], ["A", "B", "C"])
        self.assertEqual(zig["neely"]["powerRating"]["pattern"], "Zigzag")
        self.assertEqual(zig["neely"]["powerRating"]["rating"], 0)
        self.assertEqual(zig["neely"]["structureSequence"]["group"], ":3")
        self.assertEqual(zig["neely"]["retracementRule"]["m1"], "B")
        self.assertEqual(zig["neely"]["retracementRule"]["m2"], "C")
        self.assertEqual(zig["neely"]["retracementRule"]["rule"], "R6")  # C/B = 200% -> 161.8-261.8%

        flat = self._case("FLAT_REGULAR_DOWN", [(0, 100), (10, 90), (20, 101), (30, 79)], ["A", "B", "C"])
        self.assertEqual(flat["neely"]["structureSequence"]["legs"], ["F3", "c3", "L5"])

        combo = self._case("WXY_DOWN", [(0, 100), (10, 80), (20, 90), (30, 70)], ["W", "X", "Y"])
        self.assertEqual(combo["neely"]["powerRating"]["pattern"], "Double combination")
        # Таблица дана для окончания ростом (+2); комбинация WXY_DOWN закончилась падением -> знак инвертирован.
        self.assertEqual(combo["neely"]["powerRating"]["tableRating"], 2)
        self.assertEqual(combo["neely"]["powerRating"]["rating"], -2)
        self.assertEqual(combo["neely"]["structureSequence"]["group"], ":3")

        # Неправильная плоскость, закончившаяся падением: таблица -1 -> рейтинг +1; знак не совпадает
        # с направлением окончания, поэтому вместо лимита ретейсмента действует требование.
        irr = self._case(
            "FLAT_IRREGULAR_DOWN",
            [(0, 100), (10, 90), (20, 101), (35, 89)],
            ["A", "B", "C"],
            subtype="Неправильная Плоскость (Irregular Flat)",
        )
        self.assertEqual(irr["neely"]["powerRating"]["pattern"], "Irregular")
        self.assertEqual(irr["neely"]["powerRating"]["rating"], 1)
        self.assertFalse(irr["neely"]["powerRating"]["signMatches"])
        self.assertIsNone(irr["neely"]["powerRating"]["limit"])
        self.assertIn("терминал", irr["neely"]["powerRating"]["requirement"])


if __name__ == "__main__":
    unittest.main()
