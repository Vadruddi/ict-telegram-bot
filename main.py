# -*- coding: utf-8 -*-
"""
Точка входа волнового Telegram-бота Нили (Биткоин, Эфир и другие монеты).
Поддерживает:
- `--headless` — 24/7 облачный режим с /health для Render.com + UptimeRobot.
- `--self-test` — живой тест волнового анализа и PNG-графиков.
"""

from __future__ import annotations

import argparse
import http.server
import json
import os
import signal
import threading
import time
import urllib.request
from typing import Optional

from bingx_trader import is_configured as bingx_is_configured, is_test_mode as bingx_is_test_mode
from chart_renderer import render_wave_chart
from config import load_settings, register_chat_id, update_setting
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
        "BTC_DEPOSIT_USD": "btc_deposit_usd",
        "ETH_DEPOSIT_USD": "eth_deposit_usd",
        "CRYPTO_RISK_USD": "crypto_risk_usd",
        "RISK_PERCENT": "risk_percent",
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
    quiet = os.environ.get("QUIET_MODE_ENABLED", "").strip().lower()
    if quiet in ("0", "false", "no", "off"):
        update_setting("quiet_mode_enabled", False)
    elif quiet in ("1", "true", "yes", "on"):
        update_setting("quiet_mode_enabled", True)
    for ek, ck in (("ACTIVE_HOUR_START", "active_hour_start"), ("ACTIVE_HOUR_END", "active_hour_end")):
        v = os.environ.get(ek, "").strip()
        if v.isdigit():
            update_setting(ck, max(0, min(23, int(v))))


def _start_health_server(svc: ICTBotService, port: int) -> Optional[http.server.ThreadingHTTPServer]:
    started = time.time()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path not in ("/", "/health", "/ping"):
                self.send_response(404)
                self.end_headers()
                return
            btc = svc.latest_analysis.get("BTCUSDT")
            eth = svc.latest_analysis.get("ETHUSDT")
            extra = sorted(k for k in svc.latest_analysis.keys() if k not in ("BTCUSDT", "ETHUSDT"))
            ts_values = list(svc.latest_analysis_ts.values())
            last_scan_age = round(time.time() - max(ts_values), 1) if ts_values else None
            body = json.dumps(
                {
                    "status": "ok",
                    "engine": "Neely NEoWave + MEW ch.6/10 confirmations",
                    "ui": "BTC/ETH/other coins + D1/H4/H1/M15/M5 + chart outlook",
                    "bot_running": svc.is_running,
                    "bot_username": svc.bot_username,
                    "uptime_sec": int(time.time() - started),
                    "active_trades": len(get_active_trades()),
                    "quiet_mode_enabled": bool(load_settings().get("quiet_mode_enabled", True)),
                    "bingx_configured": bingx_is_configured(),
                    "bingx_mode": "VST_DEMO" if bingx_is_test_mode() else "USDT_LIVE",
                    "btcusdt_price": btc.data.last_price if btc else None,
                    "ethusdt_price": eth.data.last_price if eth else None,
                    "scanned_assets": len(svc.latest_analysis),
                    "last_scan_age_sec": last_scan_age,
                    "other_assets": extra,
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


def _start_keepalive(interval_sec: int = 600) -> None:
    """Пинг своего /health, чтобы бесплатный web-service Render не засыпал без входящего трафика."""
    if os.environ.get("KEEPALIVE_ENABLED", "1").strip().lower() in ("0", "false", "no", "off"):
        return
    base = (os.environ.get("KEEPALIVE_URL") or os.environ.get("RENDER_EXTERNAL_URL") or "").strip().rstrip("/")
    if not base:
        return
    url = base + "/health"

    def _loop() -> None:
        while True:
            time.sleep(interval_sec)
            try:
                with urllib.request.urlopen(url, timeout=20) as resp:
                    resp.read()
            except Exception as e:
                print(f"[Keepalive] ping pending ({type(e).__name__})", flush=True)

    threading.Thread(target=_loop, name="ICTKeepalive", daemon=True).start()
    print(f"Keepalive запущен: {url} каждые {interval_sec}с", flush=True)


def run_headless() -> None:
    _apply_cloud_env()
    svc = ICTBotService()
    svc.start()
    port_str = os.environ.get("PORT", "7860").strip()
    srv = _start_health_server(svc, int(port_str)) if port_str.isdigit() and int(port_str) > 0 else None
    _start_keepalive()
    stop_flag = threading.Event()

    def _on_sig(signum, frame):
        stop_flag.set()

    try:
        signal.signal(signal.SIGTERM, _on_sig)
        signal.signal(signal.SIGINT, _on_sig)
    except Exception:
        pass
    print("Волновой бот Нили работает в серверном режиме 24/7...", flush=True)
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
    print("=== САМОПРОВЕРКА ВОЛНОВОГО БОТА НИЛИ (NEoWave) ===", flush=True)
    svc = ICTBotService()
    for asset in ("BTCUSDT", "ETHUSDT"):
        a = svc.run_single_asset_analysis(asset)
        sizes = []
        for tf in ("D1", "H4", "H1", "M15", "M5"):
            p = render_wave_chart(a, focus_tf=tf)
            sizes.append(f"{tf}:{p.stat().st_size}б")
        print(f"\n[{asset}] {a.data.display_name} = {a.data.last_price}")
        print(f"  План: {a.watch_hint_ru}")
        print(f"  Сигнал сейчас: {a.signal.model_name_ru if a.signal else 'нет'}")
        print("  PNG карточки разметки: " + ", ".join(sizes))
        _ = format_full_digest_html(a)
    print("\n=== ВСЕ МОДУЛИ ВОЛНОВОГО БОТА ПРОШЛИ ПРОВЕРКУ БЕЗ ОШИБОК ===", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Neely NEoWave Telegram Signal Bot")
    parser.add_argument("--headless", action="store_true", help="Серверный режим 24/7")
    parser.add_argument("--self-test", action="store_true", help="Живая самопроверка")
    args = parser.parse_args()
    if args.self_test:
        run_self_test()
    else:
        run_headless()


if __name__ == "__main__":
    main()
