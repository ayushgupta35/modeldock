# Command-triggered model prewarm

The router installs wrappers for `opencode`, `claude`, and `hermes` in
`~/.local/bin`. The existing zprofile already places that directory before the
client install directories; if it is not on `PATH`, add it before using the
wrappers:

```bash
export PATH="$HOME/.local/bin:$PATH"
```

Install or refresh the wrappers with:

```bash
./scripts/install-wrappers.sh
```

The installer keeps the real launchers discoverable as
`~/.local/bin/opencode.real`, `~/.local/bin/claude.real`, and
`~/.local/bin/hermes.real`. Client arguments and the real CLI exit status are
passed through unchanged after prewarm completes.

## Invocation flow

Each wrapper invokes
`~/modeldock/.runtime/prewarm-model.sh` before `exec`ing the real
client:

1. Check the existing LiteLLM and Ollama HTTP endpoints.
2. If either endpoint is unavailable, inspect the current user's launchd
   domain and kickstart only the existing managed service. If a router-managed
   service is not loaded, bootstrap its generated plist first. No second
   daemon is started.
3. Read the `auto` deployment from the generated LiteLLM config and verify that
   its exact `ollama_chat/<tag>` target is installed in Ollama.
4. Check `/api/ps`. If the registered model is already resident, do not send a
   second request.
5. Otherwise send one minimal authenticated `auto` chat request through
   LiteLLM with `keep_alive: "4h"`, then wait until the exact model appears in
   Ollama `/api/ps`.

The wrapper fails with an actionable error if the service, config, registered
model, or prewarm request is unavailable. It never silently hands the first
prompt to a cold model. Set `LITELLM_PREWARM_SKIP=1` for an intentional
one-off bypass.

## Secrets and client compatibility

The helper uses `LITELLM_MASTER_KEY` from the existing environment or
`~/modeldock/.runtime/.env`. The key is placed in a private
temporary curl config,
not in curl arguments, logs, or successful wrapper output; the file is removed
when the helper exits. The wrapper does not change `ANTHROPIC_BASE_URL`,
`ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL`, OpenCode settings, or Hermes settings,
so Claude Code continues to use the gateway root
`http://localhost:4000` and appends `/v1/messages` as before.

## Latency and memory trade-off

The wrapper intentionally waits for model loading during command startup. On
On the development Mac, the active 3B model uses about 2.36 GB of VRAM; the
larger 7B and 14B models use about 5.1 GB and 9.1 GB respectively. The active
model remains resident for four hours after the prewarm request, reducing
repeated cold starts while allowing Ollama to release that model memory after
idle expiry. Set
`LITELLM_PREWARM_KEEP_ALIVE` to a shorter period only when the additional reload
latency is preferable to the RAM/VRAM residency.

## Model choice and rollback

On this M1 Pro with 16 GB RAM, a matched ~6.8k-token-equivalent prompt at
`num_ctx=12288` measured about 13.7 seconds TTFT with
`qwen2.5-coder:3b`, about 32.5 seconds with `qwen2.5-coder:7b`, and about
34.5 seconds with the previous 14B model. The 3B model is the default `auto`
route because it keeps the full prompt under the user's 30-second target; the
trade-off is less capacity for complex multi-step reasoning and code
generation. Restore the 7B model with:

```bash
~/modeldock/.runtime/set-active-model.sh qwen2.5-coder:7b 12288
```

Restore the original 14B model internally with:

```bash
~/modeldock/.runtime/set-active-model.sh qwen2.5-coder:14b 16384
```

Switch back to the faster default with:

```bash
~/modeldock/.runtime/set-active-model.sh qwen2.5-coder:3b 12288
```

Clients remain configured with `auto` in every case. The switch script changes
only LiteLLM's private `auto` deployment; it does not expose a second model
choice to OpenCode, Claude Code, or Hermes.

The Ollama launchd service retains flash attention and the `q8_0` KV cache.
`q4_0` was benchmarked on the same 7B prompt and changed TTFT by less than
0.2 seconds, so the lower-precision cache was not adopted for its possible
quality impact.

## Streaming and prompt caching

Streaming is preserved through Ollama `/api/chat`, LiteLLM
`/v1/chat/completions`, and the CLI clients. Direct measurements showed the
first streamed content chunk in about 0.6 seconds for a short warm request and
about 1.2 seconds for a long request whose exact prefix was already cached.
The wrapper prewarm loads weights but cannot cache a future Cline system
prompt, because it does not know that prompt. Ollama can reuse a prefix only
when the serialized prefix is identical; the live log showed a changing prefix
with only 5 cached tokens, so dynamic Cline metadata can still force full
prompt evaluation. This optimization cannot be solved solely in LiteLLM
without stabilizing the client-generated prefix.

Validate the repository changes without loading a model:

```bash
./scripts/validate.sh
./scripts/check-secrets.sh
git diff --check
```
