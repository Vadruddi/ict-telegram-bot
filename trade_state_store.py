# -*- coding: utf-8 -*-
"""Durable snapshot of active/closed trades in YouNote (free Render DB is ephemeral)."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
from urllib.parse import urlparse

from yonote_journal import YonoteAPI

_LOCK = threading.Lock()
_LAST_SAVED_HASH = None
_START = "<!-- VAHATRADE_ACTIVE_TRADES_STATE_START -->"
_END = "<!-- VAHATRADE_ACTIVE_TRADES_STATE_END -->"
ACTIVE_COLUMNS = (
    "signal_id", "asset", "display_name", "direction", "entry_price",
    "initial_stop", "current_stop", "tp1", "tp2", "tp3",
    "position_size_label", "status", "created_ts", "entry_timeframe",
    "model_name_ru", "rr_ratio", "confidence_score", "card_url", "stop_set_ts",
)
# Backward-compatible alias (older imports/tests use COLUMNS).
COLUMNS = ACTIVE_COLUMNS
CLOSED_COLUMNS = (
    "signal_id", "asset", "display_name", "direction", "entry_price",
    "initial_stop", "tp1", "tp2", "tp3", "position_size_label",
    "entry_timeframe", "model_name_ru", "rr_ratio", "confidence_score",
    "created_ts", "card_url", "closed_ts", "final_status", "exit_price",
    "realized_r", "stop_at_close",
)


def _cfg():
    if os.getenv("VAHATRADE_JOURNAL_ENABLED", "").strip() != "1":
        return None
    token = os.getenv("YONOTE_API_TOKEN", "").strip()
    base = os.getenv("YONOTE_BASE_URL", "").strip().rstrip("/")
    state_id = os.getenv("YONOTE_STATE_ID", "").strip()
    p = urlparse(base)
    if (not token or not state_id or p.scheme != "https" or not p.hostname
            or p.username or p.password or p.query or p.fragment or p.path or p.port):
        return None
    return token, base, state_id


def encode_state(trades, history=None, updated_ts=None):
    payload = {
        "version": 1,
        "updated_ts": float(time.time() if updated_ts is None else updated_ts),
        "trades": trades,
        "closed": list(history or []),
    }
    body = (
        "## VahaTrade — служебное состояние сделок бота\n\n"
        "Автоматически обновляется ботом. Не редактируйте вручную.\n\n"
        + _START + "\n```json\n"
        + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        + "\n```\n" + _END + "\n"
    )
    return body, payload


def decode_state(markdown):
    if not isinstance(markdown, str):
        return None
    i = markdown.find(_START)
    j = markdown.find(_END, i + len(_START)) if i >= 0 else -1
    if i < 0 or j < 0:
        return None
    chunk = markdown[i + len(_START):j]
    if "```json" in chunk:
        chunk = chunk.split("```json", 1)[1]
    if "```" in chunk:
        chunk = chunk.split("```", 1)[0]
    chunk = chunk.strip()
    try:
        data = json.loads(chunk)
    except ValueError:
        return None
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("trades"), list):
        return None
    if not isinstance(data.get("closed", []), list):
        return None
    return data


def _rows_from_db(conn):
    rows = conn.execute(
        "SELECT " + ", ".join(ACTIVE_COLUMNS) + " FROM active_trades ORDER BY created_ts DESC"
    ).fetchall()
    return [dict(zip(ACTIVE_COLUMNS, row)) for row in rows]


def _closed_rows_from_db(conn):
    rows = conn.execute(
        "SELECT " + ", ".join(CLOSED_COLUMNS) + " FROM closed_trades ORDER BY closed_ts DESC"
    ).fetchall()
    return [dict(zip(CLOSED_COLUMNS, row)) for row in rows]


def _hash_payload(payload):
    if not isinstance(payload, dict):
        payload = {}
    part = {
        "trades": payload.get("trades") or [],
        "closed": payload.get("closed") or [],
    }
    raw = json.dumps(part, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def save_active_trades_state(db_path, *, force=False):
    cfg = _cfg()
    if cfg is None:
        return False
    token, base, state_id = cfg
    conn = sqlite3.connect(db_path, timeout=10)
    try:
        trades = _rows_from_db(conn)
        closed = _closed_rows_from_db(conn)
    finally:
        conn.close()
    text, payload = encode_state(trades, closed)
    digest = _hash_payload(payload)
    global _LAST_SAVED_HASH
    with _LOCK:
        if not force and digest == _LAST_SAVED_HASH:
            return False
        api = YonoteAPI(token, base)
        api.call("documents.update", {"id": state_id, "text": text})
        _LAST_SAVED_HASH = digest
    return True


def _valid_trade(row):
    if not isinstance(row, dict):
        return None
    out = {}
    for col in ACTIVE_COLUMNS:
        if col in row:
            out[col] = row[col]
        elif col == "card_url":
            out[col] = ""
        elif col == "stop_set_ts":
            out[col] = None
        else:
            return None
    try:
        out["direction"] = int(out["direction"])
        if out["direction"] not in (-1, 1):
            return None
        for col in ("entry_price", "initial_stop", "current_stop", "tp1", "tp2", "tp3",
                    "created_ts", "rr_ratio", "confidence_score"):
            out[col] = float(out[col])
        if not out["signal_id"] or not out["asset"]:
            return None
    except (TypeError, ValueError):
        return None
    out["signal_id"] = str(out["signal_id"])
    out["asset"] = str(out["asset"])
    out["display_name"] = str(out.get("display_name") or out["asset"])
    out["position_size_label"] = str(out.get("position_size_label") or "")
    out["status"] = str(out.get("status") or "OPEN")
    out["entry_timeframe"] = str(out.get("entry_timeframe") or "")
    out["model_name_ru"] = str(out.get("model_name_ru") or "")
    out["card_url"] = str(out.get("card_url") or "")
    # Старые снимки без stop_set_ts: для OPEN стоп стоит с момента входа,
    # для уже перенесённого стопа (TP1_BE/TP2_LOCKED) не берём бары до рестарта.
    if out.get("stop_set_ts") is None:
        out["stop_set_ts"] = out["created_ts"] if out["status"] == "OPEN" else float(time.time())
    else:
        try:
            out["stop_set_ts"] = float(out["stop_set_ts"])
        except (TypeError, ValueError):
            out["stop_set_ts"] = out["created_ts"] if out["status"] == "OPEN" else float(time.time())
    return out


def _valid_closed(row):
    if not isinstance(row, dict):
        return None
    out = {}
    for col in CLOSED_COLUMNS:
        if col in row:
            out[col] = row[col]
        elif col in ("entry_timeframe", "model_name_ru", "card_url"):
            out[col] = ""
        elif col in ("rr_ratio", "confidence_score", "realized_r"):
            out[col] = 0.0
        elif col == "position_size_label":
            out[col] = ""
        elif col == "stop_at_close":
            out[col] = None
        else:
            return None
    try:
        out["direction"] = int(out["direction"])
        if out["direction"] not in (-1, 1):
            return None
        for col in ("entry_price", "initial_stop", "tp1", "tp2", "tp3", "created_ts",
                    "closed_ts", "exit_price", "realized_r", "rr_ratio", "confidence_score"):
            out[col] = float(out[col])
        if not out["signal_id"] or not out["asset"]:
            return None
    except (TypeError, ValueError):
        return None
    out["signal_id"] = str(out["signal_id"])
    out["asset"] = str(out["asset"])
    out["display_name"] = str(out.get("display_name") or out["asset"])
    out["position_size_label"] = str(out.get("position_size_label") or "")
    out["entry_timeframe"] = str(out.get("entry_timeframe") or "")
    out["model_name_ru"] = str(out.get("model_name_ru") or "")
    out["card_url"] = str(out.get("card_url") or "")
    out["final_status"] = str(out.get("final_status") or "")
    if out.get("stop_at_close") is not None:
        try:
            out["stop_at_close"] = float(out["stop_at_close"])
        except (TypeError, ValueError):
            out["stop_at_close"] = None
    return out


def restore_active_trades_state(db_path):
    global _LAST_SAVED_HASH
    cfg = _cfg()
    if cfg is None:
        return 0
    token, base, state_id = cfg
    api = YonoteAPI(token, base)
    md = api.markdown(state_id)
    data = decode_state(md)
    if data is None:
        return 0
    restored = 0
    conn = sqlite3.connect(db_path, timeout=10)
    try:
        for raw in data.get("trades") or []:
            row = _valid_trade(raw)
            if row is None:
                continue
            placeholders = ", ".join("?" for _ in ACTIVE_COLUMNS)
            cur = conn.execute(
                f"INSERT OR IGNORE INTO active_trades ({', '.join(ACTIVE_COLUMNS)}) VALUES ({placeholders})",
                tuple(row[c] for c in ACTIVE_COLUMNS),
            )
            if cur.rowcount:
                restored += 1
            conn.execute(
                "INSERT OR IGNORE INTO signal_history "
                "(signal_id, asset, direction, entry_price, closed_price, final_status, created_ts, closed_ts, initial_stop, realized_r, neely_badge) "
                "VALUES (?, ?, ?, ?, NULL, 'OPEN', ?, NULL, ?, 0.0, ?)",
                (row["signal_id"], row["asset"], row["direction"], row["entry_price"],
                 row["created_ts"], row["initial_stop"], ""),
            )
        for raw in data.get("closed") or []:
            row = _valid_closed(raw)
            if row is None:
                continue
            placeholders = ", ".join("?" for _ in CLOSED_COLUMNS)
            conn.execute(
                f"INSERT OR IGNORE INTO closed_trades ({', '.join(CLOSED_COLUMNS)}) VALUES ({placeholders})",
                tuple(row[c] for c in CLOSED_COLUMNS),
            )
            conn.execute(
                "INSERT OR IGNORE INTO signal_history "
                "(signal_id, asset, direction, entry_price, closed_price, final_status, created_ts, closed_ts, initial_stop, realized_r, neely_badge) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (row["signal_id"], row["asset"], row["direction"], row["entry_price"],
                 row["exit_price"], row["final_status"], row["created_ts"], row["closed_ts"],
                 row["initial_stop"], row["realized_r"], ""),
            )
        conn.commit()
        local = _rows_from_db(conn)
        local_closed = _closed_rows_from_db(conn)
    finally:
        conn.close()
    if _hash_payload({"trades": local, "closed": local_closed}) == _hash_payload(data):
        with _LOCK:
            _LAST_SAVED_HASH = _hash_payload(data)
    return restored
