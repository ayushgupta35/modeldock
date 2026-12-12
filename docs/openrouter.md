# OpenRouter cloud onboarding

The local clients may use the public LiteLLM model `auto` or one of the five
explicit OpenRouter model names. The names are discoverable LiteLLM deployments
selected by the complexity router when using `auto`, and are also available for
explicit authenticated requests.

## Exact catalog mapping

These IDs were resolved from `https://openrouter.ai/api/v1/models` on
2026-12-07:

| Public model name | OpenRouter model ID | Status |
|---|---|---|
| `Amazon Ergo` | `amazon/ergo-1.0` | Registered by the onboarding script |
| `DeepSeek V4.1 Flash 1017` | `deepseek/deepseek-v4.1-flash-1017` | Registered by the onboarding script |
| `Claude Haiku 5.5` | `anthropic/claude-haiku-5.5` | Registered by the onboarding script |
| `Nemotron 3.5 Lightning (Free)` | `nvidia/nemotron-3.5-lightning:free` | Registered by the onboarding script |
| `GPT-OSS 120B` | `openai/gpt-oss-120b` | Registered by the onboarding script |
| Gemini Hydrogen | — | Not registered: the catalog currently has both `~google/gemini-hydrogen-latest` and `google/gemini-4-hydrogen`, so the requested name is ambiguous |

## Enable

Add or verify the LiteLLM UI/database credential named exactly `OpenRouter`.
The key is never copied into this repository or passed as a command-line
argument. Then run:

```bash
~/modeldock/scripts/configure-openrouter.sh
~/modeldock/.runtime/start-router.sh
```

The script verifies the named credential through LiteLLM, preserves the current
local Ollama deployment as `Qwen 2.5 Coder 3B`, adds the five exact OpenRouter model
IDs as discoverable aliases, and changes public `auto` to
`auto_router/complexity_router`. It also enables LiteLLM's
`store_model_in_db` setting so the named UI/DB credential is reloaded after a
launchd restart without copying its key into the config.

LiteLLM accepts spaces, case, and parentheses in `model_name`; these friendly
names are the public IDs while raw provider/model IDs remain only in
`litellm_params.model`.

The policy is deliberately local-first:

- `SIMPLE` and `MEDIUM` use `Qwen 2.5 Coder 3B`.
- `COMPLEX` and `REASONING` use the configured LiteLLM local/cloud pool,
  selected by the configured `simple-shuffle` strategy.
- Classifier failure defaults to `Qwen 2.5 Coder 3B`.
- A provider failure falls back to `Qwen 2.5 Coder 3B`.
- Prompts containing `LITELLM CLOUD` or `LITELLM ESCALATE` explicitly enter the cloud-eligible `COMPLEX` tier.

This is a deterministic heuristic router and does not call a second classifier
model. Cloud use is therefore limited to the configured complex/reasoning
policy rather than every trivial prompt.

## Pricing

Every `enable` run refreshes pricing from the official OpenRouter catalog at
`https://openrouter.ai/api/v1/models`. Prompt and completion rates are written
to LiteLLM's `input_cost_per_token` and `output_cost_per_token` fields; cache
read/write rates are copied when OpenRouter exposes them. The script fails
closed if a registered model is missing or lacks prompt/completion pricing.
The local Ollama deployment is explicitly priced at zero, including supported
cache fields.

The fetched source URL and UTC timestamp are stored in each cloud deployment's
`model_info`. Re-run the onboarding script to refresh rates after a provider
price change; it never stores the OpenRouter credential in this repository.

## Verify and rollback

Use the router master key already loaded by the wrapper environment; never print
it:

```bash
curl http://127.0.0.1:4000/v1/models
~/modeldock/.runtime/status.sh
```

The authenticated `/v1/models` catalog should expose `auto`, `Qwen 2.5 Coder 3B`,
the imported Qwen3 alias when installed, and the five explicit cloud names.
Direct calls to those names use the existing `OpenRouter` credential and should
be tested with a harmless minimal completion.

Before changing the runtime file, the script creates
`~/modeldock/.runtime/config.yaml.bak-openrouter`. To restore the previous local
configuration:

```bash
~/modeldock/scripts/configure-openrouter.sh rollback
~/modeldock/.runtime/start-router.sh
```

The runtime config and LiteLLM database are machine state and are intentionally
not committed.
