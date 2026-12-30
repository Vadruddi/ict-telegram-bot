# -*- coding: utf-8 -*-
"""
Модуль загрузки синхронизированных котировок для ICT-бота:
- Основные сигнальные активы: Золото (XAUUSD) и Биткоин (BTC-USDT).
- Коррелирующие активы для ICT SMT Divergence: Серебро (XAGUSD) и Эфир (ETH-USDT).
Таймфреймы ICT Top-Down: D1, H4, H1, M15, M5, M1.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import requests

from config import load_settings


@dataclass
class Bar:
    timestamp: int      # Unix секунды начала бара
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0


@dataclass
class ICTAssetData:
    asset: str                      # "XAUUSD" или "BTCUSDT"
    display_name: str
    source_label: str
    last_price: float
    bars_d1: List[Bar]
    bars_288m: List[Bar]            # Фирменный 1/5 суток Гленна Нили (17280 сек)
    bars_h4: List[Bar]
    bars_h1: List[Bar]
    bars_m15: List[Bar]
    bars_m5: List[Bar]
    bars_m1: List[Bar]
    # Коррелирующий актив для расчёта SMT Divergence (XAGUSD для Золота, ETHUSDT для BTC)
    smt_asset: str
    smt_display_name: str
    smt_last_price: float
    smt_bars_h1: List[Bar]
    smt_bars_m15: List[Bar]
    fetched_at: float
    futures_price: Optional[float] = None
    futures_source_label: str = ""


_SESSION = requests.Session()
_SESSION.headers.update({"User-Agent": "ICTSignalBot/1.0"})


def aggregate_bars(bars: List[Bar], period_sec: int) -> List[Bar]:
    if not bars:
        return []
    sorted_bars = sorted(bars, key=lambda b: b.timestamp)
    buckets: Dict[int, List[Bar]] = {}
    for b in sorted_bars:
        bts = (b.timestamp // period_sec) * period_sec
        buckets.setdefault(bts, []).append(b)
    out: List[Bar] = []
    for ts in sorted(buckets.keys()):
        grp = buckets[ts]
        out.append(
            Bar(
                timestamp=ts,
                open=grp[0].open,
                high=max(x.high for x in grp),
                low=min(x.low for x in grp),
                close=grp[-1].close,
                volume=sum(x.volume for x in grp),
            )
        )
    return out


# =====================================================================
# SPOT CRYPTO (BTC-USDT + ETH-USDT)
# =====================================================================

def _fetch_bingx_spot(symbol: str, interval: str, limit: int = 300) -> List[Bar]:
    url = "https://open-api.bingx.com/openApi/spot/v1/market/kline"
    r = _SESSION.get(url, params={"symbol": symbol, "interval": interval, "limit": limit}, timeout=12)
    r.raise_for_status()
    payload = r.json()
    if payload.get("code") != 0 or not payload.get("data"):
        raise RuntimeError(f"BingX Spot {symbol} error: {payload}")
    bars = [
        Bar(
            timestamp=int(row[0]) // 1000,
            open=float(row[1]),
            high=float(row[2]),
            low=float(row[3]),
            close=float(row[4]),
            volume=float(row[5]),
        )
        for row in payload["data"]
    ]
    bars.sort(key=lambda b: b.timestamp)
    return bars


def _fetch_binance_spot(symbol: str, interval: str, limit: int = 300) -> List[Bar]:
    url = "https://api.binance.com/api/v3/klines"
    r = _SESSION.get(url, params={"symbol": symbol, "interval": interval, "limit": limit}, timeout=12)
    r.raise_for_status()
    bars = [
        Bar(
            timestamp=int(row[0]) // 1000,
            open=float(row[1]),
            high=float(row[2]),
            low=float(row[3]),
            close=float(row[4]),
            volume=float(row[5]),
        )
        for row in r.json()
    ]
    bars.sort(key=lambda b: b.timestamp)
    return bars


def _fetch_crypto_futures_price(bingx_symbol: str, binance_symbol: str) -> Tuple[Optional[float], str]:
    """Текущая цена бессрочного фьючерса для расчёта стоп-лосса на фьючах (анализ остаётся на споте)."""
    try:
        r = _SESSION.get(
            "https://open-api.bingx.com/openApi/swap/v2/quote/price",
            params={"symbol": bingx_symbol},
            timeout=8,
        )
        r.raise_for_status()
        payload = r.json()
        if payload.get("code") == 0 and payload.get("data") and payload["data"].get("price") is not None:
            return float(payload["data"]["price"]), "BingX фьючерс"
    except Exception:
        pass
    try:
        r = _SESSION.get(
            "https://fapi.binance.com/fapi/v1/ticker/price",
            params={"symbol": binance_symbol},
            timeout=8,
        )
        r.raise_for_status()
        data = r.json()
        if data.get("price") is not None:
            return float(data["price"]), "Binance фьючерс"
    except Exception:
        pass
    return None, ""


def fetch_btc_with_eth_smt() -> ICTAssetData:
    cfg = load_settings()
    btc_sym = cfg.get("btc_spot_symbol", "BTC-USDT")
    eth_sym = cfg.get("eth_spot_symbol", "ETH-USDT")
    try:
        d1 = _fetch_bingx_spot(btc_sym, "1d", 160)
        h4 = _fetch_bingx_spot(btc_sym, "4h", 200)
        h1 = _fetch_bingx_spot(btc_sym, "1h", 500)
        m15 = _fetch_bingx_spot(btc_sym, "15m", 500)
        m5 = _fetch_bingx_spot(btc_sym, "5m", 500)
        m1 = _fetch_bingx_spot(btc_sym, "1m", 500)
        eth_h1 = _fetch_bingx_spot(eth_sym, "1h", 200)
        eth_m15 = _fetch_bingx_spot(eth_sym, "15m", 240)
        source = f"BingX Spot ({btc_sym} + SMT {eth_sym})"
    except Exception:
        d1 = _fetch_binance_spot("BTCUSDT", "1d", 160)
        h4 = _fetch_binance_spot("BTCUSDT", "4h", 200)
        h1 = _fetch_binance_spot("BTCUSDT", "1h", 500)
        m15 = _fetch_binance_spot("BTCUSDT", "15m", 500)
        m5 = _fetch_binance_spot("BTCUSDT", "5m", 500)
        m1 = _fetch_binance_spot("BTCUSDT", "1m", 500)
        eth_h1 = _fetch_binance_spot("ETHUSDT", "1h", 200)
        eth_m15 = _fetch_binance_spot("ETHUSDT", "15m", 240)
        source = "Spot Reserve (BTCUSDT + SMT ETHUSDT)"

    fut_price, fut_src = _fetch_crypto_futures_price(btc_sym, "BTCUSDT")

    comb288: Dict[int, Bar] = {b.timestamp: b for b in aggregate_bars(h1, 17280)}
    m15_288 = aggregate_bars(m15, 17280)
    # Пропускаем самый первый (неполный на стыке) бакет из m15, чтобы не затереть полный бар из H1
    for b in m15_288[1:]:
        comb288[b.timestamp] = b
    b288 = [comb288[k] for k in sorted(comb288.keys())]

    last_p = m1[-1].close if m1 else m15[-1].close
    eth_last = eth_m15[-1].close if eth_m15 else (eth_h1[-1].close if eth_h1 else 0.0)
    return ICTAssetData(
        asset="BTCUSDT",
        display_name="Биткоин (BTC-USDT)",
        source_label=source,
        last_price=round(last_p, 1),
        bars_d1=d1,
        bars_288m=b288,
        bars_h4=h4,
        bars_h1=h1,
        bars_m15=m15,
        bars_m5=m5,
        bars_m1=m1,
        smt_asset="ETHUSDT",
        smt_display_name="Эфир (ETH-USDT)",
        smt_last_price=round(eth_last, 2),
        smt_bars_h1=eth_h1,
        smt_bars_m15=eth_m15,
        fetched_at=time.time(),
        futures_price=round(fut_price, 1) if fut_price is not None else None,
        futures_source_label=fut_src,
    )


def fetch_eth_with_btc_smt() -> ICTAssetData:
    cfg = load_settings()
    eth_sym = cfg.get("eth_spot_symbol", "ETH-USDT")
    btc_sym = cfg.get("btc_spot_symbol", "BTC-USDT")
    try:
        d1 = _fetch_bingx_spot(eth_sym, "1d", 160)
        h4 = _fetch_bingx_spot(eth_sym, "4h", 200)
        h1 = _fetch_bingx_spot(eth_sym, "1h", 500)
        m15 = _fetch_bingx_spot(eth_sym, "15m", 500)
        m5 = _fetch_bingx_spot(eth_sym, "5m", 500)
        m1 = _fetch_bingx_spot(eth_sym, "1m", 500)
        btc_h1 = _fetch_bingx_spot(btc_sym, "1h", 200)
        btc_m15 = _fetch_bingx_spot(btc_sym, "15m", 240)
        source = f"BingX Spot ({eth_sym} + SMT {btc_sym})"
    except Exception:
        d1 = _fetch_binance_spot("ETHUSDT", "1d", 160)
        h4 = _fetch_binance_spot("ETHUSDT", "4h", 200)
        h1 = _fetch_binance_spot("ETHUSDT", "1h", 500)
        m15 = _fetch_binance_spot("ETHUSDT", "15m", 500)
        m5 = _fetch_binance_spot("ETHUSDT", "5m", 500)
        m1 = _fetch_binance_spot("ETHUSDT", "1m", 500)
        btc_h1 = _fetch_binance_spot("BTCUSDT", "1h", 200)
        btc_m15 = _fetch_binance_spot("BTCUSDT", "15m", 240)
        source = "Spot Reserve (ETHUSDT + SMT BTCUSDT)"

    fut_price, fut_src = _fetch_crypto_futures_price(eth_sym, "ETHUSDT")

    comb288: Dict[int, Bar] = {b.timestamp: b for b in aggregate_bars(h1, 17280)}
    m15_288 = aggregate_bars(m15, 17280)
    for b in m15_288[1:]:
        comb288[b.timestamp] = b
    b288 = [comb288[k] for k in sorted(comb288.keys())]

    last_p = m1[-1].close if m1 else m15[-1].close
    btc_last = btc_m15[-1].close if btc_m15 else (btc_h1[-1].close if btc_h1 else 0.0)
    return ICTAssetData(
        asset="ETHUSDT",
        display_name="Эфир (ETH-USDT)",
        source_label=source,
        last_price=round(last_p, 2),
        bars_d1=d1,
        bars_288m=b288,
        bars_h4=h4,
        bars_h1=h1,
        bars_m15=m15,
        bars_m5=m5,
        bars_m1=m1,
        smt_asset="BTCUSDT",
        smt_display_name="Биткоин (BTC-USDT)",
        smt_last_price=round(btc_last, 1),
        smt_bars_h1=btc_h1,
        smt_bars_m15=btc_m15,
        fetched_at=time.time(),
        futures_price=round(fut_price, 2) if fut_price is not None else None,
        futures_source_label=fut_src,
    )


# =====================================================================
# ТОП-30 МОНЕТ ПО ОБЪЁМУ ЗА 24Ч (Binance Spot, резерв — BingX Spot)
# =====================================================================

_EXCLUDED_TOP_BASES = {
    "USDT", "USDC", "BUSD", "TUSD", "FDUSD", "DAI", "USDP", "USDD", "PYUSD", "RLUSD",
    "USD1", "XUSD", "FRAX", "USDE", "USDS", "GHO", "EUR", "EURC", "EURI", "AEUR",
    "GBP", "AUD", "TRY", "BRL", "ARS", "USD", "UST", "USTC", "XAUT", "PAXG",
}


def fetch_top_volume_assets(limit: int = 30) -> List[Tuple[str, str, float]]:
    """Топ USDT-монет по обороту за 24 часа: [(asset, display_name, quote_volume_usd), ...]."""
    best: Dict[str, float] = {}
    try:
        r = _SESSION.get("https://api.binance.com/api/v3/ticker/24hr", timeout=15)
        r.raise_for_status()
        for item in r.json():
            sym = str(item.get("symbol") or "").upper()
            if not sym.endswith("USDT") or len(sym) <= 4:
                continue
            base = sym[:-4]
            if not (2 <= len(base) <= 12) or not base.isalnum() or base in _EXCLUDED_TOP_BASES:
                continue
            try:
                qv = float(item.get("quoteVolume") or 0.0)
            except (TypeError, ValueError):
                continue
            if qv > 0:
                best[base] = max(best.get(base, 0.0), qv)
    except Exception:
        best = {}
    if not best:
        try:
            r = _SESSION.get("https://open-api.bingx.com/openApi/spot/v1/ticker/24hr", timeout=15)
            r.raise_for_status()
            payload = r.json()
            for item in payload.get("data") or []:
                sym = str(item.get("symbol") or "").upper()
                if not sym.endswith("-USDT") or len(sym) <= 5:
                    continue
                base = sym[:-5]
                if not (2 <= len(base) <= 12) or not base.isalnum() or base in _EXCLUDED_TOP_BASES:
                    continue
                try:
                    qv = float(item.get("quoteVolume") or 0.0)
                except (TypeError, ValueError):
                    continue
                if qv > 0:
                    best[base] = max(best.get(base, 0.0), qv)
        except Exception:
            best = {}
    ranked = sorted(best.items(), key=lambda kv: kv[1], reverse=True)[: max(1, int(limit))]
    return [(f"{base}USDT", f"{base} (USDT)", qv) for base, qv in ranked]


# =====================================================================
# ЛЮБАЯ МОНЕТА ПО ТИКЕРУ (BingX Spot, резерв — Binance Spot)
# =====================================================================

def normalize_coin_query(query: str) -> Tuple[str, str, str]:
    """'sol', 'SOLUSDT', 'SOL-USDT', 'SOL/USDT' -> ('SOL', 'SOL-USDT', 'SOLUSDT')."""
    raw = "".join(ch for ch in str(query or "").upper() if ch.isalnum())
    if raw.endswith("USDT") and len(raw) > 4:
        raw = raw[:-4]
    if not (2 <= len(raw) <= 12) or not raw.isalnum():
        raise ValueError("Введите тикер монеты (2–12 символов), например: SOL, DOGE, XRP")
    return raw, f"{raw}-USDT", f"{raw}USDT"


def fetch_crypto_last_price(query: str) -> Optional[float]:
    """Быстрая последняя цена спота по тикеру (BingX Spot, резерв Binance Spot)."""
    try:
        _raw, bx_sym, bn_sym = normalize_coin_query(query)
    except ValueError:
        return None
    try:
        bars = _fetch_bingx_spot(bx_sym, "1m", 2)
        if bars:
            return float(bars[-1].close)
    except Exception:
        pass
    try:
        bars = _fetch_binance_spot(bn_sym, "1m", 2)
        if bars:
            return float(bars[-1].close)
    except Exception:
        pass
    return None


def fetch_crypto_asset(query: str) -> ICTAssetData:
    """Синхронизированные котировки любой USDT-монеты по тикеру; SMT — BTC (для BTC — ETH)."""
    base, bx_sym, bn_sym = normalize_coin_query(query)
    try:
        d1 = _fetch_bingx_spot(bx_sym, "1d", 160)
        h4 = _fetch_bingx_spot(bx_sym, "4h", 200)
        h1 = _fetch_bingx_spot(bx_sym, "1h", 500)
        m15 = _fetch_bingx_spot(bx_sym, "15m", 500)
        m5 = _fetch_bingx_spot(bx_sym, "5m", 500)
        m1 = _fetch_bingx_spot(bx_sym, "1m", 500)
        source = f"BingX Spot ({bx_sym})"
    except Exception:
        try:
            d1 = _fetch_binance_spot(bn_sym, "1d", 160)
            h4 = _fetch_binance_spot(bn_sym, "4h", 200)
            h1 = _fetch_binance_spot(bn_sym, "1h", 500)
            m15 = _fetch_binance_spot(bn_sym, "15m", 500)
            m5 = _fetch_binance_spot(bn_sym, "5m", 500)
            m1 = _fetch_binance_spot(bn_sym, "1m", 500)
            source = f"Binance Spot ({bn_sym})"
        except Exception as e:
            raise RuntimeError(f"Монета {base} не найдена на BingX и Binance") from e

    fut_price, fut_src = _fetch_crypto_futures_price(bx_sym, bn_sym)

    comb288: Dict[int, Bar] = {b.timestamp: b for b in aggregate_bars(h1, 17280)}
    for b in aggregate_bars(m15, 17280)[1:]:
        comb288[b.timestamp] = b
    b288 = [comb288[k] for k in sorted(comb288.keys())]

    smt_base = "ETH" if base == "BTC" else "BTC"
    try:
        smt_h1 = _fetch_bingx_spot(f"{smt_base}-USDT", "1h", 200)
        smt_m15 = _fetch_bingx_spot(f"{smt_base}-USDT", "15m", 240)
    except Exception:
        try:
            smt_h1 = _fetch_binance_spot(f"{smt_base}USDT", "1h", 200)
            smt_m15 = _fetch_binance_spot(f"{smt_base}USDT", "15m", 240)
        except Exception:
            smt_h1, smt_m15 = [], []

    last_p = m1[-1].close if m1 else (m15[-1].close if m15 else h1[-1].close)
    smt_last = smt_m15[-1].close if smt_m15 else (smt_h1[-1].close if smt_h1 else 0.0)
    smt_name = "Биткоин (BTC-USDT)" if smt_base == "BTC" else "Эфир (ETH-USDT)"
    return ICTAssetData(
        asset=bn_sym,
        display_name=f"{base} (USDT)",
        source_label=source,
        last_price=round(last_p, 8),
        bars_d1=d1,
        bars_288m=b288,
        bars_h4=h4,
        bars_h1=h1,
        bars_m15=m15,
        bars_m5=m5,
        bars_m1=m1,
        smt_asset=f"{smt_base}USDT",
        smt_display_name=smt_name,
        smt_last_price=round(smt_last, 8),
        smt_bars_h1=smt_h1,
        smt_bars_m15=smt_m15,
        fetched_at=time.time(),
        futures_price=round(fut_price, 8) if fut_price is not None else None,
        futures_source_label=fut_src,
    )


# =====================================================================
# METALS (GOLD XAUUSD + SILVER XAGUSD)
# =====================================================================

def _fetch_swissquote_mid(instrument: str) -> Optional[float]:
    try:
        r = _SESSION.get(
            f"https://forex-data-feed.swissquote.com/public-quotes/bboquotes/instrument/{instrument}",
            timeout=8,
        )
        r.raise_for_status()
        arr = r.json()
        p = arr[0]["spreadProfilePrices"][0]
        return (float(p["bid"]) + float(p["ask"])) / 2.0
    except Exception:
        return None


def _fetch_bingx_swap(symbol: str, interval: str, limit: int = 300) -> List[Bar]:
    url = "https://open-api.bingx.com/openApi/swap/v3/quote/klines"
    r = _SESSION.get(url, params={"symbol": symbol, "interval": interval, "limit": limit}, timeout=12)
    r.raise_for_status()
    payload = r.json()
    if payload.get("code") != 0 or not payload.get("data"):
        raise RuntimeError(f"BingX Swap {symbol} error: {payload}")
    bars = [
        Bar(
            timestamp=int(row["time"]) // 1000,
            open=float(row["open"]),
            high=float(row["high"]),
            low=float(row["low"]),
            close=float(row["close"]),
            volume=float(row.get("volume", 0.0)),
        )
        for row in payload["data"]
    ]
    bars.sort(key=lambda b: b.timestamp)
    return bars


def _fetch_gate_swap(contract: str, interval: str, limit: int = 300) -> List[Bar]:
    url = "https://api.gateio.ws/api/v4/futures/usdt/candlesticks"
    r = _SESSION.get(url, params={"contract": contract, "interval": interval, "limit": limit}, timeout=12)
    r.raise_for_status()
    bars = [
        Bar(
            timestamp=int(row["t"]),
            open=float(row["o"]),
            high=float(row["h"]),
            low=float(row["l"]),
            close=float(row["c"]),
            volume=float(row.get("v", 0.0)),
        )
        for row in r.json()
    ]
    bars.sort(key=lambda b: b.timestamp)
    return bars


def _shift_bars(bars: List[Bar], delta: float, decimals: int = 2) -> List[Bar]:
    if abs(delta) < 1e-6:
        return bars
    return [
        Bar(
            timestamp=b.timestamp,
            open=round(b.open + delta, decimals),
            high=round(b.high + delta, decimals),
            low=round(b.low + delta, decimals),
            close=round(b.close + delta, decimals),
            volume=b.volume,
        )
        for b in bars
    ]


def fetch_gold_with_silver_smt() -> ICTAssetData:
    cfg = load_settings()
    used_bingx_gold = False
    try:
        d1 = _fetch_bingx_swap("NCCOGOLD2USD-USDT", "1d", 160)
        h4 = _fetch_bingx_swap("NCCOGOLD2USD-USDT", "4h", 200)
        h1 = _fetch_bingx_swap("NCCOGOLD2USD-USDT", "1h", 500)
        m15 = _fetch_bingx_swap("NCCOGOLD2USD-USDT", "15m", 500)
        m5 = _fetch_bingx_swap("NCCOGOLD2USD-USDT", "5m", 500)
        m1 = _fetch_bingx_swap("NCCOGOLD2USD-USDT", "1m", 500)
        source = "Forex Spot XAUUSD"
        used_bingx_gold = True
    except Exception:
        d1 = _fetch_gate_swap("XAU_USDT", "1d", 160)
        h4 = _fetch_gate_swap("XAU_USDT", "4h", 200)
        h1 = _fetch_gate_swap("XAU_USDT", "1h", 500)
        m15 = _fetch_gate_swap("XAU_USDT", "15m", 500)
        m5 = _fetch_gate_swap("XAU_USDT", "5m", 500)
        m1 = _fetch_gate_swap("XAU_USDT", "1m", 500)
        source = "Spot XAUUSD Reserve"

    # Живая цена бессрочного фьючерса золота на BingX (NCCOGOLD2USD-USDT) для фьючерсного стопа и ордеров
    raw_last = m1[-1].close if m1 else m15[-1].close
    gold_fut_price: Optional[float] = None
    gold_fut_src = ""
    try:
        r_g = _SESSION.get(
            "https://open-api.bingx.com/openApi/swap/v2/quote/price",
            params={"symbol": "NCCOGOLD2USD-USDT"},
            timeout=8,
        )
        r_g.raise_for_status()
        pg = r_g.json()
        if pg.get("code") == 0 and pg.get("data") and pg["data"].get("price") is not None:
            gold_fut_price = round(float(pg["data"]["price"]), 2)
            gold_fut_src = "BingX фьючерс"
    except Exception:
        pass
    if gold_fut_price is None and used_bingx_gold and raw_last > 0:
        gold_fut_price = round(raw_last, 2)
        gold_fut_src = "BingX фьючерс"

    # Калибровка Золота к межбанку Swissquote + ручной сдвиг брокера
    delta = 0.0
    if cfg.get("use_swissquote_spot_calibration", True):
        sq_gold = _fetch_swissquote_mid("XAU/USD")
        if sq_gold is not None and abs(sq_gold - raw_last) < 80.0:
            delta += sq_gold - raw_last
            source = "Forex Spot XAUUSD (Interbank + SMT XAG)"
    delta += float(cfg.get("gold_broker_offset_usd", 0.0))
    if abs(delta) >= 0.01:
        d1 = _shift_bars(d1, delta, 2)
        h4 = _shift_bars(h4, delta, 2)
        h1 = _shift_bars(h1, delta, 2)
        m15 = _shift_bars(m15, delta, 2)
        m5 = _shift_bars(m5, delta, 2)
        m1 = _shift_bars(m1, delta, 2)

    # Коррелирующий актив Серебро (XAGUSD) для SMT Divergence
    try:
        xag_h1 = _fetch_bingx_swap("NCCOXAG2USD-USDT", "1h", 200)
        xag_m15 = _fetch_bingx_swap("NCCOXAG2USD-USDT", "15m", 240)
    except Exception:
        try:
            xag_h1 = _fetch_gate_swap("XAG_USDT", "1h", 200)
            xag_m15 = _fetch_gate_swap("XAG_USDT", "15m", 240)
        except Exception:
            xag_h1, xag_m15 = [], []

    if xag_m15 and cfg.get("use_swissquote_spot_calibration", True):
        sq_silver = _fetch_swissquote_mid("XAG/USD")
        if sq_silver is not None and abs(sq_silver - xag_m15[-1].close) < 5.0:
            sd = sq_silver - xag_m15[-1].close
            xag_h1 = _shift_bars(xag_h1, sd, 3)
            xag_m15 = _shift_bars(xag_m15, sd, 3)

    comb288: Dict[int, Bar] = {b.timestamp: b for b in aggregate_bars(h1, 17280)}
    m15_288 = aggregate_bars(m15, 17280)
    # Пропускаем самый первый (неполный на стыке) бакет из m15, чтобы не затереть полный бар из H1
    for b in m15_288[1:]:
        comb288[b.timestamp] = b
    b288 = [comb288[k] for k in sorted(comb288.keys())]

    last_p = m1[-1].close if m1 else m15[-1].close
    xag_last = xag_m15[-1].close if xag_m15 else (xag_h1[-1].close if xag_h1 else 0.0)
    return ICTAssetData(
        asset="XAUUSD",
        display_name="Золото (XAUUSD Spot)",
        source_label=source,
        last_price=round(last_p, 2),
        bars_d1=d1,
        bars_288m=b288,
        bars_h4=h4,
        bars_h1=h1,
        bars_m15=m15,
        bars_m5=m5,
        bars_m1=m1,
        smt_asset="XAGUSD",
        smt_display_name="Серебро (XAGUSD)",
        smt_last_price=round(xag_last, 3),
        smt_bars_h1=xag_h1,
        smt_bars_m15=xag_m15,
        fetched_at=time.time(),
        futures_price=gold_fut_price,
        futures_source_label=gold_fut_src,
    )
