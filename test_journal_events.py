import json
import os
import sqlite3
import unittest
from types import SimpleNamespace as N
from unittest.mock import Mock, patch

import journal_charts as ch
import journal_stops as js
import yonote_journal as yj
from test_journal import bars, sig

ROOT = "r"
CARD_TITLE_TS = 1800000001.0


def _api(tf_titles):
    api = Mock()
    api.markdown.return_value = "ID бота: `UNIUSDT_S_1`"
    calls = []
    def call(ep, payload):
        calls.append((ep, payload))
        if ep == "documents.info":
            did = payload["id"]
            if did == ROOT:
                return {"data": {"id": ROOT, "title": "OpenWawes", "parentDocumentId": None, "collectionId": "c"}}
            if did in tf_titles:
                return {"data": {"id": did, "title": tf_titles[did], "parentDocumentId": ROOT, "collectionId": "c"}}
            if did == "card1":
                return {"data": {"id": "card1", "parentDocumentId": tf_titles.get("__card_parent__", "p_d1"),
                                 "text": "ID бота: `UNIUSDT_S_1`"}}
        if ep == "documents.list":
            pid = payload["parentDocumentId"]
            if pid in tf_titles:
                title = yj.signal_title("ICT", N(
                    asset="UNIUSDT", direction=-1, created_ts=CARD_TITLE_TS))
                return {"data": [{"id": "card1", "title": title}]}
            return {"data": []}
        if ep == "documents.create":
            return {"data": {"id": "new", "parentDocumentId": payload["parentDocumentId"], "collectionId": "c"}}
        return {"data": {}}
    api.call.side_effect = call
    return api, calls


