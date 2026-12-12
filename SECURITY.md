# Security policy

## Scope

This project runs local services, stores LiteLLM usage data in PostgreSQL, and
can optionally forward selected requests to OpenRouter. Treat runtime
credentials, prompts, model output, logs, and database records as sensitive.

## Reporting a vulnerability

Please do not open a public issue for a suspected vulnerability. Use GitHub's
private vulnerability reporting or Security Advisory flow for
`ayushgupta35/modeldock`. If private reporting is unavailable,
contact the repository maintainer through GitHub and include only the minimum
information needed to reproduce the issue.

Please include:

- affected version or commit;
- operating system and relevant client/provider;
- a minimal reproduction without credentials;
- impact and any safe mitigation.

Allow time for a fix before public disclosure. Do not attach API keys, bearer
tokens, populated `.env` files, database exports, or unredacted logs.

## Credential handling

- Keep runtime `.env` files mode `600` and outside git.
- Store OpenRouter credentials in LiteLLM's credential store, not client files.
- Pass keys through environment variables or supported OS keychain flows.
- Rotate a key immediately if it appears in a log, terminal capture, issue, or
  commit history.
- Bind local listeners to loopback unless an authenticated, encrypted boundary
  is deliberately configured.

The repository's `scripts/check-secrets.sh` check is a guardrail, not a
replacement for code review or secret-rotation procedures.

## Supported versions

The repository tracks the LiteLLM version in `requirements.txt` and
`dependencies.env`. Security fixes should target the current default branch;
older runtime installations may require a reinstall or explicit package
upgrade.
