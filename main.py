# -*- coding: utf-8 -*-
"""
Точка входа ICT Telegram Signal Bot (Золото + Биткоин, с SMT по Серебру и Эфиру).
Поддерживает:
- `--headless` — 24/7 облачный режим с /health для Render.com + UptimeRobot.
- `--self-test` — живой тест всех 4 потоков (XAU, XAG, BTC, ETH), SMT, PD Arrays и PNG-графиков.
"""

from __future__ import annotations

import argparse
import http.server
import json
import os
import signal
import threading
import time
from typing import Optional

from bingx_trader import is_configured as bingx_is_configured, is_test_mode as bingx_is_test_mode
from chart_renderer import render_ict_chart
from config import register_chat_id, update_setting
from profit_protection import format_full_digest_html, get_active_trades
from telegram_bot import ICTBotService


def _apply_cloud_env() -> None:
    tok = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if tok:
        update_setting("telegram_token", tok)
    cid = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if cid:
        for p in cid.split(","):
            p = p.strip()
            if p.lstrip("-").isdigit():
                register_chat_id(int(p))
    for ek, ck in {
        "GOLD_DEPOSIT_USD": "gold_deposit_usd",
        "BTC_DEPOSIT_USD": "btc_deposit_usd",
        "ETH_DEPOSIT_USD": "eth_deposit_usd",
        "CRYPTO_RISK_USD": "crypto_risk_usd",
        "RISK_PERCENT": "risk_percent",
        "GOLD_BROKER_OFFSET_USD": "gold_broker_offset_usd",
    }.items():
        v = os.environ.get(ek, "").strip()
        if v:
            try:
                update_setting(ck, float(v.replace(",", ".")))
            except ValueError:
                pass
    tz = os.environ.get("TZ_OFFSET_HOURS", "").strip()
    if tz:
        try:
            update_setting("timezone_offset_hours", int(tz))
        except ValueError:
            pass
    sens = os.environ.get("SIGNAL_SENSITIVITY", "").strip().lower()
    if sens in ("normal", "waves_only", "strict"):
        update_setting("signal_sensitivity", "waves_only" if sens in ("waves_only", "strict") else "normal")
    bx_lev = os.environ.get("BINGX_LEVERAGE", "").strip()
    if bx_lev.isdigit():
        update_setting("bingx_leverage", max(1, min(100, int(bx_lev))))
    bx_margin = os.environ.get("BINGX_MARGIN_MODE", "").strip().upper()
    if bx_margin in ("ISOLATED", "CROSSED"):
        update_setting("bingx_margin_mode", bx_margin)
    bx_autobe = os.environ.get("BINGX_AUTO_BE", "").strip().lower()
    if bx_autobe in ("0", "false", "no", "off"):
        update_setting("bingx_auto_be", False)
    elif bx_autobe in ("1", "true", "yes", "on"):
        update_setting("bingx_auto_be", True)


def _start_health_server(svc: ICTBotService, port: int) -> Optional[http.server.ThreadingHTTPServer]:
    started = time.time()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path not in ("/", "/health", "/ping"):
                self.send_response(404)
                self.end_headers()
                return
            xau = svc.latest_analysis.get("XAUUSD")
            btc = svc.latest_analysis.get("BTCUSDT")
            eth = svc.latest_analysis.get("ETHUSDT")
            body = json.dumps(
                {
                    "status": "ok",
                    "engine": "Hybrid Wave + SMT + FVG",
                    "bot_running": svc.is_running,
                    "bot_username": svc.bot_username,
                    "uptime_sec": int(time.time() - started),
                    "active_trades": len(get_active_trades()),
                    "bingx_configured": bingx_is_configured(),
                    "bingx_mode": "VST_DEMO" if bingx_is_test_mode() else "USDT_LIVE",
                    "xauusd_price": xau.data.last_price if xau else None,
                    "xagusd_smt": xau.data.smt_last_price if xau else None,
                    "btcusdt_price": btc.data.last_price if btc else None,
                    "ethusdt_price": eth.data.last_price if eth else (btc.data.smt_last_price if btc else None),
                },
                ensure_ascii=False,
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_HEAD(self) -> None:
            self.send_response(200)
            self.end_headers()

        def log_message(self, format: str, *args) -> None:
            return

    try:
        srv = http.server.ThreadingHTTPServer(("0.0.0.0", port), Handler)
        threading.Thread(target=srv.serve_forever, name="ICTHealth", daemon=True).start()
        print(f"Health-сервер запущен на порту {port} (/health)", flush=True)
        return srv
    except Exception as e:
        print(f"Не удалось запустить Health-сервер: {e}", flush=True)
        return None


def run_headless() -> None:
    _apply_cloud_env()
    svc = ICTBotService()
    svc.start()
    port_str = os.environ.get("PORT", "7860").strip()
    srv = _start_health_server(svc, int(port_str)) if port_str.isdigit() and int(port_str) > 0 else None
    stop_flag = threading.Event()

    def _on_sig(signum, frame):
        stop_flag.set()

    try:
        signal.signal(signal.SIGTERM, _on_sig)
        signal.signal(signal.SIGINT, _on_sig)
    except Exception:
        pass
    print("Гибрид-бот работает в серверном режиме 24/7...", flush=True)
    try:
        while not stop_flag.is_set():
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        svc.stop()
        if srv:
            srv.shutdown()


def run_self_test() -> None:
    print("=== САМОПРОВЕРКА ГИБРИДА (SMT + FVG) ===", flush=True)
    svc = ICTBotService()
    for asset in ("XAUUSD", "BTCUSDT", "ETHUSDT"):
        a = svc.run_single_asset_analysis(asset)
        p_h1 = render_ict_chart(a, focus_tf="H1")
        p_m15 = render_ict_chart(a, focus_tf="M15")
        print(f"\n[{asset}] {a.data.display_name} = {a.data.last_price} | SMT {a.data.smt_display_name} = {a.data.smt_last_price}")
        print(f"  Top-Down Вектор: {a.neely_top_down_label} | H1 Канал: {a.nrt_h1.river.environment_ru} ({a.nrt_h1.river.position_in_river_pct}%)")
        print(f"  MOAT: {a.moat.state_ru}")
        print(f"  SMT: {a.smt.details_ru} | FVG M15: {len(a.fvgs_m15)} | FVG H1: {len(a.fvgs_h1)}")
        print(f"  Сигнал сейчас: {a.signal.model_name_ru if a.signal else a.watch_hint_ru}")
        print(f"  PNG графики: {p_h1.name} ({p_h1.stat().st_size} б), {p_m15.name} ({p_m15.stat().st_size} б)")
        _ = format_full_digest_html(a)
    print("\n=== ВСЕ МОДУЛИ ГИБРИДА ПРОШЛИ ПРОВЕРКУ БЕЗ ОШИБОК ===", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Hybrid Wave + SMT/FVG Telegram Signal Bot")
    parser.add_argument("--headless", action="store_true", help="Серверный режим 24/7")
    parser.add_argument("--self-test", action="store_true", help="Живая самопроверка")
    args = parser.parse_args()
    if args.self_test:
        run_self_test()
    else:
        run_headless()


if __name__ == "__main__":
    main()
