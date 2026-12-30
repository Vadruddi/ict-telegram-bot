# -*- coding: utf-8 -*-
"""OpenWawes boards: Active deals, Closed deals, stats and card index in YouNote.

Plain text tables (no screenshots). Updated by the journal background worker from
the local trade registry (active_trades / closed_trades). Manual text outside the
managed block is preserved.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import sqlite3
import time
from types import SimpleNamespace

from config import DB_PATH
from ict_engine import price_decimals
from yonote_journal import (
    ROOT_TITLE,
    SIGNAL_TF_ORDER,
    YonoteAPI,
    _cfg,
    _markdown,
    find_existing,
    normalize_tf,
    signal_title,
    tf_section_title,
    unpack_cfg,
    verify_scope,
)

BOARD_START = "<!-- VAHATRADE_BOARD_START -->"
BOARD_END = "<!-- VAHATRADE_BOARD_END -->"
BOARD_TITLES = (
    ("active", "Активные сделки"),
    ("closed", "Закрытые сделки"),
    ("stats", "Общая статистика"),
    ("coins", "Статистика по монетам"),
    ("cards", "Карточки сделок"),
)
STATUS_LABELS = {
    "OPEN": "Открыта",
    "TP1_BE": "TP1 · стоп в БУ",
    "TP2_LOCKED": "TP2 · стоп на TP1",
}
RESULT_LABELS = {
    "STOP_LOSS": "Стоп-лосс",
    "BREAKEVEN_AFTER_TP1": "БУ после TP1",
    "TRAILED_PROFIT": "Трейлинг в плюсе",
    "TP1_BE": "TP1 взята",
    "TP2": "TP2 взята",
    "TP2_WIN": "TP2 достигнута",
    "TP3_WIN": "TP3 достигнута",
    "MANUAL_CLOSE": "Закрыта вручную",
    "REVERSED": "Разворот",
}

_last_hash = {}
_section_ids = {}
_last_err_log = 0.0


def _hash(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _reset_cache():
    _last_hash.clear()
    _section_ids.clear()


def _msk(ts):
    if not ts:
        return "—"
    try:
        return dt.datetime.fromtimestamp(float(ts), dt.timezone(dt.timedelta(hours=3))).strftime("%d.%m.%Y %H:%M")
    except (TypeError, ValueError, OSError):
        return "—"


def _price(asset, value):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return "—"
    try:
        return f"{v:.{price_decimals(str(asset), v)}f}"
    except Exception:
        return f"{v:g}"


def _tf(row):
    tf = normalize_tf(row.get("entry_timeframe") or "")
    return tf or "—"


def _dir(row):
    return "LONG" if int(row.get("direction") or 0) == 1 else "SHORT"


def _name(row):
    return str(row.get("display_name") or row.get("asset") or "—")


def _safe_url(url):
    url = str(url or "").strip()
    if not url.startswith("https://") and not url.startswith("http://"):
        return ""
    return url.replace(" ", "%20").replace(")", "%29")


def _card_cell(row):
    url = _safe_url(row.get("card_url"))
    return f"[карточка]({url})" if url else "—"


def _r(value):
    try:
        return f"{float(value):+.2f}R"
    except (TypeError, ValueError):
        return "—"


def _winrate(wins, losses):
    total = wins + losses
    return f"{100.0 * wins / total:.1f}%" if total else "—"


def _load_rows(db_path):
    active, closed = [], []
    conn = sqlite3.connect(db_path, timeout=10)
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "active_trades" in tables:
            cur = conn.execute("SELECT * FROM active_trades ORDER BY created_ts DESC")
            cols = [c[0] for c in cur.description]
            for r in cur.fetchall():
                row = dict(zip(cols, r))
                row["_kind"] = "active"
                active.append(row)
        if "closed_trades" in tables:
            cur = conn.execute("SELECT * FROM closed_trades ORDER BY closed_ts DESC")
            cols = [c[0] for c in cur.description]
            for r in cur.fetchall():
                row = dict(zip(cols, r))
                row["_kind"] = "closed"
                closed.append(row)
    finally:
        conn.close()
    return active, closed


def render_active(rows):
    lines = [
        "Виртуальное сопровождение сигналов бота — не реальное исполнение на бирже.",
        "",
        f"Открытых сделок: **{len(rows)}**.",
    ]
    if not rows:
        lines += ["", "Открытых сделок нет."]
        return "\n".join(lines)
    lines += [
        "",
        "| Монета | ТФ | Направление | Вход | Текущий стоп | TP1 | TP2 | TP3 | Статус | Цена | P/L | Карточка |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: | --- |",
    ]
    for row in rows:
        asset = str(row.get("asset") or "")
        status = str(row.get("status") or "OPEN")
        stop = _price(asset, row.get("current_stop"))
        if status == "TP1_BE":
            stop += " (БУ)"
        elif status == "TP2_LOCKED":
            stop += " (на TP1)"
        last_price = row.get("last_price")
        last_r = row.get("last_r")
        price_cell = _price(asset, last_price) if last_price else "—"
        pl_cell = _r(last_r) if (last_price and last_r is not None) else "—"
        lines.append(
            "| {name} | {tf} | {d} | {entry} | {stop} | {tp1} | {tp2} | {tp3} | {st} | {price} | {pl} | {card} |".format(
                name=_markdown(_name(row)), tf=_tf(row), d=_dir(row),
                entry=_price(asset, row.get("entry_price")), stop=_markdown(stop),
                tp1=_price(asset, row.get("tp1")), tp2=_price(asset, row.get("tp2")),
                tp3=_price(asset, row.get("tp3")),
                st=_markdown(STATUS_LABELS.get(status, status)),
                price=price_cell, pl=pl_cell, card=_card_cell(row),
            )
        )
    return "\n".join(lines)


def render_closed(rows):
    lines = [
        "Закрытые виртуальные сделки — не реальное исполнение на бирже.",
        "",
        f"Закрытых сделок: **{len(rows)}**.",
    ]
    if not rows:
        lines += ["", "Закрытых сделок пока нет."]
        return "\n".join(lines)
    lines += [
        "",
        "| Сделка | ТФ | Направление | Открыта | Закрыта | Итог | Вход | Выход | Результат | Нетто | Карточка |",
        "| --- | --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: | --- |",
    ]
    for row in rows:
        asset = str(row.get("asset") or "")
        final_status = str(row.get("final_status") or "")
        lines.append(
            "| {name} | {tf} | {d} | {opened} | {closed} | {res} | {entry} | {exit} | {rr} | {net} | {card} |".format(
                name=_markdown(_name(row)), tf=_tf(row), d=_dir(row),
                opened=_msk(row.get("created_ts")), closed=_msk(row.get("closed_ts")),
                res=_markdown(RESULT_LABELS.get(final_status, final_status or "—")),
                entry=_price(asset, row.get("entry_price")), exit=_price(asset, row.get("exit_price")),
                rr=_r(row.get("realized_r")), net=_r(_row_net_r(row)), card=_card_cell(row),
            )
        )
    return "\n".join(lines)


ROUND_TRIP_FEE = 0.0010  # BingX: 0.05% вход + 0.05% выход


def _row_net_r(row):
    """Реализованный R за вычетом круговой комиссии (объём уже посчитан с комиссией)."""
    try:
        gross = float(row.get("realized_r") or 0.0)
        entry = float(row.get("entry_price") or 0.0)
        stop = float(row.get("initial_stop") or 0.0)
    except (TypeError, ValueError):
        return 0.0
    risk = abs(entry - stop)
    if entry <= 0 or risk <= 0:
        return gross
    fee = entry * ROUND_TRIP_FEE
    return (gross * risk - fee) / (risk + fee)


def _known_closed(rows):
    out = []
    for row in rows:
        try:
            out.append((row, float(row.get("realized_r") or 0.0)))
        except (TypeError, ValueError):
            out.append((row, 0.0))
    return out


def _bucket_stats(rows):
    known = _known_closed(rows)
    wins = sum(1 for _, r in known if r > 0)
    losses = sum(1 for _, r in known if r < 0)
    total_r = sum(r for _, r in known)
    net_r = sum(_row_net_r(row) for row in rows)
    return len(rows), wins, losses, total_r, net_r


def _profit_factor(known):
    wins = sum(r for _, r in known if r > 0)
    losses = abs(sum(r for _, r in known if r < 0))
    if losses > 0:
        return f"{wins / losses:.2f}"
    return "∞" if wins > 0 else "—"


def render_stats(active, closed):
    total, wins, losses, total_r, total_net = _bucket_stats(closed)
    flat = total - wins - losses
    known = _known_closed(closed)
    avg_r = (sum(r for _, r in known) / len(known)) if known else 0.0
    lines = [
        "Сводка по закрытым сделкам бота (виртуальные сделки, не реальное исполнение).",
        "",
        "| Показатель | Значение |",
        "| --- | ---: |",
        f"| Активных сделок | {len(active)} |",
        f"| Закрытых сделок | {total} |",
        f"| В плюсе | {wins} |",
        f"| В минус | {losses} |",
        f"| Безубыток / нейтрально | {flat} |",
        f"| Win rate | {_winrate(wins, losses)} |",
        f"| Суммарный результат | {_r(total_r)} |",
        f"| Суммарный результат (нетто, комиссия 0.10%) | {_r(total_net)} |",
        f"| Средний R на сделку | {_r(avg_r)} |",
        f"| Profit factor (брутто) | {_profit_factor(known)} |",
    ]
    by_tf = {}
    for row in closed:
        by_tf.setdefault(_tf(row), []).append(row)
    if by_tf:
        lines += [
            "",
            "### По таймфреймам",
            "",
            "| ТФ | Сделок | В плюсе | В минус | Win rate | Сумма R | Нетто |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        order = [tf for tf in SIGNAL_TF_ORDER if tf in by_tf] + sorted(t for t in by_tf if t not in SIGNAL_TF_ORDER)
        for tf in order:
            n, w, l, r, net = _bucket_stats(by_tf[tf])
            lines.append(f"| {_markdown(tf)} | {n} | {w} | {l} | {_winrate(w, l)} | {_r(r)} | {_r(net)} |")
    by_dir = {}
    for row in closed:
        by_dir.setdefault(_dir(row), []).append(row)
    if by_dir:
        lines += [
            "",
            "### По направлению",
            "",
            "| Направление | Сделок | В плюсе | В минус | Win rate | Сумма R | Нетто |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for key in sorted(by_dir):
            n, w, l, r, net = _bucket_stats(by_dir[key])
            lines.append(f"| {key} | {n} | {w} | {l} | {_winrate(w, l)} | {_r(r)} | {_r(net)} |")
    by_result = {}
    for row in closed:
        by_result.setdefault(str(row.get("final_status") or ""), []).append(row)
    if by_result:
        lines += [
            "",
            "### По итогу",
            "",
            "| Итог | Сделок | Сумма R | Нетто |",
            "| --- | ---: | ---: | ---: |",
        ]
        for key in sorted(by_result, key=lambda k: -len(by_result[k])):
            n, _, _, r, net = _bucket_stats(by_result[key])
            lines.append(f"| {_markdown(RESULT_LABELS.get(key, key or '—'))} | {n} | {_r(r)} | {_r(net)} |")
    return "\n".join(lines)


def render_by_coin(active, closed):
    assets = {}
    for row in active:
        assets.setdefault(str(row.get("asset") or ""), {"active": 0, "closed": []})
        assets[str(row.get("asset") or "")]["active"] += 1
    for row in closed:
        key = str(row.get("asset") or "")
        assets.setdefault(key, {"active": 0, "closed": []})
        assets[key]["closed"].append(row)
    lines = ["Статистика по монетам (виртуальные сделки бота)."]
    if not assets:
        lines += ["", "Данных пока нет."]
        return "\n".join(lines)
    lines += [
        "",
        "| Монета | Активных | Закрытых | В плюсе | В минус | Win rate | Сумма R | Нетто |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for asset in sorted(assets, key=lambda a: (-len(assets[a]["closed"]), -assets[a]["active"], a)):
        item = assets[asset]
        n, w, l, r, net = _bucket_stats(item["closed"])
        lines.append(
            f"| {_markdown(asset)} | {item['active']} | {n} | {w} | {l} | {_winrate(w, l)} | {_r(r)} | {_r(net)} |"
        )
    return "\n".join(lines)


def render_cards(active, closed):
    rows = []
    for row in active:
        status = STATUS_LABELS.get(str(row.get("status") or "OPEN"), str(row.get("status") or ""))
        rows.append((row, f"Активна ({status})"))
    for row in closed:
        final_status = str(row.get("final_status") or "")
        label = RESULT_LABELS.get(final_status, final_status or "—")
        rows.append((row, f"Закрыта · {label} · {_r(row.get('realized_r'))}"))
    rows.sort(key=lambda item: float(item[0].get("created_ts") or 0.0), reverse=True)
    lines = ["Здесь собраны ссылки на карточки сделок бота. Сами карточки лежат в разделах статистики своего таймфрейма."]
    if not rows:
        lines += ["", "Карточек пока нет."]
        return "\n".join(lines)
    lines += [
        "",
        "| Сделка | ТФ | Направление | Статус | Карточка |",
        "| --- | --- | --- | --- | --- |",
    ]
    for row, status in rows:
        lines.append(
            f"| {_markdown(_name(row))} | {_tf(row)} | {_dir(row)} | {_markdown(status)} | {_card_cell(row)} |"
        )
    return "\n".join(lines)


def build_sections(active, closed):
    return {
        "active": render_active(active),
        "closed": render_closed(closed),
        "stats": render_stats(active, closed),
        "coins": render_by_coin(active, closed),
        "cards": render_cards(active, closed),
    }


def replace_managed(old, content):
    """Insert/replace the managed block; keep any manual content outside it.

    If the document ended up with duplicate/stale board blocks (e.g. after a
    timeout during a concurrent update), collapse everything from the first
    START to the last END into the fresh single block so sync self-heals.
    """
    block = f"{BOARD_START}\n\n{content.strip()}\n\n{BOARD_END}\n"
    old = str(old or "")
    starts, ends = old.count(BOARD_START), old.count(BOARD_END)
    if starts == 0 and ends == 0:
        if not old.strip():
            return block
        return old.rstrip() + "\n\n" + block
    if starts < 1 or ends < 1:
        raise ValueError("Ambiguous automatic board block")
    a = old.index(BOARD_START)
    b = old.rindex(BOARD_END)
    if b < a:
        raise ValueError("Ambiguous automatic board block")
    tail = old[b + len(BOARD_END):]
    if tail.startswith("\n"):
        tail = tail[1:]
    return old[:a] + block + tail


def _ensure_section(api, root, title):
    cached = _section_ids.get(title)
    if cached:
        return cached
    sid = find_existing(api, root, title)
    if not sid:
        info = api.call("documents.info", {"id": root})["data"]
        collection = info.get("collectionId")
        if not collection or info.get("title") != ROOT_TITLE or info.get("parentDocumentId") is not None:
            raise ValueError("Wrong journal root")
        doc = api.call("documents.create", {
            "title": title, "text": "", "collectionId": collection,
            "parentDocumentId": root, "publish": True,
        })["data"]
        if doc.get("parentDocumentId") != root or doc.get("collectionId") != collection or not doc.get("id"):
            raise ValueError("Created board section outside journal")
        sid = doc["id"]
    _section_ids[title] = sid
    return sid


def _children(api, parent):
    out, offset = [], 0
    for _ in range(100):
        page = api.call("documents.list", {"parentDocumentId": parent, "limit": 25, "offset": offset})["data"]
        if not isinstance(page, list):
            raise RuntimeError("Unexpected document list")
        out.extend(page)
        if len(page) < 25:
            break
        offset += len(page)
    return out


def _resolve_card_urls(db_path, api, root, base, default_parent, tf_parents, active, closed):
    missing = [r for r in active + closed if not _safe_url(r.get("card_url"))]
    if not missing:
        return
    tf_parent = {}
    lists = {}
    updates = []
    for tf in SIGNAL_TF_ORDER:
        pid = (tf_parents or {}).get(tf)
        if not pid:
            try:
                pid = find_existing(api, root, tf_section_title(tf))
            except Exception:
                pid = None
        if pid:
            tf_parent[tf] = pid
    for row in missing:
        tf = normalize_tf(row.get("entry_timeframe") or "")
        pid = tf_parent.get(tf)
        if not pid:
            continue
        if pid not in lists:
            try:
                lists[pid] = _children(api, pid)
            except Exception:
                lists[pid] = []
        try:
            title = signal_title("ICT", SimpleNamespace(
                asset=row.get("asset"), direction=int(row.get("direction") or 0),
                created_ts=float(row.get("created_ts") or 0.0)))
        except Exception:
            continue
        for item in lists[pid]:
            if item.get("title") != title:
                continue
            url = str(item.get("url") or "")
            if url.startswith("/"):
                url = base + url
            url = _safe_url(url)
            if not url:
                continue
            row["card_url"] = url
            table = "active_trades" if row.get("_kind") == "active" else "closed_trades"
            updates.append((table, url, row.get("signal_id")))
            break
    if updates:
        conn = sqlite3.connect(db_path, timeout=10)
        try:
            for table, url, sid in updates:
                conn.execute(f"UPDATE {table} SET card_url = ? WHERE signal_id = ?", (url, sid))
            conn.commit()
        finally:
            conn.close()


def sync_boards(db_path, cfg=None, *, api=None, force=False):
    """Render and persist OpenWawes boards; returns number of updated sections."""
    if cfg is None:
        cfg = _cfg()
    if cfg is None:
        return 0
    token, base, root, default_parent, hosts, tf_parents = unpack_cfg(cfg)
    api = api or YonoteAPI(token, base)
    active, closed = _load_rows(db_path)
    try:
        _resolve_card_urls(db_path, api, root, base, default_parent, tf_parents, active, closed)
    except Exception:
        pass
    sections = build_sections(active, closed)
    changed = 0
    for key, title in BOARD_TITLES:
        content = sections[key]
        digest = _hash(content)
        if not force and _last_hash.get(title) == digest:
            continue
        sid = _ensure_section(api, root, title)
        verify_scope(api, sid, root, expected_title=title)
        old = api.markdown(sid)
        new = replace_managed(old, content)
        if new.strip() != str(old or "").strip():
            api.call("documents.update", {"id": sid, "text": new})
            changed += 1
        _last_hash[title] = digest
    return changed


def save_card_url(db_path, signal_id, url):
    url = _safe_url(url)
    if not signal_id or not url:
        return False
    conn = sqlite3.connect(db_path, timeout=10)
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        updated = 0
        for table in ("active_trades", "closed_trades"):
            if table in tables:
                cur = conn.execute(f"UPDATE {table} SET card_url = ? WHERE signal_id = ?", (url, signal_id))
                updated += cur.rowcount
        conn.commit()
        return updated > 0
    finally:
        conn.close()


def on_card_created(signal_id, base, doc):
    """Callback from yonote_journal.publish_signal: remember card URL for boards."""
    try:
        url = str((doc or {}).get("url") or "")
        if url.startswith("/"):
            url = base + url
        if save_card_url(DB_PATH, signal_id, url):
            _last_hash.clear()
    except Exception as exc:
        print(f"[VahaTrade] card url save skipped ({type(exc).__name__})", flush=True)


def log_pending(exc):
    """Rate-limited diagnostic for the journal worker loop."""
    global _last_err_log
    now = time.time()
    if now - _last_err_log >= 300:
        _last_err_log = now
        print(f"[VahaTrade] Boards sync pending ({type(exc).__name__})", flush=True)
