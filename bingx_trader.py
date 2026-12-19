# -*- coding: utf-8 -*-
"""
Модуль исполнения ордеров на BingX Perpetual Futures (USDT-M и демо-счёт VST) для Гибрид-бота.
- Работает по кнопке под сигналом (никакого авто-входа без нажатия трейдера!).
- Поддерживает 3 самые ликвидные пары BingX:
    BTCUSDT -> BTC-USDT
    ETHUSDT -> ETH-USDT
    XAUUSD  -> NCCOGOLD2USD-USDT (спред $0.01, суточный объём > $1.2B)
- Автоматически определяет режим позиций аккаунта (Hedge или One-Way).
- Ставит ISOLATED маржу, настроенное плечо (по умолчанию 20x — безопасно для стопа до 1.5%),
  открывает MARKET-вход, выставляет STOP_MARKET на 100% объёма и 3 LIMIT-тейка (1/3 + 1/3 + 1/3).
- Трейлинг-стоп и перевод в БУ НЕ трогает — их трейдер ведёт вручную.
- API-ключи читаются ТОЛЬКО из переменных окружения Render (НИКОГДА не сохраняются в файлы или GitHub).
"""

from __future__ import annotations

import datetime
import hashlib
import hmac
import html
import math
import os
import threading
import time
from dataclasses import dataclass, field
from decimal import ROUND_DOWN, Decimal
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

import requests

from config import load_settings

SYMBOL_MAP: Dict[str, str] = {
    "BTCUSDT": "BTC-USDT",
    "ETHUSDT": "ETH-USDT",
    "XAUUSD": "NCCOGOLD2USD-USDT",
}

LIVE_BASE = "https://open-api.bingx.com"
VST_BASE = "https://open-api-vst.bingx.com"

_CONTRACT_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_CACHE_LOCK = threading.RLock()
_EXEC_LOCK = threading.Lock()


@dataclass
class ContractSpec:
    symbol: str
    price_precision: int
    qty_precision: int
    min_qty: float
    min_usdt: float


@dataclass
class PendingSignalRecord:
    signal_id: str
    asset: str
    display_name: str
    direction: int
    entry_price: float          # Спот-цена сигнала
    stop_loss: float            # Спот-стоп сигнала
    tp1: float
    tp2: float
    tp3: float
    risk_usd: float
    futures_basis: Optional[float]
    futures_price: Optional[float]
    created_ts: float


@dataclass
class OrderSlice:
    label: str                  # "TP1", "TP2", "TP3"
    qty: float
    price: float


@dataclass
class OrderPlan:
    ok: bool
    error_ru: str = ""
    warning_ru: str = ""
    signal_id: str = ""
    asset: str = ""
    symbol: str = ""
    display_name: str = ""
    direction: int = 1
    is_test_mode: bool = True
    position_mode: str = "HEDGE"
    margin_mode: str = "ISOLATED"
    leverage: int = 20
    live_fut_price: float = 0.0
    basis_used: float = 0.0
    fut_sl: float = 0.0
    tp_slices: List[OrderSlice] = field(default_factory=list)
    total_qty: float = 0.0
    notional_usd: float = 0.0
    margin_usd: float = 0.0
    risk_usd_actual: float = 0.0
    price_precision: int = 2
    qty_precision: int = 4
    min_qty: float = 0.0001
    min_usdt: float = 2.0
    stop_dist_pct: float = 0.0
    avail_margin_usd: Optional[float] = None


@dataclass
class ExecutionResult:
    ok: bool
    message_html: str
    entry_order_id: str = ""
    sl_ok: bool = False
    tps_ok: int = 0


def _env_key() -> str:
    return os.environ.get("BINGX_API_KEY", "").strip()


def _env_secret() -> str:
    return os.environ.get("BINGX_API_SECRET", "").strip()


def is_configured() -> bool:
    return bool(_env_key() and _env_secret())


def is_test_mode() -> bool:
    raw = os.environ.get("BINGX_TEST_MODE", "false").strip().lower()
    return raw in ("1", "true", "yes", "on", "demo", "vst", "test")


def get_base_url() -> str:
    return VST_BASE if is_test_mode() else LIVE_BASE


def get_mode_label() -> str:
    return "🧪 ДЕМО (VST)" if is_test_mode() else "💰 РЕАЛ (USDT)"


