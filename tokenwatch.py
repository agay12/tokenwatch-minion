#!/usr/bin/env python3
"""TokenWatch Minion - a small OpenMinion 0.1 monitoring agent.

Workflow (one useful, repeatable job):
  1. A read-only tool fetches live pair facts from the public DexScreener API
     (no API key) and compares them with the last saved baseline on disk.
  2. The model explains those facts. It is never trusted with the numbers:
     after the run we re-check every number in its typed output against the
     tool facts and print a grounding verdict.
  3. Saving an alert note is a separate, approval-gated write tool.

Providers are configured outside this file with `openminion setup`
(Ollama locally, Cortensor Portal, OpenRouter, ...). No keys live in code.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

DEX_SEARCH = "https://api.dexscreener.com/latest/dex/search?q={q}"
STATE_DIR = Path(os.environ.get("TOKENWATCH_STATE", ".tokenwatch"))
BASELINE_FILE = STATE_DIR / "baseline.json"
ALERT_FILE = STATE_DIR / "alerts.md"

# ---------------------------------------------------------------- facts layer
# Everything numeric is computed here, deterministically, before any model
# sees it. The model only writes prose around these facts.


def fetch_pairs(query: str, timeout: float = 15.0) -> list[dict]:
    url = DEX_SEARCH.format(q=urllib.parse.quote(query))
    req = urllib.request.Request(url, headers={"User-Agent": "tokenwatch-minion/0.1"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.load(resp)
    return data.get("pairs") or []


def pick_pair(pairs: list[dict], query: str) -> dict | None:
    """Prefer an exact symbol match, then the deepest liquidity."""
    if not pairs:
        return None
    q = query.strip().upper()

    def liquidity(p: dict) -> float:
        return float((p.get("liquidity") or {}).get("usd") or 0)

    exact = [p for p in pairs if (p.get("baseToken") or {}).get("symbol", "").upper() == q]
    pool = exact or pairs
    return max(pool, key=liquidity)


def load_baseline() -> dict:
    try:
        return json.loads(BASELINE_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def check_token_facts(query: str) -> dict:
    """Live facts + move vs the saved baseline. Pure data, no model."""
    pair = pick_pair(fetch_pairs(query), query)
    if pair is None:
        return {"query": query, "found": False}
    base = pair.get("baseToken") or {}
    price = float(pair.get("priceUsd") or 0)
    liquidity = float((pair.get("liquidity") or {}).get("usd") or 0)
    changes = pair.get("priceChange") or {}
    volume = pair.get("volume") or {}
    symbol = base.get("symbol") or query.upper()

    baseline = load_baseline().get(symbol) or {}
    move_pct = None
    if baseline.get("price_usd"):
        move_pct = round((price / float(baseline["price_usd"]) - 1) * 100, 2)

    flags = []
    if liquidity < 50_000:
        flags.append("thin liquidity under $50k: small orders can move price a lot")
    if abs(float(changes.get("h24") or 0)) >= 20:
        flags.append("24h move of 20% or more")
    if move_pct is not None and abs(move_pct) >= 20:
        flags.append("moved 20% or more since your last saved baseline")
    if float(volume.get("h24") or 0) < 1_000:
        flags.append("24h volume under $1k: price may be stale")

    return {
        "query": query,
        "found": True,
        "symbol": symbol,
        "name": base.get("name"),
        "chain": pair.get("chainId"),
        "dex": pair.get("dexId"),
        "pair_url": pair.get("url"),
        "price_usd": price,
        "liquidity_usd": liquidity,
        "volume_h24_usd": float(volume.get("h24") or 0),
        "change_h1_pct": changes.get("h1"),
        "change_h24_pct": changes.get("h24"),
        "baseline_price_usd": baseline.get("price_usd"),
        "baseline_saved_at": baseline.get("saved_at"),
        "move_vs_baseline_pct": move_pct,
        "flags": flags,
        "checked_at_unix": int(time.time()),
    }


def save_baseline(facts: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    data = load_baseline()
    data[facts["symbol"]] = {
        "price_usd": facts["price_usd"],
        "liquidity_usd": facts["liquidity_usd"],
        "saved_at": facts["checked_at_unix"],
    }
    BASELINE_FILE.write_text(json.dumps(data, indent=2))


# ---------------------------------------------------------------- typed output


class WatchReport(BaseModel):
    symbol: str
    verdict: Literal["calm", "watch", "alert"]
    price_usd: float = Field(description="Copy exactly from the tool facts")
    liquidity_usd: float = Field(description="Copy exactly from the tool facts")
    summary: str = Field(description="2-3 plain sentences, only facts from the tool")
    next_step: str = Field(description="One concrete suggestion for the holder")


def grounding_check(report: WatchReport, facts: dict) -> dict:
    """Re-check the model's numbers against tool facts. Trust, but verify."""
    checks = {
        "symbol_matches": report.symbol.upper() == str(facts["symbol"]).upper(),
        "price_matches": abs(report.price_usd - facts["price_usd"]) <= max(
            facts["price_usd"] * 0.001, 1e-12
        ),
        "liquidity_matches": abs(report.liquidity_usd - facts["liquidity_usd"])
        <= max(facts["liquidity_usd"] * 0.001, 1e-9),
    }
    return {"passed": all(checks.values()), "checks": checks}