class TimeframeRoutingTests(unittest.TestCase):
    def test_uni_d1_card_goes_to_d1_section(self):
        s = sig()
        s.asset = "UNIUSDT"
        s.entry_timeframe = "D1 (закрытая свеча, подтверждение Нили)"
        cfg = ("token", "base", ROOT, "p_def", {"storage"}, {"D1": "p_d1", "M5": "p_m5"})
        api, calls = _api({"p_d1": "Статистика D1", "p_m5": "Статистика M5"})
        f = ch.Frame("H4", 14400, bars(20, 14400), [], [], [], [], "demo")
        with patch.object(yj, "YonoteAPI", return_value=api), \
             patch.object(ch, "capture_frames", return_value=[f]), \
             patch.object(ch, "render_chart", return_value=b"png"), \
             patch.object(yj, "upload_png", return_value="https://example/image"):
            result = yj.publish_signal("ICT", s, N(data=N(source_label="spot")), cfg, original_png=b"orig")
        self.assertEqual(result, "created, 2 charts")
        create = [p for ep, p in calls if ep == "documents.create"]
        self.assertEqual(len(create), 1)
        self.assertEqual(create[0]["parentDocumentId"], "p_d1")
        self.assertNotEqual(create[0]["parentDocumentId"], "p_def")
        appended = "\n".join(p["text"] for ep, p in calls if ep == "documents.update" and p.get("append"))
        self.assertIn("### H4", appended)
        self.assertIn("Только D1 (оригинальный график бота) и H4", create[0]["text"])
        self.assertNotIn("Недостаточно исходных свечей", create[0]["text"])

    def test_m5_signal_goes_to_m5_section(self):
        s = sig()
        s.asset = "UNIUSDT"
        s.entry_timeframe = "M5 (закрытая свеча, подтверждение Нили)"
        cfg = ("token", "base", ROOT, "p_def", {"storage"}, {"D1": "p_d1", "M5": "p_m5"})
        api, calls = _api({"p_d1": "Статистика D1", "p_m5": "Статистика M5"})
        with patch.object(yj, "YonoteAPI", return_value=api), \
             patch.object(ch, "capture_frames", return_value=[]), \
             patch.object(yj, "upload_png", return_value="https://example/image"):
            yj.publish_signal("ICT", s, N(data=N(source_label="spot")), cfg, original_png=b"orig")
        create = [p for ep, p in calls if ep == "documents.create"]
        self.assertEqual(create[0]["parentDocumentId"], "p_m5")

    def test_288m_section_supported(self):
        s = sig()
        s.asset = "UNIUSDT"
        s.entry_timeframe = "288m (закрытая свеча, подтверждение Нили)"
        cfg = ("token", "base", ROOT, "p_def", {"storage"}, {"D1": "p_d1", "288m": "p_288"})
        api, calls = _api({"p_d1": "Статистика D1", "p_288": "Статистика 288m"})
        with patch.object(yj, "YonoteAPI", return_value=api), \
             patch.object(ch, "capture_frames", return_value=[]), \
             patch.object(yj, "upload_png", return_value="https://example/image"):
            yj.publish_signal("ICT", s, N(data=N(source_label="spot")), cfg, original_png=b"orig")
        create = [p for ep, p in calls if ep == "documents.create"]
        self.assertEqual(create[0]["parentDocumentId"], "p_288")

    def test_wrong_section_title_blocks_create(self):
        s = sig()
        s.entry_timeframe = "D1 (закрытая свеча, подтверждение Нили)"
        cfg = ("token", "base", ROOT, "p_def", {"storage"}, {"D1": "p_d1"})
        api = Mock()
        api.call.side_effect = [{"data": {"id": "p_d1", "title": "Статистика M5",
                                          "parentDocumentId": ROOT, "collectionId": "c"}}]
        with patch.object(yj, "YonoteAPI", return_value=api):
            with self.assertRaises(ValueError):
                yj.publish_signal("ICT", s, N(data=N(source_label="spot")), cfg, original_png=b"orig")
        self.assertEqual(api.call.call_count, 1)

    def test_m5_signal_skips_duplicate_m5_frame_and_higher_tfs(self):
        s = sig()
        s.asset = "UNIUSDT"
        s.entry_timeframe = "M5 (закрытая свеча, подтверждение Нили)"
        cfg = ("token", "base", ROOT, "p_def", {"storage"}, {"M5": "p_m5"})
        api, calls = _api({"p_m5": "Статистика M5"})
        m5 = ch.Frame("M5", 300, bars(20, 300), [], [], [], [], "demo")
        m15 = ch.Frame("M15", 900, bars(20, 900), [], [], [], [], "demo")
        with patch.object(yj, "YonoteAPI", return_value=api), \
             patch.object(ch, "capture_frames", return_value=[m5, m15]), \
             patch.object(ch, "render_chart", return_value=b"png"), \
             patch.object(yj, "upload_png", return_value="https://example/image"):
            result = yj.publish_signal("ICT", s, N(data=N(source_label="spot")), cfg, original_png=b"orig")
        self.assertEqual(result, "created, 2 charts")
        appended = [p["text"] for ep, p in calls if ep == "documents.update" and p.get("append")]
        joined = "\n".join(appended)
        self.assertIn("Оригинальный график бота", joined)
        self.assertIn("### M15", joined)
        self.assertNotIn("### M5", joined)

    def test_288m_signal_skips_duplicate_288m_frame_with_original(self):
        s = sig()
        s.asset = "UNIUSDT"
        s.entry_timeframe = "288m (закрытая свеча, подтверждение Нили)"
        cfg = ("token", "base", ROOT, "p_def", {"storage"}, {"288m": "p_288"})
        api, calls = _api({"p_288": "Статистика 288m"})
        f288 = ch.Frame("288m", 17280, bars(20, 17280), [], [], [], [], "demo")
        h1 = ch.Frame("H1", 3600, bars(20, 3600), [], [], [], [], "demo")
        with patch.object(yj, "YonoteAPI", return_value=api), \
             patch.object(ch, "capture_frames", return_value=[f288, h1]), \
             patch.object(ch, "render_chart", return_value=b"png"), \
             patch.object(yj, "upload_png", return_value="https://example/image"):
            result = yj.publish_signal("ICT", s, N(data=N(source_label="spot")), cfg, original_png=b"orig")
        self.assertEqual(result, "created, 2 charts")
        appended = "\n".join(p["text"] for ep, p in calls if ep == "documents.update" and p.get("append"))
        self.assertIn("Оригинальный график бота", appended)
        self.assertIn("### H1", appended)
        self.assertNotIn("### 288m", appended)

    def test_signal_tf_extraction(self):
        self.assertEqual(yj.normalize_tf("D1 (закрытая свеча)"), "D1")
        self.assertEqual(yj.normalize_tf("288m (закрытая свеча)"), "288m")
        self.assertEqual(yj.normalize_tf("288"), "288m")
        self.assertEqual(ch.normalize_signal_tf("288m (закрытая свеча)"), "288m")
        self.assertEqual(ch.normalize_signal_tf("M5 (закрытая свеча, подтверждение Нили)"), "M5")


