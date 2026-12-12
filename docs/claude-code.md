# Claude Code CLI setup

Claude Code uses Anthropic's Messages API rather than OpenAI Chat
Completions. The LiteLLM proxy serves that Messages route at
`http://localhost:4000/v1`, so Claude Code can use this router without another
gateway.

## Install

The current official macOS/Linux installer is:

```bash
curl -fsSL https://claude.ai/install.sh | bash
```

Homebrew's stable cask is also documented by Anthropic:

```bash
brew install --cask claude-code
```

## Configure

`modeldock config claude` reports the safe environment setup but does not write
credentials or pretend Claude Code has a persistent provider catalog:

```bash
modeldock config claude
```

Set these variables in the shell environment used to launch Claude Code:

```bash
export ANTHROPIC_BASE_URL="http://localhost:4000"
export ANTHROPIC_API_KEY="$LITELLM_MASTER_KEY"
export ANTHROPIC_MODEL="auto"
export ANTHROPIC_CUSTOM_MODEL_OPTION="auto"
export ANTHROPIC_CUSTOM_MODEL_OPTION_NAME="LiteLLM auto"
```

`LITELLM_MASTER_KEY` should be loaded from the ignored runtime `.env` at
`~/ollama-litellm-router/.runtime/.env` created by the router installer. Do not
copy the key into tracked repository files or commit a settings file containing
it. Claude Code has no separate local provider catalog in this
setup: the `ANTHROPIC_*` variables define its sole provider, and all effective
model values are exactly `auto`. The custom-model metadata is retained only for
Claude Code compatibility.

Claude Code does not expose a supported user setting to remove its built-in
model aliases or third-party provider choices from the CLI picker. The local
configuration therefore constrains routing and the effective model to
LiteLLM/`auto`, but cannot create a persistent multi-entry custom catalog or
make those built-in UI entries disappear. For a one-off explicit LiteLLM
model, pass one of the registered friendly names directly:

```bash
claude --model "Amazon Ergo" -p "Reply with exactly: OK"
```

The supported explicit values include `Qwen 2.5 Coder 3B`, `Amazon Ergo`,
`DeepSeek V4.1 Flash 1017`, `Claude Haiku 5.5`, `Nemotron 3.5 Lightning
(Free)`, and `GPT-OSS 120B`. Do not edit the installed Claude Code bundle;
upgrades would replace unsupported changes.

Claude Code appends `/v1/messages` and `/v1/models` to `ANTHROPIC_BASE_URL`.
Therefore its environment variable must use the gateway root
`http://localhost:4000`, even though the effective API base is the requested
`http://localhost:4000/v1`. Setting the variable to `/v1` would produce the
invalid `/v1/v1/messages` path. `ANTHROPIC_CUSTOM_MODEL_OPTION` makes the
gateway-specific `auto` model selectable even though it is not an Anthropic
catalog model. A plain OpenAI-only proxy that exposes only
`/v1/chat/completions` is not sufficient for Claude Code.

## Verify

```bash
claude --version
claude -p "Reply with exactly: OK"
```

When `ANTHROPIC_API_KEY` is set, Claude Code uses the configured API endpoint;
otherwise it may require an Anthropic account sign-in. The router's `claude`
wrapper preserves these variables and prewarms the registered LiteLLM `auto`
model before handing off to the real CLI; see [prewarm.md](prewarm.md).
