# TokenWatch Minion

A small monitoring agent built on the **OpenMinion 0.1 Python SDK** for
**Cortensor Hackathon #5**. It watches thin-liquidity tokens (default: $COR
itself) and answers one repeatable question: *did anything move enough that
I should care, and can I trust the numbers in the answer?*

I run price/token watchers for my own trading and bounty work, and the part
that always bites is an LLM quietly inventing a price. So this agent is built
the other way around: deterministic tools own every number, the model only
explains, and after the run the program re-checks the model's typed output
against the tool facts and prints a grounding verdict.

## How it works

1. `check_token` (read-only, idempotent, **forced** on the first turn) fetches
   live pair facts from the public DexScreener API — no API key — picks the
   exact-symbol pair with the deepest liquidity, and compares the price with
   the last baseline saved on disk (`.tokenwatch/baseline.json`).
2. The model writes a short plain-text summary of those facts. It does not
   fill in the report fields: verdict (`calm` / `watch` / `alert`), price and
   liquidity in the printed `WatchReport` come straight from the tool facts.
   We first tried `output_type=WatchReport` typed output; with a small local
   model the reply came back as prose and validation failed after the tool
   had already run (see docs/WHAT_WE_LEARNED.md, finding 6), so the report
   assembly moved to deterministic code.
3. `grounding_check` still re-verifies symbol, price and liquidity in the
   report against the tool facts (0.1% tolerance) and prints pass/fail.
4. The new baseline is saved for the next run, so run two can say
   "moved X% since you last looked".
5. `save_alert` is a separate write tool marked `dangerous=True`; it only
   runs through OpenMinion's approval callback (interactive y/N, or
   `--auto-approve yes|no` for scripts/CI).

## Setup

Python 3.11+. Tested on Python 3.12.3 with `openminion==0.1.25`.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# pick a provider (no paid key needed for the local path)
ollama pull qwen2.5:1.5b
openminion setup --provider ollama --model qwen2.5:1.5b --no-chat
# local CPU models are slow: raise the provider timeout in
# .openminion/agents.json (providers.ollama.timeout_seconds, default 60)
# and runtime.brain_turn_timeout_seconds (default 300) before the first run
```

Other providers work the same way, the agent code does not change:

```bash
# Cortensor Portal (hosted, needs CORTENSOR_API_KEY from the team)
export CORTENSOR_API_KEY=...
openminion setup --provider cortensor-portal --model oss-20b --no-chat

# any OpenAI-compatible endpoint
openminion setup --provider openrouter --model <model-id> --no-chat
```

One environment gotcha we hit for real: if your `NO_PROXY` contains bracketed
IPv6 entries like `[::1]`, the HTTP layer crashes before the first request
(see `docs/WHAT_WE_LEARNED.md`, finding 3). Workaround:

```bash
export NO_PROXY=localhost,127.0.0.1
export no_proxy=localhost,127.0.0.1
```

## Run

```bash
# deterministic facts only, no model (good for cron / sanity checks)
python tokenwatch.py facts COR

# full agent run with a real model
python tokenwatch.py check COR --auto-approve no

# same session, follow-up question
python tokenwatch.py check COR --auto-approve no \
  --ask "In one sentence, what should I watch next?"
```

Any token symbol or search term works: `python tokenwatch.py check GNET`.
State lives in `.tokenwatch/` (override with `TOKENWATCH_STATE`).

## Tests

```bash
python -m unittest discover -s tests -v
```

6 tests: pair selection (exact symbol beats a bigger unrelated pair),
baseline move + flags, not-found handling, and grounding pass/fail including
an invented-price case. No network needed.

## What is honest / not done

- DexScreener search can return same-symbol impostor tokens; we mitigate with
  exact-symbol + deepest-liquidity selection, but a contract-address allowlist
  would be stronger. The pair URL is always printed in the facts so a human
  can verify.
- This is a watcher, not a trader. It never signs or sends anything on-chain.
- Portal/Gemma4 were not tested: no Portal access key was available to us,
  and the hackathon says that path is optional. The provider switch is one
  `openminion setup` command, shown above.

## Hackathon notes

- `docs/BUILDING_BLOCKS.md` — what we used, what worked, what did not.
- `docs/WHAT_WE_LEARNED.md` — reproducible findings with steps, expected vs
  actual, and the workarounds we shipped.
- Demo video: see the submission link (1–5 min, real run, no cuts in the
  agent output).

MIT licensed. Built for Cortensor Hackathon #5:
https://dorahacks.io/hackathon/2418/detail
