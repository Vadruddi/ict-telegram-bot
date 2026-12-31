# -*- coding: utf-8 -*-
import os
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from types import SimpleNamespace as N
from unittest.mock import patch

import profit_protection as pp


def _sig(asset="BTCUSDT", direction=1, ts=None):
    return N(
        signal_id="NEELY_%s_%d_%d" % (asset, direction, int(ts or time.time())),
        asset=asset, display_name=asset, direction=direction,
        entry_price=100.0, stop_loss=98.0 if direction == 1 else 102.0,
        tp1=102.0, tp2=104.0, tp3=106.0, position_size_label="LONG",
        created_ts=float(ts or time.time()), entry_timeframe="H1", model_name_ru="Нили",
        rr_ratio=3.0, confidence_score=80.0, neely_badge="watch",
    )


class ClusterLimitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "policy.db")
        self.patches = [
            patch.object(pp, "DB_PATH", self.db),
            patch.object(pp, "_STATE_RESTORED", True),
        ]
        for p in self.patches:
            p.start()
        pp.init_db()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def _sql(self, sql, params=()):
        conn = sqlite3.connect(self.db)
        try:
            conn.execute(sql, params)
            conn.commit()
        finally:
            conn.close()

    def _add(self, sig, closed=False):
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute(
                """INSERT OR REPLACE INTO active_trades
                (signal_id, asset, display_name, direction, entry_price, initial_stop, current_stop,
                 tp1, tp2, tp3, position_size_label, status, created_ts)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', ?)""",
                (sig.signal_id, sig.asset, sig.display_name, sig.direction, sig.entry_price,
                 sig.stop_loss, sig.stop_loss, sig.tp1, sig.tp2, sig.tp3,
                 sig.position_size_label, sig.created_ts),
            )
            conn.execute(
                """INSERT OR REPLACE INTO signal_history
                (signal_id, asset, direction, entry_price, closed_price, final_status, created_ts, closed_ts,
                 initial_stop, realized_r, neely_badge)
                VALUES (?, ?, ?, ?, NULL, ?, ?, ?, ?, 0.0, ?)""",
                (sig.signal_id, sig.asset, sig.direction, sig.entry_price,
                 "STOP_LOSS" if closed else "OPEN", sig.created_ts,
                 (sig.created_ts + 60) if closed else None, sig.stop_loss, "watch"),
            )
            if closed:
                conn.execute("DELETE FROM active_trades WHERE signal_id = ?", (sig.signal_id,))
            conn.commit()

    def test_recent_same_direction_signal_blocks_cluster(self):
        now = time.time()
        self._add(_sig("ETHUSDT", -1, now - 120), closed=True)
        self.assertFalse(pp.can_open_new_signal(_sig("DOGEUSDT", -1, now)))
        # встречное направление и та же сторона спустя окно — можно
        self.assertTrue(pp.can_open_new_signal(_sig("DOGEUSDT", 1, now)))
        self._sql("UPDATE signal_history SET created_ts = ?", (now - 3600,))
        self.assertTrue(pp.can_open_new_signal(_sig("DOGEUSDT", -1, now)))

    def test_active_trade_limits(self):
        now = time.time()
        self._add(_sig("AAAUSDT", 1, now - 3600))
        self._add(_sig("BBBUSDT", -1, now - 3600))
        self.assertTrue(pp.can_open_new_signal(_sig("CCCUSDT", 1, now)))
        self._add(_sig("CCCUSDT", 1, now - 3500))
        # 3 активных — новая сделка запрещена
        self.assertFalse(pp.can_open_new_signal(_sig("DDDUSDT", -1, now)))
        # одна активная сторона освободилась: 2 long уже есть — ещё long нельзя
        self._sql("DELETE FROM active_trades WHERE asset = 'BBBUSDT'")
        self.assertFalse(pp.can_open_new_signal(_sig("DDDUSDT", 1, now)))
        self._sql("DELETE FROM active_trades WHERE asset = 'CCCUSDT'")
        self.assertTrue(pp.can_open_new_signal(_sig("DDDUSDT", -1, now)))


if __name__ == "__main__":
    unittest.main()
