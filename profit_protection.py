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

from config import DB_PATH
from ict_engine import FullICTAnalysis, ICTTradeSignal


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
                    created_ts REAL NOT NULL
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
            conn.commit()
        finally:
            conn.close()


def _fmt_p(asset: str, p: float) -> str:
    return f"{p:.2f}" if asset == "XAUUSD" else f"{p:.1f}"


def get_active_trades(asset: Optional[str] = None) -> List[ActiveTradeRecord]:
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


def can_open_new_signal(sig: ICTTradeSignal, cooldown_sec: int = 2700) -> bool:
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
            return True
        finally:
            conn.close()


def register_new_signal(sig: ICTTradeSignal) -> None:
    init_db()
    with _DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        try:
            for (old_sid,) in conn.execute(
                "SELECT signal_id FROM active_trades WHERE asset = ? AND direction != ?",
                (sig.asset, sig.direction),
            ).fetchall():
                conn.execute(
                    "UPDATE signal_history SET closed_price = ?, final_status = 'REVERSED', closed_ts = ? WHERE signal_id = ?",
                    (sig.entry_price, time.time(), old_sid),
                )
            conn.execute("DELETE FROM active_trades WHERE asset = ? AND direction != ?", (sig.asset, sig.direction))
            conn.execute(
                """
                INSERT OR REPLACE INTO active_trades
                (signal_id, asset, display_name, direction, entry_price, initial_stop, current_stop,
                 tp1, tp2, tp3, position_size_label, status, created_ts)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', ?)
                """,
                (
                    sig.signal_id, sig.asset, sig.display_name, sig.direction,
                    sig.entry_price, sig.stop_loss, sig.stop_loss,
                    sig.tp1, sig.tp2, sig.tp3, sig.position_size_label, sig.created_ts,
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


def close_active_trade_manually(asset: str) -> bool:
    init_db()
    with _DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        try:
            rows = conn.execute("SELECT signal_id FROM active_trades WHERE asset = ?", (asset,)).fetchall()
            if not rows:
                return False
            for (sid,) in rows:
                conn.execute("UPDATE signal_history SET final_status = 'MANUAL_CLOSE', closed_ts = ? WHERE signal_id = ?", (time.time(), sid))
            conn.execute("DELETE FROM active_trades WHERE asset = ?", (asset,))
            conn.commit()
            return True
        finally:
            conn.close()


def evaluate_trade_management(analysis: FullICTAnalysis) -> List[ProtectionEvent]:
    trades = get_active_trades(analysis.data.asset)
    if not trades:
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

                recent_m1 = [b for b in (analysis.data.bars_m1[-3:] if analysis.data.bars_m1 else []) if b.timestamp >= int(tr.created_ts)]
                hi_probe = max([cur_p] + [b.high for b in recent_m1])
                lo_probe = min([cur_p] + [b.low for b in recent_m1])

                # 1. Стоп-лосс / Безубыток / Трейлинг
                if (d == 1 and lo_probe <= tr.current_stop) or (d == -1 and hi_probe >= tr.current_stop):
                    if tr.status == "OPEN":
                        msg = (
                            f"🛑 <b>СТОП-ЛОСС СРАБОТАЛ — {html.escape(tr.display_name)}</b>\n\n"
                            f"• Направление: <b>{'LONG' if d == 1 else 'SHORT'}</b>\n"
                            f"• Вход: <code>{_fmt_p(asset, tr.entry_price)}</code> → Стоп ICT: <code>{_fmt_p(asset, tr.current_stop)}</code>\n"
                            f"• Результат: <b>-1.0R</b>."
                        )
                        st = "STOP_LOSS"
                        real_r = -1.0
                    elif tr.status == "TP1_BE":
                        msg = (
                            f"🛡 <b>ВЫХОД ПО БЕЗУБЫТКУ — {html.escape(tr.display_name)}</b>\n\n"
                            f"• Остаток позиции (2/3) закрыт в точке БУ <code>{_fmt_p(asset, tr.current_stop)}</code>.\n"
                            f"• Сделка закрыта <b>В ПЛЮСЕ</b> благодаря ранее взятому TP1!"
                        )
                        st = "BREAKEVEN_AFTER_TP1"
                        real_r = 0.33
                    else:
                        msg = (
                            f"✅ <b>ТРЕЙЛИНГ-СТОП В ПРИБЫЛИ — {html.escape(tr.display_name)}</b>\n\n"
                            f"• Финальная 1/3 закрыта по стопу на уровне TP1 (<code>{_fmt_p(asset, tr.current_stop)}</code>)."
                        )
                        st = "TRAILED_PROFIT"
                        real_r = 1.33
                    conn.execute("DELETE FROM active_trades WHERE signal_id = ?", (tr.signal_id,))
                    conn.execute(
                        "UPDATE signal_history SET closed_price = ?, final_status = ?, closed_ts = ?, realized_r = ? WHERE signal_id = ?",
                        (tr.current_stop, st, time.time(), real_r, tr.signal_id),
                    )
                    events.append(ProtectionEvent(tr.signal_id, asset, "STOP_HIT", msg))
                    continue

                # 2. TP3
                if (d == 1 and hi_probe >= tr.tp3) or (d == -1 and lo_probe <= tr.tp3):
                    tp3_r = round((1.00 + 2.00 + abs(tr.tp3 - tr.entry_price) / risk_r) / 3.0, 2)
                    msg = (
                        f"🏆 <b>ЦЕЛЬ TP3 ДОСТИГНУТА ({cur_r:+.1f}R) — {html.escape(tr.display_name)}!</b>\n\n"
                        f"• Направление: <b>{'LONG' if d == 1 else 'SHORT'}</b> (вход <code>{_fmt_p(asset, tr.entry_price)}</code>)\n"
                        f"• Цена: <code>{_fmt_p(asset, cur_p)}</code> (TP3: <code>{_fmt_p(asset, tr.tp3)}</code>)\n"
                        f"• <b>Действие:</b> зафиксируйте финальную 1/3 позиции — цель ликвидности (DOL) взята!"
                    )
                    conn.execute("DELETE FROM active_trades WHERE signal_id = ?", (tr.signal_id,))
                    conn.execute(
                        "UPDATE signal_history SET closed_price = ?, final_status = 'TP3_WIN', closed_ts = ?, realized_r = ? WHERE signal_id = ?",
                        (tr.tp3, time.time(), tp3_r, tr.signal_id),
                    )
                    events.append(ProtectionEvent(tr.signal_id, asset, "TP3_WIN", msg))
                    continue

                # 3. TP2
                if ((d == 1 and hi_probe >= tr.tp2) or (d == -1 and lo_probe <= tr.tp2)) and tr.status in ("OPEN", "TP1_BE"):
                    conn.execute("UPDATE active_trades SET status = 'TP2_LOCKED', current_stop = ? WHERE signal_id = ?", (tr.tp1, tr.signal_id))
                    msg = (
                        f"💰 <b>ЦЕЛЬ TP2 ВЗЯТА ({cur_r:+.1f}R) — {html.escape(tr.display_name)}</b>\n\n"
                        f"• Цена: <code>{_fmt_p(asset, cur_p)}</code> (TP2: <code>{_fmt_p(asset, tr.tp2)}</code>)\n"
                        f"• <b>Действие:</b>\n"
                        f"  1) Закройте вторую <b>1/3</b> в прибыль.\n"
                        f"  2) Перенесите стоп остатка на уровень TP1: <code>{_fmt_p(asset, tr.tp1)}</code>.\n"
                        f"  3) Ждём финальный TP3: <code>{_fmt_p(asset, tr.tp3)}</code>."
                    )
                    events.append(ProtectionEvent(tr.signal_id, asset, "TP2", msg))
                    continue

                # 4. TP1 + ПЕРЕВОД СТОПА В БУ
                if ((d == 1 and hi_probe >= tr.tp1) or (d == -1 and lo_probe <= tr.tp1)) and tr.status == "OPEN":
                    conn.execute("UPDATE active_trades SET status = 'TP1_BE', current_stop = ? WHERE signal_id = ?", (tr.entry_price, tr.signal_id))
                    msg = (
                        f"🛡 <b>ЦЕЛЬ TP1 ВЗЯТА — ПЕРЕВЕДИТЕ СТОП В БУ! ({html.escape(tr.display_name)})</b>\n\n"
                        f"• Цена достигла TP1 <code>{_fmt_p(asset, tr.tp1)}</code> (текущая: <code>{_fmt_p(asset, cur_p)}</code>).\n"
                        f"• <b>Действие:</b>\n"
                        f"  1) Зафиксируйте первую <b>1/3</b> позиции.\n"
                        f"  2) <b>Немедленно переставьте стоп-лосс в безубыток (БУ):</b> <code>{_fmt_p(asset, tr.entry_price)}</code>.\n"
                        f"  3) Дальнейшие цели: TP2 <code>{_fmt_p(asset, tr.tp2)}</code> | TP3 <code>{_fmt_p(asset, tr.tp3)}</code>."
                    )
                    events.append(ProtectionEvent(tr.signal_id, asset, "TP1_BE", msg))
                    continue
            conn.commit()
        finally:
            conn.close()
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
                recent_m1 = [b for b in (analysis.data.bars_m1[-3:] if analysis.data.bars_m1 else []) if b.timestamp >= int(al.created_ts)]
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
            "📊 <b>СТАТИСТИКА СДЕЛОК ICT-БОТА</b>\n"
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

    def _badge_line(is_trend: bool, title: str) -> str:
        sub = [r for r in rows if ("тренд" in str(r[8])) == is_trend]
        if not sub:
            return f"  • {title}: пока нет закрытых"
        w = sum(1 for r in sub if float(r[7]) > 0)
        l = len(sub) - w
        sr = sum(float(r[7]) for r in sub)
        return f"  • {title}: <b>{w}+ / {l}−</b> (WR {100.0 * w / len(sub):.0f}%, <b>{sr:+.2f}R</b>)"

    st_map = {
        "TP3_WIN": "🏆 TP3",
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
        sym = "XAU" if asset == "XAUUSD" else "BTC"
        cp_s = _fmt_p(asset, float(cp)) if cp is not None else "—"
        recent_lines.append(
            f"  {ic} <code>{dt_s}</code> {sym} {'L' if int(d) == 1 else 'S'} [{html.escape(str(n_badge))}] ({_fmt_p(asset, float(ep))}→{cp_s}) · <b>{float(rr):+.2f}R</b> <i>{st_map.get(st, st)}</i>"
        )

    return (
        "📊 <b>СТАТИСТИКА СДЕЛОК ICT-БОТА</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"📈 <b>Всего закрыто:</b> <code>{len(rows)}</code>  (в работе: {open_cnt})\n"
        f"✅ <b>Плюсов:</b> <code>{len(wins)}</code>  |  🛑 <b>Минусов:</b> <code>{len(losses)}</code>\n"
        f"🎯 <b>Winrate:</b> <b>{wr:.1f}%</b>  |  💰 <b>Итог:</b> <b>{total_r:+.2f}R</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "<b>По инструментам:</b>\n"
        f"{_asset_line('XAUUSD', '🥇 Золото')}\n"
        f"{_asset_line('BTCUSDT', '₿ Биткоин')}\n"
        "<b>По значку Нили на входе:</b>\n"
        f"{_badge_line(True, '🟢/🔴 По тренду Нили')}\n"
        f"{_badge_line(False, '🟡 На нейтральном (жёлтый)')}\n"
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
    reasons_block = "\n".join(f"  • {html.escape(r)}" for r in sig.reasons_ru)
    neely_sync = ""
    if analysis.neely_top_down_dir == sig.direction:
        neely_sync = "  <i>[✅ согласие с ICT]</i>"
    elif analysis.neely_top_down_dir == -sig.direction:
        neely_sync = "  <i>[⚠️ против ICT]</i>"

    return (
        f"{emoji} <b>ICT СИГНАЛ: {html.escape(sig.display_name)} — {sig.direction_str}</b>\n"
        f"<i>{html.escape(sig.model_name_ru)}</i>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🎯 <b>Цена входа:</b> <code>{_fmt_p(asset, sig.entry_price)}</code>\n"
        f"🛑 <b>Стоп-лосс ICT:</b> <code>{_fmt_p(asset, sig.stop_loss)}</code>\n"
        f"🛡 <b>TP1 (1/3 + Стоп в БУ):</b> <code>{_fmt_p(asset, sig.tp1)}</code>\n"
        f"💰 <b>TP2 (1/3 + Стоп на TP1):</b> <code>{_fmt_p(asset, sig.tp2)}</code>\n"
        f"🏆 <b>TP3 (ERL / DOL):</b> <code>{_fmt_p(asset, sig.tp3)}</code>  <i>(R:R = {sig.rr_ratio}:1)</i>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"📦 <b>Объём ({sig.risk_percent_used}% риска):</b>\n"
        f"<code>{html.escape(sig.position_size_label)}</code>\n\n"
        f"🧠 <b>Логика ICT ({sig.confidence_score:.0f}/100):</b>\n"
        f"{reasons_block}\n\n"
        f"⚡ <b>SMT ({html.escape(analysis.data.smt_display_name)}):</b> {html.escape(analysis.smt.summary_ru)}\n"
        f"🕒 <b>Сессия NY:</b> {html.escape(analysis.session.killzone_ru)} ({analysis.session.ny_time_str})\n"
        f"🧭 <b>Top-Down Вектор (Нили):</b> <b>{html.escape(analysis.neely_top_down_label)}</b>{neely_sync}"
    )


def format_full_digest_html(analysis: FullICTAnalysis) -> str:
    d = analysis.data
    asset = d.asset
    htf = analysis.htf_range
    bias_icon = "🟢 БЫЧИЙ (BSL)" if htf.bias_dir == 1 else ("🔴 МЕДВЕЖИЙ (SSL)" if htf.bias_dir == -1 else "🟡 БАЛАНС")
    s = analysis.session
    mid_txt = f"<code>{_fmt_p(asset, s.midnight_open)}</code>" if s.midnight_open else "—"
    asia_txt = f"<code>{_fmt_p(asset, s.asian_low)} – {_fmt_p(asset, s.asian_high)}</code>" if (s.asian_low and s.asian_high) else "—"
    pd_txt = f"<code>{_fmt_p(asset, s.pdl)} – {_fmt_p(asset, s.pdh)}</code>" if (s.pdl and s.pdh) else "—"
    sw_txt = analysis.sweep_m15.label_ru if analysis.sweep_m15 else (analysis.sweep_h1.label_ru if analysis.sweep_h1 else "нет активного свипа")
    pd_list = ", ".join(f"{z.kind} ({'▲' if z.direction == 1 else '▼'})" for z in analysis.pd_arrays_m15[-4:]) or "нет свежих зон"

    return (
        f"📊 <b>ICT РАЗБОР: {html.escape(d.display_name)}</b>\n"
        f"💵 <b>Цена:</b> <code>{_fmt_p(asset, d.last_price)}</code>  <i>({html.escape(d.source_label)})</i>\n"
        f"🧭 <b>HTF Bias (D1/H4):</b> <b>{bias_icon}</b>\n"
        f"🧭 <b>Top-Down Вектор (Нили):</b> <b>{html.escape(analysis.neely_top_down_label)}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"📐 <b>Dealing Range & IPDA (20 дней):</b>\n"
        f"  • <b>Зона:</b> {html.escape(htf.zone_ru)}\n"
        f"  • <b>Диапазон H4:</b> <code>{_fmt_p(asset, htf.range_low)}</code> | EQ <code>{_fmt_p(asset, htf.equilibrium)}</code> | <code>{_fmt_p(asset, htf.range_high)}</code>\n"
        f"  • <b>Цель ликвидности (DOL):</b> <code>{_fmt_p(asset, htf.dol_target)}</code>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"⚡ <b>SMT Divergence ({html.escape(d.smt_display_name)} = {d.smt_last_price}):</b>\n"
        f"  • {html.escape(analysis.smt.details_ru)}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🕒 <b>Время и Уровни сессии ({s.ny_time_str}):</b>\n"
        f"  • <b>Killzone:</b> {html.escape(s.killzone_ru)}\n"
        f"  • <b>Midnight Open:</b> {mid_txt} | <b>Азия:</b> {asia_txt}\n"
        f"  • <b>Вчера (PDL–PDH):</b> {pd_txt}\n"
        f"  • <b>Свип ликвидности:</b> {html.escape(sw_txt)}\n"
        f"  • <b>Активные PD Arrays M15:</b> {html.escape(pd_list)}\n\n"
        f"🎯 <b>План ICT сейчас:</b>\n"
        f"{html.escape(analysis.watch_hint_ru)}"
    )