class TradeEventTests(unittest.TestCase):
    def _trade(self):
        return N(signal_id="UNIUSDT_S_1", asset="UNIUSDT", display_name="UNI (USDT)", direction=-1,
                 entry_price=4.6, initial_stop=4.858, current_stop=4.858, tp1=4.342, tp2=4.084,
                 tp3=3.826, position_size_label="x", status="OPEN", created_ts=CARD_TITLE_TS,
                 entry_timeframe="D1 (закрытая свеча, подтверждение Нили)", model_name_ru="Нили: W-X-Y (D1)",
                 rr_ratio=3.0, confidence_score=80.0)

    def test_tp1_event_payload_has_tf_breakeven_and_png(self):
        conn = sqlite3.connect(":memory:")
        analysis = N(data=N(bars_m1=[], source_label="BingX Spot", asset="UNIUSDT"))
        with patch.dict(os.environ, {"VAHATRADE_JOURNAL_ENABLED": "1"}):
            js.save_trade_event(conn, "ICT", self._trade(), analysis, event_type="TP1_BE",
                                exit_price=4.342, pnl=1.0, stop_for_chart=4.6,
                                extra_text="TP1: `4.342` · стоп переведён в БУ: `4.600`.",
                                bot_png=b"chart-png")
        row = conn.execute("SELECT event_key,payload,png FROM journal_events").fetchone()
        self.assertEqual(row[0], "UNIUSDT_S_1:TP1_BE")
        p = json.loads(row[1])
        self.assertEqual(p["tf"], "D1")
        self.assertEqual(p["result"], "TP1_BE")
        self.assertIn("БУ", p["label"])
        self.assertEqual(row[2], b"chart-png")

    def _deliver(self, p, *, marker_present=False):
        title = yj.signal_title("ICT", N(**p))
        api = Mock()
        api.markdown.return_value = (
            f"ID бота: `{p['signal_id']}`\n\nJournal event {p['result']} {p['signal_id']}"
            if marker_present else f"ID бота: `{p['signal_id']}`"
        )
        def call(ep, payload):
            if ep == "documents.info":
                did = payload["id"]
                if did == ROOT:
                    return {"data": {"id": ROOT, "title": "OpenWawes", "parentDocumentId": None, "collectionId": "c"}}
                if did == "p_d1":
                    return {"data": {"id": "p_d1", "title": "Статистика D1", "parentDocumentId": ROOT, "collectionId": "c"}}
                if did == "p_m5":
                    return {"data": {"id": "p_m5", "title": "Статистика M5", "parentDocumentId": ROOT, "collectionId": "c"}}
                if did == "card1":
                    return {"data": {"id": "card1", "parentDocumentId": "p_d1",
                                     "text": f"ID бота: `{p['signal_id']}`"}}
            if ep == "documents.list":
                if payload["parentDocumentId"] == "p_d1":
                    return {"data": [{"id": "card1", "title": title}]}
                return {"data": []}
            return {"data": {}}
        api.call.side_effect = call
        cfg = ("token", "base", ROOT, "p_def", {"storage"}, {"D1": "p_d1", "M5": "p_m5"})
        conn = sqlite3.connect(":memory:")
        conn.execute(js._TABLE)
        conn.execute("INSERT INTO journal_events(event_key,signal_id,event_type,payload,png) VALUES (?,?,?,?,?)",
                     ("UNIUSDT_S_1:TP1_BE", "UNIUSDT_S_1", "TP1_BE", json.dumps(p), b"png"))
        with patch.object(js, "YonoteAPI", return_value=api), \
             patch.object(js, "upload_png", return_value="https://yonote.example/img") as upload:
            js.deliver(conn, "UNIUSDT_S_1:TP1_BE", p, b"png", None, cfg)
        return api, upload, conn

    def _payload(self, result="TP1_BE", label="TP1 достигнут · стоп переведён в БУ"):
        return {
            "method": "ICT", "signal_id": "UNIUSDT_S_1", "asset": "UNIUSDT", "display_name": "UNI (USDT)",
            "direction": -1, "entry_price": 4.6, "stop_loss": 4.858, "current_stop": 4.6,
            "tp1": 4.342, "tp2": 4.084, "tp3": 3.826, "created_ts": CARD_TITLE_TS,
            "entry_timeframe": "D1 (закрытая свеча, подтверждение Нили)", "tf": "D1",
            "exit_price": 4.342, "observed": 1800000100.0, "bars": [], "result": result,
            "pnl": 1.0, "label": label,
            "extra_text": "TP1: `4.342` · стоп переведён в БУ: `4.600`.",
            "source": "BingX Spot",
        }

    def test_tp1_event_appended_to_card_in_d1_section(self):
        p = self._payload()
        api, upload, conn = self._deliver(p)
        upload.assert_called_once()
        self.assertEqual(upload.call_args.args[1], "card1")
        update = [c for c in api.call.call_args_list if c.args[0] == "documents.update"]
        self.assertEqual(len(update), 1)
        text = update[0].args[1]["text"]
        self.assertIn("TP1 достигнут · стоп переведён в БУ", text)
        self.assertIn("БУ", text)
        self.assertIn("Journal event TP1_BE UNIUSDT_S_1", text)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM journal_events").fetchone()[0], 0)

    def test_existing_event_marker_prevents_duplicate_screenshot(self):
        p = self._payload(result="STOP_LOSS", label="Стоп-лосс")
        api, upload, conn = self._deliver(p, marker_present=True)
        upload.assert_not_called()
        update = [c for c in api.call.call_args_list if c.args[0] == "documents.update"]
        self.assertEqual(update, [])
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM journal_events").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
