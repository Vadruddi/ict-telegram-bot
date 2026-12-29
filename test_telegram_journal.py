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


if __name__ == "__main__":
    unittest.main()
