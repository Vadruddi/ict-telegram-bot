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


class ActiveTradesButtonTests(unittest.TestCase):
    def test_keyboard_has_active_trades_button(self):
        flat = [b["text"] for row in tb.build_main_keyboard("H1")["keyboard"] for b in row]
        self.assertIn(tb.TRADES_BUTTON, flat)

    def test_format_active_trades_uses_live_price_status_and_card(self):
        tr = N(
            asset="UNIUSDT", display_name="UNI (USDT)", direction=-1,
            entry_price=4.6, initial_stop=4.858, current_stop=4.6,
            tp1=4.342, tp2=4.084, tp3=3.826, status="TP1_BE",
            entry_timeframe="D1 (закрытая свеча)", card_url="https://yn.example/doc/uni",
            last_price=4.7,
        )
        html = tb.format_active_trades_html([tr], {"UNIUSDT": N(data=N(last_price=4.5))})
        self.assertIn("TP1 взят · стоп в БУ", html)
        self.assertIn("(БУ)", html)
        self.assertIn("4.500", html)
        self.assertIn("+0.39R", html)
        self.assertIn("https://yn.example/doc/uni", html)

    def test_format_active_trades_uses_fresh_quote_and_hides_unknown_price(self):
        tr = N(
            asset="LTCUSDT", display_name="LTC (USDT)", direction=1,
            entry_price=39.43, initial_stop=39.053, current_stop=39.053,
            tp1=39.807, tp2=40.184, tp3=40.561, status="OPEN",
            entry_timeframe="H4 (закрытая свеча)", card_url="",
            last_price=39.43,
        )
        html = tb.format_active_trades_html([tr], {}, quotes={"LTCUSDT": 39.9})
        self.assertIn("39.900", html)
        self.assertIn("+1.25R", html)
        # Без свежей котировки не показываем цену входа как «текущую» и 0.00R.
        html2 = tb.format_active_trades_html([tr], {})
        self.assertIn("Сейчас: —", html2)
        self.assertNotIn("39.430 (+0.00R)", html2)


class SignalGateTests(unittest.TestCase):
    def setUp(self):
        from skill_gate import GateResult
        self.GateResult = GateResult
        with patch.object(tb, "init_db"):
            self.svc = tb.ICTBotService(log_callback=lambda m: None)
        self.sig = N(
            setup_key="setup-g", signal_id="NEELY_SOLUSDT_L_1", asset="SOLUSDT",
            display_name="SOL (USDT)", direction=1, direction_str="LONG (ПОКУПКА)",
            entry_timeframe="M15 (закрытая свеча, подтверждение Нили)",
            entry_price=100.0, stop_loss=95.0, tp1=105.0, tp2=110.0, tp3=115.0,
            tp_mode=3,
        )
        self.analysis = N(signal=self.sig, closed_m15_ts=0)
        self.svc._seeded_assets.add("SOLUSDT")

    def _run(self, gate_result, allow_new=True):
        with patch.object(tb, "evaluate_trade_management", return_value=[]), \
             patch.object(tb, "evaluate_price_alerts", return_value=[]), \
             patch.object(tb, "is_setup_seen", return_value=False), \
             patch.object(tb, "can_open_new_signal", return_value=True), \
             patch.object(tb, "check_signal", return_value=gate_result), \
             patch.object(tb, "register_new_signal") as reg, \
             patch.object(tb, "mark_setup_seen") as mark, \
             patch.object(self.svc, "_journal_new_signal") as journal, \
             patch.object(tb, "format_signal_message_html", return_value="sig-msg"), \
             patch.object(self.svc, "_build_bingx_entry_keyboard", return_value={}), \
             patch.object(self.svc, "broadcast_text") as bt, \
             patch.object(self.svc, "broadcast_photo_and_text") as bp:
            self.svc._process_analysis_signals(
                self.analysis, "SOLUSDT", {}, True, allow_new, strict_fresh_bar=False)
        return reg, mark, journal, bt, bp

    def test_blocked_signal_is_not_sent_journaled_or_marked_seen(self):
        reg, mark, journal, bt, bp = self._run(self.GateResult(False, "timer_waiting"))
        reg.assert_not_called()
        mark.assert_not_called()
        journal.assert_not_called()
        bt.assert_not_called()
        bp.assert_not_called()

    def test_allowed_signal_is_sent(self):
        with patch.object(tb, "render_wave_chart", return_value=Path("chart.png")):
            reg, mark, journal, bt, bp = self._run(self.GateResult(True, "triggered:long@100.5"))
        journal.assert_called_once()
        bp.assert_called_once()
        bt.assert_called_once()


class SignalGateManualPathTests(unittest.TestCase):
    def setUp(self):
        with patch.object(tb, "init_db"):
            self.svc = tb.ICTBotService(log_callback=lambda m: None)

    def test_manual_signal_path_blocks_signal_card_when_gate_rejects(self):
        from skill_gate import GateResult
        sig = N(asset="SOLUSDT", direction=1, direction_str="LONG", entry_timeframe="M15",
                setup_key="sk", signal_id="id", display_name="SOL")
        analysis = N(signal=sig)
        with patch.object(tb, "check_signal", return_value=GateResult(False, "timer_waiting")):
            self.assertFalse(self.svc._signal_gate(sig, analysis))
        with patch.object(tb, "check_signal", side_effect=RuntimeError("boom")):
            self.assertFalse(self.svc._signal_gate(sig, analysis))
        with patch.object(tb, "check_signal", return_value=GateResult(True, "triggered")):
            self.assertTrue(self.svc._signal_gate(sig, analysis))


class CloudEnvTests(unittest.TestCase):
    def test_quiet_mode_env_enables_24_7_and_hours(self):
        import config, main, tempfile
        with tempfile.TemporaryDirectory() as d:
            old = config.SETTINGS_PATH
            config.SETTINGS_PATH = Path(d) / "settings.json"
            try:
                with patch.dict("os.environ", {"QUIET_MODE_ENABLED": "0", "ACTIVE_HOUR_START": "9", "ACTIVE_HOUR_END": "21"}):
                    main._apply_cloud_env()
                cfg = config.load_settings()
                self.assertFalse(cfg["quiet_mode_enabled"])
                self.assertEqual(cfg["active_hour_start"], 9)
                self.assertEqual(cfg["active_hour_end"], 21)
            finally:
                config.SETTINGS_PATH = old


if __name__ == "__main__":
    unittest.main()
