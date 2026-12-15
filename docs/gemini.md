# Gemini (Google AI Studio) cloud onboarding

Local clients may use the public LiteLLM model `auto` or any of the three
explicit Gemini model names. The names are discoverable LiteLLM deployments
added to the complexity router's `COMPLEX` and `REASONING` pool alongside any
existing local or OpenRouter deployments, and are also available for explicit
authenticated requests.

## Exact catalog mapping

| Public model name | LiteLLM model ID | Status |
|---|---|---|
| `Gemini 4 Hydrogen` | `gemini/gemini-4-hydrogen` | Registered by the onboarding script |
| `Gemini 4 Neon` | `gemini/gemini-4-neon` | Registered by the onboarding script |
| `Gemini 3.8 Flash` | `gemini/gemini-3.8-flash` | Registered by the onboarding script |

## Enable

Add or verify the LiteLLM UI/database credential named exactly `Gemini`
(Google AI Studio). The API key is never copied into this repository or passed
as a command-line argument. Then run:

```bash
~/modeldock/scripts/configure-gemini.sh
~/modeldock/.runtime/start-router.sh
```

The script verifies the named credential through LiteLLM, preserves existing
local Ollama and OpenRouter deployments, adds the three Gemini deployments as
discoverable aliases, extends the `auto` complexity router's `COMPLEX` and
`REASONING` tiers with the Gemini aliases, and adds local fallbacks. It also
keeps `store_model_in_db: true` so the named UI/DB credential is reloaded
after a launchd restart without copying its key into `config.yaml`.

## Pricing

Every `enable` run reads prompt, completion, and cache token rates from
LiteLLM's built-in `litellm.model_cost` table and writes them to
`input_cost_per_token`, `output_cost_per_token`, and supported cache cost
fields. The script fails closed if a registered Gemini model is missing
prompt or completion pricing.

## Verify and rollback

```bash
curl http://127.0.0.1:4000/v1/models
~/modeldock/.runtime/status.sh
```

Before modifying the runtime config, the script creates
`~/modeldock/.runtime/config.yaml.bak-gemini`. To restore the previous
configuration:

```bash
~/modeldock/scripts/configure-gemini.sh rollback
~/modeldock/.runtime/start-router.sh
```
