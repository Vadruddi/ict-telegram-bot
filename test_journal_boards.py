# -*- coding: utf-8 -*-
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from types import SimpleNamespace as N
from unittest.mock import patch

import journal_boards as jb
import profit_protection as pp
import trade_state_store as tss
import yonote_journal as yj

CFG = ("token", "https://yn.example", "root", "p_def", {"storage"}, {})


def _active_row(**over):
    row = {
        "signal_id": "NEELY_UNIUSDT_S_1", "asset": "UNIUSDT", "display_name": "UNI (USDT)",
        "direction": -1, "entry_price": 4.6, "initial_stop": 4.858, "current_stop": 4.858,
        "tp1": 4.342, "tp2": 4.084, "tp3": 3.826, "position_size_label": "SHORT UNI",
        "status": "OPEN", "created_ts": 1798563959.0,
        "entry_timeframe": "D1 (закрытая свеча, подтверждение Нили)",
        "model_name_ru": "Нили: W–X–Y (D1)", "rr_ratio": 3.0, "confidence_score": 80.0,
        "card_url": "https://yn.example/doc/ict-uni", "last_price": 4.5, "last_r": 0.5,
        "stop_set_ts": 1798563959.0,
    }
    row.update(over)
    return row


def _closed_row(**over):
    row = _active_row(signal_id="NEELY_UNIUSDT_S_1")
    row.pop("last_price")
    row.pop("last_r")
    row.pop("status")
    row.update({
        "closed_ts": 1798564999.0, "final_status": "STOP_LOSS", "exit_price": 4.858,
        "realized_r": -1.0, "stop_at_close": 4.858,
    })
    row.update(over)
    return row


class FakeAPI:
    def __init__(self, seed_d1=True):
        self.seq = 0
        self.docs = {
            "root": {"id": "root", "title": "OpenWawes", "parentDocumentId": None,
                     "collectionId": "c", "text": ""},
        }
        self.children = {"root": []}
        self.updates = []
        self.creates = []
        if seed_d1:
            title = yj.signal_title("ICT", N(asset="UNIUSDT", direction=-1, created_ts=1798563959.0))
            self._add("sec_d1", "Статистика D1", "root", "", url="/doc/statistika-d1")
            self.children["sec_d1"] = ["card1"]
            self.docs["card1"] = {
                "id": "card1", "title": title, "parentDocumentId": "sec_d1",
                "collectionId": "c", "text": "", "url": "/doc/ict-uni-usdt-short",
            }

    def _add(self, doc_id, title, parent, text, url=None):
        self.docs[doc_id] = {
            "id": doc_id, "title": title, "parentDocumentId": parent,
            "collectionId": "c", "text": text,
            "url": url or "/doc/" + doc_id,
        }
        if parent is not None:
            self.children.setdefault(parent, []).append(doc_id)

    def call(self, endpoint, payload):
        if endpoint == "documents.info":
            return {"data": dict(self.docs[payload["id"]])}
        if endpoint == "documents.list":
            assert payload["parentDocumentId"] in self.docs
            ids = self.children.get(payload["parentDocumentId"], [])
            offset = int(payload.get("offset", 0) or 0)
            limit = int(payload.get("limit", 25) or 25)
            page = [dict(self.docs[i]) for i in ids[offset:offset + limit]]
            return {"data": page}
        if endpoint == "documents.create":
            self.seq += 1
            doc_id = f"new{self.seq}"
            self._add(doc_id, payload["title"], payload["parentDocumentId"], payload.get("text", ""))
            self.creates.append((payload["title"], payload["parentDocumentId"]))
            return {"data": dict(self.docs[doc_id])}
        if endpoint == "documents.update":
            self.docs[payload["id"]]["text"] = payload["text"]
            self.updates.append((payload["id"], payload["text"]))
            return {"data": dict(self.docs[payload["id"]])}
        raise AssertionError("unexpected endpoint " + endpoint)

    def markdown(self, doc_id):
        return self.docs[doc_id]["text"]


