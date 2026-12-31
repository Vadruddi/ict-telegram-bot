# -*- coding: utf-8 -*-
"""
Ведение открытых сделок ICT (24/7: TP1 + перевод в БУ → TP2 → TP3 / Стоп-лосс),
одноразовые пользовательские ценовые алерты с автоудалением и форматирование сообщений Telegram.
"""

from __future__ import annotations

import html
import sqlite3
import threading
import time
from dataclasses import dataclass
from typing import List, Optional, Tuple

from journal_stops import journal_enabled, save_trade_event, start_stop_worker
from config import DB_PATH
from ict_engine import FullICTAnalysis, ICTTradeSignal, price_decimals
import trade_state_store as _state_store

_STATE_RESTORE_LOCK = threading.Lock()
_STATE_RESTORED = False
_BE_FEE_OFFSET = 0.0010  # круговая комиссия BingX 0.05% вход + 0.05% выход
# Кластерный фильтр однонаправленных сигналов (адаптация, не правило Нили):
# не больше 3 активных сделок всего, 2 в одну сторону и 1 новый сигнал в сторону за 30 минут.
_MAX_ACTIVE_TRADES = 3
_MAX_ACTIVE_SAME_DIR = 2
_SAME_DIR_WINDOW_SEC = 1800


def _be_stop_price(asset: str, entry: float, direction: int) -> float:
    """Стоп в БУ с запасом на комиссию: LONG entry*(1+0.10%), SHORT entry*(1-0.10%)."""
    raw = float(entry) * (1.0 + int(direction) * _BE_FEE_OFFSET)
    return round(raw, price_decimals(asset, raw))


def _restore_trades_state_once() -> None:
    """Поднять активные сделки из YouNote после рестарта (БД на Render эфемерна)."""
    global _STATE_RESTORED
    if _STATE_RESTORED:
        return
    with _STATE_RESTORE_LOCK:
        if _STATE_RESTORED:
            return
        try:
            init_db()
            n = _state_store.restore_active_trades_state(DB_PATH)
            _STATE_RESTORED = True
            if n:
                print(f"[VahaTrade] Active trades restored from YouNote: {n}", flush=True)
        except Exception as exc:
            print(f"[VahaTrade] Active trades restore pending ({type(exc).__name__})", flush=True)


def _sync_trades_state() -> None:
    """Сохранить снимок активных сделок в YouNote; ошибки не ломают торговлю.

    Пишем только после успешного восстановления удалённого снимка, иначе
    локальная (пустая после рестарта) БД перезатёрла бы сохранённые сделки.
    """
    if not _STATE_RESTORED:
        return
    try:
        _state_store.save_active_trades_state(DB_PATH)
    except Exception as exc:
        print(f"[VahaTrade] Active trades state save pending ({type(exc).__name__})", flush=True)


@dataclass
class ActiveTradeRecord:
    signal_id: str
    asset: str
    display_name: str
    direction: int
    entry_price: float
    initial_stop: float
    current_stop: float
    tp1: float
    tp2: float
    tp3: float
    position_size_label: str
    status: str                 # "OPEN", "TP1_BE", "TP2_LOCKED"
    created_ts: float
    entry_timeframe: str = ""
    model_name_ru: str = ""
    rr_ratio: float = 0.0
    confidence_score: float = 0.0
    card_url: str = ""
    last_price: float = 0.0
    last_r: float = 0.0
    stop_set_ts: float = 0.0


@dataclass
class ProtectionEvent:
    signal_id: str
    asset: str
    event_type: str
    message_html: str


@dataclass
class PriceAlertRecord:
    alert_id: int
    chat_id: int
    asset: str
    display_name: str
    target_price: float
    condition: str              # "ABOVE" или "BELOW"
    created_price: float
    created_ts: float


_DB_LOCK = threading.RLock()


