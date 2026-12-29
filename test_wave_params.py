# -*- coding: utf-8 -*-
import math
import unittest
from types import SimpleNamespace as N

import wave_params as wp
from neowave_engine import evaluate_confirmation
from wave_chart import Monowave, WaveChart

BASE = 1767225600  # 2026-01-01 UTC
PERIOD = 60


def _bars(anchors):
    last = anchors[-1][0]
    out = []
    for i in range(last + 1):
        k = 0
        while k + 1 < len(anchors) and anchors[k + 1][0] < i:
            k += 1
        ax, ap = anchors[k]
        if k + 1 < len(anchors):
            bx, bp = anchors[k + 1]
            price = ap if bx == ax else ap + (bp - ap) * (i - ax) / (bx - ax)
        else:
            price = ap
        out.append(N(timestamp=BASE + i * PERIOD, open=price, high=price + 0.001, low=price - 0.001, close=price, volume=1))
    return out


def _monowave(index, unit_a, price_a, unit_b, price_b):
    da = price_b - price_a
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
        time_units=max(1, unit_b - unit_a),
        price_change=da,
        abs_price=abs(da),
        log2_change=math.log2(price_b / price_a),
        abs_log2=abs(math.log2(price_b / price_a)),
        speed_log2=abs(math.log2(price_b / price_a)) / max(1, unit_b - unit_a),
        complexity=1,
    )


def _case(pattern, anchors, labels):
    legs = [_monowave(i, anchors[i][0], anchors[i][1], anchors[i + 1][0], anchors[i + 1][1]) for i in range(len(anchors) - 1)]
    chart = WaveChart("M15", PERIOD, [], legs, legs, legs)
    candidate = N(
        code=pattern,
        pattern=pattern,
        subtype="",
        labels=[(anchors[i + 1][0], anchors[i + 1][1], labels[i]) for i in range(len(labels))],
    )
    return wp.wave_parameters(candidate, chart, _bars(anchors))


def _legs(anchors):
    return [_monowave(i, anchors[i][0], anchors[i][1], anchors[i + 1][0], anchors[i + 1][1]) for i in range(len(anchors) - 1)]


def _post(unit_closes):
    return [
        N(timestamp=BASE + unit * PERIOD, open=close, high=close + 0.01, low=close - 0.01, close=close, volume=1)
        for unit, close in unit_closes
    ]


def _status(params, system, rule_id):
    checks = params["elliott"]["checks"] if system == "e" else params["neely"]["checks"]
    return next((c["status"] for c in checks if c["id"] == rule_id), None)


def _impulse(overrides=None):
    a = {"origin": (0, 100), "w1": (10, 110), "w2": (20, 104), "w3": (40, 131), "w4": (65, 122), "w5": (85, 132)}
    a.update(overrides or {})
    return [a[k] for k in ("origin", "w1", "w2", "w3", "w4", "w5")]


