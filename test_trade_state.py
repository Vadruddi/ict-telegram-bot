import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from types import SimpleNamespace as N
from unittest.mock import Mock, patch

import profit_protection as pp
import trade_state_store as tss

ENV = {
    "VAHATRADE_JOURNAL_ENABLED": "1",
    "YONOTE_API_TOKEN": "token",
    "YONOTE_BASE_URL": "https://yonote.example",
    "YONOTE_STATE_ID": "state-doc",
}
COLS = tss.COLUMNS


def _trade_row(signal_id="UNIUSDT_S_1", asset="UNIUSDT", status="OPEN"):
    return {
        "signal_id": signal_id, "asset": asset, "display_name": "UNI (USDT)", "direction": -1,
        "entry_price": 4.6, "initial_stop": 4.858, "current_stop": 4.858, "tp1": 4.342,
        "tp2": 4.084, "tp3": 3.826, "position_size_label": "x", "status": status,
        "created_ts": 1798563959.0, "entry_timeframe": "D1 (закрытая свеча, подтверждение Нили)",
        "model_name_ru": "Нили: W–X–Y (D1)", "rr_ratio": 3.0, "confidence_score": 80.0,
        "card_url": "", "stop_set_ts": 1798563959.0,
    }


class StateStoreTests(unittest.TestCase):
    def setUp(self):
        tss._LAST_SAVED_HASH = None
        pp._STATE_RESTORED = False
        self.tmp = tempfile.TemporaryDirectory()
        self.db1 = os.path.join(self.tmp.name, "a.db")
        self.db2 = os.path.join(self.tmp.name, "b.db")
        for db in (self.db1, self.db2):
            with patch.object(pp, "DB_PATH", db):
                pp.init_db()

    def tearDown(self):
        self.tmp.cleanup()

    def _insert(self, db, row=None):
        row = row or _trade_row()
        with closing(sqlite3.connect(db)) as conn:
            conn.execute("INSERT INTO active_trades (" + ", ".join(COLS) + ") VALUES (" + ", ".join("?" for _ in COLS) + ")",
                         tuple(row[c] for c in COLS))
            conn.commit()

    def test_save_writes_state_marker_and_skips_unchanged(self):
        self._insert(self.db1)
        api = Mock()
        with patch.dict(os.environ, ENV, clear=True), patch.object(tss, "YonoteAPI", return_value=api):
            self.assertTrue(tss.save_active_trades_state(self.db1, force=True))
            self.assertFalse(tss.save_active_trades_state(self.db1))
        self.assertEqual(api.call.call_count, 1)
        ep, payload = api.call.call_args.args
        self.assertEqual(ep, "documents.update")
        self.assertEqual(payload["id"], "state-doc")
        self.assertIn(tss._START, payload["text"])
        self.assertEqual(len(tss.decode_state(payload["text"])["trades"]), 1)

    def test_restore_after_restart_and_no_overwrite_local(self):
        self._insert(self.db1)
        api = Mock()
        with patch.dict(os.environ, ENV, clear=True), patch.object(tss, "YonoteAPI", return_value=api):
            tss.save_active_trades_state(self.db1, force=True)
            saved_text = api.call.call_args.args[1]["text"]
        api2 = Mock()
        api2.markdown.return_value = saved_text
        with patch.dict(os.environ, ENV, clear=True), patch.object(tss, "YonoteAPI", return_value=api2):
            n = tss.restore_active_trades_state(self.db2)
        self.assertEqual(n, 1)
        with closing(sqlite3.connect(self.db2)) as conn:
            row = conn.execute("SELECT signal_id, entry_timeframe, status, created_ts, stop_set_ts FROM active_trades").fetchone()
            hist = conn.execute("SELECT final_status FROM signal_history WHERE signal_id = ?", ("UNIUSDT_S_1",)).fetchone()
        self.assertEqual(row[0], "UNIUSDT_S_1")
        self.assertTrue(row[1].startswith("D1 "))
        self.assertEqual(row[2], "OPEN")
        self.assertEqual(row[3], 1798563959.0)
        self.assertEqual(row[4], 1798563959.0)
        self.assertEqual(hist[0], "OPEN")
        # Локальное состояние не перезаписывается устаревшим снимком.
        with closing(sqlite3.connect(self.db2)) as conn:
            conn.execute("UPDATE active_trades SET status = 'TP1_BE', current_stop = 4.6")
            conn.commit()
        with patch.dict(os.environ, ENV, clear=True), patch.object(tss, "YonoteAPI", return_value=api2):
            self.assertEqual(tss.restore_active_trades_state(self.db2), 0)
        with closing(sqlite3.connect(self.db2)) as conn:
            self.assertEqual(conn.execute("SELECT status FROM active_trades").fetchone()[0], "TP1_BE")

    def test_decode_malformed_returns_none(self):
        self.assertIsNone(tss.decode_state("no markers"))
        self.assertIsNone(tss.decode_state(tss._START + "\n```json\nnot-json\n```\n" + tss._END))

    def test_register_signal_survives_state_save_failure(self):
        sig = N(signal_id="UNIUSDT_S_2", asset="UNIUSDT", display_name="UNI (USDT)", direction=-1,
                entry_price=4.6, stop_loss=4.858, tp1=4.342, tp2=4.084, tp3=3.826,
                position_size_label="x", created_ts=1798563959.0,
                entry_timeframe="D1 (закрытая свеча, подтверждение Нили)",
                model_name_ru="Нили", rr_ratio=3.0, confidence_score=80.0, neely_badge="watch")
        pp._STATE_RESTORED = True
        with patch.object(pp, "DB_PATH", self.db1), \
             patch.object(pp._state_store, "save_active_trades_state", side_effect=RuntimeError("offline")) as save:
            pp.register_new_signal(sig)
        save.assert_called_once()
        with closing(sqlite3.connect(self.db1)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM active_trades WHERE asset='UNIUSDT'").fetchone()[0], 1)

    def test_no_state_save_before_remote_restore_succeeded(self):
        pp._STATE_RESTORED = False
        with patch.object(pp, "DB_PATH", self.db1), \
             patch.object(pp._state_store, "save_active_trades_state") as save:
            pp._sync_trades_state()
        save.assert_not_called()

    def test_closed_history_roundtrip(self):
        closed = dict(_trade_row(signal_id="UNIUSDT_S_9", status="MANUAL_CLOSE"))
        closed = {k: v for k, v in closed.items() if k != "card_url"}
        closed.update({
            "closed_ts": 1798564999.0, "final_status": "TP3_WIN",
            "exit_price": 3.826, "realized_r": 3.0, "stop_at_close": 4.6, "card_url": "",
        })
        conn = sqlite3.connect(self.db1)
        try:
            pp._archive_closed(conn, _trade_row(signal_id="UNIUSDT_S_9"), final_status="TP3_WIN",
                               exit_price=3.826, realized_r=3.0, closed_ts=1798564999.0, stop_at_close=4.6)
            conn.commit()
        finally:
            conn.close()
        api = Mock()
        with patch.dict(os.environ, ENV, clear=True), patch.object(tss, "YonoteAPI", return_value=api):
            self.assertTrue(tss.save_active_trades_state(self.db1, force=True))
            saved = api.call.call_args.args[1]["text"]
        decoded = tss.decode_state(saved)
        self.assertEqual(len(decoded["closed"]), 1)
        self.assertEqual(decoded["closed"][0]["final_status"], "TP3_WIN")
        api2 = Mock()
        api2.markdown.return_value = saved
        with patch.dict(os.environ, ENV, clear=True), patch.object(tss, "YonoteAPI", return_value=api2):
            tss.restore_active_trades_state(self.db2)
        with closing(sqlite3.connect(self.db2)) as conn:
            row = conn.execute("SELECT final_status, realized_r, exit_price FROM closed_trades").fetchone()
        self.assertEqual(row, ("TP3_WIN", 3.0, 3.826))

    def test_legacy_snapshot_without_stop_set_ts_is_accepted(self):
        row = _trade_row()
        row.pop("stop_set_ts")
        valid = tss._valid_trade(row)
        self.assertEqual(valid["stop_set_ts"], 1798563959.0)
        row_be = dict(row, status="TP1_BE", current_stop=4.6)
        valid_be = tss._valid_trade(row_be)
        self.assertGreater(valid_be["stop_set_ts"], valid_be["created_ts"])

    def test_restore_is_called_once_per_process(self):
        with patch.object(pp, "_state_store", Mock(restore_active_trades_state=Mock(return_value=0))) as store:
            pp._restore_trades_state_once()
            pp._restore_trades_state_once()
        self.assertEqual(store.restore_active_trades_state.call_count, 1)


if __name__ == "__main__":
    unittest.main()
