# -*- coding: utf-8 -*-
"""
Telegram-бот и 24/7 фоновый сканер по системе ICT (Золото XAUUSD + Биткоин BTC-USDT,
с котировками Серебра XAGUSD и Эфира ETH-USDT для SMT Divergence).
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
from chart_renderer import render_ict_chart, render_wave_chart
from config import load_settings, register_chat_id, save_settings, update_setting
from data_feed import fetch_btc_with_eth_smt, fetch_eth_with_btc_smt, fetch_gold_with_silver_smt
from ict_engine import FullICTAnalysis, ICTTradeSignal, analyze_ict_full, is_gold_forex_weekend
from wave_params import format_wave_params_html, wave_params_for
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
    mark_bingx_signal_executed,
    register_new_signal,
    save_bingx_managed_trade,
    save_pending_bingx_signal,
)


BOT_MENU_COMMANDS: List[Dict[str, str]] = [
    {"command": "bingx", "description": "Статус BingX, баланс и открытые позиции"},
    {"command": "risk_usd", "description": "Риск (стоп) в $ для BTC, ETH и Золота"},
    {"command": "leverage", "description": "Выбрать плечо BingX (10x–30x)"},
    {"command": "gold", "description": "Разбор Золота (XAUUSD + BingX GOLD)"},
    {"command": "btc", "description": "Разбор Биткоина (BTC-USDT)"},
    {"command": "eth", "description": "Разбор Эфира (ETH-USDT)"},
    {"command": "stats", "description": "Статистика закрытых сделок"},
    {"command": "trades", "description": "Активные сделки в отслеживании"},
    {"command": "alert", "description": "Ценовые алерты (создать / список)"},
    {"command": "settings", "description": "Настройки бота и Авто-БУ BingX"},
    {"command": "start", "description": "Обновить главное меню"},
]


MAIN_REPLY_KEYBOARD = {
    "keyboard": [
        [{"text": "🥇 Золото (XAUUSD)"}, {"text": "₿ Биткоин (BTC)"}, {"text": "🔷 Эфир (ETH)"}],
        [{"text": "💵 Риск $ (стоп)"}, {"text": "🔔 Алерты"}],
        [{"text": "📊 Статистика"}, {"text": "📌 Активные сделки"}],
        [{"text": "⚙️ Настройки"}, {"text": "❓ Памятка Гибрид"}],
    ],
    "resize_keyboard": True,
    "is_persistent": True,
}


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
        self._http = requests.Session()
        self._update_offset = 0
        self.bot_username: str = ""
        self.latest_analysis: Dict[str, FullICTAnalysis] = {}
        self._last_signal_m15_ts: Dict[str, int] = {}
        self._pending_alert_asset: Dict[int, str] = {}
        self._pending_crypto_risk: set[int] = set()
        self._pending_order_plans: Dict[str, Tuple[float, OrderPlan]] = {}
        self._scan_lock = threading.Lock()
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

    def broadcast_text(self, text_html: str) -> None:
        for cid in load_settings().get("chat_ids", []):
            self.send_text(int(cid), text_html, reply_markup=MAIN_REPLY_KEYBOARD)

    def broadcast_photo_and_text(
        self,
        photo_path: Path,
        text_html: str,
        reply_markup: Optional[Dict[str, Any]] = None,
    ) -> None:
        rm = reply_markup if reply_markup is not None else MAIN_REPLY_KEYBOARD
        for cid in load_settings().get("chat_ids", []):
            self.send_photo(int(cid), photo_path, caption_html=text_html, reply_markup=rm)

    def send_wave_params(self, chat_id: int, analysis: FullICTAnalysis, focus_tf: str = "M15") -> None:
        text = format_wave_params_html(wave_params_for(analysis, focus_tf))
        if text:
            self.send_text(chat_id, text, reply_markup=MAIN_REPLY_KEYBOARD)

    def broadcast_wave_params(self, analysis: FullICTAnalysis, focus_tf: str = "M15") -> None:
        text = format_wave_params_html(wave_params_for(analysis, focus_tf))
        if not text:
            return
        for cid in load_settings().get("chat_ids", []):
            self.send_text(int(cid), text, reply_markup=MAIN_REPLY_KEYBOARD)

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
        self._poll_thread.start()
        self._scan_thread.start()
        self.log(f"Гибрид-бот @{self.bot_username} запущен! Сканируем Золото (+SMT Серебро), BTC (+SMT ETH) и ETH (+SMT BTC).")

    def stop(self) -> None:
        self._stop_event.set()
        self.log("Остановка гибрид-бота...")

    def run_single_asset_analysis(self, asset: str) -> FullICTAnalysis:
        btc_td_dir: Optional[int] = None
        if asset == "ETHUSDT":
            btc_an = self.latest_analysis.get("BTCUSDT")
            if btc_an is None or (time.time() - btc_an.data.fetched_at) > 180:
                try:
                    btc_an = self.run_single_asset_analysis("BTCUSDT")
                except Exception:
                    btc_an = None
            if btc_an is not None:
                btc_td_dir = btc_an.neely_top_down_dir

        if asset == "XAUUSD":
            data = fetch_gold_with_silver_smt()
        elif asset == "ETHUSDT":
            data = fetch_eth_with_btc_smt()
        else:
            data = fetch_btc_with_eth_smt()
        analysis = analyze_ict_full(data, btc_top_down_dir=btc_td_dir)
        self.latest_analysis[asset] = analysis
        return analysis

    def scan_once(self) -> None:
        with self._scan_lock:
            cfg = load_settings()
            has_subs = bool(cfg.get("chat_ids"))
            allow_new = is_within_active_hours(cfg)

            for asset in ("XAUUSD", "BTCUSDT", "ETHUSDT"):
                if self._stop_event.is_set():
                    break
                if asset == "XAUUSD" and is_gold_forex_weekend():
                    continue
                try:
                    analysis = self.run_single_asset_analysis(asset)
                except Exception as e:
                    self.log(f"Ошибка загрузки {asset}: {e}")
                    continue

                # 1. Ведение открытых сделок 24/7
                for ev in evaluate_trade_management(analysis):
                    self.log(f"[Trade {asset}] {ev.event_type}")
                    if has_subs:
                        self.broadcast_text(ev.message_html)

                # 2. Одноразовые ценовые алерты 24/7
                for t_cid, al_html in evaluate_price_alerts(analysis):
                    self.log(f"[Alert {asset}] Сработал для {t_cid}")
                    self.send_text(t_cid, al_html, reply_markup=MAIN_REPLY_KEYBOARD)

                # 3. Новые сигналы — строго ОДИН раз на СВЕЖЕЙ закрытой свече M15 (не старше 3.5 мин после закрытия,
                #    чтобы при перезапуске сервера посреди 15-минутки не прилетел запоздалый сигнал)!
                sig = analysis.signal
                bar_ts = getattr(analysis, "closed_m15_ts", 0)
                already_processed_bar = bool(bar_ts) and self._last_signal_m15_ts.get(asset) == bar_ts
                bar_age_sec = (time.time() - (bar_ts + 900)) if bar_ts else 0.0
                if bar_ts and bar_age_sec > 210.0 and not already_processed_bar:
                    # Сервер только что перезапустился посреди свечи — фиксируем старый бар без отправки и ждём закрытия текущего
                    self._last_signal_m15_ts[asset] = bar_ts
                    already_processed_bar = True
                if sig is not None and not already_processed_bar and can_open_new_signal(sig):
                    if bar_ts:
                        self._last_signal_m15_ts[asset] = bar_ts
                    if allow_new:
                        register_new_signal(sig)
                        cp_wave = render_wave_chart(analysis, focus_tf="M15", override_signal=sig)
                        cp_ict = render_ict_chart(analysis, focus_tf="M15", override_signal=sig)
                        enqueue_signal("ICT", sig, analysis, cp_ict)
                        msg_html = format_signal_message_html(sig, analysis)
                        self.log(f"СИГНАЛ {sig.asset} {sig.direction_str} ({sig.tp_mode}TP) @ {sig.entry_price} | SL {sig.stop_loss} | TP3 {sig.tp3}")
                        if has_subs:
                            wave_cap = f"🌊 <b>Волновой график (M15) — {html.escape(sig.display_name)}</b>"
                            self.broadcast_photo_and_text(cp_wave, wave_cap, reply_markup=MAIN_REPLY_KEYBOARD)
                            self.broadcast_wave_params(analysis, "M15")
                            entry_kb = self._build_bingx_entry_keyboard(sig, analysis)
                            self.broadcast_photo_and_text(cp_ict, msg_html, reply_markup=entry_kb)
                    else:
                        self.log(f"Ночной тихий режим: пропущен новый вход по {sig.asset}.")

            # 4. 24/7 Авто-БУ и очистка ордеров для сделок, открытых кнопкой на BingX
            try:
                for bx_msg in manage_open_bingx_trades():
                    self.log("[BingX Auto-BE] Обновление сделки")
                    if has_subs:
                        self.broadcast_text(bx_msg)
            except Exception as e:
                self.log(f"Ошибка BingX Auto-BE: {e}")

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
        is_waves_only = cfg.get("signal_sensitivity") in ("waves_only", "strict")
        sens = (
            "🌊 Только волны (снайпер: вход в 3-ю волну 1–2+AO, A-B-C и 5-волн без откатов канала H1)"
            if is_waves_only
            else "⚖️ Стандарт Гибрид (Волны M15 1–2+AO / A-B-C / 5W + Поток канала H1 + фильтр пилы + щиты SMT/FVG)"
        )
        c_risk = float(cfg.get("crypto_risk_usd", 30.0))
        c_risk_s = f"{c_risk:.0f}" if abs(c_risk - round(c_risk)) < 0.005 else f"{c_risk:.2f}"
        auto_be_on = is_auto_be_enabled()
        auto_be_txt = "ВКЛ ✅ (TP1→БУ, TP2→TP1, очистка)" if auto_be_on else "ВЫКЛ (вручную)"
        txt = (
            f"⚙️ <b>НАСТРОЙКИ ГИБРИД-БОТА</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"💵 <b>Стоп/риск (BTC / ETH / Золото):</b> <code>${c_risk_s}</code> <i>(единый фиксированный стоп на BingX)</i>\n"
            f"🛡 <b>Авто-БУ BingX:</b> {auto_be_txt}\n"
            f"🕒 <b>Режим сигналов:</b> {q_txt}\n"
            f"🎚 <b>Фильтр:</b> {sens}\n"
            f"🔧 <b>Поправка XAUUSD:</b> <code>{float(cfg.get('gold_broker_offset_usd', 0.0)):+.2f}$</code>\n\n"
            f"<i>Команды:</i> <code>/risk_usd 50</code> | <code>/bingx</code> | <code>/leverage 20</code> | <code>/offset +1.0</code>"
        )
        kb = {
            "inline_keyboard": [
                [
                    {"text": "Риск 0.5%", "callback_data": "risk:0.5"},
                    {"text": "Риск 1.0%", "callback_data": "risk:1.0"},
                    {"text": "Риск 1.5%", "callback_data": "risk:1.5"},
                    {"text": "Риск 2.0%", "callback_data": "risk:2.0"},
                ],
                [
                    {"text": "Деп $500", "callback_data": "dep:500"},
                    {"text": "Деп $1000", "callback_data": "dep:1000"},
                    {"text": "Деп $3000", "callback_data": "dep:3000"},
                    {"text": "Деп $10000", "callback_data": "dep:10000"},
                ],
                [
                    {"text": "☀️ 08:00–23:00", "callback_data": "hours:8_23"},
                    {"text": "🌍 10:00–22:00", "callback_data": "hours:10_22"},
                    {"text": "🌙 24/7 Всегда", "callback_data": "hours:24_7"},
                ],
                [
                    {
                        "text": f"⚖️ Стандарт Гибрид{' ✅' if not is_waves_only else ''}",
                        "callback_data": "sens:normal",
                    },
                    {
                        "text": f"🌊 Только волны{' ✅' if is_waves_only else ''}",
                        "callback_data": "sens:waves_only",
                    },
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
            f"💵 <b>РИСК (СТОП) В ДОЛЛАРАХ — BTC, ETH и ЗОЛОТО</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"• Текущая сумма стопа: <b><code>${c_risk_s}</code></b>\n"
            f"• Действует на <b>Биткоин (BTC)</b>, <b>Эфир (ETH)</b> и <b>Золото (GOLD на BingX)</b> — всегда на полную сумму, без снижения.\n"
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
            {"text": "🥇 Золото (XAUUSD)", "callback_data": "alert_new:XAUUSD"},
            {"text": "₿ Биткоин (BTC)", "callback_data": "alert_new:BTCUSDT"},
            {"text": "🔷 Эфир (ETH)", "callback_data": "alert_new:ETHUSDT"},
        ]]
        if alerts:
            lines.append("<b>Активные алерты:</b>")
            for al in alerts:
                p_str = f"{al.target_price:.2f}" if al.asset in ("XAUUSD", "ETHUSDT") else f"{al.target_price:.1f}"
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

        if text.startswith("/start"):
            welcome = (
                "👋 <b>Добро пожаловать в Гибридный торговый бот (SMT + FVG)!</b>\n\n"
                "Бот объединяет волновой анализ потока и рыночные фильтры для <b>Золота (XAUUSD)</b>, <b>Биткоина (BTC-USDT)</b> и <b>Эфира (ETH-USDT)</b>:\n"
                "• 🌊 <b>Волновое ядро:</b> вход в 3-ю волну (связка 1-2 + импульс AO), завершение A-B-C / 5-волновых импульсов M15, поток канала H1, фильтр пилы и структурный стоп-лосс\n"
                "• ⚡ <b>Щит SMT Divergence</b> (Золото/Серебро, BTC/ETH) — отсекает ложные пробои\n"
                "• 🟪 <b>Фильтр Имбалансов (FVG) и Ликвидности</b> — запрещает вход во встречную FVG-стену и привязывает тейки (2 TP / 3 TP)\n"
                "• 🧭 <b>Строгий гейт вектора:</b> против Top-Down Вектора сигналы не открываются (и по Эфиру входы против вектора Биткоина запрещены)\n"
                "• 🛡 Ведение сделок 24/7 (TP1/БУ → TP2 → TP3 / Стоп), вход по кнопке на BingX с Авто-БУ, <b>📊 Статистика</b>, <b>💵 Риск $ (стоп)</b> и одноразовые <b>🔔 Алерты</b>.\n\n"
                "👇 <b>Выберите действие кнопками внизу:</b>"
            )
            self.send_text(chat_id, welcome, reply_markup=MAIN_REPLY_KEYBOARD)
            return

        if text.startswith("/gold "):
            try:
                val = max(50.0, float(text.split()[1].replace(",", ".")))
                update_setting("gold_deposit_usd", val)
                self.send_text(chat_id, f"✅ Депозит Золота обновлён: <b>${val:.0f}</b>", MAIN_REPLY_KEYBOARD)
            except Exception:
                self.send_text(chat_id, "Пример: <code>/gold 2000</code>", MAIN_REPLY_KEYBOARD)
            return

        if text.startswith("/btc "):
            try:
                val = max(50.0, float(text.split()[1].replace(",", ".")))
                update_setting("btc_deposit_usd", val)
                self.send_text(chat_id, f"✅ Депозит Биткоина обновлён: <b>${val:.0f}</b>", MAIN_REPLY_KEYBOARD)
            except Exception:
                self.send_text(chat_id, "Пример: <code>/btc 2000</code>", MAIN_REPLY_KEYBOARD)
            return

        if text.startswith("/eth "):
            try:
                val = max(50.0, float(text.split()[1].replace(",", ".")))
                update_setting("eth_deposit_usd", val)
                self.send_text(chat_id, f"✅ Депозит Эфира обновлён: <b>${val:.0f}</b>", MAIN_REPLY_KEYBOARD)
            except Exception:
                self.send_text(chat_id, "Пример: <code>/eth 2000</code>", MAIN_REPLY_KEYBOARD)
            return

        if text.startswith("/offset "):
            try:
                val = float(text.split()[1].replace(",", "."))
                update_setting("gold_broker_offset_usd", val)
                self.send_text(chat_id, f"✅ Поправка XAUUSD: <b>{val:+.2f}$</b>", MAIN_REPLY_KEYBOARD)
            except Exception:
                self.send_text(chat_id, "Пример: <code>/offset +0.80</code>", MAIN_REPLY_KEYBOARD)
            return

        if text.startswith("/risk_usd "):
            try:
                val = max(1.0, float(text.split()[1].replace("$", "").replace(",", ".")))
                update_setting("crypto_risk_usd", val)
                self._pending_crypto_risk.discard(chat_id)
                v_s = f"{val:.0f}" if abs(val - round(val)) < 0.005 else f"{val:.2f}"
                self.send_text(chat_id, f"✅ Сумма стопа для BTC, ETH и Золота установлена: <b>${v_s}</b>", MAIN_REPLY_KEYBOARD)
            except Exception:
                self.send_text(chat_id, "Пример: <code>/risk_usd 50</code>", MAIN_REPLY_KEYBOARD)
            return

        if text.lower().startswith("/bingx"):
            self.send_text(chat_id, format_bingx_status_html(), MAIN_REPLY_KEYBOARD)
            return

        if text.lower().startswith("/leverage"):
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
                self.send_text(chat_id, f"✅ Плечо BingX установлено: <b>{val}x</b>{warn}", MAIN_REPLY_KEYBOARD)
            except Exception:
                self.send_text(chat_id, "Пример: <code>/leverage 20</code>", MAIN_REPLY_KEYBOARD)
            return

        if "Риск $" in text or text.lower() == "/risk_usd":
            self._pending_alert_asset.pop(chat_id, None)
            self._pending_crypto_risk.add(chat_id)
            t, kb = self._build_crypto_risk_markup()
            self.send_text(chat_id, t, reply_markup=kb)
            return

        if "Алерты" in text or text.lower() == "/alert":
            self._pending_alert_asset.pop(chat_id, None)
            self._pending_crypto_risk.discard(chat_id)
            t, kb = self._build_alerts_markup(chat_id)
            self.send_text(chat_id, t, reply_markup=kb)
            return

        if chat_id in self._pending_crypto_risk:
            menu_words = ("Золото", "Биткоин", "Эфир", "Статистика", "Алерты", "Искать сигнал", "Активные сделки", "Настройки", "Памятка", "Риск", "/")
            if not any(w in text for w in menu_words):
                try:
                    val = float(text.replace("$", "").replace(" ", "").replace(",", "."))
                    if val < 1.0:
                        raise ValueError
                except Exception:
                    self.send_text(chat_id, "⚠️ Введите сумму стопа в долларах числом ≥ 1 (например: <code>25</code> или <code>50</code>).", MAIN_REPLY_KEYBOARD)
                    return
                self._pending_crypto_risk.discard(chat_id)
                update_setting("crypto_risk_usd", val)
                v_s = f"{val:.0f}" if abs(val - round(val)) < 0.005 else f"{val:.2f}"
                self.send_text(
                    chat_id,
                    f"✅ <b>Риск (стоп) для BTC, ETH и Золота установлен: ${v_s}</b>\n"
                    f"В каждом сигнале и при открытии сделки на BingX бот будет считать точный объём ровно под стоп <b>${v_s}</b>.",
                    MAIN_REPLY_KEYBOARD,
                )
                return
            self._pending_crypto_risk.discard(chat_id)

        if chat_id in self._pending_alert_asset:
            menu_words = ("Золото", "Биткоин", "Эфир", "Риск", "Алерты", "Статистика", "Искать сигнал", "Активные сделки", "Настройки", "Памятка", "/")
            if not any(w in text for w in menu_words):
                try:
                    target_p = float(text.replace(" ", "").replace(",", "."))
                    if target_p <= 0:
                        raise ValueError
                except Exception:
                    self.send_text(chat_id, "⚠️ Введите цену числом (например: <code>46000</code> или <code>3700.5</code>).", MAIN_REPLY_KEYBOARD)
                    return
                asset = self._pending_alert_asset.pop(chat_id)
                cur_a = self.latest_analysis.get(asset)
                if cur_a is None:
                    try:
                        cur_a = self.run_single_asset_analysis(asset)
                    except Exception:
                        cur_a = None
                cur_p = cur_a.data.last_price if cur_a else target_p
                disp = "🥇 Золото (XAUUSD)" if asset == "XAUUSD" else ("🔷 Эфир (ETH-USDT)" if asset == "ETHUSDT" else "₿ Биткоин (BTC-USDT)")
                rec = add_price_alert(chat_id, asset, disp, target_p, cur_p)
                p_str = f"{rec.target_price:.2f}" if asset in ("XAUUSD", "ETHUSDT") else f"{rec.target_price:.1f}"
                c_str = f"{cur_p:.2f}" if asset in ("XAUUSD", "ETHUSDT") else f"{cur_p:.1f}"
                cond = "📈 при росте" if rec.condition == "ABOVE" else "📉 при падении"
                self.send_text(
                    chat_id,
                    f"✅ <b>Алерт установлен!</b>\n• {disp}: <code>{p_str}</code> ({cond})\n• Текущая: <code>{c_str}</code>\n<i>Сработает 1 раз и удалится автоматически.</i>",
                    MAIN_REPLY_KEYBOARD,
                )
                return
            self._pending_alert_asset.pop(chat_id, None)

        if "Золото" in text or text.lower() == "/gold":
            self.send_text(chat_id, "⏳ Анализирую Золото (XAUUSD) + SMT с Серебром (XAGUSD)...")
            try:
                a = self.run_single_asset_analysis("XAUUSD")
                tf = "M15" if a.signal else "H1"
                cp_wave = render_wave_chart(a, focus_tf=tf)
                cp_ict = render_ict_chart(a, focus_tf=tf)
                self.send_photo(chat_id, cp_wave, caption_html=f"🌊 <b>Волновой график ({tf}) — {html.escape(a.data.display_name)}</b>", reply_markup=MAIN_REPLY_KEYBOARD)
                self.send_photo(chat_id, cp_ict, caption_html=format_full_digest_html(a), reply_markup=MAIN_REPLY_KEYBOARD)
                self.send_wave_params(chat_id, a, tf)
                if a.signal:
                    entry_kb = self._build_bingx_entry_keyboard(a.signal, a)
                    self.send_text(chat_id, format_signal_message_html(a.signal, a), reply_markup=entry_kb)
            except Exception as e:
                self.send_text(chat_id, f"⚠️ Ошибка: {html.escape(str(e))}", MAIN_REPLY_KEYBOARD)
            return

        if "Биткоин" in text or text.lower() == "/btc":
            self.send_text(chat_id, "⏳ Анализирую Биткоин (BTC) + SMT с Эфиром (ETH)...")
            try:
                a = self.run_single_asset_analysis("BTCUSDT")
                tf = "M15" if a.signal else "H1"
                cp_wave = render_wave_chart(a, focus_tf=tf)
                cp_ict = render_ict_chart(a, focus_tf=tf)
                self.send_photo(chat_id, cp_wave, caption_html=f"🌊 <b>Волновой график ({tf}) — {html.escape(a.data.display_name)}</b>", reply_markup=MAIN_REPLY_KEYBOARD)
                self.send_photo(chat_id, cp_ict, caption_html=format_full_digest_html(a), reply_markup=MAIN_REPLY_KEYBOARD)
                self.send_wave_params(chat_id, a, tf)
                if a.signal:
                    entry_kb = self._build_bingx_entry_keyboard(a.signal, a)
                    self.send_text(chat_id, format_signal_message_html(a.signal, a), reply_markup=entry_kb)
            except Exception as e:
                self.send_text(chat_id, f"⚠️ Ошибка: {html.escape(str(e))}", MAIN_REPLY_KEYBOARD)
            return

        if "Эфир" in text or text.lower() == "/eth":
            self.send_text(chat_id, "⏳ Анализирую Эфир (ETH) + SMT с Биткоином (BTC)...")
            try:
                a = self.run_single_asset_analysis("ETHUSDT")
                tf = "M15" if a.signal else "H1"
                cp_wave = render_wave_chart(a, focus_tf=tf)
                cp_ict = render_ict_chart(a, focus_tf=tf)
                self.send_photo(chat_id, cp_wave, caption_html=f"🌊 <b>Волновой график ({tf}) — {html.escape(a.data.display_name)}</b>", reply_markup=MAIN_REPLY_KEYBOARD)
                self.send_photo(chat_id, cp_ict, caption_html=format_full_digest_html(a), reply_markup=MAIN_REPLY_KEYBOARD)
                self.send_wave_params(chat_id, a, tf)
                if a.signal:
                    entry_kb = self._build_bingx_entry_keyboard(a.signal, a)
                    self.send_text(chat_id, format_signal_message_html(a.signal, a), reply_markup=entry_kb)
            except Exception as e:
                self.send_text(chat_id, f"⚠️ Ошибка: {html.escape(str(e))}", MAIN_REPLY_KEYBOARD)
            return

        if "Статистика" in text or text.lower() == "/stats":
            tz_off = int(load_settings().get("timezone_offset_hours", 3))
            stats_html = format_statistics_html(tz_offset_hours=tz_off)
            kb = {"inline_keyboard": [[{"text": "🗑 Сбросить статистику", "callback_data": "stats:reset"}]]}
            self.send_text(chat_id, stats_html, reply_markup=kb)
            return

        if "Искать сигнал" in text:
            self.send_text(chat_id, "🔍 Проверяю Золото, Биткоин и Эфир на наличие готовой точки входа...")
            found = False
            for asset in ("XAUUSD", "BTCUSDT", "ETHUSDT"):
                try:
                    a = self.run_single_asset_analysis(asset)
                    if a.signal:
                        found = True
                        journal_new = can_open_new_signal(a.signal)
                        if journal_new:
                            register_new_signal(a.signal)
                        cp_wave = render_wave_chart(a, focus_tf="M15", override_signal=a.signal)
                        cp_ict = render_ict_chart(a, focus_tf="M15", override_signal=a.signal)
                        if journal_new:
                            enqueue_signal("ICT", a.signal, a, cp_ict)
                        self.send_photo(chat_id, cp_wave, caption_html=f"🌊 <b>Волновой график (M15) — {html.escape(a.signal.display_name)}</b>", reply_markup=MAIN_REPLY_KEYBOARD)
                        self.send_wave_params(chat_id, a, "M15")
                        entry_kb = self._build_bingx_entry_keyboard(a.signal, a)
                        self.send_photo(chat_id, cp_ict, caption_html=format_signal_message_html(a.signal, a), reply_markup=entry_kb)
                except Exception as e:
                    self.log(f"Ошибка ручного поиска {asset}: {e}")
            if not found:
                g = self.latest_analysis.get("XAUUSD")
                b = self.latest_analysis.get("BTCUSDT")
                e = self.latest_analysis.get("ETHUSDT")
                self.send_text(
                    chat_id,
                    "🛡 <b>Прямо сейчас готового сетапа нет.</b>\n\n"
                    f"🥇 <b>Золото:</b> {html.escape(g.watch_hint_ru if g else '—')}\n\n"
                    f"₿ <b>Биткоин:</b> {html.escape(b.watch_hint_ru if b else '—')}\n\n"
                    f"🔷 <b>Эфир:</b> {html.escape(e.watch_hint_ru if e else '—')}",
                    MAIN_REPLY_KEYBOARD,
                )
            return

        if "Активные сделки" in text or text.lower() == "/trades":
            trades = get_active_trades()
            if not trades:
                self.send_text(chat_id, "📌 Активных сделок сейчас нет. Бот сканирует рынки каждую минуту.", MAIN_REPLY_KEYBOARD)
                return
            lines = ["📌 <b>АКТИВНЫЕ СДЕЛКИ (ГИБРИД):</b>\n"]
            btns = []
            for tr in trades:
                cur_a = self.latest_analysis.get(tr.asset)
                cur_p = cur_a.data.last_price if cur_a else tr.entry_price
                cur_r = ((cur_p - tr.entry_price) * tr.direction) / max(abs(tr.entry_price - tr.initial_stop), 1e-8)
                fp = (lambda v: f"{v:.2f}" if tr.asset in ("XAUUSD", "ETHUSDT") else f"{v:.1f}")
                lines.append(
                    f"• <b>{html.escape(tr.display_name)}</b> — <b>{'LONG' if tr.direction == 1 else 'SHORT'}</b>\n"
                    f"  Вход: <code>{fp(tr.entry_price)}</code> | Сейчас: <code>{fp(cur_p)}</code> (<b>{cur_r:+.2f}R</b>)\n"
                    f"  Стоп: <code>{fp(tr.current_stop)}</code> | TP: <code>{fp(tr.tp1)}</code> / <code>{fp(tr.tp2)}</code> / <code>{fp(tr.tp3)}</code>\n"
                )
                btns.append([{"text": f"✖ Снять {tr.asset}", "callback_data": f"close:{tr.asset}"}])
            self.send_text(chat_id, "\n".join(lines), reply_markup={"inline_keyboard": btns})
            return

        if "Настройки" in text or text.lower() == "/settings":
            t, kb = self._build_settings_markup()
            self.send_text(chat_id, t, reply_markup=kb)
            return

        if "Памятка" in text:
            guide = (
                "📘 <b>КАК РАБОТАЕТ ГИБРИД-БОТ (v3 + Охотник на 3-ю волну):</b>\n\n"
                "1️⃣ <b>Строго закрытые свечи и фильтр пилы H1:</b> бот никогда не входит внутри формирующейся свечи и ставит паузу в режиме пилы (Chop) и сжатия (Squeeze).\n"
                "2️⃣ <b>Главное волновое ядро (M15 + D1/288m/H1):</b>\n"
                "  • 🚀 <b>Вход в 3-ю волну:</b> связка Волна 1–2 (откат 38.2–78.6% на снижении объёма, разгрузка и разворот импульса AO к цели 1.618×).\n"
                "  • 🌊 <b>Волновые структуры и канал:</b> завершение коррекции A-B-C, 5-волнового импульса (3 железных правила) и откат по потоку канала H1.\n"
                "3️⃣ <b>Защитные гейты (Top-Down, MOAT, SMT, FVG):</b>\n"
                "  • Против Top-Down Вектора входы запрещены (и Эфир не входит против вектора Биткоина).\n"
                "  • Перегрев MOAT (>70 для LONG, <30 для SHORT), встречная SMT и стена встречного FVG жёстко блокируют сделку.\n"
                "4️⃣ <b>Структурный стоп и адаптивные 2 TP / 3 TP:</b> стоп ставится строго за свингом/волной M15 без искусственного поджатия. При потенциале 1.5–2.0R выставляются <b>2 тейка (50% + БУ → 50%)</b>, при ≥ 2.0R — <b>3 тейка (1/3 + БУ → 1/3 → 1/3)</b>. С каждым сигналом приходят <b>2 графика</b> (волновой + свечной с FVG)."
            )
            self.send_text(chat_id, guide, reply_markup=MAIN_REPLY_KEYBOARD)
            return

        self.send_text(chat_id, "Выберите действие кнопками меню внизу 👇", reply_markup=MAIN_REPLY_KEYBOARD)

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

        if data.startswith("bx_prep:"):
            sid = data.split(":", 1)[1]
            rec, exec_id = get_pending_bingx_signal(sid)
            if rec is None:
                ack = "Сигнал не найден"
                self.send_text(chat_id, "⚠️ Этот сигнал уже устарел или сервер перезапускался. Дождитесь нового сигнала.", MAIN_REPLY_KEYBOARD)
            elif exec_id:
                ack = "Уже открыт"
                self.send_text(chat_id, f"ℹ️ По этому сигналу уже отправлялся ордер на BingX (ID: <code>{html.escape(str(exec_id))}</code>).", MAIN_REPLY_KEYBOARD)
            else:
                plan = prepare_order_plan(rec)
                if not plan.ok:
                    ack = "Вход отклонён"
                    self.send_text(chat_id, f"⚠️ <b>Нельзя открыть сделку:</b>\n\n{plan.error_ru}", MAIN_REPLY_KEYBOARD)
                else:
                    self._pending_order_plans[sid] = (time.time(), plan)
                    ack = "Проверьте параметры"
                    kb = {
                        "inline_keyboard": [[
                            {"text": "✅ Подтвердить вход", "callback_data": f"bx_exec:{sid}"},
                            {"text": "❌ Отмена", "callback_data": f"bx_cancel:{sid}"},
                        ]]
                    }
                    self.send_text(chat_id, format_order_plan_html(plan), reply_markup=kb)
        elif data.startswith("bx_cancel:"):
            sid = data.split(":", 1)[1]
            self._pending_order_plans.pop(sid, None)
            ack = "Отменено"
            self.send_text(chat_id, "❌ Вход на BingX отменён.", MAIN_REPLY_KEYBOARD)
        elif data.startswith("bx_exec:"):
            sid = data.split(":", 1)[1]
            rec, exec_id = get_pending_bingx_signal(sid)
            if exec_id:
                ack = "Уже открыт"
                self.send_text(chat_id, f"ℹ️ Ордер по этому сигналу уже открыт (ID: <code>{html.escape(str(exec_id))}</code>).", MAIN_REPLY_KEYBOARD)
            elif rec is None:
                ack = "Сигнал устарел"
                self.send_text(chat_id, "⚠️ Сигнал устарел (возможен перезапуск сервера).", MAIN_REPLY_KEYBOARD)
            else:
                cached = self._pending_order_plans.pop(sid, None)
                if cached and (time.time() - cached[0]) <= 90:
                    plan = cached[1]
                else:
                    plan = prepare_order_plan(rec)
                if not plan.ok:
                    ack = "Вход отклонён"
                    self.send_text(chat_id, f"⚠️ <b>Вход отменён:</b>\n\n{plan.error_ru}", MAIN_REPLY_KEYBOARD)
                else:
                    res = execute_order_plan(plan)
                    if res.ok:
                        mark_bingx_signal_executed(sid, res.entry_order_id or "DONE")
                        if res.managed_trade is not None:
                            save_bingx_managed_trade(res.managed_trade)
                        ack = "Сделка открыта!"
                    else:
                        ack = "Ошибка ордера"
                    self.send_text(chat_id, res.message_html, MAIN_REPLY_KEYBOARD)
        elif data == "bx_autobe:toggle":
            new_val = not is_auto_be_enabled()
            update_setting("bingx_auto_be", new_val)
            ack = "Авто-БУ ВКЛ" if new_val else "Авто-БУ ВЫКЛ"
            if chat_id:
                t, kb = self._build_settings_markup()
                self.send_text(chat_id, f"✅ <b>{ack}</b>\n\n{t}", reply_markup=kb)
        elif data.startswith("bx_lev:"):
            val = max(1, min(100, int(data.split(":")[1])))
            update_setting("bingx_leverage", val)
            ack = f"Плечо: {val}x"
            if chat_id:
                self.send_text(chat_id, f"✅ Плечо BingX установлено: <b>{val}x</b> (маржа ISOLATED).", MAIN_REPLY_KEYBOARD)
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
                    f"✅ <b>Риск (стоп) для BTC, ETH и Золота обновлён: ${v_s}</b>\n"
                    f"Теперь в каждом сигнале и при входе на BingX бот посчитает точный объём ровно под стоп <b>${v_s}</b>.",
                    MAIN_REPLY_KEYBOARD,
                )
        elif data.startswith("risk:"):
            v = float(data.split(":")[1])
            update_setting("risk_percent", v)
            ack = f"Риск: {v}%"
        elif data.startswith("dep:"):
            v = float(data.split(":")[1])
            cfg = load_settings()
            cfg["gold_deposit_usd"] = v
            cfg["btc_deposit_usd"] = v
            cfg["eth_deposit_usd"] = v
            save_settings(cfg)
            ack = f"Депозиты: ${v:.0f}"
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
        elif data.startswith("sens:"):
            raw_m = data.split(":")[1]
            mode_val = "waves_only" if raw_m in ("waves_only", "strict") else "normal"
            update_setting("signal_sensitivity", mode_val)
            ack = "Режим: Только волны" if mode_val == "waves_only" else "Режим: Стандарт Гибрид"
        elif data.startswith("close:"):
            asset = data.split(":")[1]
            close_active_trade_manually(asset)
            ack = f"{asset} снят"
            if chat_id:
                self.send_text(chat_id, f"✅ Сделка по <b>{asset}</b> снята с отслеживания.", MAIN_REPLY_KEYBOARD)
        elif data.startswith("alert_new:"):
            asset = data.split(":")[1]
            if chat_id:
                self._pending_crypto_risk.discard(chat_id)
                self._pending_alert_asset[chat_id] = asset
                cur_a = self.latest_analysis.get(asset)
                cur_p = cur_a.data.last_price if cur_a else None
                disp = "🥇 Золото (XAUUSD)" if asset == "XAUUSD" else ("🔷 Эфир (ETH-USDT)" if asset == "ETHUSDT" else "₿ Биткоин (BTC-USDT)")
                ex = "3700 или 3650.5" if asset == "XAUUSD" else ("1500 или 1420.5" if asset == "ETHUSDT" else "46000 или 44200")
                c_line = (
                    f"\n• Текущая цена: <code>{cur_p:.2f}</code>" if (cur_p and asset in ("XAUUSD", "ETHUSDT"))
                    else (f"\n• Текущая цена: <code>{cur_p:.1f}</code>" if cur_p else "")
                )
                ack = f"Введите цену для {asset}"
                self.send_text(chat_id, f"🔔 <b>Новый алерт — {disp}</b>{c_line}\n\nОтправьте цену числом (например: <code>{ex}</code>):", MAIN_REPLY_KEYBOARD)
        elif data.startswith("alert_del:"):
            delete_price_alert(int(data.split(":")[1]))
            ack = "Удалён"
            if chat_id:
                t, kb = self._build_alerts_markup(chat_id)
                self.send_text(chat_id, f"🗑 <b>Алерт удалён.</b>\n\n{t}", reply_markup=kb)
        elif data == "stats:reset":
            clear_signal_history()
            ack = "Статистика очищена"
            if chat_id:
                self.send_text(chat_id, "🗑 <b>Статистика бота сброшена.</b> Отсчёт начат заново.", MAIN_REPLY_KEYBOARD)

        if token and cb_id:
            try:
                self._http.post(self._api_url(token, "answerCallbackQuery"), data={"callback_query_id": cb_id, "text": ack}, timeout=8)
            except Exception:
                pass

        if chat_id and not data.startswith(("close:", "alert_new:", "alert_del:", "stats:", "crisk:", "bx_")):
            t, kb = self._build_settings_markup()
            self.send_text(chat_id, f"✅ <b>{html.escape(ack)}</b>\n\n{t}", reply_markup=kb)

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
