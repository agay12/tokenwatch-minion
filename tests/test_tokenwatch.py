import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import tokenwatch as tw

PAIRS = [
    {"chainId": "ethereum", "dexId": "uniswap", "url": "u1",
     "baseToken": {"symbol": "COR", "name": "Cortensor"},
     "priceUsd": "0.001", "liquidity": {"usd": 140000},
     "volume": {"h24": 2000}, "priceChange": {"h1": -1.0, "h24": -25.0}},
    {"chainId": "bsc", "dexId": "pancakeswap", "url": "u2",
     "baseToken": {"symbol": "COR", "name": "Cortensor"},
     "priceUsd": "0.002", "liquidity": {"usd": 500},
     "volume": {"h24": 10}, "priceChange": {"h1": 0, "h24": 0}},
    {"chainId": "ethereum", "dexId": "uniswap", "url": "u3",
     "baseToken": {"symbol": "CORN", "name": "Corn"},
     "priceUsd": "9", "liquidity": {"usd": 9999999},
     "volume": {"h24": 99999}, "priceChange": {"h1": 0, "h24": 0}},
]


class TestFacts(unittest.TestCase):
    def test_pick_pair_exact_symbol_then_liquidity(self):
        self.assertEqual(tw.pick_pair(PAIRS, "COR")["url"], "u1")

    def test_pick_pair_empty(self):
        self.assertIsNone(tw.pick_pair([], "COR"))

    def test_flags_and_baseline_move(self):
        with patch.object(tw, "fetch_pairs", return_value=PAIRS), \
             patch.object(tw, "load_baseline",
                          return_value={"COR": {"price_usd": 0.0005,
                                                "saved_at": 1}}):
            facts = tw.check_token_facts("COR")
        self.assertTrue(facts["found"])
        self.assertEqual(facts["move_vs_baseline_pct"], 100.0)
        self.assertTrue(any("20%" in f for f in facts["flags"]))

    def test_not_found(self):
        with patch.object(tw, "fetch_pairs", return_value=[]):
            self.assertFalse(tw.check_token_facts("NOPE")["found"])


class TestGrounding(unittest.TestCase):
    FACTS = {"symbol": "COR", "price_usd": 0.001, "liquidity_usd": 140000.0}

    def test_pass(self):
        r = tw.WatchReport(symbol="COR", verdict="watch", price_usd=0.001,
                           liquidity_usd=140000, summary="s", next_step="n")
        self.assertTrue(tw.grounding_check(r, self.FACTS)["passed"])

    def test_invented_price_fails(self):
        r = tw.WatchReport(symbol="COR", verdict="calm", price_usd=0.5,
                           liquidity_usd=140000, summary="s", next_step="n")
        check = tw.grounding_check(r, self.FACTS)
        self.assertFalse(check["passed"])
        self.assertFalse(check["checks"]["price_matches"])


if __name__ == "__main__":
    unittest.main()
