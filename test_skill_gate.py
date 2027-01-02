# -*- coding: utf-8 -*-
import base64
import io
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as N
from unittest.mock import patch

import skill_gate as sg

FAKE_SKILL = '''import json, os, sys, time
args = sys.argv[1:]
af = os.environ.get("FAKE_SKILL_ARGS_FILE")
if af:
    with open(af, "w", encoding="utf-8") as f:
        json.dump(args, f)
mode = os.environ.get("FAKE_SKILL_MODE", "ok")
if mode == "sleep":
    time.sleep(5)
if mode == "exit":
    sys.stderr.write("boom")
    sys.exit(3)
if mode == "garbage":
    print("not json")
    sys.exit(0)
print(json.dumps(json.loads(os.environ["FAKE_SKILL_PAYLOAD"])))
'''


def _sig(asset="SOLUSDT", direction=1, entry=100.0, stop=95.0):
    return N(asset=asset, direction=direction, entry_price=entry, stop_loss=stop)


def _payload(symbol="SOL-USDT", side="long", status="triggered", entry=100.0, sl=95.0, target=110.0):
    return {
        "results": [{
            "symbol": symbol,
            "timer": {
                "status": status,
                "side": side,
                "trigger_close": 100.5,
                "plan": {"side": side, "entry": entry, "sl": sl, "target": target,
                         "risk_usd": 10.0, "quantity": 2.0},
            },
            "time_machine": {"status": "ok", "mean_net_R": 0.12},
        }]
    }


