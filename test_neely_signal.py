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

    def test_hard_pattern_failure_blocks_signal_but_channeling_does_not(self):
        p = _pat()
        neo = N(primary_pattern=p)
        conf = {"status": "watch", "stage": 1, "direction": 1}
        bad = {"neely": {"confirmation": conf,
                         "checks": [{"id": "NEELY_SIMILARITY_COMPLEXITY", "status": "fail", "hard": True}]}}
        self.assertIsNone(ie._select_confirmed_setup({"M15": neo}, {"M15": bad}))
        channel = {"neely": {"confirmation": conf,
                             "checks": [{"id": "NEELY_CHANNELING", "status": "fail", "hard": True}]}}
        self.assertEqual(ie._select_confirmed_setup({"M15": neo}, {"M15": channel})[0], "M15")
        for status, hard in (("fail", False), ("watch", True), ("pass", True)):
            ok = {"neely": {"confirmation": conf,
                            "checks": [{"id": "NEELY_SIMILARITY_COMPLEXITY", "status": status, "hard": hard}]}}
            self.assertEqual(ie._select_confirmed_setup({"M15": neo}, {"M15": ok})[0], "M15")
        # next TF without failures is chosen when the preferred one is invalid
        good = {"neely": {"confirmation": {"status": "watch", "stage": 1, "direction": -1}}}
        setup = ie._select_confirmed_setup({"M15": neo, "H1": neo}, {"M15": bad, "H1": good})
        self.assertEqual(setup[0], "H1")
        self.assertEqual(setup[5], -1)

    def test_adaptation_is_labelled_as_non_formal(self):
        data = N(asset="SOLUSDT", display_name="SOL (USDT)", last_price=100.0, futures_price=None, futures_source_label="")
        cfg = {"risk_percent": 1.0, "crypto_risk_usd": 30.0, "btc_deposit_usd": 1000.0}
        s = ie._build_neely_signal(
            data, cfg, "M15", _pat(inval=99.0),
            {"ruleId": "R", "detail": "D", "adaptationIds": ["ADAPTATION_COMPLEX_TERMINAL_TAIL"]},
            "watch", 1, 1, 100.0, 1.0, 0.05,
        )
        self.assertIsNotNone(s)
        self.assertTrue(any("не формальное правило Нили" in c for c in s.wave_confirmations))
        # buffer is printed with asset precision
        self.assertIn("буфер 0.15", s.stop_basis_ru)

    def test_fee_unsafe_tight_stop_is_rejected(self):
        self.assertTrue(ie._fee_safe_risk(100.0, 99.4))   # ровно 0.60% (6 комиссий) — проходит
        self.assertFalse(ie._fee_safe_risk(100.0, 99.5))  # 0.50% — мало
        self.assertFalse(ie._fee_safe_risk(100.0, 99.65))
        self.assertFalse(ie._fee_safe_risk(100.0, 99.8))
        data = N(asset="BTCUSDT", display_name="Биткоин", last_price=100.0, futures_price=None,
                 futures_source_label="")
        cfg = {"risk_percent": 1.0, "crypto_risk_usd": 30.0, "btc_deposit_usd": 1000.0}
        # ATR=1.0 -> буфер 0.15, стоп 99.75, риск 0.25% < 0.60% (6 комиссий) -> сигнала нет.
        self.assertIsNone(ie._build_neely_signal(
            data, cfg, "M15", _pat(inval=99.9), {}, "pass", 2, 1, 100.0, 1.0, 0.1,
        ))
        # ATR=4.0 -> буфер 0.60, стоп 99.30, риск 0.70% >= 0.60% -> сигнал есть.
        self.assertIsNotNone(ie._build_neely_signal(
            data, cfg, "M15", _pat(inval=99.9), {}, "pass", 2, 1, 100.0, 4.0, 0.1,
        ))

    def test_entry_drift_beyond_limit_is_rejected(self):
        self.assertTrue(ie._entry_price_ok(100.0, 100.0, 1.0))
        self.assertTrue(ie._entry_price_ok(100.29, 100.0, 1.0))
        self.assertFalse(ie._entry_price_ok(100.31, 100.0, 1.0))
        self.assertFalse(ie._entry_price_ok(99.5, 100.0, 1.0))

    def test_stage1_halves_risk_usd(self):
        data = N(asset="BTCUSDT", display_name="Биткоин", last_price=100.0, futures_price=None,
                 futures_source_label="")
        cfg = {"risk_percent": 1.0, "crypto_risk_usd": 30.0, "btc_deposit_usd": 1000.0}
        watch = ie._build_neely_signal(
            data, cfg, "M15", _pat(inval=99.0), {}, "watch", 1, 1, 100.0, 1.0, 0.05,
        )
        passed = ie._build_neely_signal(
            data, cfg, "M15", _pat(inval=99.0), {}, "pass", 2, 1, 100.0, 1.0, 0.05,
        )
        self.assertAlmostEqual(watch.risk_usd, 15.0)
        self.assertAlmostEqual(passed.risk_usd, 30.0)
        self.assertAlmostEqual(watch.risk_percent_used, 0.5)
        self.assertAlmostEqual(passed.risk_percent_used, 1.0)

    def test_h1_plus_stop_buffer_uses_own_tf_atr(self):
        base = ie._neely_stop_loss("BTCUSDT", 100.0, 98.0, 1, "M15", 0.5, atr_tf=4.0, tick=0.1)
        h4 = ie._neely_stop_loss("BTCUSDT", 100.0, 98.0, 1, "H4", 0.5, atr_tf=4.0, tick=0.1)
        self.assertAlmostEqual(base[0], 97.8)
        self.assertAlmostEqual(base[1], 0.2)
        # 0.30*ATR(H4)=1.2 ограничен половиной расстояния до инвалидации (1.0).
        self.assertAlmostEqual(h4[0], 97.0)
        self.assertAlmostEqual(h4[1], 1.0)

    def test_m5_signals_disabled(self):
        p = _pat()
        neo = N(primary_pattern=p)
        passed = {"neely": {"confirmation": {"status": "pass", "stage": 2, "direction": 1}}}
        self.assertNotIn("M5", ie._SIGNAL_TF_ORDER)
        self.assertIsNone(ie._select_confirmed_setup({"M5": neo}, {"M5": passed}))
        # При одновременном паттерне на M5 и M15 выбирается M15.
        setup = ie._select_confirmed_setup({"M5": neo, "M15": neo}, {"M5": passed, "M15": passed})
        self.assertEqual(setup[0], "M15")

    def test_accept_filter_skips_unusable_setup(self):
        p = _pat()
        neo = N(primary_pattern=p)
        watch = {"neely": {"confirmation": {"status": "watch", "stage": 1, "direction": 1}}}
        setup = ie._select_confirmed_setup(
            {"M15": neo, "H1": neo}, {"M15": watch, "H1": watch},
            accept=lambda tf, *_args: tf == "H1",
        )
        self.assertEqual(setup[0], "H1")

    def test_cheap_asset_buffer_and_levels_keep_precision(self):
        data = N(asset="BANKUSDT", display_name="BANK", last_price=0.0172, futures_price=None, futures_source_label="")
        cfg = {"risk_percent": 1.0, "crypto_risk_usd": 30.0, "btc_deposit_usd": 1000.0}
        s = ie._build_neely_signal(
            data, cfg, "H1", _pat(inval=0.0178), {"ruleId": "R", "detail": "D"},
            "watch", 1, -1, 0.0172, 0.0002, 0.00001,
        )
        self.assertIsNotNone(s)
        self.assertEqual(s.stop_loss, 0.01783)
        self.assertIn("буфер 0.00003", s.stop_basis_ru)
        self.assertIn("0.01780", s.reasons_ru[2])
        self.assertNotIn("0.02", s.reasons_ru[2])

    def test_signal_levels_from_pattern_extreme_both_sides(self):
        data = N(asset="BTCUSDT", display_name="Биткоин", last_price=100.0, futures_price=None, futures_source_label="")
        cfg = {"risk_percent": 1.0, "crypto_risk_usd": 30.0, "btc_deposit_usd": 1000.0}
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

    def test_futures_levels_shift_stop_and_tp_by_basis(self):
        data = N(asset="BTCUSDT", display_name="Биткоин", last_price=100.0, futures_price=101.0,
                 futures_source_label="BingX фьючерс")
        cfg = {"risk_percent": 1.0, "crypto_risk_usd": 30.0, "btc_deposit_usd": 1000.0}
        s = ie._build_neely_signal(
            data, cfg, "M15", _pat(inval=99.0), {"ruleId": "R", "detail": "D"}, "pass", 2, 1, 100.0, 1.0, 0.1
        )
        self.assertIsNotNone(s)
        self.assertAlmostEqual(s.futures_basis, 1.0, places=1)
        self.assertAlmostEqual(s.futures_stop_loss, s.stop_loss + 1.0, delta=0.11)
        self.assertAlmostEqual(s.futures_tp1, s.tp1 + 1.0, delta=0.11)
        self.assertAlmostEqual(s.futures_tp2, s.tp2 + 1.0, delta=0.11)
        self.assertAlmostEqual(s.futures_tp3, s.tp3 + 1.0, delta=0.11)
        from profit_protection import format_signal_message_html
        msg = format_signal_message_html(s, None)
        self.assertIn(f"TP1 (1/3 + Стоп в БУ):</b> <code>{s.futures_tp1:.1f}", msg)
        self.assertIn("TP — BingX фьючерс; спот:", msg)


if __name__ == "__main__":
    unittest.main()
