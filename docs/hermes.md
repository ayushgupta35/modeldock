# Hermes Agent setup

This guide refers to **Hermes Agent** from Nous Research
(<https://github.com/NousResearch/hermes-agent>), not an unrelated package
named `hermes`.

## Install

The official macOS/Linux installer is:

```bash
curl -fsSL https://hermes-agent.nousresearch.com/install.sh | bash
```

Open a new login shell after installation so the installer-managed command
directory is on `PATH`.

## Configure

ModelDock can add the provider without replacing the rest of the Hermes
profile:

```bash
modeldock config hermes --dry-run
modeldock config hermes
```

The merge keeps existing skills, MCP servers, tools, plugins, providers, and
unknown YAML fields, creates a `.bak` before writing, and selects the named
`custom:ModelDock` provider with model `auto`. Repeated runs are idempotent.

Hermes supports a custom OpenAI-compatible endpoint. Configure the user-level
profile with:

```bash
hermes config set model.provider custom
hermes config set model.default auto
hermes config set model.base_url http://localhost:4000/v1
hermes config set model.api_key '${LITELLM_MASTER_KEY}'
```

The key is referenced from the environment instead of being copied into the
repository. Load `LITELLM_MASTER_KEY` from the runtime `.env` created by the
router installer before launching Hermes. `~/.hermes/config.yaml` should contain
the `custom` provider, model `auto`, and the exact base URL above. For this
local model, keep reasoning disabled and leave context-window discovery
uncapped at the client. LiteLLM/Ollama enforce the deployed context:

```yaml
model:
  default: "auto"
  provider: "custom"
  base_url: "http://localhost:4000/v1"
  streaming: true

agent:
  reasoning_effort: "none"

model_catalog:
  excluded_providers:
    # Exclude every built-in provider and local llama.cpp alias. The explicit
    # custom row below remains the only selectable provider for this profile.
    - nous
    - fireworks
    - openrouter
    - moa
    - novita
    - lmstudio
    - anthropic
    - openai-codex
    - openai-api
    - alibaba
    - xai-oauth
    - xiaomi
    - tencent-tokenhub
    - tencent-tokenplan
    - nvidia
    - huggingface
    - gemini
    - vertex
    - deepseek
    - xai
    - zai
    - kimi-coding
    - kimi-coding-cn
    - stepfun
    - minimax
    - minimax-oauth
    - minimax-cn
    - ollama-cloud
    - arcee
    - gmi
    - kilocode
    - opencode-zen
    - opencode-go
    - bedrock
    - azure-foundry
    - ai-gateway
    - qwen-oauth
    - actual
    - alibaba-cn
    - alibaba-token-plan
    - alibaba-token-plan-cn
    - alibaba-coding-plan
    - alibaba-coding-plan-cn
    - commandcode
    - commandcode-anthropic
    - deepinfra
    - meta-ai
    - nebius-token-factory
    - router
    - solstice
    - upstage
    - llama-cpp
    - llama.cpp
    - llamacpp
```

The active Hermes profile has exactly one provider (`LiteLLM`) and the seven
friendly model entries above. `auto` remains the default. Changing from the
fast 3B model to a larger Ollama model is an internal LiteLLM change with
`~/ollama-litellm-router/.runtime/set-active-model.sh`; it does not create an `auto-*` Hermes
choice.

`model_catalog.excluded_providers` is Hermes' supported provider-picker
allowlist mechanism. It hides built-in provider rows without changing request
routing. Hermes still displays its non-provider actions (for example reasoning
configuration and cancel), and its explicit `custom` row is retained.

The model choices are:

```text
auto
Qwen 2.5 Coder 3B
Amazon Ergo
DeepSeek V4.1 Flash 1017
Claude Haiku 5.5
Nemotron 3.5 Lightning (Free)
GPT-OSS 120B
```

The Qwen2.5-Coder Ollama templates currently emit tool requests as
`<tool_call>` JSON text, while this LiteLLM/OpenAI-compatible path does not
translate that text into structured OpenAI `tool_calls`. Ordinary text replies
are unaffected, but a tool request can therefore be returned as visible JSON
instead of being executed. This is a provider/model compatibility limitation,
not something the wrapper post-processes; use a model/provider with native
OpenAI tool calls when Hermes tool execution is required.

## Verify

```bash
hermes --version
hermes config check
hermes --reasoning none -z "Reply with exactly: OK"
```

Hermes sends OpenAI-compatible requests through LiteLLM; it does not start a
second Ollama or LiteLLM service. The router's `hermes` wrapper ensures the
services are ready and prewarms `auto` before launching the real client; see
[prewarm.md](prewarm.md).
