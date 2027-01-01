# -*- coding: utf-8 -*-
import unittest
from unittest.mock import patch

import data_feed as df


class CryptoOnlyTests(unittest.TestCase):
    def test_is_crypto_base_rejects_metals_and_stables(self):
        for bad in ("XAU", "XAG", "GOLD", "SILVER", "NCCOGOLD2USD", "PAXG", "XAUT", "USDT", "USDC", "EUR"):
            with self.subTest(base=bad):
                self.assertFalse(df.is_crypto_base(bad))
        for good in ("BTC", "ETH", "SOL", "ZEC", "DOGE", "AVAX"):
            with self.subTest(base=good):
                self.assertTrue(df.is_crypto_base(good))

    def test_normalize_coin_query_rejects_gold_and_silver(self):
        self.assertEqual(df.normalize_coin_query("sol"), ("SOL", "SOL-USDT", "SOLUSDT"))
        for bad in ("XAU", "XAUUSD", "XAUUSDT", "XAG", "GOLD", "XAUT", "PAXG", "USDT"):
            with self.subTest(query=bad), self.assertRaises(ValueError):
                df.normalize_coin_query(bad)

    def test_top_volume_uses_bingx_usdt_perps_only(self):
        tickers = [
            {"symbol": "BTC-USDT", "quoteVolume": "900", "lastPrice": "50000"},
            {"symbol": "NCCOGOLD2USD-USDT", "quoteVolume": "5000", "lastPrice": "3500"},
            {"symbol": "NCCOXAG2USD-USDT", "quoteVolume": "4000", "lastPrice": "30"},
            {"symbol": "ETH-USDT", "quoteVolume": "800", "lastPrice": "3000"},
            {"symbol": "SOL-USDT", "quoteVolume": "700", "lastPrice": "150"},
            {"symbol": "USDT-USDT", "quoteVolume": "9999", "lastPrice": "1"},
            {"symbol": "XAG-USDT", "quoteVolume": "3000", "lastPrice": "30"},
            {"symbol": "OLD-USDT", "quoteVolume": "2000", "lastPrice": "1"},   # status != 1
            {"symbol": "ZERO-USDT", "quoteVolume": "1000", "lastPrice": "0"},
            {"symbol": "ETH-BTC", "quoteVolume": "9999", "lastPrice": "0.06"},
        ]
        contracts = {
            "BTC-USDT": {"status": "1"}, "ETH-USDT": {"status": "1"}, "SOL-USDT": {"status": "1"},
            "NCCOGOLD2USD-USDT": {"status": "1"}, "NCCOXAG2USD-USDT": {"status": "1"},
            "USDT-USDT": {"status": "1"}, "XAG-USDT": {"status": "1"},
            "OLD-USDT": {"status": "25"}, "ZERO-USDT": {"status": "1"},
        }
        with patch.object(df, "_bingx_swap_tickers", return_value=tickers), \
             patch.object(df, "_bingx_swap_contracts", return_value=contracts):
            rows = df.fetch_top_volume_assets(limit=30)
        self.assertEqual([r[0] for r in rows], ["BTCUSDT", "ETHUSDT", "SOLUSDT"])
        self.assertEqual([r[2] for r in rows], [900.0, 800.0, 700.0])
        self.assertTrue(rows[0][1].startswith("BTC"))

    def test_top_volume_respects_limit_and_tie_break(self):
        tickers = [
            {"symbol": "SOL-USDT", "quoteVolume": "100", "lastPrice": "1"},
            {"symbol": "ADA-USDT", "quoteVolume": "100", "lastPrice": "1"},
            {"symbol": "BTC-USDT", "quoteVolume": "50", "lastPrice": "1"},
        ]
        with patch.object(df, "_bingx_swap_tickers", return_value=tickers), \
             patch.object(df, "_bingx_swap_contracts", return_value={}):
            rows = df.fetch_top_volume_assets(limit=2)
        self.assertEqual([r[0] for r in rows], ["ADAUSDT", "SOLUSDT"])


if __name__ == "__main__":
    unittest.main()
