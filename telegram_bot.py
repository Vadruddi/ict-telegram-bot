# -*- coding: utf-8 -*-
"""
Telegram-бот и 24/7 фоновый сканер по системе Гленна Нили (NEoWave):
паттерны D1/288m/H1/M15 и пост-конструктивные подтверждения MEW гл. 6/10.
"""

from __future__ import annotations

import datetime
import html
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests

from yonote_journal import enqueue_signal

from bingx_trader import (
    OrderPlan,
    execute_order_plan,
    format_order_plan_html,
    format_status_html as format_bingx_status_html,
    get_configured_leverage,
    is_auto_be_enabled,
    manage_open_bingx_trades,
    prepare_order_plan,
)
from chart_renderer import render_wave_chart
from config import load_settings, register_chat_id, save_settings, update_setting
from data_feed import fetch_btc_with_eth_smt, fetch_crypto_asset, fetch_crypto_last_price, fetch_eth_with_btc_smt, fetch_top_volume_assets
from ict_engine import FullICTAnalysis, ICTTradeSignal, analyze_ict_full, price_decimals
from skill_gate import check_signal
from profit_protection import (
    add_price_alert,
    can_open_new_signal,
    clear_signal_history,
    close_active_trade_manually,
    delete_price_alert,
    evaluate_price_alerts,
    evaluate_trade_management,
    format_full_digest_html,
    format_signal_message_html,
    format_statistics_html,
    get_active_trades,
    get_pending_bingx_signal,
    get_price_alerts,
    init_db,
    is_setup_seen,
    mark_bingx_signal_executed,
    mark_setup_seen,
    register_new_signal,
    save_bingx_managed_trade,
    save_pending_bingx_signal,
)


BOT_MENU_COMMANDS: List[Dict[str, str]] = [
    {"command": "start", "description": "Главное меню"},
    {"command": "btc", "description": "Биткоин: волновой разбор Нили"},
    {"command": "eth", "description": "Эфир: волновой разбор Нили"},
    {"command": "coin", "description": "Другая монета: волновой разбор по тикеру"},
    {"command": "top", "description": "Топ-30 USDT-перпов BingX по объёму за 24ч и статус сканера"},
    {"command": "trades", "description": "Активные сделки: текущий статус, цена и P/L"},
    {"command": "help", "description": "Памятка: правила Нили"},
]

TIMEFRAMES: Tuple[str, ...] = ("D1", "H4", "H1", "M15", "M5")
DEFAULT_TF = "H1"
COIN_BUTTON = "🔎 Другая монета"
TOP_BUTTON = "📡 Топ-30"
TRADES_BUTTON = "📌 Активные сделки"
_TRADE_STATUS_LABELS = {
    "OPEN": "Открыта",
    "TP1_BE": "TP1 взят · стоп в БУ",
    "TP2_LOCKED": "TP2 взят · стоп на TP1",
}


def match_timeframe(text: str) -> Optional[str]:
    token = (text or "").replace("✅", "").strip().upper()
    return token if token in TIMEFRAMES else None


def build_main_keyboard(selected_tf: str = DEFAULT_TF) -> Dict[str, Any]:
    tf_row = [{"text": (f"✅ {tf}" if tf == selected_tf else tf)} for tf in TIMEFRAMES]
    return {
        "keyboard": [
            [{"text": "₿ Биткоин"}, {"text": "🔷 Эфир"}, {"text": COIN_BUTTON}],
            tf_row,
            [{"text": TRADES_BUTTON}, {"text": TOP_BUTTON}],
        ],
        "resize_keyboard": True,
        "is_persistent": True,
    }


MAIN_REPLY_KEYBOARD = build_main_keyboard()


def fmt_asset_price(asset: str, p: float) -> str:
    return f"{p:.{price_decimals(asset, p)}f}"


def asset_title(asset: str) -> str:
    if asset == "ETHUSDT":
        return "🔷 Эфир (ETH-USDT)"
    if asset == "BTCUSDT":
        return "₿ Биткоин (BTC-USDT)"
    return f"{asset[:-4] if asset.endswith('USDT') else asset} (USDT)"


def format_active_trades_html(trades: List[Any], latest_analysis: Dict[str, Any], quotes: Dict[str, float] = None) -> str:
    lines = ["📌 <b>АКТИВНЫЕ СДЕЛКИ (ВОЛНЫ НИЛИ):</b>", ""]
    quotes = quotes or {}
    for tr in trades:
        cur_a = latest_analysis.get(tr.asset)
        cur_p = None
        try:
            q = float(quotes.get(tr.asset) or 0.0)
            if q > 0:
                cur_p = q
        except (TypeError, ValueError):
            pass
        if cur_p is None and cur_a is not None:
            try:
                lp = float(cur_a.data.last_price)
                if lp > 0:
                    cur_p = lp
            except (TypeError, ValueError, AttributeError):
                pass
        if cur_p is not None:
            cur_r = ((cur_p - tr.entry_price) * tr.direction) / max(abs(tr.entry_price - tr.initial_stop), 1e-8)
            now_txt = f"<code>{fmt_asset_price(tr.asset, cur_p)}</code> (<b>{cur_r:+.2f}R</b>)"
        else:
            # Не показываем цену входа как «текущую» и 0.00R, пока нет свежей котировки.
            now_txt = "—"
        tf = (tr.entry_timeframe or "").split(" ")[0] if tr.entry_timeframe else ""
        tf_s = f" · {html.escape(tf)}" if tf else ""
        status = _TRADE_STATUS_LABELS.get(tr.status, tr.status)
        stop = fmt_asset_price(tr.asset, tr.current_stop)
        if tr.status == "TP1_BE":
            stop += " (БУ)"
        card = ""
        if tr.card_url:
            card = f"\n  <a href=\"{html.escape(tr.card_url, quote=True)}\">Карточка сделки</a>"
        lines.append(
            f"• <b>{html.escape(tr.display_name)}</b> — <b>{'LONG' if tr.direction == 1 else 'SHORT'}</b>{tf_s} · {status}\n"
            f"  Вход: <code>{fmt_asset_price(tr.asset, tr.entry_price)}</code> | Сейчас: {now_txt}\n"
            f"  Стоп: <code>{stop}</code> | TP: <code>{fmt_asset_price(tr.asset, tr.tp1)}</code> / <code>{fmt_asset_price(tr.asset, tr.tp2)}</code> / <code>{fmt_asset_price(tr.asset, tr.tp3)}</code>{card}"
        )
    return "\n".join(lines)


def _trader_now(cfg: Optional[Dict[str, Any]] = None) -> datetime.datetime:
    c = cfg if cfg is not None else load_settings()
    tz_h = int(c.get("timezone_offset_hours", 3))
    return datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=tz_h)))


def is_within_active_hours(cfg: Dict[str, Any]) -> bool:
    if not cfg.get("quiet_mode_enabled", True):
        return True
    now_h = _trader_now(cfg).hour
    s_h = int(cfg.get("active_hour_start", 8))
    e_h = int(cfg.get("active_hour_end", 23))
    return (s_h <= now_h < e_h) if s_h <= e_h else (now_h >= s_h or now_h < e_h)


