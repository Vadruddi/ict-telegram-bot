import unittest
from pathlib import Path
from types import SimpleNamespace as N
from unittest.mock import patch

import telegram_bot as tb


class JournalNewSignalTests(unittest.TestCase):
    def setUp(self):
        with patch.object(tb, "init_db"):
            self.svc = tb.ICTBotService(log_callback=lambda m: None)
        self.sig = N(
            setup_key="setup-1",
            signal_id="NEELY_ETHUSDT_S_1",
            asset="ETHUSDT",
            entry_timeframe="M5 (закрытая свеча, подтверждение Нили)",
        )
        self.analysis = N()

    def test_manual_signal_registers_and_enqueues_card(self):
        chart = Path("chart.png")
        with patch.object(tb, "is_setup_seen", return_value=False), \
             patch.object(tb, "can_open_new_signal", return_value=True), \
             patch.object(tb, "register_new_signal") as reg, \
             patch.object(tb, "mark_setup_seen") as mark, \
             patch.object(tb, "render_wave_chart", return_value=chart), \
             patch.object(tb, "enqueue_signal") as enq:
            out = self.svc._journal_new_signal(self.sig, self.analysis)
        self.assertEqual(out, chart)
        reg.assert_called_once_with(self.sig)
        mark.assert_called_once_with("setup-1", "ETHUSDT")
        enq.assert_called_once_with("ICT", self.sig, self.analysis, chart)

    def test_seen_signal_is_not_journaled_twice(self):
        with patch.object(tb, "is_setup_seen", return_value=True), \
             patch.object(tb, "can_open_new_signal") as can, \
             patch.object(tb, "register_new_signal") as reg, \
             patch.object(tb, "render_wave_chart") as render, \
             patch.object(tb, "enqueue_signal") as enq:
            out = self.svc._journal_new_signal(self.sig, self.analysis)
        self.assertIsNone(out)
        can.assert_not_called()
        reg.assert_not_called()
        render.assert_not_called()
        enq.assert_not_called()

    def test_enqueue_failure_still_returns_chart_for_telegram(self):
        chart = Path("chart.png")
        with patch.object(tb, "is_setup_seen", return_value=False), \
             patch.object(tb, "can_open_new_signal", return_value=True), \
             patch.object(tb, "register_new_signal"), \
             patch.object(tb, "mark_setup_seen"), \
             patch.object(tb, "render_wave_chart", return_value=chart), \
             patch.object(tb, "enqueue_signal", side_effect=RuntimeError("queue")):
            out = self.svc._journal_new_signal(self.sig, self.analysis)
        self.assertEqual(out, chart)


class QuietModeTests(unittest.TestCase):
    def setUp(self):
        with patch.object(tb, "init_db"):
            self.svc = tb.ICTBotService(log_callback=lambda m: None)
        self.sig = N(
            setup_key="setup-q",
            signal_id="NEELY_HOMEUSDT_S_1",
            asset="HOMEUSDT",
            entry_timeframe="H4 (закрытая свеча, подтверждение Нили)",
        )
        self.analysis = N(signal=self.sig, closed_m15_ts=0)

    def test_quiet_mode_marks_seen_and_does_not_send_or_register(self):
        self.svc._seeded_assets.add("HOMEUSDT")
        with patch.object(tb, "evaluate_trade_management", return_value=[]), \
             patch.object(tb, "evaluate_price_alerts", return_value=[]), \
             patch.object(tb, "is_setup_seen", return_value=False), \
             patch.object(tb, "can_open_new_signal", return_value=True), \
             patch.object(tb, "mark_setup_seen") as mark, \
             patch.object(tb, "register_new_signal") as reg, \
             patch.object(tb, "enqueue_signal") as enq, \
             patch.object(self.svc, "broadcast_text") as bt, \
             patch.object(self.svc, "broadcast_photo_and_text") as bp:
            self.svc._process_analysis_signals(
                self.analysis, "HOMEUSDT", {}, True, False, strict_fresh_bar=False)
        mark.assert_called_once_with("setup-q", "HOMEUSDT")
        reg.assert_not_called()
        enq.assert_not_called()
        bt.assert_not_called()
        bp.assert_not_called()

    def test_suppressed_quiet_signal_does_not_fire_when_hours_open(self):
        seen = set()
        self.svc._seeded_assets.add("HOMEUSDT")

        def fake_mark(key, asset):
            seen.add(key)

        with patch.object(tb, "evaluate_trade_management", return_value=[]), \
             patch.object(tb, "evaluate_price_alerts", return_value=[]), \
             patch.object(tb, "is_setup_seen", side_effect=lambda k: k in seen), \
             patch.object(tb, "can_open_new_signal", return_value=True), \
             patch.object(tb, "mark_setup_seen", side_effect=fake_mark), \
             patch.object(self.svc, "_journal_new_signal") as journal, \
             patch.object(self.svc, "broadcast_text") as bt, \
             patch.object(self.svc, "broadcast_photo_and_text") as bp:
            self.svc._process_analysis_signals(
                self.analysis, "HOMEUSDT", {}, True, False, strict_fresh_bar=False)
            self.svc._process_analysis_signals(
                self.analysis, "HOMEUSDT", {}, True, True, strict_fresh_bar=False)
        journal.assert_not_called()
        bt.assert_not_called()
        bp.assert_not_called()


if __name__ == "__main__":
    unittest.main()