class WaveParamsTests(unittest.TestCase):
    def test_impulse_elliott_and_neely_measured_from_same_pivots(self):
        anchors = _impulse()
        params = _case("IMPULSE_UP_5_ABC_DONE", anchors, ["1", "2", "3", "4", "5"])
        self.assertIsNotNone(params)
        self.assertEqual([r["pair"] for r in params["elliott"]["ratios"]], ["2/1", "3/2", "4/3", "5/4"])
        self.assertEqual(_status(params, "e", "ELLIOTT_W2_NO_BREAK"), "pass")
        self.assertEqual(_status(params, "e", "ELLIOTT_W3_NOT_SHORTEST"), "pass")
        self.assertEqual(_status(params, "e", "ELLIOTT_W4_NO_OVERLAP"), "pass")
        self.assertEqual(_status(params, "e", "ELLIOTT_ALTERNATION"), "pass")
        self.assertEqual(_status(params, "e", "ELLIOTT_FIBONACCI"), "pass")
        self.assertEqual(_status(params, "e", "ELLIOTT_CHANNELING"), "pass")
        self.assertEqual(_status(params, "n", "NEELY_EXTENSION"), "pass")
        self.assertEqual("/".join(params["neely"]["alternation"]["pair"]), "2/4")
        self.assertTrue(params["neely"]["alternation"]["aspects"]["severity"]["alternates"])
        self.assertEqual(_status(params, "n", "NEELY_ALTERNATION"), "pass")
        self.assertEqual(params["neely"]["equality"]["extended"], "3")
        self.assertEqual(params["neely"]["equality"]["pair"], ["1", "5"])
        self.assertTrue(params["neely"]["equality"]["priceRelated"])
        self.assertTrue(params["neely"]["equality"]["pass"])
        self.assertTrue(params["neely"]["similarity"]["pass"])
        self.assertEqual(params["neely"]["proportion"]["period"], "Directional")
        self.assertFalse(params["neely"]["channeling"]["broken"])
        self.assertTrue(params["neely"]["channeling"]["confirmsWave2"])
        self.assertEqual(params["neely"]["neutrality"]["status"], "alternatives")
        self.assertEqual(params["neely"]["qow"]["models"], ["impulse"])
        self.assertEqual(params["elliott"]["degree"]["timeframe"], "M15")
        self.assertFalse(params["elliott"]["degree"]["formal"])
        for rule_id in params["ruleIds"]:
            self.assertIn(rule_id, wp.WAVE_RULES)
            self.assertIn(wp.WAVE_RULES[rule_id]["kind"], ("rule", "adaptation", "heuristic"))
        text = wp.format_wave_params_html(params)
        self.assertIn("Эллиотт: <b>импульс</b>", text)
        self.assertIn("Нили: <b>импульс (:5)</b>", text)
        self.assertIn("Равенство 1/5", text)
        summary = wp.wave_params_summary(params)
        self.assertNotIn("\n", summary)
        self.assertIn("жёстких нарушений нет", summary)

    def test_impulse_violations_fail_hard_elliott_rules_and_flag_short_third(self):
        broken_anchors = _impulse({"w2": (20, 99)})
        broken = _case("IMPULSE_UP", broken_anchors, ["1", "2", "3", "4", "5"])
        w2 = next(c for c in broken["elliott"]["checks"] if c["id"] == "ELLIOTT_W2_NO_BREAK")
        self.assertEqual(w2["status"], "fail")
        self.assertTrue(w2["hard"])
        self.assertIn("нарушения правил: 2-я не заходит за старт 1-й", wp.wave_params_summary(broken))

        short_anchors = _impulse({"w1": (10, 130), "w2": (20, 120), "w3": (40, 132), "w4": (65, 125), "w5": (95, 180)})
        short = _case("IMPULSE_UP", short_anchors, ["1", "2", "3", "4", "5"])
        self.assertEqual(_status(short, "e", "ELLIOTT_W3_NOT_SHORTEST"), "fail")
        self.assertEqual(_status(short, "e", "ELLIOTT_W4_NO_OVERLAP"), "fail")
        self.assertEqual(short["neely"]["equality"]["extended"], "5")
        self.assertEqual(short["neely"]["equality"]["pair"], ["1", "3"])
        self.assertEqual("/".join(short["neely"]["alternation"]["pair"]), "2/4")

    def test_diagonal_and_corrective_families_keep_their_own_checks(self):
        diag = [(0, 100), (10, 110), (20, 104), (35, 118), (50, 108), (65, 120)]
        diagonal = _case("DIAGONAL_UP", diag, ["1", "2", "3", "4", "5"])
        self.assertEqual(_status(diagonal, "e", "ELLIOTT_W4_NO_OVERLAP"), "na")
        self.assertEqual(_status(diagonal, "e", "ELLIOTT_DIAGONAL_OVERLAP"), "pass")
        self.assertEqual(_status(diagonal, "n", "NEELY_TERMINAL_IMPULSE"), "pass")
        self.assertEqual(_status(diagonal, "n", "NEELY_EQUALITY"), "na")

        zig = [(0, 100), (10, 120), (20, 110), (30, 130)]
        zigzag = _case("ABC_UP", zig, ["A", "B", "C"])
        self.assertEqual(zigzag["elliott"]["family"], "zigzag")
        self.assertEqual(_status(zigzag, "e", "ELLIOTT_ZIGZAG_SHAPE"), "pass")
        self.assertEqual("/".join(zigzag["neely"]["alternation"]["pair"]), "A/B")
        self.assertEqual(zigzag["neely"]["proportion"]["period"], "Directional")

        flat = [(0, 100), (10, 90), (20, 101), (30, 79)]
        flat_params = _case("FLAT_REGULAR_DOWN", flat, ["A", "B", "C"])
        self.assertEqual(flat_params["elliott"]["family"], "flat")
        self.assertEqual(_status(flat_params, "e", "ELLIOTT_FLAT_PROPORTION"), "fail")
        self.assertFalse(next(c for c in flat_params["elliott"]["checks"] if c["id"] == "ELLIOTT_FLAT_PROPORTION")["hard"])
        flat_alt = next(c for c in flat_params["neely"]["checks"] if c["id"] == "NEELY_ALTERNATION")
        self.assertEqual(flat_alt["status"], "watch")
        self.assertTrue(flat_alt["hard"])

        tri = [(0, 100), (10, 120), (20, 90), (30, 115), (40, 95), (50, 110)]
        triangle = _case("TRIANGLE_CONTRACTING", tri, ["A", "B", "C", "D", "E"])
        self.assertEqual(triangle["elliott"]["family"], "triangle")
        self.assertEqual(_status(triangle, "e", "ELLIOTT_TRIANGLE_CONTRACTION"), "pass")

        wxy = [(0, 100), (10, 80), (20, 90), (30, 70)]
        combo = _case("WXY_DOWN", wxy, ["W", "X", "Y"])
        self.assertEqual(combo["elliott"]["family"], "combination")
        self.assertEqual(_status(combo, "e", "ELLIOTT_COMBINATION_SHAPE"), "pass")
        self.assertEqual("/".join(combo["neely"]["alternation"]["pair"]), "W/Y")
        self.assertEqual(_status(combo, "n", "NEELY_EQUALITY"), "pass")
        self.assertTrue(combo["neely"]["equality"]["priceRelated"])

    def test_channel_break_without_618_of_wave_one_shifts_wave_two_conclusion(self):
        anchors = _impulse({"w3": (40, 109), "w4": (65, 106), "w5": (85, 108)})
        params = _case("IMPULSE_UP", anchors, ["1", "2", "3", "4", "5"])
        self.assertTrue(params["neely"]["channeling"]["broken"])
        self.assertLess(params["neely"]["channeling"]["wave3Ratio"], 0.618)
        self.assertFalse(params["neely"]["channeling"]["confirmsWave2"])
        self.assertEqual(_status(params, "n", "NEELY_CHANNELING"), "fail")
        self.assertEqual(_status(params, "e", "ELLIOTT_CHANNELING"), "fail")

    def test_unknown_pattern_and_missing_chart_return_none(self):
        self.assertIsNone(wp.wave_parameters(N(code="UNKNOWN", labels=[]), WaveChart("M15", 900, [], [], [], [])))
        self.assertIsNone(wp.wave_parameters(None, None))
        self.assertEqual(wp.format_wave_params_html(None), "")
        self.assertEqual(wp.wave_params_summary(None), "")

    def test_impulse_confirmation_two_stages_within_wave5_time(self):
        legs = _legs([(0, 100), (10, 120), (20, 114), (30, 141), (40, 131), (50, 142)])
        cand = N(code="IMPULSE", pattern="IMPULSE")
        res = evaluate_confirmation(cand, legs, _post([(50, 138)]), PERIOD)
        self.assertEqual((res["status"], res["stage"], res["direction"]), ("watch", 1, -1))
        res = evaluate_confirmation(cand, legs, _post([(50, 138), (55, 130)]), PERIOD)
        self.assertEqual((res["status"], res["stage"]), ("pass", 2))
        self.assertEqual(res["ruleId"], "NEELY_CH6_IMPULSE_CONFIRMATION")
        res = evaluate_confirmation(cand, legs, _post([(62, 130)]), PERIOD)
        self.assertEqual((res["status"], res["stage"]), ("fail", 0))

    def test_correction_confirmation_order_follows_b_vs_a(self):
        # B shorter than A -> 0-B line break first, then full retracement of C.
        zig = _legs([(0, 100), (10, 90), (20, 93), (40, 80)])
        cand = N(code="ZIGZAG", pattern="ZIGZAG")
        res = evaluate_confirmation(cand, zig, _post([(40, 89)]), PERIOD)
        self.assertEqual((res["status"], res["stage"], res["direction"]), ("watch", 1, 1))
        res = evaluate_confirmation(cand, zig, _post([(40, 89), (42, 94)]), PERIOD)
        self.assertEqual((res["status"], res["stage"]), ("pass", 2))
        self.assertEqual(res["ruleId"], "NEELY_CH6_CORRECTION_CONFIRMATION")
        res = evaluate_confirmation(cand, zig, _post([(60, 89)]), PERIOD)
        self.assertEqual(res["status"], "fail")
        # B longer than A -> wave C is retraced first, then the 0-B line breaks.
        flat = _legs([(0, 100), (10, 90), (20, 102), (40, 88)])
        cand = N(code="FLAT", pattern="FLAT")
        res = evaluate_confirmation(cand, flat, _post([(40, 103)]), PERIOD)
        self.assertEqual((res["status"], res["stage"]), ("watch", 1))
        res = evaluate_confirmation(cand, flat, _post([(40, 103), (42, 105)]), PERIOD)
        self.assertEqual((res["status"], res["stage"]), ("pass", 2))

    def test_contracting_triangle_bd_break_then_thrust_before_half_duration(self):
        tri = _legs([(0, 100), (10, 120), (20, 90), (30, 115), (40, 95), (50, 110)])
        cand = N(code="TRIANGLE_CONTRACTING", pattern="TRIANGLE_CONTRACTING")
        res = evaluate_confirmation(cand, tri, _post([(50, 97)]), PERIOD)
        self.assertEqual((res["status"], res["stage"]), ("watch", 1))
        res = evaluate_confirmation(cand, tri, _post([(50, 97), (60, 89)]), PERIOD)
        self.assertEqual((res["status"], res["stage"], res["direction"]), ("pass", 2, -1))
        self.assertEqual(res["ruleId"], "NEELY_CH6_TRIANGLE_CONFIRMATION")
        self.assertIn("ADAPTATION_STAGE_DEADLINE_STRICT", res["adaptationIds"])
        # Thrust arrives at/after 50% of triangle duration (25 units) -> deadline missed.
        res = evaluate_confirmation(cand, tri, _post([(50, 97), (75, 89)]), PERIOD)
        self.assertEqual((res["status"], res["stage"]), ("fail", 1))
        # Wave-e deadline (10 units) missed before the B-D break.
        res = evaluate_confirmation(cand, tri, _post([(62, 97)]), PERIOD)
        self.assertEqual((res["status"], res["stage"]), ("fail", 0))

    def test_expanding_triangle_confirmed_by_non_confirmation(self):
        tri = _legs([(0, 100), (10, 110), (20, 105), (30, 125), (40, 100), (50, 130)])
        cand = N(code="TRIANGLE_EXPANDING", pattern="TRIANGLE_EXPANDING")
        res = evaluate_confirmation(cand, tri, _post([(50, 120), (60, 120)]), PERIOD)
        self.assertEqual((res["status"], res["stage"]), ("pass", 2))
        self.assertEqual(res["ruleId"], "NEELY_CH6_EXPANDING_NON_CONFIRMATION")
        res = evaluate_confirmation(cand, tri, _post([(55, 99)]), PERIOD)
        self.assertEqual((res["status"], res["stage"]), ("fail", 0))

    def test_terminal_confirmation_retraces_whole_pattern_within_half_time(self):
        term = _legs([(0, 100), (10, 110), (20, 104), (30, 112), (40, 107), (50, 115)])
        cand = N(code="TERMINAL", pattern="TERMINAL")
        res = evaluate_confirmation(cand, term, _post([(55, 101)]), PERIOD)
        self.assertEqual((res["status"], res["stage"]), ("watch", 0))
        res = evaluate_confirmation(cand, term, _post([(50, 101), (60, 100)]), PERIOD)
        self.assertEqual((res["status"], res["stage"], res["direction"]), ("pass", 1, -1))
        self.assertEqual(res["ruleId"], "NEELY_CH10_TERMINAL_CONFIRMATION")
        res = evaluate_confirmation(cand, term, _post([(76, 99)]), PERIOD)
        self.assertEqual(res["status"], "fail")

    def test_complex_correction_confirms_through_terminal_standard_correction(self):
        legs = _legs([(0, 100), (10, 80), (20, 90), (30, 70)])
        cand = N(code="WXY_DOWN", pattern="WXY_DOWN")
        res = evaluate_confirmation(cand, legs, _post([(30, 85)]), PERIOD)
        self.assertEqual((res["status"], res["stage"], res["direction"]), ("watch", 1, 1))
        res = evaluate_confirmation(cand, legs, _post([(30, 85), (32, 91)]), PERIOD)
        self.assertEqual((res["status"], res["stage"], res["ruleId"]), ("pass", 2, "NEELY_CH6_COMPLEX_TERMINAL_CONFIRMATION"))
        self.assertIn("ADAPTATION_COMPLEX_TERMINAL_TAIL", res["adaptationIds"])
        self.assertIn("ADAPTATION_COMPLEX_TERMINAL_TAIL", wp.WAVE_RULES)
        # Last three legs do not alternate -> no terminal standard correction to confirm.
        bad = _legs([(0, 100), (10, 80), (20, 70), (30, 90)])
        res = evaluate_confirmation(cand, bad, _post([(35, 95)]), PERIOD)
        self.assertEqual(res["status"], "na")
        self.assertIn("не чередуются", res["detail"])

    def test_wave_params_puts_confirmation_check_on_closed_post_bars(self):
        params = _case("ZIGZAG", [(0, 100), (10, 90), (20, 93), (40, 80), (42, 95)], ["A", "B", "C"])
        self.assertEqual(_status(params, "n", "NEELY_CH6_CORRECTION_CONFIRMATION"), "pass")
        self.assertEqual(params["neely"]["confirmation"]["stage"], 2)
        self.assertEqual(params["neely"]["confirmation"]["direction"], 1)
        self.assertIn("ADAPTATION_CONFIRMATION_BAR_CLOSE", params["ruleIds"])
        for rule_id in params["ruleIds"]:
            self.assertIn(rule_id, wp.WAVE_RULES)

    def test_analysis_attachment_picks_requested_timeframe(self):
        params_h1 = {"elliott": {"label": "импульс"}, "neely": {"group": "импульс (:5)"}}
        analysis = N(wave_params=params_h1, wave_params_by_tf={"H1": params_h1})
        self.assertIs(wp.wave_params_for(analysis, "M15"), params_h1)
        self.assertIsNone(wp.wave_params_for(None, "M15"))
        params_d1 = {"timeframe": "D1", "elliott": {"label": "зигзаг"}, "neely": {"group": "коррекция"}}
        fallback = N(wave_params=None, wave_params_by_tf={"M15": None, "H1": None, "288m": None, "D1": params_d1})
        self.assertIs(wp.wave_params_for(fallback, "H1"), params_d1)
        self.assertIn("Параметры волн · Эллиотт + Нили</b> · D1", wp.format_wave_params_html(params_d1))


if __name__ == "__main__":
    unittest.main()