class BoardRenderTests(unittest.TestCase):
    def test_replace_managed_keeps_manual_text(self):
        out = jb.replace_managed("Ручной текст\n", "контент")
        self.assertIn("Ручной текст", out)
        self.assertIn("контент", out)
        self.assertIn(jb.BOARD_START, out)
        again = jb.replace_managed(out, "новый")
        self.assertIn("Ручной текст", again)
        self.assertIn("новый", again)
        self.assertNotIn("контент", again)
        self.assertEqual(again.count(jb.BOARD_START), 1)
        with self.assertRaises(ValueError):
            jb.replace_managed(jb.BOARD_START + "x", "y")

    def test_replace_managed_collapses_duplicate_blocks(self):
        one = jb.replace_managed("", "старый")
        dup = one + "\n" + jb.replace_managed("", "ещё")
        out = jb.replace_managed(dup, "новый")
        self.assertEqual(out.count(jb.BOARD_START), 1)
        self.assertEqual(out.count(jb.BOARD_END), 1)
        self.assertIn("новый", out)
        self.assertNotIn("старый", out)
        self.assertNotIn("ещё", out)

    def test_active_board_shows_stop_and_profit(self):
        text = jb.render_active([_active_row()])
        self.assertIn("UNI (USDT)", text)
        self.assertIn("SHORT", text)
        self.assertIn("4.858", text)
        self.assertIn("+0.50R", text)
        self.assertIn("Открыта", text)
        self.assertIn("[карточка](https://yn.example/doc/ict-uni)", text)
        be = jb.render_active([_active_row(status="TP1_BE", current_stop=4.6, last_r=0.0)])
        self.assertIn("(БУ)", be)
        self.assertIn("TP1 · стоп в БУ", be)
        self.assertIn("Открытых сделок нет", jb.render_active([]))

    def test_closed_board_shows_stop_and_plus(self):
        rows = [
            _closed_row(signal_id="A", final_status="TP3_WIN", realized_r=3.0, exit_price=3.826),
            _closed_row(signal_id="B", final_status="STOP_LOSS", realized_r=-1.0),
        ]
        text = jb.render_closed(rows)
        self.assertIn("TP3 достигнута", text)
        self.assertIn("+3.00R", text)
        self.assertIn("Стоп-лосс", text)
        self.assertIn("-1.00R", text)
        self.assertIn("Нетто", text)
        self.assertIn("+2.93R", text)
        self.assertIn("Закрытых сделок: **2**", text)

    def test_stats_and_coins(self):
        rows = [
            _closed_row(signal_id="A", final_status="TP3_WIN", realized_r=3.0),
            _closed_row(signal_id="B", final_status="STOP_LOSS", realized_r=-1.0),
            _closed_row(signal_id="C", asset="ETHUSDT", display_name="ETH (USDT)",
                        final_status="BREAKEVEN_AFTER_TP1", realized_r=0.0),
        ]
        stats = jb.render_stats([_active_row()], rows)
        self.assertIn("Закрытых сделок | 3", stats)
        self.assertIn("В плюсе | 1", stats)
        self.assertIn("В минус | 1", stats)
        self.assertIn("50.0%", stats)
        self.assertIn("+2.00R", stats)
        self.assertIn("нетто, комиссия 0.10%", stats)
        self.assertIn("Средний R на сделку", stats)
        self.assertIn("Profit factor", stats)
        self.assertIn("По таймфреймам", stats)
        self.assertIn("По направлению", stats)
        self.assertIn("Нетто", stats)
        coins = jb.render_by_coin([_active_row()], rows)
        self.assertIn("UNIUSDT", coins)
        self.assertIn("ETHUSDT", coins)
        cards = jb.render_cards([_active_row()], rows)
        self.assertIn("Активна (Открыта)", cards)
        self.assertIn("Закрыта · Стоп-лосс · -1.00R", cards)


