"""Publish signal/TP/SL snapshots to the bot's journal."""
import json
import os
import sqlite3
import threading
import time
from types import SimpleNamespace

from journal_charts import Frame, render_chart
from ict_engine import price_decimals
from yonote_journal import (
    SIGNAL_TF_ORDER,
    YonoteAPI,
    _cfg,
    find_existing,
    normalize_tf,
    signal_tf,
    signal_title,
    tf_section_title,
    unpack_cfg,
    upload_png,
    verify_scope,
)

_lock = threading.Lock()
_worker = None
_TABLE = """CREATE TABLE IF NOT EXISTS journal_events (
    event_key TEXT PRIMARY KEY,
    signal_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    payload TEXT NOT NULL,
    png BLOB,
    url TEXT,
    retry_at REAL DEFAULT 0
)"""


def journal_enabled():
    return os.getenv("VAHATRADE_JOURNAL_ENABLED", "").strip() == "1"


def _fmt(asset, price):
    return f"{float(price):.{price_decimals(asset, float(price))}f}"


def _label(event_type):
    return {
        "STOP_LOSS": "Стоп-лосс",
        "BREAKEVEN_AFTER_TP1": "Стоп в БУ (после TP1)",
        "TRAILED_PROFIT": "Трейлинг-стоп в прибыли",
        "TP1_BE": "TP1 достигнут · стоп переведён в БУ",
        "TP2": "TP2 достигнут · стоп перенесён на TP1",
        "TP2_WIN": "TP2 достигнута (финальная цель)",
        "TP3_WIN": "TP3 достигнута (финальная цель)",
    }.get(event_type, event_type)


def save_trade_event(conn, method, trade, analysis, *, event_type, label=None,
                     exit_price=None, pnl=0.0, stop_for_chart=None, extra_text="",
                     bot_png=None):
    if not journal_enabled():
        return
    stamp = time.time()
    bars = [
        {k: getattr(b, k) for k in ("timestamp", "open", "high", "low", "close")}
        for b in (getattr(analysis.data, "bars_m1", None) or [])[-150:] if b.timestamp <= stamp
    ]
    exit_price = float(trade.current_stop if exit_price is None else exit_price)
    stop_for_chart = float(trade.current_stop if stop_for_chart is None else stop_for_chart)
    payload = dict(
        method=method, signal_id=trade.signal_id, asset=trade.asset,
        display_name=getattr(trade, "display_name", trade.asset),
        direction=trade.direction, entry_price=trade.entry_price,
        stop_loss=trade.initial_stop, current_stop=stop_for_chart,
        tp1=trade.tp1, tp2=trade.tp2, tp3=trade.tp3, created_ts=trade.created_ts,
        entry_timeframe=str(getattr(trade, "entry_timeframe", "") or ""),
        tf=signal_tf(trade),
        exit_price=exit_price, observed=stamp, bars=bars, result=event_type,
        pnl=float(pnl), label=label or _label(event_type), extra_text=extra_text,
        source=analysis.data.source_label,
    )
    event_key = f"{trade.signal_id}:{event_type}"
    conn.execute(_TABLE)
    conn.execute(
        "INSERT OR IGNORE INTO journal_events(event_key,signal_id,event_type,payload,png) VALUES (?,?,?,?,?)",
        (event_key, trade.signal_id, event_type, json.dumps(payload), bot_png),
    )


def save_stop(conn, method, trade, analysis, result, pnl):
    save_trade_event(conn, method, trade, analysis, event_type=result,
                     exit_price=trade.current_stop, pnl=pnl,
                     stop_for_chart=trade.current_stop)


def render_stop(p):
    sig = SimpleNamespace(**p)
    frame = Frame("M1", 60, [SimpleNamespace(**b) for b in p["bars"]],
                  [], [], [], [], "Stop monitoring snapshot")
    png = render_chart(frame, sig, p["method"], p["source"], stop=p)
    return png


def _section_title_for(pid, tf_parents):
    for tf, mapped in (tf_parents or {}).items():
        if mapped == pid:
            return tf_section_title(tf)
    return None


def _candidate_parents(api, root, default_parent, tf, tf_parents):
    candidates = []

    def add(pid):
        if pid and pid not in candidates:
            candidates.append(pid)

    if tf in SIGNAL_TF_ORDER:
        if tf in (tf_parents or {}):
            add(tf_parents[tf])
        else:
            try:
                add(find_existing(api, root, tf_section_title(tf)))
            except Exception:
                pass
        for other in SIGNAL_TF_ORDER:
            add((tf_parents or {}).get(other))
    add(default_parent)
    for pid in (tf_parents or {}).values():
        add(pid)
    return candidates


def deliver(conn, event_key, p, png, url, cfg):
    token, base, root, default_parent, hosts, tf_parents = unpack_cfg(cfg)
    api = YonoteAPI(token, base)
    tf = normalize_tf(p.get("tf") or p.get("entry_timeframe") or "")
    title = signal_title(p["method"], SimpleNamespace(**p))
    chosen_pid, doc = None, None
    for pid in _candidate_parents(api, root, default_parent, tf, tf_parents):
        try:
            verify_scope(api, pid, root, expected_title=_section_title_for(pid, tf_parents))
        except Exception:
            continue
        found = find_existing(api, pid, title)
        if found:
            chosen_pid, doc = pid, found
            break
    if not doc:
        raise ValueError("Signal card pending")
    card = api.call("documents.info", {"id": doc})["data"]
    marker = f"Journal event {p['result']} {p['signal_id']}"
    body = str(card.get("text") or "")
    if marker not in body:
        try:
            body = api.markdown(doc)
        except Exception:
            pass
    if card.get("parentDocumentId") != chosen_pid or p["signal_id"] not in body:
        raise ValueError("Card mismatch")
    if marker not in body:
        if not png:
            png = render_stop(p)
        if not url:
            url = upload_png(api, doc, f"VahaTrade-{p['result']}.png", bytes(png), hosts)
            conn.execute("UPDATE journal_events SET url=? WHERE event_key=?", (url, event_key))
            conn.commit()
        asset = p["asset"]
        lines = [f"\n\n### {p['label']}\n"]
        if p.get("extra_text"):
            lines.append(p["extra_text"] + "\n")
        lines.append(
            f"Цена: `{_fmt(asset, p['exit_price'])}` · Результат: **{p['pnl']:+.2f}R**\n"
        )
        lines.append(f"![{p['label']}]({url})\n\n{marker}")
        api.call("documents.update", {"id": doc, "append": True, "text": "\n".join(lines)})
    conn.execute("DELETE FROM journal_events WHERE event_key=?", (event_key,))
    conn.commit()


def start_stop_worker(db_path):
    global _worker
    if not journal_enabled():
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
            rows = conn.execute(
                "SELECT event_key,payload,png,url FROM journal_events WHERE retry_at<=?",
                (time.time(),),
            ).fetchall()
            for event_key, payload, png, url in rows:
                try:
                    deliver(conn, event_key, json.loads(payload), png, url, _cfg())
                except Exception as exc:
                    conn.execute(
                        "UPDATE journal_events SET retry_at=? WHERE event_key=?",
                        (time.time() + 90, event_key),
                    )
                    conn.commit()
                    print(f"[VahaTrade] Event delivery pending ({type(exc).__name__})", flush=True)
            try:
                import journal_boards
                journal_boards.sync_boards(db_path)
            except Exception as exc:
                try:
                    journal_boards.log_pending(exc)
                except Exception:
                    print(f"[VahaTrade] Boards sync pending ({type(exc).__name__})", flush=True)
            time.sleep(10)
