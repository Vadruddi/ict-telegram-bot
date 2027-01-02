# -*- coding: utf-8 -*-
"""
Шлюз сигналов OpenWawes через скилл day-trader-crypto.

Каждый сигнал бота перед отправкой в Telegram детерминированно проверяется
установленным скиллом day-trader-crypto (BingX USDT perpetual, только публичные
данные, без ордеров). Скилл должен отработать без ошибок и вернуть результат по
нужному символу и стороне; если у таймера скилла есть план (triggered /
past_trigger), план проверяется (стоп/цель/объём). Статусы таймера waiting /
expired / forming не блокируют сигнал: ORB-таймер скилла — отдельная стратегия,
и входы волнового бота не обязаны совпадать с его пробоями. Любая ошибка,
таймаут, невалидный JSON, incomplete_session или отсутствие скилла — fail-closed
(сигнал не отправляется).

Расположение скилла:
  DAY_TRADER_CRYPTO_DIR        — путь к папке со crypto.py (приоритет);
  DAY_TRADER_CRYPTO_BUNDLE_B64 — base64(gzip(tar)) скилла для облака без диска;
  иначе ~/.agents/skills/day-trader-crypto.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import math
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

DEFAULT_SKILL_SUBDIR = (".agents", "skills", "day-trader-crypto")
DEFAULT_TARGET_R = 2.0


@dataclass(frozen=True)
class GateResult:
    allowed: bool
    reason: str


_CACHE: Dict[Tuple[Any, ...], Tuple[float, GateResult]] = {}
_CACHE_LOCK = threading.Lock()
_DIR_LOCK = threading.Lock()


def clear_cache() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        val = float(raw.replace(",", "."))
    except ValueError:
        return default
    return val if math.isfinite(val) else default


def _materialize_bundle(b64: str) -> Path:
    """Распаковать скилл из env-бандла в кэш-папку (без файлов скилла в репозитории)."""
    raw = base64.b64decode(b64.encode("ascii"), validate=True)
    digest = hashlib.sha256(raw).hexdigest()[:12]
    target = Path(tempfile.gettempdir()) / f"day-trader-crypto-{digest}"
    with _DIR_LOCK:
        if (target / "crypto.py").is_file():
            return target
        tmp = Path(tempfile.mkdtemp(prefix="dtc-skill-"))
        try:
            with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tf:
                members = tf.getmembers()
                for m in members:
                    name = m.name.replace("\\", "/")
                    if name.startswith("/") or ".." in name.split("/"):
                        raise ValueError("unsafe bundle member")
                    if not (m.isfile() or m.isdir()):
                        raise ValueError("unsupported bundle member")
                tf.extractall(tmp, filter="data")
            src = tmp / "day-trader-crypto"
            if not (src / "crypto.py").is_file():
                raise ValueError("bundle has no day-trader-crypto/crypto.py")
            os.replace(src, target) if not target.exists() else None
            if not (target / "crypto.py").is_file():
                raise ValueError("bundle not materialized")
            return target
        finally:
            for p in tmp.rglob("*"):
                try:
                    p.unlink()
                except OSError:
                    pass
            try:
                tmp.rmdir()
            except OSError:
                pass


def resolve_skill_dir() -> Optional[Path]:
    explicit = os.environ.get("DAY_TRADER_CRYPTO_DIR", "").strip()
    if explicit:
        p = Path(explicit)
        return p if (p / "crypto.py").is_file() else None
    b64 = os.environ.get("DAY_TRADER_CRYPTO_BUNDLE_B64", "").strip()
    if b64:
        try:
            p = _materialize_bundle(b64)
            return p if (p / "crypto.py").is_file() else None
        except Exception:
            return None
    p = Path.home().joinpath(*DEFAULT_SKILL_SUBDIR)
    return p if (p / "crypto.py").is_file() else None


def _symbol_from_asset(asset: Any) -> Optional[str]:
    raw = str(asset or "").strip().upper()
    if raw.endswith("-USDT"):
        raw = raw[:-5] + "USDT"
    if not raw.endswith("USDT") or len(raw) <= 4:
        return None
    base = raw[:-4]
    if not re.fullmatch(r"[A-Z0-9]{2,12}", base):
        return None
    from data_feed import is_crypto_base
    if not is_crypto_base(base):
        return None
    return f"{base}-USDT"


def _fmt_num(value: float) -> str:
    return format(float(value), ".12g")


def _plan_valid(plan: Any, side: str, stop: float) -> bool:
    if not isinstance(plan, dict):
        return False
    if plan.get("side") != side:
        return False
    try:
        entry = float(plan["entry"])
        sl = float(plan["sl"])
        target = float(plan["target"])
        risk = float(plan["risk_usd"])
        qty = float(plan["quantity"])
    except (KeyError, TypeError, ValueError):
        return False
    if not all(math.isfinite(x) for x in (entry, sl, target, risk, qty)):
        return False
    if entry <= 0 or sl <= 0 or target <= 0 or risk <= 0 or qty <= 0:
        return False
    if abs(sl - float(stop)) > max(1e-9, abs(float(stop)) * 1e-6):
        return False
    if side == "long":
        return sl < entry < target
    return sl > entry > target


def _parse_result(payload: Any, symbol: str, side: str, stop: float) -> GateResult:
    if not isinstance(payload, dict):
        return GateResult(False, "skill_bad_json")
    results = payload.get("results")
    if not isinstance(results, list) or not results:
        return GateResult(False, "skill_no_results")
    res = results[0]
    if not isinstance(res, dict):
        return GateResult(False, "skill_bad_result")
    if res.get("symbol") != symbol:
        return GateResult(False, f"skill_symbol_mismatch:{res.get('symbol')}")
    timer = res.get("timer") if isinstance(res.get("timer"), dict) else {}
    status = str(timer.get("status") or "missing")
    if status in ("error", "incomplete_session", "missing"):
        return GateResult(False, f"timer_{status}")
    if timer.get("side") != side:
        return GateResult(False, f"side_mismatch:{timer.get('side')}")
    plan = timer.get("plan")
    if status in ("triggered", "past_trigger"):
        if not _plan_valid(plan, side, stop):
            err = timer.get("plan_error") or "invalid_plan"
            return GateResult(False, f"plan_rejected:{err}")
        trigger = timer.get("trigger_close")
        detail = (
            f"{status}:{side}@{trigger} "
            f"plan={float(plan['entry']):g}/{float(plan['sl']):g}/{float(plan['target']):g}"
        )
    elif status in ("waiting", "expired", "forming"):
        # Таймер скилла — отдельная ORB-стратегия: уровень входа бота ещё не
        # пробит закрытием 5м бара (или пробит вне сессии). Это не повод
        # отклонять сигнал волнового бота; если план всё же есть — проверяем.
        if plan is not None and not _plan_valid(plan, side, stop):
            err = timer.get("plan_error") or "invalid_plan"
            return GateResult(False, f"plan_rejected:{err}")
        detail = f"timer_{status}:{side} (сигнал Нили пропущен, ORB-таймер скилла не требовался)"
    else:
        return GateResult(False, f"timer_{status}")
    tm = res.get("time_machine") if isinstance(res.get("time_machine"), dict) else {}
    net_r = tm.get("mean_net_R") if tm.get("status") == "ok" else None
    min_net = os.environ.get("DAY_TRADER_CRYPTO_MIN_NET_R", "").strip()
    if min_net and isinstance(net_r, (int, float)) and math.isfinite(float(net_r)):
        try:
            threshold = float(min_net.replace(",", "."))
        except ValueError:
            threshold = None
        if threshold is not None and float(net_r) < threshold:
            return GateResult(False, f"net_r_below_{threshold:g}:{float(net_r):.3f}")
    return GateResult(True, detail)


def _run_skill(skill_dir: Path, symbol: str, side: str, entry: float, stop: float, timeout: float) -> GateResult:
    script = skill_dir / "crypto.py"
    python = os.environ.get("DAY_TRADER_CRYPTO_PYTHON", "").strip() or sys.executable
    cmd = [
        python,
        str(script),
        "--symbol", symbol,
        "--side", side,
        "--level", _fmt_num(entry),
        "--stop", f"price:{_fmt_num(stop)}",
        "--target-r", _fmt_num(DEFAULT_TARGET_R),
        "--no-news",
    ]
    kwargs: Dict[str, Any] = {}
    if os.name == "nt":
        kwargs["creationflags"] = int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(skill_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            **kwargs,
        )
    except subprocess.TimeoutExpired:
        return GateResult(False, f"timeout_{timeout:g}s")
    except Exception as exc:
        return GateResult(False, f"skill_unavailable:{str(exc)[:160]}")
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().replace("\n", " ")[-160:]
        return GateResult(False, f"skill_exit_{proc.returncode}:{tail}")
    try:
        payload = json.loads(proc.stdout)
    except Exception as exc:
        return GateResult(False, f"skill_bad_json:{str(exc)[:120]}")
    return _parse_result(payload, symbol, side, stop)


def _validate_signal(sig: Any) -> Tuple[Optional[str], Optional[str], Optional[float], Optional[float], str]:
    asset = getattr(sig, "asset", "")
    symbol = _symbol_from_asset(asset)
    if not symbol:
        return None, None, None, None, f"unsupported_asset:{asset}"
    direction = getattr(sig, "direction", 0)
    if direction == 1:
        side = "long"
    elif direction == -1:
        side = "short"
    else:
        return None, None, None, None, f"unsupported_direction:{direction}"
    try:
        entry = float(getattr(sig, "entry_price"))
        stop = float(getattr(sig, "stop_loss"))
    except (TypeError, ValueError):
        return None, None, None, None, "bad_levels"
    if not (math.isfinite(entry) and math.isfinite(stop) and entry > 0 and stop > 0):
        return None, None, None, None, "bad_levels"
    if (side == "long" and stop >= entry) or (side == "short" and stop <= entry):
        return None, None, None, None, "stop_on_wrong_side"
    return symbol, side, entry, stop, ""


def check_signal(sig: Any, now: Optional[float] = None) -> GateResult:
    """Пропустить сигнал OpenWawes через day-trader-crypto. Fail-closed при любой ошибке."""
    symbol, side, entry, stop, err = _validate_signal(sig)
    if err:
        return GateResult(False, err)
    assert symbol is not None and side is not None and entry is not None and stop is not None

    ts = time.time() if now is None else float(now)
    bucket = int(ts // 300)
    key = (symbol, side, round(entry, 10), round(stop, 10), bucket)
    ttl = max(0.0, _env_float("DAY_TRADER_CRYPTO_CACHE_SEC", 45.0))
    if ttl > 0:
        with _CACHE_LOCK:
            cached = _CACHE.get(key)
        if cached is not None and cached[0] >= ts:
            return cached[1]

    skill_dir = resolve_skill_dir()
    if skill_dir is None:
        result = GateResult(False, "skill_not_found")
    else:
        timeout = max(1.0, _env_float("DAY_TRADER_CRYPTO_TIMEOUT", 45.0))
        try:
            result = _run_skill(skill_dir, symbol, side, entry, stop, timeout)
        except Exception as exc:
            result = GateResult(False, f"gate_error:{str(exc)[:160]}")

    if ttl > 0:
        with _CACHE_LOCK:
            # чистим устаревшие записи, чтобы кэш не рос бесконечно
            expired = [k for k, v in _CACHE.items() if v[0] < time.time() - max(ttl, 300.0)]
            for k in expired:
                _CACHE.pop(k, None)
            _CACHE[key] = (time.time() + ttl, result)
    return result