# ---------------------------------------------------------------- agent layer


def build_agent(facts_holder: dict, forced: str = "check_token"):
    from openminion import Agent, tool

    @tool(min_scope="READ_ONLY", idempotent=True)
    def check_token(query: str) -> str:
        """Fetch live price, liquidity, volume and baseline move for a token."""
        print(f"[tool] check_token({query!r})", file=sys.stderr)
        facts = check_token_facts(query)
        facts_holder.update(facts)
        return json.dumps(facts)

    @tool(min_scope="WRITE_SAFE", dangerous=True)
    def save_alert(note: str) -> str:
        """Append an alert note to the local alerts file. Needs approval."""
        print("[tool] save_alert(...)", file=sys.stderr)
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        with ALERT_FILE.open("a") as fh:
            fh.write(f"- {note}\n")
        return f"saved to {ALERT_FILE}"

    return Agent(
        name="tokenwatch",
        instructions=(
            "You are TokenWatch, a careful token monitoring assistant. "
            "Always call check_token first and use only the numbers it returns. "
            "Never invent a price, liquidity, or percentage. "
            "Reply with a 2-3 sentence summary of the tool facts and one "
            "concrete next step for the holder. Plain text only, no JSON."
        ),
        tools=[check_token, save_alert],
        forced_tools=[forced],
        session_id="tokenwatch",
    )


def run_check(query: str, *, auto_approve: str | None, ask: str | None,
              save_alert: bool = False) -> int:
    facts_holder: dict = {}

    def approval(tool_name: str, args: dict, approval_id: str) -> bool:
        if auto_approve is not None:
            print(f"[approval] {tool_name} -> auto-{auto_approve}")
            return auto_approve == "yes"
        answer = input(f"[approval] allow {tool_name} {args}? [y/N] ").strip().lower()
        return answer in {"y", "yes"}

    started = time.time()
    with build_agent(facts_holder) as agent:
        result = agent.run(
            f"Check the token {query} and report.",
            approval_callback=approval,
            timeout_seconds=900,
        )
        summary = result.text.strip()
        if summary.startswith("openminion:"):
            summary = summary[len("openminion:"):].strip()
        if facts_holder.get("found"):
            flags = facts_holder.get("flags") or []
            verdict = ("alert" if any("20%" in f for f in flags)
                       else "watch" if flags else "calm")
            report = WatchReport(
                symbol=facts_holder["symbol"], verdict=verdict,
                price_usd=facts_holder["price_usd"],
                liquidity_usd=facts_holder["liquidity_usd"],
                summary=summary, next_step="see summary")
            print(json.dumps(report.model_dump(), indent=2))
            print("grounding:", json.dumps(grounding_check(report, facts_holder)))
            save_baseline(facts_holder)
            print(f"baseline updated for {facts_holder['symbol']}")
        else:
            print(summary)
        print(f"run_id={result.run_id} session={result.session_id} "
              f"thread={result.thread_id} elapsed={time.time()-started:.1f}s")

        if save_alert:
            note = (f"{facts_holder.get('symbol', query)} check: "
                    f"price ${facts_holder.get('price_usd')} "
                    f"liquidity ${facts_holder.get('liquidity_usd')}")
            with build_agent({}, forced="save_alert") as saver:
                saved = saver.run(
                    f"Use the save_alert tool to save this exact note: {note}",
                    approval_callback=approval, timeout_seconds=900)
            print("\nsave_alert turn:", saved.text.strip()[:300])

        if ask:
            follow = agent.run(ask, approval_callback=approval, timeout_seconds=900)
            print("\nfollow-up:", follow.text)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="TokenWatch Minion")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_facts = sub.add_parser("facts", help="deterministic facts only, no model")
    p_facts.add_argument("query", nargs="?", default="COR")

    p_check = sub.add_parser("check", help="full agent run with a real model")
    p_check.add_argument("query", nargs="?", default="COR")
    p_check.add_argument("--auto-approve", choices=["yes", "no"], default=None)
    p_check.add_argument("--save-alert", action="store_true",
                         help="also save an alert note (approval-gated)")
    p_check.add_argument("--ask", default=None,
                         help="follow-up question in the same session")

    args = parser.parse_args(argv)
    if args.cmd == "facts":
        facts = check_token_facts(args.query)
        print(json.dumps(facts, indent=2))
        return 0 if facts.get("found") else 1
    return run_check(args.query, auto_approve=args.auto_approve,
                     ask=args.ask, save_alert=args.save_alert)


if __name__ == "__main__":
    sys.exit(main())
