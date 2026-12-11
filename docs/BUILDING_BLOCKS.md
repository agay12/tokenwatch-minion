# Building Blocks Tested

Environment: openminion 0.1.25 (PyPI), Python 3.12.3, Linux x86_64.
Project: TokenWatch Minion, a token monitoring agent. One file, no frontend.

| Building block | How we used it | Result |
| --- | --- | --- |
| Agent execution | `Agent(instructions=..., tools=[...], forced_tools=["check_token"], session_id="tokenwatch")`, then `agent.run(...)` | Works. Real run 10 Dec 2026: COR check completed, grounding passed, baseline saved (examples/run-cor-2026-12-10.txt). 440s on local CPU model |
| Models / providers | `openminion setup --provider ollama --model qwen2.5:1.5b --no-chat` (local, no key). Portal/OpenRouter are one setup command away, same code | Ollama path exercised; Portal not tested, no access key available to us |
| Tools | `@tool(min_scope="READ_ONLY", idempotent=True)` for the DexScreener fetch + baseline compare; run-scoped, cleaned up after the turn | Works, forced tool executed before the summary in every completed run |
| Permissions | `@tool(min_scope="WRITE_SAFE", dangerous=True)` for `save_alert`, gated by `approval_callback`; `--auto-approve yes/no` | Works after scope fix: approval fired, tool executed, note appended to `.tokenwatch/alerts.md` (examples/save-alert-approval.txt). Invalid scope `WRITE` only failed after approval, see WHAT_WE_LEARNED |
| Sessions | Fixed `session_id="tokenwatch"`, second turn in same session for `--save-alert` / `--ask`; `openminion status runs --session-id tokenwatch` lists runs | Works; run/session/thread ids printed |
| Memory | App-owned baseline file (`.tokenwatch/baseline.json`) so run two reports move since last check. We did not use OpenMinion's memory module directly | Works, but see finding 5 in WHAT_WE_LEARNED |
| Typed output | Pydantic `WatchReport` as `output_type` first; report now assembled deterministically, numbers re-checked (`grounding_check`) | Typed output failed with small local model (prose reply, validation error). See WHAT_WE_LEARNED finding 6 |
| Diagnostics | `openminion doctor`, `openminion setup --list-providers`, `status runs`, run_id/session/thread from `AgentRunResult` | Thorough; doctor OK while provider down (finding 2) |
| Tasks / delegation / skills | Not used. One repeatable workflow did not need them, and the hackathon brief says choose what helps rather than adding features | n/a |

## SDK workflow in short

Provider setup is separate from app code: `openminion setup` writes
`.openminion/agents.json`, and `Agent(...)` picks it up from the working
directory. Decorated tools are registered for the run and removed after.
`forced_tools` guarantees the fact-fetch happens before the model writes
anything, which is the whole design: facts first, prose second, verification
third.
