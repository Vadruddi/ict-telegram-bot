# -*- coding: utf-8 -*-
import os
import sqlite3
import tempfile
import unittest

import bingx_trader as bt


class BingxLiveGateTests(unittest.TestCase):
    def _db(self, tmp, n, rows):
        path = os.path.join(tmp, "gate_%d.db" % n)
        conn = sqlite3.connect(path)
        conn.execute(
            "CREATE TABLE closed_trades (signal_id TEXT, asset TEXT, entry_price REAL, initial_stop REAL, realized_r REAL, closed_ts REAL)"
        )
        conn.executemany(
            "INSERT INTO closed_trades VALUES (?,?,?,?,?,?)",
            [tuple(r) + (float(i),) for i, r in enumerate(rows)],
        )
        conn.commit()
        conn.close()
        return path

    def test_blocks_until_30_closed_and_positive_net(self):
        with tempfile.TemporaryDirectory() as tmp:
            win = ("S", "BTCUSDT", 100.0, 99.0, 1.0)
            lose = ("S", "BTCUSDT", 100.0, 99.0, -1.0)
            ok, reason = bt.live_stats_gate(self._db(tmp, 1, [win] * 29))
            self.assertFalse(ok)
            self.assertIn("29 / 30", reason)
            ok, reason = bt.live_stats_gate(self._db(tmp, 2, [win] * 30))
            self.assertTrue(ok, reason)
            ok, reason = bt.live_stats_gate(self._db(tmp, 3, [win] * 15 + [lose] * 15))
            self.assertFalse(ok)
            self.assertIn("30", reason)
            # 30 сделок, но нетто-минус -> реальные входы заблокированы
            ok, reason = bt.live_stats_gate(self._db(tmp, 4, [win] * 10 + [lose] * 20))
            self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main()