def init_db() -> None:
    with _DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS active_trades (
                    signal_id TEXT PRIMARY KEY,
                    asset TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    direction INTEGER NOT NULL,
                    entry_price REAL NOT NULL,
                    initial_stop REAL NOT NULL,
                    current_stop REAL NOT NULL,
                    tp1 REAL NOT NULL,
                    tp2 REAL NOT NULL,
                    tp3 REAL NOT NULL,
                    position_size_label TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_ts REAL NOT NULL,
                    entry_timeframe TEXT DEFAULT '',
                    model_name_ru TEXT DEFAULT '',
                    rr_ratio REAL DEFAULT 0,
                    confidence_score REAL DEFAULT 0,
                    card_url TEXT DEFAULT '',
                    last_price REAL DEFAULT 0,
                    last_r REAL DEFAULT 0,
                    stop_set_ts REAL DEFAULT 0
                )
                """
            )
            at_cols = {row[1] for row in conn.execute("PRAGMA table_info(active_trades)").fetchall()}
            for _col, _ddl in (
                ("entry_timeframe", "TEXT DEFAULT ''"),
                ("model_name_ru", "TEXT DEFAULT ''"),
                ("rr_ratio", "REAL DEFAULT 0"),
                ("confidence_score", "REAL DEFAULT 0"),
                ("card_url", "TEXT DEFAULT ''"),
                ("last_price", "REAL DEFAULT 0"),
                ("last_r", "REAL DEFAULT 0"),
                ("stop_set_ts", "REAL DEFAULT 0"),
            ):
                if _col not in at_cols:
                    conn.execute(f"ALTER TABLE active_trades ADD COLUMN {_col} {_ddl}")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS closed_trades (
                    signal_id TEXT PRIMARY KEY,
                    asset TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    direction INTEGER NOT NULL,
                    entry_price REAL NOT NULL,
                    initial_stop REAL NOT NULL,
                    tp1 REAL NOT NULL,
                    tp2 REAL NOT NULL,
                    tp3 REAL NOT NULL,
                    position_size_label TEXT NOT NULL,
                    entry_timeframe TEXT DEFAULT '',
                    model_name_ru TEXT DEFAULT '',
                    rr_ratio REAL DEFAULT 0,
                    confidence_score REAL DEFAULT 0,
                    created_ts REAL NOT NULL,
                    card_url TEXT DEFAULT '',
                    closed_ts REAL NOT NULL,
                    final_status TEXT NOT NULL,
                    exit_price REAL NOT NULL,
                    realized_r REAL DEFAULT 0,
                    stop_at_close REAL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS signal_history (
                    signal_id TEXT PRIMARY KEY,
                    asset TEXT NOT NULL,
                    direction INTEGER NOT NULL,
                    entry_price REAL NOT NULL,
                    closed_price REAL,
                    final_status TEXT NOT NULL,
                    created_ts REAL NOT NULL,
                    closed_ts REAL,
                    initial_stop REAL,
                    realized_r REAL DEFAULT 0.0,
                    neely_badge TEXT DEFAULT '🟡 нейтрал'
                )
                """
            )
            cols = {row[1] for row in conn.execute("PRAGMA table_info(signal_history)").fetchall()}
            if "initial_stop" not in cols:
                conn.execute("ALTER TABLE signal_history ADD COLUMN initial_stop REAL")
            if "realized_r" not in cols:
                conn.execute("ALTER TABLE signal_history ADD COLUMN realized_r REAL DEFAULT 0.0")
            if "neely_badge" not in cols:
                conn.execute("ALTER TABLE signal_history ADD COLUMN neely_badge TEXT DEFAULT '🟡 нейтрал'")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS price_alerts (
                    alert_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id INTEGER NOT NULL,
                    asset TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    target_price REAL NOT NULL,
                    condition TEXT NOT NULL,
                    created_price REAL NOT NULL,
                    created_ts REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS pending_bingx_signals (
                    signal_id TEXT PRIMARY KEY,
                    asset TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    direction INTEGER NOT NULL,
                    entry_price REAL NOT NULL,
                    stop_loss REAL NOT NULL,
                    tp1 REAL NOT NULL,
                    tp2 REAL NOT NULL,
                    tp3 REAL NOT NULL,
                    risk_usd REAL NOT NULL,
                    futures_basis REAL,
                    futures_price REAL,
                    created_ts REAL NOT NULL,
                    executed_order_id TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS signal_dedupe (
                    setup_key TEXT PRIMARY KEY,
                    asset TEXT NOT NULL,
                    created_ts REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS bingx_managed_trades (
                    signal_id TEXT PRIMARY KEY,
                    asset TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    direction INTEGER NOT NULL,
                    position_mode TEXT NOT NULL,
                    position_side TEXT NOT NULL,
                    entry_price REAL NOT NULL,
                    initial_qty REAL NOT NULL,
                    current_sl REAL NOT NULL,
                    sl_order_id TEXT,
                    tp1 REAL NOT NULL,
                    tp2 REAL NOT NULL,
                    tp3 REAL NOT NULL,
                    tp1_order_id TEXT,
                    tp2_order_id TEXT,
                    tp3_order_id TEXT,
                    price_precision INTEGER NOT NULL,
                    qty_precision INTEGER NOT NULL,
                    stage TEXT NOT NULL,
                    created_ts REAL NOT NULL
                )
                """
            )
            conn.commit()
        finally:
            conn.close()


def _fmt_p(asset: str, p: float) -> str:
    return f"{p:.{price_decimals(asset, p)}f}"


def _archive_closed(conn, trade, *, final_status: str, exit_price: float,
                    realized_r: float, closed_ts: Optional[float] = None,
                    stop_at_close: Optional[float] = None) -> None:
    """Сохранить закрытую сделку для разделов YouNote «Закрытые сделки»/статистики."""
    if isinstance(trade, dict):
        get = lambda key, default=None: trade.get(key, default)
    else:
        get = lambda key, default=None: getattr(trade, key, default)
    cols = _state_store.CLOSED_COLUMNS
    vals = {
        "signal_id": get("signal_id", ""),
        "asset": get("asset", ""),
        "display_name": get("display_name", "") or get("asset", ""),
        "direction": int(get("direction", 1) or 1),
        "entry_price": float(get("entry_price", 0.0) or 0.0),
        "initial_stop": float(get("initial_stop", 0.0) or 0.0),
        "tp1": float(get("tp1", 0.0) or 0.0),
        "tp2": float(get("tp2", 0.0) or 0.0),
        "tp3": float(get("tp3", 0.0) or 0.0),
        "position_size_label": str(get("position_size_label", "") or ""),
        "entry_timeframe": str(get("entry_timeframe", "") or ""),
        "model_name_ru": str(get("model_name_ru", "") or ""),
        "rr_ratio": float(get("rr_ratio", 0.0) or 0.0),
        "confidence_score": float(get("confidence_score", 0.0) or 0.0),
        "created_ts": float(get("created_ts", 0.0) or 0.0),
        "card_url": str(get("card_url", "") or ""),
        "closed_ts": float(time.time() if closed_ts is None else closed_ts),
        "final_status": str(final_status),
        "exit_price": float(exit_price),
        "realized_r": round(float(realized_r), 2),
        "stop_at_close": (None if stop_at_close is None else float(stop_at_close)),
    }
    placeholders = ", ".join("?" for _ in cols)
    conn.execute(
        f"INSERT OR REPLACE INTO closed_trades ({', '.join(cols)}) VALUES ({placeholders})",
        tuple(vals[c] for c in cols),
    )


def get_active_trades(asset: Optional[str] = None) -> List[ActiveTradeRecord]:
    _restore_trades_state_once()
    init_db()
    with _DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        try:
            if asset:
                rows = conn.execute("SELECT * FROM active_trades WHERE asset = ? ORDER BY created_ts DESC", (asset,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM active_trades ORDER BY created_ts DESC").fetchall()
            return [ActiveTradeRecord(*r) for r in rows]
        finally:
            conn.close()


def is_setup_seen(setup_key: str) -> bool:
    if not setup_key:
        return False
    init_db()
    with _DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        try:
            return conn.execute(
                "SELECT 1 FROM signal_dedupe WHERE setup_key = ? LIMIT 1", (setup_key,)
            ).fetchone() is not None
        finally:
            conn.close()


def mark_setup_seen(setup_key: str, asset: str) -> None:
    if not setup_key:
        return
    init_db()
    with _DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        try:
            conn.execute(
                "INSERT OR REPLACE INTO signal_dedupe (setup_key, asset, created_ts) VALUES (?, ?, ?)",
                (setup_key, asset, time.time()),
            )
            conn.commit()
        finally:
            conn.close()


def can_open_new_signal(sig: ICTTradeSignal, cooldown_sec: int = 2700) -> bool:
    _restore_trades_state_once()
    init_db()
    with _DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        try:
            # Не открываем вторую сделку по активу, пока текущая сделка ICT ещё в работе!
            if conn.execute("SELECT 1 FROM active_trades WHERE asset = ? LIMIT 1", (sig.asset,)).fetchone():
                return False
            recent = conn.execute(
                "SELECT created_ts FROM signal_history WHERE asset = ? AND direction = ? ORDER BY created_ts DESC LIMIT 1",
                (sig.asset, sig.direction),
            ).fetchone()
            if recent and (time.time() - float(recent[0])) < cooldown_sec:
                return False
            # Кластерный фильтр: не больше 3 активных сделок всего и 2 в одну сторону,
            # не больше 1 нового сигнала в ту же сторону за 30 минут (разные монеты
            # в одном направлении часто дают одновременный стоп на общем отскоке рынка).
            if conn.execute("SELECT COUNT(*) FROM active_trades").fetchone()[0] >= _MAX_ACTIVE_TRADES:
                return False
            if conn.execute(
                "SELECT COUNT(*) FROM active_trades WHERE direction = ?", (sig.direction,)
            ).fetchone()[0] >= _MAX_ACTIVE_SAME_DIR:
                return False
            cutoff = time.time() - _SAME_DIR_WINDOW_SEC
            recent_same_dir = conn.execute(
                "SELECT 1 FROM signal_history WHERE direction = ? AND created_ts >= ? LIMIT 1",
                (sig.direction, cutoff),
            ).fetchone()
            if recent_same_dir:
                return False
            return True
        finally:
            conn.close()


def register_new_signal(sig: ICTTradeSignal) -> None:
    _restore_trades_state_once()
    init_db()
    with _DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        try:
            cur_old = conn.execute(
                "SELECT * FROM active_trades WHERE asset = ? AND direction != ?",
                (sig.asset, sig.direction),
            )
            old_cols = [c[0] for c in cur_old.description]
            for old_row in [dict(zip(old_cols, r)) for r in cur_old.fetchall()]:
                old_sid = old_row["signal_id"]
                old_risk = max(abs(float(old_row["entry_price"]) - float(old_row["initial_stop"])), 1e-9)
                old_r = ((float(sig.entry_price) - float(old_row["entry_price"])) * int(old_row["direction"])) / old_risk
                conn.execute(
                    "UPDATE signal_history SET closed_price = ?, final_status = 'REVERSED', closed_ts = ? WHERE signal_id = ?",
                    (sig.entry_price, time.time(), old_sid),
                )
                _archive_closed(
                    conn, old_row, final_status="REVERSED", exit_price=float(sig.entry_price),
                    realized_r=old_r, stop_at_close=float(old_row["current_stop"]),
                )
            conn.execute("DELETE FROM active_trades WHERE asset = ? AND direction != ?", (sig.asset, sig.direction))
            conn.execute(
                """
                INSERT OR REPLACE INTO active_trades
                (signal_id, asset, display_name, direction, entry_price, initial_stop, current_stop,
                 tp1, tp2, tp3, position_size_label, status, created_ts,
                 entry_timeframe, model_name_ru, rr_ratio, confidence_score, stop_set_ts)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', ?, ?, ?, ?, ?, ?)
                """,
                (
                    sig.signal_id, sig.asset, sig.display_name, sig.direction,
                    sig.entry_price, sig.stop_loss, sig.stop_loss,
                    sig.tp1, sig.tp2, sig.tp3, sig.position_size_label, sig.created_ts,
                    getattr(sig, "entry_timeframe", ""), getattr(sig, "model_name_ru", ""),
                    float(getattr(sig, "rr_ratio", 0.0) or 0.0),
                    float(getattr(sig, "confidence_score", 0.0) or 0.0),
                    float(sig.created_ts),
                ),
            )
            conn.execute(
                """
                INSERT OR REPLACE INTO signal_history
                (signal_id, asset, direction, entry_price, closed_price, final_status, created_ts, closed_ts, initial_stop, realized_r, neely_badge)
                VALUES (?, ?, ?, ?, NULL, 'OPEN', ?, NULL, ?, 0.0, ?)
                """,
                (sig.signal_id, sig.asset, sig.direction, sig.entry_price, sig.created_ts, sig.stop_loss, sig.neely_badge),
            )
            conn.commit()
        finally:
            conn.close()
    _sync_trades_state()


def close_active_trade_manually(asset: str) -> bool:
    init_db()
    closed = False
    with _DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        try:
            cur_rows = conn.execute("SELECT * FROM active_trades WHERE asset = ?", (asset,))
            cols = [c[0] for c in cur_rows.description]
            rows = [dict(zip(cols, r)) for r in cur_rows.fetchall()]
            if not rows:
                return False
            for row in rows:
                sid = row["signal_id"]
                closed_ts = time.time()
                risk = max(abs(float(row["entry_price"]) - float(row["initial_stop"])), 1e-9)
                real_r = ((float(row["current_stop"]) - float(row["entry_price"])) * int(row["direction"])) / risk
                conn.execute("UPDATE signal_history SET closed_price = ?, final_status = 'MANUAL_CLOSE', closed_ts = ?, realized_r = ? WHERE signal_id = ?",
                             (row["current_stop"], closed_ts, round(real_r, 2), sid))
                _archive_closed(conn, row, final_status="MANUAL_CLOSE", exit_price=float(row["current_stop"]),
                                realized_r=real_r, closed_ts=closed_ts, stop_at_close=float(row["current_stop"]))
            conn.execute("DELETE FROM active_trades WHERE asset = ?", (asset,))
            conn.commit()
            closed = True
        finally:
            conn.close()
    if closed:
        _sync_trades_state()
    return closed


def _render_journal_event_png(analysis: FullICTAnalysis, tr: ActiveTradeRecord, stop_for_chart: float) -> Optional[bytes]:
    """Скриншот карточки бота на момент события TP/SL (для YouNote)."""
    if not journal_enabled():
        return None
    try:
        from pathlib import Path
        from types import SimpleNamespace
        from chart_renderer import render_wave_chart

        tf_raw = str(getattr(tr, "entry_timeframe", "") or "")
        tf = tf_raw.split()[0] if tf_raw else ""
        if tf not in ("D1", "H4", "H1", "288m", "M15", "M5"):
            now_sig = getattr(analysis, "signal", None)
            tf = now_sig.entry_timeframe.split()[0] if now_sig and now_sig.entry_timeframe else "H1"
            if tf not in ("D1", "H4", "H1", "288m", "M15", "M5"):
                tf = "H1"
        risk = max(abs(tr.entry_price - tr.initial_stop), 1e-9)
        rr = float(getattr(tr, "rr_ratio", 0.0) or 0.0) or abs(tr.tp3 - tr.entry_price) / risk
        sig = SimpleNamespace(
            asset=tr.asset,
            display_name=tr.display_name,
            direction=tr.direction,
            entry_timeframe=f"{tf} (закрытая свеча, подтверждение Нили)",
            entry_price=tr.entry_price,
            stop_loss=float(stop_for_chart),
            tp1=tr.tp1,
            tp2=tr.tp2,
            tp3=tr.tp3,
            rr_ratio=rr,
            model_name_ru=getattr(tr, "model_name_ru", "") or "Нили",
        )
        p = render_wave_chart(analysis, focus_tf=tf, override_signal=sig)
        raw = Path(p).read_bytes()
        return raw if raw.startswith(b"\x89PNG\r\n\x1a\n") else None
    except Exception as exc:
        print(f"[VahaTrade] event chart skipped ({type(exc).__name__})", flush=True)
        return None


def evaluate_trade_management(analysis: FullICTAnalysis) -> List[ProtectionEvent]:
    start_stop_worker(DB_PATH)
    trades = get_active_trades(analysis.data.asset)
    if not trades:
        _sync_trades_state()
        return []

    cur_p = analysis.data.last_price
    events: List[ProtectionEvent] = []

    with _DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        try:
            for tr in trades:
                d = tr.direction
                asset = tr.asset
                risk_r = max(abs(tr.entry_price - tr.initial_stop), 1e-8)
                cur_r = ((cur_p - tr.entry_price) * d) / risk_r
                conn.execute(
                    "UPDATE active_trades SET last_price = ?, last_r = ? WHERE signal_id = ?",
                    (float(cur_p), round(float(cur_r), 2), tr.signal_id),
                )

                # Экстремумы считаем только после последнего переноса стопа: иначе после TP1/TP2
                # в пробу попадают бары до переноса и сделка ложно закрывается по БУ/трейлингу.
                stop_set_ts = float(getattr(tr, "stop_set_ts", 0.0) or 0.0)
                if stop_set_ts <= 0:
                    stop_set_ts = float(tr.created_ts)
                probe_from = max(float(tr.created_ts), stop_set_ts)
                recent_m1 = [
                    b for b in (analysis.data.bars_m1[-10:] if analysis.data.bars_m1 else [])
                    if b.timestamp >= int(probe_from) and b.timestamp >= int(tr.created_ts)
                ]
                hi_probe = max([cur_p] + [b.high for b in recent_m1])
                lo_probe = min([cur_p] + [b.low for b in recent_m1])

                is_two_tp = abs(tr.tp3 - tr.tp2) < 1e-8
                tp1_r = abs(tr.tp1 - tr.entry_price) / risk_r
                tp2_r = abs(tr.tp2 - tr.entry_price) / risk_r
                tp3_r_val = abs(tr.tp3 - tr.entry_price) / risk_r

                # 1. Стоп-лосс / Безубыток / Трейлинг
                if (d == 1 and lo_probe <= tr.current_stop) or (d == -1 and hi_probe >= tr.current_stop):
                    if tr.status == "OPEN":
                        msg = (
                            f"🛑 <b>СТОП-ЛОСС СРАБОТАЛ — {html.escape(tr.display_name)}</b>\n\n"
                            f"• Направление: <b>{'LONG' if d == 1 else 'SHORT'}</b>\n"
                            f"• Вход: <code>{_fmt_p(asset, tr.entry_price)}</code> → Стоп-лосс: <code>{_fmt_p(asset, tr.current_stop)}</code>\n"
                            f"• Результат: <b>-1.0R</b>."
                        )
                        st = "STOP_LOSS"
                        real_r = -1.0
                    elif tr.status == "TP1_BE":
                        rem_lbl = "50%" if is_two_tp else "2/3"
                        msg = (
                            f"🛡 <b>ВЫХОД ПО БЕЗУБЫТКУ — {html.escape(tr.display_name)}</b>\n\n"
                            f"• Остаток позиции ({rem_lbl}) закрыт на стопе БУ (с учётом комиссии) <code>{_fmt_p(asset, tr.current_stop)}</code>.\n"
                            f"• Сделка закрыта <b>В ПЛЮСЕ</b> благодаря ранее взятому TP1!"
                        )
                        st = "BREAKEVEN_AFTER_TP1"
                        be_r = ((tr.current_stop - tr.entry_price) * d) / risk_r
                        tp1_weight = 0.5 if is_two_tp else (1.0 / 3.0)
                        real_r = round(tp1_weight * tp1_r + (1.0 - tp1_weight) * be_r, 2)
                    else:
                        msg = (
                            f"✅ <b>ТРЕЙЛИНГ-СТОП В ПРИБЫЛИ — {html.escape(tr.display_name)}</b>\n\n"
                            f"• Финальная 1/3 закрыта по стопу на уровне TP1 (<code>{_fmt_p(asset, tr.current_stop)}</code>)."
                        )
                        st = "TRAILED_PROFIT"
                        real_r = round((tp1_r + tp2_r + tp1_r) / 3.0, 2)
                    conn.execute("DELETE FROM active_trades WHERE signal_id = ?", (tr.signal_id,))
                    closed_ts = time.time()
                    conn.execute(
                        "UPDATE signal_history SET closed_price = ?, final_status = ?, closed_ts = ?, realized_r = ? WHERE signal_id = ?",
                        (tr.current_stop, st, closed_ts, real_r, tr.signal_id),
                    )
                    _archive_closed(
                        conn, tr, final_status=st, exit_price=tr.current_stop, realized_r=real_r,
                        closed_ts=closed_ts, stop_at_close=tr.current_stop,
                    )
                    if st == "STOP_LOSS":
                        stop_extra = f"Стоп-лосс: `{_fmt_p(asset, tr.current_stop)}` (вход `{_fmt_p(asset, tr.entry_price)}`)."
                    elif st == "BREAKEVEN_AFTER_TP1":
                        stop_extra = f"Стоп в БУ с запасом на комиссию: `{_fmt_p(asset, tr.current_stop)}` (TP1 уже взят)."
                    else:
                        stop_extra = f"Трейлинг-стоп на уровне TP1: `{_fmt_p(asset, tr.current_stop)}`."
                    save_trade_event(
                        conn, "ICT", tr, analysis,
                        event_type=st, exit_price=tr.current_stop, pnl=real_r,
                        stop_for_chart=tr.current_stop, extra_text=stop_extra,
                        bot_png=_render_journal_event_png(analysis, tr, tr.current_stop),
                    )
                    events.append(ProtectionEvent(tr.signal_id, asset, "STOP_HIT", msg))
                    continue

                # 2. Финальная цель (TP2 в 2-TP режиме или TP3 в 3-TP режиме)
                if (d == 1 and hi_probe >= tr.tp3) or (d == -1 and lo_probe <= tr.tp3):
                    if is_two_tp:
                        fin_r = round(0.5 * (tp1_r + tp2_r), 2)
                        msg = (
                            f"🏆 <b>ФИНАЛЬНАЯ ЦЕЛЬ TP2 ДОСТИГНУТА ({cur_r:+.1f}R) — {html.escape(tr.display_name)}!</b>\n\n"
                            f"• Направление: <b>{'LONG' if d == 1 else 'SHORT'}</b> (вход <code>{_fmt_p(asset, tr.entry_price)}</code>)\n"
                            f"• Цена: <code>{_fmt_p(asset, cur_p)}</code> (TP2: <code>{_fmt_p(asset, tr.tp2)}</code>)\n"
                            f"• <b>Действие:</b> зафиксируйте финальные 50% позиции — цель TP2 взята!"
                        )
                        fin_st = "TP2_WIN"
                    else:
                        fin_r = round((tp1_r + tp2_r + tp3_r_val) / 3.0, 2)
                        msg = (
                            f"🏆 <b>ЦЕЛЬ TP3 ДОСТИГНУТА ({cur_r:+.1f}R) — {html.escape(tr.display_name)}!</b>\n\n"
                            f"• Направление: <b>{'LONG' if d == 1 else 'SHORT'}</b> (вход <code>{_fmt_p(asset, tr.entry_price)}</code>)\n"
                            f"• Цена: <code>{_fmt_p(asset, cur_p)}</code> (TP3: <code>{_fmt_p(asset, tr.tp3)}</code>)\n"
                            f"• <b>Действие:</b> зафиксируйте финальную 1/3 позиции — финальная цель TP3 взята!"
                        )
                        fin_st = "TP3_WIN"
                    conn.execute("DELETE FROM active_trades WHERE signal_id = ?", (tr.signal_id,))
                    closed_ts = time.time()
                    conn.execute(
                        "UPDATE signal_history SET closed_price = ?, final_status = ?, closed_ts = ?, realized_r = ? WHERE signal_id = ?",
                        (tr.tp3, fin_st, closed_ts, fin_r, tr.signal_id),
                    )
                    fin_price = tr.tp2 if is_two_tp else tr.tp3
                    _archive_closed(
                        conn, tr, final_status=fin_st, exit_price=fin_price, realized_r=fin_r,
                        closed_ts=closed_ts, stop_at_close=tr.current_stop,
                    )
                    save_trade_event(
                        conn, "ICT", tr, analysis,
                        event_type=fin_st, exit_price=fin_price, pnl=fin_r,
                        stop_for_chart=tr.current_stop,
                        extra_text=f"Финальная цель: `{_fmt_p(asset, fin_price)}` · стоп был на `{_fmt_p(asset, tr.current_stop)}`.",
                        bot_png=_render_journal_event_png(analysis, tr, tr.current_stop),
                    )
                    events.append(ProtectionEvent(tr.signal_id, asset, fin_st, msg))
                    continue

                # 3. Промежуточный TP2 (только для 3-TP режима)
                if (not is_two_tp) and ((d == 1 and hi_probe >= tr.tp2) or (d == -1 and lo_probe <= tr.tp2)) and tr.status in ("OPEN", "TP1_BE"):
                    part_txt = "две трети (<b>2/3</b> — TP1 и TP2 пройдены разом)" if tr.status == "OPEN" else "вторую <b>1/3</b>"
                    conn.execute(
                        "UPDATE active_trades SET status = 'TP2_LOCKED', current_stop = ?, stop_set_ts = ? WHERE signal_id = ?",
                        (tr.tp1, time.time(), tr.signal_id),
                    )
                    msg = (
                        f"💰 <b>ЦЕЛЬ TP2 ВЗЯТА ({cur_r:+.1f}R) — {html.escape(tr.display_name)}</b>\n\n"
                        f"• Цена: <code>{_fmt_p(asset, cur_p)}</code> (TP2: <code>{_fmt_p(asset, tr.tp2)}</code>)\n"
                        f"• <b>Действие:</b>\n"
                        f"  1) Закройте {part_txt} в прибыль.\n"
                        f"  2) Перенесите стоп остатка на уровень TP1: <code>{_fmt_p(asset, tr.tp1)}</code>.\n"
                        f"  3) Ждём финальный TP3: <code>{_fmt_p(asset, tr.tp3)}</code>."
                    )
                    save_trade_event(
                        conn, "ICT", tr, analysis,
                        event_type="TP2", exit_price=tr.tp2, pnl=round(tp2_r, 2),
                        stop_for_chart=tr.tp1,
                        extra_text=f"TP2: `{_fmt_p(asset, tr.tp2)}` · стоп перенесён на TP1: `{_fmt_p(asset, tr.tp1)}`.",
                        bot_png=_render_journal_event_png(analysis, tr, tr.tp1),
                    )
                    events.append(ProtectionEvent(tr.signal_id, asset, "TP2", msg))
                    continue

                # 4. TP1 + ПЕРЕВОД СТОПА В БУ
                if ((d == 1 and hi_probe >= tr.tp1) or (d == -1 and lo_probe <= tr.tp1)) and tr.status == "OPEN":
                    be_stop = _be_stop_price(asset, tr.entry_price, d)
                    conn.execute(
                        "UPDATE active_trades SET status = 'TP1_BE', current_stop = ?, stop_set_ts = ? WHERE signal_id = ?",
                        (be_stop, time.time(), tr.signal_id),
                    )
                    part1 = "<b>50%</b>" if is_two_tp else "первую <b>1/3</b>"
                    next_line = (
                        f"  3) Финальная цель TP2: <code>{_fmt_p(asset, tr.tp2)}</code>."
                        if is_two_tp
                        else f"  3) Дальнейшие цели: TP2 <code>{_fmt_p(asset, tr.tp2)}</code> | TP3 <code>{_fmt_p(asset, tr.tp3)}</code>."
                    )
                    msg = (
                        f"🛡 <b>ЦЕЛЬ TP1 ВЗЯТА — ПЕРЕВЕДИТЕ СТОП В БУ! ({html.escape(tr.display_name)})</b>\n\n"
                        f"• Цена достигла TP1 <code>{_fmt_p(asset, tr.tp1)}</code> (текущая: <code>{_fmt_p(asset, cur_p)}</code>).\n"
                        f"• <b>Действие:</b>\n"
                        f"  1) Зафиксируйте {part1} позиции.\n"
                        f"  2) <b>Немедленно переставьте стоп-лосс в безубыток (БУ):</b> <code>{_fmt_p(asset, be_stop)}</code> (+0.10% от входа — запас на комиссию).\n"
                        f"{next_line}"
                    )
                    save_trade_event(
                        conn, "ICT", tr, analysis,
                        event_type="TP1_BE", exit_price=tr.tp1, pnl=round(tp1_r, 2),
                        stop_for_chart=be_stop,
                        extra_text=f"TP1: `{_fmt_p(asset, tr.tp1)}` · стоп переведён в БУ с запасом на комиссию: `{_fmt_p(asset, be_stop)}`.",
                        bot_png=_render_journal_event_png(analysis, tr, be_stop),
                    )
                    events.append(ProtectionEvent(tr.signal_id, asset, "TP1_BE", msg))
                    continue
            conn.commit()
        finally:
            conn.close()
    _sync_trades_state()
    return events


# =====================================================================
# ОДНОРАЗОВЫЕ ЦЕНОВЫЕ АЛЕРТЫ (С АВТОУДАЛЕНИЕМ)
# =====================================================================

def add_price_alert(chat_id: int, asset: str, display_name: str, target_price: float, current_price: float) -> PriceAlertRecord:
    init_db()
    condition = "ABOVE" if target_price >= current_price else "BELOW"
    now_ts = time.time()
    with _DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        try:
            cur = conn.execute(
                "INSERT INTO price_alerts (chat_id, asset, display_name, target_price, condition, created_price, created_ts) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (int(chat_id), asset, display_name, float(target_price), condition, float(current_price), now_ts),
            )
            conn.commit()
            return PriceAlertRecord(int(cur.lastrowid), int(chat_id), asset, display_name, float(target_price), condition, float(current_price), now_ts)
        finally:
            conn.close()


def get_price_alerts(chat_id: Optional[int] = None, asset: Optional[str] = None) -> List[PriceAlertRecord]:
    init_db()
    with _DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        try:
            clauses, params = [], []
            if chat_id is not None:
                clauses.append("chat_id = ?")
                params.append(int(chat_id))
            if asset is not None:
                clauses.append("asset = ?")
                params.append(asset)
            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            rows = conn.execute(f"SELECT * FROM price_alerts {where} ORDER BY alert_id ASC", tuple(params)).fetchall()
            return [PriceAlertRecord(*r) for r in rows]
        finally:
            conn.close()


def delete_price_alert(alert_id: int) -> bool:
    init_db()
    with _DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        try:
            cur = conn.execute("DELETE FROM price_alerts WHERE alert_id = ?", (int(alert_id),))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


def evaluate_price_alerts(analysis: FullICTAnalysis) -> List[Tuple[int, str]]:
    alerts = get_price_alerts(asset=analysis.data.asset)
    if not alerts:
        return []
    cur_p = analysis.data.last_price
    asset = analysis.data.asset
    triggered: List[Tuple[int, str]] = []
    with _DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        try:
            for al in alerts:
                recent_m1 = [b for b in (analysis.data.bars_m1[-10:] if analysis.data.bars_m1 else []) if b.timestamp >= int(al.created_ts)]
                hi_p = max([cur_p] + [b.high for b in recent_m1])
                lo_p = min([cur_p] + [b.low for b in recent_m1])
                if (al.condition == "ABOVE" and hi_p >= al.target_price) or (al.condition == "BELOW" and lo_p <= al.target_price):
                    conn.execute("DELETE FROM price_alerts WHERE alert_id = ?", (al.alert_id,))
                    dir_txt = "📈 цена поднялась до уровня" if al.condition == "ABOVE" else "📉 цена опустилась до уровня"
                    msg = (
                        f"🔔 <b>АЛЕРТ СРАБОТАЛ — {html.escape(al.display_name)}!</b>\n\n"
                        f"• Целевой уровень: <code>{_fmt_p(asset, al.target_price)}</code> <i>({dir_txt})</i>\n"
                        f"• Текущая цена: <code>{_fmt_p(asset, cur_p)}</code>\n"
                        f"• <i>Алерт сработал 1 раз и автоматически удалён.</i>"
                    )
                    triggered.append((al.chat_id, msg))
            conn.commit()
        finally:
            conn.close()
    return triggered


def save_pending_bingx_signal(sig: ICTTradeSignal, live_futures_price: Optional[float] = None) -> None:
    init_db()
    with _DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        try:
            conn.execute(
                """
                INSERT OR REPLACE INTO pending_bingx_signals
                (signal_id, asset, display_name, direction, entry_price, stop_loss, tp1, tp2, tp3,
                 risk_usd, futures_basis, futures_price, created_ts, executed_order_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                        (SELECT executed_order_id FROM pending_bingx_signals WHERE signal_id = ?))
                """,
                (
                    sig.signal_id, sig.asset, sig.display_name, sig.direction,
                    sig.entry_price, sig.stop_loss, sig.tp1, sig.tp2, sig.tp3,
                    sig.risk_usd, sig.futures_basis, live_futures_price, sig.created_ts,
                    sig.signal_id,
                ),
            )
            # Храним последние 60 сигналов
            conn.execute(
                """
                DELETE FROM pending_bingx_signals
                WHERE signal_id NOT IN (
                    SELECT signal_id FROM pending_bingx_signals ORDER BY created_ts DESC LIMIT 60
                )
                """
            )
            conn.commit()
        finally:
            conn.close()


def get_pending_bingx_signal(signal_id: str):
    from bingx_trader import PendingSignalRecord

    init_db()
    with _DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        try:
            row = conn.execute(
                """
                SELECT signal_id, asset, display_name, direction, entry_price, stop_loss,
                       tp1, tp2, tp3, risk_usd, futures_basis, futures_price, created_ts, executed_order_id
                FROM pending_bingx_signals WHERE signal_id = ?
                """,
                (signal_id,),
            ).fetchone()
            if not row:
                return None, None
            rec = PendingSignalRecord(
                signal_id=row[0], asset=row[1], display_name=row[2], direction=int(row[3]),
                entry_price=float(row[4]), stop_loss=float(row[5]),
                tp1=float(row[6]), tp2=float(row[7]), tp3=float(row[8]),
                risk_usd=float(row[9]),
                futures_basis=float(row[10]) if row[10] is not None else None,
                futures_price=float(row[11]) if row[11] is not None else None,
                created_ts=float(row[12]),
            )
            return rec, row[13]
        finally:
            conn.close()


def mark_bingx_signal_executed(signal_id: str, order_id: str) -> None:
    init_db()
    with _DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        try:
            conn.execute(
                "UPDATE pending_bingx_signals SET executed_order_id = ? WHERE signal_id = ?",
                (str(order_id or "DONE"), signal_id),
            )
            conn.commit()
        finally:
            conn.close()


def save_bingx_managed_trade(tr) -> None:
    init_db()
    with _DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        try:
            conn.execute(
                """
                INSERT OR REPLACE INTO bingx_managed_trades
                (signal_id, asset, symbol, display_name, direction, position_mode, position_side,
                 entry_price, initial_qty, current_sl, sl_order_id, tp1, tp2, tp3,
                 tp1_order_id, tp2_order_id, tp3_order_id, price_precision, qty_precision, stage, created_ts)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tr.signal_id, tr.asset, tr.symbol, tr.display_name, int(tr.direction),
                    tr.position_mode, tr.position_side, float(tr.entry_price), float(tr.initial_qty),
                    float(tr.current_sl), tr.sl_order_id or "", float(tr.tp1), float(tr.tp2), float(tr.tp3),
                    tr.tp1_order_id or "", tr.tp2_order_id or "", tr.tp3_order_id or "",
                    int(tr.price_precision), int(tr.qty_precision), tr.stage, float(tr.created_ts),
                ),
            )
            conn.commit()
        finally:
            conn.close()


def get_bingx_managed_trades() -> List:
    from bingx_trader import ManagedBingXTrade

    init_db()
    with _DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        try:
            rows = conn.execute(
                """
                SELECT signal_id, asset, symbol, display_name, direction, position_mode, position_side,
                       entry_price, initial_qty, current_sl, sl_order_id, tp1, tp2, tp3,
                       tp1_order_id, tp2_order_id, tp3_order_id, price_precision, qty_precision, stage, created_ts
                FROM bingx_managed_trades ORDER BY created_ts DESC
                """
            ).fetchall()
            return [ManagedBingXTrade(*r) for r in rows]
        finally:
            conn.close()


def update_bingx_managed_trade_sl(signal_id: str, new_sl: float, new_sl_order_id: str, new_stage: str) -> None:
    init_db()
    with _DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        try:
            conn.execute(
                "UPDATE bingx_managed_trades SET current_sl = ?, sl_order_id = ?, stage = ? WHERE signal_id = ?",
                (float(new_sl), str(new_sl_order_id), str(new_stage), signal_id),
            )
            conn.commit()
        finally:
            conn.close()


def delete_bingx_managed_trade(signal_id: str) -> None:
    init_db()
    with _DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        try:
            conn.execute("DELETE FROM bingx_managed_trades WHERE signal_id = ?", (signal_id,))
            conn.commit()
        finally:
            conn.close()


def clear_signal_history() -> None:
    init_db()
    with _DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        try:
            conn.execute("DELETE FROM signal_history WHERE final_status != 'OPEN'")
            conn.commit()
        finally:
            conn.close()


def format_statistics_html(tz_offset_hours: int = 3) -> str:
    import datetime

    init_db()
    with _DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        try:
            rows = conn.execute(
                """
                SELECT asset, direction, entry_price, closed_price, final_status, created_ts, closed_ts,
                       COALESCE(realized_r, 0.0), COALESCE(neely_badge, '🟡 нейтрал')
                FROM signal_history
                WHERE final_status NOT IN ('OPEN', 'MANUAL_CLOSE')
                ORDER BY COALESCE(closed_ts, created_ts) DESC
                """
            ).fetchall()
            open_cnt = conn.execute("SELECT COUNT(*) FROM active_trades").fetchone()[0]
        finally:
            conn.close()

    if not rows:
        return (
            "📊 <b>СТАТИСТИКА БОТА (ВОЛНЫ НИЛИ)</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"<i>Закрытых сделок пока нет (в работе сейчас: {open_cnt}).</i>\n\n"
            "Как только первая сделка закроется по TP1/БУ, TP2, TP3 или стоп-лоссу, "
            "здесь автоматически появятся все плюсы, минусы, Winrate и общий итог в R!"
        )

    wins = [r for r in rows if float(r[7]) > 0]
    losses = [r for r in rows if float(r[7]) <= 0]
    total_r = sum(float(r[7]) for r in rows)
    wr = (100.0 * len(wins) / len(rows)) if rows else 0.0

    def _asset_line(code: str, title: str) -> str:
        sub = [r for r in rows if r[0] == code]
        if not sub:
            return f"  • {title}: пока нет закрытых"
        w = sum(1 for r in sub if float(r[7]) > 0)
        l = len(sub) - w
        sr = sum(float(r[7]) for r in sub)
        return f"  • {title}: <b>{w}+ / {l}−</b> (WR {100.0 * w / len(sub):.0f}%, <b>{sr:+.2f}R</b>)"

    def _badge_line(confirmed: bool, title: str) -> str:
        sub = [r for r in rows if ("подтвержд" in str(r[8])) == confirmed]
        if not sub:
            return f"  • {title}: пока нет закрытых"
        w = sum(1 for r in sub if float(r[7]) > 0)
        l = len(sub) - w
        sr = sum(float(r[7]) for r in sub)
        return f"  • {title}: <b>{w}+ / {l}−</b> (WR {100.0 * w / len(sub):.0f}%, <b>{sr:+.2f}R</b>)"

    st_map = {
        "TP3_WIN": "🏆 TP3",
        "TP2_WIN": "🏆 TP2",
        "TRAILED_PROFIT": "✅ TP1+TP2",
        "BREAKEVEN_AFTER_TP1": "🛡 TP1+БУ",
        "STOP_LOSS": "🛑 Стоп",
        "REVERSED": "🔄 Разворот",
    }
    tz = datetime.timezone(datetime.timedelta(hours=tz_offset_hours))
    recent_lines = []
    for asset, d, ep, cp, st, cts, clts, rr, n_badge in rows[:10]:
        dt_s = datetime.datetime.fromtimestamp(float(clts or cts), tz).strftime("%d.%m %H:%M")
        ic = "🟢" if float(rr) > 0 else "🔴"
        sym = asset[:-4] if asset.endswith("USDT") else asset
        cp_s = _fmt_p(asset, float(cp)) if cp is not None else "—"
        recent_lines.append(
            f"  {ic} <code>{dt_s}</code> {sym} {'L' if int(d) == 1 else 'S'} [{html.escape(str(n_badge))}] ({_fmt_p(asset, float(ep))}→{cp_s}) · <b>{float(rr):+.2f}R</b> <i>{st_map.get(st, st)}</i>"
        )

    return (
        "📊 <b>СТАТИСТИКА БОТА (ВОЛНЫ НИЛИ)</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"📈 <b>Всего закрыто:</b> <code>{len(rows)}</code>  (в работе: {open_cnt})\n"
        f"✅ <b>Плюсов:</b> <code>{len(wins)}</code>  |  🛑 <b>Минусов:</b> <code>{len(losses)}</code>\n"
        f"🎯 <b>Winrate:</b> <b>{wr:.1f}%</b>  |  💰 <b>Итог:</b> <b>{total_r:+.2f}R</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "<b>По инструментам:</b>\n"
        f"{_asset_line('BTCUSDT', '₿ Биткоин')}\n"
        f"{_asset_line('ETHUSDT', '🔷 Эфир')}\n"
        "<b>По подтверждению Нили на входе:</b>\n"
        f"{_badge_line(True, '🟢 Подтверждён (стадия 2)')}\n"
        f"{_badge_line(False, '🟡 Стадия 1 (наблюдение)')}\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "<b>Последние закрытые сделки (до 10):</b>\n"
        + "\n".join(recent_lines)
    )


# =====================================================================
# ФОРМАТИРОВАНИЕ КАРТОЧЕК СИГНАЛА И РАЗБОРА ICT
# =====================================================================

def format_signal_message_html(sig: ICTTradeSignal, analysis: FullICTAnalysis) -> str:
    asset = sig.asset
    emoji = "🟢" if sig.direction == 1 else "🔴"
    act_ru = "КУПИТЬ" if sig.direction == 1 else "ПРОДАТЬ"
    r_str = f"{sig.risk_usd:.0f}" if abs(sig.risk_usd - round(sig.risk_usd)) < 0.005 else f"{sig.risk_usd:.2f}"
    pos_header = f"📦 <b>Сколько {act_ru} (стоп ${r_str}):</b>"
    f_lbl = html.escape(sig.futures_source_label or "фьючерс")
    diff_s = ""
    if sig.futures_stop_loss is not None:
        diff_val = sig.futures_basis or 0.0
        diff_s = f"{diff_val:+.{price_decimals(asset, sig.entry_price)}f}"
        stop_line = (
            f"🛑 <b>Стоп-лосс ({f_lbl}):</b> <code>{_fmt_p(asset, sig.futures_stop_loss)}</code>  "
            f"<i>(спот: {_fmt_p(asset, sig.stop_loss)}, разница {diff_s})</i>\n"
        )
    else:
        stop_line = f"🛑 <b>Стоп-лосс (спот):</b> <code>{_fmt_p(asset, sig.stop_loss)}</code>\n"

    fut_tps = tuple(getattr(sig, k, None) for k in ("futures_tp1", "futures_tp2", "futures_tp3"))
    if all(v is not None for v in fut_tps):
        tp_block = (
            f"🛡 <b>TP1 (1/3 + Стоп в БУ):</b> <code>{_fmt_p(asset, fut_tps[0])}</code>\n"
            f"💰 <b>TP2 (1/3 + Стоп на TP1):</b> <code>{_fmt_p(asset, fut_tps[1])}</code>\n"
            f"🏆 <b>TP3 (Финальная 1/3):</b> <code>{_fmt_p(asset, fut_tps[2])}</code>  <i>(R:R = {sig.rr_ratio}:1)</i>\n"
            f"<i>TP — {f_lbl}; спот: {_fmt_p(asset, sig.tp1)} / {_fmt_p(asset, sig.tp2)} / {_fmt_p(asset, sig.tp3)}"
            f" (разница {diff_s})</i>\n"
        )
    else:
        tp_block = (
            f"🛡 <b>TP1 (1/3 + Стоп в БУ):</b> <code>{_fmt_p(asset, sig.tp1)}</code>\n"
            f"💰 <b>TP2 (1/3 + Стоп на TP1):</b> <code>{_fmt_p(asset, sig.tp2)}</code>\n"
            f"🏆 <b>TP3 (Финальная 1/3):</b> <code>{_fmt_p(asset, sig.tp3)}</code>  <i>(R:R = {sig.rr_ratio}:1)</i>\n"
        )

    return (
        f"{emoji} <b>СИГНАЛ НИЛИ: {html.escape(sig.display_name)} — {sig.direction_str}</b>\n"
        f"<i>{html.escape(sig.model_name_ru)}</i>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🎯 <b>Цена входа:</b> <code>{_fmt_p(asset, sig.entry_price)}</code>\n"
        f"{stop_line}"
        f"{tp_block}"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"{pos_header}\n"
        f"<code>{html.escape(sig.position_size_label)}</code>"
    )


def format_full_digest_html(analysis: FullICTAnalysis) -> str:
    d = analysis.data
    asset = d.asset

    fut_line = ""
    if d.futures_price is not None and d.futures_price > 0:
        basis = d.futures_price - d.last_price
        diff_s = f"{basis:+.{price_decimals(asset, d.last_price)}f}"
        f_lbl = html.escape(d.futures_source_label or "фьючерс")
        fut_line = f"📈 <b>Цена ({f_lbl}):</b> <code>{_fmt_p(asset, d.futures_price)}</code>  <i>(разница со спотом: {diff_s})</i>\n"

    return (
        f"📊 <b>ВОЛНОВОЙ РАЗБОР НИЛИ: {html.escape(d.display_name)}</b>\n"
        f"💵 <b>Цена:</b> <code>{_fmt_p(asset, d.last_price)}</code>  <i>({html.escape(d.source_label)})</i>\n"
        f"{fut_line}"
        f"🎯 <b>План:</b> пунктир на графике — ожидаемый ход к цели и уровень «Триггер» на выбранном ТФ."
    )