class BoardSyncTests(unittest.TestCase):
    def setUp(self):
        jb._reset_cache()
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "t.db")
        with patch.object(pp, "DB_PATH", self.db):
            pp.init_db()
        with closing(sqlite3.connect(self.db)) as conn:
            cols = tss.ACTIVE_COLUMNS + ("last_price", "last_r")
            row = _active_row()
            conn.execute(
                "INSERT INTO active_trades (" + ", ".join(cols) + ") VALUES (" + ", ".join("?" for _ in cols) + ")",
                tuple(row[c] for c in cols),
            )
            conn.commit()

    def tearDown(self):
        self.tmp.cleanup()

    def test_sync_creates_sections_and_resolves_card_url(self):
        api = FakeAPI(seed_d1=True)
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("UPDATE active_trades SET card_url = ''")
            conn.commit()
        changed = jb.sync_boards(self.db, CFG, api=api)
        self.assertEqual(changed, 5)
        titles = [t for t, _ in api.creates]
        self.assertEqual(titles, ["Активные сделки", "Закрытые сделки", "Общая статистика",
                                  "Статистика по монетам", "Карточки сделок"])
        self.assertTrue(all(p == "root" for _, p in api.creates))
        active_text = api.docs["new1"]["text"]
        self.assertIn("UNI (USDT)", active_text)
        self.assertIn("[карточка](https://yn.example/doc/ict-uni-usdt-short)", active_text)
        self.assertIn(jb.BOARD_START, active_text)
        closed_text = api.docs["new2"]["text"]
        self.assertIn("Закрытых сделок пока нет", closed_text)
        with closing(sqlite3.connect(self.db)) as conn:
            url = conn.execute("SELECT card_url FROM active_trades").fetchone()[0]
        self.assertEqual(url, "https://yn.example/doc/ict-uni-usdt-short")

    def test_second_sync_is_noop_and_close_moves_trade(self):
        api = FakeAPI(seed_d1=False)
        jb.sync_boards(self.db, CFG, api=api)
        updates_after_first = len(api.updates)
        self.assertEqual(jb.sync_boards(self.db, CFG, api=api), 0)
        self.assertEqual(len(api.updates), updates_after_first)
        # закрываем сделку по TP3: активная удаляется, появляется в закрытых и статистике
        with closing(sqlite3.connect(self.db)) as conn:
            row = _active_row()
            pp._archive_closed(conn, row, final_status="TP3_WIN", exit_price=3.826,
                               realized_r=3.0, closed_ts=1798564999.0, stop_at_close=4.6)
            conn.execute("DELETE FROM active_trades")
            conn.commit()
        self.assertEqual(jb.sync_boards(self.db, CFG, api=api), 5)
        active_id = [i for i, d in api.docs.items() if d["title"] == "Активные сделки"][0]
        closed_id = [i for i, d in api.docs.items() if d["title"] == "Закрытые сделки"][0]
        stats_id = [i for i, d in api.docs.items() if d["title"] == "Общая статистика"][0]
        self.assertIn("Открытых сделок нет", api.docs[active_id]["text"])
        self.assertIn("TP3 достигнута", api.docs[closed_id]["text"])
        self.assertIn("+3.00R", api.docs[stats_id]["text"])


class TradeLifecycleArchiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "l.db")
        self.patch_db = patch.object(pp, "DB_PATH", self.db)
        self.patch_db.start()
        pp.init_db()

    def tearDown(self):
        self.patch_db.stop()
        self.tmp.cleanup()

    def _sig(self):
        return N(
            signal_id="NEELY_UNIUSDT_S_5", asset="UNIUSDT", display_name="UNI (USDT)",
            direction=-1, entry_price=4.6, stop_loss=4.858, tp1=4.342, tp2=4.084, tp3=3.826,
            position_size_label="SHORT UNI", created_ts=1798563959.0,
            entry_timeframe="D1 (закрытая свеча, подтверждение Нили)",
            model_name_ru="Нили: W–X–Y (D1)", rr_ratio=3.0, confidence_score=80.0,
            neely_badge="watch",
        )

    def _analysis(self, price, bars_m1=None):
        return N(data=N(asset="UNIUSDT", last_price=price, bars_m1=bars_m1 or [], source_label="BingX Spot"),
                 signal=None)

    def test_stop_moves_trade_to_closed(self):
        with patch.dict(os.environ, {}, clear=True):
            pp.register_new_signal(self._sig())
            self.assertEqual(len(pp.get_active_trades()), 1)
            events = pp.evaluate_trade_management(self._analysis(5.0))
            self.assertEqual(events[0].event_type, "STOP_HIT")
            self.assertEqual(pp.get_active_trades(), [])
            with closing(sqlite3.connect(self.db)) as conn:
                row = conn.execute("SELECT final_status, realized_r, exit_price FROM closed_trades").fetchone()
            self.assertEqual(row, ("STOP_LOSS", -1.0, 4.858))

    def test_tp1_updates_stop_and_pl_on_active(self):
        with patch.dict(os.environ, {}, clear=True):
            pp.register_new_signal(self._sig())
            events = pp.evaluate_trade_management(self._analysis(4.3))
            self.assertEqual(events[0].event_type, "TP1_BE")
            tr = pp.get_active_trades()[0]
            self.assertEqual(tr.status, "TP1_BE")
            # SHORT: БУ с запасом на комиссию 0.10% -> entry*(1 - 0.001) = 4.595
            self.assertAlmostEqual(tr.current_stop, 4.595)
            self.assertAlmostEqual(tr.last_price, 4.3)
            self.assertGreater(tr.last_r, 0.5)

    def test_be_stop_includes_commission_both_sides(self):
        self.assertAlmostEqual(pp._be_stop_price("UNIUSDT", 4.6, -1), 4.595)
        self.assertAlmostEqual(pp._be_stop_price("UNIUSDT", 4.6, 1), 4.605)
        self.assertAlmostEqual(pp._be_stop_price("BTCUSDT", 100.0, 1), 100.1)
        self.assertAlmostEqual(pp._be_stop_price("BTCUSDT", 100.0, -1), 99.9)

    def test_stale_bars_before_stop_move_do_not_close_trade(self):
        import time
        with patch.dict(os.environ, {}, clear=True):
            sig = self._sig()
            pp.register_new_signal(sig)
            # TP1 взята (SHORT: low <= 4.342), стоп переведён в БУ 4.6.
            events = pp.evaluate_trade_management(self._analysis(
                4.3, [N(timestamp=int(sig.created_ts) + 60, high=4.5, low=4.3, close=4.3)],
            ))
            self.assertEqual(events[0].event_type, "TP1_BE")
            tr = pp.get_active_trades()[0]
            self.assertGreater(tr.stop_set_ts, sig.created_ts)
            # Старый бар до переноса стопа с high выше БУ не должен закрывать сделку.
            events = pp.evaluate_trade_management(self._analysis(
                4.35, [N(timestamp=int(sig.created_ts) + 120, high=4.7, low=4.3, close=4.35)],
            ))
            self.assertEqual(events, [])
            self.assertEqual(pp.get_active_trades()[0].status, "TP1_BE")
            # Новый бар после переноса с high >= БУ закрывает остаток по БУ.
            events = pp.evaluate_trade_management(self._analysis(
                4.6, [N(timestamp=int(time.time()) + 120, high=4.62, low=4.5, close=4.6)],
            ))
            self.assertEqual(events[0].event_type, "STOP_HIT")
            self.assertEqual(pp.get_active_trades(), [])
            with closing(sqlite3.connect(self.db)) as conn:
                row = conn.execute("SELECT final_status, realized_r FROM closed_trades").fetchone()
            self.assertEqual(row[0], "BREAKEVEN_AFTER_TP1")
            # 1/3 на TP1 (1R) + 2/3 на БУ-стопе с запасом на комиссию (+0.019R) = 0.35R
            self.assertAlmostEqual(row[1], 0.35)

    def test_final_tp_moves_trade_to_closed_in_plus(self):
        with patch.dict(os.environ, {}, clear=True):
            pp.register_new_signal(self._sig())
            events = pp.evaluate_trade_management(self._analysis(3.8))
            self.assertEqual(events[0].event_type, "TP3_WIN")
            self.assertEqual(pp.get_active_trades(), [])
            with closing(sqlite3.connect(self.db)) as conn:
                row = conn.execute("SELECT final_status, realized_r, exit_price FROM closed_trades").fetchone()
            self.assertEqual(row[0], "TP3_WIN")
            # 1/3 на TP1 (1R) + 1/3 на TP2 (2R) + 1/3 на TP3 (3R) = 2R
            self.assertAlmostEqual(row[1], 2.0)
            self.assertAlmostEqual(row[2], 3.826)


if __name__ == "__main__":
    unittest.main()
