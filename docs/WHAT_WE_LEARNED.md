# What We Learned

All findings below were hit for real while building TokenWatch on
openminion 0.1.25, Python 3.12.3, Linux. Steps are minimal on purpose.

## 1. First run without setup fails with a path, not a next step

Steps: fresh directory, no `openminion setup` yet, run the documented SDK
example (`Agent(tools=[lookup], forced_tools=["lookup"], session_id="demo")`
then `agent.run("Check A-104")`).

Actual:

```
ConfigManagerError config file not found: <cwd>/.openminion/agents.json
```

Expected: the error to name the fix, e.g. "run `openminion setup --no-chat`
first". This is the very first thing a hackathon builder hits, and the
message sends them hunting through docs instead of one command away.
Also surprising: config is resolved from the current working directory, so
running the same script from a parent folder fails the same way even after
setup. A hint in the error, or searching parent directories, would help.

## 2. `openminion doctor` says OK while the provider is unreachable

Steps: `openminion setup --provider ollama --model qwen2.5:1.5b --no-chat`
with no Ollama server running, then `openminion doctor`.

Actual: `doctor: OK (ok=22 warn=3 fail=0)`, including
`[OK] provider.supported: Configured provider 'ollama' is supported`.
The first real turn then fails because nothing is listening on
127.0.0.1:11434.

Expected: doctor to at least warn that the configured endpoint does not
answer. We know `--check-turn` exists for a live request, but a cheap TCP
connect check needs no model call and would catch the most common setup
mistake. As it stands, "doctor OK" gave us false confidence.

Minor related point: doctor prints ~67 INFO log lines (tool bootstrap,
alembic, storage) before the actual report. A `--quiet` default, or sending
bootstrap logs to stderr only at verbose level, would make the report much
easier to read in a demo recording.

## 3. Bracketed IPv6 in NO_PROXY crashes the first turn, and the error blames the model

Steps: environment with `NO_PROXY=localhost,127.0.0.1,::1,[::1]` (a common
corporate/CI value), Ollama provider configured, run one agent turn.

Actual: a 164-line traceback ending in

```
ProviderError: PROVIDER_ERROR: The configured model provider failed before
it could return a decision (InvalidURL: Invalid port: ':1]').
Please retry or switch models.
```

Root cause we verified separately: the HTTP layer (httpx) parses the
bracketed `[::1]` NO_PROXY entry as a URL and throws
`InvalidURL: Invalid port: ':1]'` before any request is made. Retrying or
switching models, as the message suggests, cannot fix it.

Expected: either sanitize/ignore malformed NO_PROXY entries for local
endpoints, or surface the real cause ("proxy environment is malformed")
instead of wrapping it as a provider failure. Workaround we shipped in the
README: `export NO_PROXY=localhost,127.0.0.1`.

## 4. What worked well

- `openminion setup --list-providers` is genuinely the source of truth it
  claims to be: presets, credential env names, endpoints, and the honest
  "Portal can be slow or unstable and requests do not automatically retry"
  note saved us guessing.
- Run-scoped decorated tools with explicit `min_scope` / `dangerous`
  metadata made the permission story easy to reason about: read-only fact
  fetch forced first, write tool behind approval.
- `AgentRunResult` carrying run_id, session_id and thread_id made the demo
  verifiable without extra logging code.

## 5. Memory: we rolled our own baseline file, and that felt like a gap

Our workflow needs one small durable fact across runs (last price seen).
We stored it in our own JSON because it was not obvious from the SDK
surface how to read/write a single app-owned value through OpenMinion's
memory from `Agent(...)` code. If that path exists, a 10-line example in
the Python SDK docs ("remember one value between runs") would have kept us
inside the runtime instead of beside it.

## 6. Typed output + small local model: prose reply, validation error after the tool ran

Steps: `Agent(output_type=WatchReport, tools=[check_token], forced_tools=["check_token"])`
on Ollama qwen2.5:1.5b, one turn: "Check the token COR and report."

Actual: the tool ran, the model answered in plain prose ("The token COR ...
past hour or 24 hours."), and the SDK raised `AgentOutputValidationError`
because the reply was not JSON. The useful work was done and then thrown
away at the coercion step. In two other runs the reply was the runtime's
own canned clarify text ("I could not safely update the task conditions.
Please restate the current task and its required conditions.") — the
task-context preflight asks the model to emit a `task_update` with verbatim
quotes and stable condition keys, a contract a 1.5B local model repeatedly
failed, and that clarify text then also failed typed-output validation.

Expected: either schema-constrained decoding on the Ollama path (the
adapter has a schema-format path, it just was not what our run got), a
repair retry that shows the model its validation error, or at minimum the
clarify/canned reply being distinguishable from a model reply so app code
can handle it. We redesigned around it: model writes prose summary only,
report fields are assembled deterministically from tool facts.

## 7. Default timeouts assume a hosted model, and retries multiply the pain

Steps: stock `openminion setup --provider ollama` config, local CPU model,
one forced-tool turn.

Actual: provider `timeout_seconds` defaults to 60 and
`runtime.brain_turn_timeout_seconds` to 300. Our first turn made 7 model
calls (prompts 1.5k-2.9k tokens, generation 4-9 tok/s on CPU); two calls
hit the 60s provider timeout (HTTP 500 from Ollama's side after exactly
60s), the runtime retried, and the turn died at the 300s brain budget with
`TurnTimeoutError` and no partial result. Nothing in setup or doctor warns
that the Ollama preset's defaults are too tight for a local CPU model.

What fixed it for us: `providers.ollama.timeout_seconds=600`,
`runtime.brain_turn_timeout_seconds=900`, `max_output_tokens=400`,
`runtime.memory_enabled=false`, `self_improvement.enabled=false`. With
memory/self-improvement off, the same turn took 2 model calls instead of 7.
A setup-time hint for the ollama preset, or doctor warning when the
configured model is local and timeouts are at hosted defaults, would save
every local builder this exact afternoon.

## 8. What we would ask for first

1. A documented "small local model" profile: sane timeouts, memory and
   self-improvement off, task-context preflight relaxed, in one flag.
2. Typed output that either constrains decoding or repairs once with the
   validation error shown to the model.
3. Error messages that name the fix (setup hint, proxy env, provider
   unreachable) instead of "retry or switch models".

One more from the approval path: in a second turn in the same session,
asking the model to call `save_alert` produced the tool call as plain JSON
text in the reply (`{"tool_calls":[{"name":"save_alert",...}]}`) and the
tool never executed, so the approval callback never fired. Forcing the
tool for that turn (`forced_tools=["save_alert"]` on a dedicated Agent)
is the workaround we shipped. Fallback tool-call parsing should probably
recognize its own documented JSON shape when it appears as reply text.

Also on scopes: we first wrote `min_scope="WRITE"` (the valid values are
READ_ONLY, WRITE_SAFE, POWER_USER, UI_AUTOMATION). Nothing complained at
decoration, registration, or setup. The approval callback fired, we said
yes, and only then did execution die with
`State machine error: RUNTIME_ERROR: 'WRITE'` and the note was not saved.
Validating min_scope when the tool is decorated would turn that into a
one-line fix at import time instead of a failed approved action.

After the scope fix, the approval path worked end to end: approval callback
fired, we approved, `save_alert` executed and the note landed in
`.tokenwatch/alerts.md`. The turn reply was still
`[act] closure judgment unavailable; turn marked unverified and stopped`,
even though the side effect had already happened. App code cannot tell
from that reply whether the write landed; we verified by reading the file.