class SkillGateTests(unittest.TestCase):
    def setUp(self):
        sg.clear_cache()
        self.tmp = tempfile.TemporaryDirectory()
        self.skill_dir = Path(self.tmp.name) / "day-trader-crypto"
        self.skill_dir.mkdir()
        (self.skill_dir / "crypto.py").write_text(FAKE_SKILL, encoding="utf-8")
        self.args_file = Path(self.tmp.name) / "args.json"

    def tearDown(self):
        sg.clear_cache()
        self.tmp.cleanup()

    def _env(self, payload, mode="ok", **extra):
        env = {
            "DAY_TRADER_CRYPTO_DIR": str(self.skill_dir),
            "FAKE_SKILL_PAYLOAD": json.dumps(payload),
            "FAKE_SKILL_MODE": mode,
            "FAKE_SKILL_ARGS_FILE": str(self.args_file),
            "DAY_TRADER_CRYPTO_CACHE_SEC": "0",
        }
        env.update(extra)
        return patch.dict(os.environ, env, clear=False)

    def test_triggered_fresh_signal_passes_and_maps_cli_args(self):
        with self._env(_payload()):
            res = sg.check_signal(_sig())
        self.assertTrue(res.allowed, res.reason)
        self.assertIn("triggered", res.reason)
        args = json.loads(self.args_file.read_text(encoding="utf-8"))
        self.assertEqual(args, [
            "--symbol", "SOL-USDT", "--side", "long", "--level", "100",
            "--stop", "price:95", "--target-r", "2", "--no-news",
        ])

    def test_short_signal_maps_side_and_passes(self):
        with self._env(_payload(side="short", entry=100.0, sl=105.0, target=90.0)):
            res = sg.check_signal(_sig(direction=-1, entry=100.0, stop=105.0))
        self.assertTrue(res.allowed, res.reason)
        args = json.loads(self.args_file.read_text(encoding="utf-8"))
        self.assertIn("short", args)
        self.assertIn("price:105", args)

    def test_past_trigger_passes_with_valid_plan(self):
        with self._env(_payload(status="past_trigger")):
            res = sg.check_signal(_sig())
        self.assertTrue(res.allowed, res.reason)
        self.assertIn("past_trigger", res.reason)

    def test_past_trigger_with_invalid_plan_is_blocked(self):
        with self._env(_payload(status="past_trigger", sl=96.0)):
            res = sg.check_signal(_sig())
        self.assertFalse(res.allowed)
        self.assertTrue(res.reason.startswith("plan_rejected"), res.reason)

    def test_waiting_expired_forming_pass_without_plan(self):
        for status in ("waiting", "expired", "forming"):
            p = _payload(status=status)
            p["results"][0]["timer"].pop("plan", None)
            p["results"][0]["time_machine"] = {"status": "no_plan"}
            sg.clear_cache()
            with self.subTest(status=status), self._env(p):
                res = sg.check_signal(_sig())
            self.assertTrue(res.allowed, res.reason)
            self.assertIn(f"timer_{status}", res.reason)

    def test_error_or_incomplete_session_is_blocked(self):
        for status in ("incomplete_session", "error", "missing"):
            sg.clear_cache()
            p = _payload(status=status) if status != "missing" else _payload()
            if status == "missing":
                p["results"][0]["timer"].pop("status", None)
            with self.subTest(status=status), self._env(p):
                res = sg.check_signal(_sig())
            self.assertFalse(res.allowed)
            self.assertEqual(res.reason, f"timer_{status}")

    def test_invalid_plan_is_blocked(self):
        cases = [
            _payload(sl=96.0),                      # stop mismatch
            _payload(target=94.0),                  # target below entry for long
            _payload(side="short"),                 # plan side mismatch
        ]
        for payload in cases:
            with self.subTest(payload=payload), self._env(payload):
                res = sg.check_signal(_sig())
            self.assertFalse(res.allowed)
            self.assertTrue(res.reason.startswith(("plan_rejected", "side_mismatch")), res.reason)

    def test_non_crypto_or_non_bingx_asset_is_blocked_without_skill(self):
        sg.clear_cache()
        for asset, entry, stop in (
            ("XAUUSD", 2000.0, 1990.0),
            ("XAGUSD", 25.0, 24.0),
            ("NCCOGOLD2USDUSDT", 3500.0, 3400.0),
            ("USDTUSDT", 1.0, 0.9),
            ("SOLUSDC", 100.0, 95.0),
            ("GOLDUSDT", 100.0, 95.0),
        ):
            with self.subTest(asset=asset), self._env(_payload()):
                res = sg.check_signal(_sig(asset=asset, entry=entry, stop=stop))
            self.assertFalse(res.allowed)
            self.assertTrue(res.reason.startswith("unsupported_asset"), res.reason)

    def test_stop_wrong_side_is_blocked(self):
        with self._env(_payload()):
            res = sg.check_signal(_sig(entry=100.0, stop=101.0))
        self.assertFalse(res.allowed)
        self.assertEqual(res.reason, "stop_on_wrong_side")

    def test_missing_skill_dir_fails_closed(self):
        with patch.dict(os.environ, {"DAY_TRADER_CRYPTO_DIR": str(Path(self.tmp.name) / "nope")}, clear=False):
            res = sg.check_signal(_sig())
        self.assertFalse(res.allowed)
        self.assertEqual(res.reason, "skill_not_found")

    def test_timeout_fails_closed(self):
        with self._env(_payload(), DAY_TRADER_CRYPTO_TIMEOUT="1"), \
             patch.object(sg.subprocess, "run", side_effect=subprocess.TimeoutExpired(cmd="crypto.py", timeout=1)):
            res = sg.check_signal(_sig())
        self.assertFalse(res.allowed)
        self.assertEqual(res.reason, "timeout_1s")

    def test_skill_exit_error_fails_closed(self):
        with self._env(_payload(), mode="exit"):
            res = sg.check_signal(_sig())
        self.assertFalse(res.allowed)
        self.assertTrue(res.reason.startswith("skill_exit_3"), res.reason)

    def test_bad_json_fails_closed(self):
        with self._env(_payload(), mode="garbage"):
            res = sg.check_signal(_sig())
        self.assertFalse(res.allowed)
        self.assertTrue(res.reason.startswith("skill_bad_json"), res.reason)

    def test_negative_net_r_can_be_rejected_by_threshold(self):
        with self._env(_payload(), DAY_TRADER_CRYPTO_MIN_NET_R="0"):
            res = sg.check_signal(_sig())
        self.assertTrue(res.allowed)
        p = _payload()
        p["results"][0]["time_machine"]["mean_net_R"] = -0.05
        sg.clear_cache()
        with self._env(p, DAY_TRADER_CRYPTO_MIN_NET_R="0"):
            res2 = sg.check_signal(_sig())
        self.assertFalse(res2.allowed)
        self.assertTrue(res2.reason.startswith("net_r_below_0"), res2.reason)

    def test_result_is_cached_within_same_five_minute_bucket(self):
        with self._env(_payload(), DAY_TRADER_CRYPTO_CACHE_SEC="60"):
            first = sg.check_signal(_sig(), now=1000.0)
            self.args_file.unlink()
            second = sg.check_signal(_sig(), now=1010.0)
            self.assertTrue(first.allowed and second.allowed)
            self.assertFalse(self.args_file.exists())
            third = sg.check_signal(_sig(), now=1400.0)
            self.assertTrue(third.allowed)
            self.assertTrue(self.args_file.exists())

    def test_bundle_b64_materializes_skill_without_repo_files(self):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tf:
            data = b"print('ok')\n"
            info = tarfile.TarInfo("day-trader-crypto/crypto.py")
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        with patch.dict(os.environ, {"DAY_TRADER_CRYPTO_DIR": "", "DAY_TRADER_CRYPTO_BUNDLE_B64": b64}, clear=False):
            path = sg.resolve_skill_dir()
        self.assertIsNotNone(path)
        try:
            self.assertTrue((path / "crypto.py").is_file())
        finally:
            shutil.rmtree(path, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