class ICTBotService:
    def __init__(self, log_callback: Optional[Callable[[str], None]] = None) -> None:
        self.log_cb = log_callback
        self._stop_event = threading.Event()
        self._poll_thread: Optional[threading.Thread] = None
        self._scan_thread: Optional[threading.Thread] = None
        self._top_scan_thread: Optional[threading.Thread] = None
        self._http = requests.Session()
        self._update_offset = 0
        self.bot_username: str = ""
        self.latest_analysis: Dict[str, FullICTAnalysis] = {}
        self.latest_analysis_ts: Dict[str, float] = {}
        self.latest_quotes: Dict[str, tuple] = {}
        self._last_signal_m15_ts: Dict[str, int] = {}
        self._seeded_assets: set[str] = set()
        self._pending_alert_asset: Dict[int, str] = {}
        self._pending_crypto_risk: set[int] = set()
        self._pending_coin: set[int] = set()
        self._chat_tf: Dict[int, str] = {}
        self._chat_asset: Dict[int, str] = {}
        self._pending_order_plans: Dict[str, Tuple[float, OrderPlan]] = {}
        self._scan_lock = threading.Lock()
        self._top_assets: List[Dict[str, Any]] = []
        self._top_assets_ts: float = 0.0
        self._top_cursor: int = 0
        init_db()

    def log(self, msg: str) -> None:
        line = f"[{_trader_now().strftime('%H:%M:%S')}] {msg}"
        if self.log_cb:
            try:
                self.log_cb(line)
            except Exception:
                pass
        else:
            print(line, flush=True)

    @property
    def is_running(self) -> bool:
        return self._poll_thread is not None and self._poll_thread.is_alive()

    def _api_url(self, token: str, method: str) -> str:
        base = os.environ.get("TELEGRAM_API_BASE", "https://api.telegram.org").strip().rstrip("/")
        return f"{base}/bot{token.strip()}/{method}"

    def verify_token(self, token: str) -> Dict[str, Any]:
        r = self._http.get(self._api_url(token, "getMe"), timeout=10)
        data = r.json()
        if not data.get("ok"):
            raise ValueError(data.get("description", "Неверный токен Telegram-бота"))
        return data["result"]

    def send_text(self, chat_id: int, text_html: str, reply_markup: Optional[Dict[str, Any]] = None) -> None:
        token = load_settings().get("telegram_token", "").strip()
        if not token:
            return
        payload: Dict[str, Any] = {
            "chat_id": chat_id,
            "text": text_html,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup is not None:
            payload["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
        try:
            r = self._http.post(self._api_url(token, "sendMessage"), data=payload, timeout=15)
            resp = r.json()
            if not resp.get("ok"):
                self.log(f"Telegram sendMessage отклонён: {resp.get('description', r.status_code)}")
        except Exception as e:
            self.log(f"Ошибка sendMessage: {e}")

    def send_photo(self, chat_id: int, photo_path: Path, caption_html: str = "", reply_markup: Optional[Dict[str, Any]] = None) -> None:
        token = load_settings().get("telegram_token", "").strip()
        if not token:
            return
        short_cap = caption_html if len(caption_html) <= 980 else ""
        data: Dict[str, Any] = {"chat_id": chat_id, "parse_mode": "HTML"}
        if short_cap:
            data["caption"] = short_cap
        if reply_markup is not None and short_cap:
            data["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
        try:
            with open(photo_path, "rb") as f:
                r = self._http.post(
                    self._api_url(token, "sendPhoto"),
                    data=data,
                    files={"photo": (photo_path.name, f, "image/png")},
                    timeout=25,
                )
            resp = r.json()
            if not resp.get("ok"):
                self.log(f"Telegram sendPhoto отклонён: {resp.get('description', r.status_code)}")
            if not short_cap and caption_html:
                self.send_text(chat_id, caption_html, reply_markup=reply_markup)
        except Exception as e:
            self.log(f"Ошибка sendPhoto: {e}")

    def broadcast_text(self, text_html: str, reply_markup: Optional[Dict[str, Any]] = None) -> None:
        rm = reply_markup if reply_markup is not None else MAIN_REPLY_KEYBOARD
        for cid in load_settings().get("chat_ids", []):
            self.send_text(int(cid), text_html, reply_markup=rm)

    def broadcast_photo_and_text(
        self,
        photo_path: Path,
        text_html: str,
        reply_markup: Optional[Dict[str, Any]] = None,
    ) -> None:
        rm = reply_markup if reply_markup is not None else MAIN_REPLY_KEYBOARD
        for cid in load_settings().get("chat_ids", []):
            self.send_photo(int(cid), photo_path, caption_html=text_html, reply_markup=rm)

    def send_chart(
        self,
        chat_id: int,
        analysis: FullICTAnalysis,
        focus_tf: str,
        title: str,
        override_signal: Optional[ICTTradeSignal] = None,
        reply_markup: Optional[Dict[str, Any]] = None,
    ) -> None:
        cp_wave = render_wave_chart(analysis, focus_tf=focus_tf, override_signal=override_signal)
        self.send_photo(
            chat_id,
            cp_wave,
            caption_html=f"🌊 <b>Разметка Нили ({focus_tf}) — {html.escape(title)}</b>",
            reply_markup=reply_markup or MAIN_REPLY_KEYBOARD,
        )

    def _chat_kb(self, chat_id: int) -> Dict[str, Any]:
        return build_main_keyboard(self._chat_tf.get(int(chat_id), DEFAULT_TF))

    def _send_asset_analysis(self, chat_id: int, asset: str, announce: bool = True, use_cache: bool = False) -> None:
        kb = self._chat_kb(chat_id)
        tf = self._chat_tf.get(chat_id, DEFAULT_TF)
        if announce:
            self.send_text(chat_id, f"⏳ Анализирую {html.escape(asset_title(asset))} ({tf}) по волнам Нили...", reply_markup=kb)
        a: Optional[FullICTAnalysis] = None
        cached = self.latest_analysis.get(asset)
        if use_cache and cached is not None and (time.time() - float(getattr(cached.data, "fetched_at", 0) or 0)) <= 180:
            a = cached
        if a is None:
            try:
                a = self.run_single_asset_analysis(asset)
            except Exception as e:
                self.send_text(chat_id, f"⚠️ Ошибка загрузки {html.escape(asset)}: {html.escape(str(e))}", reply_markup=kb)
                return
        self._chat_asset[chat_id] = a.data.asset
        self.send_chart(chat_id, a, tf, a.data.display_name, reply_markup=kb)
        self.send_text(chat_id, format_full_digest_html(a), reply_markup=kb)
        if a.signal is not None and tf in a.signal.entry_timeframe and self._signal_gate(a.signal, a):
            try:
                self._journal_new_signal(a.signal, a)
            except Exception as e:
                self.log(f"[VahaTrade] Журнал сигнала {asset}: {e}")
            entry_kb = self._build_bingx_entry_keyboard(a.signal, a)
            self.send_text(chat_id, format_signal_message_html(a.signal, a), reply_markup=entry_kb)

    def _signal_gate(self, sig: ICTTradeSignal, analysis: FullICTAnalysis) -> bool:
        """Пропуск сигнала через скилл day-trader-crypto; любая ошибка — блок."""
        try:
            res = check_signal(sig)
        except Exception as e:
            self.log(f"[Гейт day-trader-crypto] {getattr(sig, 'asset', '?')}: ошибка гейта — {e}")
            return False
        if not res.allowed:
            self.log(f"[Гейт day-trader-crypto] {getattr(sig, 'asset', '?')}: сигнал отклонён — {res.reason}")
            return False
        self.log(f"[Гейт day-trader-crypto] {getattr(sig, 'asset', '?')}: пропущен — {res.reason}")
        return True

    def _journal_new_signal(self, sig: ICTTradeSignal, analysis: FullICTAnalysis) -> Optional[Path]:
        """Register a fresh signal and enqueue its YouNote card; returns the bot chart path."""
        skey = getattr(sig, "setup_key", "") or sig.signal_id
        if is_setup_seen(skey) or not can_open_new_signal(sig):
            return None
        register_new_signal(sig)
        mark_setup_seen(skey, sig.asset)
        sig_tf = sig.entry_timeframe.split()[0] if sig.entry_timeframe else "M5"
        self.log(f"[VahaTrade] Новый сигнал {sig.asset} {sig_tf}: сделка зарегистрирована, карточка в очереди")
        cp_wave = render_wave_chart(analysis, focus_tf=sig_tf, override_signal=sig)
        try:
            enqueue_signal("ICT", sig, analysis, cp_wave)
        except Exception as e:
            self.log(f"[VahaTrade] Журнал сигнала {sig.asset}: {e}")
        return cp_wave

    def _build_bingx_entry_keyboard(self, sig: ICTTradeSignal, analysis: FullICTAnalysis) -> Dict[str, Any]:
        save_pending_bingx_signal(sig, analysis.data.futures_price)
        r_val = max(1.0, float(load_settings().get("crypto_risk_usd", sig.risk_usd or 30.0)))
        r_str = f"{r_val:.0f}" if abs(r_val - round(r_val)) < 0.005 else f"{r_val:.2f}"
        return {
            "inline_keyboard": [
                [{"text": f"🚀 Открыть на BingX (${r_str})", "callback_data": f"bx_prep:{sig.signal_id}"}]
            ]
        }

    def _register_bot_menu(self, token: str) -> None:
        """Регистрирует список всех команд и синюю кнопку «≡ Меню» слева от поля ввода Telegram."""
        try:
            self._http.post(
                self._api_url(token, "setMyCommands"),
                json={"commands": BOT_MENU_COMMANDS},
                timeout=10,
            )
            self._http.post(
                self._api_url(token, "setChatMenuButton"),
                json={"menu_button": {"type": "commands"}},
                timeout=10,
            )
        except Exception as e:
            self.log(f"Не удалось зарегистрировать кнопку Меню: {e}")

    def start(self) -> None:
        if self.is_running:
            return
        cfg = load_settings()
        token = cfg.get("telegram_token", "").strip()
        if not token:
            raise ValueError("Не задан TELEGRAM_BOT_TOKEN!")
        me = self.verify_token(token)
        try:
            self._http.post(self._api_url(token, "deleteWebhook"), timeout=8)
        except Exception:
            pass
        self._register_bot_menu(token)
        self.bot_username = me.get("username", "")
        self._stop_event.clear()
        self._poll_thread = threading.Thread(target=self._poll_loop, name="ICTPoll", daemon=True)
        self._scan_thread = threading.Thread(target=self._scan_loop, name="ICTScan", daemon=True)
        self._top_scan_thread = threading.Thread(target=self._top_scan_loop, name="ICTScanTop", daemon=True)
        self._poll_thread.start()
        self._scan_thread.start()
        self._top_scan_thread.start()
        self.log(f"Волновой бот Нили @{self.bot_username} запущен! Сканируем BTC, ETH и топ-30 USDT-перпов BingX по объёму (только крипта; D1/H4/H1/M15/M5).")

    def stop(self) -> None:
        self._stop_event.set()
        self.log("Остановка волнового бота Нили...")

    def run_single_asset_analysis(self, asset: str) -> FullICTAnalysis:
        if asset == "BTCUSDT":
            data = fetch_btc_with_eth_smt()
        elif asset == "ETHUSDT":
            data = fetch_eth_with_btc_smt()
        else:
            data = fetch_crypto_asset(asset)
        analysis = analyze_ict_full(data)
        self.latest_analysis[analysis.data.asset] = analysis
        self.latest_analysis_ts[analysis.data.asset] = time.time()
        return analysis

    def _refresh_active_trades_quotes(self, trades) -> Dict[str, float]:
        """Быстро подтянуть текущую спот-цену по активным сделкам (кэш 30 с)."""
        now = time.time()
        out: Dict[str, float] = {}
        for tr in trades:
            asset = (getattr(tr, "asset", "") or "").upper()
            if not asset or asset in out:
                continue
            cached = self.latest_quotes.get(asset)
            if cached and (now - cached[1]) <= 30.0:
                out[asset] = cached[0]
                continue
            try:
                px = fetch_crypto_last_price(asset)
            except Exception:
                px = None
            if px and px > 0:
                self.latest_quotes[asset] = (px, now)
                out[asset] = px
            elif cached:
                out[asset] = cached[0]
        return out

    def _process_analysis_signals(
        self,
        analysis: FullICTAnalysis,
        asset: str,
        cfg: Dict[str, Any],
        has_subs: bool,
        allow_new: bool,
        strict_fresh_bar: bool = True,
    ) -> None:
        # 1. Ведение открытых сделок 24/7
        for ev in evaluate_trade_management(analysis):
            self.log(f"[Trade {asset}] {ev.event_type}")
            if has_subs:
                self.broadcast_text(ev.message_html)

        # 2. Одноразовые ценовые алерты 24/7
        for t_cid, al_html in evaluate_price_alerts(analysis):
            self.log(f"[Alert {asset}] Сработал для {t_cid}")
            self.send_text(t_cid, al_html, reply_markup=self._chat_kb(t_cid))

        # 3. Новые сигналы (для BTC/ETH — строго один раз на свежей закрытой свече M15,
        #    чтобы при перезапуске сервера не прилетел запоздалый сигнал)
        sig = analysis.signal
        setup_key = (getattr(sig, "setup_key", "") or sig.signal_id) if sig is not None else ""
        bar_ts = getattr(analysis, "closed_m15_ts", 0)
        already_processed_bar = False
        if strict_fresh_bar:
            already_processed_bar = bool(bar_ts) and self._last_signal_m15_ts.get(asset) == bar_ts
            bar_age_sec = (time.time() - (bar_ts + 900)) if bar_ts else 0.0
            if bar_ts and bar_age_sec > 210.0 and not already_processed_bar:
                self._last_signal_m15_ts[asset] = bar_ts
                already_processed_bar = True

        # Первый проход после старта/деплоя: уже существующий сигнал не рассылаем повторно,
        # а только запоминаем, чтобы не было дубля после перезапуска (БД на Render эфемерна).
        if asset not in self._seeded_assets:
            self._seeded_assets.add(asset)
            if sig is not None and setup_key:
                mark_setup_seen(setup_key, asset)
                sig_tf = sig.entry_timeframe.split()[0] if sig.entry_timeframe else "M5"
                self.log(f"[Старт] {asset}: текущий сигнал {sig_tf} уже учтён, повторно не отправляем")
            return

        already_seen = bool(sig is not None and is_setup_seen(setup_key))
        if sig is not None and not already_processed_bar and not already_seen and can_open_new_signal(sig):
            if bar_ts:
                self._last_signal_m15_ts[asset] = bar_ts
            if allow_new:
                if not self._signal_gate(sig, analysis):
                    return
                cp_wave = None
                journal_failed = False
                try:
                    cp_wave = self._journal_new_signal(sig, analysis)
                except Exception as e:
                    journal_failed = True
                    self.log(f"[VahaTrade] Журнал сигнала {asset}: {e}")
                if cp_wave is not None or journal_failed:
                    sig_tf = sig.entry_timeframe.split()[0] if sig.entry_timeframe else "M5"
                    if cp_wave is None:
                        cp_wave = render_wave_chart(analysis, focus_tf=sig_tf, override_signal=sig)
                    msg_html = format_signal_message_html(sig, analysis)
                    self.log(f"СИГНАЛ {sig.asset} {sig.direction_str} ({sig.tp_mode}TP) @ {sig.entry_price} | SL {sig.stop_loss} | TP3 {sig.tp3}")
                    if has_subs:
                        wave_cap = f"🌊 <b>Разметка Нили ({sig_tf}) — {html.escape(sig.display_name)}</b>"
                        self.broadcast_photo_and_text(cp_wave, wave_cap, reply_markup=MAIN_REPLY_KEYBOARD)
                        entry_kb = self._build_bingx_entry_keyboard(sig, analysis)
                        self.broadcast_text(msg_html, reply_markup=entry_kb)
            else:
                # Ночью сигнал не отправляем и запоминаем как обработанный,
                # чтобы он не «выстрелил» утром при включении активных часов.
                mark_setup_seen(setup_key, asset)
                self.log(f"Ночной тихий режим: пропущен новый вход по {sig.asset}.")

    def scan_once(self) -> None:
        with self._scan_lock:
            cfg = load_settings()
            has_subs = bool(cfg.get("chat_ids"))
            allow_new = is_within_active_hours(cfg)

            for asset in ("BTCUSDT", "ETHUSDT"):
                if self._stop_event.is_set():
                    break
                try:
                    analysis = self.run_single_asset_analysis(asset)
                except Exception as e:
                    self.log(f"Ошибка загрузки {asset}: {e}")
                    continue
                self._process_analysis_signals(analysis, asset, cfg, has_subs, allow_new, strict_fresh_bar=True)

            # 4. 24/7 Авто-БУ и очистка ордеров для сделок, открытых кнопкой на BingX
            try:
                for bx_msg in manage_open_bingx_trades():
                    self.log("[BingX Auto-BE] Обновление сделки")
                    if has_subs:
                        self.broadcast_text(bx_msg)
            except Exception as e:
                self.log(f"Ошибка BingX Auto-BE: {e}")

    def _refresh_top_assets(self, force: bool = False) -> List[Dict[str, Any]]:
        now = time.time()
        if not force and self._top_assets and (now - self._top_assets_ts) < 600.0:
            return self._top_assets
        try:
            limit = max(5, min(100, int(load_settings().get("top_assets_limit", 30))))
            rows = fetch_top_volume_assets(limit=limit)
        except Exception as e:
            self.log(f"Топ-30: не удалось получить список по объёму: {e}")
            return self._top_assets
        if not rows:
            return self._top_assets
        self._top_assets = [
            {"asset": a, "display_name": n, "volume": float(v)}
            for a, n, v in rows
        ]
        self._top_assets_ts = now
        return self._top_assets

    def _top_scan_batch(self) -> None:
        with self._scan_lock:
            cfg = load_settings()
            has_subs = bool(cfg.get("chat_ids"))
            allow_new = is_within_active_hours(cfg)
            top = self._refresh_top_assets()
            scan_list = [it for it in top if it["asset"] not in ("BTCUSDT", "ETHUSDT")]
            batch = []
            if scan_list:
                batch_size = max(1, min(15, int(cfg.get("top_scan_batch", 6))))
                if self._top_cursor >= len(scan_list):
                    self._top_cursor = 0
                batch = [scan_list[(self._top_cursor + i) % len(scan_list)] for i in range(min(batch_size, len(scan_list)))]
                self._top_cursor = (self._top_cursor + len(batch)) % len(scan_list)
            # Активные сделки (в т.ч. восстановленные из YouNote после рестарта) проверяем каждый цикл,
            # даже если монета не попала в текущую порцию топ-30 или выпала из неё.
            batch_assets = {it["asset"] for it in batch}
            try:
                for tr in get_active_trades():
                    a = (tr.asset or "").upper()
                    if a and a not in ("BTCUSDT", "ETHUSDT") and a not in batch_assets:
                        batch.append({"asset": a, "display_name": tr.display_name, "volume": 0.0})
                        batch_assets.add(a)
            except Exception as e:
                self.log(f"[Топ-30] Не удалось получить активные сделки: {e}")
            for it in batch:
                if self._stop_event.is_set():
                    break
                asset = it["asset"]
                try:
                    analysis = self.run_single_asset_analysis(asset)
                except Exception as e:
                    self.log(f"[Топ-30] Ошибка загрузки {asset}: {e}")
                    continue
                self._process_analysis_signals(analysis, asset, cfg, has_subs, allow_new, strict_fresh_bar=False)

    def _top_scan_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self._top_scan_batch()
            except Exception as e:
                self.log(f"Сбой цикла сканера топ-30: {e}")
            wait_sec = max(30, int(load_settings().get("top_scan_interval_sec", 60)))
            for _ in range(wait_sec):
                if self._stop_event.is_set():
                    break
                time.sleep(1)

    def _scan_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.scan_once()
            except Exception as e:
                self.log(f"Сбой цикла сканирования: {e}")
            wait_sec = max(20, int(load_settings().get("scan_interval_sec", 60)))
            for _ in range(wait_sec):
                if self._stop_event.is_set():
                    break
                time.sleep(1)

    def _build_settings_markup(self) -> Tuple[str, Dict[str, Any]]:
        cfg = load_settings()
        tz_off = int(cfg.get("timezone_offset_hours", 3))
        q_txt = (
            f"Дневной ({cfg['active_hour_start']:02d}:00–{cfg['active_hour_end']:02d}:00 UTC{tz_off:+d}, сделки/алерты 24/7)"
            if cfg.get("quiet_mode_enabled", True)
            else "Круглосуточно 24/7"
        )
        c_risk = float(cfg.get("crypto_risk_usd", 30.0))
        c_risk_s = f"{c_risk:.0f}" if abs(c_risk - round(c_risk)) < 0.005 else f"{c_risk:.2f}"
        auto_be_on = is_auto_be_enabled()
        auto_be_txt = "ВКЛ ✅ (TP1→БУ, TP2→TP1, очистка)" if auto_be_on else "ВЫКЛ (вручную)"
        cur_lev = get_configured_leverage()
        txt = (
            f"⚙️ <b>НАСТРОЙКИ БОТА (ВОЛНЫ НИЛИ)</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"🧩 <b>Движок:</b> паттерны Нили и подтверждения MEW гл. 6/10 (D1 / H4 / H1 / M15 / M5)\n"
            f"💵 <b>Стоп/риск (BTC / ETH / другие монеты):</b> <code>${c_risk_s}</code> <i>(единый фиксированный стоп на BingX)</i>\n"
            f"🛡 <b>Авто-БУ BingX:</b> {auto_be_txt}\n"
            f"🕒 <b>Режим сигналов:</b> {q_txt}\n"
            f"⚡ <b>Плечо BingX:</b> <b>{cur_lev}x</b>\n"
            f"📡 <b>Сканер топ-30:</b> по {int(load_settings().get('top_scan_batch', 6))} монет каждые {int(load_settings().get('top_scan_interval_sec', 60))} сек (D1/H4/H1/M15/M5)\n\n"
            f"<i>Команды:</i> <code>/risk 50</code> | <code>/bingx</code> | <code>/leverage 20</code> | <code>/top</code>"
        )
        kb = {
            "inline_keyboard": [
                [
                    {"text": "☀️ 08:00–23:00", "callback_data": "hours:8_23"},
                    {"text": "🌍 10:00–22:00", "callback_data": "hours:10_22"},
                    {"text": "🌙 24/7 Всегда", "callback_data": "hours:24_7"},
                ],
                [
                    {"text": "10x", "callback_data": "bx_lev:10"},
                    {"text": "15x", "callback_data": "bx_lev:15"},
                    {"text": "20x ⭐", "callback_data": "bx_lev:20"},
                    {"text": "25x", "callback_data": "bx_lev:25"},
                    {"text": "30x", "callback_data": "bx_lev:30"},
                ],
                [
                    {
                        "text": f"🛡 Авто-БУ BingX: {'ВКЛ ✅' if auto_be_on else 'ВЫКЛ ❌'} (нажмите, чтобы переключить)",
                        "callback_data": "bx_autobe:toggle",
                    }
                ],
            ]
        }
        return txt, kb

    def _build_crypto_risk_markup(self) -> Tuple[str, Dict[str, Any]]:
        c_risk = float(load_settings().get("crypto_risk_usd", 30.0))
        c_risk_s = f"{c_risk:.0f}" if abs(c_risk - round(c_risk)) < 0.005 else f"{c_risk:.2f}"
        txt = (
            f"💵 <b>РИСК (СТОП) В ДОЛЛАРАХ — BTC, ETH и другие монеты</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"• Текущая сумма стопа: <b><code>${c_risk_s}</code></b>\n"
            f"• Действует на <b>Биткоин (BTC)</b>, <b>Эфир (ETH)</b> и любую выбранную монету — всегда на полную сумму, без снижения.\n"
            f"• В каждом сигнале и при открытии сделки на BingX бот автоматически посчитает точный объём под стоп <b>${c_risk_s}</b>.\n\n"
            f"👇 <b>Нажмите готовую сумму или просто отправьте своё число в чат</b> (например: <code>25</code> или <code>75</code>):"
        )
        kb = {
            "inline_keyboard": [
                [
                    {"text": "$5", "callback_data": "crisk:5"},
                    {"text": "$10", "callback_data": "crisk:10"},
                    {"text": "$20", "callback_data": "crisk:20"},
                    {"text": "$30", "callback_data": "crisk:30"},
                ],
                [
                    {"text": "$50", "callback_data": "crisk:50"},
                    {"text": "$100", "callback_data": "crisk:100"},
                    {"text": "$200", "callback_data": "crisk:200"},
                    {"text": "$500", "callback_data": "crisk:500"},
                ],
            ]
        }
        return txt, kb

    def _build_alerts_markup(self, chat_id: int) -> Tuple[str, Dict[str, Any]]:
        alerts = get_price_alerts(chat_id=chat_id)
        lines = [
            "🔔 <b>ЦЕНОВЫЕ АЛЕРТЫ (одноразовые)</b>\n"
            "Выберите актив ниже и введите цену — уведомлю 1 раз и автоматически удалю алерт.\n"
        ]
        rows: List[List[Dict[str, str]]] = [[
            {"text": "₿ Биткоин (BTC)", "callback_data": "alert_new:BTCUSDT"},
            {"text": "🔷 Эфир (ETH)", "callback_data": "alert_new:ETHUSDT"},
        ]]
        if alerts:
            lines.append("<b>Активные алерты:</b>")
            for al in alerts:
                p_str = fmt_asset_price(al.asset, al.target_price)
                arrow = "📈 ≥" if al.condition == "ABOVE" else "📉 ≤"
                lines.append(f"  • {html.escape(al.display_name)}: {arrow} <code>{p_str}</code>")
                rows.append([{"text": f"✖ Удалить {al.asset} {p_str}", "callback_data": f"alert_del:{al.alert_id}"}])
        else:
            lines.append("<i>Активных алертов пока нет.</i>")
        return "\n".join(lines), {"inline_keyboard": rows}

    def _handle_message(self, msg: Dict[str, Any]) -> None:
        chat_id = int(msg.get("chat", {}).get("id", 0))
        if not chat_id:
            return
        text = (msg.get("text") or "").strip()
        cfg = load_settings()
        owner_id = cfg.get("owner_chat_id")
        if owner_id is not None and int(owner_id) != chat_id and chat_id not in [int(x) for x in cfg.get("chat_ids", [])]:
            self.send_text(chat_id, "🔒 Это персональный торговый бот владельца.")
            return
        register_chat_id(chat_id)
        kb = self._chat_kb(chat_id)
        low = text.strip().lower()

        if text.startswith("/start"):
            welcome = (
                "👋 <b>Добро пожаловать в волновой бот Нили (NEoWave)!</b>\n\n"
                "Бот работает по системе Гленна Нили для <b>Биткоина (BTC-USDT)</b>, <b>Эфира (ETH-USDT)</b> и любой другой монеты по тикеру:\n"
                "• 🌊 <b>Волновая разметка D1 / H4 / H1 / M15 / M5:</b> импульс, терминал, плоскость, зигзаг, треугольники, диаметрик, симметрик и сложные коррекции\n"
                "• ✅ <b>Подтверждение паттернов (MEW гл. 6/10)</b> по закрытым свечам\n"
                "• 🎯 <b>На графике:</b> пунктир — куда ожидается цена, и уровень входа после пересечения триггера\n"
                "• 📊 <b>Сигналы:</b> только по подтверждённому паттерну, стоп за экстремумом, цели 1R / 2R / 3R\n"
                "• 📡 <b>Сканер топ-30:</b> бот постоянно мониторит 30 монет с наибольшим объёмом за 24ч на всех ТФ и присылает сигналы\n\n"
                "👇 <b>Выберите монету и таймфрейм кнопками внизу:</b>"
            )
            self.send_text(chat_id, welcome, reply_markup=kb)
            return

        if low.startswith("/coin"):
            arg = text[len("/coin"):].strip()
            self._pending_crypto_risk.discard(chat_id)
            self._pending_alert_asset.pop(chat_id, None)
            if arg:
                self._pending_coin.discard(chat_id)
                self._send_asset_analysis(chat_id, arg.upper())
            else:
                self._pending_coin.add(chat_id)
                self.send_text(
                    chat_id,
                    "🔎 <b>Другая монета</b>\n\nОтправьте тикер монеты (например: <code>SOL</code>, <code>DOGE</code>, <code>XRP</code>).\nДанные возьму с BingX / Binance.",
                    reply_markup=kb,
                )
            return

        if text.startswith("/btc "):
            try:
                val = max(50.0, float(text.split()[1].replace(",", ".")))
                update_setting("btc_deposit_usd", val)
                self.send_text(chat_id, f"✅ Депозит Биткоина обновлён: <b>${val:.0f}</b>", reply_markup=kb)
            except Exception:
                self.send_text(chat_id, "Пример: <code>/btc 2000</code>", reply_markup=kb)
            return

        if text.startswith("/eth "):
            try:
                val = max(50.0, float(text.split()[1].replace(",", ".")))
                update_setting("eth_deposit_usd", val)
                self.send_text(chat_id, f"✅ Депозит Эфира обновлён: <b>${val:.0f}</b>", reply_markup=kb)
            except Exception:
                self.send_text(chat_id, "Пример: <code>/eth 2000</code>", reply_markup=kb)
            return

        if text.startswith("/risk "):
            try:
                val = max(1.0, float(text.split()[1].replace("$", "").replace(",", ".")))
                update_setting("crypto_risk_usd", val)
                self._pending_crypto_risk.discard(chat_id)
                v_s = f"{val:.0f}" if abs(val - round(val)) < 0.005 else f"{val:.2f}"
                self.send_text(chat_id, f"✅ Сумма стопа для BTC, ETH и других монет установлена: <b>${v_s}</b>", reply_markup=kb)
            except Exception:
                self.send_text(chat_id, "Пример: <code>/risk 50</code>", reply_markup=kb)
            return

        if low.startswith("/bingx"):
            self.send_text(chat_id, format_bingx_status_html(), reply_markup=kb)
            return

        if low.startswith("/leverage"):
            parts = text.split()
            if len(parts) < 2:
                cur_l = get_configured_leverage()
                lev_kb = {
                    "inline_keyboard": [
                        [
                            {"text": "10x", "callback_data": "bx_lev:10"},
                            {"text": "15x", "callback_data": "bx_lev:15"},
                            {"text": "20x ⭐", "callback_data": "bx_lev:20"},
                            {"text": "25x", "callback_data": "bx_lev:25"},
                            {"text": "30x", "callback_data": "bx_lev:30"},
                        ]
                    ]
                }
                self.send_text(
                    chat_id,
                    f"⚙️ <b>ПЛЕЧО ДЛЯ BINGX (ISOLATED)</b>\n"
                    f"• Текущее плечо: <b>{cur_l}x</b>\n"
                    f"• Рекомендуем <b>15–25x</b>, чтобы стоп 1.5% всегда был далеко от ликвидации.\n\n"
                    f"👇 Выберите кнопкой ниже или введите вручную (например: <code>/leverage 20</code>):",
                    reply_markup=lev_kb,
                )
                return
            try:
                val = max(1, min(100, int(parts[1].lower().replace("x", ""))))
                update_setting("bingx_leverage", val)
                warn = (
                    "\n⚠️ <i>При плече ≥ 40x и ISOLATED марже ликвидация может наступить раньше стопа 1.5%! Безопаснее 20x.</i>"
                    if val >= 40
                    else ""
                )
                self.send_text(chat_id, f"✅ Плечо BingX установлено: <b>{val}x</b>{warn}", reply_markup=kb)
            except Exception:
                self.send_text(chat_id, "Пример: <code>/leverage 20</code>", reply_markup=kb)
            return

        if low == "/risk" or "Риск $" in text:
            self._pending_alert_asset.pop(chat_id, None)
            self._pending_coin.discard(chat_id)
            self._pending_crypto_risk.add(chat_id)
            t, rkb = self._build_crypto_risk_markup()
            self.send_text(chat_id, t, reply_markup=rkb)
            return

        if low == "/alerts" or "Алерты" in text:
            self._pending_alert_asset.pop(chat_id, None)
            self._pending_crypto_risk.discard(chat_id)
            self._pending_coin.discard(chat_id)
            t, akb = self._build_alerts_markup(chat_id)
            self.send_text(chat_id, t, reply_markup=akb)
            return

        if low == "/settings" or "Настройки" in text:
            self._pending_crypto_risk.discard(chat_id)
            self._pending_coin.discard(chat_id)
            t, skb = self._build_settings_markup()
            self.send_text(chat_id, t, reply_markup=skb)
            return

        if low == "/stats" or "Статистика" in text:
            tz_off = int(load_settings().get("timezone_offset_hours", 3))
            stats_html = format_statistics_html(tz_offset_hours=tz_off)
            skb = {"inline_keyboard": [[{"text": "🗑 Сбросить статистику", "callback_data": "stats:reset"}]]}
            self.send_text(chat_id, stats_html, reply_markup=skb)
            return

        if low == "/trades" or "сделки" in low:
            trades = get_active_trades()
            if not trades:
                self.send_text(chat_id, "📌 Активных сделок сейчас нет. Бот сканирует рынки каждую минуту.", reply_markup=kb)
                return
            quotes = self._refresh_active_trades_quotes(trades)
            btns = [[{"text": f"✖ Снять {tr.asset}", "callback_data": f"close:{tr.asset}"}] for tr in trades]
            self.send_text(chat_id, format_active_trades_html(trades, self.latest_analysis, quotes=quotes), reply_markup={"inline_keyboard": btns})
            return

        if low == "/signal" or "Сигнал" in text:
            assets = ["BTCUSDT", "ETHUSDT"]
            last = self._chat_asset.get(chat_id)
            if last and last not in assets:
                assets.append(last)
            self.send_text(chat_id, "🔍 Проверяю подтверждённые паттерны Нили...", reply_markup=kb)
            found = False
            any_analysis = False
            for asset in assets:
                try:
                    a = self.run_single_asset_analysis(asset)
                    any_analysis = True
                    if a.signal:
                        if not self._signal_gate(a.signal, a):
                            continue
                        found = True
                        cp_wave = None
                        try:
                            cp_wave = self._journal_new_signal(a.signal, a)
                        except Exception as e:
                            self.log(f"[VahaTrade] Журнал сигнала {asset}: {e}")
                        sig_tf = a.signal.entry_timeframe.split()[0] if a.signal.entry_timeframe else "H1"
                        if cp_wave is None:
                            cp_wave = render_wave_chart(a, focus_tf=sig_tf, override_signal=a.signal)
                        self.send_photo(
                            chat_id,
                            cp_wave,
                            caption_html=f"🌊 <b>Разметка Нили ({sig_tf}) — {html.escape(a.signal.display_name)}</b>",
                            reply_markup=kb,
                        )
                        entry_kb = self._build_bingx_entry_keyboard(a.signal, a)
                        self.send_text(chat_id, format_signal_message_html(a.signal, a), reply_markup=entry_kb)
                except Exception as e:
                    self.log(f"Ошибка ручного поиска {asset}: {e}")
            if not found and any_analysis:
                notes = []
                for asset in assets:
                    a = self.latest_analysis.get(asset)
                    if a is not None:
                        notes.append(f"• <b>{html.escape(a.data.display_name)}:</b> {html.escape(a.watch_hint_ru)}")
                self.send_text(
                    chat_id,
                    "🛡 <b>Прямо сейчас подтверждённого сигнала Нили нет.</b>\n\n" + "\n".join(notes),
                    reply_markup=kb,
                )
            return

        if low == "/help" or "Памятка" in text:
            guide = (
                "📘 <b>ПАМЯТКА: ВОЛНЫ НИЛИ (NEoWave)</b>\n\n"
                "1️⃣ <b>Что считает бот:</b> волновая разметка Биткоина, Эфира и любой другой монеты по тикеру на D1 / H4 / H1 / M15 / M5 — импульс, терминал, плоскость, зигзаг, треугольники, диаметрик, симметрик, сложные коррекции.\n\n"
                "2️⃣ <b>На графике:</b> волны паттерна, пунктир ожидаемого хода к цели и уровень входа после пересечения триггера (линия подтверждения / старт терминала).\n\n"
                "3️⃣ <b>Сигналы:</b> только по подтверждённому паттерну (стадия 1+), ТФ M15 / H1 / H4 / 288m / D1 (M5 — только разметка и график); стоп за экстремумом отмены паттерна + буфер, цели 1R / 2R / 3R (TP1/БУ → TP2 → TP3).\n\n"
                "4️⃣ <b>Кнопки:</b> монета (₿ Биткоин / 🔷 Эфир / 🔎 Другая монета), таймфрейм (D1 / H4 / H1 / M15 / M5), 📌 Активные сделки (текущее состояние открытых сделок) и 📡 Топ-30 — список монет с наибольшим объёмом за 24ч, которые бот постоянно сканирует и по которым присылает сигналы.\n\n"
                "⚠️ <i>Числовые допущения — адаптации VahaWave, а не формальные правила Нили; они перечислены в wave_params.WAVE_RULES.</i>"
            )
            self.send_text(chat_id, guide, reply_markup=kb)
            return

        if low == "/top" or "Топ-30" in text:
            self._pending_crypto_risk.discard(chat_id)
            self._pending_coin.discard(chat_id)
            self._pending_alert_asset.pop(chat_id, None)
            top = self._refresh_top_assets(force=not self._top_assets)
            if not top:
                self.send_text(chat_id, "⚠️ Не удалось получить список топ-30 по объёму за 24ч.", reply_markup=kb)
                return
            lines = [
                "📡 <b>ТОП-30 USDT-ПЕРПОВ BINGX ПО ОБЪЁМУ ЗА 24Ч</b>",
                f"<i>Сканер проверяет их по кругу на D1 / H4 / H1 / M15 / M5; монет в списке: {len(top)}.</i>",
                "",
            ]
            for i, it in enumerate(top, 1):
                a = self.latest_analysis.get(it["asset"])
                if a is not None and a.signal is not None:
                    sig_tf = a.signal.entry_timeframe.split()[0] if a.signal.entry_timeframe else ""
                    extra = f" · 🎯 <b>{sig_tf} {'LONG' if a.signal.direction == 1 else 'SHORT'}</b>"
                elif a is not None:
                    extra = " · проверено"
                else:
                    extra = " · в очереди"
                base = it["asset"][:-4] if it["asset"].endswith("USDT") else it["asset"]
                vol_m = it["volume"] / 1e6
                lines.append(f"{i}. <b>{base}</b> — ${vol_m:,.1f}M{extra}".replace(",", " "))
            self.send_text(chat_id, "\n".join(lines), reply_markup=kb)
            return

        menu_words = ("Биткоин", "Эфир", "Другая монета", "Топ-30", "D1", "H4", "H1", "M15", "M5", "/")

        if chat_id in self._pending_crypto_risk:
            if not any(w in text for w in menu_words):
                try:
                    val = float(text.replace("$", "").replace(" ", "").replace(",", "."))
                    if val < 1.0:
                        raise ValueError
                except Exception:
                    self.send_text(chat_id, "⚠️ Введите сумму стопа в долларах числом ≥ 1 (например: <code>25</code> или <code>50</code>).", reply_markup=kb)
                    return
                self._pending_crypto_risk.discard(chat_id)
                update_setting("crypto_risk_usd", val)
                v_s = f"{val:.0f}" if abs(val - round(val)) < 0.005 else f"{val:.2f}"
                self.send_text(
                    chat_id,
                    f"✅ <b>Риск (стоп) для BTC, ETH и других монет установлен: ${v_s}</b>\n"
                    f"В каждом сигнале и при открытии сделки на BingX бот будет считать точный объём ровно под стоп <b>${v_s}</b>.",
                    reply_markup=kb,
                )
                return
            self._pending_crypto_risk.discard(chat_id)

        if chat_id in self._pending_alert_asset:
            if not any(w in text for w in menu_words):
                try:
                    target_p = float(text.replace(" ", "").replace(",", "."))
                    if target_p <= 0:
                        raise ValueError
                except Exception:
                    self.send_text(chat_id, "⚠️ Введите цену числом (например: <code>46000</code> или <code>1420.5</code>).", reply_markup=kb)
                    return
                asset = self._pending_alert_asset.pop(chat_id)
                cur_a = self.latest_analysis.get(asset)
                if cur_a is None:
                    try:
                        cur_a = self.run_single_asset_analysis(asset)
                    except Exception:
                        cur_a = None
                cur_p = cur_a.data.last_price if cur_a else target_p
                disp = asset_title(asset)
                rec = add_price_alert(chat_id, asset, disp, target_p, cur_p)
                p_str = fmt_asset_price(asset, rec.target_price)
                c_str = fmt_asset_price(asset, cur_p)
                cond = "📈 при росте" if rec.condition == "ABOVE" else "📉 при падении"
                self.send_text(
                    chat_id,
                    f"✅ <b>Алерт установлен!</b>\n• {disp}: <code>{p_str}</code> ({cond})\n• Текущая: <code>{c_str}</code>\n<i>Сработает 1 раз и удалится автоматически.</i>",
                    reply_markup=kb,
                )
                return
            self._pending_alert_asset.pop(chat_id, None)

        tf = match_timeframe(text)
        if tf:
            self._chat_tf[chat_id] = tf
            self._pending_coin.discard(chat_id)
            self._pending_crypto_risk.discard(chat_id)
            self._pending_alert_asset.pop(chat_id, None)
            self.send_text(chat_id, f"✅ Таймфрейм: <b>{tf}</b>", reply_markup=self._chat_kb(chat_id))
            asset = self._chat_asset.get(chat_id)
            if asset:
                self._send_asset_analysis(chat_id, asset, announce=False, use_cache=True)
            return

        if COIN_BUTTON in text or "Другая монета" in text:
            self._pending_coin.add(chat_id)
            self.send_text(
                chat_id,
                "🔎 <b>Другая монета</b>\n\nОтправьте тикер монеты (например: <code>SOL</code>, <code>DOGE</code>, <code>XRP</code>).\nДанные возьму с BingX / Binance.",
                reply_markup=kb,
            )
            return

        if "Биткоин" in text or low == "/btc":
            self._pending_coin.discard(chat_id)
            self._send_asset_analysis(chat_id, "BTCUSDT")
            return

        if "Эфир" in text or low == "/eth":
            self._pending_coin.discard(chat_id)
            self._send_asset_analysis(chat_id, "ETHUSDT")
            return

        if chat_id in self._pending_coin:
            if not any(w in text for w in menu_words):
                self._pending_coin.discard(chat_id)
                self._send_asset_analysis(chat_id, text.upper())
                return
            self._pending_coin.discard(chat_id)

        self.send_text(chat_id, "Выберите монету и таймфрейм кнопками внизу 👇", reply_markup=kb)

    def _handle_callback(self, cb: Dict[str, Any]) -> None:
        token = load_settings().get("telegram_token", "").strip()
        cb_id = cb.get("id")
        data = cb.get("data", "")
        chat_id = int(cb.get("message", {}).get("chat", {}).get("id", 0))
        cfg_auth = load_settings()
        owner_id = cfg_auth.get("owner_chat_id")
        if owner_id is not None and int(owner_id) != chat_id and chat_id not in [int(x) for x in cfg_auth.get("chat_ids", [])]:
            if token and cb_id:
                try:
                    self._http.post(
                        self._api_url(token, "answerCallbackQuery"),
                        data={"callback_query_id": cb_id, "text": "Доступ только для владельца.", "show_alert": True},
                        timeout=8,
                    )
                except Exception:
                    pass
            return
        ack = "Готово!"
        kb = self._chat_kb(chat_id) if chat_id else MAIN_REPLY_KEYBOARD

        if data.startswith("bx_prep:"):
            sid = data.split(":", 1)[1]
            rec, exec_id = get_pending_bingx_signal(sid)
            if rec is None:
                ack = "Сигнал не найден"
                self.send_text(chat_id, "⚠️ Этот сигнал уже устарел или сервер перезапускался. Дождитесь нового сигнала.", reply_markup=kb)
            elif exec_id:
                ack = "Уже открыт"
                self.send_text(chat_id, f"ℹ️ По этому сигналу уже отправлялся ордер на BingX (ID: <code>{html.escape(str(exec_id))}</code>).", reply_markup=kb)
            else:
                plan = prepare_order_plan(rec)
                if not plan.ok:
                    ack = "Вход отклонён"
                    self.send_text(chat_id, f"⚠️ <b>Нельзя открыть сделку:</b>\n\n{plan.error_ru}", reply_markup=kb)
                else:
                    self._pending_order_plans[sid] = (time.time(), plan)
                    ack = "Проверьте параметры"
                    pkb = {
                        "inline_keyboard": [[
                            {"text": "✅ Подтвердить вход", "callback_data": f"bx_exec:{sid}"},
                            {"text": "❌ Отмена", "callback_data": f"bx_cancel:{sid}"},
                        ]]
                    }
                    self.send_text(chat_id, format_order_plan_html(plan), reply_markup=pkb)
        elif data.startswith("bx_cancel:"):
            sid = data.split(":", 1)[1]
            self._pending_order_plans.pop(sid, None)
            ack = "Отменено"
            self.send_text(chat_id, "❌ Вход на BingX отменён.", reply_markup=kb)
        elif data.startswith("bx_exec:"):
            sid = data.split(":", 1)[1]
            rec, exec_id = get_pending_bingx_signal(sid)
            if exec_id:
                ack = "Уже открыт"
                self.send_text(chat_id, f"ℹ️ Ордер по этому сигналу уже открыт (ID: <code>{html.escape(str(exec_id))}</code>).", reply_markup=kb)
            elif rec is None:
                ack = "Сигнал устарел"
                self.send_text(chat_id, "⚠️ Сигнал устарел (возможен перезапуск сервера).", reply_markup=kb)
            else:
                cached = self._pending_order_plans.pop(sid, None)
                if cached and (time.time() - cached[0]) <= 90:
                    plan = cached[1]
                else:
                    plan = prepare_order_plan(rec)
                if not plan.ok:
                    ack = "Вход отклонён"
                    self.send_text(chat_id, f"⚠️ <b>Вход отменён:</b>\n\n{plan.error_ru}", reply_markup=kb)
                else:
                    res = execute_order_plan(plan)
                    if res.ok:
                        mark_bingx_signal_executed(sid, res.entry_order_id or "DONE")
                        if res.managed_trade is not None:
                            save_bingx_managed_trade(res.managed_trade)
                        ack = "Сделка открыта!"
                    else:
                        ack = "Ошибка ордера"
                    self.send_text(chat_id, res.message_html, reply_markup=kb)
        elif data == "bx_autobe:toggle":
            new_val = not is_auto_be_enabled()
            update_setting("bingx_auto_be", new_val)
            ack = "Авто-БУ ВКЛ" if new_val else "Авто-БУ ВЫКЛ"
            if chat_id:
                t, skb = self._build_settings_markup()
                self.send_text(chat_id, f"✅ <b>{ack}</b>\n\n{t}", reply_markup=skb)
        elif data.startswith("bx_lev:"):
            val = max(1, min(100, int(data.split(":")[1])))
            update_setting("bingx_leverage", val)
            ack = f"Плечо: {val}x"
            if chat_id:
                self.send_text(chat_id, f"✅ Плечо BingX установлено: <b>{val}x</b> (маржа ISOLATED).", reply_markup=kb)
        elif data.startswith("crisk:"):
            v = max(1.0, float(data.split(":")[1]))
            update_setting("crypto_risk_usd", v)
            if chat_id:
                self._pending_crypto_risk.discard(chat_id)
            v_s = f"{v:.0f}" if abs(v - round(v)) < 0.005 else f"{v:.2f}"
            ack = f"Стоп: ${v_s}"
            if chat_id:
                self.send_text(
                    chat_id,
                    f"✅ <b>Риск (стоп) для BTC, ETH и других монет обновлён: ${v_s}</b>\n"
                    f"Теперь в каждом сигнале и при входе на BingX бот посчитает точный объём ровно под стоп <b>${v_s}</b>.",
                    reply_markup=kb,
                )
        elif data.startswith("hours:"):
            m = data.split(":")[1]
            cfg = load_settings()
            if m == "24_7":
                cfg["quiet_mode_enabled"] = False
                ack = "Режим 24/7"
            elif m == "10_22":
                cfg["quiet_mode_enabled"] = True
                cfg["active_hour_start"], cfg["active_hour_end"] = 10, 22
                ack = "10:00–22:00"
            else:
                cfg["quiet_mode_enabled"] = True
                cfg["active_hour_start"], cfg["active_hour_end"] = 8, 23
                ack = "08:00–23:00"
            save_settings(cfg)
        elif data.startswith("close:"):
            asset = data.split(":")[1]
            close_active_trade_manually(asset)
            ack = f"{asset} снят"
            if chat_id:
                self.send_text(chat_id, f"✅ Сделка по <b>{asset}</b> снята с отслеживания.", reply_markup=kb)
        elif data.startswith("alert_new:"):
            asset = data.split(":")[1]
            if chat_id:
                self._pending_crypto_risk.discard(chat_id)
                self._pending_coin.discard(chat_id)
                self._pending_alert_asset[chat_id] = asset
                cur_a = self.latest_analysis.get(asset)
                cur_p = cur_a.data.last_price if cur_a else None
                disp = asset_title(asset)
                ex = "46000 или 44200" if asset == "BTCUSDT" else ("1500 или 1420.5" if asset == "ETHUSDT" else "цена числом")
                c_line = (
                    f"\n• Текущая цена: <code>{fmt_asset_price(asset, cur_p)}</code>" if cur_p else ""
                )
                ack = f"Введите цену для {asset}"
                self.send_text(chat_id, f"🔔 <b>Новый алерт — {disp}</b>{c_line}\n\nОтправьте цену числом (например: <code>{ex}</code>):", reply_markup=kb)
        elif data.startswith("alert_del:"):
            delete_price_alert(int(data.split(":")[1]))
            ack = "Удалён"
            if chat_id:
                t, akb = self._build_alerts_markup(chat_id)
                self.send_text(chat_id, f"🗑 <b>Алерт удалён.</b>\n\n{t}", reply_markup=akb)
        elif data == "stats:reset":
            clear_signal_history()
            ack = "Статистика очищена"
            if chat_id:
                self.send_text(chat_id, "🗑 <b>Статистика бота сброшена.</b> Отсчёт начат заново.", reply_markup=kb)

        if token and cb_id:
            try:
                self._http.post(self._api_url(token, "answerCallbackQuery"), data={"callback_query_id": cb_id, "text": ack}, timeout=8)
            except Exception:
                pass

        if chat_id and not data.startswith(("close:", "alert_new:", "alert_del:", "stats:", "crisk:", "bx_")):
            t, skb = self._build_settings_markup()
            self.send_text(chat_id, f"✅ <b>{html.escape(ack)}</b>\n\n{t}", reply_markup=skb)

    def _poll_loop(self) -> None:
        while not self._stop_event.is_set():
            token = load_settings().get("telegram_token", "").strip()
            if not token:
                time.sleep(2)
                continue
            try:
                r = self._http.get(self._api_url(token, "getUpdates"), params={"offset": self._update_offset, "timeout": 20}, timeout=26)
                payload = r.json()
                if not payload.get("ok"):
                    if payload.get("error_code") == 409:
                        self.log("ВНИМАНИЕ (409): запущена вторая копия бота!")
                        time.sleep(8)
                    else:
                        time.sleep(3)
                    continue
                for upd in payload.get("result", []):
                    self._update_offset = max(self._update_offset, int(upd["update_id"]) + 1)
                    if "message" in upd:
                        threading.Thread(target=self._handle_message, args=(upd["message"],), daemon=True).start()
                    elif "callback_query" in upd:
                        threading.Thread(target=self._handle_callback, args=(upd["callback_query"],), daemon=True).start()
            except Exception:
                time.sleep(3)
