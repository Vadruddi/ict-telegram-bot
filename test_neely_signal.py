# -*- coding: utf-8 -*-
import unittest
from types import SimpleNamespace as N

import ict_engine as ie


def _pat(code="IMPULSE", name="импульс", inval=99.0, score=80):
    return N(code=code, name_ru=name, subtype="", invalidation_price=inval, score=score, expected_next_dir=1)


class NeelySignalTests(unittest.TestCase):
    def test_setup_priority_pass_first_then_m15_to_d1(self):
        p = _pat()
        watch = {"neely": {"confirmation": {"status": "watch", "stage": 1, "direction": 1}}}
        passed = {"neely": {"confirmation": {"status": "pass", "stage": 2, "direction": -1}}}
        neo = N(primary_pattern=p)
        # pass on D1 beats watch on M15
        setup = ie._select_confirmed_setup(
            {"M15": neo, "H1": neo, "288m": neo, "D1": neo},
            {"M15": watch, "H1": watch, "288m": watch, "D1": passed},
        )
        self.assertEqual(setup[0], "D1")
        self.assertEqual(setup[5], -1)
        # both watch: M15 wins; stage 0 / na are skipped
        na = {"neely": {"confirmation": {"status": "na", "stage": 0, "direction": 1}}}
        setup = ie._select_confirmed_setup(
            {"M15": neo, "H1": neo, "288m": neo, "D1": neo},
            {"M15": na, "H1": watch, "288m": watch, "D1": passed},
        )
        self.assertEqual(setup[0], "D1")
        setup = ie._select_confirmed_setup({"M15": neo, "H1": neo}, {"M15": na, "H1": watch})
        self.assertEqual(setup[0], "H1")
        self.assertIsNone(ie._select_confirmed_setup({"M15": neo}, {"M15": na}))
        self.assertIsNone(ie._select_confirmed_setup({}, {}))

    def test_signal_levels_from_pattern_extreme_both_sides(self):
        data = N(asset="XAUUSD", display_name="Золото", last_price=100.0, futures_price=None, futures_source_label="")
        cfg = {"risk_percent": 1.0, "crypto_risk_usd": 30.0, "gold_deposit_usd": 1000.0}
        long_sig = ie._build_neely_signal(
            data, cfg, "M15", _pat(inval=99.0), {"ruleId": "R", "detail": "D"}, "watch", 1, 1, 100.0, 1.0, 0.05
        )
        self.assertIsNotNone(long_sig)
        self.assertLess(long_sig.stop_loss, 99.0)
        self.assertEqual(long_sig.tp_mode, 3)
        risk = long_sig.entry_price - long_sig.stop_loss
        self.assertAlmostEqual(long_sig.tp2, long_sig.entry_price + 2 * risk, delta=0.02)
        self.assertAlmostEqual(long_sig.tp3, long_sig.entry_price + 3 * risk, delta=0.03)
        self.assertEqual(long_sig.neely_badge, "🟡 стадия 1")

        # wrong side of invalidation -> no signal
        self.assertIsNone(
            ie._build_neely_signal(data, cfg, "M15", _pat(inval=100.5), {}, "pass", 2, 1, 100.0, 1.0, 0.05)
        )
        short_sig = ie._build_neely_signal(
            data, cfg, "M15", _pat(inval=101.0), {"ruleId": "R", "detail": "D"}, "pass", 2, -1, 100.0, 1.0, 0.05
        )
        self.assertIsNotNone(short_sig)
        self.assertGreater(short_sig.stop_loss, 101.0)
        self.assertTrue(short_sig.stop_loss > short_sig.entry_price > short_sig.tp1 > short_sig.tp2 > short_sig.tp3)
        self.assertEqual(short_sig.neely_badge, "🟢 подтверждён")
        self.assertEqual(short_sig.wave_confirmations[0], "Правило: R — D")


if __name__ == "__main__":
    unittest.main()
