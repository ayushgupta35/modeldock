# Release checklist

ModelDock should be marketed as a practical developer utility, not as a
universal benchmark or a promise of guaranteed savings.

Before a public release:

- install from a clean Python 3.11 environment and run `modeldock --help`;
- run `scripts/validate.sh`, `scripts/check-secrets.sh`, and the full unit suite;
- run the live matrix only on a machine with explicitly configured local
  services and record hardware, model, date, and warm/cold limitations;
- verify no model weights, runtime state, credentials, private paths, or local
  model names are tracked;
- update the evaluation snapshot only from reproducible commands;
- describe measured, estimated, and projected values separately;
- confirm `auto` remains the stable client-facing contract;
- review the Apache-2.0 license, security boundary, and contribution guide.

Suggested launch metadata:

```text
Tagline: Install, test, route, and prewarm local LLMs without giving up LiteLLM.
Audience: developers running coding agents and local model gateways.
Proof: reproducible CLI tests and hardware-specific evaluations.
Positioning: a decision/performance layer, not a second observability system.
```

Do not publish star counts, adoption claims, universal latency claims, or
provider-cost savings that are not backed by a dated reproducible run.