def get_configured_leverage() -> int:
    # Читаем из settings.json (туда на старте записывается BINGX_LEVERAGE из Render,
    # а затем команда /leverage в Telegram может менять значение на лету!)
    cfg = load_settings()
    if "bingx_leverage" in cfg and cfg["bingx_leverage"] is not None:
        return max(1, min(100, int(cfg["bingx_leverage"])))
    env_lev = os.environ.get("BINGX_LEVERAGE", "").strip()
    if env_lev.isdigit():
        return max(1, min(100, int(env_lev)))
    return 20


def get_configured_margin_mode() -> str:
    cfg_m = str(load_settings().get("bingx_margin_mode", "")).upper()
    if cfg_m in ("ISOLATED", "CROSSED"):
        return cfg_m
    raw = os.environ.get("BINGX_MARGIN_MODE", "").strip().upper()
    return raw if raw in ("ISOLATED", "CROSSED") else "ISOLATED"


def _floor_dec(val: float, decimals: int) -> float:
    if decimals <= 0:
        return float(math.floor(max(0.0, val)))
    q = Decimal(10) ** (-decimals)
    return float(Decimal(str(max(0.0, val))).quantize(q, rounding=ROUND_DOWN))


def _fmt_prec(val: float, decimals: int) -> str:
    if decimals <= 0:
        return str(int(round(val)))
    return f"{val:.{decimals}f}"


def _fmt_qty(val: float, decimals: int) -> str:
    s = _fmt_prec(val, decimals)
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s or "0"


