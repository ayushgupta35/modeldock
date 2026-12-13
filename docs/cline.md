# Cline setup

Start the local router with:

```bash
~/modeldock/scripts/install.sh
```

`modeldock config cline` detects the installed extension and writes a
non-secret handoff under the ModelDock runtime. It does not scrape or rewrite
VS Code SecretStorage:

```bash
modeldock config cline --dry-run
modeldock config cline --open
```

Complete the one-time secret-store step in the opened Cline settings surface
with these values:

| Cline field | Value |
|---|---|
| API Provider | OpenAI Compatible |
| Base URL | `http://localhost:4000/v1` |
| API Key | The `LITELLM_MASTER_KEY` value from `~/modeldock/.runtime/.env` |
| Model ID | `auto` |

Do not paste the key into this repository, a shell history, or a public issue.
ModelDock automates the provider/base URL/model handoff where the installed
extension supports it, but the API key remains manual because Cline's current
extension exposes no supported CLI SecretStorage API. To expose
the registered choices in Cline's model picker, add these model IDs in the
LiteLLM/OpenAI-compatible provider settings:

```text
auto
Qwen 2.5 Coder 3B
Amazon Ergo
DeepSeek V4.1 Flash 1017
Claude Haiku 5.5
Nemotron 3.5 Lightning (Free)
GPT-OSS 120B
```

The installed Cline extension stores provider settings in VS Code secret
storage and does not provide a supported CLI-editable catalog file. Configure
the list through the Cline UI; do not claim it was changed by editing task
storage or extension files.

`auto` is a LiteLLM model alias. It uses the configured local-first complexity
router, whose simple/medium tiers use the local `ollama_chat` deployment and
whose complex/reasoning tiers may use the registered cloud pool. Cline can
keep using `auto` while the deployment policy changes.

If Cline sends provider-specific fields that the local model does not support,
the config drops `reasoning_effort` and `thinking` while preserving the
request. Increase or change the model context only in the rendered runtime
config after testing the memory cost.
