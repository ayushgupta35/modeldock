# Cline setup

Start the local router with:

```bash
~/ollama-litellm-router/scripts/install.sh
```

`modeldock config cline` prints the same manual steps without editing VS Code
secret storage:

```bash
modeldock config cline
```

In Cline's provider settings, enter these four values:

| Cline field | Value |
|---|---|
| API Provider | OpenAI Compatible |
| Base URL | `http://localhost:4000/v1` |
| API Key | The `LITELLM_MASTER_KEY` value from `~/ollama-litellm-router/.runtime/.env` |
| Model ID | `auto` |

Do not paste the key into this repository, a shell history, or a public issue.
This guide intentionally does not automate Cline's secret storage. To expose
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