def _sign_params(params: Dict[str, Any], secret: str) -> str:
    items = [(k, str(v)) for k, v in params.items() if v is not None]
    items.sort(key=lambda kv: kv[0])
    query = urlencode(items)
    sig = hmac.new(secret.encode("utf-8"), query.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{query}&signature={sig}"


def _api_request(
    method: str,
    path: str,
    params: Optional[Dict[str, Any]] = None,
    signed: bool = True,
    timeout: int = 12,
) -> Dict[str, Any]:
    url = f"{get_base_url()}{path}"
    p = dict(params or {})
    headers: Dict[str, str] = {"User-Agent": "GestermentBingX/1.0"}
    if signed:
        key, secret = _env_key(), _env_secret()
        if not key or not secret:
            raise RuntimeError("Не заданы BINGX_API_KEY / BINGX_API_SECRET в Render Environment.")
        p["recvWindow"] = 5000
        p["timestamp"] = int(time.time() * 1000)
        qs = _sign_params(p, secret)
        headers["X-BX-APIKEY"] = key
        full_url = f"{url}?{qs}"
        if method.upper() == "GET":
            r = requests.get(full_url, headers=headers, timeout=timeout)
        elif method.upper() == "DELETE":
            r = requests.delete(full_url, headers=headers, timeout=timeout)
        else:
            r = requests.post(full_url, headers=headers, timeout=timeout)
    else:
        r = requests.get(url, params=p, headers=headers, timeout=timeout)
    r.raise_for_status()
    return r.json()


def get_contract_spec(symbol: str) -> ContractSpec:
    now = time.time()
    with _CACHE_LOCK:
        cached = _CONTRACT_CACHE.get(symbol)
        if cached and (now - cached[0]) < 600:
            raw = cached[1]
            return ContractSpec(
                symbol=symbol,
                price_precision=int(raw.get("pricePrecision", 2)),
                qty_precision=int(raw.get("quantityPrecision", 4)),
                min_qty=float(raw.get("tradeMinQuantity", 0.0001) or 0.0001),
                min_usdt=float(raw.get("tradeMinUSDT", 2.0) or 2.0),
            )
    payload = _api_request("GET", "/openApi/swap/v2/quote/contracts", signed=False)
    if payload.get("code") != 0 or not payload.get("data"):
        raise RuntimeError(f"BingX contracts error: {payload}")
    with _CACHE_LOCK:
        for row in payload["data"]:
            _CONTRACT_CACHE[row["symbol"]] = (now, row)
        raw = _CONTRACT_CACHE.get(symbol, (now, {}))[1]
    if not raw:
        raise RuntimeError(f"Контракт {symbol} не найден на BingX ({get_mode_label()}).")
    return ContractSpec(
        symbol=symbol,
        price_precision=int(raw.get("pricePrecision", 2)),
        qty_precision=int(raw.get("quantityPrecision", 4)),
        min_qty=float(raw.get("tradeMinQuantity", 0.0001) or 0.0001),
        min_usdt=float(raw.get("tradeMinUSDT", 2.0) or 2.0),
    )


def get_live_futures_price(symbol: str) -> float:
    payload = _api_request("GET", "/openApi/swap/v2/quote/price", {"symbol": symbol}, signed=False)
    if payload.get("code") != 0 or not payload.get("data"):
        raise RuntimeError(f"Не удалось получить цену {symbol}: {payload}")
    return float(payload["data"]["price"])


def _fetch_live_spot_gold_mid() -> Optional[float]:
    try:
        r = requests.get(
            "https://forex-data-feed.swissquote.com/public-quotes/bboquotes/instrument/XAU/USD",
            timeout=6,
        )
        r.raise_for_status()
        p = r.json()[0]["spreadProfilePrices"][0]
        return (float(p["bid"]) + float(p["ask"])) / 2.0
    except Exception:
        return None


def get_position_mode() -> str:
    payload = _api_request("GET", "/openApi/swap/v1/positionSide/dual", signed=True)
    if payload.get("code") != 0:
        raise RuntimeError(f"Ошибка проверки режима позиций BingX: {payload}")
    data = payload.get("data") or {}
    dual = data.get("dualSidePosition")
    if isinstance(dual, str):
        return "HEDGE" if dual.lower() == "true" else "ONEWAY"
    return "HEDGE" if bool(dual) else "ONEWAY"


def get_balance() -> Dict[str, Any]:
    payload = _api_request("GET", "/openApi/swap/v2/user/balance", signed=True)
    if payload.get("code") != 0:
        raise RuntimeError(f"Ошибка баланса BingX: {payload}")
    data = payload.get("data")
    if isinstance(data, dict):
        bal = data.get("balance", data)
        if isinstance(bal, list):
            for row in bal:
                if str(row.get("asset", "")).upper() in ("USDT", "VST"):
                    return row
            return bal[0] if bal else {}
        return bal if isinstance(bal, dict) else {}
    if isinstance(data, list):
        for row in data:
            if str(row.get("asset", "")).upper() in ("USDT", "VST"):
                return row
        return data[0] if data else {}
    return {}


def get_open_positions(symbol: Optional[str] = None) -> List[Dict[str, Any]]:
    params = {"symbol": symbol} if symbol else {}
    payload = _api_request("GET", "/openApi/swap/v2/user/positions", params=params, signed=True)
    if payload.get("code") != 0:
        raise RuntimeError(f"Ошибка позиций BingX: {payload}")
    rows = payload.get("data") or []
    return [r for r in rows if abs(float(r.get("positionAmt", 0) or 0)) > 0]


def ensure_margin_and_leverage(symbol: str, margin_mode: str, leverage: int, is_hedge: bool, direction: int = 1) -> None:
    # 1. Тип маржи (ISOLATED / CROSSED). Игнорируем «уже установлено»
    m_res = _api_request(
        "POST",
        "/openApi/swap/v2/trade/marginType",
        {"symbol": symbol, "marginType": margin_mode},
        signed=True,
    )
    if m_res.get("code") != 0:
        msg = str(m_res.get("msg", "")).lower()
        code_s = str(m_res.get("code", ""))
        if code_s != "80014" and not any(k in msg for k in ("no need", "already", "same")):
            # Если уже есть открытая позиция, BingX не даст сменить тип маржи — просто продолжаем
            if "position" not in msg and "open" not in msg:
                raise RuntimeError(f"Ошибка установки маржи {margin_mode}: {m_res}")

    # 2. Плечо — в Hedge-режиме ставим ТОЛЬКО на ту сторону (LONG или SHORT), которую открываем,
    #    чтобы не задевать встречную открытую позицию!
    target_side = ("LONG" if direction == 1 else "SHORT") if is_hedge else "BOTH"
    l_res = _api_request(
        "POST",
        "/openApi/swap/v2/trade/leverage",
        {"symbol": symbol, "side": target_side, "leverage": int(leverage)},
        signed=True,
    )
    if l_res.get("code") != 0:
        msg = str(l_res.get("msg", "")).lower()
        if "no need" not in msg and "same" not in msg and "already" not in msg:
            raise RuntimeError(f"Ошибка установки плеча {leverage}x ({target_side}): {l_res}")


def split_take_profit_qtys(
    total_qty: float,
    tp1: float,
    tp2: float,
    tp3: float,
    q_prec: int,
    min_qty: float,
    min_usdt: float,
    ref_price: float,
) -> List[OrderSlice]:
    min_leg = max(min_qty, (min_usdt / max(ref_price, 1e-9)) * 1.05)
    t_dec = Decimal(str(max(0.0, total_qty)))
    step = Decimal(10) ** (-q_prec) if q_prec > 0 else Decimal(1)

    # Пробуем разбить на 3 части: 1/3 + 1/3 + точный остаток (без float-погрешности!)
    q1_d = (t_dec / Decimal(3)).quantize(step, rounding=ROUND_DOWN)
    q2_d = (t_dec / Decimal(3)).quantize(step, rounding=ROUND_DOWN)
    q3_d = (t_dec - q1_d - q2_d).quantize(step, rounding=ROUND_DOWN)
    q1, q2, q3 = float(q1_d), float(q2_d), float(q3_d)
    if q1 >= min_leg and q2 >= min_leg and q3 >= min_leg:
        return [OrderSlice("TP1", q1, tp1), OrderSlice("TP2", q2, tp2), OrderSlice("TP3", q3, tp3)]

    # Если объём мал для 3 ордеров — пробуем 2 части (TP1 и TP3)
    h1_d = (t_dec / Decimal(2)).quantize(step, rounding=ROUND_DOWN)
    h2_d = (t_dec - h1_d).quantize(step, rounding=ROUND_DOWN)
    h1, h2 = float(h1_d), float(h2_d)
    if h1 >= min_leg and h2 >= min_leg:
        return [OrderSlice("TP1", h1, tp1), OrderSlice("TP3", h2, tp3)]

    # Иначе — один тейк на 100% на TP2
    return [OrderSlice("TP2", float(t_dec.quantize(step, rounding=ROUND_DOWN)), tp2)]


def prepare_order_plan(rec: PendingSignalRecord) -> OrderPlan:
    symbol = SYMBOL_MAP.get(rec.asset)
    if not symbol:
        return OrderPlan(ok=False, error_ru=f"Инструмент {rec.asset} не сопоставлен с парой BingX.")

    if not is_configured():
        return OrderPlan(
            ok=False,
            error_ru=(
                "Ключи BingX ещё не добавлены в Render.\n\n"
                "Добавьте в <b>Render → Environment</b>:\n"
                "• <code>BINGX_API_KEY</code>\n"
                "• <code>BINGX_API_SECRET</code>\n"
                "• <code>BINGX_LEVERAGE=20</code> <i>(по умолчанию 20x, реальный счёт USDT)</i>"
            ),
        )

    # Защита по выходным для золота (Форекс в сб/вс закрыт, стакан тонкий)
    if rec.asset == "XAUUSD" and datetime.datetime.now(datetime.timezone.utc).weekday() in (5, 6):
        return OrderPlan(
            ok=False,
            error_ru="Сейчас выходной (Сб/Вс UTC) — Форекс-рынок золота закрыт. Открытие золота на BingX заблокировано ради безопасности от тонкого стакана.",
        )

    try:
        spec = get_contract_spec(symbol)
        live_fut = get_live_futures_price(symbol)
        pos_mode = get_position_mode()
    except Exception as e:
        return OrderPlan(ok=False, error_ru=f"Ошибка связи с BingX: {html.escape(str(e))}")

    # Вычисляем актуальную разницу фьючерс − спот (базис)
    basis = 0.0
    if rec.futures_basis is not None:
        basis = float(rec.futures_basis)
    elif rec.asset == "XAUUSD":
        live_spot_xau = _fetch_live_spot_gold_mid()
        if live_spot_xau is not None and live_spot_xau > 0:
            basis = live_fut - live_spot_xau
        elif rec.futures_price is not None and rec.futures_price > 0:
            basis = rec.futures_price - rec.entry_price
    elif rec.futures_price is not None and rec.futures_price > 0:
        basis = rec.futures_price - rec.entry_price

    p_prec = spec.price_precision
    fut_sl = round(rec.stop_loss + basis, p_prec)
    fut_tp1 = round(rec.tp1 + basis, p_prec)
    fut_tp2 = round(rec.tp2 + basis, p_prec)
    fut_tp3 = round(rec.tp3 + basis, p_prec)

    d = rec.direction
    if (live_fut - fut_sl) * d <= 0:
        return OrderPlan(
            ok=False,
            error_ru=(
                f"⛔ Цена уже ушла за стоп-лосс сигнала!\n"
                f"• Сейчас ({symbol}): <code>{_fmt_prec(live_fut, p_prec)}</code>\n"
                f"• Стоп-лосс: <code>{_fmt_prec(fut_sl, p_prec)}</code>\n"
                f"Вход отменён."
            ),
        )

    if (live_fut - fut_tp1) * d >= 0:
        return OrderPlan(
            ok=False,
            error_ru=(
                f"⛔ Цена уже достигла цели TP1!\n"
                f"• Сейчас ({symbol}): <code>{_fmt_prec(live_fut, p_prec)}</code>\n"
                f"• TP1: <code>{_fmt_prec(fut_tp1, p_prec)}</code>\n"
                f"Поздно догонять движение — вход отменён."
            ),
        )

    stop_dist = abs(live_fut - fut_sl)
    stop_dist_pct = (stop_dist / max(live_fut, 1e-9)) * 100.0
    # Риск всегда берём из актуальной настройки crypto_risk_usd (или из сигнала)
    risk_usd = max(1.0, float(load_settings().get("crypto_risk_usd", rec.risk_usd or 30.0)))
    raw_qty = risk_usd / max(stop_dist, 1e-9)
    total_qty = _floor_dec(raw_qty, spec.qty_precision)

    if total_qty < spec.min_qty or (total_qty * live_fut) < spec.min_usdt:
        return OrderPlan(
            ok=False,
            error_ru=(
                f"Объём <code>{_fmt_qty(total_qty, spec.qty_precision)}</code> ниже минимума BingX "
                f"(minQty={spec.min_qty}, minUSDT={spec.min_usdt}). Увеличьте сумму риска."
            ),
        )

    leverage = get_configured_leverage()
    margin_mode = get_configured_margin_mode()
    notional = total_qty * live_fut
    margin_usd = notional / max(leverage, 1)
    risk_actual = total_qty * stop_dist

    tp_slices = split_take_profit_qtys(
        total_qty, fut_tp1, fut_tp2, fut_tp3, spec.qty_precision, spec.min_qty, spec.min_usdt, live_fut
    )

    warnings: List[str] = []
    # Проверка риска ликвидации при высоком плече и ISOLATED марже!
    est_liq_pct = (100.0 / max(leverage, 1)) * 0.82
    if margin_mode == "ISOLATED" and stop_dist_pct >= est_liq_pct:
        return OrderPlan(
            ok=False,
            error_ru=(
                f"🚨 <b>ОПАСНОСТЬ ЛИКВИДАЦИИ!</b>\n"
                f"• Ваше плечо: <b>{leverage}x (ISOLATED)</b> → ориентир ликвидации ~<b>{est_liq_pct:.2f}%</b>.\n"
                f"• Дистанция до стопа: <b>{stop_dist_pct:.2f}%</b>.\n"
                f"Позицию ликвидирует <b>раньше</b>, чем сработает стоп-лосс!\n\n"
                f"Снизьте плечо в BingX/Render до <b>20x</b> (или ниже) командой <code>/leverage 20</code>."
            ),
        )
    if margin_mode == "ISOLATED" and leverage >= 40:
        warnings.append(f"⚠️ Высокое плечо {leverage}x (ISOLATED): ликвидация рядом (~{est_liq_pct:.2f}%). Безопаснее 20x.")

    # Проверка открытых позиций и свободной маржи на фьючерсном счёте
    try:
        open_pos = get_open_positions(symbol)
        if open_pos:
            warnings.append(f"⚠️ На {symbol} уже есть открытая позиция ({len(open_pos)} шт.) на BingX.")
    except Exception:
        pass

    avail_margin: Optional[float] = None
    try:
        bal = get_balance()
        if bal and bal.get("availableMargin") is not None:
            avail_margin = float(bal.get("availableMargin") or 0.0)
            if avail_margin < margin_usd * 1.03:
                warnings.append(
                    f"⚠️ На фьючерсном счёте доступно <b>${avail_margin:.2f}</b>, а под этот вход нужно ~<b>${margin_usd:.2f}</b> маржи!"
                )
    except Exception:
        pass

    return OrderPlan(
        ok=True,
        warning_ru="\n".join(warnings),
        signal_id=rec.signal_id,
        asset=rec.asset,
        symbol=symbol,
        display_name=rec.display_name,
        direction=d,
        is_test_mode=is_test_mode(),
        position_mode=pos_mode,
        margin_mode=margin_mode,
        leverage=leverage,
        live_fut_price=live_fut,
        basis_used=basis,
        fut_sl=fut_sl,
        tp_slices=tp_slices,
        total_qty=total_qty,
        notional_usd=notional,
        margin_usd=margin_usd,
        risk_usd_actual=risk_actual,
        price_precision=p_prec,
        qty_precision=spec.qty_precision,
        min_qty=spec.min_qty,
        min_usdt=spec.min_usdt,
        stop_dist_pct=stop_dist_pct,
        avail_margin_usd=avail_margin,
    )


def format_order_plan_html(plan: OrderPlan) -> str:
    mode_lbl = "🧪 ДЕМО (VST)" if plan.is_test_mode else "💰 РЕАЛ (USDT)"
    dir_lbl = "🟢 LONG (ПОКУПКА)" if plan.direction == 1 else "🔴 SHORT (ПРОДАЖА)"
    p_fn = lambda v: _fmt_prec(v, plan.price_precision)
    q_fn = lambda v: _fmt_qty(v, plan.qty_precision)
    basis_s = f"{plan.basis_used:+.{plan.price_precision}f}"

    tp_lines = "\n".join(
        f"  • <b>{s.label}:</b> <code>{p_fn(s.price)}</code>  (объём <code>{q_fn(s.qty)}</code>)"
        for s in plan.tp_slices
    )
    warn_block = f"\n\n{plan.warning_ru}" if plan.warning_ru else ""
    return (
        f"🧾 <b>ПОДТВЕРЖДЕНИЕ ВХОДА НА BINGX</b>\n"
        f"Режим: <b>{mode_lbl}</b>  |  Позиции: <b>{plan.position_mode}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"• Пара: <b>{plan.symbol}</b> ({html.escape(plan.display_name)})\n"
        f"• Направление: <b>{dir_lbl}</b>\n"
        f"• Маржа / плечо: <b>{plan.margin_mode} {plan.leverage}x</b>\n"
        f"• Текущая цена (фьючерс): <code>{p_fn(plan.live_fut_price)}</code> <i>(разница со спотом {basis_s})</i>\n"
        f"• Объём входа: <b><code>{q_fn(plan.total_qty)}</code></b> (~${plan.notional_usd:.0f})\n"
        f"• Требуемая маржа: <b>~${plan.margin_usd:.2f}</b>\n"
        f"• Риск до стопа: <b>~${plan.risk_usd_actual:.2f}</b> ({plan.stop_dist_pct:.2f}%)\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🛑 <b>Стоп-лосс (MARKET):</b> <code>{p_fn(plan.fut_sl)}</code> (на 100%)\n"
        f"🎯 <b>Тейк-профиты (LIMIT):</b>\n{tp_lines}"
        f"{warn_block}\n\n"
        f"<i>Трейлинг и перевод в БУ вы ведёте вручную в приложении BingX.</i>"
    )


def execute_order_plan(plan: OrderPlan) -> ExecutionResult:
    if not _EXEC_LOCK.acquire(blocking=False):
        return ExecutionResult(ok=False, message_html="⏳ Предыдущий ордер ещё отправляется, подождите пару секунд.")
    try:
        symbol = plan.symbol
        is_hedge = plan.position_mode == "HEDGE"
        open_side = "BUY" if plan.direction == 1 else "SELL"
        close_side = "SELL" if plan.direction == 1 else "BUY"
        pos_side = ("LONG" if plan.direction == 1 else "SHORT") if is_hedge else "BOTH"

        # 1. Настройка маржи и плеча
        try:
            ensure_margin_and_leverage(symbol, plan.margin_mode, plan.leverage, is_hedge, direction=plan.direction)
        except Exception as e:
            return ExecutionResult(
                ok=False,
                message_html=f"⚠️ Не удалось выставить маржу/плечо на BingX:\n<code>{html.escape(str(e))}</code>",
            )

        # 2. Открытие позиции по рынку (MARKET)
        entry_params: Dict[str, Any] = {
            "symbol": symbol,
            "side": open_side,
            "positionSide": pos_side,
            "type": "MARKET",
            "quantity": _fmt_qty(plan.total_qty, plan.qty_precision),
        }
        entry_res = _api_request("POST", "/openApi/swap/v2/trade/order", entry_params, signed=True)
        if entry_res.get("code") != 0:
            return ExecutionResult(
                ok=False,
                message_html=f"❌ <b>BingX отклонил вход:</b>\n<code>{html.escape(str(entry_res))}</code>",
            )

        od = (entry_res.get("data") or {}).get("order") or {}
        entry_id = str(od.get("orderId", ""))
        filled_qty = float(od.get("executedQty") or 0.0) or plan.total_qty
        avg_price = float(od.get("avgPrice") or 0.0) or plan.live_fut_price

        # 3. Стоп-лосс STOP_MARKET на 100% открытого объёма
        sl_ok = False
        sl_err = ""
        for wt in ("MARK_PRICE", "CONTRACT_PRICE"):
            sl_params: Dict[str, Any] = {
                "symbol": symbol,
                "side": close_side,
                "positionSide": pos_side,
                "type": "STOP_MARKET",
                "quantity": _fmt_qty(filled_qty, plan.qty_precision),
                "stopPrice": _fmt_prec(plan.fut_sl, plan.price_precision),
                "workingType": wt,
            }
            if not is_hedge:
                sl_params["reduceOnly"] = "true"
            try:
                sl_res = _api_request("POST", "/openApi/swap/v2/trade/order", sl_params, signed=True)
                if sl_res.get("code") == 0:
                    sl_ok = True
                    break
                sl_err = str(sl_res)
            except Exception as e:
                sl_err = str(e)

        # 4. Частичные тейки (LIMIT GTC — низкая комиссия и видны прямо на графике BingX)
        tp_reports: List[str] = []
        tps_ok = 0
        # Пересчитываем доли под фактический filled_qty, если был небольшой разброс округления
        tp_slices = split_take_profit_qtys(
            filled_qty,
            plan.tp_slices[0].price if len(plan.tp_slices) >= 1 else avg_price,
            plan.tp_slices[1].price if len(plan.tp_slices) >= 2 else avg_price,
            plan.tp_slices[2].price if len(plan.tp_slices) >= 3 else avg_price,
            plan.qty_precision,
            plan.min_qty,
            plan.min_usdt,
            avg_price,
        ) if len(plan.tp_slices) == 3 and abs(filled_qty - plan.total_qty) > 10 ** (-plan.qty_precision) else plan.tp_slices

        for slc in tp_slices:
            tp_params: Dict[str, Any] = {
                "symbol": symbol,
                "side": close_side,
                "positionSide": pos_side,
                "type": "LIMIT",
                "quantity": _fmt_qty(slc.qty, plan.qty_precision),
                "price": _fmt_prec(slc.price, plan.price_precision),
                "timeInForce": "GTC",
            }
            if not is_hedge:
                tp_params["reduceOnly"] = "true"
            try:
                tr = _api_request("POST", "/openApi/swap/v2/trade/order", tp_params, signed=True)
                if tr.get("code") == 0:
                    tps_ok += 1
                    tp_reports.append(
                        f"  ✅ {slc.label}: <code>{_fmt_prec(slc.price, plan.price_precision)}</code> ({_fmt_qty(slc.qty, plan.qty_precision)})"
                    )
                else:
                    tp_reports.append(f"  ⚠️ {slc.label}: ошибка — <code>{html.escape(str(tr.get('msg', tr)))}</code>")
            except Exception as e:
                tp_reports.append(f"  ⚠️ {slc.label}: ошибка — <code>{html.escape(str(e))}</code>")

        mode_lbl = "🧪 ДЕМО (VST)" if plan.is_test_mode else "💰 РЕАЛ (USDT)"
        sl_line = (
            f"🛑 <b>Стоп-лосс выставлен:</b> <code>{_fmt_prec(plan.fut_sl, plan.price_precision)}</code>"
            if sl_ok
            else f"🚨 <b>ВНИМАНИЕ! СТОП НЕ ВЫСТАВИЛСЯ — ПОСТАВЬТЕ ВРУЧНУЮ ({_fmt_prec(plan.fut_sl, plan.price_precision)})!</b>\n<code>{html.escape(sl_err)}</code>"
        )
        msg = (
            f"🚀 <b>СДЕЛКА ОТКРЫТА НА BINGX ({mode_lbl})!</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"• Пара: <b>{symbol}</b> — <b>{'LONG' if plan.direction == 1 else 'SHORT'}</b>\n"
            f"• Цена входа (факт): <code>{_fmt_prec(avg_price, plan.price_precision)}</code>\n"
            f"• Объём: <code>{_fmt_qty(filled_qty, plan.qty_precision)}</code> (ID: <code>{entry_id}</code>)\n"
            f"• Маржа / плечо: <b>{plan.margin_mode} {plan.leverage}x</b>\n"
            f"{sl_line}\n"
            f"🎯 <b>Тейк-профиты:</b>\n" + "\n".join(tp_reports) + "\n\n"
            f"<i>Трейлинг и перевод в БУ вы ведёте вручную в приложении BingX.</i>"
        )
        return ExecutionResult(ok=True, message_html=msg, entry_order_id=entry_id, sl_ok=sl_ok, tps_ok=tps_ok)
    except Exception as e:
        return ExecutionResult(ok=False, message_html=f"❌ Ошибка при отправке ордера: <code>{html.escape(str(e))}</code>")
    finally:
        _EXEC_LOCK.release()


def format_status_html() -> str:
    if not is_configured():
        return (
            "🔌 <b>СТАТУС BINGX: не подключён</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "Чтобы включить вход по кнопке прямо из сигналов, добавьте в <b>Render → Environment</b>:\n"
            "• <code>BINGX_API_KEY</code>\n"
            "• <code>BINGX_API_SECRET</code>\n"
            "• <code>BINGX_LEVERAGE=20</code> <i>(по умолчанию 20x, реальный счёт USDT)</i>\n\n"
            "<b>Пары BingX:</b> BTC-USDT, ETH-USDT, NCCOGOLD2USD-USDT (самое ликвидное золото)."
        )
    try:
        bal = get_balance()
        pos_mode = get_position_mode()
        positions = get_open_positions()
        eq = float(bal.get("equity", 0) or 0)
        avail = float(bal.get("availableMargin", 0) or 0)
        asset_name = bal.get("asset", "VST" if is_test_mode() else "USDT")
        pos_lines = []
        for p in positions[:10]:
            amt = float(p.get("positionAmt", 0) or 0)
            side = p.get("positionSide", "BOTH")
            pnl = float(p.get("unrealizedProfit", 0) or 0)
            ep = p.get("avgPrice", "?")
            pos_lines.append(f"  • <b>{p.get('symbol')}</b> [{side}] qty <code>{amt}</code> @ <code>{ep}</code> (PnL <b>{pnl:+.2f}</b>)")
        pos_block = "\n".join(pos_lines) if pos_lines else "  <i>Открытых позиций сейчас нет.</i>"
        return (
            f"🔌 <b>СТАТУС BINGX: подключён ✅</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"• Режим: <b>{get_mode_label()}</b>\n"
            f"• Баланс / доступно: <b>{eq:.2f} {asset_name}</b> / <code>{avail:.2f}</code>\n"
            f"• Режим позиций: <b>{pos_mode}</b>\n"
            f"• Маржа / плечо: <b>{get_configured_margin_mode()} {get_configured_leverage()}x</b>\n"
            f"• Пары: <code>BTC-USDT</code>, <code>ETH-USDT</code>, <code>NCCOGOLD2USD-USDT</code>\n\n"
            f"<b>Открытые позиции:</b>\n{pos_block}"
        )
    except Exception as e:
        return f"⚠️ <b>Ошибка связи с BingX ({get_mode_label()}):</b>\n<code>{html.escape(str(e))}</code>"
