"""Publish the stop snapshot recorded by the bot's trade monitor."""
import json
import os
import sqlite3
import threading
import time
from types import SimpleNamespace

from journal_charts import Frame, render_chart
from yonote_journal import YonoteAPI, _cfg, verify_scope, signal_title, find_existing, upload_png

_lock = threading.Lock()
_worker = None
_TABLE = """CREATE TABLE IF NOT EXISTS journal_stops (
    signal_id TEXT PRIMARY KEY, payload TEXT NOT NULL, url TEXT, retry_at REAL DEFAULT 0
)"""


def save_stop(conn, method, trade, analysis, result, pnl):
    if os.getenv("VAHATRADE_JOURNAL_ENABLED", "").strip() != "1":
        return
    stamp = time.time()
    bars = [
        {k: getattr(b, k) for k in ("timestamp", "open", "high", "low", "close")}
        for b in analysis.data.bars_m1[-150:] if b.timestamp <= stamp
    ]
    payload = dict(method=method, signal_id=trade.signal_id, asset=trade.asset,
                   direction=trade.direction, entry_price=trade.entry_price,
                   stop_loss=trade.initial_stop, tp1=trade.tp1, tp2=trade.tp2, tp3=trade.tp3,
                   exit_price=trade.current_stop, created_ts=trade.created_ts,
                   observed=stamp, bars=bars, result=result, pnl=pnl,
                   source=analysis.data.source_label)
    conn.execute(_TABLE)
    conn.execute("INSERT OR IGNORE INTO journal_stops(signal_id,payload) VALUES (?,?)",
                 (trade.signal_id, json.dumps(payload)))


def render_stop(p):
    sig = SimpleNamespace(**p)
    frame = Frame("M1", 60, [SimpleNamespace(**b) for b in p["bars"]],
                  [], [], [], [], "Stop monitoring snapshot")
    png = render_chart(frame, sig, p["method"], p["source"], stop=p)
    return png


def deliver(conn, p, url, cfg):
    token, base, root, parent, hosts = cfg
    api = YonoteAPI(token, base)
    verify_scope(api, p["method"], parent, root)
    doc = find_existing(api, parent, signal_title(p["method"], SimpleNamespace(**p)))
    if not doc:
        raise ValueError("Signal card pending")
    card = api.call("documents.info", {"id": doc})["data"]
    marker = "Stop event " + p["signal_id"]
    body = card.get("text", "")
    if card.get("parentDocumentId") != parent or p["signal_id"] not in body:
        raise ValueError("Card mismatch")
    if marker not in body:
        if not url:
            url = upload_png(api, doc, "VahaTrade-STOP.png", render_stop(p), hosts)
            conn.execute("UPDATE journal_stops SET url=? WHERE signal_id=?", (url, p["signal_id"]))
            conn.commit()
        api.call("documents.update", {"id": doc, "append": True, "text":
            f"\n\n### Стоп · {p['exit_price']:.2f} · {p['pnl']:+.2f}R\n\n"
            f"![Стоп M1]({url})\n\n{marker}"})
    conn.execute("DELETE FROM journal_stops WHERE signal_id=?", (p["signal_id"],))
    conn.commit()


def start_stop_worker(db_path):
    global _worker
    if os.getenv("VAHATRADE_JOURNAL_ENABLED", "").strip() != "1":
        return
    with _lock:
        if _worker and _worker.is_alive():
            return
        _worker = threading.Thread(target=_drain, args=(db_path,), daemon=True)
        _worker.start()


def _drain(db_path):
    with sqlite3.connect(db_path, timeout=10) as conn:
        conn.execute(_TABLE)
        while True:
            rows = conn.execute("SELECT signal_id,payload,url FROM journal_stops WHERE retry_at<=?",
                                (time.time(),)).fetchall()
            for signal_id, payload, url in rows:
                try:
                    deliver(conn, json.loads(payload), url, _cfg())
                except Exception as exc:
                    conn.execute("UPDATE journal_stops SET retry_at=? WHERE signal_id=?",
                                 (time.time()+90, signal_id))
                    conn.commit()
                    print(f"[VahaTrade] Stop delivery pending ({type(exc).__name__})", flush=True)
            time.sleep(10)
